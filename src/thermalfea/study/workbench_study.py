"""Writable local engineering studies for the browser Workbench (3A).

This is the one, narrow exception to the Workbench's read-only operation: a **new** local
study created by this editor (inside a server-configured folder) can be edited, reviewed
and saved. Imported models and studies stay read-only and are never turned into writable
sessions; studies are reached only through server-issued keys and handles, never paths.

Authority (the application, not the browser or the model, decides):

* one writer per study: the server holds the study's ``writer.lock`` while it is open and
  issues one *lease* per tab; a superseded lease is refused (``lease_superseded``);
* every state change is serialized under the study's lock; Gmsh work runs under the server
  build lock and the process-wide :class:`GmshSession` lock;
* **Preview** composes one detached candidate from the typed definition
  (:mod:`thermalfea.study.plate_definition`), builds it, checks the four edges against the
  built geometry and records a native *consequential* proposal (nothing is committed);
* **Apply and save** is one owner action: under the lock it re-verifies lease, revision,
  base physical digest, proposal state, exact candidate hash and validation, then grants the
  analyst approval (channel ``workbench``) and commits, inside the native operation ledger
  (a retried operation id returns the recorded outcome, never a second commit);
* a failed save reloads the durable revision, invalidates the attempt's proposal and
  approval, and blocks further writes if the outcome cannot be reconciled.

3B adds inspection meshes, owner-authorized local jobs and verified graphical results in
:mod:`thermalfea.study.workbench_operations`. The offline command
(:mod:`thermalfea.study.workbench_verify`) stays an independent alternative.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.assets import add_asset_folder, remove_asset_folder
from ..core.errors import ModelError, ThermalFEAError
from ..model.compare import model_changes
from ..model.model import Model
from ..model.serialize import from_json, to_json
from . import Study, authority, open_study, run_identity
from . import plate_definition as pdef
from .assistant_log import AssistantLog
from .authority import AuthorityError
from .jobs import FINAL_STATES
from .native_draft import NativeDraft
from .record import SUFFIX, StudyRecord, WriterLock, _atomic_write_text, now, physical_digest
from .revision_label import rev_name
from .workbench_messages import message_log
from .workbench_native import (
    MODEL_TOOL,
    NEW_STUDY_UNITS,
    VIEWS_FILE,
    NativeModelRoutes,
    revision_unresolved,
)
from .workbench_operations import NativeOperations, StudyRouteError
from .workbench_plan import StudyPlan
from .workbench_solve import AUTHORIZATION_EVENTS

log = logging.getLogger(__name__)

ORIGIN = "workbench-writable/1"
PROPOSAL_TOOL = "workbench_plate_definition"
#: Tools whose proposals are owner reviews of this editor (plate form, any model).
REVIEW_TOOLS = (PROPOSAL_TOOL, MODEL_TOOL)
APPLY_TOOL = "workbench_apply_and_save"
CHANNEL = "workbench"
#: Fields whose origin (owner, assistant, saved revision) is tracked per value.
ORIGIN_FIELDS: tuple[str, ...] = (
    "width", "height", "depth", "material.name", "material.k", "edges.left", "edges.right",
    "edges.bottom", "edges.top", "mesh_size",
)
_TITLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-\.\(\)]{0,59}$")


_KEY = re.compile(r"^study-[0-9a-f]{6,40}$")
#: 3A.2: optional studies folder shared by the launcher, the server and the verifier
ROOT_ENV = "THERMALFEA_STUDIES_ROOT"
#: 3F: who acts in this session when it is not the engineer, for example "Test operator"
OPERATOR_ENV = "THERMALFEA_OPERATOR"


def _operator() -> dict[str, str]:
    name = os.environ.get(OPERATOR_ENV, "").strip()[:60]
    return {"operator": name} if name else {}


def default_studies_root(*, env: bool = True) -> Path:
    """The folder of editor studies: ``THERMALFEA_STUDIES_ROOT`` when set, else
    ``%APPDATA%\\ThermalFEA\\workbench-studies`` (or the XDG config folder).

    The server and the verification command resolve it the same way, so the command shown
    in the Solve stage never carries a path. ``env=False`` ignores the variable.
    """
    if env and os.environ.get(ROOT_ENV):
        return Path(os.environ[ROOT_ENV])
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else (Path.home() / "AppData" / "Roaming")
        return root / "ThermalFEA" / "workbench-studies"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg) if xdg else (Path.home() / ".config")
    return root / "thermalfea" / "workbench-studies"


@dataclass
class OpenStudy:
    """One writable study held open by this server."""

    handle: str
    study_id: str
    path: Path
    study: Study
    lease: str
    holder: str
    writer: WriterLock | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)
    draft: dict[str, Any] = field(default_factory=dict)
    #: highest draft sequence previewed under the current lease (older replies are refused)
    draft_seq: int = 0
    #: server-held assistant scope (study, revision, lease); expires on save/takeover/close
    assistant_scope: dict[str, Any] | None = None
    scope_expired: dict[str, Any] | None = None
    assistant: dict[str, Any] | None = None
    preview: dict[str, Any] | None = None
    reopen_check: dict[str, Any] | None = None
    needs_reconcile: dict[str, Any] | None = None
    #: 3A.2 R1: stamps each evidence reading sent to the browser, so an older one never wins
    reading: int = 0
    notices: list[dict[str, Any]] = field(default_factory=list)
    #: 3B: the one inspection mesh (memory only), its busy marker, generation and log
    mesh: dict[str, Any] | None = None
    mesh_op: dict[str, Any] | None = None
    mesh_gen: int = 0
    mesh_dropped: dict[str, Any] | None = None
    mesh_log: list[dict[str, Any]] = field(default_factory=list)
    #: 3B: the prepared, not yet authorized run and the thread watching active jobs
    run_plan: dict[str, Any] | None = None
    supervisor: threading.Thread | None = None
    #: 3C: the working draft, unfinished work found on disk, and cached page data
    native: NativeDraft | None = None
    recovery: dict[str, Any] | None = None
    draft_problem: str | None = None
    payloads: dict[str, Any] = field(default_factory=dict)
    last_drawing: dict[str, Any] | None = None
    #: 3F: the study plan (replaced, never changed in place), its recheck notes, and the log
    plan: dict[str, Any] = field(default_factory=dict)
    plan_problem: str | None = None
    plan_notes: dict[str, list[str]] = field(default_factory=dict)
    plan_cache: dict[tuple[int, int], list[str]] = field(default_factory=dict)
    log: AssistantLog | None = None
    touched_cache: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    #: 3G: readings of design cases, by stored file, limits version and units
    case_cache: dict[tuple[Any, ...], dict[str, Any]] = field(default_factory=dict)


def field_values(definition: dict[str, Any] | None) -> dict[str, Any]:
    """Comparable per-field values of a definition (entered values and units)."""
    d = definition if isinstance(definition, dict) else {}
    mat = d.get("material") if isinstance(d.get("material"), dict) else {}
    by_edge = {e.get("edge"): e for e in d.get("edges") or [] if isinstance(e, dict)}
    out: dict[str, Any] = {
        "width": d.get("width"), "height": d.get("height"), "depth": d.get("depth"),
        "material.name": mat.get("name"), "material.k": mat.get("k"),
        "mesh_size": d.get("mesh_size"),
    }
    for edge in pdef.EDGES:
        e = by_edge.get(edge)
        out[f"edges.{edge}"] = None if e is None else {
            "kind": e.get("kind"), "temperature": e.get("temperature")}
    return out


def _same(a: Any, b: Any) -> bool:
    """Equal entered values (numbers compared as floats, so 100 equals 100.0)."""
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not (
            isinstance(a, bool) or isinstance(b, bool)):
        return float(a) == float(b)
    return bool(a == b)


def compute_origins(definition: dict[str, Any], *, saved: dict[str, Any] | None,
                    saved_revision: int, assistant: dict[str, Any] | None) -> dict[str, Any]:
    """Who supplied each value: the saved revision, the assistant proposal or the owner."""
    cur = field_values(definition)
    sav = field_values(saved) if saved else {}
    asst = field_values(assistant["definition"]) if (
        assistant and assistant.get("definition")) else {}
    out: dict[str, Any] = {}
    for f in ORIGIN_FIELDS:
        if assistant and f in asst and asst[f] is not None:
            if _same(cur.get(f), asst[f]):
                out[f] = {"source": "assistant", "proposal_id": assistant["proposal_id"]}
            else:
                out[f] = {"source": "owner_correction", "proposal_id": assistant["proposal_id"],
                          "assistant_value": copy.deepcopy(asst[f])}
        elif saved and _same(cur.get(f), sav.get(f)):
            out[f] = {"source": "saved", "revision": saved_revision}
        elif cur.get(f) is None:
            out[f] = {"source": "missing"}
        else:
            out[f] = {"source": "owner"}
    return out


_CHANGE_LABELS = (("width", "Width", "width_m"), ("height", "Height", "height_m"),
                  ("depth", "Depth", "depth_m"), ("mesh_size", "Mesh target", "mesh_size_m"))


def definition_changes(saved: dict[str, Any] | None, norm: dict[str, Any]
                       ) -> list[dict[str, Any]]:
    """Engineering differences of a validated candidate from the saved revision (3A.2).

    Compared in SI, so 0.1 m and 100 mm are the same width; shown as the entered values with
    their units. Empty for the first revision (nothing to compare with).
    """
    old, _issues = pdef.validate_definition(saved) if saved else (None, [])
    if old is None:
        return []
    out: list[dict[str, Any]] = []

    def add(field_: str, label: str, a: Any, b: Any, x: Any, y: Any) -> None:
        same = (abs(a - b) <= 1e-9 * max(abs(a), abs(b)) if isinstance(a, float)
                and isinstance(b, float) else a == b)
        if not same:
            out.append({"field": field_, "label": label, "old": x, "new": y})

    oe, ne = old["entered"], norm["entered"]
    for key, label, si in _CHANGE_LABELS:
        add(key, label, float(old[si]), float(norm[si]), oe[key], ne[key])
    add("material.name", "Material", old["material"]["name"], norm["material"]["name"],
        old["material"]["name"], norm["material"]["name"])
    add("material.k", "Conductivity", float(old["material"]["k_W_mK"]),
        float(norm["material"]["k_W_mK"]), oe["material"]["k"], ne["material"]["k"])
    old_edges = {e["edge"]: e for e in oe["edges"]}
    new_edges = {e["edge"]: e for e in ne["edges"]}
    for edge in pdef.EDGES:
        a, b = old["edges"][edge], norm["edges"][edge]
        same = a["kind"] == b["kind"] and (a["kind"] != "fixed_temperature" or abs(
            a["T_K"] - b["T_K"]) <= 1e-9 * max(abs(a["T_K"]), abs(b["T_K"]), 1.0))
        if not same:
            out.append({"field": f"edges.{edge}", "label": f"{pdef.EDGE_LABEL[edge]} edge",
                        "old": old_edges[edge], "new": new_edges[edge]})
    return out


def edge_report(model: Model, built: Any, norm: dict[str, Any]) -> tuple[list[dict[str, Any]],
                                                                          list[dict[str, Any]]]:
    """Resolve the four named edge selections on the built geometry and check them.

    Returns ``(edges, issues)``. Each edge must resolve to exactly one exterior curve of the
    plate with the intended extent; together they must cover every exterior curve once.
    Missing, ambiguous or overlapping selections are blocking issues.
    """
    from .. import api
    from . import inspect

    w, h = norm["width_m"], norm["height_m"]
    tol = 1e-9 * max(w, h)
    expect = {"left": ([0.0, 0.0], [0.0, h]), "right": ([w, w], [0.0, h]),
              "bottom": ([0.0, w], [0.0, 0.0]), "top": ([0.0, w], [h, h])}
    edges: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    seen: dict[int, str] = {}
    for edge in pdef.EDGES:
        sel = pdef.selection_name(edge)
        facts = inspect.target_facts(model, built, sel)
        tags = [int(t) for t in facts["highlight"]["tags"]]
        ext = facts.get("extent") or {}
        xs, ys = expect[edge]
        ok_extent = bool(ext) and all(
            abs(a - b) <= tol for a, b in zip([*ext.get("x_m", []), *ext.get("y_m", [])],
                                              [*xs, *ys], strict=False))
        points = [[[float(p[0]), float(p[1])] for p in built.curve_polylines[t][:, :2]]
                  for t in tags if t in built.curve_polylines]
        length = sum(float(built.curves[t].measure) for t in tags if t in built.curves)
        spec = norm["edges"][edge]
        problems = []
        if facts["members"] == 0:
            problems.append("resolves to no geometry")
        elif facts["members"] > 1:
            problems.append(f"resolves to {facts['members']} curves (ambiguous)")
        if facts["owners"] != [pdef.PART_NAME]:
            problems.append(f"owner is {', '.join(facts['owners']) or 'none'}")
        if facts["members"] and not ok_extent:
            problems.append("extent does not match the intended side")
        for t in tags:
            if t in seen:
                problems.append(f"overlaps the {pdef.EDGE_LABEL[seen[t]]} edge")
            seen[t] = edge
        for p in problems:
            issues.append({"field": f"edges.{edge}", "code": "selection_check",
                           "severity": "error",
                           "message": f"{pdef.EDGE_LABEL[edge]} edge {p}."})
        edges.append({
            "edge": edge, "label": pdef.EDGE_LABEL[edge], "selection": sel,
            "condition": pdef.condition_name(edge), "kind": spec["kind"],
            "temperature_K": spec.get("T_K"), "members": facts["members"], "tags": tags,
            "owners": facts["owners"], "extent_m": ext, "length_m": length,
            "physical_area_m2": (facts.get("physical_area") or {}).get("value"),
            "points_m": points, "ok": not problems,
        })
    facts = api.inspect_geometry(model, built)
    exterior = {int(b["tag"]) for b in facts.get("boundaries", [])
                if len(b.get("domains", [])) == 1}
    uncovered = sorted(exterior - set(seen))
    if uncovered:
        issues.append({"field": "edges", "code": "uncovered_boundary", "severity": "error",
                       "message": f"{len(uncovered)} exterior curve(s) have no edge condition."})
    return edges, issues


class WritableStudyService(NativeModelRoutes, NativeOperations, StudyPlan):
    """Create, review, save and reopen writable local studies (one server process).

    Parameters
    ----------
    root : Path
        Server-configured folder for studies created by this editor.
    build_lock : threading.Lock
        The server's geometry build lock (shared with snapshot building).
    snapshot_builder : callable
        ``(model, built, source) -> snapshot`` (the Workbench snapshot exporter).
    proposal_lookup : callable, optional
        ``(conversation_id, proposal_id) -> record | None``: an assistant proposal recorded
        by the live controller in that conversation (server-side; never the browser's copy).
    decision_sink : callable, optional
        ``(conversation_id, proposal_id, decision) -> None``: links owner decisions back to
        the assistant proposal record for the Inspector and its export.
    source_factory : callable, optional
        ``identity -> snapshot_handle``: registers the proposal-only assistant source.
    """

    def __init__(self, root: Path, *, build_lock: Any,
                 snapshot_builder: Callable[..., dict[str, Any]],
                 proposal_lookup: Callable[[str, str], dict[str, Any] | None] | None = None,
                 decision_sink: Callable[[str, str, dict[str, Any]], None] | None = None,
                 source_factory: Callable[[dict[str, Any]], str] | None = None,
                 proposal_authority: Callable[[str], tuple[str, str] | None] | None = None,
                 require_freshness: bool = False) -> None:
        self.root = Path(root)
        self._authority = proposal_authority
        #: 3A.1 correction (C1/C3): the HTTP server (browser) sets this. Every browser write
        #: that changes the draft or review then carries ``draft_seq`` (and Apply the
        #: displayed ``definition``). In-process callers (tests, scripts) are serial and may
        #: omit them: their request is then simply the newest (documented compatibility path).
        self.require_freshness = require_freshness
        self._build_lock = build_lock
        self._snapshot = snapshot_builder
        self._lookup = proposal_lookup
        self._decide = decision_sink
        self._source_factory = source_factory
        self._lock = threading.RLock()
        self._open: dict[str, OpenStudy] = {}
        self._secret = secrets.token_bytes(16)
        #: 3A.2: named read-only sources of this server (labels and local links, no paths)
        self.read_only_sources: list[dict[str, str]] = []
        self.server_id = secrets.token_hex(4)
        #: test seam: called inside Apply after approval, before the commit (A4 fault tests)
        self.apply_hook: Callable[[str], None] | None = None
        #: test seam (3A.1): called after a request's lookup, before its serialized section
        self.lookup_hook: Callable[[OpenStudy, dict[str, Any]], None] | None = None

    # ------------------------------------------------------------------ helpers
    def _holder(self) -> str:
        return f"workbench-{self.server_id}"

    def _gmsh(self) -> Any:
        from ..geometry.gmsh_session import GmshSession

        return GmshSession.get().lock

    def _get(self, body: dict[str, Any], *, lease: bool) -> OpenStudy:
        handle = body.get("study_handle")
        with self._lock:
            ost = self._open.get(handle) if isinstance(handle, str) else None
        if ost is None:
            raise StudyRouteError(404, "study_not_open",
                                  "This study is not open. Reopen it from the study list.")
        if lease and body.get("lease") != ost.lease:
            raise StudyRouteError(
                409, "lease_superseded",
                "This study was opened for editing in another tab. Reload or take over editing "
                "here; nothing from this tab was saved.")
        return ost

    @contextmanager
    def _held(self, body: dict[str, Any], *, lease: bool = True) -> Iterator[OpenStudy]:
        """The open study, revalidated inside its serialized section (3A.1, R2).

        The handle and the tab's lease are checked again after the study lock is taken, so
        a takeover that rotates the lease while a delayed request waits makes that request
        fail before it can approve, discard, save, reconcile or close anything.
        """
        ost = self._get(body, lease=lease)
        if self.lookup_hook is not None:
            self.lookup_hook(ost, body)
        with ost.lock:
            if self._open.get(ost.handle) is not ost:
                raise StudyRouteError(404, "study_not_open",
                                      "This study is not open. Reopen it from the study list.")
            if lease and body.get("lease") != ost.lease:
                raise StudyRouteError(
                    409, "lease_superseded",
                    "This study was taken over for editing in another tab. Nothing from this "
                    "tab was saved; reload or take over editing here.")
            yield ost

    def _expire_scope(self, ost: OpenStudy, reason: str, *, results: bool = False) -> None:
        if ost.assistant_scope is not None:
            ost.scope_expired = {"time": now(), "reason": reason,
                                 "revision": ost.assistant_scope["revision"],
                                 **({"results": True} if results else {})}
            self._log(ost, "permission", event="ended", reason=reason,
                      granted_for=ost.assistant_scope["revision"])
        ost.assistant_scope = None

    def _writable(self, ost: OpenStudy) -> None:
        if ost.needs_reconcile is not None:
            raise StudyRouteError(
                409, "reconcile_required",
                "The last save could not be reconciled with the study on disk. Use Reconcile "
                "before making further changes.", reconcile=copy.deepcopy(ost.needs_reconcile))
        if ost.study.session.needs_reload:
            raise StudyRouteError(409, "reload_required",
                                  "Reload the saved revision before making further changes.")

    def _saved(self, ost: OpenStudy) -> tuple[Model, int, dict[str, Any] | None]:
        model, rev = ost.study.session.snapshot()
        if rev == 0:
            return model, rev, None
        definition, _problems = pdef.definition_from_model(model)
        return model, rev, definition

    def _scan(self) -> list[tuple[Path, dict[str, Any]]]:
        out = []
        if not self.root.is_dir():
            return out
        for p in sorted(self.root.glob(f"*{SUFFIX}")):
            try:
                rec = StudyRecord.open(p)
            except (ModelError, OSError, ValueError):
                continue
            if (rec.data.get("workbench") or {}).get("origin") == ORIGIN:
                out.append((p, rec.data))
        return out

    # ------------------------------------------------------------------ listing
    @staticmethod
    def _owns(ost: OpenStudy, body: dict[str, Any]) -> bool:
        """Whether the requesting tab holds this study's current lease."""
        lease = body.get("lease")
        return (body.get("study_handle") == ost.handle and isinstance(lease, str)
                and hmac.compare_digest(lease, ost.lease))

    def _transfer_token(self, ost: OpenStudy) -> str:
        """Opaque proof of WHICH ownership a transfer confirmation was shown for (3A.2).

        Bound to the current lease without revealing it: if editing changes hands after the
        warning was displayed, the old confirmation no longer matches and is refused.
        """
        return hmac.new(self._secret, f"{ost.handle}|{ost.lease}".encode(),
                        hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def _solution_status(data: dict[str, Any], rev: int) -> str:
        """Metadata only: a recorded complete run is verified on open, never assumed solved."""
        if rev == 0:
            return "blank"
        cls = [run_identity.classify_run(data, r) for r in (data.get("runs") or {}).values()]
        current = [c for c in cls if c["binding"] == run_identity.CURRENT]
        if any(c["recorded_complete"] for c in current):
            return "check_on_open"
        if any(c["lifecycle"] in ("queued", "running") for c in current):
            return "running"
        return "unsolved"

    def list_studies(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Studies created by this editor in the configured folder (keys, never paths).

        3A.2: ``access`` is derived for the requesting tab from its presented handle and
        lease: ``current_tab``, ``available``, ``other_tab`` (this server) or
        ``other_process``. Another tab's lease is never disclosed.
        """
        studies = []
        for p, data in self._scan():
            revs = {r["revision"]: r for r in data["revisions"] if r.get("variant") is None}
            rev = max(revs, default=0)
            rec = StudyRecord(p, data)
            with self._lock:
                ost = next((o for o in self._open.values()
                            if o.study_id == data["study_id"]), None)
            elsewhere = ost is None and rec.writer() is not None
            access = ("available" if ost is None and not elsewhere else
                      "other_process" if ost is None else
                      "current_tab" if self._owns(ost, body) else "other_tab")
            saved_at = (revs.get(rev) or {}).get("time") if rev else None
            opened = [float(h["time"]) for h in data.get("history") or []
                      if h.get("kind") == "workbench_opened" and h.get("time")]
            studies.append({
                "study_key": data["study_id"], "title": data.get("title"),
                "saved_revision": rev, "status": data.get("status"),
                "runs": len(data.get("runs") or {}), "open_here": ost is not None,
                "writer_held_elsewhere": elsewhere, "access": access,
                "solution": self._solution_status(data, rev),
                "time": saved_at or data.get("created"),
                "time_basis": "last saved" if saved_at else "created",
                "last_opened": max(opened, default=None),
            })
        studies.sort(key=lambda x: -float(x["last_opened"] or x["time"] or 0.0))
        return 200, {"folder_label": self.root.name, "studies": studies,
                     "read_only_sources": copy.deepcopy(self.read_only_sources)}

    # ------------------------------------------------------------------ open/close
    def create(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        title = str(body.get("title") or "").strip() or "Plate study"
        if not _TITLE.match(title):
            raise StudyRouteError(400, "invalid_title",
                                  "Use letters, digits, spaces and _-.() (at most 60 characters).")
        self.root.mkdir(parents=True, exist_ok=True)
        slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower() or "study"
        path = self.root / f"{slug}-{secrets.token_hex(3)}{SUFFIX}"
        st = open_study(path, create=True, title=title, actor="analyst", client="workbench")
        try:
            with st.record.update() as d:
                d["workbench"] = {"origin": ORIGIN, "created": now(),
                                  "definition_schema": pdef.SCHEMA}
                d["history"].append({"time": now(), "kind": "workbench_created",
                                     "channel": CHANNEL, **_operator()})
            _atomic_write_text(path / VIEWS_FILE, json.dumps({"units": NEW_STUDY_UNITS}))
        finally:
            st.close()
        return self._open_path(path, take_over=False)

    def reopen(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        key = body.get("study_key")
        match = [p for p, d in self._scan() if d["study_id"] == key]
        if not isinstance(key, str) or not match:
            raise StudyRouteError(404, "unknown_study",
                                  "No study created by this editor has that key.")
        return self._open_path(match[0], take_over=bool(body.get("take_over")), body=body)

    def _open_path(self, path: Path, *, take_over: bool,
                   body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        body = body or {}
        with self._lock:
            existing = next((o for o in self._open.values() if o.path == path), None)
        if existing is not None:
            with existing.lock:
                if self._open.get(existing.handle) is existing and self._owns(existing, body):
                    # 3A.2: the tab returns to its own study; nothing changes hands
                    return 200, {"lease": existing.lease, "returned": True,
                                 **self._view(existing)}
                token = self._transfer_token(existing)
                shown = body.get("transfer_token")
                stale = take_over and (shown is not None or self.require_freshness) and (
                    shown != token)
                if not take_over or stale:
                    raise StudyRouteError(
                        409, "study_open_elsewhere",
                        ("Editing changed hands after this warning was shown. " if stale and
                         shown is not None else "")
                        + "This study is already open for editing in another tab. Transfer "
                        "editing here (the other tab can no longer save) or keep it there.",
                        study_key=existing.study_id, title=existing.study.record.data.get("title"),
                        saved_revision=existing.study.session.revision(),
                        unsaved_review=existing.preview is not None, transfer_token=token)
                if self._open.get(existing.handle) is existing:
                    existing.lease = secrets.token_urlsafe(16)
                    existing.draft_seq = 0
                    self._expire_scope(existing, "editing was taken over in another tab")
                    # 3A.2: the previous tab's unsaved work does not transfer
                    self._supersede_preview(existing, "editing was transferred to another tab")
                    self._reset_draft(existing)  # 3C: a stored draft is offered, not adopted
                    self._clear_native(existing, "editing was transferred to another tab")
                    existing.notices.append({"time": now(), "kind": "lease_taken_over"})
                    return 200, {"lease": existing.lease, **self._view(existing)}
        # 3A.1: claim the writer before any write-capable open (no reconnect or recovery
        # write happens unless this process owns the study).
        writer = WriterLock.try_acquire(path, self._holder())
        if writer is None:
            holder = WriterLock.holder_info(path) or {}
            raise StudyRouteError(
                409, "study_locked",
                "Another ThermalFEA process is writing this study (for example the "
                "verification command). Wait for it to finish or close it, then reopen here. "
                "Nothing was changed.", writer_pid=holder.get("pid"))
        try:
            st = open_study(path, actor="analyst", client="workbench")
        except Exception:
            writer.release()
            raise
        ost = OpenStudy(handle=secrets.token_urlsafe(16), study_id=st.record.data["study_id"],
                        path=path, study=st, lease=secrets.token_urlsafe(16),
                        holder=self._holder(), writer=writer, log=AssistantLog(path))
        self._load_plan(ost)
        with self._lock:
            self._open[ost.handle] = ost
        try:
            with ost.lock:
                add_asset_folder(ost.path / "assets")
                ost.study.record.event("workbench_opened", channel=CHANNEL,
                                       revision=ost.study.session.revision(),
                                       **_operator())
                self._reset_draft(ost)
                ost.reopen_check = self._reopen_check(ost)
                self._attach_jobs(ost)
        except Exception:
            self._release(ost)
            raise
        return 200, {"lease": ost.lease, **self._view(ost)}

    def _reopen_check(self, ost: OpenStudy) -> dict[str, Any] | None:
        """Rebuild the saved model and re-resolve its edges (stale selections block edits)."""
        model, rev, definition = self._saved(ost)
        if rev == 0:
            return None
        norm, _issues = pdef.validate_definition(definition) if definition else (None, [])
        if norm is None:
            return self._reopen_native(ost, model, rev)
        with self._build_lock, self._gmsh():
            from .. import api

            built = api.build(model)
            edges, edge_issues = edge_report(model, built, norm)
            snap = self._snapshot(model, built, {
                "kind": "engineering_saved", "label": f"Saved {rev_name(rev)}"})
        return {"revision": rev, "ok": not edge_issues, "issues": edge_issues, "edges": edges,
                "snapshot": snap}

    def _reopen_native(self, ost: OpenStudy, model: Model, rev: int) -> dict[str, Any]:
        """Rebuild any saved model and check its named references and open entries (3C)."""
        from .. import api
        from . import native_view

        open_ = list(revision_unresolved(ost.study.record.data, rev))
        snap = None
        with self._build_lock, self._gmsh():
            try:
                built = api.build(model)
                found = native_view.issues(model, built, open_)["issues"]
                snap = self._snapshot(model, built, {
                    "kind": "engineering_saved", "label": f"Saved {rev_name(rev)}"})
            except ThermalFEAError as exc:
                found = [{"severity": "error", "code": "geometry-failed", "message": str(exc),
                          "address": None}]
        issues = [{"field": i.get("address"), "code": i["code"], "severity": i["severity"],
                   "message": i["message"]} for i in found]
        return {"revision": rev, "ok": not any(i["severity"] == "error" for i in issues),
                "issues": issues, "edges": [], "snapshot": snap}

    def close(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body) as ost:
            self._no_job(ost, "Close study")
            if body.get("discard_draft") is True:
                self._forget_draft(ost)
            handoff = {"study_key": ost.study_id, "title": ost.study.record.data.get("title"),
                       "external_solve": self._external_solve(ost, self._runs(ost))}
            self._release(ost)
        return 200, {"closed": True, "writer_released": True, **handoff}

    def _external_solve(self, ost: OpenStudy, runs: list[dict[str, Any]]) -> dict[str, Any]:
        """The explicit external step for the saved revision (3A.2; text only, never run).

        The command is composed from a validated study key and an integer revision. Titles
        and folders are never interpolated; the verifier resolves the default folder itself
        and ``needs_root`` says when the owner must set ``THERMALFEA_STUDIES_ROOT`` first.
        """
        rev = ost.study.session.revision()
        cur = [r for r in runs if r["binding"] == run_identity.CURRENT]
        why = None
        if rev == 0:
            why = "Save a revision first; the study is still blank."
        elif not _KEY.match(ost.study_id):
            why = "This study's key cannot be used in a command."
        elif any(r["solves_current"] for r in cur):
            why = f"{rev_name(rev)} already has verified results; nothing needs to be solved."
        elif any(r["lifecycle"] in ("queued", "running") for r in cur):
            why = f"A job for {rev_name(rev)} is already queued or running."
        elif any(r["evidence"] in (run_identity.INVALID, run_identity.UNAVAILABLE) for r in cur):
            why = (f"{rev_name(rev)} has a recorded run whose stored results failed "
                   "verification. It is "
                   "neither repaired nor re-solved; save a new revision to solve again.")
        same = self.root.resolve() == default_studies_root(env=False).resolve()
        return {
            "revision": rev, "eligible": why is None, "reason": why,
            "needs_root": not same, "root_variable": ROOT_ENV,
            "command": None if why is not None else (
                ".\\.venv\\Scripts\\python.exe -m thermalfea.study.workbench_verify solve "
                f"--key '{ost.study_id}' --revision {int(rev)} --authorize"),
        }

    def results(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Stored measurements of up to two runs of this open study (3A.2 Evaluate).

        Runs are named by their identifiers and resolved inside this study only. Read-only:
        a fresh native readback, no job and no write.

        R1: ``facts`` carries the study's own status for the same reading (every run, the
        current solution, revisions and Solve guidance), so the browser can update all its
        surfaces together. If a stored file changes while it is being read, the reading is
        repeated; it is refused rather than returned with two different verdicts.

        The recheck notes of the plan and an ended permission belong to the same reading, so a
        kept number never stands without its warning beside a header that says it failed.
        """
        from . import workbench_compare

        ost = self._get(body, lease=False)
        picks = {}
        for side in ("baseline", "comparison"):
            v = body.get(side)
            if v is not None and (not isinstance(v, str) or not re.match(
                    r"^[A-Za-z0-9_\-]{1,64}$", v)):
                raise StudyRouteError(400, "invalid_run", "Choose a run from this study's list.")
            picks[side] = v or None
        for _attempt in range(3):
            out = workbench_compare.results(ost.path, **picks)
            verdict = {e["run_id"]: e["eligible"] for e in out["runs"]}
            withdrawn = {x["run_id"]: x["reasons"] for x in (out["baseline"], out["comparison"])
                         if x and not x["eligible"]}
            with ost.lock:
                if self._open.get(ost.handle) is not ost:
                    raise StudyRouteError(404, "study_not_open",
                                          "This study is not open. Reopen it from the study list.")
                facts = self._solution_facts(ost, self._runs(ost, withdrawn))
                if ost.assistant_scope is not None:
                    self._results_problem(ost, ost.assistant_scope)
                notes, ost.plan_notes = self._plan_notes(
                    ost, ost.plan, self._plan_evidence(ost, ost.plan))
                scope = {"active": ost.assistant_scope is not None,
                         "expired": copy.deepcopy(ost.scope_expired)}
            if facts["saved_revision"] == out["saved_revision"] and verdict == {
                    r["run_id"]: r["solution_available"] for r in facts["runs"]}:
                return 200, {**out, "facts": facts, "plan_notes": notes,
                             "assistant_scope": scope}
        raise StudyRouteError(409, "results_changing",
                              "The stored results changed while they were being read. "
                              "Read again.")

    def _release(self, ost: OpenStudy) -> None:
        with self._lock:
            self._open.pop(ost.handle, None)
        with ost.lock:
            self._expire_scope(ost, "the study was closed")
            self._clear_native(ost, "the study was closed")
            try:
                # Close refuses while a job runs, so this is a server shutdown (3B)
                ost.study.jobs.interrupt_all("the Workbench server was stopped")
            except Exception:  # noqa: BLE001 - closing must still release the writer
                log.exception("could not record the interrupted job")
            try:
                ost.study.record.event("workbench_closed", channel=CHANNEL)
            except Exception:  # noqa: BLE001 - closing must still release the writer
                log.exception("could not record the close event")
            remove_asset_folder(ost.path / "assets")
            try:
                ost.study.close()
            finally:
                if ost.writer is not None:
                    ost.writer.release()

    def shutdown(self) -> None:
        """Release every writer (server shutdown)."""
        with self._lock:
            items = list(self._open.values())
        for ost in items:
            self._release(ost)

    # ------------------------------------------------------------------ state
    def _reset_draft(self, ost: OpenStudy) -> None:
        _m, rev, definition = self._saved(ost)
        ost.draft = {"definition": copy.deepcopy(definition) if definition else None,
                     "source": "saved" if rev else "blank"}
        ost.assistant = None
        ost.preview = None
        self._new_native(ost)

    def _runs(self, ost: OpenStudy, withdrawn: dict[str, list[str]] | None = None
              ) -> list[dict[str, Any]]:
        """Runs with their revision binding and lifecycle (shared rule, 3A.1 R3).

        ``withdrawn`` names runs whose full readback just failed although the shared evidence
        check passed; they keep binding and lifecycle but are not usable.
        """
        rec = ost.study.record
        out = []
        for run in run_identity.ordered_runs(rec.data):
            cls = run_identity.classify_run(rec.data, run, record=rec)
            if withdrawn and cls["solution_available"] and run["run_id"] in withdrawn:
                cls = {**cls, "evidence": run_identity.INVALID, "solves_current": False,
                       "solution_available": False,
                       "evidence_problems": withdrawn[run["run_id"]]}
            out.append({
                "run_id": run["run_id"], "revision": cls["revision"],
                "label": run.get("label"), "state": run.get("state"),
                "mesh": run.get("mesh"), "results_run_id": run.get("results_run_id"),
                "binding": cls["binding"], "current": cls["current"],
                "lifecycle": cls["lifecycle"], "evidence": cls["evidence"],
                "evidence_problems": cls["evidence_problems"],
                "solves_current": cls["solves_current"],
                "solution_available": cls["solution_available"],
                "reasons": cls["reasons"], "final": run.get("state") in FINAL_STATES,
            })
        return out

    @staticmethod
    def _failed_current(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """3A.1 C4: current runs recorded complete whose evidence failed (never solved)."""
        return [r for r in runs if r["binding"] == run_identity.CURRENT
                and r["lifecycle"] == "complete"
                and r["evidence"] in (run_identity.INVALID, run_identity.UNAVAILABLE)]

    def _solution_facts(self, ost: OpenStudy, runs: list[dict[str, Any]]) -> dict[str, Any]:
        """Everything that answers "is this revision solved?", from one set of verdicts (R1).

        Shared by the study view and the results reading. Call under the study's lock.
        """
        rec = ost.study.record.data
        rev = ost.study.session.revision()
        revisions = []
        for r in rec["revisions"]:
            if r.get("variant") is not None:
                continue
            seq = next((j["seq"] for j in rec["journal"]
                        if j.get("proposal_id") == r.get("proposal_id")), None)
            revisions.append({"revision": r["revision"], "model_hash": r["model_hash"],
                              "proposal_id": r.get("proposal_id"), "journal_seq": seq,
                              "time": r.get("time"),
                              "runs": [x["run_id"] for x in runs if x["revision"] == r["revision"]
                                       and x["solution_available"]]})
        ost.reading += 1
        return {
            "reading": ost.reading, "saved_revision": rev,
            "model_state": ("blank" if rev == 0 else
                            "solved" if any(r["solves_current"] for r in runs) else
                            "evidence_invalid" if self._failed_current(runs) else
                            "analyst_confirmed" if rec.get("status") == "confirmed" else
                            "saved_draft"),
            "runs": runs, "revisions": revisions,
            "external_solve": self._external_solve(ost, runs), "jobs": self.job_state(ost),
        }

    def _view(self, ost: OpenStudy) -> dict[str, Any]:
        if ost.assistant_scope is not None:
            self._results_problem(ost, ost.assistant_scope)  # a refresh shows that it ended
        rec = ost.study.record.data
        model, rev, saved = self._saved(ost)
        runs = self._runs(ost)
        facts = self._solution_facts(ost, runs)
        solved_current = facts["model_state"] == "solved"
        failed_current = self._failed_current(runs)
        definition = ost.draft.get("definition")
        origins = compute_origins(definition or {}, saved=saved, saved_revision=rev,
                                  assistant=ost.assistant)
        draft_issues: list[dict[str, Any]] = []
        if definition is not None:
            _norm, draft_issues = pdef.validate_definition(definition)
        if ost.needs_reconcile:
            pending, step = "reconcile", "Reconcile the study with the saved file."
        elif ost.preview is not None:
            pending = "review"
            step = ("Review the change, then accept or discard it."
                    if not ost.preview["blocking"] else
                    "Fix the highlighted problems; this change cannot be saved.")
        elif rev == 0:
            pending, step = "define", ("Add geometry, start from an example or ask the "
                                       "assistant.")
        elif ost.native.dirty:
            pending = "define"
            step = f"The draft differs from saved {rev_name(rev)}. Review it to save."
        else:
            pending = "none"
            step = ("Saved and solved (verified results)." if solved_current else
                    f"Saved, but run {failed_current[0]['run_id']} is recorded complete and its "
                    "stored results failed verification ("
                    + "; ".join(failed_current[0]["evidence_problems"]) + "). It is not used "
                    "as a solution and nothing was repaired." if failed_current else
                    f"Saved {rev_name(rev)}, unsolved. Prepare a run in Solve, or edit to "
                    "prepare a new revision.")
        saved_snapshot = None
        if ost.reopen_check and ost.reopen_check.get("revision") == rev:
            saved_snapshot = ost.reopen_check.get("snapshot")
        return {
            "study": {
                "handle": ost.handle, "study_key": ost.study_id, "title": rec.get("title"),
                "origin": ORIGIN, "saved_revision": rev, "status": rec.get("status"),
                "model_state": facts["model_state"],
                "baseline_hash": rec["baseline"]["model_hash"],
                "physical": rec["baseline"].get("physical"),
                "journal_count": len(rec["journal"]), "writer": "held by this editor",
                "needs_reconcile": copy.deepcopy(ost.needs_reconcile),
                "draft_seq": ost.draft_seq,
            },
            "assistant_scope": ({"saved_revision": ost.assistant_scope["revision"],
                                 "active": True,
                                 "grants": copy.deepcopy(ost.assistant_scope.get("grants"))}
                                if ost.assistant_scope else
                                {"active": False, "expired": copy.deepcopy(ost.scope_expired)}),
            "saved": {"revision": rev, "definition": copy.deepcopy(saved),
                      "snapshot": saved_snapshot,
                      "check": ({k: v for k, v in ost.reopen_check.items() if k != "snapshot"}
                                if ost.reopen_check else None)},
            "reading": facts["reading"], "revisions": facts["revisions"], "runs": runs,
            "draft": {"definition": copy.deepcopy(definition), "source": ost.draft.get("source"),
                      "origins": origins, "issues": draft_issues,
                      "assistant": ({k: ost.assistant[k] for k in (
                          "proposal_id", "conversation_id", "request_id")}
                          if ost.assistant else None)},
            "preview": copy.deepcopy(ost.preview), "native": self.native_summary(ost),
            "external_solve": facts["external_solve"], "jobs": facts["jobs"],
            "inspection": self.mesh_state(ost), "run_plan": self.public_plan(ost),
            "timeline": self._timeline(rec), "plan": self.plan_view(ost),
            "pending_action": pending, "next_step": step,
            "notices": copy.deepcopy(ost.notices[-5:]),
        }

    @staticmethod
    def _timeline(rec: dict[str, Any]) -> list[dict[str, Any]]:
        """Who did what, from the records saved with the study (3A.2; survives reopen).

        Existing manifest records only: the reviews that were approved or came from an
        assistant proposal, owner approvals, run authorizations (browser and command line) and jobs.
        """
        approved = {a["proposal_id"] for a in rec["approvals"]}
        rev_of = {r.get("proposal_id"): r["revision"] for r in rec["revisions"]
                  if r.get("variant") is None and r.get("proposal_id")}
        out: list[dict[str, Any]] = []
        for p in rec["proposals"].values():
            if p.get("tool") not in REVIEW_TOOLS:
                continue
            org = (p.get("args") or {}).get("origin") or {}
            if p["id"] not in approved and not org.get("proposal_id"):
                continue
            out.append({
                "time": p.get("created"),
                "event": "review_built" if p.get("tool") == PROPOSAL_TOOL else "model_reviewed",
                "actor": "application (automatic)" if org.get("built_by") == "application"
                else "owner", "review": p["id"], "status": p.get("status"),
                "source": "assistant proposal" if org.get("proposal_id") else "direct entry",
                "assistant_proposal": org.get("proposal_id"),
                "owner_corrections": org.get("owner_corrections") or []})
        for a in rec["approvals"]:
            out.append({"time": a.get("time"), "event": "approved", "actor": "owner",
                        "source": f"channel {a.get('channel')}", "approval": a["id"],
                        "review": a["proposal_id"], "revision": rev_of.get(a["proposal_id"])})
        for h in rec["history"]:
            if h.get("kind") in AUTHORIZATION_EVENTS:
                out.append({"time": h.get("time"), "event": "run_authorized", "actor": "owner",
                            "source": f"channel {h.get('channel')}",
                            "prepared_by": (h.get("prepared_by") or {}).get("kind"),
                            "revision": h.get("revision"), "operation": h.get("operation_id")})
            elif h.get("kind") == "budget_limits":
                was = h.get("previous") or {}
                out.append({"time": h.get("time"), "event": "limits_changed", "actor": "owner",
                            "source": f"channel {h.get('channel')}",
                            "limits": [{"limit": k, "from": was.get(k), "to": v}
                                       for k, v in h["limits"].items() if was.get(k) != v]})
        for r in (rec.get("runs") or {}).values():
            out.append({"time": r.get("ended") or r.get("submitted"),
                        "event": f"job_{r.get('state')}", "actor": "local solver",
                        "source": "native worker", "run": r["run_id"],
                        "revision": r.get("revision")})
        return sorted(out, key=lambda x: float(x["time"] or 0.0))[-60:]

    def state(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        ost = self._get(body, lease=False)
        with ost.lock:
            view = self._view(ost)
        view["lease_valid"] = body.get("lease") == ost.lease
        return 200, view

    # ------------------------------------------------------------------ draft/preview
    def check(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate a draft definition without any write (field-localized feedback)."""
        ost = self._get(body, lease=True)
        definition = body.get("definition")
        _norm, issues = pdef.validate_definition(definition)
        with ost.lock:
            _m, rev, saved = self._saved(ost)
            origins = compute_origins(definition if isinstance(definition, dict) else {},
                                      saved=saved, saved_revision=rev, assistant=ost.assistant)
        return 200, {"issues": issues, "origins": origins,
                     "complete": not any(i["severity"] == "error" for i in issues)}

    def _fresh(self, ost: OpenStudy, body: dict[str, Any], what: str) -> int | None:
        """Order one editing write against every other (3A.1 R1 and correction C1/C3).

        Preview, adoption, Discard and Apply share one per-lease sequence. A request created
        before a newer one already reached the server is refused (nothing is written), so a
        preview delayed in transit can never revive a dismissed draft or replace an adopted
        review. Call inside the serialized section; commit with :meth:`_advance` only once
        the request is accepted.
        """
        seq = body.get("draft_seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            if self.require_freshness:
                raise StudyRouteError(
                    400, "draft_seq_required",
                    f"{what} needs the editor's draft sequence. Reload the editor; nothing "
                    "was written.")
            return None
        if seq <= ost.draft_seq:
            raise StudyRouteError(
                409, "stale_draft",
                f"A newer editing action already reached the server; this older {what} was "
                "ignored and nothing was written.", draft_seq=ost.draft_seq)
        return seq

    @staticmethod
    def _advance(ost: OpenStudy, seq: int | None) -> None:
        if seq is not None:
            ost.draft_seq = max(ost.draft_seq, seq)

    def preview(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body) as ost:
            self._writable(ost)
            self._no_job(ost, "Editing")
            seq = self._fresh(ost, body, "review request")
            self._advance(ost, seq)
            if (ost.assistant and "assistant_proposal_id" in body
                    and body["assistant_proposal_id"] != ost.assistant["proposal_id"]):
                # 3A.2: the owner's own draft outran an adoption it never showed; the draft
                # is not a correction of that proposal
                self._link(ost, {"decision": "kept_owner_draft", "actor": "owner",
                                 "reason": "the owner edited before the proposal was shown"})
                ost.assistant = None
            return self._preview_locked(ost, body.get("definition"),
                                        source=str(body.get("source") or "direct"))

    def _preview_locked(self, ost: OpenStudy, definition: Any, *, source: str,
                        built_by: str = "owner") -> tuple[int, dict[str, Any]]:
        from .. import api

        session = ost.study.session
        self._clear_native(ost, "the draft changed")
        if ost.recovery is not None and self.require_freshness:
            raise StudyRouteError(409, "recovery_pending", "This study has unfinished work from an "
                                  "earlier session. Continue it or discard it first.",
                                  recovery=copy.deepcopy(ost.recovery))
        base_model, rev, saved = self._saved(ost)
        ost.draft = {"definition": copy.deepcopy(definition) if isinstance(definition, dict)
                     else None, "source": source if source in ("direct", "assistant") else
                     "direct"}
        norm, issues = pdef.validate_definition(definition)
        if norm is None:
            self._supersede_preview(ost, "the draft changed and is incomplete")
            return 200, {"ok": False, "issues": issues, **self._view(ost)}
        cand, assumptions = pdef.build_plate_model(norm)
        cand_json = to_json(cand)
        if rev > 0:
            cand_json = pdef.carry_identity(to_json(base_model), cand_json)
            cand = from_json(copy.deepcopy(cand_json))
        same = rev > 0 and physical_digest(cand_json) == session.current_digest()
        # 3C: the plate form is one more way to change the native draft (undoable, stored)
        by = ost.assistant if source == "assistant" else None
        ost.native.put(to_json(base_model) if same else cand_json, {},
                       label="Plate from the assistant" if by else "Plate form",
                       actor="assistant" if by else "owner",
                       source={k: by.get(k) for k in ("proposal_id", "conversation_id",
                                                      "request_id", "adoption")} if by else {})
        self._store_draft(ost)
        if rev > 0:
            if physical_digest(cand_json) == session.current_digest():
                self._supersede_preview(ost, "the draft matches the saved revision")
                ost.draft["source"] = "saved"  # nothing unsaved is left
                return 200, {"ok": False, "issues": [
                    {"field": None, "code": "no_change", "severity": "info",
                     "message": f"The draft matches saved {rev_name(rev)}; nothing to save."}],
                    **self._view(ost)}
        with self._build_lock, self._gmsh():
            built = api.build(cand)
            native = [{"field": None, "code": i.code, "severity": i.severity,
                       "message": i.message} for i in api.validate(cand, built)]
            edges, edge_issues = edge_report(cand, built, norm)
            snap = self._snapshot(cand, built, {"kind": "engineering_candidate",
                                                "label": "Proposed model (not saved)"})
        origins = compute_origins(definition, saved=saved, saved_revision=rev,
                                  assistant=ost.assistant)
        origin_info = {"input": source}
        if ost.assistant:
            origin_info.update({k: ost.assistant[k] for k in (
                "proposal_id", "conversation_id", "request_id")})
            origin_info["adoption"] = ost.assistant.get("adoption", "owner")
            origin_info["built_by"] = built_by  # who caused THIS preview (3A.2)
            origin_info["owner_corrections"] = sorted(
                f for f, o in origins.items() if o["source"] == "owner_correction")
        data = copy.deepcopy(cand_json)

        def mutate(m: Model) -> None:
            m.__dict__.update(vars(from_json(copy.deepcopy(data))))

        prop = session.propose(
            tool=PROPOSAL_TOOL,
            args={"definition": norm["entered"], "origin": origin_info},
            title=("Create plate study model" if rev == 0 else
                   f"Revise plate model ({rev_name(rev)})"),
            mutate=mutate, cls="consequential",
            reason=("the owner reviews and approves every saved revision in the browser editor"),
            targets=[{"part": pdef.PART_NAME}], assumptions=assumptions)
        all_issues = issues + native + edge_issues + [
            {"field": None, "code": i["code"], "severity": i["severity"],
             "message": i["message"]} for i in prop["issues"]
            if i["code"] not in {n["code"] for n in native}]
        blocking = [i for i in all_issues if i["severity"] == "error"]
        changes = model_changes(to_json(base_model), cand_json, cand.display_units)
        ost.preview = {
            "kind": "plate", "proposal_id": prop["id"], "digest": prop["digest"],
            "candidate_hash": prop["after_hash"], "candidate_physical": prop["after_physical"],
            "base_revision": prop["base_revision"], "base_physical": prop["base_physical"],
            "title": prop["title"], "changes": changes,
            "definition_changes": definition_changes(saved, norm),
            "changed": prop["changed"], "impact": prop["impact"],
            "issues": all_issues, "blocking": bool(blocking) or not prop["changed"],
            "unchanged": not prop["changed"], "assumptions": assumptions,
            "edges": edges, "origins": origins, "origin": origin_info,
            "definition": copy.deepcopy(norm["entered"]),
            "si": {k: norm[k] for k in ("width_m", "height_m", "depth_m", "mesh_size_m")} | {
                "k_W_mK": norm["material"]["k_W_mK"],
                "edges": copy.deepcopy(norm["edges"])},
            "snapshot": snap,
            "invalidates": [{"run_id": r["run_id"], "revision": r["revision"]}
                            for r in self._runs(ost) if r["current"]],
            "authority": prop["authority"],
        }
        if ost.assistant:
            self._link(ost, {"decision": "previewed", "actor": built_by,
                             "native_proposal_id": prop["id"],
                             "owner_corrections": origin_info["owner_corrections"],
                             "base_revision": rev})
        return 200, {"ok": True, **self._view(ost)}

    def _supersede_preview(self, ost: OpenStudy, reason: str) -> None:
        if ost.preview is None:
            return
        pid = ost.preview["proposal_id"]
        prop = ost.study.record.data["proposals"].get(pid)
        if prop is not None and prop["status"] == "proposed":
            ost.study.session._mark(prop, "superseded", reason=reason)
        ost.preview = None

    def discard(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body) as ost:
            self._writable(ost)
            self._no_job(ost, "Discard")
            pid = body.get("proposal_id")
            current = (ost.preview or {}).get("proposal_id")
            if pid is not None and pid != current:
                # correction C1/C3: a stale Discard never clears a newer review
                raise StudyRouteError(
                    409, "stale_discard",
                    "That review was already replaced or dismissed; the current review was "
                    "kept and nothing was changed.", current_proposal_id=current)
            seq = self._fresh(ost, body, "Discard")
            self._advance(ost, seq)
            if ost.preview is not None and pid == ost.preview["proposal_id"]:
                prop = ost.study.record.data["proposals"].get(pid)
                if prop is not None and prop["status"] == "proposed":
                    ost.study.session.reject(pid, channel=CHANNEL,
                                             reason="discarded in the browser editor")
            if ost.assistant:
                self._link(ost, {"decision": "discarded", "actor": "owner",
                                 "native_proposal_id": pid})
            self._forget_draft(ost)
            self._reset_draft(ost)
            self._clear_native(ost, "the draft was discarded")
            return 200, {"discarded": pid, **self._view(ost)}

    # ------------------------------------------------------------------ apply
    def apply(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        op_id = body.get("operation_id")
        if not isinstance(op_id, str) or not re.match(r"^[A-Za-z0-9_\-]{8,64}$", op_id):
            raise StudyRouteError(400, "operation_id_required",
                                  "Apply and save needs a client operation ID.")
        with self._held(body) as ost:
            self._writable(ost)
            session, record = ost.study.session, ost.study.record
            pid = body.get("proposal_id")
            prior = record.data["operations"].get(op_id)
            replay = prior is not None and prior.get("outcome") is not None
            if not replay:
                self._no_job(ost, "Apply and save")
            reviewed = record.data["proposals"].get(pid) if isinstance(pid, str) else None
            if (self.require_freshness and body.get("definition") is None
                    and (reviewed or {}).get("tool") != MODEL_TOOL):
                raise StudyRouteError(
                    400, "definition_required",
                    "Apply and save needs the definition displayed with the review. Reload "
                    "the editor; nothing was saved.")
            # same click retried (lost response): the ledger returns the first outcome even
            # though its sequence is no longer newer; a new Apply must be the newest action
            seq = None if replay else self._fresh(ost, body, "Apply and save")
            if replay:
                pass
            elif ost.preview is None or pid != ost.preview["proposal_id"]:
                prop = record.data["proposals"].get(pid) if isinstance(pid, str) else None
                status = prop["status"] if prop else "unknown"
                raise StudyRouteError(
                    409, "proposal_superseded",
                    "This review is no longer current"
                    + (f" (it is {status})" if prop else "")
                    + ". The draft or study changed after it was shown; review the latest "
                    "proposal.", proposal_status=status,
                    current_proposal_id=(ost.preview or {}).get("proposal_id"),
                    saved_revision=session.revision())
            args = {"proposal_id": pid, "expected_revision": body.get("expected_revision"),
                    "candidate_hash": body.get("candidate_hash")}
            if body.get("definition") is not None:
                # 3A.1 R1: the definition displayed with Apply must be the reviewed one
                args["definition"] = copy.deepcopy(body.get("definition"))

            def run() -> dict[str, Any]:
                return self._apply_checked(ost, args, op_id)

            self._advance(ost, seq)
            try:
                outcome = session.ledger(op_id, APPLY_TOOL, args, run)
            except AuthorityError as exc:  # key reuse or an operation in progress
                raise StudyRouteError(409, exc.code, str(exc)) from exc
            except Exception as exc:  # noqa: BLE001 - durable failure: reconcile from disk
                return self._recover(ost, args, op_id, exc)
            if outcome.get("status") != "applied":
                code = outcome.get("code") or outcome.get("status") or "refused"
                raise StudyRouteError(409, str(code), str(outcome.get("message") or code),
                                      saved_revision=session.revision(),
                                      **{k: outcome[k] for k in ("changed",) if k in outcome})
            replayed = bool(outcome.get("replayed_from_ledger"))
            if not replayed:
                self._expire_scope(ost, f"saved {rev_name(outcome['revision'])}")
                if ost.assistant:
                    self._link(ost, {"decision": "applied", "actor": "owner",
                                     "native_proposal_id": pid,
                                     "revision": outcome["revision"],
                                     "approval_id": outcome.get("approval_id"),
                                     "journal_seq": outcome.get("journal_seq")})
                self._forget_draft(ost)
                self._reset_draft(ost)
                self._clear_native(ost, f"{rev_name(outcome['revision'])} was saved")
                ost.reopen_check = self._reopen_check(ost)
            return 200, {"applied": True, "replayed": replayed,
                         "revision": outcome["revision"], "proposal_id": pid,
                         "approval_id": outcome.get("approval_id"),
                         "journal_seq": outcome.get("journal_seq"), **self._view(ost)}

    def _apply_checked(self, ost: OpenStudy, args: dict[str, Any], op_id: str
                       ) -> dict[str, Any]:
        """Re-verify everything under the writer lock, then approve and commit once."""
        from .. import api

        session, record = ost.study.session, ost.study.record
        pid = args["proposal_id"]
        prop = record.data["proposals"].get(pid)
        if prop is None or prop["status"] != "proposed":
            raise AuthorityError("proposal_not_open",
                                 f"the reviewed proposal is {prop['status'] if prop else 'gone'}")
        rev = session.revision()
        if args["expected_revision"] != rev or prop["base_revision"] != rev:
            raise AuthorityError(
                "stale_revision",
                f"the review was made at {rev_name(prop['base_revision'])}; the study is now "
                f"{rev_name(rev)}",
                changed=["revision"])
        if session.current_digest() != prop["base_physical"]:
            raise AuthorityError("stale_basis", "the saved model changed after the review",
                                 changed=["model"])
        if args["candidate_hash"] != prop["after_hash"]:
            raise AuthorityError("candidate_mismatch",
                                 "the candidate sent with Apply is not the reviewed candidate",
                                 changed=["candidate"])
        if "definition" in args and not _same(field_values(args["definition"]),
                                              field_values(prop["args"]["definition"])):
            raise AuthorityError("candidate_mismatch",
                                 "the definition shown with Apply is not the reviewed definition; "
                                 "review the current draft", changed=["definition"])
        cand = from_json(record.get_model(prop["after_hash"]))
        if prop.get("tool") == MODEL_TOOL:
            return self._commit_model(ost, prop, cand, op_id)
        if not prop["changed"]:
            raise AuthorityError("no_change", "the proposal does not change the saved model")
        definition = prop["args"]["definition"]
        norm, issues = pdef.validate_definition(definition)
        if norm is None:
            raise AuthorityError("validation_failed", "the reviewed definition is incomplete")
        with self._build_lock, self._gmsh():
            built = api.build(cand)
            errors = [i for i in api.validate(cand, built) if i.severity == "error"]
            _edges, edge_issues = edge_report(cand, built, norm)
        if errors or edge_issues:
            raise AuthorityError("validation_failed",
                                 "the candidate no longer passes validation; review again")
        return self._commit(ost, prop, op_id)

    def _commit_model(self, ost: OpenStudy, prop: dict[str, Any], cand: Model, op_id: str
                      ) -> dict[str, Any]:
        """Commit a reviewed general model; it may be incomplete, but its geometry must build."""
        from .. import api

        if ost.native.current != ost.native.base_key and (
                physical_digest(ost.native.model_json) != prop["after_physical"]):
            raise AuthorityError("candidate_mismatch", "the draft changed after the review; review "
                                 "it again", changed=["draft"])
        saved_open = revision_unresolved(ost.study.record.data, ost.study.session.revision())
        if not prop["changed"] and prop["args"].get("unresolved") == saved_open:
            raise AuthorityError("no_change", "the proposal does not change the saved model")
        try:
            with self._build_lock, self._gmsh():
                api.build(cand)
        except ThermalFEAError as exc:
            raise AuthorityError("validation_failed", "the geometry of this review cannot be "
                                 f"built: {exc}") from exc
        return self._commit(ost, prop, op_id)

    def _commit(self, ost: OpenStudy, prop: dict[str, Any], op_id: str) -> dict[str, Any]:
        """Grant the one approval of this Apply and commit it."""
        session, record = ost.study.session, ost.study.record
        pid, rev = prop["id"], session.revision()
        appr = authority.grant_approval(record, pid, channel=CHANNEL, analyst="owner",
                                        note=f"Apply and save (operation {op_id})")
        if self.apply_hook is not None:
            self.apply_hook("after_approval")
        out = session.apply(pid, expected_revision=rev)
        seq = next((j["seq"] for j in record.data["journal"] if j.get("proposal_id") == pid),
                   None)
        return {**out, "approval_id": appr["id"], "journal_seq": seq,
                "candidate_hash": prop["after_hash"]}

    # ------------------------------------------------------------------ recovery
    def _recover(self, ost: OpenStudy, args: dict[str, Any], op_id: str,
                 exc: Exception) -> tuple[int, dict[str, Any]]:
        """After a failed Apply: trust only the durable manifest and settle the attempt."""
        log.warning("Apply and save failed (%s); reloading the durable study",
                    type(exc).__name__)
        pid = args["proposal_id"]
        try:
            self._reload(ost)
        except Exception:  # noqa: BLE001 - cannot read the study back: block writes
            ost.needs_reconcile = {"operation_id": op_id, "proposal_id": pid,
                                   "reason": "the study could not be read back"}
            raise StudyRouteError(
                500, "save_uncertain",
                "The save failed and the study could not be read back. No further changes "
                "are allowed until Reconcile succeeds.", reconcile=ost.needs_reconcile) from None
        record = ost.study.record
        committed = any(j.get("proposal_id") == pid for j in record.data["journal"])
        if committed:
            self._expire_scope(ost, f"saved {rev_name(ost.study.session.revision())}")
            self._reset_draft(ost)
            self._clear_native(ost, "a revision was saved")
            ost.reopen_check = self._reopen_check(ost)
            return 200, {"applied": True, "recovered": True,
                         "revision": ost.study.session.revision(), **self._view(ost)}
        try:
            self._settle_failed(ost, pid, op_id, type(exc).__name__)
        except Exception:  # noqa: BLE001
            ost.needs_reconcile = {"operation_id": op_id, "proposal_id": pid,
                                   "reason": "the failed attempt could not be recorded"}
        ost.preview = None
        view = self._view(ost)
        raise StudyRouteError(
            500, "save_failed",
            "The study could not be saved. Nothing was committed: the study is still at the "
            f"saved {rev_name(view['study']['saved_revision'])} and its journal is unchanged. "
            "Review the proposal again, then retry.",
            persisted_revision=view["study"]["saved_revision"],
            journal_count=view["study"]["journal_count"],
            baseline_hash=view["study"]["baseline_hash"],
            recovery=("reloaded the saved revision; the failed review and its approval were "
                      "invalidated" if ost.needs_reconcile is None else
                      "reloaded the saved revision; Reconcile is required"),
            view=view)

    def _reload(self, ost: OpenStudy) -> None:
        """Replace the in-memory study with the durable one (writer lock is kept)."""
        old = ost.study
        fresh = open_study(ost.path, actor="analyst", client="workbench")
        old.close()
        ost.study = fresh

    def _settle_failed(self, ost: OpenStudy, pid: str, op_id: str, error_type: str) -> None:
        with ost.study.record.update() as data:
            prop = data["proposals"].get(pid)
            if prop is not None and prop["status"] == "proposed":
                prop["status"] = "stale"
                prop["stale_reason"] = "the save failed; review again"
            for appr in data["approvals"]:
                if appr["proposal_id"] == pid and not appr["used"]:
                    appr["used"] = True
                    appr["invalidated"] = "save_failed"
            op = data["operations"].get(op_id)
            if op is not None and op.get("outcome") is None:
                data["operations"].pop(op_id)
            data["history"].append({"time": now(), "kind": "workbench_apply_failed",
                                    "proposal_id": pid, "operation_id": op_id,
                                    "error_type": error_type, "committed": False})
        ost.needs_reconcile = None

    def reconcile(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body) as ost:
            self._no_job(ost, "Reconcile")
            pending = ost.needs_reconcile
            if pending is None:
                return 200, {"reconciled": False, **self._view(ost)}
            try:
                self._reload(ost)
                committed = any(j.get("proposal_id") == pending["proposal_id"]
                                for j in ost.study.record.data["journal"])
                if not committed:
                    self._settle_failed(ost, pending["proposal_id"], pending["operation_id"],
                                        "reconciled")
                else:
                    self._expire_scope(ost, "reconciled to a newer saved revision")
                ost.needs_reconcile = None
            except Exception as exc:  # noqa: BLE001
                raise StudyRouteError(500, "reconcile_failed",
                                      "The study still cannot be reconciled. Check the disk "
                                      "and try again.") from exc
            self._reset_draft(ost)
            self._clear_native(ost, "the study was reconciled")
            ost.reopen_check = self._reopen_check(ost)
            return 200, {"reconciled": True, "committed": committed, **self._view(ost)}

    # ------------------------------------------------------------------ assistant
    @staticmethod
    def _auto_problem(ost: OpenStudy, rec: dict[str, Any], rev: int) -> str | None:
        """Why a proposal may not be previewed automatically (3A.2 §4; ``None``: it may)."""
        if rev != 0:
            return "the study already has a saved revision"
        if ost.preview is not None:
            return "another review is already open"
        if ost.draft.get("definition") is not None or ost.native.dirty or ost.recovery:
            return "the study already has a draft"
        if rec.get("question_proposal_count") != 1:
            return "the reply contains more than one proposal"
        if rec.get("question_status") != "answer_ready":
            return "the reply is not a completed answer"
        return None

    def _decision(self, cid: str, apid: str, ost: OpenStudy, **decision: Any) -> None:
        """Record an application or owner decision on a proposal (never blocks the action)."""
        self._log(ost, "decision", conversation_id=cid, proposal_id=apid, **decision)
        if self._decide is None:
            return
        try:
            self._decide(cid, apid, {"time": now(), "study_key": ost.study_id, **decision})
        except Exception:  # noqa: BLE001 - evidence linking never blocks
            log.exception("could not link the decision to the assistant proposal")

    def keep_draft(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The owner keeps their own work instead of a proposal (recorded; nothing changes)."""
        cid, apid = body.get("conversation_id"), body.get("proposal_id")
        with self._held(body) as ost:
            rec = self._lookup(cid, apid) if (self._lookup and isinstance(cid, str)
                                              and isinstance(apid, str)) else None
            if rec is None or rec.get("study_key") != ost.study_id:
                raise StudyRouteError(404, "unknown_proposal",
                                      "That assistant proposal is not in the active "
                                      "conversation.")
            self._decision(cid, apid, ost, decision="kept_owner_draft", actor="owner",
                           reason="the owner kept their own draft")
        return 200, {"kept": True}

    def adopt(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Load one recorded assistant proposal into the review (server-side lookup).

        3A.1 R4: the proposal's server-held provenance must match the study, its saved
        revision and the current assistant scope (lease and conversation context), even
        when the study key matches. A stale proposal stays inspectable as evidence.

        3A.2 §4: ``auto`` marks the application's automatic preview. Its sequence was
        reserved when the owner sent the request, so any later owner action outranks it, and
        :meth:`_auto_problem` rechecks here that the study is still a clean blank Rev0. For an
        owner's explicit choice, ``expected_review`` names the review the browser showed; a
        different one is never replaced.
        """
        auto = body.get("auto") is True
        cid, apid = body.get("conversation_id"), body.get("proposal_id")
        rec = self._lookup(cid, apid) if (self._lookup and isinstance(cid, str)
                                          and isinstance(apid, str)) else None
        if rec is None:
            raise StudyRouteError(404, "unknown_proposal",
                                  "That assistant proposal is not in the active assistant "
                                  "conversation (it may have been replaced by a fresh one). "
                                  "Nothing was loaded.")
        with self._held(body) as ost:
            if rec.get("study_key") != ost.study_id:
                raise StudyRouteError(409, "proposal_other_study",
                                      "That proposal was made for a different study.")
            self._writable(ost)
            self._no_job(ost, "Reviewing a proposal")
            try:
                seq = self._fresh(ost, body, "proposal review")
            except StudyRouteError as exc:
                if auto and exc.code == "stale_draft":
                    self._decision(cid, apid, ost, decision="auto_preview_refused",
                                   actor="application",
                                   reason="a newer owner action already reached the server")
                raise
            rev = ost.study.session.revision()
            scope = ost.assistant_scope
            reason = None
            if rec.get("study_revision") != rev:
                reason = (f"it was made for saved {rev_name(rec.get('study_revision'))}; the "
                          "study is "
                          f"now at {rev_name(rev)}")
            elif scope is None or rec.get("scope_id") != scope["scope_id"]:
                reason = ("it was made in an earlier assistant context (the study was saved, "
                          "taken over or reopened since)")
            elif self._authority is not None:
                # correction C5: the same live authorization as dispatch (conversation,
                # study scope, remote consent bound to the active profile activation)
                live = self._authority(cid)
                if live is not None:
                    reason = f"its assistant authorization is no longer valid ({live[1]})"
            if reason is not None:
                self._decision(cid, apid, ost, decision="refused_stale", actor="application",
                               saved_revision=rev, reason=reason)
                raise StudyRouteError(
                    409, "proposal_stale",
                    f"This proposal can no longer be reviewed: {reason}. It stays in the "
                    f"Agent Inspector as evidence. Ask the assistant again for a proposal on "
                    f"saved {rev_name(rev)}.", proposal_revision=rec.get("study_revision"),
                    saved_revision=rev)
            why = self._auto_problem(ost, rec, rev) if auto else None
            if why is not None:
                self._decision(cid, apid, ost, decision="auto_preview_refused",
                               actor="application", reason=why)
                raise StudyRouteError(409, "auto_preview_refused",
                                      f"The proposal was not previewed automatically: {why}. "
                                      "Your work was kept.")
            current = (ost.preview or {}).get("proposal_id")
            if not auto and "expected_review" in body and body["expected_review"] != current:
                raise StudyRouteError(409, "review_changed",
                                      "The open review changed after this choice was shown; it "
                                      "was kept. Compare again before replacing it.",
                                      current_proposal_id=current)
            earlier = ost.assistant
            typed = rec.get("operations") is not None
            if not typed:
                self._advance(ost, seq)
            ost.assistant = {"proposal_id": apid, "conversation_id": cid,
                             "request_id": rec.get("source_question_id"),
                             "adoption": "automatic" if auto else "owner",
                             "definition": copy.deepcopy(rec.get("definition"))}
            if typed:
                try:
                    status, view = self.adopt_changes(
                        ost, rec, auto=auto, on_newer=body.get("on_newer_draft") is True)
                except StudyRouteError as exc:
                    ost.assistant = earlier
                    self._decision(cid, apid, ost, decision="refused", actor="application",
                                   reason=str(exc))
                    raise
                self._advance(ost, seq)
                self._link(ost, {"decision": "auto_previewed" if auto else "adopted_for_review",
                                 "actor": "application" if auto else "owner"})
                return status, view
            self._link(ost, {"decision": "auto_previewed", "actor": "application",
                             "reason": "one valid proposal, requested in a blank Rev0 study with "
                                       "no owner edits since the request"} if auto else
                       {"decision": "adopted_for_review", "actor": "owner"})
            return self._preview_locked(ost, copy.deepcopy(rec["definition"]),
                                        source="assistant",
                                        built_by="application" if auto else "owner")

    def _link(self, ost: OpenStudy, decision: dict[str, Any]) -> None:
        if not ost.assistant:
            return
        self._log(ost, "decision", conversation_id=ost.assistant["conversation_id"],
                  proposal_id=ost.assistant["proposal_id"], **decision)
        if self._decide is None:
            return
        try:
            self._decide(ost.assistant["conversation_id"], ost.assistant["proposal_id"],
                         {"time": now(), "study_key": ost.study_id, **decision})
        except Exception:  # noqa: BLE001 - linking evidence never blocks the owner's action
            log.exception("could not link the owner decision to the assistant proposal")

    def study_identity(self, handle: str) -> dict[str, Any] | None:
        """``{study_key, saved_revision}`` for an open handle (assistant source context)."""
        ost = self._open.get(handle)
        if ost is None:
            return None
        return {"study_key": ost.study_id, "saved_revision": ost.study.session.revision()}

    def assistant_source(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """An assistant source for this study (needs the editing lease).

        Proposal-only unless the owner's request names ``grants`` (3B): generate the
        inspection mesh, prepare a run and read status, or read one or two selected runs.

        3A.1 R4: the source is bound to a server-held scope (study, saved revision, lease).
        The scope id never reaches the provider; it expires on save, takeover or close.
        """
        with self._held(body) as ost:
            if self._source_factory is None:
                raise StudyRouteError(503, "assistant_unavailable",
                                      "The assistant is not available on this server.")
            self._writable(ost)
            rev = ost.study.session.revision()
            grants = self.scope_grants(ost, body)
            # the permission covers these results, not whatever the run folder holds later
            evidence = self._evidence(ost, [r["run_id"] for r in (grants or {}).get(
                "results") or []])
            if evidence is None or None in evidence.values():
                raise StudyRouteError(409, "run_not_usable",
                                      "A selected run has no verified results in this study.")
            scope = {"scope_id": f"scope-{secrets.token_hex(8)}", "revision": rev,
                     "lease": ost.lease, "created": now(), "grants": grants,
                     "evidence": evidence}
            if ost.assistant_scope is not None:
                self._expire_scope(ost, "a new choice of access replaced it")
            ost.assistant_scope = scope
            ost.scope_expired = None
            _notes, ost.plan_notes = self._plan_notes(ost, ost.plan,
                                                      self._plan_evidence(ost, ost.plan))
            self._log(ost, "permission", event="given", grants=grants, granted_for=rev)
            ident = {"study_key": ost.study_id, "saved_revision": rev,
                     "scope_id": scope["scope_id"], **({"grants": grants} if grants else {})}
        handle = self._source_factory(ident)
        return 200, {"snapshot_handle": handle, "study_key": ident["study_key"],
                     "saved_revision": rev, "grants": grants,
                     "mode": "scoped" if grants else "proposal_only"}

    def scope_problem(self, identity: dict[str, Any]) -> tuple[str, str] | None:
        """Why an engineering assistant scope may no longer be used (``None``: valid).

        Checked by the live controller at authorization, admission and before every
        provider call. Never takes a study lock (no provider I/O happens under one).
        """
        sid = identity.get("scope_id") if isinstance(identity, dict) else None
        with self._lock:
            items = list(self._open.values())
        for ost in items:
            sc = ost.assistant_scope
            if sc is None or sc["scope_id"] != sid:
                continue
            if sc["lease"] != ost.lease:
                break
            if ost.study.session.revision() != sc["revision"]:
                break
            return self._results_problem(ost, sc)
        return ("engineering_scope_expired",
                "The assistant context for this study has expired (a revision was saved, "
                "editing was taken over, the study was closed or shared results no longer pass "
                "verification). Earlier messages stay "
                "available for export; start a fresh conversation to ask about the current "
                "revision. No provider call was made.")

    def _results_problem(self, ost: OpenStudy, sc: dict[str, Any]) -> tuple[str, str] | None:
        """End a scope whose shared results are no longer the verified ones it was given for.

        Its conversation holds numbers read from them and would send them again as history, so
        it does not come back when the files do: the owner gives a new permission. Takes no
        study lock.
        """
        if not (want := sc.get("evidence")):
            return None
        found = self._evidence(ost, want)
        if found is None:  # the record could not be read just now: refuse, but end nothing
            return ("results_not_checked", "The shared results could not be checked just now.")
        lost = [rid for rid, results in want.items() if found[rid] != results]
        if not lost:
            return None
        names = " and ".join(rev_name(r["revision"]) for r in sc["grants"]["results"]
                             if r["run_id"] in lost)
        reason = f"the stored results of {names} no longer pass verification"
        with self._lock:
            if ost.assistant_scope is sc:
                self._expire_scope(ost, reason, results=True)
        return ("engineering_scope_expired",
                f"The assistant context for this study has expired: {reason}. Earlier messages "
                "stay available for export; check the run in Evaluate and start a fresh "
                "conversation. What was sent before cannot be recalled.")

    # ------------------------------------------------------------------ routing
    def routes(self) -> dict[str, Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]]:
        def wrap(name: str, fn: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]
                 ) -> Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]:
            def call(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
                ost = self._open.get(str(body.get("study_handle") or ""))
                try:
                    with message_log().of(ost.study_id if ost else None):
                        return fn(body)
                except StudyRouteError as exc:
                    return exc.status, exc.payload()
                except ThermalFEAError as exc:
                    return 400, {"error_code": getattr(exc, "code", "model_error"),
                                 "error": str(exc)}
                except Exception:
                    if name in ("apply", "run/submit"):
                        raise  # no reply: the page treats the outcome as unknown and checks it
                    log.exception("study route %s failed", name)
                    return 500, {"error_code": "internal_error", "error":
                                 "The server could not complete this request. The reason is in "
                                 "the server log."}
            return call

        out = {f"/api/study/{name}": wrap(name, fn)
               for name, fn in (self.native_routes() | self.plan_routes()).items()}
        out.update({f"/api/study/{name}": wrap(name, fn) for name, fn in (
            ("list", self.list_studies), ("create", self.create), ("reopen", self.reopen),
            ("close", self.close), ("state", self.state), ("check", self.check),
            ("preview", self.preview), ("discard", self.discard), ("apply", self.apply),
            ("reconcile", self.reconcile), ("adopt", self.adopt),
            ("keep-draft", self.keep_draft), ("results", self.results),
            ("assistant", self.assistant_source), ("mesh", self.generate_mesh),
            ("mesh/view", self.mesh_view), ("run/prepare", self.run_prepare),
            ("run/submit", self.run_submit), ("run/status", self.run_status),
            ("run/cancel", self.run_cancel), ("run/limits", self.set_limits),
            ("field", self.field), ("probe", self.probe),
            ("boundary", self.boundary))})
        return out
