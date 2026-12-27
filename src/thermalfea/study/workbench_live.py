"""Server-side read-only Live OpenRouter controller for Workbench 2C.0.

Responsibilities:
  - Bounded opaque snapshot handle cache (no geometry rebuild inside chat turns).
  - Versioned local Agent Profile management and explicit model/settings activation.
  - Server-owned conversation transcript, canonical context projection, multi-reference
    validation, monotonic live event stream, and advisory real/simulated usage ledgers.
  - Bounded read-only ask loop with Stop, repeated-failure guard, model-mismatch check,
    and canonical ``thermalfea-investigation/1`` JSON/Markdown export.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .openrouter_adapter import (
    DEFAULT_TIMEOUT_S,
    HttpTransport,
    OpenRouterConfig,
    stdlib_https_transport,
)
from .record import new_id
from .revision_label import rev_name
from .workbench_analytical import (
    extract_wall_model,
    is_live_eligible_snapshot,
    summarize_attached_object,
    wall_tool_catalog,
)
from .workbench_ask import AskRun, _intent_view
from .workbench_context import (
    MAX_BLOCK_BYTES,
    build_context_block,
    context_policy,
    policy_expansions,
    policy_support,
)
from .workbench_events import (
    ConversationState,
    QuestionRecord,
    UsageLedger,
    check_context_capacity,
    project_history,
    validate_references,
)
from .workbench_export import (
    build_investigation_export,
    render_investigation_markdown,
)
from .workbench_fixture import (
    EXECUTION_PATHS,
    classify_execution_path,
    execution_path_view,
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from .workbench_inspection import (
    INSPECTION_INSTRUCTION_VERSION,
    InspectionIndex,
    make_import_source,
    run_local_tool,
)
from .workbench_intent import (
    INTENT_MARKER_RULE,
)
from .workbench_profiles import (
    DEFAULT_PROFILE_MAX_OUTPUT_TOKENS,
    DEFAULT_PROFILE_MAX_PROVIDER_CALLS,
    DEFAULT_PROFILE_MAX_TOOL_CALLS,
    DEFAULT_PROFILE_REPEATED_FAILURE_GUARD,
    CorruptProfileStoreError,
    ProfileConflictError,
    ProfileStore,
    ProfileValidationError,
    UnsupportedSettingError,
    build_profile_snapshot,
    unsupported_settings,
    validate_profile_settings,
)
from .workbench_sharing import (
    REVIEW_TTL_S,
    SharingGrant,
    build_share_preview,
    grant_problem,
)
from .workbench_source import SourceContext
from .workbench_trace import (
    estimate_input_context,
    link_rejections_and_recoveries,
    summarize_question_trace,
    utc_now_iso,
)

__all__ = [
    "LiveWorkbenchController",
    "SnapshotCache",
    "WALL_SYSTEM_PROMPT",
    "make_offline_fixture_config",
    "make_offline_fixture_transport",
]

MAX_QUESTION_CHARS = 2000
SNAPSHOT_TTL_S = 1800.0
SNAPSHOT_CACHE_MAX = 8

WALL_SYSTEM_PROMPT = """\
You are a read-only thermal engineering assistant for a two-slab planar conduction wall in \
ThermalFEA Workbench.
Rules:
1. You have exactly two read-only tools: inspect_wall and compare_joint. Use them for all model \
properties and numerical estimates; never invent dimensions, conductivities, temperatures, heat \
rates, or resistances from memory.
2. You cannot modify the model, approve proposals, apply changes, or run finite-element solves. \
If asked to edit, apply, or solve, clearly explain the read-only limit and offer a hypothetical \
1D steady estimate if helpful.
3. Preserve an explicit numeric trial conductance requested by the engineer even when the desired \
outcome points in the opposite direction (for example, if asked whether increasing h from 1,000 \
to 2,000 reduces heat loss, evaluate 2,000 directly and explain why heat flow rises under fixed \
face temperatures; distinguish any alternative design suggestion separately).
4. If the engineer's design goal is ambiguous (such as "Improve the joint"), ask a concise \
clarification question (less heat loss vs. better thermal contact) without guessing.
5. If an unassigned exterior edge is present (such as the asymmetric wall top edge), state \
clearly that no boundary condition was assigned there and that the 1D steady estimate assumes \
zero flux, distinct from explicitly assigned insulation.
6. Keep explanations brief and clear. ThermalFEA displays the authoritative numeric table from \
tool outputs; focus on explaining the physical mechanism and assumptions in plain language.
7. When the engineer asks about a change that compare_joint cannot model directly, distinguish \
(a) the requested change, (b) what ThermalFEA actually calculated, (c) which quantities transfer \
and which do not (for example, total resistance vs. joint temperature drop), (d) assumptions, \
and (e) any independently derived values. If you run an equivalent joint trial, optionally pass \
a short basis_note describing how it relates to the question. Use simple Markdown tables when \
comparing cases.
""" + INTENT_MARKER_RULE

_PROMPT_SHA256 = hashlib.sha256(WALL_SYSTEM_PROMPT.encode("utf-8")).hexdigest()
_INSTRUCTION_ID = f"inst-{_PROMPT_SHA256[:12]}"


@dataclass(frozen=True)
class CachedSnapshot:
    handle: str
    snapshot: dict[str, Any]
    wall: dict[str, Any] | None
    eligible: bool
    sample_key: str
    build_id: str
    revision: int | None
    created_at: float
    source: SourceContext | None = None
    #: 2C.1: server-issued per-load identity and the read-only inspection context
    #: (local by default; sending to a provider additionally requires a grant).
    snapshot_id: str = ""
    inspection: SourceContext | None = None


_WALL_CATALOG = wall_tool_catalog()


def make_wall_source(snapshot: dict[str, Any], wall: dict[str, Any]) -> SourceContext:
    """Frozen source context for a built-in sample wall (historical prompt and catalog)."""
    rev = wall.get("source_revision")
    rev_tag = rev_name(rev) if rev is not None else "baseline"
    header = (
        f"Active wall: {wall['model_name']} (sample={wall['sample_key']}, source={rev_tag})."
    )
    src = (snapshot.get("meta") or {}).get("source") or {}
    study_rev = (snapshot.get("study") or {}).get("revision")
    return SourceContext(
        kind="sample_wall",
        snapshot=snapshot,
        catalog=_WALL_CATALOG,
        system_prompt=WALL_SYSTEM_PROMPT,
        instruction_id=_INSTRUCTION_ID,
        sample_key=str(src.get("sample_key") or ""),
        revision=(
            int(study_rev)
            if isinstance(study_rev, int) and not isinstance(study_rev, bool)
            else None
        ),
        header=lambda: header,
        summarize_reference=lambda oid: summarize_attached_object(snapshot, oid),
        reference_source_identity=str(src.get("sample_key") or src.get("label") or "wall"),
        wall=wall,
    )


class SnapshotCache:
    """Bounded in-memory cache mapping opaque handles to server-built snapshots."""

    def __init__(
        self,
        *,
        max_entries: int = SNAPSHOT_CACHE_MAX,
        ttl_s: float = SNAPSHOT_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_entries = max_entries
        self._ttl_s = ttl_s
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, CachedSnapshot] = OrderedDict()

    def _prune_locked(self, now_ts: float) -> None:
        expired = [k for k, v in self._entries.items() if now_ts - v.created_at > self._ttl_s]
        for k in expired:
            del self._entries[k]
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def put(self, snapshot: dict[str, Any]) -> str:
        """Store a snapshot under a fresh unpredictable handle and return the handle."""
        now_ts = self._clock()
        handle = secrets.token_urlsafe(18)
        eligible = is_live_eligible_snapshot(snapshot)
        wall = extract_wall_model(snapshot) if eligible else None
        source = make_wall_source(snapshot, wall) if (eligible and wall is not None) else None
        snapshot_id = f"snap-{secrets.token_hex(6)}"
        inspection = None
        if isinstance(snapshot.get("inspection"), dict):
            try:
                inspection = make_import_source(snapshot, InspectionIndex(snapshot, snapshot_id))
            except ValueError:
                inspection = None
        meta = snapshot.get("meta") or {}
        src = meta.get("source") or {}
        rev = (snapshot.get("study") or {}).get("revision")
        entry = CachedSnapshot(
            handle=handle,
            snapshot=snapshot,
            wall=wall,
            eligible=eligible and wall is not None,
            sample_key=str(src.get("sample_key") or ""),
            build_id=str((snapshot.get("geometry") or {}).get("build_id") or ""),
            revision=int(rev) if isinstance(rev, int) and not isinstance(rev, bool) else None,
            created_at=now_ts,
            source=source,
            snapshot_id=snapshot_id,
            inspection=inspection,
        )
        with self._lock:
            self._prune_locked(now_ts)
            self._entries[handle] = entry
        return handle

    def get(self, handle: str) -> CachedSnapshot | None:
        if not isinstance(handle, str) or not handle.strip():
            return None
        now_ts = self._clock()
        with self._lock:
            self._prune_locked(now_ts)
            entry = self._entries.get(handle)
            if entry is None:
                return None
            self._entries.move_to_end(handle)
            return entry

    def adopt(self, entry: CachedSnapshot) -> str:
        """Store an existing entry under a fresh handle, keeping its identity (2C.2A.1).

        The snapshot, its server-issued ``snapshot_id`` and its frozen inspection context are
        reused unchanged, so an Investigation worker sees exactly what the reviewed manual
        load showed (same object IDs, header and inspection IDs).
        """
        now_ts = self._clock()
        handle = secrets.token_urlsafe(18)
        adopted = dataclasses.replace(entry, handle=handle, created_at=now_ts)
        with self._lock:
            self._prune_locked(now_ts)
            self._entries[handle] = adopted
        return handle

    def put_source(self, snapshot: dict[str, Any], source: SourceContext) -> str:
        """Store a ready source context (3A proposal-only engineering source) under a handle."""
        now_ts = self._clock()
        handle = secrets.token_urlsafe(18)
        entry = CachedSnapshot(handle=handle, snapshot=snapshot, wall=None, eligible=False,
                               sample_key="", build_id="", revision=source.revision,
                               created_at=now_ts, source=source,
                               snapshot_id=f"snap-{secrets.token_hex(6)}")
        with self._lock:
            self._prune_locked(now_ts)
            self._entries[handle] = entry
        return handle

    def latest_import(self) -> CachedSnapshot | None:
        """Most recently loaded imported model or study (2C.2A.1), or None.

        Ordered by load time, not by last access, so resolving an older handle does not
        make it look current.
        """
        now_ts = self._clock()
        with self._lock:
            self._prune_locked(now_ts)
            imports = [(e.created_at, i, e) for i, e in enumerate(self._entries.values())
                       if not e.eligible and e.inspection is not None
                       and e.inspection.kind == "import"]
        return max(imports, key=lambda t: (t[0], t[1]))[2] if imports else None

    def latest_for_sample(self, sample_key: str) -> CachedSnapshot | None:
        """Most recent live-eligible entry built from built-in sample ``sample_key``."""
        now_ts = self._clock()
        with self._lock:
            self._prune_locked(now_ts)
            for entry in reversed(self._entries.values()):
                src = (entry.snapshot.get("meta") or {}).get("source") or {}
                is_sample = src.get("kind") == "sample"
                if entry.eligible and entry.sample_key == sample_key and is_sample:
                    return entry
        return None


class DispatchGate:
    """Process-wide single-flight gate shared by the manual session and the runner (2C.0.3).

    One provider-bound question runs at a time across every controller. While an
    investigation run holds a reservation, only that run's worker may dispatch; manual
    questions are refused with an explanation instead of interleaving with the batch.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._holder: str | None = None
        self._reservation: str | None = None

    def reserve(self, run_id: str) -> bool:
        with self._lock:
            if self._reservation is not None or self._holder is not None:
                return False
            self._reservation = run_id
            return True

    def unreserve(self, run_id: str) -> None:
        with self._lock:
            if self._reservation == run_id:
                self._reservation = None

    def try_acquire(self, label: str) -> str | None:
        """Claim the gate for ``label``; return None on success or a refusal message."""
        with self._lock:
            if self._reservation is not None and label != f"runner:{self._reservation}":
                return (
                    "An investigation run is in progress. Manual questions are paused until it "
                    "finishes or you stop it (Investigations panel)."
                )
            if self._holder is not None:
                return "Another question is waiting for the provider. Wait or click Stop."
            self._holder = label
            return None

    def release(self, label: str) -> None:
        with self._lock:
            if self._holder == label:
                self._holder = None

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {"holder": self._holder, "reservation": self._reservation}


@dataclass
class SharedExecution:
    """State shared by every controller in one server process (usage is accounted once)."""

    real_usage: UsageLedger = field(default_factory=UsageLedger)
    simulated_usage: UsageLedger = field(default_factory=UsageLedger)
    gate: DispatchGate = field(default_factory=DispatchGate)
    unknown_charge: bool = False
    unknown_charge_reason: str = ""


