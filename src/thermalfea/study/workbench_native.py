"""General native-model editing, files, results and exports of an editor study (3C).

:class:`NativeModelRoutes` extends the study service with the HTTP contract of
``docs/3c/architecture.md``. It adds no second model, solver or authority: a draft step uses
:mod:`thermalfea.study.native_ops`, a review is a native proposal that only the owner's Apply
commits, and every result is read again from a verified run of the open study.
"""

from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.assets import ASSET_PREFIX, resolve_file
from ..core.errors import ModelError, ThermalFEAError
from ..core.units import UnitSettings
from ..model.compare import model_changes
from ..model.model import Model
from ..model.serialize import from_json, to_json
from ..solver.step_data import require_aligned
from . import native_exports as nex
from . import native_files as nf
from . import native_mesh as nmesh
from . import native_ops, run_identity
from . import native_results as nres
from . import native_tools as ntools
from . import native_view as nview
from . import plate_definition as pdef
from . import workbench_results as wres
from .jobs import results_path
from .native_draft import NativeDraft
from .native_plots import items_from_plots, plots_from_items
from .record import SUFFIX, StudyRecord, _atomic_write_text, now, physical_digest
from .revision_label import rev_name
from .workbench_compare import input_changes
from .workbench_messages import message_log, run_messages
from .workbench_operations import StudyRouteError

if TYPE_CHECKING:
    from .workbench_study import OpenStudy

log = logging.getLogger(__name__)

MODEL_TOOL = "workbench_model"
VIEWS_FILE = "views.json"
MAX_LOAD_GROUPS = 60
#: Display units of a study started here: drawings are usually dimensioned in millimeters.
NEW_STUDY_UNITS = {"length": "mm", "area": "mm^2", "angle": "deg"}
#: Decoded size of one upload (the HTTP body is a third larger).
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
MAX_UPLOAD_BODY = 90 * 1024 * 1024
#: One edit or export request (long tables, chart series).
MAX_EDIT_BODY = 8 * 1024 * 1024
MAX_PLOTS = 200
_FEATURE = re.compile(r"operation '([^']+)'")
_BLANK_BOX = [0.0, 0.0, 0.1, 0.1]
#: Model changes listed for one run (the desktop's out-of-date notice shows as many).
MAX_CHANGES = 20
#: Results that may start a continuation: complete, or cancelled with valid stored steps.
CONTINUABLE = ("complete", "cancelled")
_FIELD_OPTIONS = {"averaging", "parts"}


_MISSING_FILE = re.compile(re.escape(nf.UNRESOLVED) + r"([^'\"]+)")


def _blank_drawing(model: Model) -> dict[str, Any]:
    return {"bbox_m": list(_BLANK_BOX), "axisymmetric": model.axisymmetric, "points": [],
            "curves": [], "surfaces": [], "entities": {}, "symbols": [], "paths": [],
            "construction": []}


