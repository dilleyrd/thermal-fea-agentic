"""Automated Investigation Runner for the Workbench (2C.0.3).

Sends an owner-reviewed, frozen plan of literal prompts sequentially through the normal live
controller and packages the canonical investigation exports for human review. It automates
sending and collection only: no grading, judging, ranking, expected answers, retries,
fallback models or generated follow-ups.

Execution reuses :class:`LiveWorkbenchController` unchanged (prompt construction, history
projection, transport, tool loop, intent, accounting, evidence and exports). Each run uses
its own worker controller that shares the server's usage ledgers, unknown-charge advisory,
profile store and single-flight dispatch gate, so the owner's manual chat, draft, profile
and conversation are untouched and every real call is accounted exactly once. While a run
holds the gate reservation, manual questions are refused with an explanation.

Artifacts are written under a server-controlled output root (never the static web root) in
unique run directories; the browser downloads one ZIP through an authorized route that
resolves server-issued run IDs only.
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .record import _atomic_write_text, digest, new_id
from .revision_label import rev_name
from .workbench_agents import (
    AgentListStore,
    CatalogFetcher,
    ModelInputError,
    default_agent_list_path,
    parse_model_input,
)
from .workbench_analytical import ELIGIBLE_SAMPLE_KEYS, build_tool_catalog_snapshot
from .workbench_events import validate_references
from .workbench_export import (
    INSTRUCTION_VERSION,
    render_investigation_markdown,
    validate_investigation_export,
)
from .workbench_fixture import execution_path_view
from .workbench_inspection import INSPECTION_INSTRUCTION_VERSION
from .workbench_live import (
    _PROMPT_SHA256,
    CachedSnapshot,
    LiveWorkbenchController,
    SnapshotCache,
    _context_disclosure,
)
from .workbench_profiles import (
    CorruptProfileStoreError,
    ProfileConflictError,
    ProfileStore,
    ProfileValidationError,
    _check_safe_text,
    build_profile_snapshot,
    settings_fingerprint,
    unsupported_settings,
    utc_now_iso,
    validate_profile_settings,
)
from .workbench_sharing import build_share_preview
from .workbench_suites import SuiteConflictError, SuiteStore, SuiteValidationError

log = logging.getLogger(__name__)

BATCH_SCHEMA = "thermalfea-investigation-batch/1"
PLAN_SCHEMA = "thermalfea-investigation-plan/1"
PROMPTS_SCHEMA = "thermalfea-batch-prompts/1"
MODES = ("continuous", "independent")
MAX_REPETITIONS = 20
MAX_PLAN_PROFILES = 8
MAX_PLANNED_QUESTIONS = 500
RUN_SNAPSHOT_TTL_S = 12 * 3600.0
RUN_RETENTION = 20
_MAX_PLANS = 16
_MAX_RUNS = 16
_RUN_DIR_RE = re.compile(r"^\d{8}T\d{6}Z-run-[A-Za-z0-9_-]+$")
_RUN_ID_RE = re.compile(r"^run-[0-9a-f]{8}$")
_MEMBER_RE = re.compile(
    r"^(manifest\.json|prompts\.json|execution-summary\.md|"
    r"runs/p\d{3}/r\d{3}(/q\d{3})?/investigation\.(json|md))$"
)

#: Operational slot outcomes (what happened, never how good the reply was).
OUTCOMES = ("completed", "returned_incomplete", "failed", "interrupted", "unattempted")
_COMPLETED = ("answer_ready", "clarification_needed")

#: 2C.2A.1: shown when a loaded-source question set has no imported model or study to use.
NO_LOADED_SOURCE = (
    "No imported model or study is loaded in this Workbench. Start it with "
    "--model <file>.tfea or --study <folder>.tfstudy, open the Workbench, then reopen "
    "Investigations. A built-in wall is never used in its place."
)
FRESH_WORKER_NOTE = (
    "Each investigation conversation starts fresh in its own worker. No manual chat history, "
    "manually selected results or manual sharing approval is used, changed or carried over; "
    "a profile that includes selected earlier results starts with none."
)


def _same_loaded_source(a: CachedSnapshot, b: CachedSnapshot) -> bool:
    """Two loads present the same content: equal physical digest and study revision.

    (The projection digest includes the per-load snapshot ID, so it differs on every load.)
    """
    if a.inspection is None or b.inspection is None:
        return False
    return (a.inspection.index.physical_digest == b.inspection.index.physical_digest
            and a.revision == b.revision)


def _simulated_prefix(view: dict[str, Any]) -> str:
    """WB-44 disclosure prefix; never claims network isolation from the transport alone."""
    if view["key"] == "offline_fixture":
        return ("SIMULATED: the offline fixture answers on this computer; no request is sent "
                "to OpenRouter. ")
    if view["key"] == "simulated_test_provider":
        return ("SIMULATED: a scripted test provider answers on this computer; no request is "
                "sent to OpenRouter. Selected models are not credited for its replies. ")
    return ""


def source_label(source: dict[str, Any]) -> str:
    """Short factual label of a plan source for summaries (no file name or path)."""
    if source.get("kind") == "loaded":
        rev = source.get("revision")
        return (f"loaded {source.get('source_kind')} snapshot {source.get('snapshot_id')}"
                + (f" {rev_name(rev)}" if rev is not None else ""))
    return f"sample {source.get('sample_key')}"


def default_runner_output_root() -> Path:
    """``%APPDATA%\\ThermalFEA\\investigation-runs`` (or XDG config) for local run folders."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else (Path.home() / "AppData" / "Roaming")
        return root / "ThermalFEA" / "investigation-runs"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg) if xdg else (Path.home() / ".config")
    return root / "thermalfea" / "investigation-runs"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_text(path: Path, text: str) -> None:
    _atomic_write_text(path, text)


# ---------------------------------------------------------------------------
# Plan model
# ---------------------------------------------------------------------------


@dataclass
class Slot:
    index: int
    profile_index: int
    repetition: int
    prompt_index: int
    prompt_id: str
    conversation_key: str
    outcome: str = "unattempted"
    status: str | None = None
    termination: str | None = None
    error_code: str | None = None
    error: str | None = None
    request_id: str | None = None
    conversation_id: str | None = None
    local_question_number: int | None = None
    started_at_utc: str | None = None
    finished_at_utc: str | None = None
    elapsed_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Run:
    run_id: str
    plan: dict[str, Any]
    run_dir: Path
    slots: list[Slot]
    worker: LiveWorkbenchController
    handle: str
    lock: threading.Lock = field(default_factory=threading.Lock)
    state: str = "running"  # running | completed | stopped | halted
    reason: str | None = None
    message: str | None = None
    stop_requested: bool = False
    current_slot: int | None = None
    current_request_id: str | None = None
    current_cancel: threading.Event | None = None
    started_at_utc: str = field(default_factory=utc_now_iso)
    started_mono: float = field(default_factory=time.monotonic)
    finished_at_utc: str | None = None
    wall_ms: float | None = None
    conversations: dict[str, dict[str, Any]] = field(default_factory=dict)
    package: dict[str, Any] = field(
        default_factory=lambda: {"status": "pending", "validation_errors": [], "files": []}
    )
    thread: threading.Thread | None = None

    def execution_ended(self) -> bool:
        """Execution outcome only (questions); caller holds ``lock``."""
        return self.state != "running"

    def package_settled(self) -> bool:
        """WB-46: the package reached complete, partial or failed; caller holds ``lock``."""
        return self.package.get("status") in PACKAGE_SETTLED

    def finished(self) -> bool:
        """WB-46 completion predicate: execution ended AND the package settled.

        The single rule behind ``terminal`` for changed, unchanged, reattached and reopened
        status replies, retention and run bookkeeping. Caller holds ``lock``.
        """
        return self.execution_ended() and self.package_settled()


#: WB-46: package states after which the browser stops polling.
PACKAGE_SETTLED = ("complete", "partial", "failed")


def _conversation_key(mode: str, p: int, r: int, q: int) -> str:
    base = f"runs/p{p:03d}/r{r:03d}"
    return f"{base}/q{q:03d}" if mode == "independent" else base


def build_slots(plan: dict[str, Any]) -> list[Slot]:
    """Profile order, then repetition, then prompt order (identical for both modes)."""
    slots: list[Slot] = []
    mode = plan["mode"]
    for pi, _prof in enumerate(plan["profiles"], start=1):
        for r in range(1, plan["repetitions"] + 1):
            for qi, prompt in enumerate(plan["prompts"], start=1):
                slots.append(Slot(
                    index=len(slots) + 1,
                    profile_index=pi,
                    repetition=r,
                    prompt_index=qi,
                    prompt_id=prompt["id"],
                    conversation_key=_conversation_key(mode, pi, r, qi),
                ))
    return slots


def _slot_counts(slots: list[Slot]) -> dict[str, int]:
    """Operational outcome counts plus WB-37 reply categories, without double counting.

    ``completed`` keeps its meaning (a reply was recorded: answer or clarification). The
    disjoint display categories are ``answers`` + ``clarifications`` + ``incomplete``
    (returned incomplete, failed, interrupted) = ``processed``; ``unattempted`` and
    ``running`` are not processed.
    """
    counts = {o: sum(1 for s in slots if s.outcome == o) for o in OUTCOMES}
    clar = sum(
        1 for s in slots if s.outcome == "completed" and s.status == "clarification_needed"
    )
    incomplete = counts["returned_incomplete"] + counts["failed"] + counts["interrupted"]
    return counts | {
        "running": sum(1 for s in slots if s.outcome == "running"),
        "planned": len(slots),
        "answers": counts["completed"] - clar,
        "clarifications": clar,
        "incomplete": incomplete,
        "processed": counts["completed"] + incomplete,
    }