def _poll_state_token(trace: dict[str, Any], usage: dict[str, Any]) -> str:
    """Digest of everything a request-scoped poll reply would show (WB-30).

    The live elapsed time of a running question advances on every call, so it enters the
    digest in whole seconds: an otherwise idle running question is re-sent at most once a
    second. Every other field (events, status, attempts, usage, adjustments) is exact.
    """
    summary = trace.get("summary") if isinstance(trace.get("summary"), dict) else None
    if summary is not None and isinstance(summary.get("question_elapsed_ms"), int | float):
        whole_s = int(summary["question_elapsed_ms"] // 1000)
        trace = {**trace, "summary": {**summary, "question_elapsed_ms": whole_s}}
    blob = json.dumps([trace, usage], sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def _carry_grant(
    old: ConversationState, new: ConversationState, transition: dict[str, Any] | None
) -> None:
    """Keep an import's grant across Clear / Apply (2C.1); a new model needs renewal.

    The grant stays bound to its approved model: after a model switch every send is blocked
    until the engineer reviews sharing for the new model (history follows only then).
    """
    grant = old.grant
    if grant is None:
        return
    if new is not old:
        grant = copy.copy(grant)
        grant.conversation_id = new.conversation_id
        grant.sent_categories = dict(old.grant.sent_categories)
        grant.sent_object_ids = set(old.grant.sent_object_ids)
        new.grant = grant
    if transition is not None and transition.get("new_model") != grant.model:
        transition["sharing_scope_outcome"] = "sharing_renewal_required"
        new.emit_conversation_event("sharing_renewal_required", payload={
            "grant_id": grant.grant_id, "approved_model": grant.model,
            "active_model": transition.get("new_model"),
        })
    elif transition is not None:
        wider = policy_expansions(grant.context_policy,
                                  context_policy(new.active_profile["settings"]))
        if wider:
            transition["sharing_scope_outcome"] = "sharing_renewal_required"
            new.emit_conversation_event("sharing_renewal_required", payload={
                "grant_id": grant.grant_id, "reason": "context_policy_expanded",
                "expanded": wider,
            })


_HISTORY_TEXT = {"full": "all eligible earlier exchanges", "recent": "the most recent exchanges",
                 "current_only": "no earlier exchanges"}
_DIRECTORY_TEXT = {"off": "no object directory",
                   "referenced": "a directory of objects already referenced or returned",
                   "all": "a directory of all inspectable objects (ID, kind, name)"}
_PRIOR_TEXT = {"none": "no earlier tool information",
               "calculation_summaries": "existing calculation summaries (none for imports)",
               "selected": "earlier inspection results you select",
               "all_compatible": "all compatible earlier inspection results"}


def _context_disclosure(policy: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    """Plain-language summary and details of what the context policy sends (2C.2A)."""
    hist = _HISTORY_TEXT.get(policy["history_mode"], policy["history_mode"])
    if policy["history_mode"] == "recent":
        hist = f"the most recent {policy['recent_exchanges']} exchange(s)"
    summary = (f"Each question is sent with {hist}, "
               f"{_DIRECTORY_TEXT[policy['object_directory']]} and "
               f"{_PRIOR_TEXT[policy['prior_tool_information']]}.")
    d = block["report"].get("directory")
    details = [
        "Now: " + (f"directory of {d['count']} object(s), {d['bytes']:,} bytes ({d['scope']})."
                   if d else "no directory."),
        "As the conversation grows, earlier exchanges and the results they returned may be "
        "included under this same policy without asking again. A wider policy, a new model "
        "or a new destination needs a new review.",
    ]
    ev = block["report"].get("evidence") or {}
    if ev.get("mode") in ("selected", "all_compatible"):
        details.append(f"Earlier inspection results included now: {len(ev.get('included') or [])}.")
    return {"summary": summary, "details": details, "issues": block.get("support_issues", [])}


class LiveWorkbenchController:
    """Server-owned Live OpenRouter state, profiles, event stream, usage, and ask loop."""

    def __init__(
        self,
        config: OpenRouterConfig,
        snapshot_cache: SnapshotCache,
        *,
        transport: HttpTransport = stdlib_https_transport,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_output_tokens: int | None = None,
        max_provider_calls: int | None = None,
        max_tool_calls: int | None = None,
        profile_store: ProfileStore | None = None,
        profile_store_path: Path | None = None,
        shared: SharedExecution | None = None,
        dispatch_label: str = "manual",
        source_guard: Callable[[], tuple[str, str] | None] | None = None,
    ) -> None:
        self._shared = shared if shared is not None else SharedExecution()
        #: 2C.2A.1: optional extra check before every outbound call for an imported source
        #: (an Investigation worker stops when the reviewed load changed). None for manual.
        self._source_guard = source_guard
        #: 3A.1: ``identity -> (code, message) | None`` from the writable study service
        self._engineering_guard: Callable[[dict[str, Any]], tuple[str, str] | None] | None = None
        self._engineering_operations: Callable[..., dict[str, Any]] | None = None
        self._study_record: Callable[[str, dict[str, Any]], bool] | None = None
        self._study_plan: Callable[[str, str], dict[str, Any] | None] | None = None
        self._dispatch_label = dispatch_label
        self._config = config
        self._cache = snapshot_cache
        self._transport = transport
        self._timeout_s = timeout_s
        self._profile_store = (
            profile_store
            if profile_store is not None
            else ProfileStore(profile_store_path)
        )

        self._lock = threading.Lock()
        self._conv: ConversationState | None = None

        # Seed active profile ONLY when a concrete model was explicitly configured via config/env
        # or offline fixture; empty startup config leaves active_profile=None (C01, AD-04).
        self._active_profile: dict[str, Any] | None = None
        self._active_profile_version: int = 0
        if config.model and not config.config_errors:
            seeded_settings = {
                "gateway": "openrouter",
                "model": config.model,
                "reasoning_effort": config.reasoning_effort,
                "max_output_tokens": (
                    int(max_output_tokens)
                    if max_output_tokens is not None
                    else int(config.max_output_tokens)
                ),
                "history_mode": "full",
                "recent_exchanges": 6,
                "retain_prior_tool_payloads": False,
                "max_provider_calls_per_ask": (
                    int(max_provider_calls)
                    if max_provider_calls is not None
                    else int(config.max_provider_calls_per_ask)
                ),
                "max_tool_calls_per_ask": (
                    int(max_tool_calls)
                    if max_tool_calls is not None
                    else int(config.max_tool_calls_per_ask)
                ),
                "repeated_failure_guard": DEFAULT_PROFILE_REPEATED_FAILURE_GUARD,
                "context_capacity_tokens": None,
                "advisory_cost_warning_usd": config.max_usd,
            }
            try:
                self._active_profile = build_profile_snapshot(
                    profile_id="ad-hoc-fixture" if config.is_fixture else "ad-hoc-env",
                    name=(
                        "Offline Fixture · Simulated"
                        if config.is_fixture
                        else "Environment Configuration"
                    ),
                    revision=1,
                    settings=seeded_settings,
                    ad_hoc=True,
                )
                self._active_profile_version = 1
            except ProfileValidationError:
                self._active_profile = None

        # Separate real vs. simulated process-wide usage ledgers (AD-01, C10, C13)
        self._real_usage = self._shared.real_usage
        self._simulated_usage = self._shared.simulated_usage

        # In-flight single-request state
        self._busy_request_id: str | None = None
        self._cancel_event: threading.Event | None = None
        self._in_provider_call: bool = False
        self._active_qrec: QuestionRecord | None = None
        # Pending sharing reviews (review_id -> bound scope), short-lived (2C.1)
        self._share_reviews: dict[str, dict[str, Any]] = {}

    # Unknown-charge advisory lives in the shared state so every view reports it.
    @property
    def _unknown_charge_advisory(self) -> bool:
        return self._shared.unknown_charge

    @_unknown_charge_advisory.setter
    def _unknown_charge_advisory(self, value: bool) -> None:
        self._shared.unknown_charge = bool(value)

    @property
    def _unknown_charge_reason(self) -> str:
        return self._shared.unknown_charge_reason

    @_unknown_charge_reason.setter
    def _unknown_charge_reason(self, value: str) -> None:
        self._shared.unknown_charge_reason = str(value)

    @property
    def shared(self) -> SharedExecution:
        return self._shared

    @property
    def config(self) -> OpenRouterConfig:
        return self._config

    @property
    def profile_store(self) -> ProfileStore:
        return self._profile_store

    @property
    def transport(self) -> HttpTransport:
        return self._transport

    @property
    def timeout_s(self) -> float:
        return self._timeout_s

    def usage_summary(self) -> dict[str, Any]:
        """Process-wide usage (shared ledgers) without touching the profile store."""
        with self._lock:
            return self._usage_summary_locked()

    def snapshot_entry(self, handle: str) -> CachedSnapshot | None:
        """The cached snapshot behind ``handle`` (read-only; 2C.2A.1 Investigations)."""
        return self._cache.get(handle)

    def latest_import_entry(self) -> CachedSnapshot | None:
        """The most recently loaded imported model or study in this server, or None."""
        return self._cache.latest_import()

    def close_conversation(self) -> None:
        """Detach the active conversation without sending or recording anything (2C.2A.1).

        Used by an Investigation worker before it opens the next fresh conversation. The
        detached conversation (and any grant it holds) can no longer send: every outbound
        call requires the conversation to be active. Its exported record is unchanged.
        """
        with self._lock:
            if self._busy_request_id is None:
                self._conv = None

    def active_profile_snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            return copy.deepcopy(self._active_profile)

    def _executor_fields(self) -> dict[str, Any]:
        """WB-38/WB-44: per-invocation execution identity from the server classification.

        The selected profile names a model; the execution path says what actually answered.
        A fixture or a marked test double is simulated with synthetic usage; an arbitrary
        injected callable is ``unknown`` (never credited as live OpenRouter evidence).
        """
        p = EXECUTION_PATHS[self.execution_path]
        return {
            "execution_mode": p["execution_mode"],
            "executor": p["executor"],
            "usage_basis": p["usage_basis"],
            "transport": p["transport"],
            "execution_path": self.execution_path,
        }

    @property
    def execution_path(self) -> str:
        """WB-44: ``live_openrouter``, ``offline_fixture``, ``simulated_test_provider`` or
        ``unknown`` (see :func:`classify_execution_path`)."""
        return classify_execution_path(self._config, self._transport, stdlib_https_transport)

    @property
    def transport_kind(self) -> str:
        """2C.2A: which transport actually carried requests (never inferred from a model).

        ``openrouter_https`` is the standard network transport; ``offline_fixture`` the
        built-in stand-in; ``injected_test_transport`` any other injected callable (tests
        and scripted browser doubles), whose replies are not from OpenRouter.
        """
        return str(EXECUTION_PATHS[self.execution_path]["transport"])

    def _simulated_path(self) -> bool:
        return EXECUTION_PATHS[self.execution_path]["simulated"] is True

    def _active_ledger_locked(self) -> UsageLedger:
        # WB-44: a marked test double's synthetic usage is kept with the fixture's, apart from
        # real usage. An unknown transport stays on the real ledger (never assumed free).
        return self._simulated_usage if self._simulated_path() else self._real_usage

    def _usage_summary_locked(self) -> dict[str, Any]:
        active = self._active_ledger_locked().to_dict()
        return {
            "active_mode": "simulated" if self._simulated_path() else "real",
            "real": self._real_usage.to_dict(),
            "simulated": self._simulated_usage.to_dict(),
            "active": active,
        }

    def _budget(self) -> dict[str, Any]:
        ledger = getattr(self._transport, "ledger", None)
        return {"budget": ledger.summary()} if ledger is not None else {}

    def _spending_dict_locked(self) -> dict[str, Any]:
        """Advisory spending/usage view (compatible with 2B/2B.2 UI & tests; never blocks)."""
        led = self._active_ledger_locked()
        warn_usd = (
            self._active_profile["settings"].get("advisory_cost_warning_usd")
            if self._active_profile
            else self._config.max_usd
        )
        return {
            "spending_policy": "advisory_owner_managed",
            # 3E: the enforced budget of an evaluation, when the server was started with one
            **self._budget(),
            "spent_usd": round(led.reported_usd, 6),
            "reported_usd_decimal": f"{led.reported_usd:.6f}",
            "max_usd": warn_usd,
            "advisory_cost_warning_usd": warn_usd,
            "remaining_local_usd": None,
            "key_limit_usd": None,
            "key_remaining_usd": None,
            "unknown_charge": self._unknown_charge_advisory,
            "unknown_charge_reason": self._unknown_charge_reason,
            "provider_calls": led.provider_calls,
            "prompt_tokens": (
                led.prompt_tokens
                if led.prompt_tokens_calls > 0 or led.provider_calls == 0
                else None
            ),
            "prompt_tokens_calls": led.prompt_tokens_calls,
            "completion_tokens": (
                led.completion_tokens
                if led.completion_tokens_calls > 0 or led.provider_calls == 0
                else None
            ),
            "completion_tokens_calls": led.completion_tokens_calls,
            "reasoning_tokens": led.reasoning_tokens,
            "reasoning_tokens_calls": led.reasoning_tokens_calls,
            "cost_known_calls": led.cost_known_calls,
            "missing_cost_calls": led.missing_cost_calls,
            "interrupted_questions": led.interrupted_questions,
            "unobserved_in_flight_calls": led.unobserved_in_flight_calls,
            "incomplete_coverage": led.to_dict()["incomplete_coverage"],
        }

    def _effective_config_summary_locked(self) -> dict[str, Any]:
        base = self._config.public_summary()
        base["transport_kind"] = self.transport_kind
        base["execution_path"] = execution_path_view(self.execution_path)
        prof = self._active_profile
        if prof is not None:
            st = prof["settings"]
            base["model"] = st["model"]
            base["max_output_tokens"] = st["max_output_tokens"]
            base["reasoning_effort"] = st["reasoning_effort"]
            base["max_provider_calls_per_ask"] = st["max_provider_calls_per_ask"]
            base["max_tool_calls_per_ask"] = st["max_tool_calls_per_ask"]
            base["repeated_failure_guard"] = st["repeated_failure_guard"]
            base["history_mode"] = st["history_mode"]
            base["recent_exchanges"] = st["recent_exchanges"]
            base["context_capacity_tokens"] = st["context_capacity_tokens"]
            base["advisory_cost_warning_usd"] = st["advisory_cost_warning_usd"]
            base["configured"] = bool(self._config.credentials_ready and st["model"])
            if base["configured"]:
                base["missing_reasons"] = []
        else:
            base["configured"] = False
            base["history_mode"] = "full"
            base["recent_exchanges"] = 6
            base["repeated_failure_guard"] = DEFAULT_PROFILE_REPEATED_FAILURE_GUARD
        return base

    def _env_seed_defaults(self) -> dict[str, Any]:
        """Suggested defaults for creating a new profile in Inspector (never auto-applied)."""
        return {
            "gateway": "openrouter",
            "model": self._config.model or "",
            "reasoning_effort": self._config.reasoning_effort,
            "max_output_tokens": (
                self._config.max_output_tokens
                if self._config.env_max_output_tokens_set
                else DEFAULT_PROFILE_MAX_OUTPUT_TOKENS
            ),
            "history_mode": "full",
            "recent_exchanges": 6,
            "retain_prior_tool_payloads": False,
            "max_provider_calls_per_ask": (
                self._config.max_provider_calls_per_ask
                if self._config.env_max_provider_calls_set
                else DEFAULT_PROFILE_MAX_PROVIDER_CALLS
            ),
            "max_tool_calls_per_ask": (
                self._config.max_tool_calls_per_ask
                if self._config.env_max_tool_calls_set
                else DEFAULT_PROFILE_MAX_TOOL_CALLS
            ),
            "repeated_failure_guard": DEFAULT_PROFILE_REPEATED_FAILURE_GUARD,
            "context_capacity_tokens": None,
            "advisory_cost_warning_usd": self._config.max_usd,
        }

    def status_payload(self, csrf_token: str) -> dict[str, Any]:
        """Return safe live status, profiles, active config, and usage (NEVER exposes api_key)."""
        prof_state = self._profile_store.list_state()
        saved_ids = {p["profile_id"] for p in prof_state["profiles"]}
        with self._lock:
            conv = self._conv
            active_prof = copy.deepcopy(self._active_profile) if self._active_profile else None
            if (
                active_prof is not None
                and not active_prof.get("ad_hoc")
                and prof_state["ok"]
                and active_prof["profile_id"] not in saved_ids
            ):
                active_prof["detached"] = True
            return {
                "config": self._effective_config_summary_locked(),
                "authorized": conv is not None,
                "conversation_id": conv.conversation_id if conv else None,
                "authorized_snapshot_handle": conv.snapshot_handle if conv else None,
                "authorized_sample_key": conv.sample_key if conv else None,
                "authorized_model": conv.model if conv else None,
                "consent_at_utc": conv.consent_at_utc if conv else None,
                "busy": self._busy_request_id is not None,
                "busy_request_id": self._busy_request_id,
                "active_profile": active_prof,
                "active_profile_version": self._active_profile_version,
                "profiles_state": prof_state,
                "env_seed_defaults": self._env_seed_defaults(),
                "transitions": copy.deepcopy(conv.transitions) if conv else [],
                "sharing": (
                    conv.grant.view()
                    if conv is not None and conv.grant is not None
                    else None
                ),
                "source_kind": (
                    conv.source_context.kind
                    if conv is not None and conv.source_context is not None
                    else None
                ),
                "selected_evidence": self._selected_view_locked(conv) if conv else [],
                "context_policy": context_policy(active_prof["settings"])
                if active_prof else None,
                "tool_catalog": (
                    conv.source_context.catalog.public_snapshot()
                    if conv is not None and conv.source_context is not None
                    else _WALL_CATALOG.public_snapshot()
                ),
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
                "csrf_token": csrf_token,
            }

    # ------------------------------------------------------------------
    # Profile Management & Explicit Activation / Clear (C01 - C05)
    # ------------------------------------------------------------------

    def list_profiles(self) -> tuple[int, dict[str, Any]]:
        state = self._profile_store.list_state()
        saved_ids = {p["profile_id"] for p in state["profiles"]}
        with self._lock:
            active_prof = copy.deepcopy(self._active_profile) if self._active_profile else None
            if (
                active_prof is not None
                and not active_prof.get("ad_hoc")
                and state["ok"]
                and active_prof["profile_id"] not in saved_ids
            ):
                active_prof["detached"] = True
            return 200, {
                **state,
                "active_profile": active_prof,
                "active_profile_version": self._active_profile_version,
                "env_seed_defaults": self._env_seed_defaults(),
            }

    def save_profile(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Create or update a saved profile without changing the active profile (C02)."""
        action = str(body.get("action") or "save").strip().lower()
        try:
            if action == "duplicate":
                pid = str(body.get("profile_id") or "").strip()
                new_name = body.get("name")
                dup_settings = body.get("settings")
                prof = self._profile_store.duplicate_profile(
                    profile_id=pid,
                    new_name=str(new_name) if new_name is not None else None,
                    settings=dup_settings if isinstance(dup_settings, dict) else None,
                )
                return 200, {"ok": True, "profile": prof, "active_unchanged": True}

            if action == "rename":
                pid = str(body.get("profile_id") or "").strip()
                exp_rev = body.get("expected_revision")
                prof = self._profile_store.update_profile(
                    profile_id=pid,
                    name=str(body.get("name") or ""),
                    expected_revision=int(exp_rev) if exp_rev is not None else None,
                )
                return 200, {"ok": True, "profile": prof, "active_unchanged": True}

            if action == "delete":
                pid = str(body.get("profile_id") or "").strip()
                exp_rev = body.get("expected_revision")
                removed = self._profile_store.delete_profile(
                    profile_id=pid,
                    expected_revision=int(exp_rev) if exp_rev is not None else None,
                )
                with self._lock:
                    if (
                        self._active_profile is not None
                        and not self._active_profile.get("ad_hoc")
                        and self._active_profile.get("profile_id") == pid
                    ):
                        self._active_profile["detached"] = True
                return 200, {"ok": True, "deleted": removed, "active_unchanged": True}

            if action == "select_draft":
                raw_pid = body.get("profile_id")
                pid_opt = (
                    str(raw_pid).strip() if isinstance(raw_pid, str) and raw_pid.strip() else None
                )
                self._profile_store.set_last_selected_draft(pid_opt)
                return 200, {
                    "ok": True,
                    "last_selected_draft_id": pid_opt,
                    "active_unchanged": True,
                }

            # Create or update existing saved profile
            pid = str(body.get("profile_id") or "").strip()
            name = body.get("name")
            settings = body.get("settings")
            exp_rev = body.get("expected_revision")
            if pid:
                prof = self._profile_store.update_profile(
                    profile_id=pid,
                    name=str(name) if name is not None else None,
                    settings=settings if settings is not None else None,
                    expected_revision=int(exp_rev) if exp_rev is not None else None,
                )
            else:
                prof = self._profile_store.create_profile(
                    name=str(name or ""),
                    settings=settings,
                )
            return 200, {"ok": True, "profile": prof, "active_unchanged": True}
        except UnsupportedSettingError as exc:
            return 400, {
                "error_code": "unsupported_setting",
                "field": exc.field,
                "error": str(exc),
            }
        except ProfileValidationError as exc:
            return 400, {"error_code": "invalid_profile", "error": str(exc)}
        except ProfileConflictError as exc:
            return 409, {"error_code": "profile_conflict", "error": str(exc)}
        except CorruptProfileStoreError as exc:
            return 500, {"error_code": "corrupt_profile_store", "error": str(exc)}

    def apply_profile(
        self,
        *,
        profile_id: str | None = None,
        expected_profile_revision: int | None = None,
        expected_settings_fingerprint: str | None = None,
        ad_hoc_settings: dict[str, Any] | None = None,
        ad_hoc_name: str | None = None,
        clear_conversation: bool = False,
        expected_active_version: int | None = None,
        conversation_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Explicitly activate a saved or ad-hoc profile (continue or clear, C03-C05, WB-19)."""
        if not isinstance(clear_conversation, bool):
            return 400, {
                "error_code": "invalid_request",
                "error": "clear_conversation must be a boolean.",
            }
        if profile_id and ad_hoc_settings is not None:
            return 400, {
                "error_code": "ambiguous_profile_apply",
                "error": "Provide either profile_id or ad_hoc_settings, not both.",
            }
        if expected_profile_revision is not None and (
            isinstance(expected_profile_revision, bool)
            or not isinstance(expected_profile_revision, int)
            or expected_profile_revision < 1
        ):
            return 400, {
                "error_code": "invalid_request",
                "error": "expected_profile_revision must be a positive integer.",
            }
        fp_clean: str | None = None
        if expected_settings_fingerprint is not None:
            if (
                not isinstance(expected_settings_fingerprint, str)
                or not expected_settings_fingerprint.strip()
            ):
                return 400, {
                    "error_code": "invalid_request",
                    "error": "expected_settings_fingerprint must be a non-empty string.",
                }
            fp_clean = expected_settings_fingerprint.strip()

        with self._lock:
            if self._busy_request_id is not None:
                return 409, {
                    "error_code": "busy_in_flight",
                    "error": (
                        "Cannot switch profiles while a question is running. Stop or wait first."
                    ),
                }
            if (
                expected_active_version is not None
                and int(expected_active_version) != self._active_profile_version
            ):
                return 409, {
                    "error_code": "stale_profile_version",
                    "error": "Active profile changed in another view. Refresh and review again.",
                }
            if (
                conversation_id is not None
                and self._conv is not None
                and self._conv.conversation_id != conversation_id
            ):
                return 409, {
                    "error_code": "stale_conversation",
                    "error": "Conversation ID is stale; refresh before applying changes.",
                }

            # Validate target profile atomically inside lock BEFORE mutating or clearing anything!
            try:
                if profile_id:
                    target = self._profile_store.get_profile(profile_id.strip())
                    if target is None:
                        return 404, {
                            "error_code": "profile_not_found",
                            "error": (
                                f"Saved profile {profile_id!r} was deleted or not found. "
                                "Refresh profiles and review again before applying."
                            ),
                        }
                    target_snapshot = build_profile_snapshot(
                        profile_id=target["profile_id"],
                        name=target["name"],
                        revision=int(target["revision"]),
                        settings=target["settings"],
                        created_at_utc=target.get("created_at_utc"),
                        updated_at_utc=target.get("updated_at_utc"),
                        ad_hoc=False,
                        detached=False,
                    )
                    if (
                        expected_profile_revision is not None
                        and target_snapshot["revision"] != expected_profile_revision
                    ):
                        return 409, {
                            "error_code": "profile_revision_mismatch",
                            "error": (
                                f"Saved profile changed from v{expected_profile_revision} to "
                                f"v{target_snapshot['revision']} during review. Refresh and "
                                "review the updated settings before applying."
                            ),
                        }
                    if fp_clean is not None and target_snapshot["settings_fingerprint"] != fp_clean:
                        return 409, {
                            "error_code": "profile_fingerprint_mismatch",
                            "error": (
                                "Reviewed configuration fingerprint does not match the saved "
                                "profile on disk. Refresh and review again before applying."
                            ),
                        }
                elif ad_hoc_settings is not None:
                    resolved = validate_profile_settings(ad_hoc_settings)
                    target_snapshot = build_profile_snapshot(
                        profile_id=new_id("adhoc"),
                        name=str(ad_hoc_name or "Explicit settings"),
                        revision=1,
                        settings=resolved,
                        ad_hoc=True,
                    )
                    if fp_clean is not None and target_snapshot["settings_fingerprint"] != fp_clean:
                        return 409, {
                            "error_code": "profile_fingerprint_mismatch",
                            "error": (
                                "Reviewed configuration fingerprint does not match submitted "
                                "settings. Review again before applying."
                            ),
                        }
                else:
                    return 400, {
                        "error_code": "invalid_profile",
                        "error": "Provide profile_id or ad_hoc_settings to apply.",
                    }
            except ProfileValidationError as exc:
                return 400, {"error_code": "invalid_profile", "error": str(exc)}
            except CorruptProfileStoreError as exc:
                return 500, {"error_code": "corrupt_profile_store", "error": str(exc)}

            # WB-23: a reviewed revision requesting unavailable behavior stays readable but
            # can never be activated; nothing is rewritten or substituted.
            blocked = unsupported_settings(target_snapshot["settings"])
            if blocked:
                where = (
                    f"Saved revision v{target_snapshot['revision']}"
                    if profile_id
                    else "These ad hoc settings"
                )
                return 400, {
                    "error_code": "unsupported_setting",
                    "field": blocked[0]["field"],
                    "error": f"{where} cannot be activated. {blocked[0]['message']}",
                    "unsupported_settings": blocked,
                }

            old_prof = copy.deepcopy(self._active_profile)
            old_model = old_prof["settings"]["model"] if old_prof else None
            new_model = target_snapshot["settings"]["model"]
            self._active_profile = copy.deepcopy(target_snapshot)
            self._active_profile_version += 1

            conv = self._conv
            transition_rec: dict[str, Any] | None = None
            new_conv_id = conv.conversation_id if conv else None

            if conv is not None:
                if clear_conversation:
                    # Rotate conversation_id & drop all old thread state (C05)
                    new_conv_id = f"conv-{secrets.token_urlsafe(12)}"
                    fresh = ConversationState(
                        conversation_id=new_conv_id,
                        snapshot_handle=conv.snapshot_handle,
                        sample_key=conv.sample_key,
                        model=new_model,
                        created_at=time.monotonic(),
                        consent_at_utc=conv.consent_at_utc,
                        source_snapshot=conv.source_snapshot,
                        active_profile=copy.deepcopy(target_snapshot),
                        source_context=conv.source_context,
                    )
                    fresh.record_used_profile(target_snapshot)
                    transition_rec = {
                        "ts_utc": utc_now_iso(),
                        "effective_question_order": 1,
                        "old_model": old_model,
                        "new_model": new_model,
                        "old_profile_ref": (
                            f"{old_prof['profile_id']}:v{old_prof['revision']}"
                            if old_prof
                            else None
                        ),
                        "new_profile_ref": (
                            f"{target_snapshot['profile_id']}:v{target_snapshot['revision']}"
                        ),
                        "user_action": "apply_and_clear",
                        "continuation_mode": "clear_and_switch",
                        "compatibility": "fresh_thread",
                        "sharing_scope_outcome": "same_source_consent_reused",
                        **({"engineering_consent": (
                            "not carried: a study assistant conversation needs a fresh "
                            "approval for the new profile activation")}
                           if conv.engineering_consent else {}),
                    }
                    fresh.transitions.append(transition_rec)
                    fresh.emit_conversation_event(
                        "settings_transition", payload=copy.deepcopy(transition_rec)
                    )
                    _carry_grant(conv, fresh, transition_rec)
                    self._conv = fresh
                else:
                    # Default: continue same conversation with explicit transition record (C03)
                    conv.model = new_model
                    conv.active_profile = copy.deepcopy(target_snapshot)
                    conv.record_used_profile(target_snapshot)
                    transition_rec = {
                        "ts_utc": utc_now_iso(),
                        "effective_question_order": conv.next_question_order,
                        "old_model": old_model,
                        "new_model": new_model,
                        "old_profile_ref": (
                            f"{old_prof['profile_id']}:v{old_prof['revision']}"
                            if old_prof
                            else None
                        ),
                        "new_profile_ref": (
                            f"{target_snapshot['profile_id']}:v{target_snapshot['revision']}"
                        ),
                        "user_action": "apply_and_continue",
                        "continuation_mode": "continue",
                        "compatibility": "compatible_text_history_retained",
                        "sharing_scope_outcome": (
                            "model_destination_changed_explicitly"
                            if old_model != new_model
                            else "same_model_settings_updated"
                        ),
                        **({"engineering_consent": (
                            "expired: approved for activation "
                            f"{conv.engineering_consent.get('activation')} of "
                            f"{conv.engineering_consent.get('profile_id')}; now activation "
                            f"{self._active_profile_version} of "
                            f"{target_snapshot['profile_id']} (sending and adoption refused)")}
                           if conv.engineering_consent
                           and conv.engineering_consent.get("decision") != (
                               "not_required_offline_fixture") else {}),
                    }
                    conv.transitions.append(transition_rec)
                    conv.emit_conversation_event(
                        "settings_transition", payload=copy.deepcopy(transition_rec)
                    )
                    _carry_grant(conv, conv, transition_rec)

            return 200, {
                "ok": True,
                "active_profile": copy.deepcopy(self._active_profile),
                "active_profile_version": self._active_profile_version,
                "conversation_id": new_conv_id,
                "cleared": bool(clear_conversation and conv is not None),
                "transition": transition_rec,
                "config": self._effective_config_summary_locked(),
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    def clear_conversation(
        self,
        *,
        conversation_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Independently clear the active conversation thread without switching models (C05)."""
        with self._lock:
            if self._busy_request_id is not None:
                return 409, {
                    "error_code": "busy_in_flight",
                    "error": "Cannot clear conversation while a question is running. Stop first.",
                }
            conv = self._conv
            if conv is None:
                return 200, {
                    "ok": True,
                    "cleared": True,
                    "conversation_id": None,
                    "usage": self._usage_summary_locked(),
                    "spending": self._spending_dict_locked(),
                }
            if conversation_id is not None and conv.conversation_id != conversation_id:
                return 409, {
                    "error_code": "stale_conversation",
                    "error": "Stale conversation ID; refresh before clearing.",
                }
            new_conv_id = f"conv-{secrets.token_urlsafe(12)}"
            active_prof = copy.deepcopy(self._active_profile or conv.active_profile)
            fresh = ConversationState(
                conversation_id=new_conv_id,
                snapshot_handle=conv.snapshot_handle,
                sample_key=conv.sample_key,
                model=active_prof["settings"]["model"],
                created_at=time.monotonic(),
                consent_at_utc=conv.consent_at_utc,
                source_snapshot=conv.source_snapshot,
                active_profile=active_prof,
                source_context=conv.source_context,
            )
            fresh.record_used_profile(active_prof)
            _carry_grant(conv, fresh, None)
            self._conv = fresh
            return 200, {
                "ok": True,
                "cleared": True,
                "previous_conversation_id": conv.conversation_id,
                "conversation_id": new_conv_id,
                "active_profile": copy.deepcopy(active_prof),
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    # ------------------------------------------------------------------
    # Local read-only inspection (2C.1): no provider, no credentials, no conversation
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------ 3A proposals
    def set_engineering_guard(
            self, guard: Callable[[dict[str, Any]], tuple[str, str] | None] | None) -> None:
        """Install the writable study service's scope check (3A.1, R4)."""
        self._engineering_guard = guard

    #: what an owner's engineering consent is bound to (3A.1 correction, C5): the server
    #: recomputes these from its own state and the consent must echo every one of them
    CONSENT_FIELDS = ("study_key", "saved_revision", "destination", "model", "profile_id",
                      "profile_revision", "activation")

    def _activation_identity_locked(self) -> dict[str, Any]:
        """The server's active profile identity (caller holds the lock)."""
        prof = self._active_profile or {}
        return {"model": (prof.get("settings") or {}).get("model"),
                "profile_id": prof.get("profile_id"), "profile_revision": prof.get("revision"),
                "activation": self._active_profile_version}

    def set_engineering_operations(self, run: Callable[..., dict[str, Any]]) -> None:
        """Install the study service's scoped operations (3B)."""
        self._engineering_operations = run

    def set_study_records(self, record: Callable[[str, dict[str, Any]], bool],
                          plan: Callable[[str, str], dict[str, Any] | None]) -> None:
        """Install the study's private assistant log and its shareable plan (3F)."""
        self._study_record = record
        self._study_plan = plan

    def _keep_locked(self, conv: ConversationState, kind: str, **facts: Any) -> None:
        """Add a conversation event to the assistant log of its study (engineering only)."""
        src = conv.source_context
        if src is not None and src.record is not None:
            src.record({"kind": kind, "conversation_id": conv.conversation_id,
                        "study_revision": src.revision, **facts})

    def _engineering_disclosure(self, source: SourceContext,
                                prof: dict[str, Any] | None,
                                activation: int | None = None) -> dict[str, Any]:
        """What an engineering conversation would send, to whom (shown before consent)."""
        ident = source.identity or {}
        settings = (prof or {}).get("settings") or {}
        out = {
            "destination": ("offline scripted fixture (local, nothing leaves this computer)"
                            if self._config.is_fixture else "OpenRouter (remote provider)"),
            "remote": not self._config.is_fixture,
            "model": settings.get("model"),
            "profile": (prof or {}).get("name") or (prof or {}).get("profile_id"),
            "profile_id": (prof or {}).get("profile_id"),
            "profile_revision": (prof or {}).get("revision"),
            "activation": activation,
            "consent_fields": list(self.CONSENT_FIELDS),
            "study_key": ident.get("study_key"),
            "saved_revision": ident.get("revision"),
            "powers": ["proposal_only"],
            "allowed_tools": sorted(source.catalog.names),
            "sent": [
                "your typed request text",
                "earlier questions and replies of this conversation (history)",
                "tool arguments and ThermalFEA's checks of them (proposals, library data)",
                "a header naming the study key and saved revision",
            ],
            "may_contain_engineering_values": True,
            "not_sent": ["the saved model or geometry", "the study title", "file paths",
                         "credentials", "editing lease or handles"],
            "cost": ("Each question can make several provider calls, billed to the configured "
                     "account." if not self._config.is_fixture else "No provider cost."),
            "expires": ("on save, takeover, close, revoke or any profile activation (another "
                        "profile, model or settings, even with the same model ID)"),
        }
        if ident.get("grants"):
            from .workbench_engineering import scoped_disclosure

            out.update(scoped_disclosure(ident, sorted(source.catalog.names)))
            out["consent_fields"] = [*self.CONSENT_FIELDS, "scope_digest"]
        return out

    @classmethod
    def _consent_matches(cls, consent: Any, disclosure: dict[str, Any]) -> bool:
        return (isinstance(consent, dict) and consent.get("acknowledged") is True
                and all(consent.get(k) == disclosure[k]
                        for k in disclosure.get("consent_fields", cls.CONSENT_FIELDS)))

    def _engineering_problem_locked(self, conv: ConversationState | None,
                                    source: SourceContext) -> tuple[str, str] | None:
        """Scope and consent check for a proposal-only source (caller holds the lock)."""
        if conv is not None and self._conv is not conv:
            return ("conversation_replaced",
                    "This assistant conversation is no longer active.")
        if self._engineering_guard is not None:
            problem = self._engineering_guard(source.identity or {})
            if problem is not None:
                return problem
        consent = conv.engineering_consent if conv is not None else None
        if consent and consent.get("revoked_at_utc"):
            return ("engineering_consent_revoked",
                    "Sending for this assistant conversation was revoked. Earlier messages stay "
                    "available for export; start a fresh conversation to continue. No provider "
                    "call was made.")
        scoped = conv is not None and bool((source.identity or {}).get("grants"))
        if not self._config.is_fixture or scoped:
            if not consent:
                return ("engineering_consent_required",
                        "Sending to the remote provider needs your consent first.")
            # 3A.1 correction (C5): bound to the ACTUAL active profile and its activation,
            # not to a model string; A -> B (same model) or A -> X -> A both expire it
            now_ident = self._activation_identity_locked()
            if self._active_profile is None or any(
                    consent.get(k) != now_ident[k] for k in now_ident):
                return ("engineering_consent_stale",
                        "The model profile changed after you approved sending (another profile "
                        "or a new activation, even with the same model ID); approve again in a "
                        "fresh conversation. No provider call was made.")
        return None

    def proposal_authority(self, conversation_id: str) -> tuple[str, str] | None:
        """Why proposals of this conversation may no longer be adopted (``None``: valid).

        3A.1 correction (C5): adoption rechecks the same live authorization as dispatch:
        the conversation is still active, its study scope is current and (remote) its consent
        matches the active profile activation and is not revoked.
        """
        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != conversation_id:
                return ("conversation_replaced",
                        "the assistant conversation that made it is no longer active")
            src = conv.source_context
            if src is None or src.kind != "engineering":
                return ("not_engineering", "the conversation is not a study assistant")
            return self._engineering_problem_locked(conv, src)

    def engineering_handle(self, identity: dict[str, Any]) -> str:
        """Register a proposal-only source for one writable study; return its handle."""
        from .workbench_engineering import make_engineering_source

        run = self._engineering_operations
        scope_id, key = identity.get("scope_id"), str(identity["study_key"])
        keep, plan = self._study_record, self._study_plan
        source = make_engineering_source(
            identity, None if run is None else lambda name, args, who: run(
                scope_id, name, args, who),
            record=None if keep is None else lambda entry: keep(key, entry),
            plan=None if plan is None else lambda question_id: plan(scope_id, question_id))
        return self._cache.put_source(copy.deepcopy(source.snapshot), source)

    def proposal_record(self, conversation_id: str, proposal_id: str) -> dict[str, Any] | None:
        """A recorded assistant proposal of the active conversation (server-side copy)."""
        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != conversation_id:
                return None
            rec = conv.proposals_by_id.get(proposal_id)
            if rec is None:
                return None
            out = copy.deepcopy(rec)
            # 3A.2: facts for the server's auto-preview rule (never chosen among several,
            # never from a clarification)
            q = next((x for x in conv.questions
                      if x.request_id == rec.get("source_question_id")), None)
            out["question_proposal_count"] = sum(
                1 for r in conv.proposals_by_id.values()
                if r.get("source_question_id") == rec.get("source_question_id"))
            out["question_status"] = getattr(q, "status", None)
            return out

    def record_proposal_decision(self, conversation_id: str, proposal_id: str,
                                 decision: dict[str, Any]) -> None:
        """Link an owner decision (application action) to an assistant proposal record."""
        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != conversation_id:
                return
            rec = conv.proposals_by_id.get(proposal_id)
            if rec is not None:
                rec.setdefault("decisions", []).append(copy.deepcopy(decision))

    def inspect_local(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Run one inspection tool on the loaded snapshot locally (never sent anywhere)."""
        entry = self._cache.get(str(body.get("snapshot_handle") or ""))
        if entry is None:
            return 400, {"error_code": "stale_snapshot",
                         "error": "Snapshot handle is missing or expired. Reload the page."}
        if entry.inspection is None:
            return 404, {"error_code": "inspection_unavailable",
                         "error": "This snapshot has no inspection index."}
        st, out = run_local_tool(entry.inspection, body.get("tool"), body.get("arguments"))
        out["snapshot_id"] = entry.snapshot_id
        out["local_only"] = True
        return st, out

    def select_evidence(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """2C.2A: include or remove one inspection result for later questions.

        An explicit engineer action. It affects future sends only and never sends anything
        by itself; whether a selection is used depends on the approved context policy.
        """
        cid = str(body.get("conversation_id") or "")
        iid = str(body.get("inspection_id") or "")
        include = body.get("include")
        if not isinstance(include, bool):
            return 400, {"error_code": "invalid_request", "error": "include must be true/false."}
        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != cid:
                return 404, {"error_code": "conversation_not_found",
                             "error": "No such active conversation."}
            known = {str(i["inspection_id"]): (q, i) for q in conv.questions
                     for i in q.inspections}
            if include and iid not in known:
                return 404, {"error_code": "inspection_not_found",
                             "error": "That inspection is not part of this conversation."}
            if include and iid not in conv.selected_evidence:
                conv.selected_evidence.append(iid)
            if not include and iid in conv.selected_evidence:
                conv.selected_evidence.remove(iid)
            conv.emit_conversation_event("evidence_selection_changed", payload={
                "inspection_id": iid, "include": include,
                "selected": list(conv.selected_evidence)})
            return 200, {"ok": True, "selected": self._selected_view_locked(conv)}

    @staticmethod
    def _selected_view_locked(conv: ConversationState) -> list[dict[str, Any]]:
        known = {str(i["inspection_id"]): (q, i) for q in conv.questions for i in q.inspections}
        out = []
        for iid in conv.selected_evidence:
            q, ins = known.get(iid, (None, {}))
            out.append({"inspection_id": iid,
                        "source_question_id": q.request_id if q else None,
                        "source_question_order": q.order if q else None,
                        "tool": ins.get("tool"), "complete": ins.get("complete"),
                        "matched_ids": list(ins.get("matched_ids") or [])[:3]})
        return out

    def request_records(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """2C.2A: the per-call request records and original replies of one question.

        Served on demand (not in the event poll), with only the content entries those
        records reference, so polling never carries whole histories.
        """
        cid = str(body.get("conversation_id") or "")
        rid = str(body.get("request_id") or "")
        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != cid:
                return 404, {"error_code": "conversation_not_found",
                             "error": "No such active conversation."}
            q = conv.questions_by_id.get(rid)
            if q is None:
                return 404, {"error_code": "question_not_found", "error": "No such question."}
            reqs = copy.deepcopy(q.requests)
            ids = {m["entry_id"] for rq in reqs for m in rq.get("messages", []) + rq.get(
                "tools", [])}
            store = conv.content_store
            return 200, {
                "ok": True,
                "conversation_id": cid,
                "request_id": rid,
                "status": q.status,
                "requests": reqs,
                "responses": copy.deepcopy(q.responses),
                "content": store.subset(ids) if store is not None else {},
            }

    # ------------------------------------------------------------------
    # Authorization, Revocation, Stop & Live Event Polling
    # ------------------------------------------------------------------

    def authorize(self, snapshot_handle: str,
                  consent: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        """Record explicit remote-data consent and start a fresh live conversation (AD-01, C01).

        Per AD-01, does NOT probe ``GET /api/v1/key`` or enforce local USD caps as a
        prerequisite. Requires server-side credentials and an explicitly active model profile.
        """
        if not self._config.credentials_ready or not self._config.api_key:
            return 400, {
                "error_code": "not_configured",
                "error": (
                    "Live OpenRouter credentials are not configured: "
                    + "; ".join(self._config.missing_reasons())
                    + "."
                ),
            }

        with self._lock:
            active_prof = copy.deepcopy(self._active_profile)
            active_version = self._active_profile_version
        entry = self._cache.get(snapshot_handle)
        if active_prof is None:
            # the study editor has its own control for this; the read-only page uses the Inspector
            study = entry is not None and getattr(entry.source, "kind", None) == "engineering"
            return 400, {
                "error_code": "no_active_profile",
                "error": "No OpenRouter model profile is active. " + (
                    "Open Connection in the Assistant panel and choose a model profile. Nothing "
                    "was sent." if study else
                    "Open Agent Inspector → Profiles & settings, choose or create a concrete "
                    "vendor/model ID, and click Apply first."),
            }

        if entry is None:
            return 400, {
                "error_code": "stale_snapshot",
                "error": "Snapshot handle is missing or expired. Click Refresh and try again.",
            }
        source = self._source_for(entry)
        if source is not None and source.kind == "import":
            return 403, {
                "error_code": "sharing_review_required",
                "error": (
                    "Imported models and studies are never authorized like the built-in "
                    "samples. Review sharing for this source to start a conversation."
                ),
            }
        if source is None:
            return 403, {
                "error_code": "source_not_eligible",
                "error": (
                    "Live OpenRouter chat is limited to the two built-in sample walls "
                    "(Reference wall and Asymmetric wall). Imported files remain strictly "
                    "read-only."
                ),
            }

        eng_consent: dict[str, Any] | None = None
        if source.kind == "engineering":
            # 3A.1 R4: the scope must be current; a remote destination needs the owner's
            # affirmative decision on exactly this disclosure (the fixture stays local).
            with self._lock:
                problem = self._engineering_problem_locked(None, source) if (
                    self._config.is_fixture) else (
                    self._engineering_guard(source.identity or {})
                    if self._engineering_guard is not None else None)
            if problem is not None:
                return 409, {"error_code": problem[0], "error": problem[1]}
            disclosure = self._engineering_disclosure(source, active_prof, active_version)
            if not self._config.is_fixture and not self._consent_matches(consent, disclosure):
                return 428, {
                    "error_code": "engineering_consent_required",
                    "error": ("Review what would be sent to the remote provider and approve it "
                              "to start a conversation. Nothing was sent."),
                    "disclosure": disclosure,
                }
            eng_consent = {**{k: disclosure[k] for k in (
                "destination", "remote", "model", "profile", "profile_id", "profile_revision",
                "activation", "study_key", "saved_revision",
                "powers", "allowed_tools", "sent", "not_sent", "expires")},
                **{k: disclosure[k] for k in ("grants", "scope_digest") if k in disclosure},
                "approved_at_utc": utc_now_iso(),
                # a scoped session always rests on the owner's own choice of capabilities
                "decision": ("owner_approved" if not self._config.is_fixture else
                             "owner_allowed_capabilities" if "grants" in disclosure else
                             "not_required_offline_fixture")}

        conv_id = f"conv-{secrets.token_urlsafe(12)}"
        consent_utc = utc_now_iso()
        model_id = active_prof["settings"]["model"]
        with self._lock:
            if eng_consent is not None and self._active_profile_version != active_version:
                return 409, {"error_code": "engineering_consent_stale",
                             "error": ("The model profile changed while you were approving; "
                                       "review the disclosure again. Nothing was sent.")}
            conv = ConversationState(
                conversation_id=conv_id,
                snapshot_handle=entry.handle,
                sample_key=entry.sample_key,
                model=model_id,
                created_at=time.monotonic(),
                consent_at_utc=consent_utc,
                source_snapshot=copy.deepcopy(entry.snapshot),
                active_profile=copy.deepcopy(active_prof),
                source_context=source,
            )
            conv.engineering_consent = eng_consent
            conv.record_used_profile(active_prof)
            self._conv = conv
            if eng_consent is not None:
                kept = ("decision", "destination", "remote", "model", "profile_id",
                        "profile_revision", "powers", "sent", "not_sent")
                self._keep_locked(conv, "consent", event="given",
                                  **{k: eng_consent.get(k) for k in kept})
            return 200, {
                "authorized": True,
                **({"engineering_scope": copy.deepcopy(eng_consent)} if eng_consent else {}),
                "conversation_id": conv_id,
                "snapshot_handle": entry.handle,
                "sample_key": entry.sample_key,
                "model": model_id,
                "consent_at_utc": consent_utc,
                "active_profile": copy.deepcopy(active_prof),
                "is_fixture": self._config.is_fixture,
                "transport_kind": self.transport_kind,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    # ------------------------------------------------------------------
    # Sharing review and grants for imported sources (2C.1, AD-06)
    # ------------------------------------------------------------------

    def _prune_reviews_locked(self, now_ts: float) -> None:
        for rid in [k for k, v in self._share_reviews.items() if v["expires"] < now_ts]:
            del self._share_reviews[rid]

    def share_preview(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Structured preview of what may be released; issues a short-lived review ID."""
        entry = self._cache.get(str(body.get("snapshot_handle") or ""))
        if entry is None:
            return 400, {"error_code": "stale_snapshot",
                         "error": "Snapshot handle is missing or expired. Reload the source."}
        source = entry.inspection
        if source is None or source.kind != "import" or entry.eligible:
            return 403, {"error_code": "not_an_import",
                         "error": "Sharing review applies to imported models and studies."}
        preview = build_share_preview(
            source, local_label=str(((entry.snapshot.get("meta") or {}).get("source") or {})
                                    .get("label") or "") or None,
        )
        renew_conv = body.get("conversation_id")
        now_ts = self._cache._clock()
        with self._lock:
            prof = copy.deepcopy(self._active_profile)
            model = prof["settings"]["model"] if prof else None
            conv = self._conv
            renewal = None
            if renew_conv is not None:
                if conv is None or conv.conversation_id != renew_conv or conv.grant is None or (
                    conv.snapshot_handle != entry.handle
                ):
                    return 409, {"error_code": "stale_conversation",
                                 "error": "That conversation is not active for this source."}
                hist, proj = project_history(list(conv.questions), prof["settings"]) if prof \
                    else ([], None)
                renewal = {
                    "conversation_id": conv.conversation_id,
                    "previous_model": conv.grant.model,
                    "history_that_would_follow": proj,
                    "already_sent": conv.grant.view()["sent_categories"],
                }
            settings = prof["settings"] if prof else self._env_seed_defaults()
            plan_conv = conv if renew_conv is not None else None
            policy, _h, plan_proj, ctx_block = self._plan_context(plan_conv, source, settings)
            selected = list(plan_conv.selected_evidence) if plan_conv else []
            self._prune_reviews_locked(now_ts)
            review_id = f"rev-{secrets.token_urlsafe(12)}"
            self._share_reviews[review_id] = {
                "handle": entry.handle,
                "snapshot_id": entry.snapshot_id,
                "projection_digest": source.index.projection_digest,
                "model": model,
                "conversation_id": renew_conv,
                "expires": now_ts + REVIEW_TTL_S,
                "policy": policy,
                "fingerprint": self._review_fingerprint(policy, ctx_block, plan_proj, selected),
            }
        return 200, {
            "ok": True,
            "review_id": review_id,
            "expires_in_s": REVIEW_TTL_S,
            "destination": {"gateway": "openrouter", "model": model,
                            "model_selected": model is not None},
            "credentials_ready": bool(self._config.credentials_ready and self._config.api_key),
            "renewal": renewal,
            "context_policy": policy,
            "context_disclosure": _context_disclosure(policy, ctx_block),
            **preview,
        }

    def share_decline(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Discard a review. Nothing is sent; local inspection continues."""
        with self._lock:
            self._share_reviews.pop(str(body.get("review_id") or ""), None)
        return 200, {"ok": True, "declined": True, "local_only": True}

    def share_approve(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Approve one reviewed scope for one snapshot, destination and exact model."""
        if not self._config.credentials_ready or not self._config.api_key:
            return 400, {"error_code": "not_configured",
                         "error": "Live OpenRouter credentials are not configured: "
                         + "; ".join(self._config.missing_reasons()) + "."}
        rid = str(body.get("review_id") or "")
        now_ts = self._cache._clock()
        with self._lock:
            self._prune_reviews_locked(now_ts)
            review = self._share_reviews.pop(rid, None)
            prof = copy.deepcopy(self._active_profile)
        if review is None:
            return 409, {"error_code": "review_expired",
                         "error": "This sharing review expired or was already used. Review "
                                  "sharing again."}
        model = prof["settings"]["model"] if prof else None
        if model is None or review["model"] != model or body.get("model") != model:
            return 409, {"error_code": "review_model_changed",
                         "error": "The selected model changed since the review. Review again."}
        entry = self._cache.get(review["handle"])
        if entry is None or entry.snapshot_id != review["snapshot_id"] or (
            entry.inspection is None
            or entry.inspection.index.projection_digest != review["projection_digest"]
            or body.get("projection_digest") != review["projection_digest"]
        ):
            return 409, {"error_code": "review_source_changed",
                         "error": "The source or its sharing scope changed. Review again."}
        source = entry.inspection
        approved_utc = utc_now_iso()
        with self._lock:
            conv = self._conv
            settings = prof["settings"]
            plan_conv = conv if review["conversation_id"] is not None else None
            policy, _h, plan_proj, ctx_block = self._plan_context(plan_conv, source, settings)
            selected = list(plan_conv.selected_evidence) if plan_conv else []
            if self._review_fingerprint(policy, ctx_block, plan_proj, selected) != review.get(
                    "fingerprint"):
                return 409, {"error_code": "review_stale",
                             "error": "The context policy, eligible history or selected results "
                                      "changed since this review. Review sharing again."}
            if review["conversation_id"] is not None:
                if self._busy_request_id is not None:
                    return 409, {"error_code": "busy_in_flight",
                                 "error": "Wait for the current question or stop it first."}
                if conv is None or conv.conversation_id != review["conversation_id"] or (
                    conv.grant is None or conv.snapshot_handle != entry.handle
                ):
                    return 409, {"error_code": "stale_conversation",
                                 "error": "That conversation is no longer active."}
                old = conv.grant
                conv.grant = SharingGrant(
                    grant_id=f"grant-{secrets.token_hex(6)}",
                    conversation_id=conv.conversation_id, snapshot_handle=entry.handle,
                    snapshot_id=entry.snapshot_id,
                    projection_digest=source.index.projection_digest,
                    revision=source.revision, model=model, approved_at_utc=approved_utc,
                    renewals=[*old.renewals, {"previous_grant_id": old.grant_id,
                                              "previous_model": old.model,
                                              "renewed_at_utc": approved_utc}],
                    sent_categories=dict(old.sent_categories),
                    sent_object_ids=set(old.sent_object_ids),
                    context_policy=copy.deepcopy(policy),
                )
                conv.model = model
                conv.emit_conversation_event("sharing_renewed", payload=conv.grant.view())
                return 200, {"approved": True, "renewed": True,
                             "conversation_id": conv.conversation_id,
                             "snapshot_handle": entry.handle, "sharing": conv.grant.view(),
                             "active_profile": copy.deepcopy(prof),
                             "usage": self._usage_summary_locked(),
                             "spending": self._spending_dict_locked()}
            if self._busy_request_id is not None:
                return 409, {"error_code": "busy_in_flight",
                             "error": "Wait for the current question or stop it first."}
            conv_id = f"conv-{secrets.token_urlsafe(12)}"
            conv = ConversationState(
                conversation_id=conv_id,
                snapshot_handle=entry.handle,
                sample_key="",
                model=model,
                created_at=time.monotonic(),
                consent_at_utc=approved_utc,
                source_snapshot=copy.deepcopy(entry.snapshot),
                active_profile=copy.deepcopy(prof),
                source_context=source,
            )
            conv.grant = SharingGrant(
                grant_id=f"grant-{secrets.token_hex(6)}", conversation_id=conv_id,
                snapshot_handle=entry.handle, snapshot_id=entry.snapshot_id,
                projection_digest=source.index.projection_digest, revision=source.revision,
                model=model, approved_at_utc=approved_utc,
                context_policy=copy.deepcopy(policy),
            )
            conv.record_used_profile(prof)
            conv.emit_conversation_event("sharing_approved", payload=conv.grant.view())
            self._conv = conv
            return 200, {
                "approved": True,
                "authorized": True,
                "conversation_id": conv_id,
                "snapshot_handle": entry.handle,
                "model": model,
                "consent_at_utc": approved_utc,
                "sharing": conv.grant.view(),
                "active_profile": copy.deepcopy(prof),
                "is_fixture": self._config.is_fixture,
                "transport_kind": self.transport_kind,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    def revoke(self, conversation_id: str | None = None) -> tuple[int, dict[str, Any]]:
        """Withdraw consent and clear active conversation (retains process-wide usage).

        For an imported source (2C.1) the grant is revoked and the conversation record is
        kept readable: an in-flight call is stopped and accounted like Stop, no further call
        is made, and the response says that data already sent cannot be recalled.
        """
        with self._lock:
            conv = self._conv
            grant_conv = (
                conv is not None
                and conv.grant is not None
                and (conversation_id is None or conv.conversation_id == conversation_id)
            )
            busy = self._busy_request_id
        if grant_conv:
            in_flight = False
            if busy is not None:
                _st, stopped = self.stop(busy)
                in_flight = bool(stopped.get("in_flight_provider_call"))
            with self._lock:
                if self._conv is conv and conv is not None and not conv.grant.revoked:
                    conv.grant.revoked = True
                    conv.grant.revoked_at_utc = utc_now_iso()
                    conv.emit_conversation_event("sharing_revoked", payload={
                        "grant_id": conv.grant.grant_id,
                        "in_flight_provider_call": in_flight,
                    })
                return 200, {
                    "authorized": False,
                    "sharing_revoked": True,
                    "conversation_id": conv.conversation_id if conv else None,
                    "in_flight_provider_call": in_flight,
                    "note": (
                        "Sharing revoked. No further requests will be sent. "
                        + ("A request already in flight may still be processed and billed "
                           "upstream. " if in_flight else "")
                        + "Data already sent cannot be recalled. Local inspection continues."
                    ),
                    "sharing": conv.grant.view() if conv and conv.grant else None,
                    "usage": self._usage_summary_locked(),
                    "spending": self._spending_dict_locked(),
                }
        with self._lock:
            # B1: a late request to end an earlier conversation never stops the current one
            if self._cancel_event is not None and (
                    conversation_id is None or self._conv is None
                    or self._conv.conversation_id == conversation_id):
                self._cancel_event.set()
            eng = self._conv if (
                self._conv is not None and self._conv.engineering_consent
                and (conversation_id is None or self._conv.conversation_id == conversation_id)
            ) else None
            if eng is not None:
                # 3A.1 correction (C5): keep the study-assistant record readable (export and
                # refusal evidence) but expire its consent for dispatch and adoption
                if not eng.engineering_consent.get("revoked_at_utc"):
                    eng.engineering_consent["revoked_at_utc"] = utc_now_iso()
                    eng.emit_conversation_event("engineering_consent_revoked", payload={
                        "conversation_id": eng.conversation_id})
                    self._keep_locked(eng, "consent", event="ended",
                                      in_flight_provider_call=self._in_provider_call)
                return 200, {
                    "authorized": False, "engineering_consent_revoked": True,
                    "conversation_id": eng.conversation_id,
                    "usage": self._usage_summary_locked(),
                    "spending": self._spending_dict_locked(),
                }
            if conversation_id is None or (
                self._conv and self._conv.conversation_id == conversation_id
            ):
                self._conv = None
            return 200, {
                "authorized": False,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    def go_offline(self) -> tuple[int, dict[str, Any]]:
        """End consent and deactivate the profile: nothing can be sent until one is applied (3E).

        A running question is stopped as by Stop. Saved profiles, usage and the record of the
        ended conversation stay. The activation number moves on, so an earlier consent can
        never match again.
        """
        _status, out = self.revoke(None)
        with self._lock:
            self._active_profile = None
            self._active_profile_version += 1
            return 200, {**out, "active_profile": None,
                         "active_profile_version": self._active_profile_version}

    def reconcile_unknown_charge(self) -> tuple[int, dict[str, Any]]:
        """Voluntarily clear the advisory unknown-charge banner (never required to send)."""
        with self._lock:
            self._unknown_charge_advisory = False
            self._unknown_charge_reason = ""
            return 200, {
                "reconciled": True,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    def stop(self, request_id: str | None = None) -> tuple[int, dict[str, Any]]:
        """Signal cancellation for the in-flight request and emit ``stop_requested`` (C06, C13)."""
        with self._lock:
            active_id = self._busy_request_id
            if active_id is None:
                return 200, {
                    "stopped": False,
                    "message": "No live request is currently in progress.",
                    "usage": self._usage_summary_locked(),
                    "spending": self._spending_dict_locked(),
                }
            if request_id and request_id != active_id:
                return 200, {
                    "stopped": False,
                    "message": "Request already finished.",
                    "usage": self._usage_summary_locked(),
                    "spending": self._spending_dict_locked(),
                }
            if self._cancel_event is not None:
                self._cancel_event.set()
            qrec = self._active_qrec
            in_flight = self._in_provider_call
            if qrec is not None and not qrec.stop_requested:
                qrec.stop_requested = True
                led = self._active_ledger_locked()
                led.interrupted_questions += 1
                if in_flight:
                    led.unobserved_in_flight_calls += 1
                    self._unknown_charge_advisory = True
                    self._unknown_charge_reason = (
                        "Stopped while an OpenRouter request was in flight; "
                        "upstream execution or billing may still occur."
                    )
                qrec.emit(
                    "stop_requested",
                    elapsed_ms=(time.monotonic() - qrec.started_mono) * 1000.0,
                    payload={
                        "in_flight_provider_call": in_flight,
                        "upstream_outcome_unknown": in_flight,
                        "note": (
                            "Stop requested while an outbound provider call was in flight; "
                            "no further dispatches will occur, and upstream completion cannot "
                            "be cancelled mid-flight."
                            if in_flight
                            else "Stop requested between provider calls; execution halted."
                        ),
                    },
                )
                if self._conv is not None:
                    self._conv.interventions.append({
                        "ts_utc": utc_now_iso(),
                        "request_id": active_id,
                        "action": "stop_requested",
                        "in_flight_provider_call": in_flight,
                    })
            return 200, {
                "stopped": True,
                "request_id": active_id,
                "in_flight_provider_call": in_flight,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    def get_events(
        self,
        *,
        conversation_id: str,
        request_id: str | None = None,
        after_seq: int = 0,
        since_token: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Return ordered server-owned delta events for live Inspector polling (C06, C12, C14).

        WB-30: request-scoped replies carry ``state_token``, a digest of the complete trace and
        usage snapshot. When the caller's ``since_token`` still matches, the reply omits the
        trace and usage (``unchanged: true``). Any change, including late accounting with an
        unchanged event sequence, alters the token. Omit ``since_token`` for a full sync.
        """
        if isinstance(after_seq, bool) or not isinstance(after_seq, int) or after_seq < 0:
            return 400, {
                "error_code": "invalid_cursor",
                "error": "after_seq must be a non-negative integer.",
            }
        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != conversation_id:
                return 409, {
                    "error_code": "stale_conversation",
                    "error": "Conversation is inactive, cleared, or does not match.",
                }
            if request_id:
                qrec = conv.questions_by_id.get(request_id)
                if qrec is None:
                    # Registration race when /ask and /events start concurrently
                    return 200, {
                        "pending": True,
                        "conversation_id": conversation_id,
                        "request_id": request_id,
                        "events": [],
                        "last_seq": after_seq,
                        "terminal": False,
                        "question_status": "pending",
                        "trace": None,
                        "usage": self._usage_summary_locked(),
                    }
                last_seq = int(qrec.events[-1]["seq"]) if qrec.events else after_seq
                live_trace = self._snapshot_question_trace_locked(qrec, conv)
                usage = self._usage_summary_locked()
                state_token = _poll_state_token(live_trace, usage)
                base = {
                    "pending": False,
                    "conversation_id": conversation_id,
                    "request_id": request_id,
                    "last_seq": last_seq,
                    "terminal": qrec.terminal_emitted,
                    "question_status": qrec.status,
                    "state_token": state_token,
                }
                if isinstance(since_token, str) and since_token == state_token:
                    return 200, {**base, "unchanged": True, "events": []}
                delta = [copy.deepcopy(ev) for ev in qrec.events if int(ev["seq"]) > after_seq]
                return 200, {
                    **base,
                    "unchanged": False,
                    "events": delta,
                    "trace": live_trace,
                    "usage": usage,
                }

            # Full conversation snapshot for Inspector open/reconnect without specific request_id
            traces = [self._snapshot_question_trace_locked(q, conv) for q in conv.questions]
            return 200, {
                "pending": False,
                "conversation_id": conversation_id,
                "request_id": None,
                "traces": traces,
                "transitions": copy.deepcopy(conv.transitions),
                "conversation_events": copy.deepcopy(conv.conversation_events),
                "usage": self._usage_summary_locked(),
            }

    def preview_context(
        self,
        *,
        conversation_id: str | None,
        snapshot_handle: str,
        question: str = "",
        attached_object_ids: Any = None,
    ) -> tuple[int, dict[str, Any]]:
        """Preview planned history projection, references, and capacity BEFORE send (AD-05, C08)."""
        entry = self._cache.get(snapshot_handle)
        source = self._source_for(entry) if entry is not None else None
        if entry is None or source is None:
            return 400, {
                "error_code": "stale_snapshot",
                "error": "Snapshot handle is missing, expired, or ineligible.",
            }
        ok_ref, ordered_ids, refs_list, err_code, err_msg = validate_references(
            entry.snapshot,
            attached_object_ids=attached_object_ids or [],
            summarizer=source.summarize_reference,
            source_identity=source.reference_source_identity,
        )
        if not ok_ref:
            return 400, {"error_code": err_code, "error": err_msg}

        with self._lock:
            conv = (
                self._conv
                if (self._conv and self._conv.conversation_id == conversation_id)
                else None
            )
            prof = copy.deepcopy(self._active_profile)
        settings = prof["settings"] if prof else self._env_seed_defaults()
        policy, hist_exchanges, projection, ctx_block = self._plan_context(
            conv, source, settings)
        _, eng_header, att_json = source.build_user_prompt(
            question.strip() or "(draft question)", refs_list
        )
        est = estimate_input_context(
            system_prompt_text=source.system_prompt,
            tool_schemas=source.catalog.wire_schemas,
            engineering_header=eng_header,
            attached_objects=refs_list,
            attached_json=att_json,
            history_exchanges=hist_exchanges,
            current_question=question.strip(),
            intermediate_assistant_messages=[],
            intermediate_tool_messages=[],
            reported_prompt_tokens=None,
            history_projection=projection,
            context_capacity_tokens=settings.get("context_capacity_tokens"),
            output_reserve_tokens=int(settings.get("max_output_tokens") or 4096),
            context_block_text=ctx_block.get("text"),
            context_block_report=ctx_block["report"],
        )
        cap = check_context_capacity(
            total_input_bytes=est["total_bytes"],
            max_output_tokens=int(settings.get("max_output_tokens") or 4096),
            context_capacity_tokens=settings.get("context_capacity_tokens"),
        )
        return 200, {
            "ok": True,
            "active_profile": prof,
            "attached_object_ids": ordered_ids,
            "attached_objects": refs_list,
            "history_projection": projection,
            "estimated_context": est,
            "capacity": cap,
            "context_policy": policy,
            "context_block": {**ctx_block["report"], "blocking": ctx_block["blocking"],
                              "support_issues": ctx_block["support_issues"],
                              "limit_bytes": MAX_BLOCK_BYTES},
            "selected_evidence": list(conv.selected_evidence) if conv else [],
        }

    # ------------------------------------------------------------------
    # Prompt Construction & Snapshot Trace Helper
    # ------------------------------------------------------------------

    def _snapshot_question_trace_locked(
        self,
        qrec: QuestionRecord,
        conv: ConversationState,
    ) -> dict[str, Any]:
        if qrec.latest_trace is not None and qrec.terminal_emitted:
            out = copy.deepcopy(qrec.latest_trace)
            out["events"] = copy.deepcopy(qrec.events)
            out["accounting_adjustments"] = copy.deepcopy(qrec.accounting_adjustments)
            return out
        st = qrec.profile_snapshot["settings"]
        wall = extract_wall_model(conv.source_snapshot) or {
            "sample_key": conv.sample_key,
            "model_name": (conv.source_snapshot.get("meta") or {}).get("model_name") or "Wall",
            "source_revision": qrec.source_revision,
        }
        attempts_copy = copy.deepcopy(qrec.attempts)
        live = summarize_question_trace(
            request_id=qrec.request_id,
            question=qrec.question,
            attached_objects=qrec.attached_objects,
            wall=wall,
            status=qrec.status,
            termination=qrec.termination,
            error_message=qrec.error,
            incomplete=qrec.incomplete,
            question_elapsed_ms=(time.monotonic() - qrec.started_mono) * 1000.0,
            max_provider_calls=int(st["max_provider_calls_per_ask"]),
            max_tool_calls=int(st["max_tool_calls_per_ask"]),
            repeated_failure_guard=int(st["repeated_failure_guard"]),
            invocations=copy.deepcopy(qrec.invocations),
            attempts=attempts_copy,
            limit_notice=qrec.limit_notice,
            profile_snapshot=copy.deepcopy(qrec.profile_snapshot),
            history_projection=copy.deepcopy(qrec.history_projection),
            events=copy.deepcopy(qrec.events),
        )
        live.update(_intent_view(qrec))
        return live

    # ------------------------------------------------------------------
    # Single Execution Loop: ask()
    # ------------------------------------------------------------------

    def ask(
        self,
        *,
        conversation_id: str,
        snapshot_handle: str,
        request_id: str,
        question: str,
        attached_object_id: str | None = None,
        attached_object_ids: list[str] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Run one synchronous bounded live ask turn with read-only tools & server event stream.

        The steps live in :class:`~thermalfea.study.workbench_ask.AskRun`; this method
        validates the request and admits the question (one lifecycle, gate and ledger).
        ``cancel_event`` (WB-33) lets a caller publish cancellation before dispatch: if it is
        already set at registration the question is recorded as stopped with no provider call.
        """
        admitted = self._admit_question(
            conversation_id=conversation_id,
            snapshot_handle=snapshot_handle,
            request_id=request_id,
            question=question,
            attached_object_id=attached_object_id,
            attached_object_ids=attached_object_ids,
            cancel_event=cancel_event,
        )
        if isinstance(admitted, tuple):
            return admitted
        try:
            return admitted.execute()
        finally:
            with self._lock:
                if self._busy_request_id == admitted.req_id:
                    self._busy_request_id = None
                    self._cancel_event = None
                    self._in_provider_call = False
                    self._active_qrec = None
            self._shared.gate.release(self._dispatch_label)

    def _source_for(self, entry: CachedSnapshot) -> SourceContext | None:
        """The frozen source context a live conversation may use for ``entry`` (or None).

        Built-in walls use their sample context. Imported sources use their inspection
        context, but every send additionally requires a valid sharing grant (2C.1).
        """
        if entry.eligible:
            return entry.source
        if entry.source is not None and entry.source.kind == "engineering":
            return entry.source  # 3A: proposal-only; no model values are shared
        if entry.inspection is not None and entry.inspection.kind == "import":
            return entry.inspection
        return None

    def _sharing_problem_locked(
        self, conv: ConversationState | None, source: SourceContext, model_id: str
    ) -> tuple[str, str] | None:
        """Grant check before every outbound call for an imported source (caller holds lock).

        3A.1: an engineering source is checked here too (scope and remote consent).
        """
        if source.kind == "engineering":
            return self._engineering_problem_locked(conv, source)
        if source.kind != "import":
            return None
        if conv is None or self._conv is not conv:
            return ("sharing_not_approved",
                    "This conversation is no longer active. Review sharing to start again.")
        prof = self._active_profile or conv.active_profile
        problem = grant_problem(
            conv.grant, source=source, model_id=model_id,
            snapshot_alive=lambda h: self._cache.get(h) is not None,
            current_policy=context_policy(prof["settings"]) if prof else None,
        )
        if problem is None and self._source_guard is not None:
            problem = self._source_guard()
        return problem

    @staticmethod
    def _plan_context(
        conv: ConversationState | None, source: SourceContext, settings: dict[str, Any]
    ) -> tuple[dict[str, Any], list[Any], dict[str, Any], dict[str, Any]]:
        """2C.2A: one assembler for preview, review, admission and recording.

        Returns ``(policy, history_exchanges, history_projection, context_block)``.
        """
        prior_qs = list(conv.questions) if conv else []
        history_copy, projection = project_history(prior_qs, settings)
        policy = context_policy(settings)
        inc = set(projection.get("included_question_ids") or [])
        block = build_context_block(
            policy=policy, source=source,
            included_questions=[q for q in prior_qs if q.request_id in inc],
            excluded_questions=projection.get("excluded_questions") or [],
            selected_ids=list(conv.selected_evidence) if conv else [],
            all_questions=prior_qs,
        )
        block["support_issues"] = policy_support(policy, source.kind)
        return policy, history_copy, projection, block

    @staticmethod
    def _review_fingerprint(policy: dict[str, Any], block: dict[str, Any],
                            projection: dict[str, Any] | None,
                            selected: list[str]) -> str:
        blob = json.dumps({"policy": policy, "selected": selected,
                           "history": (projection or {}).get("included_question_ids"),
                           "directory": (block["report"].get("directory") or {}).get("count"),
                           "evidence": (block["report"].get("evidence") or {}).get("included")},
                          sort_keys=True, default=str)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]

    def _admit_question(
        self,
        *,
        conversation_id: str,
        snapshot_handle: str,
        request_id: str,
        question: str,
        attached_object_id: str | None,
        attached_object_ids: list[str] | None,
        cancel_event: threading.Event | None,
    ) -> AskRun | tuple[int, dict[str, Any]]:
        """Validate and register one question; return an :class:`AskRun` or a refusal."""
        if not isinstance(request_id, str) or not request_id.strip():
            return 400, {"error_code": "invalid_request", "error": "request_id is required."}
        req_id = request_id.strip()
        if not isinstance(question, str) or not question.strip():
            return 400, {"error_code": "empty_question", "error": "Enter a question first."}
        # WB-34: trimming only detects blank input; the authored text (Unicode, indentation,
        # line breaks, trailing whitespace) is sent, recorded and exported unchanged.
        q_clean = question
        if len(q_clean) > MAX_QUESTION_CHARS:
            return 400, {
                "error_code": "question_too_long",
                "error": f"Question exceeds the {MAX_QUESTION_CHARS}-character limit.",
            }

        entry = self._cache.get(snapshot_handle)
        if entry is None:
            return 400, {
                "error_code": "stale_snapshot",
                "error": "Snapshot handle is missing or expired. Click Refresh and reauthorize.",
            }
        source = self._source_for(entry)
        if source is None:
            return 403, {
                "error_code": "source_not_eligible",
                "error": "Live OpenRouter chat is limited to the two built-in sample walls.",
            }

        ok_ref, ordered_ref_ids, refs_list, ref_code, ref_msg = validate_references(
            entry.snapshot,
            attached_object_id=attached_object_id,
            attached_object_ids=attached_object_ids,
            summarizer=source.summarize_reference,
            source_identity=source.reference_source_identity,
        )
        if not ok_ref:
            return 400, {"error_code": ref_code, "error": ref_msg}

        cancel_ev = cancel_event if cancel_event is not None else threading.Event()
        t_ask0 = time.monotonic()

        with self._lock:
            conv = self._conv
            if conv is None or conv.conversation_id != conversation_id:
                return 403, {
                    "error_code": "not_authorized",
                    "error": "Live session is not authorized or was revoked. Authorize first.",
                }
            if conv.snapshot_handle != snapshot_handle:
                return 409, {
                    "error_code": "snapshot_mismatch",
                    "error": "The loaded wall changed after authorization. Reauthorize first.",
                }
            # Duplicate request_id guard (C06): idempotent replay if done, 409 if still running
            existing_q = conv.questions_by_id.get(req_id)
            if existing_q is not None:
                if existing_q.terminal_response is not None:
                    return existing_q.terminal_status_code, copy.deepcopy(
                        existing_q.terminal_response
                    )
                return 409, {
                    "error_code": "duplicate_in_flight",
                    "error": "This request_id is already running.",
                }
            if self._busy_request_id is not None:
                return 409, {
                    "error_code": "duplicate_in_flight",
                    "error": "Another question is waiting for OpenRouter. Wait or click Stop.",
                }

            prof_snap = copy.deepcopy(self._active_profile or conv.active_profile)
            settings = prof_snap["settings"]
            blocked = self._sharing_problem_locked(conv, source, str(settings["model"]))
            if blocked is not None:
                return 403, {
                    "error_code": blocked[0],
                    "error": blocked[1].removesuffix(" No provider call was made.")
                    + " No provider call was made.",
                    "sharing": conv.grant.view() if conv.grant is not None else None,
                }
            policy, history_copy, history_projection, ctx_block = self._plan_context(
                conv, source, settings)
            if ctx_block["support_issues"]:
                return 409, {
                    "error_code": "policy_unsupported_for_source",
                    "error": " ".join(i["reason"] for i in ctx_block["support_issues"])
                    + " No provider call was made.",
                    "issues": ctx_block["support_issues"],
                }
            if ctx_block["blocking"]:
                return 409, {
                    "error_code": "selection_unavailable",
                    "error": "A result selected for later questions cannot be included ("
                    + ", ".join(f"{b['id']}: {b['reason']}" for b in ctx_block["blocking"])
                    + "). Remove it or change the history policy, then send again. "
                    "No provider call was made.",
                    "blocking": ctx_block["blocking"],
                }
            if ctx_block["report"]["block_bytes"] > MAX_BLOCK_BYTES:
                return 413, {
                    "error_code": "context_block_too_large",
                    "error": f"The context block would be {ctx_block['report']['block_bytes']:,}"
                    f" bytes (limit {MAX_BLOCK_BYTES:,}). Choose Previously referenced instead "
                    "of All objects, select fewer results, or narrow the history. Nothing was "
                    "truncated and no provider call was made.",
                    "context_block": ctx_block["report"],
                }

            user_prompt, eng_header, attached_json = source.build_user_prompt(q_clean, refs_list)
            plan_ctx = source.plan(req_id) if source.plan is not None else None
            plan_text = (plan_ctx or {}).get("text")
            planned_ctx = estimate_input_context(
                system_prompt_text=source.system_prompt,
                tool_schemas=source.catalog.wire_schemas,
                engineering_header=eng_header + (f"\n\n{plan_text}" if plan_text else ""),
                attached_objects=refs_list,
                attached_json=attached_json,
                history_exchanges=history_copy,
                current_question=q_clean,
                intermediate_assistant_messages=[],
                intermediate_tool_messages=[],
                reported_prompt_tokens=None,
                api_key=self._config.api_key,
                history_projection=history_projection,
                context_capacity_tokens=settings.get("context_capacity_tokens"),
                output_reserve_tokens=int(settings["max_output_tokens"]),
                context_block_text=ctx_block.get("text"),
                context_block_report=ctx_block["report"],
            )
            cap_check = check_context_capacity(
                total_input_bytes=planned_ctx["total_bytes"],
                max_output_tokens=int(settings["max_output_tokens"]),
                context_capacity_tokens=settings.get("context_capacity_tokens"),
            )
            if cap_check["exceeds_capacity"]:
                return 400, {
                    "error_code": "context_budget_exceeded",
                    "error": (
                        f"{cap_check['note']} No silent truncation was applied. "
                        "Switch history policy to Recent exchanges or Current only, "
                        "remove references, clear the conversation, or cancel."
                    ),
                    "capacity": cap_check,
                    "history_projection": history_projection,
                    "options": [
                        "Switch profile history to Recent exchanges",
                        "Switch profile history to Current question only",
                        "Remove one or more explicit references",
                        "Clear conversation",
                    ],
                }

            gate_refusal = self._shared.gate.try_acquire(self._dispatch_label)
            if gate_refusal is not None:
                return 409, {"error_code": "dispatch_busy", "error": gate_refusal}

            qrec = QuestionRecord(
                request_id=req_id,
                order=conv.next_question_order,
                question=q_clean,
                source_revision=entry.revision,
                attached_object_ids=list(ordered_ref_ids),
                attached_objects=copy.deepcopy(refs_list),
                profile_snapshot=prof_snap,
                started_at_utc=utc_now_iso(),
                started_mono=t_ask0,
                user_wire_prompt=user_prompt,
                history_projection=history_projection,
            )
            conv.next_question_order += 1
            conv.record_used_profile(prof_snap)
            conv.questions.append(qrec)
            conv.questions_by_id[req_id] = qrec

            qrec.emit(
                "question_accepted",
                elapsed_ms=0.0,
                payload={
                    "order": qrec.order,
                    "question_excerpt": q_clean[:160],
                    "source_revision": entry.revision,
                    "attached_object_ids": list(ordered_ref_ids),
                    "profile_id": prof_snap["profile_id"],
                    "profile_revision": prof_snap["revision"],
                    "model": settings["model"],
                },
            )
            qrec.emit(
                "context_assembled",
                elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                payload={
                    "history_mode": history_projection["history_mode"],
                    "included_count": history_projection["included_count"],
                    "excluded_count": history_projection["excluded_count"],
                    "included_question_ids": history_projection["included_question_ids"],
                    "history_policy_version": history_projection["history_policy_version"],
                    "prior_tool_payloads_requested": history_projection["prior_tool_payloads"][
                        "requested"
                    ],
                    "prior_tool_payloads_effective": False,
                    "reference_count": len(refs_list),
                    "total_bytes": planned_ctx["total_bytes"],
                    "capacity": cap_check,
                    **({"context_policy": policy, "context_block": ctx_block["report"]}
                       if source.kind == "import" else {}),
                },
            )

            self._busy_request_id = req_id
            self._cancel_event = cancel_ev
            self._active_qrec = qrec
            if cancel_ev.is_set():
                # WB-33: Stop acknowledged before admission; account it like any stop.
                qrec.stop_requested = True
                self._active_ledger_locked().interrupted_questions += 1
                qrec.emit(
                    "stop_requested",
                    elapsed_ms=0.0,
                    payload={
                        "in_flight_provider_call": False,
                        "upstream_outcome_unknown": False,
                        "note": "Stop requested before dispatch; no provider call was made.",
                    },
                )
            api_key = self._config.api_key or ""

        return AskRun(
            self,
            conv=conv,
            source=source,
            conversation_id=conversation_id,
            req_id=req_id,
            question=q_clean,
            refs_list=refs_list,
            cancel_ev=cancel_ev,
            t_ask0=t_ask0,
            qrec=qrec,
            prof_snap=prof_snap,
            history_copy=history_copy,
            history_projection=history_projection,
            user_prompt=(source.build_user_prompt(q_clean, refs_list, plan_text)[0]
                         if plan_text else user_prompt),
            plan_context=plan_ctx,
            eng_header=eng_header,
            attached_json=attached_json,
            api_key=api_key,
            context_block=ctx_block if source.kind == "import" else None,
        )

    # ------------------------------------------------------------------
    # Canonical Investigation Export (thermalfea-investigation/1, C15)
    # ------------------------------------------------------------------

    def export_investigation(
        self,
        *,
        conversation_id: str | None = None,
        fmt: str = "json",
        display_temp_unit: str = "K",
    ) -> tuple[int, dict[str, Any]]:
        """Build a canonical JSON or Markdown investigation export from server state (C15)."""
        fmt_clean = str(fmt or "json").strip().lower()
        if fmt_clean not in ("json", "markdown", "both"):
            return 400, {
                "error_code": "invalid_format",
                "error": "Export format must be 'json', 'markdown', or 'both'.",
            }
        unit_clean = "°C" if str(display_temp_unit or "K").strip() in ("°C", "C") else "K"

        with self._lock:
            conv = self._conv
            if conv is None:
                return 400, {
                    "error_code": "no_active_conversation",
                    "error": "No active authorized conversation to export.",
                }
            if conversation_id is not None and conv.conversation_id != conversation_id:
                return 409, {
                    "error_code": "stale_conversation",
                    "error": "Requested conversation_id does not match the active conversation.",
                }

            src_ctx = conv.source_context
            grant_view = conv.grant.view() if conv.grant is not None else None
            used_profiles = list(copy.deepcopy(conv.used_profiles).values())
            transitions = copy.deepcopy(conv.transitions)
            source_snap = copy.deepcopy(conv.source_snapshot)
            consent_utc = conv.consent_at_utc
            conv_id = conv.conversation_id
            denied = copy.deepcopy(conv.denied_actions)
            interventions = copy.deepcopy(conv.interventions)

            questions_out: list[dict[str, Any]] = []
            evidence_out: list[dict[str, Any]] = []
            inspections_out: list[dict[str, Any]] = []
            proposals_out: list[dict[str, Any]] = []
            operations_out: list[dict[str, Any]] = []
            per_inv_usage: list[dict[str, Any]] = []
            per_q_usage: list[dict[str, Any]] = []

            conv_calls = 0
            conv_pt = 0
            conv_pt_calls = 0
            conv_ct = 0
            conv_ct_calls = 0
            conv_rt: int | None = None
            conv_rt_calls = 0
            conv_nrt: int | None = None
            conv_nrt_calls = 0
            conv_usd = 0.0
            conv_usd_calls = 0

            for q in conv.questions:
                prof = q.profile_snapshot
                pref = f"{prof['profile_id']}:v{prof['revision']}"
                attempts_copy = copy.deepcopy(q.attempts)
                link_rejections_and_recoveries(attempts_copy)

                invs_copy = copy.deepcopy(q.invocations)
                for inv in invs_copy:
                    conv_calls += 1
                    pt = inv.get("prompt_tokens")
                    ct = inv.get("completion_tokens")
                    rt = inv.get("reasoning_tokens")
                    nrt = inv.get("non_reasoning_completion_tokens")
                    cost = inv.get("cost_usd")
                    if isinstance(pt, int):
                        conv_pt += pt
                        conv_pt_calls += 1
                    if isinstance(ct, int):
                        conv_ct += ct
                        conv_ct_calls += 1
                    if isinstance(rt, int):
                        conv_rt = (conv_rt or 0) + rt
                        conv_rt_calls += 1
                    if isinstance(nrt, int):
                        conv_nrt = (conv_nrt or 0) + nrt
                        conv_nrt_calls += 1
                    if (
                        isinstance(cost, (int, float))
                        and not isinstance(cost, bool)
                        and math.isfinite(float(cost))
                    ):
                        conv_usd += float(cost)
                        conv_usd_calls += 1
                    per_inv_usage.append({
                        "question_id": q.request_id,
                        "invocation_index": inv.get("invocation_index"),
                        "requested_model": inv.get("requested_model"),
                        "provider_reported_model": inv.get("provider_reported_model"),
                        "actual_model": inv.get("actual_model"),
                        "model_identity_status": inv.get("model_identity_status"),
                        "prompt_tokens": pt,
                        "completion_tokens": ct,
                        "reasoning_tokens": rt,
                        "non_reasoning_completion_tokens": nrt,
                        "max_output_tokens": inv.get("max_output_tokens"),
                        "output_utilization_pct": inv.get("output_utilization_pct"),
                        "elapsed_ms": inv.get("elapsed_ms"),
                        "finish_reason": inv.get("finish_reason"),
                        "cost_usd": cost,
                        "cost_usd_decimal": f"{float(cost):.6f}" if cost is not None else None,
                    })

                trace_snap = self._snapshot_question_trace_locked(q, conv)
                q_sum = trace_snap["summary"]
                per_q_usage.append({
                    "question_id": q.request_id,
                    "order": q.order,
                    "provider_calls": trace_snap["counts"]["provider_calls"],
                    "tool_attempts": trace_snap["counts"]["tool_attempts"],
                    "tool_rejected": trace_snap["counts"]["tool_rejected"],
                    "prompt_tokens": q_sum["prompt_tokens"],
                    "prompt_tokens_calls": q_sum["prompt_tokens_calls"],
                    "completion_tokens": q_sum["completion_tokens"],
                    "completion_tokens_calls": q_sum["completion_tokens_calls"],
                    "reasoning_tokens": q_sum["reasoning_tokens"],
                    "reasoning_tokens_calls": q_sum["reasoning_tokens_calls"],
                    "non_reasoning_completion_tokens": q_sum["non_reasoning_completion_tokens"],
                    "non_reasoning_calls": q_sum["non_reasoning_calls"],
                    "reported_usd": q_sum["cost_usd"],
                    "reported_usd_decimal": (
                        f"{float(q_sum['cost_usd']):.6f}"
                        if q_sum["cost_usd"] is not None
                        else None
                    ),
                    "cost_known_calls": q_sum["cost_known_calls"],
                    "provider_time_ms": q_sum["provider_time_ms"],
                    "tool_time_ms": q_sum["tool_time_ms"],
                    "question_elapsed_ms": q_sum["question_elapsed_ms"],
                })

                ev_ids: list[str] = []
                for c in q.calculations:
                    cid = str(c["id"])
                    ev_ids.append(cid)
                    base_c = c.get("baseline")
                    prim_c = c.get("primary") or {}
                    evidence_out.append({
                        "calculation_id": cid,
                        "source_question_id": q.request_id,
                        "source_question_order": q.order,
                        "source_attempt_index": c.get("sourceAttemptIndex"),
                        "source": {
                            "sample_key": conv.sample_key,
                            "source_revision": c.get("sourceRevision"),
                        },
                        "target": c.get("targetName") or "Joint",
                        "physical_inputs": copy.deepcopy(c.get("inputs") or {}),
                        "changed_inputs": (
                            {
                                "h_W_m2K": {
                                    "baseline": base_c.get("h_W_m2K"),
                                    "trial": prim_c.get("h_W_m2K"),
                                }
                            }
                            if isinstance(base_c, dict)
                            else {}
                        ),
                        "baseline_configuration": copy.deepcopy(base_c) if base_c else None,
                        "trial_configuration": (
                            {"h_W_m2K": prim_c.get("h_W_m2K")} if base_c else None
                        ),
                        "executed_case": c.get("executedCase") or c.get("label"),
                        "method": "1D steady series conduction (analytical, no FEM)",
                        "method_version": "workbench-analytical/1",
                        "assumptions": copy.deepcopy(c.get("assumptions") or {}),
                        "si_outputs": {
                            "Q_W": prim_c.get("Q_W"),
                            "dT_joint_K": prim_c.get("dT_joint_K"),
                            "R_left_K_W": prim_c.get("R_left_K_W"),
                            "R_joint_K_W": prim_c.get("R_joint_K_W"),
                            "R_right_K_W": prim_c.get("R_right_K_W"),
                            "R_total_K_W": prim_c.get("R_total_K_W"),
                            "T_left_joint_K": prim_c.get("T_left_joint_K"),
                            "T_right_joint_K": prim_c.get("T_right_joint_K"),
                        },
                        "temperature_profile": {
                            "x_m": prim_c.get("profile_x_m"),
                            "T_K": prim_c.get("profile_T_K"),
                        },
                        "applicability": c.get("assistantBasisNote"),
                        "applicability_origin": (
                            "assistant_attributed_note" if c.get("assistantBasisNote") else None
                        ),
                        "limitations": [
                            "1D steady series conduction only; not a finite-element solution.",
                            (
                                "Evaluates literal source geometry and trial conductance "
                                "shown in executed_case."
                            ),
                        ],
                        "evidence_type": "tool_analytical_calculation",
                        "origin": "thermalfea.study.workbench_analytical.compare_joint",
                    })

                questions_out.append({
                    "question_id": q.request_id,
                    "order": q.order,
                    "user_text": q.question,
                    "source_revision": q.source_revision,
                    "attached_object_ids": list(q.attached_object_ids),
                    "sent_summaries": copy.deepcopy(q.attached_objects),
                    "profile_ref": pref,
                    "response_text": q.response_text,
                    "clarification": q.clarification,
                    "status": q.status,
                    "termination": q.termination,
                    "incomplete": q.incomplete,
                    **{
                        k: v
                        for k, v in _intent_view(q).items()
                        if k != "clarification"
                    },
                    "history_projection": copy.deepcopy(q.history_projection),
                    "started_at_utc": q.started_at_utc,
                    "finished_at_utc": q.finished_at_utc,
                    "evidence_ids": ev_ids,
                    "exclusion_reasons": (
                        []
                        if q.is_compatible_history
                        else [f"non_compatible_history_status:{q.status}"]
                    ),
                    "context": copy.deepcopy(q.context_records),
                    "invocations": invs_copy,
                    "attempts": attempts_copy,
                    "events": copy.deepcopy(q.events),
                    "accounting_adjustments": copy.deepcopy(q.accounting_adjustments),
                    "requests": copy.deepcopy(q.requests),
                    "responses": copy.deepcopy(q.responses),
                    **(
                        {
                            "inspection_ids": [i["inspection_id"] for i in q.inspections],
                            "shared_categories": copy.deepcopy(q.shared_categories),
                        }
                        if src_ctx.kind == "import"
                        else {}
                    ),
                    **(
                        {"proposal_ids": [p["proposal_id"] for p in q.proposals]}
                        if src_ctx.kind == "engineering"
                        else {}
                    ),
                })
                for ins in q.inspections:
                    inspections_out.append(copy.deepcopy(ins))
                operations_out.extend(copy.deepcopy(q.operations))
                for prop in q.proposals:
                    proposals_out.append(copy.deepcopy(
                        conv.proposals_by_id.get(prop["proposal_id"], prop)))

            usage_data = {
                "per_invocation": per_inv_usage,
                "per_question": per_q_usage,
                "conversation": {
                    "provider_calls": conv_calls,
                    "prompt_tokens": conv_pt if conv_pt_calls > 0 or conv_calls == 0 else None,
                    "prompt_tokens_calls": conv_pt_calls,
                    "completion_tokens": conv_ct if conv_ct_calls > 0 or conv_calls == 0 else None,
                    "completion_tokens_calls": conv_ct_calls,
                    "reasoning_tokens": conv_rt,
                    "reasoning_tokens_calls": conv_rt_calls,
                    "non_reasoning_completion_tokens": conv_nrt,
                    "non_reasoning_calls": conv_nrt_calls,
                    "reported_usd": (
                        round(conv_usd, 6) if conv_usd_calls > 0 or conv_calls == 0 else None
                    ),
                    "reported_usd_decimal": (
                        f"{conv_usd:.6f}" if conv_usd_calls > 0 or conv_calls == 0 else None
                    ),
                    "cost_known_calls": conv_usd_calls,
                },
                "server_aggregate": {
                    "real": self._real_usage.to_dict(),
                    "simulated": self._simulated_usage.to_dict(),
                },
            }

            active_st = (self._active_profile or conv.active_profile)["settings"]
            authority_data = {
                "powers": (["read_only"] if src_ctx.kind != "engineering" else
                           list((conv.engineering_consent or {}).get("powers")
                                or ["proposal_only"])),
                "tool_allowlist": sorted(src_ctx.catalog.names),
                "consent_scope": (
                    {
                        "sample_key": conv.sample_key,
                        "gateway": "openrouter",
                        "model": conv.model,
                        "read_only": True,
                    }
                    if conv.grant is None
                    else {
                        "sharing_scope": conv.grant.scope_id,
                        "sharing_scope_version": conv.grant.scope_version,
                        "snapshot_id": conv.grant.snapshot_id,
                        "projection_digest": conv.grant.projection_digest,
                        "gateway": conv.grant.destination,
                        "model": conv.grant.model,
                        "revoked": conv.grant.revoked,
                        "read_only": True,
                    }
                ),
                "consent_timestamp_utc": consent_utc,
                **({"engineering_scope": {
                    **copy.deepcopy(conv.engineering_consent),
                    "valid_now": self._engineering_problem_locked(conv, src_ctx) is None,
                    "enforced_by": "server (study scope, lease and revision; remote consent)",
                }} if src_ctx.kind == "engineering" and conv.engineering_consent else {}),
                "validation_decisions": [
                    {
                        "question_id": q["question_id"],
                        "attempt_index": att["attempt_index"],
                        "tool": att["tool"],
                        "outcome": att["status"],
                    }
                    for q in questions_out
                    for att in q["attempts"]
                ],
                "denied_actions": denied,
                "execution_guards": {
                    "max_provider_calls_per_ask": active_st["max_provider_calls_per_ask"],
                    "max_tool_calls_per_ask": active_st["max_tool_calls_per_ask"],
                    "repeated_failure_guard": active_st["repeated_failure_guard"],
                    "spending_policy": "advisory_owner_managed",
                },
                "interventions": interventions,
            }

        import_export: dict[str, Any] = {}
        if src_ctx.kind == "import":
            ident = src_ctx.index.identity()
            import_export = {
                "tool_catalog": src_ctx.catalog.public_snapshot(),
                "instruction_template_id": (
                    "thermalfea.study.workbench_inspection.INSPECTION_SYSTEM_PROMPT"
                ),
                "instruction_version": INSPECTION_INSTRUCTION_VERSION,
                "source_override": {
                    "source_kind": ident["source_kind"],
                    "sample_key": None,
                    "source_identity": f"import:{ident['snapshot_id']}",
                    "snapshot_id": ident["snapshot_id"],
                    "revision": ident["revision"],
                    "revision_note": ident["revision_note"],
                    "physical_digest": ident["physical_digest"],
                    "physical_digest_algorithm": "sha256-canonical-physical-view/1",
                    "projection_digest": src_ctx.index.projection_digest,
                    "projection_schema": src_ctx.index.projection["schema"],
                    "id_scopes": ident["id_scopes"],
                    "withheld": [
                        "file name and local path", "model name", "study title, objectives "
                        "and notes", "proposals and history", "runs, meshes and fields",
                    ],
                    "reconstruction_instructions": (
                        "Load the same file or study read-only and compare physical_digest; "
                        "inspection evidence is reproducible from that snapshot."
                    ),
                },
                "extra_sections": {
                    "sharing": grant_view,
                    "inspections": inspections_out,
                },
                "extra_limitations": [
                    "Inspection evidence reports recorded model facts and relationships; it "
                    "is not a calculation or a finite-element result.",
                    "Even this sanitized export contains engineering names and values from "
                    "the imported model. Review it before sharing.",
                ],
            }
        if src_ctx.kind == "engineering":
            from .workbench_engineering import (
                ENGINEERING_INSTRUCTION_VERSION,
                SCOPED_INSTRUCTION_VERSION,
            )

            ident = dict(src_ctx.identity)
            scoped = bool(ident.get("grants"))
            import_export = {
                "tool_catalog": src_ctx.catalog.public_snapshot(),
                "instruction_template_id": (
                    "thermalfea.study.workbench_engineering."
                    + ("SCOPED_SYSTEM_PROMPT" if scoped else "ENGINEERING_SYSTEM_PROMPT")),
                "instruction_version": (SCOPED_INSTRUCTION_VERSION if scoped else
                                        ENGINEERING_INSTRUCTION_VERSION),
                "source_override": {
                    "source_kind": "engineering_study",
                    "sample_key": None,
                    "source_identity": f"engineering:{ident.get('study_key')}",
                    "study_key": ident.get("study_key"),
                    "revision": ident.get("revision"),
                    "withheld": ["study folder and path", "study title",
                                 "node coordinates, triangles and full fields" if scoped else
                                 "model values",
                                 "writer, lease and operation identifiers"],
                    "reconstruction_instructions": (
                        "Each proposal's decisions name the native review (prop-...), approval, "
                        "journal entry and saved revision in the study record "
                        "(study.json); the study record holds no transcript."),
                },
                "extra_sections": {"proposals": proposals_out, **(
                    {"native_operations": operations_out} if scoped or operations_out else {})},
                "extra_limitations": [
                    "Assistant proposals are typed definitions for owner review. The "
                    "assistant cannot apply, approve, save or solve; every saved revision is "
                    "an owner decision recorded in the study.",
                    *(["Native operations were computed by ThermalFEA for this session. An "
                       "inspection mesh is temporary and is lost on close or restart; job "
                       "authorizations and run results are kept in the study record."]
                      if scoped else []),
                ],
            }
        # 2C.2A: the safe content entries referenced by the exported request records.
        ref_ids = {m["entry_id"] for q in questions_out for rq in q.get("requests") or []
                   for m in rq.get("messages", []) + rq.get("tools", [])}
        store = getattr(conv, "content_store", None)
        content = store.subset(ref_ids) if store is not None else {}
        if import_export:
            import_export["extra_sections"]["request_content"] = content
        else:
            import_export = {"extra_sections": {"request_content": content}}
        doc = build_investigation_export(
            export_id=new_id("exp"),
            conversation_id=conv_id,
            mode=("unknown_transport" if self.execution_path == "unknown"
                  else self.execution_path),  # WB-44: the classified path, not a flag
            is_simulated=self._simulated_path(),
            source_snapshot=source_snap,
            used_profiles=used_profiles,
            transitions=transitions,
            questions_data=questions_out,
            evidence_records=evidence_out,
            usage_data=usage_data,
            authority_data=authority_data,
            system_prompt_text=src_ctx.system_prompt,
            display_temp_unit=unit_clean,
            api_key=self._config.api_key,
            **import_export,
        )
        if fmt_clean == "json":
            return 200, {"ok": True, "format": "json", "export": doc}
        md = render_investigation_markdown(doc)
        if fmt_clean == "markdown":
            return 200, {
                "ok": True,
                "format": "markdown",
                "export_id": doc["export"]["export_id"],
                "markdown": md,
            }
        return 200, {"ok": True, "format": "both", "export": doc, "markdown": md}