def _unresolved_rows(model: Model, unresolved: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for key, entry in unresolved.items():
        where, _, name = key.rpartition("/")
        out.append({"key": key, "address": where, "field": name,
                    "label": f"{nview.object_label(model, where)}: {entry.get('label', name)}",
                    "message": entry.get("message", "enter a value"), "text": entry.get("text")})
    return out


def revision_unresolved(data: dict[str, Any], revision: int) -> dict[str, dict[str, Any]]:
    """Entries left open in a saved revision (stored with its reviewed proposal)."""
    entry = run_identity.baseline_revisions(data).get(revision) or {}
    prop = (data.get("proposals") or {}).get(entry.get("proposal_id")) or {}
    return copy.deepcopy((prop.get("args") or {}).get("unresolved") or {})


class NativeModelRoutes:
    """Mixin for :class:`thermalfea.study.workbench_study.WritableStudyService`."""

    # ----------------------------------------------------------------- draft state
    def _new_native(self, ost: OpenStudy) -> None:
        """A clean draft of the saved revision (nothing on disk is touched)."""
        model, rev = ost.study.session.snapshot()
        ost.native = NativeDraft(to_json(model), rev,
                                 revision_unresolved(ost.study.record.data, rev))
        ost.recovery = NativeDraft.stored(ost.path)

    def _store_draft(self, ost: OpenStudy) -> None:
        try:
            ost.native.save(ost.path)
            ost.draft_problem = None
        except OSError as exc:
            log.warning("the draft could not be stored: %s", exc)
            ost.draft_problem = ("The unfinished draft could not be stored on disk; it exists "
                                 "only in this session.")

    def _forget_draft(self, ost: OpenStudy) -> None:
        NativeDraft.forget_stored(ost.path)
        ost.recovery = None

    def _changed(self, ost: OpenStudy, reason: str = "the draft changed") -> None:
        """After any draft step: the open review, mesh and prepared run no longer apply."""
        self._supersede_preview(ost, reason)
        self._clear_native(ost, reason)
        ost.draft = {"definition": None,
                     "source": "direct" if ost.native.dirty else "saved"}
        self._store_draft(ost)

    def _presentation(self, ost: OpenStudy) -> dict[str, Any]:
        """Display units, named plots and load groups of this study (never physics)."""
        return self._read_views(ost.path / VIEWS_FILE)

    @staticmethod
    def _read_views(path: Path) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text("utf-8")) if path.is_file() else {}
        except (OSError, ValueError):
            data = {}
        return {"units": dict(data.get("units") or {}), "plots": list(data.get("plots") or []),
                "load_groups": list(data.get("load_groups") or [])}

    def _load_groups(self, ost: OpenStudy) -> dict[str, list[str]]:
        return {g["name"]: list(g["loads"]) for g in self._presentation(ost)["load_groups"]}

    def load_groups(self, ost: OpenStudy, model: Model) -> list[dict[str, Any]]:
        """Every load group with the members this model has (a removed load can come back)."""
        named = {f"load:{b.uid}": b for b in model.bcs}
        return [{"name": name, "loads": [
            {"address": a, "label": named[a].name, "active": bool(named[a].active)}
            for a in native_ops.group_members(model, uids)]}
            for name, uids in self._load_groups(ost).items()]

    def model_load_groups(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Name, change or dissolve a collection of existing loads (owner; presentation only).

        Membership never changes a load, the saved model or a result. What a group does to its
        loads is the operation ``edit_loads``: a draft step that is reviewed and approved.
        """
        action = body.get("action")
        with self._held(body) as ost:
            self._writable(ost)
            data, model = self._presentation(ost), ost.native.model()
            groups, name = data["load_groups"], str(body.get("name") or "").strip()
            hit = next((g for g in groups if g["name"] == name), None)
            if action not in ("create", "change", "delete"):
                raise StudyRouteError(400, "invalid_action", "Unknown action.")
            if (hit is None) != (action == "create"):
                raise StudyRouteError(409, "group_name", f"There is no load group {name!r}."
                                      if hit is None else f"The load group {name!r} exists.")
            if action == "delete":
                data["load_groups"] = [g for g in groups if g is not hit]
            else:
                new = str(body.get("new_name", name) or "").strip()
                try:
                    new = native_ops._name(new, "load group")
                    uids = list(dict.fromkeys(
                        model.bcs[native_ops.load_index(model, str(a))].uid
                        for a in body.get("loads") or []))
                except ModelError as exc:
                    raise StudyRouteError(422, "invalid_group", str(exc)) from exc
                if not uids:
                    raise StudyRouteError(422, "invalid_group", "Choose at least one load.")
                if any(g["name"] == new and g is not hit for g in groups):
                    raise StudyRouteError(409, "group_name", f"The load group {new!r} exists.")
                if hit is None:
                    if len(groups) >= MAX_LOAD_GROUPS:
                        raise StudyRouteError(413, "too_many_groups", "There are too many groups.")
                    groups.append({"name": new, "loads": uids})
                else:  # members this draft does not have (removed loads) stay for Undo
                    here = {b.uid for b in model.bcs}
                    hit.update(name=new, loads=uids + [u for u in hit["loads"] if u not in here])
            _atomic_write_text(ost.path / VIEWS_FILE,
                               json.dumps(data, indent=1, sort_keys=True))
            return 200, {"model": self._payload(ost)}

    def _units(self, ost: OpenStudy, model: Model) -> UnitSettings:
        chosen = self._presentation(ost)["units"]
        known = vars(model.display_units)
        return UnitSettings(**{**known, **{k: v for k, v in chosen.items() if k in known}})

    def _which(self, ost: OpenStudy, which: Any) -> tuple[Model, dict[str, Any], str]:
        """A fresh model copy with display units, its open entries and a content key."""
        if which == "saved":
            model, rev = ost.study.session.snapshot()
            open_ = revision_unresolved(ost.study.record.data, rev)
            key = f"saved:{rev}:{physical_digest(to_json(model))}"
        elif which in (None, "draft"):
            model, open_, key = ost.native.model(), ost.native.unresolved, ost.native.current
        else:
            raise StudyRouteError(400, "invalid_model", "Choose the draft or the saved model.")
        model.display_units = self._units(ost, model)
        return model, open_, key

    def _build(self, model: Model) -> Any:
        """Build under the locks already held by the caller."""
        from .. import api

        return api.build(model)

    def model_payload(self, model: Model, unresolved: dict[str, dict[str, Any]], *,
                      last: dict[str, Any] | None = None,
                      names: dict[str, str] | None = None) -> dict[str, Any]:
        """Everything the page draws and lists for one model. Takes the build locks."""
        keys = list(unresolved)
        built, build = None, {"ok": True, "error": None, "feature": None}
        drawing, cover, plan = _blank_drawing(model), None, None
        with self._build_lock, self._gmsh():
            if model.geometry:
                try:
                    built = self._build(model)
                except ThermalFEAError as exc:
                    hit = _FEATURE.search(str(exc))
                    build = {"ok": False, "error": str(exc),
                             "feature": f"geometry:{hit.group(1)}" if hit else None}
                    drawing = {**(last or drawing), "stale": True}
            found = nview.issues(model, built, unresolved)
            if built is not None:
                drawing = nview.drawing(model, built)
                cover = nview.coverage(model, built)
                plan = nmesh.plan(model, built)
        issues = found["issues"]
        if not build["ok"]:
            issues = [{"severity": "error", "code": "geometry-failed", "message": build["error"],
                       "address": build["feature"], "stage": "geometry",
                       "remedy": "Correct this feature. The drawing shows the last geometry that "
                                 "could be built."}, *issues]
        if plan is not None:
            for r in plan["rules"]:
                if r["status"] in ("overridden", "missing") and r["kind"] != "global":
                    issues.append({
                        "severity": "warning", "code": "mesh-rule-" + r["status"],
                        "message": f"Mesh rule on {r['label']} ({r['text']}): {r['reason']}",
                        "address": r["address"], "stage": "mesh",
                        "remedy": "Change the rule or the target that overrides it."})
        initial = model.initial_condition
        if initial.kind == "from_results" and (initial.results_path or "").startswith(
                nf.UNRESOLVED):  # validation does not open the file: say it before a solve fails
            issues.insert(0, {
                "severity": "error", "code": "file-missing", "address": "initial:settings",
                "message": f"The results file '{initial.results_path}' with the starting "
                           "temperatures is missing.", "stage": "analysis",
                "remedy": "Choose the file again or set another starting temperature."})
        issues = nf.named(issues, names or {})
        for i in issues:  # a file the upload could not bring along: say its name, not the marker
            lost = _MISSING_FILE.search(i["message"])
            if lost:
                i["missing_file"] = lost.group(1)
                i["message"] = i["message"].replace(nf.UNRESOLVED, "")
        if build["error"]:
            build["error"] = nf.named(build["error"], names or {}).replace(nf.UNRESOLVED, "")
        errors = sum(i["severity"] == "error" for i in issues)
        return {
            "name": model.name, "analysis": model.analysis, "units": vars(model.display_units),
            "tree": nf.named(nview.tree(model, keys, issues, built),
                             {**(names or {}), nf.UNRESOLVED: ""}),
            "drawing": drawing, "issues": issues,
            "errors": errors, "warnings": len(issues) - errors, "coverage": cover,
            "unresolved": _unresolved_rows(model, unresolved), "build": build,
            "mesh_plan": plan,
        }

    def _payload(self, ost: OpenStudy, which: Any = "draft") -> dict[str, Any]:
        which = which or "draft"
        model, unresolved, key = self._which(ost, which)
        stamp = (key, json.dumps(vars(model.display_units), sort_keys=True))
        hit = ost.payloads.get(which)
        if hit is None or hit[0] != stamp:
            body = self.model_payload(model, unresolved, last=ost.last_drawing,
                                      names=nf.asset_names(ost.path / "assets"))
            if body["build"]["ok"]:
                ost.last_drawing = body["drawing"]
            hit = (stamp, body)
            ost.payloads[which] = hit
        undo, redo = ost.native.labels()
        return {**copy.deepcopy(hit[1]), "which": which,
                "load_groups": self.load_groups(ost, model),
                "revision": ost.study.session.revision(),
                "base_revision": ost.native.base_revision, "dirty": ost.native.dirty,
                "undo": undo, "redo": redo, "recovery": copy.deepcopy(ost.recovery),
                "draft_problem": ost.draft_problem, "corrections": ost.native.corrections(),
                "version": ost.native.version}

    def native_summary(self, ost: OpenStudy) -> dict[str, Any]:
        """Small draft facts for the study view (no build)."""
        undo, redo = ost.native.labels()
        return {"dirty": ost.native.dirty, "version": ost.native.version, "undo": undo,
                "redo": redo, "base_revision": ost.native.base_revision,
                "blank": not ost.native.model_json.get("geometry"),
                "problem": ost.draft_problem,
                "unresolved": len(ost.native.unresolved), "recovery": copy.deepcopy(ost.recovery)}

    # ----------------------------------------------------------------- model routes
    def model_view(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body, lease=False) as ost:
            return 200, {"model": self._payload(ost, body.get("which"))}

    def model_object(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Editable fields of one object, with the saved value beside a pending one."""
        with self._held(body, lease=False) as ost:
            where = str(body.get("address") or "")
            model, unresolved, _key = self._which(ost, body.get("which"))
            out = nf.named(nview.properties(model, where, model.display_units, list(unresolved)),
                           {**nf.asset_names(ost.path / "assets"), nf.UNRESOLVED: ""})
            entries = {k.rpartition("/")[2]: v for k, v in unresolved.items()
                       if k.rpartition("/")[0] == where}
            saved: dict[str, Any] = {}
            if body.get("which") in (None, "draft") and ost.native.dirty:
                base, rev = ost.study.session.snapshot()
                base.display_units = model.display_units
                try:
                    if rev:
                        saved = {f["name"]: f.get("value")
                                 for f in nview.properties(base, where)["fields"]}
                except ModelError:
                    saved = {}
                out["is_new"] = not saved
            for f in out["fields"]:
                if f["name"] in entries:
                    f["entry"] = entries[f["name"]]
                if f["name"] in saved and saved[f["name"]] != f.get("value"):
                    f["saved_value"] = saved[f["name"]]
            return 200, out

    def model_entity(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body, lease=False) as ost:
            dim, tag = body.get("dim"), body.get("tag")
            if not isinstance(dim, int) or not isinstance(tag, int):
                raise StudyRouteError(400, "invalid_entity", "Choose a point, boundary or part.")
            model, _open, _key = self._which(ost, body.get("which"))
            with self._build_lock, self._gmsh():
                built = self._build(model)
                return 200, nview.entity_facts(model, built, dim, tag)

    def _editable(self, ost: OpenStudy, body: dict[str, Any], what: str) -> None:
        self._writable(ost)
        if ost.recovery is not None:
            raise StudyRouteError(409, "recovery_pending", "This study has unfinished work from an "
                                  "earlier session. Continue it or discard it first.",
                                  recovery=copy.deepcopy(ost.recovery))
        self._advance(ost, self._fresh(ost, body, what))

    def _asset(self, ost: OpenStudy) -> Callable[[str], dict[str, Any]]:
        """Lookup of a file the owner uploaded, or a stored run of this study, by server id."""
        def find(asset_id: str) -> dict[str, Any]:
            folder = ost.path / "assets"
            if str(asset_id).startswith("run:"):
                run_id = str(asset_id)[4:]
                res = self._open_run(ost, run_id)
                data = Path(res.path).read_bytes()
                name = f"{hashlib.sha256(data).hexdigest()[:32]}.tfea.h5"
                folder.mkdir(exist_ok=True)
                if not (folder / name).is_file():
                    _copy_file(Path(res.path), folder / name)
                return {"path": ASSET_PREFIX + name, "name": f"run {run_id}", "format": "results"}
            try:
                path = nf.asset_path(folder, str(asset_id))
            except ModelError:
                shared = nf.asset_path(self._uploads(), str(asset_id))
                folder.mkdir(exist_ok=True)
                path = folder / shared.name
                _copy_file(shared, path)
                nf.remember_name(folder, path.name, nf.asset_names(self._uploads()).get(
                    path.name, path.name))
            suffix = "".join(path.suffixes[-2:]) if path.name.endswith(".tfea.h5") else path.suffix
            fmt = {".step": "step", ".stp": "step", ".brep": "brep", ".dxf": "dxf",
                   ".tfea.h5": "results"}.get(suffix.lower(), suffix.lstrip("."))
            return {"path": ASSET_PREFIX + path.name, "format": fmt,
                    "name": nf.asset_names(folder).get(path.name, path.name)}
        return find

    def edit_draft(self, ost: OpenStudy, operations: Any, *, label: str, actor: str = "owner",
                   strict: bool = False, source: dict[str, Any] | None = None
                   ) -> dict[str, Any]:
        """One draft step for the owner or an adopted proposal. Study lock held."""
        try:
            with self._build_lock, self._gmsh():
                return ost.native.apply(operations, label=label, actor=actor, build=self._build,
                                        asset=self._asset(ost), strict=strict, source=source,
                                        load_groups=self._load_groups(ost))
        except native_ops.OperationError as exc:
            raise StudyRouteError(422, exc.code, str(exc), operation_index=exc.index,
                                  op=exc.op) from exc

    def model_edit(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        operations = body.get("operations")
        with self._held(body) as ost:
            if isinstance(operations, list) and operations and all(
                    isinstance(o, dict) and o.get("op") == "set_units" for o in operations):
                return self._display_units(ost, operations)
            self._editable(ost, body, "edit")
            before = ost.native.version
            out = self.edit_draft(ost, operations, label=str(body.get("label") or "Edit"))
            if ost.native.version != before:
                self._changed(ost)
            return 200, {**out, "model": self._payload(ost)}

    def _display_units(self, ost: OpenStudy, operations: list[dict[str, Any]]
                       ) -> tuple[int, dict[str, Any]]:
        """Display units are presentation: no draft step, no change of physics or results."""
        model, _open, _key = self._which(ost, "draft")
        ctx = native_ops.OpContext(model, self._build)
        try:
            native_ops.apply_operations(ctx, operations)
        except native_ops.OperationError as exc:
            raise StudyRouteError(422, exc.code, str(exc), operation_index=exc.index,
                                  op=exc.op) from exc
        view = self._presentation(ost)
        view["units"] = dict(vars(model.display_units))
        _atomic_write_text(ost.path / VIEWS_FILE, json.dumps(view, indent=1, sort_keys=True))
        return 200, {"results": [{"op": "set_units", "address": "model:settings",
                                  "label": "Units"}],
                     "notes": [{"text": "Only the display changed; stored values are SI."}],
                     "changed": False, "model": self._payload(ost)}

    def _history_step(self, body: dict[str, Any], name: str) -> tuple[int, dict[str, Any]]:
        with self._held(body) as ost:
            self._editable(ost, body, name)
            step = getattr(ost.native, name)()
            if name == "undo" and step.actor == "assistant" and ost.assistant:
                self._link(ost, {"decision": "undone", "actor": "owner"})
                ost.assistant = None
            self._changed(ost)
            return 200, {"step": step.label, "model": self._payload(ost)}

    def model_undo(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self._history_step(body, "undo")

    def model_redo(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self._history_step(body, "redo")

    def model_restore(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Bring an earlier saved revision into the draft (a new revision needs review)."""
        with self._held(body) as ost:
            self._editable(ost, body, "restore")
            data, rev = ost.study.record.data, body.get("revision")
            entry = run_identity.baseline_revisions(data).get(rev) if isinstance(
                rev, int) else None
            if entry is None:
                raise StudyRouteError(404, "unknown_revision",
                                      "This study has no such saved revision.")
            changed = ost.native.put(ost.study.record.get_model(entry["model_hash"]),
                                     revision_unresolved(data, rev),
                                     label=f"Restore {rev_name(rev)}",
                                     source={"restored_revision": rev})
            if changed:
                self._changed(ost, f"{rev_name(rev)} was restored into the draft")
            return 200, {"changed": changed, "model": self._payload(ost)}

    def variants(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Named alternatives of this study: list, keep one, or bring one into the draft.

        A variant never replaces the saved baseline and is not solved on its own here: bring it
        into the draft, review and save it as a revision, then run that revision.
        """
        action = body.get("action", "list")
        with self._held(body) as ost:
            session, data = ost.study.session, ost.study.record.data
            if action == "create":
                self._writable(ost)
                name = str(body.get("name") or "").strip()
                if not re.fullmatch(r"[A-Za-z0-9 _\-.()]{1,60}", name):
                    raise StudyRouteError(400, "invalid_name", "Use letters, digits, spaces and "
                                          "_-.() (at most 60 characters).")
                if name in data["variants"]:
                    raise StudyRouteError(409, "name_used", f"A variant {name!r} already exists.")
                draft = body.get("from") == "draft"
                if draft and ost.native.unresolved:
                    raise StudyRouteError(409, "draft_incomplete", "Enter the open values before "
                                          "keeping this draft as a variant.")
                if not draft and not session.revision():
                    raise StudyRouteError(409, "not_saved", "Save a revision first, or keep the "
                                          "draft as a variant.")
                session.create_variant(
                    name, description=str(body.get("description") or "")[:400],
                    content=ost.native.model_json if draft else None)
            elif action == "open":
                self._editable(ost, body, "variant")
                var = data["variants"].get(str(body.get("name")))
                if var is None:
                    raise StudyRouteError(404, "unknown_variant", "This study has no such variant.")
                if ost.native.put(ost.study.record.get_model(var["model_hash"]), {},
                                  label=f"Use variant {var['name']}",
                                  source={"variant": var["name"]}):
                    self._changed(ost, "a variant was brought into the draft")
            elif action != "list":
                raise StudyRouteError(400, "invalid_action", "Choose list, create or open.")
            base = to_json(session.snapshot()[0])
            units = self._units(ost, ost.native.model())
            rows = [{"name": v["name"], "description": v.get("description"),
                     "source_revision": v["source_revision"], "created": v["created"],
                     "changes": model_changes(
                         base, ost.study.record.get_model(v["model_hash"]), units)}
                    for v in ost.study.record.data["variants"].values()]
            return 200, {"variants": rows, "model": self._payload(ost)}

    def result_checks(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Native findings of one run and any independent analytical reference that applies."""
        from . import checks
        from .methods import refcheck

        def read(ost: OpenStudy, run_id: str) -> dict[str, Any]:
            res = self._open_run(ost, run_id)
            run = ost.study.record.data["runs"][run_id]
            references = []
            for method in ("series_slabs", "counterflow_entu"):
                try:
                    references.append(refcheck.check(method, res.model, res))
                except (ThermalFEAError, KeyError, ValueError, IndexError):
                    continue  # the method does not describe this model
            return {"result": {"findings": checks.run_findings(run, run.get("energy_balance")),
                               "references": references},
                    "source": self.result_source(ost, run_id)}
        return self._read(body, read)

    def model_recover(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """The owner's choice about unfinished work of an earlier session."""
        choice = body.get("choice")
        if choice not in ("continue", "discard"):
            raise StudyRouteError(400, "invalid_choice", "Choose to continue or discard the draft.")
        with self._held(body) as ost:
            self._writable(ost)
            if ost.recovery is None:
                raise StudyRouteError(409, "nothing_to_recover", "There is no unfinished draft.")
            self._advance(ost, self._fresh(ost, body, "recovery"))
            if choice == "continue":
                try:
                    ost.native.recover(ost.path)
                except (ThermalFEAError, OSError, ValueError, KeyError, TypeError) as exc:
                    raise StudyRouteError(422, "draft_unreadable", "The unfinished draft cannot be "
                                          f"read ({exc}). The saved revision is unchanged. Discard "
                                          "the draft to continue editing.") from exc
                ost.recovery = None
                self._changed(ost, "unfinished work was continued")
            else:
                self._forget_draft(ost)
            ost.study.record.event("workbench_draft_" + choice + "d", channel="workbench",
                                   revision=ost.study.session.revision())
            return 200, {"model": self._payload(ost)}

    def model_relink(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Point an imported feature or initial field at an uploaded file."""
        with self._held(body) as ost:
            self._editable(ost, body, "relink")
            info = self._asset(ost)(str(body.get("asset") or ""))
            where = str(body.get("address") or "")
            linked = nf.relink(ost.native.model(), where, ost.path / info["path"])
            data = json.loads(json.dumps(to_json(linked)).replace(
                json.dumps(str(ost.path / info["path"]))[1:-1], info["path"]))
            ost.native.put(data, ost.native.unresolved, label=f"Choose the file of {where}",
                           source={"asset": info["name"]})
            self._changed(ost)
            return 200, {"model": self._payload(ost)}

    def catalog(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return 200, {"operations": native_ops.catalog()}

    # ----------------------------------------------------------------- review
    def model_review(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Show the whole draft as one change of the saved revision (nothing is saved)."""
        with self._held(body) as ost:
            self._editable(ost, body, "review request")
            self._no_job(ost, "Review")
            return self.review_draft(ost)

    def review_draft(self, ost: OpenStudy, *, built_by: str = "owner"
                     ) -> tuple[int, dict[str, Any]]:
        """Record one consequential proposal for the draft. Study lock held."""
        session = ost.study.session
        self._clear_native(ost, "a review was opened")
        base_model, rev = session.snapshot()
        payload = self._payload(ost, "draft")
        data = copy.deepcopy(ost.native.model_json)
        open_ = ost.native.unresolved
        if not ost.native.dirty:
            self._supersede_preview(ost, "the draft matches the saved revision")
            return 200, {"ok": False, "issues": [{
                "field": None, "code": "no_change", "severity": "info",
                "message": f"The draft matches saved {rev_name(rev)}; nothing to save."
                if rev else "The study is still blank; add geometry first."}], **self._view(ost)}
        steps = [{"label": s.label, "actor": s.actor, "time": s.time, "operations": s.operations,
                  "source": s.source} for s in ost.native.undo_steps]
        assisted = next((s for s in reversed(ost.native.undo_steps) if s.actor == "assistant"),
                        None)
        origin: dict[str, Any] = {"input": "assistant" if assisted else "direct",
                                  "built_by": built_by}
        if assisted:
            origin.update({k: assisted.source.get(k) for k in (
                "proposal_id", "conversation_id", "request_id", "adoption")})
            origin["owner_corrections"] = ost.native.corrections()

        def mutate(m: Model) -> None:
            m.__dict__.update(vars(from_json(copy.deepcopy(data))))

        # Building the saved model also finds the members of its rules, which a saved or imported
        # file need not hold: only then can a change of members be told from a missing list.
        saved_fp = self._reference_changes(base_model, ost.native.model())
        base_json = to_json(base_model)
        prop = session.propose(
            tool=MODEL_TOOL, args={"steps": steps, "unresolved": open_, "origin": origin},
            title="Create the model" if rev == 0 else f"Revise the model ({rev_name(rev)})",
            mutate=mutate, cls="consequential",
            reason="the owner reviews and approves every saved revision in the browser editor",
            targets=[], assumptions=[], resolved_base=base_json)
        problems = [i for i in payload["issues"] if i["severity"] == "error"]
        blocked = not payload["build"]["ok"]
        touched = nview.touched(base_model, ost.native.model())
        same_text = not prop["changed"] and open_ != revision_unresolved(
            ost.study.record.data, rev)
        ost.preview = {
            "kind": "model", "proposal_id": prop["id"], "digest": prop["digest"],
            "candidate_hash": prop["after_hash"], "candidate_physical": prop["after_physical"],
            "base_revision": prop["base_revision"], "base_physical": prop["base_physical"],
            "title": prop["title"],
            "changes": model_changes(base_json, data, payload_units(payload)),
            "added": _added_values(payload["tree"]),
            "changed": prop["changed"], "impact": prop["impact"], "issues": payload["issues"],
            "open_items": len(problems), "solve_ready": not problems,
            "blocking": blocked or not (prop["changed"] or same_text),
            "blocking_reason": payload["build"]["error"] if blocked else None,
            "unchanged": not prop["changed"], "unresolved": payload["unresolved"],
            "touched": touched, "before": self._before(base_model, touched),
            "selections": nview.rule_changes(base_model, ost.native.model(), touched,
                                             (payload["drawing"] or {}).get("selections")),
            "references": saved_fp, "steps": [{k: s[k] for k in ("label", "actor", "time")}
                                              for s in steps],
            "assumptions": [], "origin": origin, "coverage": payload["coverage"],
            "invalidates": [{"run_id": r["run_id"], "revision": r["revision"]}
                            for r in self._runs(ost) if r["current"]],
            "authority": prop["authority"],
        }
        if ost.assistant:
            self._link(ost, {"decision": "previewed", "actor": built_by,
                             "native_proposal_id": prop["id"], "base_revision": rev,
                             "owner_corrections": ost.native.corrections()})
        return 200, {"ok": True, **self._view(ost)}

    def _before(self, model: Model, touched: list[str]) -> dict[str, Any] | None:
        """The saved model as Review draws it behind the draft: shown values of the conditions
        and, when the geometry changed, its boundary lines and extent [m]."""
        if not model.geometry:
            return None
        with self._build_lock, self._gmsh():
            try:
                shown = nview.drawing(model, self._build(model))
            except ThermalFEAError:
                return None
        moved = any(where.startswith("geometry:") for where in touched)
        return {"values": {s["object"]: s.get("value", "") for s in shown["symbols"]},
                "bbox_m": shown["bbox_m"] if moved else None,
                "curves": [c["points"] for c in shown["curves"]] if moved else []}

    def _reference_changes(self, before: Model, after: Model) -> list[dict[str, Any]]:
        """Named sets whose members or size change with this review (lost targets first)."""
        def members(model: Model) -> dict[str, dict[str, Any]]:
            if not model.geometry:
                return {}
            built = self._build(model)
            out = {}
            for name, s in model.selections.items():
                tags = nmesh._tags(model, built, name, (0, 1, 2))
                size = sum(float(built.entities(s.dim)[t].measure) for t in tags) if s.dim else None
                out[name] = {"dim": s.dim, "count": len(tags), "measure": size}
            return out

        with self._build_lock, self._gmsh():
            try:
                old, new = members(before), members(after)
            except ThermalFEAError:
                return []
        rows = []
        for name, a in old.items():
            b = new.get(name)
            used = native_ops.users_of(after, name) if b else native_ops.users_of(before, name)
            if b is None:
                rows.append({"selection": name, "change": "removed", "before": a, "after": None,
                             "used_by": used})
            elif b["count"] == 0 < a["count"]:
                rows.append({"selection": name, "change": "lost", "before": a, "after": b,
                             "used_by": used})
            elif (a["count"], round((a["measure"] or 0.0) * 1e12)) != (
                    b["count"], round((b["measure"] or 0.0) * 1e12)):
                rows.append({"selection": name, "change": "resized", "before": a, "after": b,
                             "used_by": used})
        order = {"lost": 0, "removed": 1, "resized": 2}
        return sorted(rows, key=lambda r: order[r["change"]])

    # ----------------------------------------------------------------- tools
    def tool_route(self, name: str) -> Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]:
        def call(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            units = None
            if body.get("study_handle"):
                ost = self._get(body, lease=False)
                with ost.lock:
                    units = self._which(ost, "draft")[0].display_units
            if name == "materials":
                return 200, ntools.materials_library(units, self._user_library())
            if name == "fluids":
                return 200, ntools.fluids_library(units)
            if name == "correlations":
                return 200, ntools.correlations()
            if name == "units":
                return 200, ntools.units_info(units)
            if name == "convert":
                return 200, ntools.convert(body.get("value"), str(body.get("quantity")),
                                           str(body.get("from")), str(body.get("to")),
                                           difference=bool(body.get("difference")))
            if name == "function":
                return self._preview_function(body, units)
            spec = body.get("spec")
            if not isinstance(spec, dict):
                raise StudyRouteError(400, "invalid_spec", "Choose a correlation and its inputs.")
            result = ntools.htc(spec, units)
            return 200, {"result": result, "load": ntools.as_load(
                spec, result, load_type=body.get("load_type"),
                selection=str(body.get("selection") or ""))}
        return call

    def _preview_function(self, body: dict[str, Any], units: UnitSettings | None
                          ) -> tuple[int, dict[str, Any]]:
        box = None
        if body.get("study_handle"):
            ost = self._get(body, lease=False)
            box = (ost.last_drawing or {}).get("bbox_m")
        wanted = body.get("variables")
        try:
            return 200, ntools.preview_function(
                body.get("function"), body.get("quantity"),
                [str(v) for v in wanted] if isinstance(wanted, list) else None,
                units or UnitSettings(), box)
        except ModelError as exc:
            return 422, {"error_code": "invalid_value", "error": str(exc)}

    def messages(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Native messages of this study's requests, and the stored log of its runs."""
        ost = self._get(body, lease=False)
        after = body.get("after")
        records = message_log().records(ost.study_id, after if isinstance(after, int) else 0)
        stored = StudyRecord.open(ost.path)
        runs = [m for rid, run in (stored.data.get("runs") or {}).items()
                for m in run_messages(stored.run_dir(rid), run.get("revision"))]
        return 200, {"records": records, "runs": runs,
                     "last": max([r["seq"] for r in records], default=after or 0)}

    def _user_library(self) -> Path | None:
        from ..materials import library

        return library.user_library_path()

    def library_save(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Copy one material of the draft into the owner's own library (owner action)."""
        from ..materials import library

        with self._held(body) as ost:
            model, _open, _key = self._which(ost, "draft")
            name = str(body.get("material") or "").partition(":")[2]
            if name not in model.materials:
                raise StudyRouteError(404, "unknown_material", "That material is not in the model.")
            solids, fluids = library.load_user_library()
            if name in solids and body.get("replace") is not True:
                raise StudyRouteError(409, "name_used", f"Your library already has {name!r}. "
                                      "Confirm to replace it.")
            entry = copy.deepcopy(model.materials[name])
            entry.source = None
            library.save_user_library({**solids, name: entry}, fluids)
            return 200, {"saved": name}

    def library_remove(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Remove one solid from the owner's own library; models keep their copies."""
        from ..materials import library

        with self._held(body):
            name = str(body.get("name") or "")
            solids, fluids = library.load_user_library()
            if name not in solids:
                raise StudyRouteError(404, "unknown_material",
                                      "Your library has no material with that name.")
            library.save_user_library({k: v for k, v in solids.items() if k != name}, fluids)
            return 200, {"removed": name}

    # ----------------------------------------------------------------- results
    def _open_run(self, ost: OpenStudy, run_id: Any) -> Any:
        """The results of one run of this study, verified for this reading."""
        from .. import api

        record = StudyRecord.open(ost.path)
        run = (record.data.get("runs") or {}).get(run_id) if isinstance(run_id, str) else None
        if run is None:
            raise wres.RunUnusable(str(run_id), ["this study has no run with that identifier"])
        c = run_identity.classify_run(record.data, run, record=record)
        if not c["solution_available"]:
            raise wres.RunUnusable(run_id, [r for r in c["reasons"]
                                            if not r.startswith("solved Rev")]
                                   or ["the stored results are not usable"])
        path = results_path(record, run)
        assert path is not None  # verified above
        res = api.Results(path)
        if res.run_id != run.get("results_run_id"):
            raise wres.RunUnusable(run_id, ["the results file changed while it was being read"])
        return res

    def result_source(self, ost: OpenStudy, run_id: str) -> dict[str, Any]:
        run = ost.study.record.data["runs"][run_id]
        cls = run_identity.classify_run(ost.study.record.data, run, record=ost.study.record)
        return {"kind": "run", "run_id": run_id, "revision": cls["revision"],
                "binding": cls["binding"], "current": cls["current"],
                "results_run_id": run.get("results_run_id"), "case_hash": run.get("case_hash"),
                "continued_from": run.get("continued_from"), "evidence": cls["evidence"]}

    def result_route(self, fn: str) -> Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]:
        """``result/<fn>``: one native reading of one verified run (two for ``compare``)."""
        def call(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            asset = body.get("asset")
            if asset is not None:
                res = self._imported_results(body, str(asset))
                return 200, {"result": read_result(fn, res, body, res.display_units),
                             "eligible": True, "source": {
                                 "kind": "imported file", "asset": str(asset),
                                 "note": "Read from an uploaded file. It is not a run of a study "
                                         "here and was not verified."}}
            if fn == "compare":
                return self._compare(body)
            if body.get("partial") is True:
                return self._partial(fn, body)

            def read(ost: OpenStudy, run_id: str) -> dict[str, Any]:
                res = self._open_run(ost, run_id)
                units = self._units(ost, res.model or Model())
                return {"result": read_result(fn, res, body, units),
                        "source": self.result_source(ost, run_id)}
            return self._read(body, read)
        return call

    def _partial(self, fn: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """A reading of the stored steps of a cancelled run; never a solution of a revision."""
        from .. import api

        ost = self._get(body, lease=False)
        record, run_id = StudyRecord.open(ost.path), body.get("run_id")
        run = (record.data.get("runs") or {}).get(run_id) if isinstance(run_id, str) else None
        if run is None:
            raise StudyRouteError(400, "invalid_run", "Choose a run from this study's list.")
        why = run_identity.check_partial(record, run)
        if why:
            return 200, {"eligible": False, "run_id": run_id, "reasons": why}
        path = results_path(record, run)
        assert path is not None  # checked above
        res = api.Results(path)
        end = float(res.times[-1])
        return 200, {"eligible": True, "partial": True, "result": read_result(
            fn, res, body, self._units(ost, res.model or Model())), "source": {
                "kind": "cancelled run", "run_id": run_id, "revision": run.get("revision"),
                "last_time_s": end, "steps": int(res.n_steps),
                "note": f"Cancelled at t = {end:g} s. These stored steps are not a finished "
                        f"solution of {rev_name(run.get('revision'))}."}}

    def result_changes(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """What differs between the model a run solved and the current draft."""
        ost = self._get(body, lease=False)
        with ost.lock:
            record, run_id = ost.study.record, body.get("run_id")
            run = record.data["runs"].get(run_id) if isinstance(run_id, str) else None
            if run is None or not run.get("case_hash"):
                raise StudyRouteError(400, "invalid_run", "Choose a run from this study's list.")
            model, _open, _key = self._which(ost, "draft")
            solved = record.get_model(run["case_hash"])
        rows = model_changes(solved, to_json(model), model.display_units)
        return 200, {"run_id": run_id, "revision": run.get("revision"), "current": not rows,
                     "changes": rows[:MAX_CHANGES], "more": max(0, len(rows) - MAX_CHANGES)}

    def _compare(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        ids = body.get("run_ids")
        if not isinstance(ids, list) or len(ids) != 2:
            raise StudyRouteError(400, "two_runs_required", "Choose a baseline and a comparison.")

        def read(ost: OpenStudy, _rid: str) -> dict[str, Any]:
            a, b = self._open_run(ost, ids[0]), self._open_run(ost, ids[1])
            args = {k: body[k] for k in ("quantity", "steps", "probes", "loads")
                    if body.get(k) is not None}
            args.setdefault("loads", None)  # every heat rate either run has
            units = self._units(ost, b.model or Model())
            result = nres.compare(a, b, units=units, **_compare_args(args))
            for side, run_id in zip(("baseline", "comparison"), ids, strict=True):
                result[side]["run_id"] = run_id  # the study's run, not the name of its file
            return {"result": result,
                    "input_differences": input_changes(
                        ost.study.record, ids[0], ids[1], units)[:MAX_CHANGES],
                    "baseline": self.result_source(ost, ids[0]),
                    "comparison": self.result_source(ost, ids[1])}
        status, out = self._read({**body, "run_id": ids[1]}, read)
        return status, out

    def result_views(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Named plots: presentation settings with the run they were made from."""
        action = body.get("action") or "list"
        with self._held(body, lease=action != "list") as ost:
            data = self._presentation(ost)
            plots = data["plots"]
            raw = body.get("view") if isinstance(body.get("view"), dict) else {}
            name, kind = str(raw.get("name") or "").strip()[:80], str(raw.get("kind") or "")[:40]
            if action != "list":
                if not name:
                    raise StudyRouteError(400, "name_required", "Enter a name for the plot.")
                same = [p for p in plots if p["name"] == name and p["kind"] == kind]
                if action == "save":
                    settings = raw.get("settings") or {}
                    if len(json.dumps(settings)) > 64_000 or (
                            not same and len(plots) >= MAX_PLOTS):
                        raise StudyRouteError(413, "plot_too_large", "This plot cannot be saved.")
                    entry = {"name": name, "kind": kind, "settings": settings, "saved": now()}
                    plots = [p for p in plots if p not in same] + [entry]
                elif action == "delete":
                    plots = [p for p in plots if p not in same]
                elif action == "rename":
                    new = str(raw.get("new_name") or "").strip()[:80]
                    if not new or not same or any(
                            p["name"] == new and p["kind"] == kind for p in plots):
                        raise StudyRouteError(409, "rename_refused",
                                              "Enter a name that no other plot uses.")
                    same[0]["name"] = new
                else:
                    raise StudyRouteError(400, "invalid_action", "Unknown action.")
                data["plots"] = plots
                _atomic_write_text(ost.path / VIEWS_FILE,
                                   json.dumps(data, indent=1, sort_keys=True))
            return 200, {"views": plots}

    # ----------------------------------------------------------------- exports
    def export_route(self, kind: str) -> Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]:
        def call(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
            if kind == "ffmpeg":
                return 200, nex.ffmpeg_status()
            if kind in ("model", "model_schema1", "portable"):
                return self._export_model(kind, body)

            def make(ost: OpenStudy, run_id: str) -> dict[str, Any]:
                res = self._open_run(ost, run_id)
                source = self.result_source(ost, run_id)
                units = self._units(ost, res.model or Model())
                with tempfile.TemporaryDirectory(prefix="tfea-export-") as folder:
                    rec = _export(kind, res, folder, body, run_id, units)
                    data = Path(rec["path"]).read_bytes()
                return {"file": _file(rec["name"], rec["media_type"], data),
                        "trace": {**rec["trace"], "revision": source["revision"],
                                  "binding": source["binding"], "case_hash": source["case_hash"]},
                        "notes": []}
            return self._read(body, make)
        return call

    def _export_model(self, kind: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        with self._held(body, lease=False) as ost:
            title = re.sub(r"[^A-Za-z0-9_\-]+", "-", str(
                ost.study.record.data.get("title") or "study")).strip("-") or "study"
            rev = ost.study.session.revision()
            trace = {"study_key": ost.study_id, "revision": rev, "exported": now()}
            if kind == "portable":
                with tempfile.TemporaryDirectory(prefix="tfea-export-") as folder:
                    out = Path(folder) / f"{title}.zip"
                    manifest = nf.export_portable(
                        ost.path, out, include_results=bool(body.get("include_results")),
                        asset_roots=(ost.path / "assets",))
                    data = out.read_bytes()
                notes = [f"Not included: {x}" for x in manifest["missing_assets"]]
                return 200, {"file": _file(f"{title}.zip", "application/zip", data),
                             "trace": {**trace, "entries": len(manifest["entries"])},
                             "notes": notes}
            which = body.get("which") or ("saved" if rev else "draft")
            model, unresolved, _key = self._which(ost, which)
            loads = {k.partition("/")[0] for k in unresolved if k.startswith("load:")}
            notes = []
            for load in model.bcs:
                if f"load:{load.uid}" in loads and load.active:
                    load.active = False
                    notes.append(f"{load.name} has an open entry and is exported suppressed")
            others = [k for k in unresolved if not k.startswith("load:")]
            if others:
                notes.append("Open entries that the file cannot carry: " + ", ".join(others))
            model.result_items, lost = items_from_plots(self._presentation(ost)["plots"])
            notes += lost
            if groups := self._load_groups(ost):
                notes.append("The file cannot carry the load groups: " + ", ".join(groups))
            write = nf.schema1_model_bytes if kind == "model_schema1" else nf.compatible_model_bytes
            data, more = write(model, nf.asset_names(ost.path / "assets"))
            return 200, {"file": _file(f"{title}.tfea", "application/json", data),
                         "trace": {**trace, "model": which}, "notes": [*notes, *more]}

    # ----------------------------------------------------------------- files
    def _uploads(self) -> Path:
        return self.root / "_uploads"

    def upload(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate and store one uploaded file under a server-chosen name."""
        name, text = body.get("name"), body.get("data_base64")
        if not isinstance(name, str) or not isinstance(text, str):
            raise StudyRouteError(400, "file_required", "Choose a file.")
        if len(text) > MAX_UPLOAD_BYTES * 4 // 3 + 8:
            raise StudyRouteError(413, "file_too_large", "The file is larger than 64 MB.")
        try:
            data = base64.b64decode(text, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise StudyRouteError(400, "unreadable_upload", "The upload is damaged.") from exc
        folder = self._uploads()
        if body.get("study_handle"):
            with self._held(body) as ost:
                folder = ost.path / "assets"
        with self._build_lock, self._gmsh():
            asset = nf.inspect_upload(name, data, folder)
        return 200, {"asset": {**asset, "id": asset["asset_id"], "format": asset["kind"],
                               "unresolved": asset["summary"]["dependencies"]}}

    def _asset_file(self, body: dict[str, Any], asset_id: str) -> Path:
        if body.get("study_handle"):
            ost = self._get(body, lease=False)
            try:
                return nf.asset_path(ost.path / "assets", asset_id)
            except ModelError:
                pass
        return nf.asset_path(self._uploads(), asset_id)

    def _imported_results(self, body: dict[str, Any], asset_id: str) -> Any:
        from .. import api

        path = self._asset_file(body, asset_id)
        if not path.name.endswith(".h5"):
            raise StudyRouteError(400, "not_results", "That file holds no results.")
        nf._check_h5(path)
        require_aligned(path)
        return api.Results(path)

    def geometry_preview(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        path = self._asset_file(body, str(body.get("asset") or ""))
        fmt = {".stp": "step"}.get(path.suffix, path.suffix.lstrip("."))
        with self._build_lock, self._gmsh():
            out = nf.geometry_preview(path, fmt, float(body.get("scale") or 1.0))
        # the stored copy is named by its content; that name means nothing to the owner
        out["error"] = out["error"] and out["error"].replace(path.name, "the file")
        out["warnings"] = [w.replace(path.name, "the file") for w in out["warnings"]]
        return 200, out

    def examples(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return 200, {"examples": nf.examples()}

    def files_inspect(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Look at an uploaded model or results file without creating anything."""
        path = self._asset_file(body, str(body.get("asset") or ""))
        results = None
        if path.name.endswith(".h5"):
            res = self._imported_results(body, path.name)
            model, results = res.model, nres.info(res)
            if model is None:
                return 200, {"model": None, "results": results}
        elif path.suffix == ".tfea":
            model, _source = nf.read_model(path.read_bytes(), path.name)
        else:
            raise StudyRouteError(400, "nothing_to_inspect",
                                  "Open a copy of a study archive to look inside it.")
        return 200, {"model": {**self.model_payload(model, {}), "which": "file", "revision": None,
                               "dirty": False, "undo": [], "redo": [], "recovery": None},
                     "results": results}

    def new_from(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Create a new study here from a blank, a template, an example, a file or a study."""
        source, key = body.get("source"), str(body.get("id") or body.get("asset") or "")
        title = str(body.get("title") or "").strip()
        assets: Path | None = None
        label, facts = "", {"kind": source}
        model: Model | None = None
        if source == "blank":
            model = Model(name=title or "Untitled",
                          analysis="axisymmetric" if body.get("analysis") == "axisymmetric"
                          else "planar")
        elif source == "plate":
            norm, _issues = pdef.validate_definition(copy.deepcopy(pdef.PLATE_TEMPLATE))
            assert norm is not None
            model, _targets = pdef.build_plate_model(norm)
            model.name = title or "Plate study"
            label = "Start from the plate template"
        elif source == "example":
            model, label = nf.load_example(key), f"Start from example {key}"
            facts["example"] = key
        elif source == "study":
            match = [p for p, d in self._scan() if d["study_id"] == key]
            if not match:
                raise StudyRouteError(404, "unknown_study", "No study here has that key.")
            record = StudyRecord.open(match[0])
            rev = run_identity.current_revision(record.data)
            if not rev:
                raise StudyRouteError(409, "not_saved", "That study has no saved revision yet.")
            model = from_json(record.get_model(
                run_identity.baseline_revisions(record.data)[rev]["model_hash"]))
            title = title or f"{record.data.get('title')} copy"[:60]
            label, assets = f"Copy of {rev_name(rev)}", match[0] / "assets"
            facts.update(study_key=key, revision=rev)
        elif source == "asset":
            path = self._asset_file(body, key)
            facts["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            facts["name"] = str(body.get("name") or path.name)[:120]
            if path.suffix == ".zip":
                return self._import_study(path, title, facts)
            if path.name.endswith(".h5"):
                model = self._imported_results(body, path.name).model
                if model is None:
                    raise StudyRouteError(422, "no_model", "These results contain no model.")
                for _address, owner, attr in nf._external_links(model):
                    setattr(owner, attr, nf.UNRESOLVED + nf._basename(getattr(owner, attr)))
            else:
                model, _facts = nf.read_model(path.read_bytes(), path.name)
            label = "Open an editable copy"
        else:
            raise StudyRouteError(400, "invalid_source", "Choose what to start from.")
        title = title or re.sub(r"[^A-Za-z0-9 _\-\.\(\)]+", " ", model.name).strip()[:60]
        status, view = self.create({"title": title or "Study"})
        ost = self._open[view["study"]["handle"]]
        with ost.lock:
            if source not in ("blank", "plate"):  # a copy keeps the display units it came with
                views: dict[str, Any] = {"units": {},
                                         "plots": plots_from_items(model.result_items)}
                model.result_items = []  # from here on they are named plots of this study
                if source == "study":
                    own = self._read_views(match[0] / VIEWS_FILE)
                    views["units"] = own["units"]  # its runs stay behind, its plots come along
                    views["plots"] += [{**p, "settings": {**p["settings"], "run_ids": []}}
                                       for p in own["plots"]]
                    views["load_groups"] = own["load_groups"]
                _atomic_write_text(ost.path / VIEWS_FILE, json.dumps(views))
            if assets is not None and assets.is_dir():
                shutil.copytree(assets, ost.path / "assets", dirs_exist_ok=True)
            if label or model.analysis != "planar":
                from ..model.identity import ensure_ids

                ensure_ids(model)
                ost.native.put(to_json(model), {}, label=label or "New axisymmetric model",
                               source=facts)
                self._changed(ost, "the study was started from a source")
            ost.study.record.event("workbench_source", channel="workbench", started_from=facts)
            return status, {"lease": ost.lease, **self._view(ost)}

    def _import_study(self, path: Path, title: str, facts: dict[str, Any]
                      ) -> tuple[int, dict[str, Any]]:
        """Unpack a portable study into this folder as a separate study."""
        from .workbench_study import ORIGIN

        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / f"imported-{secrets.token_hex(4)}{SUFFIX}"

        def own(data: dict[str, Any]) -> None:
            """Give the copy its own identity before it appears in the studies folder."""
            data["imported_from"] = {**facts, "study_key": data["study_id"], "time": now()}
            data["study_id"] = f"study-{secrets.token_hex(6)}"
            if title:
                data["title"] = title
            data["workbench"] = {**(data.get("workbench") or {}), "origin": ORIGIN}
            data["history"].append({"time": now(), "kind": "workbench_imported",
                                    "channel": "workbench", "sha256": facts["sha256"]})

        made = nf.import_portable(path.read_bytes(), target, adopt=own)
        folder = Path(made["path"])
        try:
            status, view = self._open_path(folder, take_over=False)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)  # made by this request; the file remains
            raise
        return status, {**view, "missing_assets": made["missing_assets"]}

    # ----------------------------------------------------------------- draft mesh preview
    def model_mesh(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Mesh the unsaved draft for a look (memory only, never used by a run)."""
        from .. import api

        with self._held(body) as ost:
            model, _open, key = self._which(ost, "draft")
            plan = self._payload(ost)["mesh_plan"]
            if plan is None:
                raise StudyRouteError(409, "no_geometry", "There is no geometry to mesh.")
            if plan["too_large"]:
                raise StudyRouteError(413, "mesh_too_large", plan["too_large"])
        try:
            with self._build_lock, self._gmsh():
                built = self._build(model)
                summary = nmesh.inspect(api.mesh(model, built), model, built)
        except ThermalFEAError as exc:
            raise StudyRouteError(422, "mesh_failed", f"The mesh could not be generated: {exc}. "
                                  "Nothing was changed.") from exc
        with ost.lock:
            if ost.native.current != key:
                raise StudyRouteError(409, "mesh_superseded", "The draft changed while this mesh "
                                      "was generated; the mesh was discarded.")
        arrays = summary.pop("arrays")
        return 200, {"kind": "draft preview", "mesh": summary, "arrays": arrays,
                     "note": "Mesh of the unsaved draft, in memory only. A run always meshes the "
                             "saved revision itself."}

    def native_routes(self) -> dict[str, Callable[[dict[str, Any]], tuple[int, dict[str, Any]]]]:
        routes: dict[str, Any] = {
            "model": self.model_view, "model/object": self.model_object,
            "model/entity": self.model_entity, "model/edit": self.model_edit,
            "model/undo": self.model_undo, "model/redo": self.model_redo,
            "model/review": self.model_review, "model/restore": self.model_restore,
            "model/recover": self.model_recover, "model/relink": self.model_relink,
            "model/load-groups": self.model_load_groups,
            "model/mesh": self.model_mesh, "variants": self.variants,
            "result/checks": self.result_checks,
            "result/changes": self.result_changes, "catalog": self.catalog,
            "tools/library-save": self.library_save,
            "tools/library-remove": self.library_remove, "result/views": self.result_views,
            "files/upload": self.upload, "files/geometry-preview": self.geometry_preview,
            "files/examples": self.examples, "files/new-from": self.new_from,
            "files/inspect": self.files_inspect,
        }
        routes["messages"] = self.messages
        for name in ("materials", "fluids", "correlations", "units", "htc", "convert",
                     "function"):
            routes[f"tools/{name}"] = self.tool_route(name)
        for name in RESULT_READS:
            routes[f"result/{name}"] = self.result_route(name)
        for name in ("nodal_csv", "vtu", "contour_image", "vector_image", "chart_image",
                     "chart_csv", "report_html", "animation", "model", "model_schema1", "portable",
                     "ffmpeg"):
            routes[f"export/{name}"] = self.export_route(name)
        return routes


# --------------------------------------------------------------------- native reads
RESULT_READS = ("info", "field", "mesh", "vectors", "probe", "nodal_probe", "path", "history",
                "heat_flows", "contacts", "energy", "films", "streams", "stream_curves", "network",
                "part_temperatures", "compare", "summary")


def _copy_file(source: Path, target: Path) -> None:
    """Copy beside the target, then move into place: a partial copy never has the final name."""
    part = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        shutil.copy2(source, part)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def _added_values(tree: dict[str, Any]) -> dict[str, str]:
    """Values of the objects behind the "Added load X" lines of a review.

    The person who approves a new load reads its size there, not only its name.
    """
    nouns = {"materials": "material", "parts": "part", "loads": "load", "contacts": "contact"}
    return {f"Added {nouns[g['key']]} {n['label']}": n["summary"]
            for g in tree["groups"] if g["key"] in nouns
            for n in g["children"] if n["address"] and n["summary"]}


def payload_units(payload: dict[str, Any]) -> UnitSettings:
    return UnitSettings(**payload["units"])


def _file(name: str, media_type: str, data: bytes) -> dict[str, Any]:
    return {"name": name, "media_type": media_type, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "data_base64": base64.b64encode(data).decode("ascii")}


def _compare_args(args: dict[str, Any]) -> dict[str, Any]:
    if "steps" in args:
        args["steps"] = tuple(args["steps"])
    return args


def read_result(fn: str, res: Any, body: dict[str, Any], units: UnitSettings) -> Any:
    """One native reading, with only the arguments that reading takes."""
    import inspect as pyinspect

    if fn == "mesh":
        return nres.mesh_arrays(res.mesh)
    read = getattr(nres, fn)
    allowed = pyinspect.signature(read).parameters
    names = [n for n in allowed if n not in ("res", "units")]
    alias = {"x": "x_m", "y": "y_m", "name": "stream"}
    args = {}
    for n in names:
        if n == "step":
            args[n] = body.get("step")
            continue
        for key in (n, alias.get(n, n)):
            if body.get(key) is not None:
                args[n] = body[key]
                break
    if "units" in allowed:
        args["units"] = units
    try:
        return read(res, **args)
    except (TypeError, ValueError, KeyError) as exc:
        raise ModelError(f"the request could not be read: {exc}") from exc


def _reading_series(res: Any, body: dict[str, Any], units: UnitSettings
                    ) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Chart series and axis labels of a path or history reading, in display units."""
    if body["reading"] not in ("path", "history"):
        raise ModelError("a chart shows a path or a history")
    got = read_result(body["reading"], res, body, units)
    if body["reading"] == "history":
        return [{"label": s["name"], "x": got["times"], "y": s["values"],
                 "x_unit": got["time_unit"], "y_unit": s["unit"]} for s in got["series"]], {
                     "x_label": "Time", "y_label": "Value"}
    many = len(got["series"]) > 1
    return [{"label": f"t = {s['time']['value']:g} {s['time']['unit']}" if many
             else got["label"], "x": got["x"], "y": s["values"], "x_unit": got["axis_unit"],
             "y_unit": got["unit"]} for s in got["series"]], {
                 "x_label": got["axis_label"], "y_label": got["label"]}


def _export(kind: str, res: Any, folder: str, body: dict[str, Any], run_id: str,
            units: UnitSettings) -> dict[str, Any]:
    """One native export with only the options that format takes."""
    import inspect as pyinspect

    fn = getattr(nex, kind)
    allowed = pyinspect.signature(fn).parameters
    skip = {"results", "folder", "series", "run_id", "units"}
    args = {n: body[n] for n in allowed if n not in skip and body.get(n) is not None}
    if "units" in allowed:
        args["units"] = units
    if "run_id" in allowed:
        args["run_id"] = run_id
    if "series" in allowed:
        series = body.get("series") or []
        if body.get("reading"):  # a chart named by its reading: the numbers come from the run
            series, labels = _reading_series(res, body, units)
            args = {**{k: v for k, v in labels.items() if k in allowed}, **args}
        return fn(folder, series, results=res, **args)
    return fn(res, folder, **args)


__all__ = ["MODEL_TOOL", "NativeModelRoutes", "RESULT_READS", "read_result", "resolve_file",
           "revision_unresolved"]
