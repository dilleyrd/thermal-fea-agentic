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
    OpenRouterError,
    chat_completion,
    stdlib_https_transport,
)
from .record import canonical, new_id
from .workbench_analytical import (
    ALLOWED_TOOLS,
    TOOL_SCHEMAS,
    build_tool_catalog_snapshot,
    extract_wall_model,
    is_live_eligible_snapshot,
    run_read_only_tool,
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
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from .workbench_intent import (
    INTENT_MARKER_RULE,
    classify_completed_reply,
    not_evaluated_intent,
    parse_intent_signal,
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
    classify_model_identity,
    unsupported_settings,
    validate_profile_settings,
)
from .workbench_trace import (
    build_sanitized_tool_attempt,
    estimate_input_context,
    link_rejections_and_recoveries,
    redact_text,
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


def _build_truncation_notice(
    *,
    max_output_tokens: int,
    completion_tokens: int | None,
    utilization_pct: float | None,
    reasoning_tokens: int | None,
    non_reasoning_tokens: int | None,
    reasoning_effort: str | None,
) -> str:
    """Build an actionable diagnostic explanation when ``finish_reason == 'length'``."""
    if completion_tokens is not None:
        util_str = f" ({utilization_pct:.1f}%)" if utilization_pct is not None else ""
        used_part = (
            f"used {completion_tokens:,} of {max_output_tokens:,} max output tokens{util_str}"
        )
    else:
        used_part = (
            f"hit the {max_output_tokens:,} max output token limit "
            "(completion token count unavailable)"
        )

    if reasoning_tokens is not None:
        vis_part = (
            f", {non_reasoning_tokens:,} non-reasoning"
            if non_reasoning_tokens is not None
            else ""
        )
        reason_part = f" including {reasoning_tokens:,} reasoning tokens{vis_part}"
    else:
        reason_part = " (reasoning-token usage not reported)"

    effort_hint = (
        f" or lower reasoning effort (currently {reasoning_effort!r})"
        if reasoning_effort
        else " or set a lower reasoning effort"
    )
    return (
        f"Response truncated (finish_reason=length): {used_part}{reason_part}. "
        f"Increase max output tokens (THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS or Agent "
        f"Inspector profile){effort_hint} (THERMALFEA_OPENROUTER_REASONING_EFFORT) for "
        "longer explanations; completed calculations were preserved and no automatic "
        "retry was attempted."
    )


def _intent_view(qrec: QuestionRecord) -> dict[str, Any]:
    """Flat, additive intent/evidence fields shared by trace, response and export (WB-25)."""
    rec = qrec.intent
    if rec is None:
        return {
            "intent": None,
            "intent_basis": None,
            "next_action": None,
            "evidence_generated": bool(qrec.calculations),
            "clarification": qrec.clarification,
        }
    return {
        "intent_schema": rec.get("intent_schema"),
        "intent": rec["intent"],
        "intent_basis": rec["intent_basis"],
        "next_action": rec["next_action"],
        "intent_signal": copy.deepcopy(rec.get("intent_signal")),
        "intent_inference": copy.deepcopy(rec.get("intent_inference")),
        "intent_consistency": rec.get("intent_consistency"),
        "evidence_generated": bool(qrec.calculations),
        "clarification": qrec.clarification,
    }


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
    ) -> None:
        self._shared = shared if shared is not None else SharedExecution()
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
        self._tool_catalog = build_tool_catalog_snapshot()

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

    def active_profile_snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            return copy.deepcopy(self._active_profile)

    def _executor_fields(self) -> dict[str, Any]:
        """WB-38: per-invocation execution identity, so a detached record stays unambiguous.

        The selected profile names a model; in fixture mode the call was executed by the
        offline stand-in transport and its usage numbers are synthetic.
        """
        sim = bool(self._config.is_fixture)
        return {
            "execution_mode": "simulated" if sim else "live",
            "executor": "offline_fixture" if sim else "openrouter",
            "usage_basis": "synthetic" if sim else "provider_reported",
        }

    def _active_ledger_locked(self) -> UsageLedger:
        return self._simulated_usage if self._config.is_fixture else self._real_usage

    def _usage_summary_locked(self) -> dict[str, Any]:
        active = self._active_ledger_locked().to_dict()
        return {
            "active_mode": "simulated" if self._config.is_fixture else "real",
            "real": self._real_usage.to_dict(),
            "simulated": self._simulated_usage.to_dict(),
            "active": active,
        }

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
                "tool_catalog": self._tool_catalog,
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
                    }
                    fresh.transitions.append(transition_rec)
                    fresh.emit_conversation_event(
                        "settings_transition", payload=copy.deepcopy(transition_rec)
                    )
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
                    }
                    conv.transitions.append(transition_rec)
                    conv.emit_conversation_event(
                        "settings_transition", payload=copy.deepcopy(transition_rec)
                    )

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
            )
            fresh.record_used_profile(active_prof)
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
    # Authorization, Revocation, Stop & Live Event Polling
    # ------------------------------------------------------------------

    def authorize(self, snapshot_handle: str) -> tuple[int, dict[str, Any]]:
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
        if active_prof is None:
            return 400, {
                "error_code": "no_active_profile",
                "error": (
                    "No OpenRouter model profile is active. Open Agent Inspector → Profiles & "
                    "settings, choose or create a concrete vendor/model ID, and click Apply first."
                ),
            }

        entry = self._cache.get(snapshot_handle)
        if entry is None:
            return 400, {
                "error_code": "stale_snapshot",
                "error": "Snapshot handle is missing or expired. Click Refresh and try again.",
            }
        if not entry.eligible or entry.wall is None:
            return 403, {
                "error_code": "source_not_eligible",
                "error": (
                    "Live OpenRouter chat is limited to the two built-in sample walls "
                    "(Reference wall and Asymmetric wall). Imported files remain strictly "
                    "read-only."
                ),
            }

        conv_id = f"conv-{secrets.token_urlsafe(12)}"
        consent_utc = utc_now_iso()
        model_id = active_prof["settings"]["model"]
        with self._lock:
            conv = ConversationState(
                conversation_id=conv_id,
                snapshot_handle=entry.handle,
                sample_key=entry.sample_key,
                model=model_id,
                created_at=time.monotonic(),
                consent_at_utc=consent_utc,
                source_snapshot=copy.deepcopy(entry.snapshot),
                active_profile=copy.deepcopy(active_prof),
            )
            conv.record_used_profile(active_prof)
            self._conv = conv
            return 200, {
                "authorized": True,
                "conversation_id": conv_id,
                "snapshot_handle": entry.handle,
                "sample_key": entry.sample_key,
                "model": model_id,
                "consent_at_utc": consent_utc,
                "active_profile": copy.deepcopy(active_prof),
                "is_fixture": self._config.is_fixture,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

    def revoke(self, conversation_id: str | None = None) -> tuple[int, dict[str, Any]]:
        """Withdraw consent and clear active conversation (retains process-wide usage)."""
        with self._lock:
            if self._cancel_event is not None:
                self._cancel_event.set()
            if conversation_id is None or (
                self._conv and self._conv.conversation_id == conversation_id
            ):
                self._conv = None
            return 200, {
                "authorized": False,
                "usage": self._usage_summary_locked(),
                "spending": self._spending_dict_locked(),
            }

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
        if entry is None or not entry.eligible or entry.wall is None:
            return 400, {
                "error_code": "stale_snapshot",
                "error": "Snapshot handle is missing, expired, or ineligible.",
            }
        ok_ref, ordered_ids, refs_list, err_code, err_msg = validate_references(
            entry.snapshot, attached_object_ids=attached_object_ids or []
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
            prior_qs = list(conv.questions) if conv else []
        settings = prof["settings"] if prof else self._env_seed_defaults()
        hist_exchanges, projection = project_history(prior_qs, settings)
        _, eng_header, att_json = self._build_user_prompt(
            entry.wall, question.strip() or "(draft question)", refs_list
        )
        est = estimate_input_context(
            system_prompt_text=WALL_SYSTEM_PROMPT,
            tool_schemas=TOOL_SCHEMAS,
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
        }

    # ------------------------------------------------------------------
    # Prompt Construction & Snapshot Trace Helper
    # ------------------------------------------------------------------

    def _build_user_prompt(
        self,
        wall: dict[str, Any],
        question: str,
        attached_objects: list[dict[str, Any]],
    ) -> tuple[str, str, str]:
        rev = wall.get("source_revision")
        rev_tag = f"r{rev}" if rev is not None else "baseline"
        eng_header = (
            f"Active wall: {wall['model_name']} "
            f"(sample={wall['sample_key']}, source={rev_tag})."
        )
        attached_json = ""
        header = eng_header
        if len(attached_objects) == 1:
            attached_json = json.dumps(attached_objects[0], allow_nan=False)
            header += "\nUser explicitly attached this object: " + attached_json
        elif len(attached_objects) > 1:
            attached_json = json.dumps(attached_objects, allow_nan=False)
            header += (
                f"\nUser explicitly attached {len(attached_objects)} ordered references: "
                + attached_json
            )
        prompt = f"{header}\n\nEngineer question: {question}"
        return prompt, eng_header, attached_json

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

        ``cancel_event`` (WB-33) lets a caller publish cancellation before dispatch: if it is
        already set at registration the question is recorded as stopped with no provider call.
        """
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
        if not entry.eligible or entry.wall is None:
            return 403, {
                "error_code": "source_not_eligible",
                "error": "Live OpenRouter chat is limited to the two built-in sample walls.",
            }

        ok_ref, ordered_ref_ids, refs_list, ref_code, ref_msg = validate_references(
            entry.snapshot,
            attached_object_id=attached_object_id,
            attached_object_ids=attached_object_ids,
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
            prior_qs = list(conv.questions)
            history_copy, history_projection = project_history(prior_qs, settings)

            user_prompt, eng_header, attached_json = self._build_user_prompt(
                entry.wall, q_clean, refs_list
            )
            planned_ctx = estimate_input_context(
                system_prompt_text=WALL_SYSTEM_PROMPT,
                tool_schemas=TOOL_SCHEMAS,
                engineering_header=eng_header,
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
            model_id = str(settings["model"])
            max_output_tokens = int(settings["max_output_tokens"])
            reasoning_effort = settings.get("reasoning_effort")
            max_provider_calls = int(settings["max_provider_calls_per_ask"])
            max_tool_calls = int(settings["max_tool_calls_per_ask"])
            repeat_guard = int(settings["repeated_failure_guard"])
            context_capacity = settings.get("context_capacity_tokens")
            api_key = self._config.api_key or ""

        turn_messages: list[dict[str, Any]] = [{"role": "system", "content": WALL_SYSTEM_PROMPT}]
        for prev_u, prev_a in history_copy:
            turn_messages.append(prev_u)
            turn_messages.append(prev_a)
        turn_messages.append({"role": "user", "content": user_prompt})

        inter_asst_msgs: list[dict[str, Any]] = []
        inter_tool_msgs: list[dict[str, Any]] = []
        turn_prompt_tokens = 0
        turn_completion_tokens = 0
        turn_cost_usd: float | None = 0.0
        turn_elapsed_s = 0.0
        tool_calls_used = 0
        provider_calls_used = 0
        actual_model: str | None = None
        last_identity_status = "unreported"
        last_failure_sig: str | None = None
        consecutive_same_failures = 0

        def _next_calc_id() -> str:
            with self._lock:
                c = self._conv
                if c is None:
                    return f"live-calc-{secrets.token_hex(4)}"
                cid = f"live-calc-{c.next_calc_seq}"
                c.next_calc_seq += 1
                return cid

        def _last_calc_id() -> str | None:
            return qrec.calculations[-1]["id"] if qrec.calculations else None

        def _finalize(
            http_code: int,
            *,
            status_val: str,
            termination_val: str,
            terminal_event_type: str,
            payload_body: dict[str, Any],
            err_msg: str | None = None,
            incomplete_val: bool = False,
            limit_note: str | None = None,
            response_text: str = "",
            is_clarification: bool = False,
            intent_record: dict[str, Any] | None = None,
        ) -> tuple[int, dict[str, Any]]:
            with self._lock:
                qrec.status = status_val
                qrec.termination = termination_val
                qrec.error = err_msg
                qrec.incomplete = incomplete_val
                qrec.limit_notice = limit_note
                qrec.clarification = is_clarification
                qrec.intent = copy.deepcopy(
                    intent_record
                    if intent_record is not None
                    else not_evaluated_intent(termination_val)
                )
                if response_text and status_val in ("answer_ready", "clarification_needed"):
                    qrec.response_text = response_text
                elif response_text and not qrec.response_text:
                    qrec.response_text = response_text
                link_rejections_and_recoveries(qrec.attempts)
                skipped_n = sum(1 for a in qrec.attempts if a.get("status") == "skipped")
                eff_limit_note = limit_note
                if eff_limit_note is None and skipped_n > 0:
                    eff_limit_note = (
                        f"Per-question tool attempt limit ({max_tool_calls}) reached; "
                        f"{skipped_n} additional tool call(s) were skipped without executing."
                    )
                qrec.emit(
                    terminal_event_type,
                    elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                    payload={
                        "status": status_val,
                        "termination": termination_val,
                        "incomplete": incomplete_val,
                        "calculations_count": len(qrec.calculations),
                        "error": err_msg,
                        "limit_notice": eff_limit_note,
                        "intent": qrec.intent["intent"],
                        "intent_basis": qrec.intent["intent_basis"],
                        "next_action": qrec.intent["next_action"],
                        "intent_signal_status": qrec.intent["intent_signal"]["status"],
                        "evidence_generated": bool(qrec.calculations),
                    },
                    is_terminal=True,
                )
                trace = summarize_question_trace(
                    request_id=req_id,
                    question=q_clean,
                    attached_objects=refs_list,
                    wall=entry.wall,
                    status=status_val,
                    termination=termination_val,
                    error_message=err_msg,
                    incomplete=incomplete_val,
                    question_elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                    max_provider_calls=max_provider_calls,
                    max_tool_calls=max_tool_calls,
                    repeated_failure_guard=repeat_guard,
                    invocations=copy.deepcopy(qrec.invocations),
                    attempts=copy.deepcopy(qrec.attempts),
                    limit_notice=eff_limit_note,
                    profile_snapshot=copy.deepcopy(prof_snap),
                    history_projection=copy.deepcopy(history_projection),
                    events=copy.deepcopy(qrec.events),
                )
                trace.update(_intent_view(qrec))
                qrec.latest_trace = trace
                out = dict(payload_body)
                out.update(_intent_view(qrec))
                out["request_id"] = req_id
                out["conversation_id"] = conversation_id
                out["requested_model"] = model_id
                out["provider_reported_model"] = actual_model
                out["model_identity_status"] = last_identity_status
                out["activity"] = copy.deepcopy(qrec.activity)
                out["trace"] = trace
                out["usage_totals"] = self._usage_summary_locked()
                out["spending"] = self._spending_dict_locked()
                qrec.terminal_status_code = http_code
                qrec.terminal_response = copy.deepcopy(out)
                return http_code, out

        def _finalize_empty_reply() -> tuple[int, dict[str, Any]]:
            """WB-27: no visible reply text after control metadata; record as incomplete."""
            diag = (
                "The model finished without any visible reply text (empty, whitespace or only "
                "a control marker). No answer or clarification was recorded and nothing from "
                "this reply is reused as conversation history."
            )
            has_calc = bool(qrec.calculations)
            status_val = "partial" if has_calc else "error"
            return _finalize(
                200 if has_calc else 502,
                status_val=status_val,
                termination_val="empty_reply",
                terminal_event_type="question_partial" if has_calc else "question_failed",
                err_msg=diag,
                incomplete_val=True,
                payload_body={
                    "ok": False,
                    "status": status_val,
                    "termination": "empty_reply",
                    "error_code": "empty_reply",
                    "error": diag,
                    "calculations": copy.deepcopy(qrec.calculations),
                    "has_new_calculation": has_calc,
                    "active_calculation_id": _last_calc_id(),
                    "model": actual_model,
                },
            )

        try:
            while provider_calls_used < max_provider_calls:
                if cancel_ev.is_set():
                    return _finalize(
                        200,
                        status_val="stopped",
                        termination_val="stopped",
                        terminal_event_type="question_stopped",
                        incomplete_val=True,
                        payload_body={
                            "ok": False,
                            "status": "stopped",
                            "termination": "stopped",
                            "text": "Stopped before completing the request.",
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                        },
                    )

                provider_calls_used += 1
                inv_idx = provider_calls_used
                sent_inter_asst = list(inter_asst_msgs)
                sent_inter_tool = list(inter_tool_msgs)
                inv_started_utc = utc_now_iso()
                # WB-33: admission and cancellation are decided under one lock, so a Stop
                # acknowledged before this point prevents the call; an admitted call settles.
                with self._lock:
                    admitted = not cancel_ev.is_set()
                    if admitted:
                        self._in_provider_call = True
                if not admitted:
                    provider_calls_used -= 1
                    continue
                with self._lock:
                    self._in_provider_call = True
                    qrec.emit(
                        "provider_started",
                        elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                        invocation_index=inv_idx,
                        payload={
                            "gateway": "openrouter",
                            "requested_model": model_id,
                            "max_output_tokens": max_output_tokens,
                            "reasoning_effort": reasoning_effort,
                            "message_count": len(turn_messages),
                        },
                    )

                t_call0 = time.monotonic()
                try:
                    turn = chat_completion(
                        api_key,
                        model_id,
                        turn_messages,
                        TOOL_SCHEMAS,
                        max_tokens=max_output_tokens,
                        reasoning_effort=reasoning_effort,
                        timeout_s=self._timeout_s,
                        transport=self._transport,
                    )
                except OpenRouterError as exc:
                    err_ms = round((time.monotonic() - t_call0) * 1000.0, 1)
                    err_ctx = estimate_input_context(
                        system_prompt_text=WALL_SYSTEM_PROMPT,
                        tool_schemas=TOOL_SCHEMAS,
                        engineering_header=eng_header,
                        attached_objects=refs_list,
                        attached_json=attached_json,
                        history_exchanges=history_copy,
                        current_question=q_clean,
                        intermediate_assistant_messages=sent_inter_asst,
                        intermediate_tool_messages=sent_inter_tool,
                        reported_prompt_tokens=None,
                        api_key=api_key,
                        history_projection=history_projection,
                        context_capacity_tokens=context_capacity,
                        output_reserve_tokens=max_output_tokens,
                    )
                    err_msg = redact_text(str(exc), api_key=api_key)
                    with self._lock:
                        self._in_provider_call = False
                        led = self._active_ledger_locked()
                        if exc.uncertain_charge and not qrec.stop_requested:
                            self._unknown_charge_advisory = True
                            self._unknown_charge_reason = err_msg
                        if qrec.stop_requested and led.unobserved_in_flight_calls > 0:
                            # Error occurred after stop; leave unobserved if uncertain_charge
                            if not exc.uncertain_charge:
                                led.unobserved_in_flight_calls -= 1
                        inv_fail = {
                            "kind": "provider",
                            "invocation_index": inv_idx,
                            **self._executor_fields(),
                            "gateway": "openrouter",
                            "requested_model": model_id,
                            "provider_reported_model": None,
                            "actual_model": None,
                            "model": None,
                            "model_identity_status": "unreported",
                            "model_metadata_malformed": False,
                            "upstream_provider": None,
                            "response_id": None,
                            "instruction_id": _INSTRUCTION_ID,
                            "catalog_id": self._tool_catalog["catalog_id"],
                            "profile_ref": f"{prof_snap['profile_id']}:v{prof_snap['revision']}",
                            "started_at_utc": inv_started_utc,
                            "finished_at_utc": utc_now_iso(),
                            "description": f"Provider call failed ({exc.code})",
                            "finish_reason": "error",
                            "outcome": exc.code,
                            "error": err_msg,
                            "error_class": exc.code,
                            "elapsed_ms": err_ms,
                            "prompt_tokens": None,
                            "completion_tokens": None,
                            "reasoning_tokens": None,
                            "non_reasoning_completion_tokens": None,
                            "max_output_tokens": max_output_tokens,
                            "output_utilization_pct": None,
                            "cost_usd": None,
                            "model_mismatch": False,
                            "input_context": err_ctx,
                        }
                        qrec.invocations.append(inv_fail)
                        qrec.context_records.append(
                            {"invocation_index": inv_idx, **err_ctx}
                        )
                        qrec.activity.append(inv_fail)
                        qrec.emit(
                            "provider_failed",
                            elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                            invocation_index=inv_idx,
                            payload={
                                "error_code": exc.code,
                                "error": err_msg,
                                "elapsed_ms": err_ms,
                                "uncertain_charge": exc.uncertain_charge,
                            },
                        )

                    if cancel_ev.is_set():
                        return _finalize(
                            200,
                            status_val="stopped",
                            termination_val="stopped",
                            terminal_event_type="question_stopped",
                            err_msg=err_msg,
                            incomplete_val=True,
                            payload_body={
                                "ok": False,
                                "status": "stopped",
                                "termination": "stopped",
                                "text": "Stopped while waiting for provider response.",
                                "calculations": copy.deepcopy(qrec.calculations),
                                "has_new_calculation": bool(qrec.calculations),
                                "active_calculation_id": _last_calc_id(),
                                "model": actual_model,
                            },
                        )

                    http_code = (
                        429
                        if exc.code == "provider_rate_limited"
                        else (400 if exc.code == "context_overflow" else 502)
                    )
                    return _finalize(
                        http_code,
                        status_val="partial" if qrec.calculations else "error",
                        termination_val=exc.code,
                        terminal_event_type="question_failed",
                        err_msg=err_msg,
                        incomplete_val=True,
                        payload_body={
                            "ok": False,
                            "status": "partial" if qrec.calculations else "error",
                            "termination": exc.code,
                            "error_code": exc.code,
                            "error": err_msg,
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                        },
                    )
                finally:
                    with self._lock:
                        self._in_provider_call = False

                actual_model = turn.model
                last_identity_status = classify_model_identity(model_id, actual_model)
                turn_elapsed_s += turn.elapsed_s
                pt_raw = turn.usage.get("prompt_tokens")
                ct_raw = turn.usage.get("completion_tokens")
                rt_raw = turn.usage.get("reasoning_tokens")
                nrt_raw = turn.usage.get("non_reasoning_completion_tokens")
                util_pct = turn.usage.get("output_utilization_pct")
                pt = int(pt_raw) if isinstance(pt_raw, int) else None
                ct = int(ct_raw) if isinstance(ct_raw, int) else None
                rt = int(rt_raw) if isinstance(rt_raw, int) else None
                nrt = int(nrt_raw) if isinstance(nrt_raw, int) else None
                if pt is not None:
                    turn_prompt_tokens += pt
                if ct is not None:
                    turn_completion_tokens += ct

                with self._lock:
                    led = self._active_ledger_locked()
                    was_stopped_in_flight = qrec.stop_requested or cancel_ev.is_set()
                    if was_stopped_in_flight and led.unobserved_in_flight_calls > 0:
                        led.unobserved_in_flight_calls -= 1
                    led.record_call(
                        prompt_tokens=pt,
                        completion_tokens=ct,
                        reasoning_tokens=rt,
                        cost_usd=turn.cost_usd,
                    )
                    if turn.cost_usd is None:
                        turn_cost_usd = None
                        self._unknown_charge_advisory = True
                        self._unknown_charge_reason = (
                            "OpenRouter response omitted usage.cost (advisory notice; "
                            "does not block further requests)."
                        )
                    elif turn_cost_usd is not None:
                        turn_cost_usd += turn.cost_usd

                finish_reason = (turn.finish_reason or "").strip().lower()
                call_input_ctx = estimate_input_context(
                    system_prompt_text=WALL_SYSTEM_PROMPT,
                    tool_schemas=TOOL_SCHEMAS,
                    engineering_header=eng_header,
                    attached_objects=refs_list,
                    attached_json=attached_json,
                    history_exchanges=history_copy,
                    current_question=q_clean,
                    intermediate_assistant_messages=sent_inter_asst,
                    intermediate_tool_messages=sent_inter_tool,
                    reported_prompt_tokens=pt,
                    api_key=api_key,
                    history_projection=history_projection,
                    context_capacity_tokens=context_capacity,
                    output_reserve_tokens=max_output_tokens,
                )
                model_mismatch = last_identity_status == "mismatch"
                params_sent = {
                    "model": model_id,
                    "max_tokens": max_output_tokens,
                    "temperature": 0.2,
                    "tool_choice": "auto",
                    "stream": False,
                }
                params_omitted: list[str] = []
                if reasoning_effort is not None:
                    params_sent["reasoning"] = {"effort": reasoning_effort}
                else:
                    params_omitted.append("reasoning")

                inv_entry = {
                    "kind": "provider",
                    "invocation_index": inv_idx,
                    **self._executor_fields(),
                    "gateway": "openrouter",
                    "requested_model": model_id,
                    "provider_reported_model": actual_model,
                    "actual_model": actual_model,
                    "model": actual_model,
                    "model_identity_status": last_identity_status,
                    "model_metadata_malformed": bool(turn.model_metadata_malformed),
                    "upstream_provider": turn.provider_name,
                    "response_id": turn.response_id,
                    "instruction_id": _INSTRUCTION_ID,
                    "catalog_id": self._tool_catalog["catalog_id"],
                    "profile_ref": f"{prof_snap['profile_id']}:v{prof_snap['revision']}",
                    "parameters_sent": params_sent,
                    "parameters_omitted": params_omitted,
                    "started_at_utc": inv_started_utc,
                    "finished_at_utc": utc_now_iso(),
                    "description": (
                        f"Requested {len(turn.tool_calls)} tool call(s)"
                        if turn.tool_calls
                        else "Generated response"
                    ),
                    "finish_reason": finish_reason or "unknown",
                    "outcome": finish_reason or "unknown",
                    "elapsed_ms": round(turn.elapsed_s * 1000.0, 1),
                    "prompt_tokens": pt,
                    "completion_tokens": ct,
                    "reasoning_tokens": rt,
                    "non_reasoning_completion_tokens": nrt,
                    "max_output_tokens": max_output_tokens,
                    "output_utilization_pct": util_pct,
                    "cost_usd": turn.cost_usd,
                    "model_mismatch": model_mismatch,
                    "input_context": call_input_ctx,
                }
                with self._lock:
                    qrec.invocations.append(inv_entry)
                    qrec.context_records.append(
                        {"invocation_index": inv_idx, **call_input_ctx}
                    )
                    qrec.activity.append(inv_entry)
                    qrec.emit(
                        "provider_completed",
                        elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                        invocation_index=inv_idx,
                        payload={
                            "requested_model": model_id,
                            "provider_reported_model": actual_model,
                            "actual_model": actual_model,
                            "model_identity_status": last_identity_status,
                            "model_metadata_malformed": bool(turn.model_metadata_malformed),
                            "upstream_provider": turn.provider_name,
                            "finish_reason": finish_reason or "unknown",
                            "prompt_tokens": pt,
                            "completion_tokens": ct,
                            "reasoning_tokens": rt,
                            "non_reasoning_completion_tokens": nrt,
                            "cost_usd": turn.cost_usd,
                            "elapsed_ms": inv_entry["elapsed_ms"],
                            "tool_call_count": len(turn.tool_calls),
                            "model_mismatch": model_mismatch,
                        },
                    )

                # If Stop fired while this provider call was in flight: record accounting
                # adjustment separately and NEVER resurrect assistant text or dispatch tools (C06)
                if cancel_ev.is_set() or qrec.stop_requested:
                    adj = {
                        "ts_utc": utc_now_iso(),
                        "invocation_index": inv_idx,
                        "note": "In-flight provider call settled after Stop; response discarded.",
                        "prompt_tokens": pt,
                        "completion_tokens": ct,
                        "reasoning_tokens": rt,
                        "cost_usd": turn.cost_usd,
                    }
                    with self._lock:
                        qrec.accounting_adjustments.append(adj)
                        qrec.emit(
                            "accounting_adjustment",
                            elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                            invocation_index=inv_idx,
                            payload=adj,
                        )
                    return _finalize(
                        200,
                        status_val="stopped",
                        termination_val="stopped_late_settlement",
                        terminal_event_type="question_stopped",
                        incomplete_val=True,
                        payload_body={
                            "ok": False,
                            "status": "stopped",
                            "termination": "stopped_late_settlement",
                            "text": (
                                "Stopped while waiting for provider response. Late provider "
                                "usage was recorded separately without resuming execution."
                            ),
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                        },
                    )

                # Unexpected provider model substitution check (AD-04, C04)
                if model_mismatch:
                    mm_msg = (
                        f"Unexpected model mismatch: requested {model_id!r}, but provider "
                        f"returned {actual_model!r}. Execution halted without changing your "
                        "selected profile; review the returned model before continuing."
                    )
                    with self._lock:
                        qrec.emit(
                            "provider_failed",
                            elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                            invocation_index=inv_idx,
                            payload={
                                "error_code": "model_mismatch",
                                "requested_model": model_id,
                                "actual_model": actual_model,
                            },
                        )
                    return _finalize(
                        200 if qrec.calculations else 502,
                        status_val="partial" if qrec.calculations else "error",
                        termination_val="model_mismatch",
                        terminal_event_type="question_failed",
                        err_msg=mm_msg,
                        incomplete_val=True,
                        payload_body={
                            "ok": False,
                            "status": "partial" if qrec.calculations else "error",
                            "termination": "model_mismatch",
                            "error_code": "model_mismatch",
                            "error": mm_msg,
                            "text": mm_msg,
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                        },
                    )

                # Explicit termination checks (WB-11 / 2B.1)
                if finish_reason == "error" or turn.choice_error:
                    err_detail = turn.choice_error or "OpenRouter terminated with an error."
                    if qrec.calculations:
                        return _finalize(
                            200,
                            status_val="partial",
                            termination_val="error",
                            terminal_event_type="question_partial",
                            err_msg=err_detail,
                            incomplete_val=True,
                            response_text=turn.text,
                            payload_body={
                                "ok": False,
                                "status": "partial",
                                "termination": "error",
                                "error_code": "provider_finish_error",
                                "error": err_detail,
                                "text": (
                                    turn.text
                                    or "Provider terminated with an error after calculations."
                                ),
                                "calculations": copy.deepcopy(qrec.calculations),
                                "has_new_calculation": True,
                                "active_calculation_id": _last_calc_id(),
                                "model": actual_model,
                            },
                        )
                    return _finalize(
                        502,
                        status_val="error",
                        termination_val="error",
                        terminal_event_type="question_failed",
                        err_msg=err_detail,
                        incomplete_val=True,
                        payload_body={
                            "ok": False,
                            "status": "error",
                            "termination": "error",
                            "error_code": "provider_finish_error",
                            "error": err_detail,
                            "calculations": [],
                            "has_new_calculation": False,
                            "active_calculation_id": None,
                            "model": actual_model,
                        },
                    )

                if finish_reason in ("content_filter", "refusal"):
                    ref_msg = (
                        turn.text
                        or "The model or provider declined or filtered this response."
                    )
                    return _finalize(
                        200,
                        status_val="refusal",
                        termination_val=finish_reason,
                        terminal_event_type="question_refused",
                        err_msg=ref_msg,
                        incomplete_val=True,
                        response_text=ref_msg,
                        payload_body={
                            "ok": False,
                            "status": "refusal",
                            "termination": finish_reason,
                            "error_code": "provider_refusal",
                            "error": ref_msg,
                            "text": ref_msg,
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                        },
                    )

                if finish_reason == "length":
                    trunc_notice = _build_truncation_notice(
                        max_output_tokens=max_output_tokens,
                        completion_tokens=ct,
                        utilization_pct=util_pct,
                        reasoning_tokens=rt,
                        non_reasoning_tokens=nrt,
                        reasoning_effort=reasoning_effort,
                    )
                    return _finalize(
                        200,
                        status_val="partial",
                        termination_val="length",
                        terminal_event_type="question_partial",
                        err_msg=trunc_notice,
                        incomplete_val=True,
                        response_text=turn.text,
                        payload_body={
                            "ok": True,
                            "status": "partial",
                            "termination": "length",
                            "truncated": True,
                            "truncation_notice": trunc_notice,
                            "truncation": {
                                "max_output_tokens": max_output_tokens,
                                "completion_tokens": ct,
                                "output_utilization_pct": util_pct,
                                "reasoning_tokens": rt,
                                "non_reasoning_completion_tokens": nrt,
                                "reasoning_effort": reasoning_effort,
                            },
                            "text": (
                                turn.text
                                or "The model reached its output token limit before writing text."
                            ),
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                            "usage": {
                                "prompt_tokens": turn_prompt_tokens,
                                "completion_tokens": turn_completion_tokens,
                                "reasoning_tokens": rt,
                                "non_reasoning_completion_tokens": nrt,
                                "max_output_tokens": max_output_tokens,
                                "output_utilization_pct": util_pct,
                                "cost_usd": turn_cost_usd,
                                "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                            },
                        },
                    )

                # Normal text completion (no tool calls). Execution facts (status/termination),
                # conversational intent and its basis, and evidence are recorded separately
                # (WB-25). A calculation earlier in the turn never suppresses a clarification.
                if not turn.tool_calls:
                    # WB-27: separate control metadata first. A reply with no visible text
                    # (marker-only, whitespace or none) is an incomplete outcome, never an
                    # answer or clarification, and never enters later history.
                    visible_body, _signal = parse_intent_signal(turn.text or "")
                    if not visible_body.strip():
                        return _finalize_empty_reply()
                    reply_text, intent_rec = classify_completed_reply(turn.text or "")
                    is_clarify = intent_rec["intent"] == "clarification"
                    status_val = "clarification_needed" if is_clarify else "answer_ready"
                    return _finalize(
                        200,
                        status_val=status_val,
                        termination_val=finish_reason or "stop",
                        terminal_event_type="question_completed",
                        incomplete_val=False,
                        response_text=reply_text,
                        is_clarification=is_clarify,
                        intent_record=intent_rec,
                        payload_body={
                            "ok": True,
                            "status": status_val,
                            "termination": finish_reason or "stop",
                            "truncated": False,
                            "text": reply_text,
                            "calculations": copy.deepcopy(qrec.calculations),
                            "has_new_calculation": bool(qrec.calculations),
                            "active_calculation_id": _last_calc_id(),
                            "model": actual_model,
                            "usage": {
                                "prompt_tokens": turn_prompt_tokens,
                                "completion_tokens": turn_completion_tokens,
                                "reasoning_tokens": rt,
                                "non_reasoning_completion_tokens": nrt,
                                "max_output_tokens": max_output_tokens,
                                "output_utilization_pct": util_pct,
                                "cost_usd": turn_cost_usd,
                                "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                            },
                        },
                    )

                # Execute requested read-only tool calls
                turn_messages.append(turn.assistant_message)
                inter_asst_msgs.append(turn.assistant_message)

                for tc in turn.tool_calls:
                    if cancel_ev.is_set():
                        break
                    with self._lock:
                        qrec.emit(
                            "tool_requested",
                            elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                            invocation_index=inv_idx,
                            call_id=tc.call_id,
                            payload={"tool": tc.name},
                        )

                    if tool_calls_used >= max_tool_calls:
                        err_payload = {
                            "error": (
                                f"Per-question tool attempt limit ({max_tool_calls}) reached; "
                                "this call was skipped. Summarize using already returned results."
                            )
                        }
                        skipped_attempt = build_sanitized_tool_attempt(
                            attempt_index=len(qrec.attempts) + 1,
                            invocation_index=inv_idx,
                            call_id=tc.call_id,
                            tool_name=tc.name,
                            raw_arguments=tc.arguments if tc.parse_error is None else None,
                            parse_error=tc.parse_error,
                            status="skipped",
                            ok=False,
                            elapsed_ms=0.0,
                            target_desc="",
                            summary="Skipped (per-question tool attempt limit reached)",
                            tool_result=err_payload,
                            calculation_id=None,
                            api_key=api_key,
                        )
                        with self._lock:
                            qrec.attempts.append(skipped_attempt)
                            qrec.limit_notice = (
                                f"Reached the per-question tool attempt limit "
                                f"({tool_calls_used} of {max_tool_calls} tool attempts used); "
                                "additional requested calls were skipped."
                            )
                            qrec.emit(
                                "tool_rejected",
                                elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                                invocation_index=inv_idx,
                                attempt_index=skipped_attempt["attempt_index"],
                                call_id=tc.call_id,
                                payload={
                                    "tool": tc.name,
                                    "status": "skipped",
                                    "reason": "max_tool_calls_reached",
                                },
                            )
                        tool_wire_msg = {
                            "role": "tool",
                            "tool_call_id": tc.call_id,
                            "content": json.dumps(err_payload),
                        }
                        turn_messages.append(tool_wire_msg)
                        inter_tool_msgs.append(tool_wire_msg)
                        continue

                    tool_calls_used += 1
                    att_idx = len(qrec.attempts) + 1
                    t_tool0 = time.perf_counter()
                    if tc.parse_error:
                        ok = False
                        tool_result: dict[str, Any] = {"error": tc.parse_error}
                        ev = None
                        summary = "Invalid JSON tool arguments"
                    elif tc.name not in ALLOWED_TOOLS:
                        ok = False
                        tool_result = {
                            "error": f"Tool {tc.name!r} is not allowed in read-only mode."
                        }
                        ev = None
                        summary = f"Blocked unknown tool {tc.name}"
                        with self._lock:
                            if self._conv is not None:
                                self._conv.denied_actions.append({
                                    "ts_utc": utc_now_iso(),
                                    "request_id": req_id,
                                    "tool": tc.name,
                                    "reason": "tool_not_in_read_only_allowlist",
                                })
                    else:
                        with self._lock:
                            qrec.emit(
                                "tool_started",
                                elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                                invocation_index=inv_idx,
                                attempt_index=att_idx,
                                call_id=tc.call_id,
                                payload={"tool": tc.name},
                            )
                        ok, tool_result, ev, summary = run_read_only_tool(
                            entry.snapshot,
                            entry.wall,
                            tc.name,
                            tc.arguments,
                            calc_id_factory=_next_calc_id,
                        )
                    t_tool_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)

                    target_desc = ""
                    if isinstance(tc.arguments, dict):
                        if tc.name == "inspect_wall":
                            target_desc = str(tc.arguments.get("object_id") or "wall summary")
                        elif tc.name == "compare_joint":
                            h_arg = tc.arguments.get("h_W_m2K")
                            target_desc = (
                                f"h = {h_arg} W/(m²·K)" if h_arg is not None else "source baseline"
                            )
                    calc_id = ev["id"] if (ok and ev is not None) else None
                    att_record = build_sanitized_tool_attempt(
                        attempt_index=att_idx,
                        invocation_index=inv_idx,
                        call_id=tc.call_id,
                        tool_name=tc.name,
                        raw_arguments=tc.arguments if tc.parse_error is None else None,
                        parse_error=tc.parse_error,
                        status="ok" if ok else "rejected",
                        ok=ok,
                        elapsed_ms=t_tool_ms,
                        target_desc=target_desc,
                        summary=summary,
                        tool_result=tool_result,
                        calculation_id=calc_id,
                        api_key=api_key,
                    )
                    with self._lock:
                        qrec.attempts.append(att_record)
                        qrec.activity.append({
                            "kind": "tool",
                            "invocation_index": inv_idx,
                            "attempt_index": att_idx,
                            "tool": tc.name,
                            "description": summary,
                            "target": target_desc,
                            "ok": ok,
                            "outcome": "ok" if ok else "rejected",
                            "elapsed_ms": t_tool_ms,
                            "calculation_id": calc_id,
                        })
                        if ok:
                            qrec.emit(
                                "tool_validated",
                                elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                                invocation_index=inv_idx,
                                attempt_index=att_idx,
                                call_id=tc.call_id,
                                payload={
                                    "tool": tc.name,
                                    "submitted_args": att_record["submitted_args"],
                                },
                            )
                            qrec.emit(
                                "tool_completed",
                                elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                                invocation_index=inv_idx,
                                attempt_index=att_idx,
                                call_id=tc.call_id,
                                calculation_id=calc_id,
                                payload={
                                    "tool": tc.name,
                                    "summary": summary,
                                    "elapsed_ms": t_tool_ms,
                                    "result_lines": att_record["result_lines"],
                                },
                            )
                            if ev is not None:
                                ev_copy = copy.deepcopy(ev)
                                ev_copy["sourceQuestionId"] = req_id
                                ev_copy["sourceQuestionOrder"] = qrec.order
                                ev_copy["sourceAttemptIndex"] = att_idx
                                qrec.calculations.append(ev_copy)
                                if self._conv is not None:
                                    self._conv.evidence_by_id[ev_copy["id"]] = ev_copy
                                qrec.emit(
                                    "evidence_recorded",
                                    elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                                    invocation_index=inv_idx,
                                    attempt_index=att_idx,
                                    call_id=tc.call_id,
                                    calculation_id=ev_copy["id"],
                                    payload={
                                        "executed_case": ev_copy.get("executedCase"),
                                        "Q_W": ev_copy["primary"]["Q_W"],
                                        "dT_joint_K": ev_copy["primary"]["dT_joint_K"],
                                        "R_total_K_W": ev_copy["primary"]["R_total_K_W"],
                                    },
                                )
                        else:
                            qrec.emit(
                                "tool_rejected",
                                elapsed_ms=(time.monotonic() - t_ask0) * 1000.0,
                                invocation_index=inv_idx,
                                attempt_index=att_idx,
                                call_id=tc.call_id,
                                payload={
                                    "tool": tc.name,
                                    "error": redact_text(
                                        str(tool_result.get("error") or summary),
                                        api_key=api_key,
                                    ),
                                    "unknown_keys": att_record["unknown_keys"],
                                    "elapsed_ms": t_tool_ms,
                                },
                            )

                    tool_wire_msg = {
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": json.dumps(tool_result, allow_nan=False),
                    }
                    turn_messages.append(tool_wire_msg)
                    inter_tool_msgs.append(tool_wire_msg)

                    # Repeated-identical-failure guard (C11)
                    if ok:
                        last_failure_sig = None
                        consecutive_same_failures = 0
                    else:
                        fail_sig = canonical({
                            "tool": tc.name,
                            "args": att_record["submitted_args"],
                            "unknown": att_record["unknown_keys"],
                            "err": str(tool_result.get("error") or ""),
                        })
                        if fail_sig == last_failure_sig:
                            consecutive_same_failures += 1
                        else:
                            last_failure_sig = fail_sig
                            consecutive_same_failures = 1
                        if consecutive_same_failures >= repeat_guard:
                            guard_note = (
                                f"Stopped by repeated-identical-failure guard after "
                                f"{consecutive_same_failures} identical failures on {tc.name!r}. "
                                "Completed calculations were preserved; adjust your question or "
                                "profile settings before retrying."
                            )
                            return _finalize(
                                200,
                                status_val="partial" if qrec.calculations else "error",
                                termination_val="repeated_failure_guard",
                                terminal_event_type=(
                                    "question_partial" if qrec.calculations else "question_failed"
                                ),
                                err_msg=guard_note,
                                incomplete_val=True,
                                limit_note=guard_note,
                                payload_body={
                                    "ok": bool(qrec.calculations),
                                    "status": "partial" if qrec.calculations else "error",
                                    "termination": "repeated_failure_guard",
                                    "error_code": "repeated_failure_guard",
                                    "error": guard_note,
                                    "limit_notice": guard_note,
                                    "text": guard_note,
                                    "calculations": copy.deepcopy(qrec.calculations),
                                    "has_new_calculation": bool(qrec.calculations),
                                    "active_calculation_id": _last_calc_id(),
                                    "model": actual_model,
                                },
                            )

            # Exhausted max_provider_calls without final text
            limit_note = (
                f"Stopped at the per-question model-call limit "
                f"({provider_calls_used} of {max_provider_calls} model calls used). "
                "Completed calculations were preserved. Ask a follow-up or adjust the active "
                "profile's model-call limit in Agent Inspector."
            )
            if qrec.calculations:
                return _finalize(
                    200,
                    status_val="partial",
                    termination_val="max_turns_reached",
                    terminal_event_type="question_partial",
                    incomplete_val=True,
                    limit_note=limit_note,
                    payload_body={
                        "ok": True,
                        "status": "partial",
                        "termination": "max_turns_reached",
                        "limit_notice": limit_note,
                        "text": f"Partial result: {limit_note}",
                        "calculations": copy.deepcopy(qrec.calculations),
                        "has_new_calculation": True,
                        "active_calculation_id": _last_calc_id(),
                        "model": actual_model,
                        "usage": {
                            "prompt_tokens": turn_prompt_tokens,
                            "completion_tokens": turn_completion_tokens,
                            "cost_usd": turn_cost_usd,
                            "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                        },
                    },
                )
            return _finalize(
                200,
                status_val="error",
                termination_val="max_turns_reached",
                terminal_event_type="question_failed",
                err_msg=limit_note,
                incomplete_val=True,
                limit_note=limit_note,
                payload_body={
                    "ok": False,
                    "status": "error",
                    "termination": "max_turns_reached",
                    "error_code": "max_turns_reached",
                    "error": limit_note,
                    "limit_notice": limit_note,
                    "calculations": [],
                    "has_new_calculation": False,
                    "active_calculation_id": None,
                    "model": actual_model,
                },
            )
        finally:
            with self._lock:
                if self._busy_request_id == req_id:
                    self._busy_request_id = None
                    self._cancel_event = None
                    self._in_provider_call = False
                    self._active_qrec = None
            self._shared.gate.release(self._dispatch_label)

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

            used_profiles = list(copy.deepcopy(conv.used_profiles).values())
            transitions = copy.deepcopy(conv.transitions)
            source_snap = copy.deepcopy(conv.source_snapshot)
            consent_utc = conv.consent_at_utc
            conv_id = conv.conversation_id
            denied = copy.deepcopy(conv.denied_actions)
            interventions = copy.deepcopy(conv.interventions)

            questions_out: list[dict[str, Any]] = []
            evidence_out: list[dict[str, Any]] = []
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
                })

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
                "powers": ["read_only"],
                "tool_allowlist": sorted(ALLOWED_TOOLS),
                "consent_scope": {
                    "sample_key": conv.sample_key,
                    "gateway": "openrouter",
                    "model": conv.model,
                    "read_only": True,
                },
                "consent_timestamp_utc": consent_utc,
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

        doc = build_investigation_export(
            export_id=new_id("exp"),
            conversation_id=conv_id,
            mode="offline_fixture" if self._config.is_fixture else "live_openrouter",
            is_simulated=self._config.is_fixture,
            source_snapshot=source_snap,
            used_profiles=used_profiles,
            transitions=transitions,
            questions_data=questions_out,
            evidence_records=evidence_out,
            usage_data=usage_data,
            authority_data=authority_data,
            system_prompt_text=WALL_SYSTEM_PROMPT,
            display_temp_unit=unit_clean,
            api_key=self._config.api_key,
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