def _record_execution(run: Run, slot: dict[str, Any], q: dict[str, Any]) -> dict[str, Any]:
    """WB-38: who executed a recorded question, separate from the profile that was selected.

    Invocation-level ``execution_mode`` wins when present; legacy records without it fall
    back to the run's plan mode and say so.
    """
    invs = q.get("invocations") or []
    paths = {i.get("execution_path") for i in invs} - {None}
    modes = {i.get("execution_mode") for i in invs} - {None}
    plan_path = (run.plan.get("execution_path") or {}).get("key")
    if len(paths) == 1:
        path = next(iter(paths))
        basis = "invocation_records"
    elif paths:
        path = "unknown"  # mixed paths inside one question are never merged into one label
        basis = "invocation_records (mixed execution paths)"
    elif modes:  # 2C.0.4-2C.2A.1 records: "live" was also written for injected transports
        transports = {i.get("transport") for i in invs} - {None}
        if "simulated" in modes:
            path = "offline_fixture"
        elif transports == {"openrouter_https"}:  # 2C.2A transport field: real HTTPS
            path = "live_openrouter"
        else:
            path = "unknown"
        basis = "invocation_records (legacy, execution mode and transport only)"
    else:
        path = plan_path or ("offline_fixture" if run.plan.get("execution_mode") == "simulated"
                             else "unknown")
        basis = "run_plan (legacy record without invocation execution fields)"
    view = execution_path_view(path)
    prof = run.plan["profiles"][int(slot["profile_index"]) - 1]
    return {
        "simulated": view["simulated"] is True,
        "execution_path": view["key"],
        "execution_label": view["label"],
        "executor": view["executor"],
        "usage_basis": view["usage_basis"],
        "selected_profile": {"name": prof["name"], "revision": prof["revision"],
                             "model": prof["settings"]["model"]},
        "basis": basis,
    }


def classify_outcome(status: str | None) -> str:
    """Operational outcome for a finished slot (refusal/truncation are returned, not failed)."""
    if status in _COMPLETED:
        return "completed"
    if status == "stopped":
        return "interrupted"
    return "failed"


# ---------------------------------------------------------------------------
# Intent diagnostics (factual counts over final server records)
# ---------------------------------------------------------------------------


def _ratio(n: int, d: int) -> dict[str, Any]:
    return {"count": n, "of": d, "fraction": (round(n / d, 4) if d else None)}


def _placement(q: dict[str, Any]) -> str | None:
    s = q.get("intent_signal")
    return s.get("placement") if isinstance(s, dict) else None


def intent_counts(records: list[dict[str, Any] | None]) -> dict[str, Any]:
    """Count intent-signal facts over final question records (one per attempted slot).

    Only normally completed answers and clarifications (not incomplete) form the
    denominator. Partial, interrupted, refused, errored, empty and unattempted slots are
    counted as excluded. Records without intent metadata are ``metadata_unavailable``.
    Signal status and intent basis are separate dimensions and may overlap.
    """
    eligible = [
        q for q in records
        if q and q.get("status") in _COMPLETED and not q.get("incomplete")
    ]
    with_meta = [q for q in eligible if "intent" in q and q.get("intent") is not None]
    d = len(with_meta)

    def sig(q: dict[str, Any]) -> str | None:
        s = q.get("intent_signal")
        return s.get("status") if isinstance(s, dict) else None

    return {
        "eligible_completed": len(eligible),
        "excluded_not_completed": sum(1 for q in records if q is not None) - len(eligible),
        "unattempted": sum(1 for q in records if q is None),
        "metadata_unavailable": len(eligible) - d,
        "answers": sum(1 for q in with_meta if q["intent"] == "answer"),
        "clarifications": sum(1 for q in with_meta if q["intent"] == "clarification"),
        "intent_unknown": _ratio(sum(1 for q in with_meta if q["intent"] == "unknown"), d),
        "signal_valid": _ratio(sum(1 for q in with_meta if sig(q) == "valid"), d),
        "signal_absent": _ratio(sum(1 for q in with_meta if sig(q) == "absent"), d),
        "signal_malformed": _ratio(sum(1 for q in with_meta if sig(q) == "malformed"), d),
        "signal_conflicting": _ratio(sum(1 for q in with_meta if sig(q) == "conflicting"), d),
        # 2C.2A.2: recognition (signal_valid) and format compliance are separate. A recognized
        # inline suffix is valid but noncanonical; records from parser /1 have no placement.
        "signal_valid_canonical": _ratio(sum(
            1 for q in with_meta if sig(q) == "valid" and _placement(q) == "standalone_line"), d),
        "signal_valid_inline": _ratio(sum(
            1 for q in with_meta if sig(q) == "valid" and _placement(q) == "inline_suffix"), d),
        "signal_placement_unrecorded": _ratio(sum(
            1 for q in with_meta if sig(q) == "valid" and _placement(q) is None), d),
        "basis_explicit_signal": _ratio(
            sum(1 for q in with_meta if q.get("intent_basis") == "explicit_signal"), d
        ),
        "basis_inferred": _ratio(
            sum(1 for q in with_meta if q.get("intent_basis") == "inferred"), d
        ),
        "explicit_inferred_disagreement": _ratio(
            sum(1 for q in with_meta if q.get("intent_consistency") == "inference_disagrees"), d
        ),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class RunnerService:
    """Suites, reviewed plans, sequential runs and packaged artifacts for one server."""

    def __init__(
        self,
        *,
        manual: LiveWorkbenchController,
        suite_store: SuiteStore,
        profile_store: ProfileStore,
        output_root: Path,
        snapshot_provider: Callable[[str], dict[str, Any]],
        transport: Any,
        timeout_s: float,
        static_root: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
        snapshot_ttl_s: float = RUN_SNAPSHOT_TTL_S,
        file_writer: Callable[[Path, str], None] = _write_text,
        retention: int = RUN_RETENTION,
        agent_list: AgentListStore | None = None,
        catalog_fetcher: CatalogFetcher | None = None,
    ) -> None:
        root = Path(output_root).resolve()
        if static_root is not None and root.is_relative_to(Path(static_root).resolve()):
            raise ValueError("Runner output root must be outside the static web directory.")
        self._manual = manual
        self._suites = suite_store
        self._profiles = profile_store
        self._root = root
        self._snapshot_provider = snapshot_provider
        self._transport = transport
        self._timeout_s = timeout_s
        self._clock = clock
        self._snapshot_ttl_s = snapshot_ttl_s
        self._write = file_writer
        self._retention = max(1, int(retention))
        self._agents = agent_list or AgentListStore(default_agent_list_path(profile_store.path))
        self._catalog_fetcher = catalog_fetcher
        self._lock = threading.Lock()
        self._plans: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._plan_snapshots: dict[str, dict[str, Any]] = {}
        #: 2C.2A.1: the reviewed cached load behind a loaded-source plan.
        self._plan_entries: dict[str, CachedSnapshot] = {}
        self._plan_runs: dict[str, str] = {}
        self._runs: OrderedDict[str, Run] = OrderedDict()
        #: Test seam (WB-33): called after a slot is published and before the worker registers
        #: its request, so tests can place a deterministic barrier exactly there.
        self.dispatch_hook: Callable[[Run, Slot], None] | None = None
        #: Test seam (WB-46): called at the start of packaging, after the execution state is
        #: final and before anything is published, so tests can hold the package pending.
        self.finalize_hook: Callable[[Run], None] | None = None

    @property
    def output_root(self) -> Path:
        return self._root

    # ----------------------------------------------------------------- suites
    def list_suites(self) -> tuple[int, dict[str, Any]]:
        try:
            return 200, {"ok": True, "suites": self._suites.list_suites()}
        except SuiteValidationError as exc:
            return 500, {"error_code": "suite_store_unreadable", "error": str(exc)}

    def save_suite(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        exp = body.get("expected_revision")
        if exp is not None and (isinstance(exp, bool) or not isinstance(exp, int)):
            return 400, {"error_code": "invalid_request",
                         "error": "expected_revision must be an integer or null."}
        try:
            suite = self._suites.save(body.get("suite"), expected_revision=exp)
        except SuiteValidationError as exc:
            return 400, {"error_code": "invalid_suite", "error": str(exc)}
        except SuiteConflictError as exc:
            return 409, {"error_code": "suite_conflict", "error": str(exc)}
        return 200, {"ok": True, "suite": suite}

    def duplicate_suite(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            suite = self._suites.duplicate(
                str(body.get("suite_id") or ""),
                new_suite_id=str(body.get("new_suite_id") or ""),
                new_name=str(body.get("new_name") or ""),
            )
        except SuiteValidationError as exc:
            return 400, {"error_code": "invalid_suite", "error": str(exc)}
        except SuiteConflictError as exc:
            return 409, {"error_code": "suite_conflict", "error": str(exc)}
        return 200, {"ok": True, "suite": suite}

    # ----------------------------------------------------------------- agents (2C.0.4)
    def _profiles_or_error(self) -> tuple[list[dict[str, Any]] | None, dict[str, Any] | None]:
        state = self._profiles.list_state()
        if not state.get("ok", True):
            return None, {"error_code": "corrupt_profile_store", "error": state.get("error")}
        return state["profiles"], None

    def _list_ids(self, profiles: list[dict[str, Any]]) -> list[str]:
        ids = self._agents.get()
        return [p["profile_id"] for p in profiles] if ids is None else ids

    def agents_list(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Saved profiles shown in the Investigations list (and those hidden from it)."""
        profiles, err = self._profiles_or_error()
        if err:
            return 500, err
        assert profiles is not None
        by_id = {p["profile_id"]: p for p in profiles}
        ids = [i for i in self._list_ids(profiles) if i in by_id]
        return 200, {
            "ok": True,
            "initialized": self._agents.get() is not None,
            "entries": [by_id[i] for i in ids],
            "hidden": [p for p in profiles if p["profile_id"] not in set(ids)],
        }

    def _agent_preview(self, body: dict[str, Any]) -> dict[str, Any]:
        """Resolve what Add/Edit would save; raises ModelInputError/ProfileValidationError."""
        model = parse_model_input(body.get("model_input"))
        pid = body.get("profile_id") or None
        current = self._profiles.get_profile(str(pid)) if pid else None
        if pid and current is None:
            raise ProfileValidationError("That profile no longer exists. Refresh the list.")
        typed = str(body.get("display_name") or "").strip()
        name = _check_safe_text("Display name", typed or (current["name"] if current else model),
                                max_len=80)
        if current is not None:
            settings = validate_profile_settings({**current["settings"], "model": model})
            source = (f"Copied from {current['name']} v{current['revision']}, with the model "
                      "changed" if model != current["settings"]["model"]
                      else f"Unchanged from {current['name']} v{current['revision']}")
        else:
            settings = validate_profile_settings({"model": model})
            source = "New profile with ThermalFEA default settings"
        fp = settings_fingerprint(settings)
        profiles = self._profiles.list_state().get("profiles", [])
        others = [p for p in profiles if p["profile_id"] != pid]
        identical = next((p for p in others if p.get("settings_fingerprint") == fp), None)
        taken = {p["name"].lower() for p in others}
        suggestion = name
        n = 2
        while suggestion.lower() in taken:
            suggestion = f"{name} ({n})"
            n += 1
        changes = []
        if current is not None:
            if current["name"] != name:
                changes.append({"field": "Display name", "from": current["name"], "to": name})
            if current["settings"]["model"] != model:
                changes.append({"field": "Model ID", "from": current["settings"]["model"],
                                "to": model})
        return {
            "ok": True,
            "model": model,
            "name": name,
            "settings": settings,
            "settings_fingerprint": fp,
            "settings_source": source,
            "unsupported": unsupported_settings(settings),
            "identical": ({"profile_id": identical["profile_id"], "name": identical["name"]}
                          if identical else None),
            "name_conflict": name.lower() in taken,
            "suggested_name": suggestion,
            "changes": changes,
        }

    def agents_preview(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        try:
            return 200, self._agent_preview(body)
        except (ModelInputError, ProfileValidationError) as exc:
            return 400, {"error_code": "invalid_model", "error": str(exc)}
        except CorruptProfileStoreError as exc:
            return 500, {"error_code": "corrupt_profile_store", "error": str(exc)}

    def _add_to_list(self, profile_id: str, *, after: str | None = None) -> None:
        profiles = self._profiles.list_state().get("profiles", [])
        ids = [i for i in self._list_ids(profiles) if i != profile_id]
        pos = ids.index(after) + 1 if after in ids else len(ids)
        ids.insert(pos, profile_id)
        self._agents.set(ids)

    def agents_add(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Create a named profile (existing validation and persistence) and list it."""
        st, pv = self.agents_preview(body)
        if st != 200:
            return st, pv
        if pv["unsupported"]:
            return 400, {"error_code": "unsupported_setting",
                         "error": pv["unsupported"][0]["message"]}
        if pv["name_conflict"]:
            return 409, {"error_code": "name_conflict", "suggested_name": pv["suggested_name"],
                         "error": f"A profile named {pv['name']!r} already exists. "
                                  f"Try {pv['suggested_name']!r}."}
        if pv["identical"] and body.get("allow_identical") is not True:
            return 409, {"error_code": "identical_profile", "identical": pv["identical"],
                         "error": f"{pv['identical']['name']!r} already has these settings. "
                                  "Use it, or confirm creating another profile."}
        try:
            prof = self._profiles.create_profile(name=pv["name"], settings=pv["settings"])
        except ProfileValidationError as exc:
            return 400, {"error_code": "invalid_profile", "error": str(exc)}
        self._add_to_list(prof["profile_id"])
        return 200, {"ok": True, "profile": prof}

    def agents_edit(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Version-checked revision of a profile, or an explicit save-as-copy."""
        pid = str(body.get("profile_id") or "")
        st, pv = self.agents_preview(body)
        if st != 200:
            return st, pv
        if pv["unsupported"]:
            return 400, {"error_code": "unsupported_setting",
                         "error": pv["unsupported"][0]["message"]}
        try:
            if body.get("save_as_copy") is True:
                name = self._unique_name(pv["name"], suffix=" (copy)")
                prof = self._profiles.create_profile(name=name, settings=pv["settings"])
                self._add_to_list(prof["profile_id"], after=pid)
                return 200, {"ok": True, "profile": prof, "copied_from": pid}
            if pv["name_conflict"]:
                return 409, {"error_code": "name_conflict", "suggested_name": pv["suggested_name"],
                             "error": f"A profile named {pv['name']!r} already exists."}
            exp = body.get("expected_revision")
            if isinstance(exp, bool) or not isinstance(exp, int):
                return 400, {"error_code": "invalid_request",
                             "error": "expected_revision is required to edit a profile."}
            prof = self._profiles.update_profile(profile_id=pid, expected_revision=exp,
                                                 name=pv["name"], settings=pv["settings"])
        except ProfileConflictError as exc:
            return 409, {"error_code": "profile_conflict", "error": str(exc)}
        except ProfileValidationError as exc:
            return 400, {"error_code": "invalid_profile", "error": str(exc)}
        return 200, {"ok": True, "profile": prof}

    def _unique_name(self, name: str, *, suffix: str) -> str:
        taken = {p["name"].lower() for p in self._profiles.list_state().get("profiles", [])}
        if name.lower() not in taken:
            return name
        cand, n = f"{name}{suffix}", 2
        while cand.lower() in taken:
            cand, n = f"{name}{suffix} {n}", n + 1
        return cand

    def agents_remove(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Hide a profile from the list. The profile and all prior records are kept."""
        pid = str(body.get("profile_id") or "")
        profiles = self._profiles.list_state().get("profiles", [])
        ids = [i for i in self._list_ids(profiles) if i != pid]
        self._agents.set(ids)
        return self.agents_list({})

    def agents_restore(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        pid = str(body.get("profile_id") or "")
        if self._profiles.get_profile(pid) is None:
            return 404, {"error_code": "profile_not_found", "error": "That profile was not found."}
        self._add_to_list(pid)
        return self.agents_list({})

    def catalog(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Explicit, bounded lookup of the public OpenRouter model list (no key or data)."""
        if self._catalog_fetcher is None:
            return 503, {"error_code": "catalog_unavailable",
                         "error": "The model catalog is not available here (offline simulation). "
                                  "Paste a model ID or model page URL instead."}
        try:
            models = self._catalog_fetcher()
        except TimeoutError:
            return 504, {"error_code": "catalog_timeout",
                         "error": "OpenRouter did not respond in time. Retry, or paste an ID."}
        except Exception as exc:  # noqa: BLE001
            log.info("catalog lookup failed: %s", type(exc).__name__)
            return 502, {"error_code": "catalog_unavailable",
                         "error": "The catalog could not be loaded. Retry, or paste an ID."}
        return 200, {"ok": True, "models": models}

    # ----------------------------------------------------------------- results (2C.0.4)
    def _totals(self, run: Run) -> dict[str, Any]:
        tot: dict[str, Any] = {"provider_calls": 0, "tool_attempts": 0, "tool_rejected": 0,
                               "prompt_tokens": 0, "completion_tokens": 0, "reported_usd": 0.0,
                               "questions_missing_cost": 0, "provider_ms": 0.0}
        for per_q in self._conversation_usage(run).values():
            for u in per_q.values():
                for k in ("provider_calls", "tool_attempts", "tool_rejected", "prompt_tokens",
                          "completion_tokens"):
                    tot[k] += u.get(k) or 0
                if isinstance(u.get("reported_usd"), int | float):
                    tot["reported_usd"] += float(u["reported_usd"])
                if (u.get("cost_known_calls") or 0) < (u.get("provider_calls") or 0):
                    tot["questions_missing_cost"] += 1
                tot["provider_ms"] += float(u.get("provider_time_ms") or 0.0)
        tot["reported_usd"] = round(tot["reported_usd"], 6)
        return tot

    def record(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Read-only record of one slot of one run (server-issued IDs only)."""
        run = self._get_run_exact(body.get("run_id"))
        slot_no = body.get("slot")
        if run is None:
            return 404, {"error_code": "run_not_found", "error": "Run not found."}
        if isinstance(slot_no, bool) or not isinstance(slot_no, int) or not (
            1 <= slot_no <= len(run.slots)
        ):
            return 404, {"error_code": "slot_not_found", "error": "No such question in this run."}
        with run.lock:
            slot = run.slots[slot_no - 1].to_dict()
        q = self._final_question(run, run.slots[slot_no - 1])
        if q is None:
            return 404, {"error_code": "record_unavailable", "slot": slot,
                         "error": "No record exists for this question (not attempted, or its "
                                  "checkpoint could not be written)."}
        exp = run.conversations.get(slot["conversation_key"], {}).get("last_export") or {}
        ids = set(q.get("evidence_ids") or [])
        evidence = [copy.deepcopy(e) for e in exp.get("evidence", [])
                    if e.get("calculation_id") in ids]
        reported = next((i.get("actual_model") for i in reversed(q.get("invocations") or [])
                         if i.get("actual_model")), None)
        return 200, {"ok": True, "run_id": run.run_id, "slot": slot, "record": {
            "question": copy.deepcopy(q), "evidence": evidence,
            "provider_reported_model": reported,
            "execution": _record_execution(run, slot, q),
            "export_id": (exp.get("export") or {}).get("export_id")}}

    # ----------------------------------------------------------------- plans
    def _resolve_profile(self, sel: Any, idx: int) -> dict[str, Any]:
        if not isinstance(sel, dict):
            raise ValueError(f"Profile selection {idx} must be an object.")
        kind = sel.get("kind")
        if kind == "saved":
            pid = str(sel.get("profile_id") or "")
            stored = self._profiles.get_profile(pid)
            if stored is None:
                raise ValueError(f"Saved profile {pid!r} was not found.")
            snap = build_profile_snapshot(
                profile_id=stored["profile_id"],
                name=stored["name"],
                revision=int(stored["revision"]),
                settings=stored["settings"],
                created_at_utc=stored.get("created_at_utc"),
                updated_at_utc=stored.get("updated_at_utc"),
            )
            if sel.get("revision") != snap["revision"] or (
                sel.get("settings_fingerprint") != snap["settings_fingerprint"]
            ):
                raise ValueError(
                    f"Saved profile {snap['name']!r} changed (now v{snap['revision']}). "
                    "Refresh and review again."
                )
        elif kind == "active":
            snap = self._manual.active_profile_snapshot()
            if snap is None:
                raise ValueError("No active profile exists to snapshot. Apply one first.")
            if sel.get("settings_fingerprint") not in (None, snap["settings_fingerprint"]):
                raise ValueError("The active settings changed since you opened the review.")
        else:
            raise ValueError(f"Profile selection {idx} must be kind 'saved' or 'active'.")
        validate_profile_settings(snap["settings"])
        blocked = unsupported_settings(snap["settings"])
        if blocked:
            raise ValueError(f"{snap['name']}: {blocked[0]['message']}")
        return snap

    def make_plan(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate a requested experiment and freeze it for one explicit review and start."""
        suite_id = str(body.get("suite_id") or "")
        suite = self._suites.get(suite_id)
        if suite is None:
            return 404, {"error_code": "suite_not_found", "error": f"Suite {suite_id!r} not found."}
        if body.get("suite_revision") != suite["revision"]:
            return 409, {"error_code": "stale_suite",
                         "error": f"Suite is at revision {suite['revision']}; reload it."}
        mode = body.get("mode", "continuous")
        if mode not in MODES:
            return 400, {"error_code": "invalid_mode", "error": "mode must be continuous or "
                                                               "independent."}
        reps = body.get("repetitions", 1)
        if isinstance(reps, bool) or not isinstance(reps, int) or not 1 <= reps <= MAX_REPETITIONS:
            return 400, {"error_code": "invalid_repetitions",
                         "error": f"repetitions must be an integer from 1 to {MAX_REPETITIONS}."}
        loaded = suite["source"]["kind"] == "loaded"
        entry: CachedSnapshot | None = None
        if loaded:
            if body.get("sample_key"):
                return 400, {"error_code": "source_mismatch",
                             "error": "This question set is for the loaded model or study. It "
                                      "cannot run on a built-in wall."}
            entry, err = self._resolve_loaded(body.get("snapshot_handle"))
            if err is not None:
                return err
            designated = sample_key = ""
            override = False
        else:
            designated = suite["source"]["sample_key"]
            sample_key = str(body.get("sample_key") or designated)
            if sample_key not in ELIGIBLE_SAMPLE_KEYS:
                return 400, {"error_code": "source_not_eligible",
                             "error": "Only the two built-in sample walls can be used."}
            override = sample_key != designated
            if override and body.get("confirm_sample_override") is not True:
                return 400, {
                    "error_code": "sample_override_unconfirmed",
                    "error": (f"The suite is designed for {designated!r}. Confirm the change "
                              f"to {sample_key!r} explicitly; it is recorded in the plan."),
                }
        sels = body.get("profiles")
        if not isinstance(sels, list) or not sels:
            return 400, {"error_code": "no_profiles", "error": "Select at least one profile."}
        if len(sels) > MAX_PLAN_PROFILES:
            return 400, {"error_code": "too_many_profiles",
                         "error": f"Select at most {MAX_PLAN_PROFILES} profiles."}
        try:
            profiles = [self._resolve_profile(s, i) for i, s in enumerate(sels, start=1)]
        except ValueError as exc:
            return 409, {"error_code": "profile_invalid", "error": str(exc)}

        n_prompts = len(suite["prompts"])
        total = len(profiles) * reps * n_prompts
        if total > MAX_PLANNED_QUESTIONS:
            return 400, {"error_code": "plan_too_large",
                         "error": f"Plan has {total} questions; the limit is "
                                  f"{MAX_PLANNED_QUESTIONS}."}

        if entry is not None:
            snapshot = entry.snapshot
        else:
            try:
                snapshot = self._snapshot_provider(sample_key)
            except Exception as exc:  # noqa: BLE001
                log.exception("runner snapshot build failed")
                return 500, {"error_code": "snapshot_failed", "error": str(exc)}
        meta = snapshot.get("meta") or {}
        refs_out: list[list[dict[str, Any]]] = []
        for p in suite["prompts"]:
            if not p["references"]:
                refs_out.append([])
                continue
            ok, _ids, summaries, code, msg = validate_references(
                snapshot, attached_object_ids=list(p["references"])
            )
            if not ok:
                return 400, {"error_code": "reference_unresolved",
                             "error": f"Prompt {p['id']}: {msg} ({code})."}
            refs_out.append([
                {"id": s.get("id"), "name": s.get("name"), "kind": s.get("kind")}
                for s in summaries
            ])

        path = self._manual.execution_path  # WB-44: one server classification
        path_view = execution_path_view(path)
        convs = len(profiles) * reps * (n_prompts if mode == "independent" else 1)
        prof_rows = []
        warnings: list[str] = []
        for i, snap in enumerate(profiles, start=1):
            st = snap["settings"]
            prof_rows.append({
                "index": i,
                "profile_id": snap["profile_id"],
                "name": snap["name"],
                "revision": snap["revision"],
                "ad_hoc": bool(snap.get("ad_hoc")),
                "settings_fingerprint": snap["settings_fingerprint"],
                "settings": copy.deepcopy(st),
                "ceilings": {
                    "questions": reps * n_prompts,
                    "provider_calls": reps * n_prompts * int(st["max_provider_calls_per_ask"]),
                    "tool_calls": reps * n_prompts * int(st["max_tool_calls_per_ask"]),
                },
            })
            if entry is not None:
                assert entry.inspection is not None
                policy, _h, _proj, block = LiveWorkbenchController._plan_context(
                    None, entry.inspection, st)
                if block["support_issues"]:
                    return 409, {"error_code": "policy_unsupported_for_source",
                                 "error": f"{snap['name']}: " + " ".join(
                                     i["reason"] for i in block["support_issues"])}
                prof_rows[-1]["context_policy"] = policy
                prof_rows[-1]["sharing_disclosure"] = _context_disclosure(policy, block)
            if st["history_mode"] != "full" and mode == "continuous":
                lim = (f"the last {st['recent_exchanges']} exchanges"
                       if st["history_mode"] == "recent" else "no earlier exchanges")
                warnings.append(f"Profile {i} ({snap['name']}) restricts history: each prompt "
                                f"sees {lim} of its run.")
        if entry is not None:
            warnings.append(FRESH_WORKER_NOTE)
        if path == "live_openrouter":
            warnings.append("Live mode: every question is sent to the listed provider models "
                            "and billed by OpenRouter. Ceilings are upper bounds, not "
                            "estimates. There is no local spending cap (AD-01).")
        elif path == "unknown":
            warnings.append("Unknown transport: replies are not verified as coming from "
                            "OpenRouter or the listed models. Treat them as test output; "
                            "sharing review still applies.")
        if total > 100:
            warnings.append(f"Large plan: {total} sequential questions.")

        if entry is not None:
            assert entry.inspection is not None
            insp = entry.inspection
            ident = insp.index.identity()
            source_out: dict[str, Any] = {
                "kind": "loaded",
                "source_kind": insp.index.source_kind,
                "source_kind_label": ident["source_kind"],
                "snapshot_id": entry.snapshot_id,
                "projection_digest": insp.index.projection_digest,
                "physical_digest": ident["physical_digest"],
                "revision": ident["revision"],
                "revision_note": ident["revision_note"],
                "build_id": entry.build_id,
                "suite_designated_source": "loaded",
            }
            instructions = {"version": INSPECTION_INSTRUCTION_VERSION,
                            "sha256": hashlib.sha256(
                                insp.system_prompt.encode("utf-8")).hexdigest(),
                            "instruction_id": insp.instruction_id}
            catalog_sha = insp.catalog.snapshot["sha256"]
            disclosure = (
                _simulated_prefix(path_view)
                + "Each question sends its literal text, one identity line (source kind, "
                "revision and snapshot ID; no file name or path), the results of the four "
                "read-only inspection tools the model requests, and the history and context "
                "each profile's policy allows, to the listed model via OpenRouter. "
                + FRESH_WORKER_NOTE + " Approval covers this plan only."
            )
        else:
            source_out = {
                "kind": "sample",
                "sample_key": sample_key,
                "suite_designated_sample": designated,
                "sample_override": override,
                "model_name": meta.get("model_name"),
                "physical_digest": meta.get("physical_digest"),
                "source_revision": (snapshot.get("study") or {}).get("revision"),
            }
            instructions = {"version": INSTRUCTION_VERSION, "sha256": _PROMPT_SHA256}
            catalog_sha = build_tool_catalog_snapshot()["sha256"]
            disclosure = (
                _simulated_prefix(path_view)
                + f"Each question sends its literal prompt, the {meta.get('model_name') or 'wall'}"
                f" sample summary, listed references and history allowed by its profile to the "
                "listed model via the configured gateway. Nothing else is shared. The plan "
                "authorizes this run only."
            )
        content = {
            "schema": PLAN_SCHEMA,
            "suite": {"suite_id": suite["suite_id"], "revision": suite["revision"],
                      "name": suite["name"], "fingerprint": suite["fingerprint"],
                      "builtin": suite["builtin"]},
            "prompts": copy.deepcopy(suite["prompts"]),
            "prompt_references": refs_out,
            "source": source_out,
            "profiles": prof_rows,
            "mode": mode,
            "repetitions": reps,
            "execution_mode": path_view["execution_mode"],
            "execution_path": path_view,
            "gateway": "openrouter",
            "instructions": instructions,
            "tool_catalog_sha256": catalog_sha,
            "counts": {"questions": total, "conversations": convs,
                       "provider_call_ceiling": sum(p["ceilings"]["provider_calls"]
                                                    for p in prof_rows),
                       "tool_call_ceiling": sum(p["ceilings"]["tool_calls"] for p in prof_rows)},
            "warnings": warnings,
            "disclosure": disclosure,
        }
        plan_fp = digest(content)
        plan_id = new_id("plan")
        plan = {**content, "plan_id": plan_id, "plan_fingerprint": plan_fp,
                "created_at_utc": utc_now_iso()}
        out = copy.deepcopy(plan)
        if entry is not None:
            assert entry.inspection is not None
            # Local review only: the file name is shown here and never stored in the plan,
            # manifest or exports, and never sent.
            out["sharing_review"] = build_share_preview(
                entry.inspection,
                local_label=str(((entry.snapshot.get("meta") or {}).get("source") or {})
                                .get("label") or "") or None)
            out["requires_sharing_approval"] = True
        with self._lock:
            self._plans[plan_id] = plan
            self._plan_snapshots[plan_id] = snapshot
            if entry is not None:
                self._plan_entries[plan_id] = entry
            while len(self._plans) > _MAX_PLANS:
                old, _ = self._plans.popitem(last=False)
                self._plan_snapshots.pop(old, None)
                self._plan_entries.pop(old, None)
        return 200, {"ok": True, "plan": out}

    def _resolve_loaded(
        self, handle: Any
    ) -> tuple[CachedSnapshot | None, tuple[int, dict[str, Any]] | None]:
        """The imported load the browser is showing, or an explicit refusal (2C.2A.1)."""
        entry = self._manual.snapshot_entry(handle) if isinstance(handle, str) and handle \
            else None
        if entry is None or entry.eligible or entry.inspection is None or (
            entry.inspection.kind != "import"
        ):
            return None, (409, {"error_code": "source_unavailable", "error": NO_LOADED_SOURCE})
        latest = self._manual.latest_import_entry()
        if latest is not None and not _same_loaded_source(latest, entry):
            return None, (409, {"error_code": "source_changed",
                                "error": "A newer load of the model or study differs from the "
                                         "one on screen. Reload the Workbench page, then "
                                         "review again."})
        return entry, None

    def _loaded_source_problem(self, plan: dict[str, Any], *, reviewed: CachedSnapshot | None,
                               require_alive: bool) -> str | None:
        """Why a loaded-source plan must not send now (changed or expired source), or None."""
        src = plan["source"]
        if require_alive:
            alive = self._manual.snapshot_entry(reviewed.handle) if reviewed else None
            if alive is None or alive.snapshot_id != src["snapshot_id"]:
                return ("The reviewed load of the model or study expired or is no longer "
                        "available. Reload it and review again.")
        latest = self._manual.latest_import_entry()
        if latest is not None and latest.inspection is not None and (
            latest.inspection.index.physical_digest != src["physical_digest"]
            or latest.revision != src["revision"]
        ):
            return ("The loaded model or study changed after review (a newer load differs). "
                    "Nothing more is sent; review again.")
        return None

    # ----------------------------------------------------------------- start
    def start(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        plan_id = str(body.get("plan_id") or "")
        with self._lock:
            plan = self._plans.get(plan_id)
            snapshot = self._plan_snapshots.get(plan_id)
            existing = self._plan_runs.get(plan_id)
        if existing is not None:
            st, payload = self.status({"run_id": existing})
            return st, {**payload, "duplicate_start": True}
        if plan is None or snapshot is None:
            return 404, {"error_code": "plan_not_found",
                         "error": "Plan not found or expired. Review the experiment again."}
        if body.get("plan_fingerprint") != plan["plan_fingerprint"]:
            return 409, {"error_code": "stale_plan",
                         "error": "The reviewed plan does not match. Review again."}
        # Recheck everything the plan binds before any call (stale review guard).
        suite = self._suites.get(plan["suite"]["suite_id"])
        if suite is None or suite["fingerprint"] != plan["suite"]["fingerprint"] or (
            suite["revision"] != plan["suite"]["revision"]
        ):
            return 409, {"error_code": "stale_plan",
                         "error": "The suite changed after review. Review again."}
        for prof in plan["profiles"]:
            if prof["ad_hoc"]:
                continue
            stored = self._profiles.get_profile(prof["profile_id"])
            if stored is None or int(stored["revision"]) != prof["revision"] or (
                build_profile_snapshot(profile_id=stored["profile_id"], name=stored["name"],
                                       revision=int(stored["revision"]),
                                       settings=stored["settings"])["settings_fingerprint"]
                != prof["settings_fingerprint"]
            ):
                return 409, {"error_code": "stale_plan",
                             "error": f"Profile {prof['name']!r} changed after review."}
        cfg = self._manual.config
        if not cfg.credentials_ready or not cfg.api_key:
            return 400, {"error_code": "not_configured",
                         "error": "Live OpenRouter credentials are not configured."}
        if self._manual.execution_path != plan["execution_path"]["key"]:
            return 409, {"error_code": "stale_plan",
                         "error": "The execution path changed after review. Review again."}
        if plan["source"]["kind"] == "loaded":
            if body.get("approve_sharing") is not True:
                return 403, {"error_code": "sharing_approval_required",
                             "error": "Approve sharing for every listed agent and its context "
                                      "policy in this plan, or go back. Nothing was sent."}
            with self._lock:
                reviewed = self._plan_entries.get(plan_id)
            problem = self._loaded_source_problem(plan, reviewed=reviewed, require_alive=True)
            if problem is not None:
                return 409, {"error_code": "stale_plan", "error": problem}

        run_id = new_id("run")
        gate = self._manual.shared.gate
        with self._lock:
            if plan_id in self._plan_runs:  # concurrent duplicate start
                existing = self._plan_runs[plan_id]
            elif not gate.reserve(run_id):
                return 409, {"error_code": "dispatch_busy",
                             "error": "A question or another run is in progress. Wait or stop "
                                      "it, then start again."}
            else:
                self._plan_runs[plan_id] = run_id
                existing = None
        if existing is not None:
            st, payload = self.status({"run_id": existing})
            return st, {**payload, "duplicate_start": True}

        try:
            run = self._create_run(run_id, plan, snapshot)
        except Exception as exc:  # noqa: BLE001
            gate.unreserve(run_id)
            with self._lock:
                self._plan_runs.pop(plan_id, None)
            log.exception("could not create run directory")
            return 500, {"error_code": "output_unavailable", "error": str(exc)}
        with self._lock:
            self._runs[run_id] = run
            while len(self._runs) > _MAX_RUNS:
                oldest = next(iter(self._runs))
                with self._runs[oldest].lock:
                    busy = not self._runs[oldest].finished()  # WB-46: finalizing counts
                if busy:
                    break
                self._runs.popitem(last=False)
        run.thread = threading.Thread(target=self._execute, args=(run,), daemon=True,
                                      name=f"runner-{run_id}")
        run.thread.start()
        return self.status({"run_id": run_id})

    def _create_run(self, run_id: str, plan: dict[str, Any], snapshot: dict[str, Any]) -> Run:
        self._root.mkdir(parents=True, exist_ok=True)
        self._apply_retention()
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        run_dir = self._root / f"{stamp}-{run_id}"
        run_dir.mkdir(parents=False, exist_ok=False)
        cache = SnapshotCache(max_entries=2, ttl_s=self._snapshot_ttl_s, clock=self._clock)
        with self._lock:
            reviewed = self._plan_entries.get(plan["plan_id"])
        if plan["source"]["kind"] == "loaded":
            if reviewed is None:
                raise RuntimeError("the reviewed load is no longer available")
            # Same snapshot ID, projection and inspection context as the reviewed load.
            handle = cache.adopt(reviewed)
        else:
            handle = cache.put(copy.deepcopy(snapshot))
        worker = LiveWorkbenchController(
            self._manual.config,
            cache,
            transport=self._transport,
            timeout_s=self._timeout_s,
            profile_store=self._profiles,
            shared=self._manual.shared,
            dispatch_label=f"runner:{run_id}",
            source_guard=(self._source_guard(plan) if plan["source"]["kind"] == "loaded"
                          else None),
        )
        return Run(run_id=run_id, plan=copy.deepcopy(plan), run_dir=run_dir,
                   slots=build_slots(plan), worker=worker, handle=handle)

    def _apply_retention(self) -> None:
        """Keep the newest ``retention - 1`` run folders before creating a new one."""
        try:
            dirs = sorted(
                (d for d in self._root.iterdir() if d.is_dir() and _RUN_DIR_RE.match(d.name)),
                key=lambda d: d.name,
            )
        except OSError:
            return
        with self._lock:
            runs = list(self._runs.values())
        active = set()
        for r in runs:  # WB-46: a run that is still packaging is as active as a running one
            with r.lock:
                busy = not r.finished()
            if busy:
                active.add(r.run_dir.resolve())
        excess = len(dirs) - (self._retention - 1)
        for d in dirs:
            if excess <= 0:
                break
            if d.resolve() in active or not (d / "manifest.json").is_file():
                continue
            shutil.rmtree(d, ignore_errors=True)
            excess -= 1

    # ----------------------------------------------------------------- stop / status
    def stop(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        run = self._get_run_exact(body.get("run_id"))
        if run is None:
            return 404, {"error_code": "run_not_found", "error": "Run not found."}
        with run.lock:
            already = run.stop_requested
            run.stop_requested = True
            rid = run.current_request_id
            if run.current_cancel is not None:
                # WB-33: the published slot's cancel signal is set before the worker may admit
                # its next provider call, even if the request is not registered yet.
                run.current_cancel.set()
        if rid is not None:
            run.worker.stop(rid)
        st, payload = self.status({"run_id": run.run_id})
        return st, {**payload, "stop_already_requested": already}

    def _get_run(self, run_id: Any) -> Run | None:
        """Status-only lookup: a missing ID intentionally recovers the latest run (reattach)."""
        with self._lock:
            if isinstance(run_id, str) and run_id:
                return self._runs.get(run_id)
            return next(reversed(self._runs.values()), None) if self._runs else None

    def _get_run_exact(self, run_id: Any) -> Run | None:
        """WB-36: Stop, record, events and download act only on an explicit server-issued ID.

        Missing, empty, malformed and unknown IDs resolve to nothing, never to the latest run.
        """
        if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id):
            return None
        with self._lock:
            return self._runs.get(run_id)

    def status(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        run = self._get_run(body.get("run_id"))
        if run is None:
            return 200, {"ok": True, "run": None}
        with run.lock:
            slots = [s.to_dict() for s in run.slots]
            cur = run.current_slot
            view = {
                "run_id": run.run_id,
                "plan_id": run.plan["plan_id"],
                "plan_fingerprint": run.plan["plan_fingerprint"],
                "execution_mode": run.plan["execution_mode"],
                "execution_path": run.plan.get("execution_path"),
                "mode": run.plan["mode"],
                "repetitions": run.plan["repetitions"],
                "suite": run.plan["suite"],
                "source": run.plan["source"],
                "prompts": [{"id": p["id"], "text": p["text"]} for p in run.plan["prompts"]],
                "profiles": [{k: p[k] for k in ("index", "name", "revision", "ad_hoc")}
                             | {"model": p["settings"]["model"]} for p in run.plan["profiles"]],
                "state": run.state,
                "reason": run.reason,
                "message": run.message,
                "stop_requested": run.stop_requested,
                "started_at_utc": run.started_at_utc,
                "finished_at_utc": run.finished_at_utc,
                "wall_ms": run.wall_ms if run.wall_ms is not None
                else round((time.monotonic() - run.started_mono) * 1000.0),
                "counts": _slot_counts(run.slots),
                "current": None,
                "slots": slots,
                "package": copy.deepcopy(run.package),
            }
            # WB-46: one locked snapshot; execution and packaging stay distinct.
            execution_ended = run.execution_ended()
            terminal = run.finished()
            view["execution_ended"] = execution_ended
            if cur is not None:
                s = run.slots[cur - 1]
                prof = run.plan["profiles"][s.profile_index - 1]
                view["current"] = {
                    "slot": s.index,
                    "profile_index": s.profile_index,
                    "profile_name": prof["name"],
                    "model": prof["settings"]["model"],
                    "repetition": s.repetition,
                    "prompt_index": s.prompt_index,
                    "prompt_id": s.prompt_id,
                    "prompt_text": run.plan["prompts"][s.prompt_index - 1]["text"],
                    "request_id": s.request_id,
                    "conversation_id": s.conversation_id,
                    "started_at_utc": s.started_at_utc,
                }
        usage = run.worker.usage_summary()
        view["usage"] = usage
        if execution_ended:
            view["results"] = {"totals": self._totals(run),
                               "intent": self._diagnostics(run)["overall"]}
        # The token covers state and package, so a package transition is always "changed".
        token_view = {k: v for k, v in view.items() if k != "wall_ms"}
        token = hashlib.sha256(
            json.dumps(token_view, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()[:32]
        flags = {"terminal": terminal, "execution_terminal": execution_ended,
                 "package_status": view["package"].get("status")}
        if isinstance(body.get("since_token"), str) and body["since_token"] == token:
            return 200, {"ok": True, "unchanged": True, "state_token": token,
                         "run_id": run.run_id, **flags}
        return 200, {"ok": True, "unchanged": False, "state_token": token,
                     "run": view, **flags}

    def run_events(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Current execution trace of a run question (same contract as /api/live/events)."""
        run = self._get_run_exact(body.get("run_id"))
        if run is None:
            return 404, {"error_code": "run_not_found", "error": "Run not found."}
        rid = body.get("request_id")
        with run.lock:
            slot = next((s for s in run.slots if s.request_id == rid), None)
        if slot is None or slot.conversation_id is None:
            return 404, {"error_code": "request_not_found", "error": "Unknown run question."}
        after = body.get("after_seq", 0)
        tok = body.get("since_token") if isinstance(body.get("since_token"), str) else None
        st, payload = run.worker.get_events(conversation_id=slot.conversation_id,
                                            request_id=rid, after_seq=after, since_token=tok)
        if st == 409:  # conversation already rotated: serve the final record instead
            exp = run.conversations.get(slot.conversation_key, {}).get("last_export")
            q = next((q for q in (exp or {}).get("questions", [])
                      if q.get("question_id") == rid), None)
            if q is None:
                return st, payload
            return 200, {"pending": False, "request_id": rid, "terminal": True,
                         "unchanged": False, "state_token": "final-" + rid,
                         "last_seq": (q["events"][-1]["seq"] if q.get("events") else 0),
                         "events": [], "trace": {"request_id": rid, "status": q.get("status"),
                                                 "events": q.get("events", [])}}
        return st, payload

    # ----------------------------------------------------------------- execution
    def _open_conversation(self, run: Run, prof: dict[str, Any]) -> tuple[str | None, str]:
        w = run.worker
        loaded = run.plan["source"]["kind"] == "loaded"
        if loaded:
            w.close_conversation()  # the previous grant cannot send once detached
        else:
            w.revoke()
        if prof["ad_hoc"]:
            st, res = w.apply_profile(ad_hoc_settings=prof["settings"], ad_hoc_name=prof["name"],
                                      expected_settings_fingerprint=prof["settings_fingerprint"])
        else:
            st, res = w.apply_profile(profile_id=prof["profile_id"],
                                      expected_profile_revision=prof["revision"],
                                      expected_settings_fingerprint=prof["settings_fingerprint"])
        if st != 200:
            return None, f"profile: {res.get('error')}"
        if loaded:
            return self._approve_loaded(run, prof)
        st, res = w.authorize(run.handle)
        if st != 200:
            code = res.get("error_code")
            reason = "snapshot_expired" if code == "stale_snapshot" else "authorization_failed"
            return None, f"{reason}: {res.get('error')}"
        return str(res["conversation_id"]), ""

    def _source_guard(self, plan: dict[str, Any]) -> Callable[[], tuple[str, str] | None]:
        """Per-call check for a loaded-source worker: refuse once the reviewed load changed."""
        def guard() -> tuple[str, str] | None:
            problem = self._loaded_source_problem(plan, reviewed=None, require_alive=False)
            return None if problem is None else ("source_changed", problem)
        return guard

    def _approve_loaded(self, run: Run, prof: dict[str, Any]) -> tuple[str | None, str]:
        """Open a fresh imported-source conversation through the manual sharing checks.

        The owner's explicit approval of this reviewed plan is applied per conversation with
        the existing review and grant (same snapshot, projection, destination, exact model
        and context policy). Any difference from the plan halts before a provider call.
        """
        w = run.worker
        src = run.plan["source"]
        st, prev = w.share_preview({"snapshot_handle": run.handle})
        if st != 200:
            return None, f"sharing_review_failed: {prev.get('error')}"
        if prev["source"]["snapshot_id"] != src["snapshot_id"] or (
            prev["scope"]["projection_digest"] != src["projection_digest"]
        ):
            return None, "source_changed: the worker's source differs from the reviewed plan."
        if prev["destination"]["model"] != prof["settings"]["model"] or (
            prev["context_policy"] != prof.get("context_policy")
        ):
            return None, ("sharing_policy_changed: the destination or context policy differs "
                          "from the reviewed plan.")
        st, res = w.share_approve({"review_id": prev["review_id"],
                                   "model": prof["settings"]["model"],
                                   "projection_digest": src["projection_digest"]})
        if st != 200:
            return None, f"sharing_review_failed: {res.get('error')}"
        return str(res["conversation_id"]), ""

    def _checkpoint(self, run: Run, key: str, conversation_id: str) -> str | None:
        """Export the conversation once (JSON + Markdown from one snapshot); atomic write."""
        st, res = run.worker.export_investigation(conversation_id=conversation_id, fmt="both")
        if st != 200:
            return f"export returned {st}: {res.get('error')}"
        doc, md = res.get("export"), res.get("markdown")
        if not isinstance(doc, dict) or not isinstance(md, str):
            return "export payload incomplete"
        base = run.run_dir / key
        info = run.conversations.get(key, {})
        gen = int(info.get("generation") or 0) + 1
        gen_dir = base / ".gen" / f"{gen:04d}"
        try:
            # WB-32: write a complete immutable generation, then publish it with ONE atomic
            # pointer write. Any failure leaves the previously committed pair untouched.
            self._write(gen_dir / "investigation.md", md)
            self._write(gen_dir / "investigation.json",
                        json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
            self._write(base / ".committed", json.dumps({"generation": gen}) + "\n")
        except Exception as exc:  # noqa: BLE001
            shutil.rmtree(gen_dir, ignore_errors=True)
            log.exception("checkpoint write failed")
            return f"write failed: {type(exc).__name__}"  # WB-46: no paths in the manifest
        for old in (base / ".gen").iterdir():  # best-effort cleanup of superseded generations
            if old.name != gen_dir.name:
                shutil.rmtree(old, ignore_errors=True)
        info = run.conversations.setdefault(key, {})
        info.update({"generation": gen, "conversation_id": conversation_id, "export_id":
                     (doc.get("export") or {}).get("export_id"), "last_export": doc,
                     "last_markdown": md})
        return None

    def _execute(self, run: Run) -> None:
        plan = run.plan
        try:
            self._write(run.run_dir / "prompts.json", json.dumps(self._prompts_doc(plan),
                        indent=2, ensure_ascii=False) + "\n")
            self._write_manifest(run)
            current_key: str | None = None
            conv_id: str | None = None
            for slot in run.slots:
                with run.lock:
                    if run.stop_requested:
                        run.state, run.reason = "stopped", "stop_requested"
                        run.message = "Stopped by the owner before the next question."
                        break
                if plan["source"]["kind"] == "loaded":
                    problem = self._loaded_source_problem(plan, reviewed=None,
                                                          require_alive=False)
                    if problem is not None:
                        self._halt(run, "source_changed", problem)
                        break
                prof = plan["profiles"][slot.profile_index - 1]
                if slot.conversation_key != current_key:
                    conv_id, err = self._open_conversation(run, prof)
                    current_key = slot.conversation_key
                    if conv_id is None:
                        self._halt(run, err.split(":", 1)[0], err)
                        break
                prompt = plan["prompts"][slot.prompt_index - 1]
                rid = f"{run.run_id}-s{slot.index:04d}"
                with run.lock:
                    if run.stop_requested:  # atomic with dispatch: no send after Stop
                        run.state, run.reason = "stopped", "stop_requested"
                        run.message = "Stopped by the owner before the next question."
                        break
                    slot.request_id = rid
                    slot.conversation_id = conv_id
                    slot.outcome = "running"
                    slot.started_at_utc = utc_now_iso()
                    run.current_slot = slot.index
                    run.current_request_id = rid
                    cancel = threading.Event()
                    run.current_cancel = cancel
                if self.dispatch_hook is not None:
                    self.dispatch_hook(run, slot)
                st, res = run.worker.ask(
                    conversation_id=conv_id,
                    snapshot_handle=run.handle,
                    request_id=rid,
                    question=prompt["text"],
                    attached_object_ids=list(prompt["references"]) or None,
                    cancel_event=cancel,
                )
                with run.lock:
                    run.current_request_id = None
                    run.current_cancel = None
                    slot.finished_at_utc = utc_now_iso()
                    slot.status = res.get("status")
                    slot.termination = res.get("termination")
                    slot.error_code = res.get("error_code")
                    slot.error = res.get("error")
                    trace = res.get("trace") or {}
                    slot.elapsed_ms = (trace.get("summary") or {}).get("question_elapsed_ms")
                    if slot.status is None:  # rejected before a question record existed
                        slot.outcome = "failed"
                    elif slot.status in ("refusal",) or (
                        slot.status == "partial" and slot.termination == "length"
                    ):
                        slot.outcome = "returned_incomplete"
                    else:
                        slot.outcome = classify_outcome(slot.status)
                if slot.status is not None:
                    order = self._local_order(run, conv_id, rid)
                    slot.local_question_number = order
                    err = self._checkpoint(run, slot.conversation_key, conv_id)
                    if err is not None:
                        self._halt(run, "export_failed", err)
                        break
                self._write_manifest(run)
                if slot.outcome == "interrupted":
                    with run.lock:
                        run.state, run.reason = "stopped", "stop_requested"
                        run.message = "Stopped by the owner during a question."
                    break
                if slot.outcome == "failed":
                    reason = slot.termination or slot.error_code or "request_failed"
                    if slot.error_code == "stale_snapshot":
                        reason = "snapshot_expired"
                    self._halt(run, reason, slot.error or "The question did not complete.")
                    break
            else:
                with run.lock:
                    if run.state == "running":
                        run.state, run.reason = "completed", None
                        run.message = "All planned questions were sent."
        except Exception as exc:  # noqa: BLE001
            log.exception("runner execution failed")
            self._halt(run, "internal_error", f"Unexpected {type(exc).__name__}.")
        finally:
            with run.lock:
                if run.state == "running":
                    run.state, run.reason = "halted", "internal_error"
                run.current_slot = None
                run.current_request_id = None
                run.current_cancel = None
                run.finished_at_utc = utc_now_iso()
                run.wall_ms = round((time.monotonic() - run.started_mono) * 1000.0)
            self._manual.shared.gate.unreserve(run.run_id)
            self._finalize(run)

    def _halt(self, run: Run, reason: str, message: str) -> None:
        with run.lock:
            run.state, run.reason, run.message = "halted", reason, message

    @staticmethod
    def _local_order(run: Run, conv_id: str, rid: str) -> int | None:
        st, ev = run.worker.get_events(conversation_id=conv_id, request_id=rid, after_seq=0)
        if st != 200 or not ev.get("trace"):
            return None
        for e in ev["trace"].get("events") or []:
            if e.get("type") == "question_accepted":
                pay = e.get("payload") or {}
                if isinstance(pay.get("order"), int):
                    return pay["order"]
        conv = run.worker._conv  # noqa: SLF001 - read-only lookup of the local question order
        q = conv.questions_by_id.get(rid) if conv is not None else None
        return q.order if q is not None else None

    @staticmethod
    def _prompts_doc(plan: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema": PROMPTS_SCHEMA,
            "suite": plan["suite"],
            "source": plan["source"],
            "prompts": [
                {"index": i, "id": p["id"], "text": p["text"],
                 "references": list(p["references"]),
                 "resolved_references": plan["prompt_references"][i - 1]}
                for i, p in enumerate(plan["prompts"], start=1)
            ],
        }

    # ----------------------------------------------------------------- packaging
    def _final_question(self, run: Run, slot: Slot) -> dict[str, Any] | None:
        if slot.request_id is None:
            return None
        exp = run.conversations.get(slot.conversation_key, {}).get("last_export") or {}
        return next((q for q in exp.get("questions", [])
                     if q.get("question_id") == slot.request_id), None)

    def _diagnostics(self, run: Run) -> dict[str, Any]:
        per = []
        for p in run.plan["profiles"]:
            recs = [self._final_question(run, s) for s in run.slots
                    if s.profile_index == p["index"]]
            per.append({"profile_index": p["index"], "profile_name": p["name"],
                        "model": p["settings"]["model"], **intent_counts(recs)})
        overall = intent_counts([self._final_question(run, s) for s in run.slots])
        return {
            "note": ("Factual counts over final server records. Denominator: normally "
                     "completed answers and clarifications. Not a quality assessment."),
            "per_profile": per,
            "overall": overall,
        }

    def _write_manifest(
        self, run: Run, *, final_status: str | None = None,
        final_errors: list[str] | None = None,
    ) -> None:
        plan = run.plan
        artifacts = []
        for key in sorted(run.conversations):
            pair = self._committed_pair(run, key)
            for fname, path in sorted((pair or {}).items()):
                artifacts.append({"path": f"{key}/{fname}",
                                  "sha256": _sha256_bytes(path.read_bytes())})
        for fname in ("prompts.json", "execution-summary.md"):
            path = run.run_dir / fname
            if path.is_file():
                artifacts.append({"path": fname, "sha256": _sha256_bytes(path.read_bytes())})
        export_git = next((c.get("last_export", {}).get("export", {}).get("git_sha")
                           for c in run.conversations.values()), None)
        with run.lock:
            manifest = {
                "schema": BATCH_SCHEMA,
                "batch_id": run.run_id,
                "plan_id": plan["plan_id"],
                "plan_fingerprint": plan["plan_fingerprint"],
                "created_at_utc": plan["created_at_utc"],
                "started_at_utc": run.started_at_utc,
                "finished_at_utc": run.finished_at_utc,
                "wall_time_ms": run.wall_ms,
                "app": {"git_sha": export_git,
                        "git_sha_availability": "recorded" if export_git else "unavailable"},
                "execution_mode": plan["execution_mode"],
                "execution_path": plan.get("execution_path"),
                "outcome": {"state": run.state, "reason": run.reason, "message": run.message},
                "package": {"status": final_status or "in_progress",
                            "validation_errors": list(final_errors or [])},
                "source": plan["source"],
                "suite": plan["suite"],
                "profiles": plan["profiles"],
                "mode": plan["mode"],
                "repetitions": plan["repetitions"],
                "instructions": plan["instructions"],
                "tool_catalog_sha256": plan["tool_catalog_sha256"],
                "consent": {"scope": plan["disclosure"],
                            "authorized_by": "explicit reviewed start of this plan",
                            "plan_fingerprint": plan["plan_fingerprint"]},
                "variations": (
                    [{"kind": "sample_override",
                      "suite_designated_sample": plan["source"]["suite_designated_sample"],
                      "used_sample": plan["source"]["sample_key"]}]
                    if plan["source"].get("sample_override") else []
                ),
                "slots": [
                    s.to_dict() | {"artifact_dir": s.conversation_key if s.request_id else None}
                    for s in run.slots
                ],
                "conversations": [
                    {"key": k, "conversation_id": c.get("conversation_id"),
                     "export_id": c.get("export_id"),
                     "json": f"{k}/investigation.json", "markdown": f"{k}/investigation.md"}
                    for k, c in sorted(run.conversations.items())
                ],
                "counts": {o: sum(1 for s in run.slots if s.outcome == o) for o in OUTCOMES}
                | {"planned": len(run.slots)},
                "intent_diagnostics": self._diagnostics(run),
                "artifacts": artifacts,
                "retention": (f"The newest {self._retention} run folders are kept under the "
                              "runner output root; older run folders are deleted when a new "
                              "run starts."),
            }
        self._write(run.run_dir / "manifest.json",
                    json.dumps(manifest, indent=2, ensure_ascii=False, allow_nan=False) + "\n")

    def _finalize(self, run: Run) -> None:
        """Package the run, then publish exactly one settled package state (WB-46).

        Ready is published only after validation and the final manifest write. Every failure
        path (summary, validation, member enumeration, final manifest) still settles the
        in-memory state, so the browser can never poll a pending package forever. Messages
        name the stage and exception type only: no paths or raw exception text reach the
        manifest or the browser. No lock is held across file I/O.
        """
        errors: list[str] = []
        status = "failed"
        files: list[str] = []
        try:
            if self.finalize_hook is not None:
                self.finalize_hook(run)
            with run.lock:
                outcome = {"state": run.state, "reason": run.reason, "message": run.message,
                           "wall_ms": run.wall_ms, "started_at_utc": run.started_at_utc,
                           "finished_at_utc": run.finished_at_utc}
            try:
                self._write(run.run_dir / "execution-summary.md", render_execution_summary(
                    run.plan, [s.to_dict() for s in run.slots], self._conversation_usage(run),
                    self._diagnostics(run), outcome))
            except Exception as exc:  # noqa: BLE001
                log.exception("execution summary could not be written")
                errors.append(f"execution-summary.md: could not be written ({type(exc).__name__})")
            try:
                errors.extend(self._validate_package(run))
            except Exception as exc:  # noqa: BLE001
                log.exception("package validation raised")
                errors.append(f"validation: unexpected {type(exc).__name__}; the package was "
                              "not verified")
            status = "complete" if not errors else "partial"
            try:
                # Final manifest first; the package is only reported finished afterwards.
                self._write_manifest(run, final_status=status, final_errors=errors)
            except Exception as exc:  # noqa: BLE001
                log.exception("final manifest could not be written")
                status = "partial"
                errors.append(f"manifest.json: final manifest could not be written "
                              f"({type(exc).__name__}); the archived manifest is an earlier "
                              "in-progress copy")
            try:
                files = sorted(self._members(run))
            except Exception as exc:  # noqa: BLE001
                log.exception("package members could not be listed")
                files = []
                errors.append(f"package files could not be listed ({type(exc).__name__})")
            if not files:
                status = "failed"
        except Exception as exc:  # noqa: BLE001
            log.exception("packaging failed")
            status = "failed"
            errors.append(f"packaging: unexpected {type(exc).__name__}")
        finally:
            recovery = None
            if status == "failed":
                try:
                    kept = sorted(k for k in run.conversations
                                  if self._committed_pair(run, k) is not None)
                except Exception:  # noqa: BLE001
                    kept = []
                recovery = {
                    "committed_checkpoints": kept,
                    "note": ("No downloadable package. Committed question records, if any, "
                             "remain in this run's folder under the runner output root on "
                             "this computer."),
                }
            with run.lock:
                run.package = {"status": status, "validation_errors": errors, "files": files}
                if recovery is not None:
                    run.package["recovery"] = recovery

    def _conversation_usage(self, run: Run) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for key, c in run.conversations.items():
            per_q = {q["question_id"]: q for q in (c.get("last_export") or {}).get(
                "usage", {}).get("per_question", [])}
            out[key] = per_q
        return out

    def _validate_package(self, run: Run) -> list[str]:
        errors: list[str] = []
        for key, c in sorted(run.conversations.items()):
            pair = self._committed_pair(run, key)
            if pair is None:
                errors.append(f"{key}: no committed checkpoint")
                continue
            jpath, mpath = pair["investigation.json"], pair["investigation.md"]
            try:
                doc = json.loads(jpath.read_text(encoding="utf-8"))
                md = mpath.read_text(encoding="utf-8")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{key}: unreadable pair ({type(exc).__name__})")
                continue
            errs = validate_investigation_export(doc)
            errors.extend(f"{key}: {e}" for e in errs)
            if render_investigation_markdown(doc) != md:
                errors.append(f"{key}: Markdown does not match its JSON export")
            if (doc.get("export") or {}).get("conversation_id") != c.get("conversation_id"):
                errors.append(f"{key}: conversation ID does not match the manifest")
            plan_src = run.plan["source"]
            if plan_src["kind"] == "loaded":
                got = doc.get("source") or {}
                if got.get("snapshot_id") != plan_src["snapshot_id"] or (
                    got.get("projection_digest") != plan_src["projection_digest"]
                ):
                    errors.append(f"{key}: exported source does not match the reviewed plan")
        for s in run.slots:
            if s.request_id and s.status is not None and self._final_question(run, s) is None:
                errors.append(f"slot {s.index}: question {s.request_id} missing from export")
        return errors

    @staticmethod
    def _committed_pair(run: Run, key: str) -> dict[str, Path] | None:
        """Files of the one committed generation of ``key`` (WB-32), or None."""
        base = run.run_dir / key
        try:
            gen = int(json.loads((base / ".committed").read_text(encoding="utf-8"))["generation"])
        except Exception:  # noqa: BLE001
            return None
        gdir = base / ".gen" / f"{gen:04d}"
        pair = {f: gdir / f for f in ("investigation.json", "investigation.md")}
        return pair if all(p.is_file() for p in pair.values()) else None

    def _package_files(self, run: Run) -> list[tuple[str, Path]]:
        """Public relative ZIP path -> on-disk file (committed generations only)."""
        out: list[tuple[str, Path]] = []
        for fname in ("manifest.json", "prompts.json", "execution-summary.md"):
            if (run.run_dir / fname).is_file():
                out.append((fname, run.run_dir / fname))
        for key in sorted(run.conversations):
            pair = self._committed_pair(run, key)
            if pair is not None:
                out.extend((f"{key}/{f}", p) for f, p in sorted(pair.items()))
        return [(rel, p) for rel, p in out if _MEMBER_RE.match(rel)]

    def _members(self, run: Run) -> list[str]:
        return [rel for rel, _p in self._package_files(run)]

    def download(self, body: dict[str, Any]) -> tuple[int, Any, str]:
        """ZIP of the run folder's batch files (server-issued run IDs only)."""
        run = self._get_run_exact(body.get("run_id"))
        if run is None:
            return 404, {"error_code": "run_not_found", "error": "Run not found."}, ""
        # WB-46: the same predicate as status. Never serve a pending archive.
        with run.lock:
            finished = run.finished()
            pkg_status = run.package.get("status")
        if not finished:
            return 409, {"error_code": "package_pending", "package_status": pkg_status,
                         "error": "Investigation records are still being prepared. Wait for "
                                  "the package to be ready, then download."}, ""
        if pkg_status == "failed":
            return 409, {"error_code": "package_failed", "package_status": pkg_status,
                         "error": "No package could be prepared for this run."}, ""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, path in sorted(self._package_files(run)):
                data = path.read_bytes()
                info = zipfile.ZipInfo(f"{run.run_id}/{rel}", date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, data)
        suffix = "-partial" if pkg_status == "partial" else ""
        return 200, buf.getvalue(), f"thermalfea-{run.run_id}{suffix}.zip"


# ---------------------------------------------------------------------------
# Execution summary (factual, plan order)
# ---------------------------------------------------------------------------


def _fmt_int(v: Any) -> str:
    return f"{v:,}" if isinstance(v, int) else "unavailable"


def _fmt_ratio(r: dict[str, Any]) -> str:
    if not r["of"]:
        return f"{r['count']} of 0 (unavailable)"
    return f"{r['count']} of {r['of']}"


def render_execution_summary(
    plan: dict[str, Any],
    slots: list[dict[str, Any]],
    usage_by_conv: dict[str, dict[str, Any]],
    diagnostics: dict[str, Any],
    outcome: dict[str, Any],
) -> str:
    """Plain factual summary: coverage, outcomes, timing, usage and intent-signal counts."""
    pv = plan.get("execution_path") or execution_path_view(
        "offline_fixture" if plan["execution_mode"] == "simulated" else "unknown")
    head = (f"SIMULATED ({pv['label']}) — not live model evidence" if pv["simulated"] is True
            else "LIVE via OpenRouter" if pv["key"] == "live_openrouter"
            else f"UNKNOWN TRANSPORT ({pv['label']}) — not verified live model evidence")
    lines = [
        "# Execution summary",
        "",
        f"**{head}** · "
        f"Plan `{plan['plan_id']}` · suite `{plan['suite']['suite_id']}` "
        f"version {plan['suite']['revision']} · {source_label(plan['source'])} · "
        f"mode `{plan['mode']}` · repetitions {plan['repetitions']}",
        "",
        "This is an operational record of what was sent and what came back. It contains no "
        "grading, ranking or correctness assessment.",
        "",
        f"- **Run state:** `{outcome['state']}`"
        + (f" (`{outcome['reason']}`)" if outcome.get("reason") else "")
        + (f" — {outcome['message']}" if outcome.get("message") else ""),
        f"- **Started / finished (UTC):** {outcome.get('started_at_utc')} / "
        f"{outcome.get('finished_at_utc') or 'not finished'}",
        f"- **Total wall time:** {_fmt_int(outcome.get('wall_ms'))} ms",
    ]
    counts = {o: sum(1 for s in slots if s["outcome"] == o) for o in OUTCOMES}
    lines += [
        "",
        "## Coverage",
        "",
        "| Planned | Completed | Returned incomplete | Failed | Interrupted | Unattempted |",
        "|---:|---:|---:|---:|---:|---:|",
        f"| {len(slots)} | {counts['completed']} | {counts['returned_incomplete']} | "
        f"{counts['failed']} | {counts['interrupted']} | {counts['unattempted']} |",
        "",
        "## Questions in plan order",
        "",
        "| Slot | Profile | Rep | Prompt | Outcome | Status / termination | Local Q | "
        "Provider calls | Tool attempts (rejected) | Prompt / completion tokens | "
        "Reported USD | Provider ms | Question ms |",
        "|---:|---|---:|---|---|---|---:|---:|---|---|---:|---:|---:|",
    ]
    tot = {"calls": 0, "pt": 0, "ct": 0, "usd": 0.0, "usd_known": 0, "prov_ms": 0.0,
           "attempts": 0, "rejected": 0, "q_with_usage": 0, "q_missing_cost": 0}
    for s in slots:
        prof = plan["profiles"][s["profile_index"] - 1]
        u = usage_by_conv.get(s["conversation_key"], {}).get(s["request_id"] or "", None)
        if u:
            tot["calls"] += u.get("provider_calls") or 0
            tot["pt"] += u.get("prompt_tokens") or 0
            tot["ct"] += u.get("completion_tokens") or 0
            tot["attempts"] += u.get("tool_attempts") or 0
            tot["rejected"] += u.get("tool_rejected") or 0
            tot["prov_ms"] += float(u.get("provider_time_ms") or 0.0)
            tot["q_with_usage"] += 1
            if isinstance(u.get("reported_usd"), int | float):
                tot["usd"] += float(u["reported_usd"])
            known, calls = u.get("cost_known_calls") or 0, u.get("provider_calls") or 0
            tot["usd_known"] += known
            if known < calls:
                tot["q_missing_cost"] += 1
        usd = (u.get("reported_usd_decimal") if u and (u.get("cost_known_calls") or 0)
               == (u.get("provider_calls") or 0) else ("partial/unknown" if u else "—"))
        lines.append(
            f"| {s['index']} | P{s['profile_index']} {prof['name']} | {s['repetition']} | "
            f"{s['prompt_id']} | {s['outcome']} | "
            f"{s.get('status') or '—'} / {s.get('termination') or '—'} | "
            f"{s.get('local_question_number') or '—'} | "
            f"{u.get('provider_calls') if u else '—'} | "
            f"{(str(u.get('tool_attempts')) + ' (' + str(u.get('tool_rejected')) + ')') if u else '—'} | "  # noqa: E501
            f"{(_fmt_int(u.get('prompt_tokens')) + ' / ' + _fmt_int(u.get('completion_tokens'))) if u else '—'} | "  # noqa: E501
            f"{usd} | {u.get('provider_time_ms') if u else '—'} | "
            f"{u.get('question_elapsed_ms') if u else '—'} |"
        )
    lines += [
        "",
        "## Totals",
        "",
        f"- Provider calls: {tot['calls']:,}; tool attempts: {tot['attempts']:,} "
        f"({tot['rejected']:,} rejected)",
        f"- Prompt / completion tokens reported: {tot['pt']:,} / {tot['ct']:,} "
        f"(over {tot['q_with_usage']} question records with usage)",
        f"- Known reported spend: ${tot['usd']:.6f} over {tot['usd_known']} calls with a "
        f"reported cost; {tot['q_missing_cost']} question(s) have calls without a reported "
        "cost (unavailable, not zero)",
        f"- Summed provider elapsed time: {tot['prov_ms']:.1f} ms (time spent waiting on "
        f"provider calls); total wall time: {_fmt_int(outcome.get('wall_ms'))} ms",
        "- Stopping locally does not guarantee zero upstream cost for an in-flight call.",
    ]
    notes = [s for s in slots if s["outcome"] in ("failed", "interrupted")]
    if notes:
        lines += ["", "## Interruption and failure notes", ""]
        for s in notes:
            lines.append(f"- Slot {s['index']} ({s['prompt_id']}): `{s['outcome']}` — "
                         f"{(s.get('error') or s.get('termination') or '').strip()}")
    lines += ["", "## Intent-signal counts", "",
              diagnostics["note"], "",
              "| Scope | Eligible | Answers | Clarifications | Valid marker | Absent | "
              "Malformed | Conflicting | Basis explicit | Basis inferred | Intent unknown | "
              "Explicit/inferred disagreement | Excluded (not completed) | Unattempted |",
              "|---|---:|---:|---:|---|---|---|---|---|---|---|---|---:|---:|"]
    rows = [(f"P{d['profile_index']} {d['profile_name']} ({d['model']})", d)
            for d in diagnostics["per_profile"]] + [("Overall", diagnostics["overall"])]
    for label, d in rows:
        lines.append(
            f"| {label} | {d['eligible_completed']} | {d['answers']} | {d['clarifications']} | "
            f"{_fmt_ratio(d['signal_valid'])} | {_fmt_ratio(d['signal_absent'])} | "
            f"{_fmt_ratio(d['signal_malformed'])} | {_fmt_ratio(d['signal_conflicting'])} | "
            f"{_fmt_ratio(d['basis_explicit_signal'])} | {_fmt_ratio(d['basis_inferred'])} | "
            f"{_fmt_ratio(d['intent_unknown'])} | "
            f"{_fmt_ratio(d['explicit_inferred_disagreement'])} | "
            f"{d['excluded_not_completed']} | {d['unattempted']} |"
        )
    ov = diagnostics["overall"]
    if "signal_valid_inline" in ov:
        lines += ["", "Valid markers by format (Overall): canonical line "
                  f"{_fmt_ratio(ov['signal_valid_canonical'])}, inline suffix "
                  f"{_fmt_ratio(ov['signal_valid_inline'])}, placement not recorded "
                  f"{_fmt_ratio(ov['signal_placement_unrecorded'])}. Recognition and format "
                  "compliance are counted separately; none is a quality measure."]
    lines.append("")
    return "\n".join(lines)
