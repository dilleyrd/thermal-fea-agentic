"""Server-side read-only Live OpenRouter session controller for Workbench 2B.

Responsibilities:
  - Bounded opaque snapshot handle cache (no geometry rebuild inside chat turns).
  - Server-held consent, conversation state, and process-wide spending ledger.
  - Synchronous bounded ask loop (max 3 provider calls, max 4 tool calls, Stop flag).
  - Isolated offline browser fixture transport (``--live-fixture``) for testing the
    full browser -> HTTP -> adapter -> read-only tools -> evidence path with zero
    remote network calls.
"""

from __future__ import annotations

import json
import math
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from .openrouter_adapter import (
    DEFAULT_TIMEOUT_S,
    OPENROUTER_API_BASE,
    HttpTransport,
    OpenRouterConfig,
    OpenRouterError,
    chat_completion,
    check_key_limits,
    stdlib_https_transport,
)
from .workbench_analytical import (
    TOOL_SCHEMAS,
    extract_wall_model,
    is_live_eligible_snapshot,
    run_read_only_tool,
    summarize_attached_object,
)

MAX_PROVIDER_CALLS_PER_ASK = 3
MAX_TOOL_CALLS_PER_ASK = 4
MAX_HISTORY_EXCHANGES = 6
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
"""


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
    ) -> None:
        self._max_entries = max_entries
        self._ttl_s = ttl_s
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
        now_ts = time.monotonic()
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
        now_ts = time.monotonic()
        with self._lock:
            self._prune_locked(now_ts)
            entry = self._entries.get(handle)
            if entry is None:
                return None
            self._entries.move_to_end(handle)
            return entry


@dataclass
class _Conversation:
    conversation_id: str
    snapshot_handle: str
    sample_key: str
    model: str
    created_at: float
    # Complete exchanges: list of (user_msg_dict, assistant_msg_dict)
    exchanges: list[tuple[dict[str, Any], dict[str, Any]]] = field(default_factory=list)
    next_calc_seq: int = 1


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
        f" or lower THERMALFEA_OPENROUTER_REASONING_EFFORT (currently {reasoning_effort!r})"
        if reasoning_effort
        else " or set a lower THERMALFEA_OPENROUTER_REASONING_EFFORT"
    )
    return (
        f"Response truncated (finish_reason=length): {used_part}{reason_part}. "
        f"Increase THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS{effort_hint} and restart "
        "for longer explanations; completed calculations were preserved and no automatic "
        "retry was attempted."
    )


class LiveWorkbenchController:
    """Server-owned Live OpenRouter state, consent, spending ledger, and ask loop."""

    def __init__(
        self,
        config: OpenRouterConfig,
        snapshot_cache: SnapshotCache,
        *,
        transport: HttpTransport = stdlib_https_transport,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        max_output_tokens: int | None = None,
    ) -> None:
        self._config = config
        self._cache = snapshot_cache
        self._transport = transport
        self._timeout_s = timeout_s
        self._max_output_tokens = (
            int(max_output_tokens)
            if max_output_tokens is not None
            else int(config.max_output_tokens)
        )
        self._lock = threading.Lock()
        self._conv: _Conversation | None = None

        # Process-wide spending ledger (retained across revocations, resets, sample switches)
        self._spent_usd: float = 0.0
        self._unknown_charge: bool = False
        self._unknown_charge_reason: str = ""
        self._provider_calls_total: int = 0
        self._prompt_tokens_total: int = 0
        self._completion_tokens_total: int = 0
        self._reasoning_tokens_total: int | None = None
        self._key_limit_usd: float | None = None
        self._key_remaining_usd: float | None = None

        # In-flight single-request state
        self._busy_request_id: str | None = None
        self._cancel_event: threading.Event | None = None
        self._in_provider_call: bool = False

    def _spending_dict_locked(self) -> dict[str, Any]:
        remaining_local = (
            max(0.0, float(self._config.max_usd) - self._spent_usd)
            if (self._config.max_usd is not None and math.isfinite(self._config.max_usd))
            else None
        )
        return {
            "spent_usd": round(self._spent_usd, 6),
            "max_usd": self._config.max_usd,
            "remaining_local_usd": (
                round(remaining_local, 6) if remaining_local is not None else None
            ),
            "key_limit_usd": self._key_limit_usd,
            "key_remaining_usd": (
                round(self._key_remaining_usd, 6) if self._key_remaining_usd is not None else None
            ),
            "unknown_charge": self._unknown_charge,
            "unknown_charge_reason": self._unknown_charge_reason,
            "provider_calls": self._provider_calls_total,
            "prompt_tokens": self._prompt_tokens_total,
            "completion_tokens": self._completion_tokens_total,
            "reasoning_tokens": self._reasoning_tokens_total,
        }

    def status_payload(self, csrf_token: str) -> dict[str, Any]:
        """Return safe live status & spending summary (NEVER exposes api_key)."""
        with self._lock:
            conv = self._conv
            return {
                "config": self._config.public_summary(),
                "authorized": conv is not None,
                "conversation_id": conv.conversation_id if conv else None,
                "authorized_snapshot_handle": conv.snapshot_handle if conv else None,
                "authorized_sample_key": conv.sample_key if conv else None,
                "authorized_model": conv.model if conv else None,
                "busy": self._busy_request_id is not None,
                "spending": self._spending_dict_locked(),
                "csrf_token": csrf_token,
            }

    def authorize(self, snapshot_handle: str) -> tuple[int, dict[str, Any]]:
        """Verify explicit consent, check key limits, and start a fresh live conversation."""
        if not self._config.configured or not self._config.api_key or not self._config.model:
            return 400, {
                "error_code": "not_configured",
                "error": (
                    "Live OpenRouter mode is not configured: "
                    + "; ".join(self._config.missing_reasons())
                    + "."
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
                "error": "Live OpenRouter chat is limited to the two built-in sample walls.",
            }

        with self._lock:
            if self._busy_request_id is not None:
                return 409, {
                    "error_code": "busy",
                    "error": "Stop or wait for the current request before reauthorizing.",
                }
            if self._unknown_charge:
                return 402, {
                    "error_code": "unknown_charge",
                    "error": (
                        "A previous provider call ended with an unknown charge. Check your "
                        "OpenRouter dashboard and acknowledge reconciliation before continuing."
                    ),
                    "spending": self._spending_dict_locked(),
                }
            if self._config.max_usd is not None and self._spent_usd >= self._config.max_usd:
                return 402, {
                    "error_code": "budget_exhausted",
                    "error": (
                        f"Configured server spending limit (${self._config.max_usd:.2f}) "
                        "has been reached."
                    ),
                    "spending": self._spending_dict_locked(),
                }

        # Network key-limit verification occurs strictly AFTER explicit user consent (B1, B6)
        try:
            key_info = check_key_limits(
                self._config.api_key,
                float(self._config.max_usd or 0.0),
                transport=self._transport,
                timeout_s=self._timeout_s,
            )
        except OpenRouterError as exc:
            bad_key_codes = (
                "unbounded_key",
                "resetting_limit",
                "byok_not_supported",
                "key_cap_exceeds_max",
                "unsupported_key_type",
            )
            err_status = 400 if exc.code in bad_key_codes else 502
            return err_status, {
                "error_code": exc.code,
                "error": str(exc),
            }

        with self._lock:
            self._key_limit_usd = key_info.limit_usd
            self._key_remaining_usd = key_info.limit_remaining_usd
            conv = _Conversation(
                conversation_id=secrets.token_urlsafe(16),
                snapshot_handle=entry.handle,
                sample_key=entry.sample_key,
                model=self._config.model,
                created_at=time.monotonic(),
            )
            self._conv = conv
            return 200, {
                "authorized": True,
                "conversation_id": conv.conversation_id,
                "snapshot_handle": conv.snapshot_handle,
                "sample_key": conv.sample_key,
                "model": conv.model,
                "is_fixture": self._config.is_fixture,
                "spending": self._spending_dict_locked(),
            }

    def revoke(self, conversation_id: str | None = None) -> tuple[int, dict[str, Any]]:
        """Withdraw consent and clear active conversation (retains spending ledger)."""
        with self._lock:
            if self._cancel_event is not None:
                self._cancel_event.set()
            if conversation_id is None or (
                self._conv and self._conv.conversation_id == conversation_id
            ):
                self._conv = None
            return 200, {
                "authorized": False,
                "spending": self._spending_dict_locked(),
            }

    def reconcile_unknown_charge(self) -> tuple[int, dict[str, Any]]:
        """Owner explicitly acknowledges an uncertain/unknown charge to unblock future calls."""
        with self._lock:
            self._unknown_charge = False
            self._unknown_charge_reason = ""
            return 200, {
                "reconciled": True,
                "spending": self._spending_dict_locked(),
            }

    def stop(self, request_id: str | None = None) -> tuple[int, dict[str, Any]]:
        """Signal cancellation for the in-flight request (prevents further calls)."""
        with self._lock:
            active_id = self._busy_request_id
            if active_id is None:
                return 200, {
                    "stopped": False,
                    "message": "No live request is currently in progress.",
                    "spending": self._spending_dict_locked(),
                }
            if request_id and request_id != active_id:
                return 200, {
                    "stopped": False,
                    "message": "Request already finished.",
                    "spending": self._spending_dict_locked(),
                }
            if self._cancel_event is not None:
                self._cancel_event.set()
            if self._in_provider_call:
                self._unknown_charge = True
                self._unknown_charge_reason = (
                    "Stopped while an OpenRouter request was in flight; "
                    "upstream billing may still occur."
                )
            return 200, {
                "stopped": True,
                "request_id": active_id,
                "spending": self._spending_dict_locked(),
            }

    def _build_user_prompt(
        self,
        wall: dict[str, Any],
        snapshot: dict[str, Any],
        question: str,
        attached_object_id: str | None,
    ) -> tuple[str, dict[str, Any] | None]:
        rev = wall.get("source_revision")
        rev_tag = f"r{rev}" if rev is not None else "baseline"
        header = (
            f"Active wall: {wall['model_name']} "
            f"(sample={wall['sample_key']}, source={rev_tag})."
        )
        attached_info: dict[str, Any] | None = None
        if attached_object_id:
            attached_info = summarize_attached_object(snapshot, attached_object_id)
            if attached_info is not None:
                header += (
                    "\nUser explicitly attached this object: "
                    + json.dumps(attached_info, allow_nan=False)
                )
        return f"{header}\n\nEngineer question: {question}", attached_info

    def ask(
        self,
        *,
        conversation_id: str,
        snapshot_handle: str,
        request_id: str,
        question: str,
        attached_object_id: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        """Run one synchronous bounded live ask turn with read-only tools (B4, B6)."""
        if not isinstance(request_id, str) or not request_id.strip():
            return 400, {"error_code": "invalid_request", "error": "request_id is required."}
        if not isinstance(question, str) or not question.strip():
            return 400, {"error_code": "empty_question", "error": "Enter a question first."}
        q_clean = question.strip()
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

        if attached_object_id is not None:
            if not isinstance(attached_object_id, str) or not attached_object_id.strip():
                return 400, {
                    "error_code": "invalid_attachment",
                    "error": "attached_object_id must be a non-empty string when provided.",
                }
            if summarize_attached_object(entry.snapshot, attached_object_id.strip()) is None:
                return 400, {
                    "error_code": "invalid_attachment",
                    "error": "Attached object does not exist in the current snapshot.",
                }
            attached_object_id = attached_object_id.strip()

        cancel_ev = threading.Event()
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
            if self._busy_request_id is not None:
                return 409, {
                    "error_code": "duplicate_in_flight",
                    "error": "Another question is waiting for OpenRouter. Wait or click Stop.",
                }
            if self._unknown_charge:
                return 402, {
                    "error_code": "unknown_charge",
                    "error": (
                        "Further live requests are blocked because an earlier charge is unknown. "
                        "Verify your OpenRouter usage and click Reconcile before sending again."
                    ),
                    "spending": self._spending_dict_locked(),
                }
            if self._config.max_usd is not None and self._spent_usd >= self._config.max_usd:
                return 402, {
                    "error_code": "budget_exhausted",
                    "error": (
                        f"Server spending limit (${self._config.max_usd:.2f}) has been reached."
                    ),
                    "spending": self._spending_dict_locked(),
                }
            if self._key_remaining_usd is not None and self._key_remaining_usd <= 0.0:
                return 402, {
                    "error_code": "key_exhausted",
                    "error": "OpenRouter key spending limit has been reached.",
                    "spending": self._spending_dict_locked(),
                }

            self._busy_request_id = request_id
            self._cancel_event = cancel_ev
            history_copy = list(conv.exchanges)
            model_id = conv.model
            api_key = self._config.api_key or ""

        user_prompt, attached_info = self._build_user_prompt(
            entry.wall, entry.snapshot, q_clean, attached_object_id
        )
        turn_messages: list[dict[str, Any]] = [{"role": "system", "content": WALL_SYSTEM_PROMPT}]
        for prev_u, prev_a in history_copy:
            turn_messages.append(prev_u)
            turn_messages.append(prev_a)
        user_msg = {"role": "user", "content": user_prompt}
        turn_messages.append(user_msg)

        activity: list[dict[str, Any]] = []
        calculations: list[dict[str, Any]] = []
        turn_prompt_tokens = 0
        turn_completion_tokens = 0
        turn_cost_usd: float | None = 0.0
        turn_elapsed_s = 0.0
        tool_calls_used = 0
        provider_calls_used = 0
        actual_model = model_id

        def _next_calc_id() -> str:
            with self._lock:
                c = self._conv
                if c is None:
                    return f"live-calc-{secrets.token_hex(4)}"
                cid = f"live-calc-{c.next_calc_seq}"
                c.next_calc_seq += 1
                return cid

        def _last_calc_id() -> str | None:
            return calculations[-1]["id"] if calculations else None

        try:
            while provider_calls_used < MAX_PROVIDER_CALLS_PER_ASK:
                if cancel_ev.is_set():
                    with self._lock:
                        return 200, {
                            "ok": False,
                            "status": "stopped",
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                            "text": "Stopped before completing the request.",
                            "calculations": calculations,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "model": actual_model,
                            "spending": self._spending_dict_locked(),
                        }

                # Re-check spending allowance before EACH provider call (B6)
                with self._lock:
                    if self._unknown_charge:
                        return 402, {
                            "error_code": "unknown_charge",
                            "error": (
                                "Stopped: an earlier provider call returned an unknown charge."
                            ),
                            "calculations": calculations,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "spending": self._spending_dict_locked(),
                        }
                    if self._config.max_usd is not None and self._spent_usd >= self._config.max_usd:
                        return 402, {
                            "error_code": "budget_exhausted",
                            "error": (
                                f"Server spending limit (${self._config.max_usd:.2f}) reached."
                            ),
                            "calculations": calculations,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "spending": self._spending_dict_locked(),
                        }
                    if self._key_remaining_usd is not None and self._key_remaining_usd <= 0.0:
                        return 402, {
                            "error_code": "key_exhausted",
                            "error": "OpenRouter key spending limit reached.",
                            "calculations": calculations,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "spending": self._spending_dict_locked(),
                        }
                    self._in_provider_call = True

                provider_calls_used += 1
                try:
                    turn = chat_completion(
                        api_key,
                        model_id,
                        turn_messages,
                        TOOL_SCHEMAS,
                        max_tokens=self._max_output_tokens,
                        reasoning_effort=self._config.reasoning_effort,
                        timeout_s=self._timeout_s,
                        transport=self._transport,
                    )
                except OpenRouterError as exc:
                    with self._lock:
                        self._in_provider_call = False
                        self._provider_calls_total += 1
                        if exc.uncertain_charge:
                            self._unknown_charge = True
                            self._unknown_charge_reason = (
                                f"Uncertain charge after {exc.code}: {exc}"
                            )
                        spending = self._spending_dict_locked()
                    return 502 if exc.code != "provider_rate_limited" else 429, {
                        "ok": False,
                        "status": "error",
                        "error_code": exc.code,
                        "error": str(exc),
                        "request_id": request_id,
                        "calculations": calculations,
                        "active_calculation_id": calculations[-1]["id"] if calculations else None,
                        "activity": activity,
                        "spending": spending,
                    }
                finally:
                    with self._lock:
                        self._in_provider_call = False

                actual_model = turn.model or model_id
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
                    self._provider_calls_total += 1
                    if pt is not None:
                        self._prompt_tokens_total += pt
                    if ct is not None:
                        self._completion_tokens_total += ct
                    if rt is not None:
                        self._reasoning_tokens_total = (self._reasoning_tokens_total or 0) + rt
                    if turn.cost_usd is None:
                        turn_cost_usd = None
                        self._unknown_charge = True
                        self._unknown_charge_reason = (
                            "OpenRouter response omitted usage.cost; "
                            "reconcile spending before further calls."
                        )
                    else:
                        self._spent_usd += turn.cost_usd
                        if self._key_remaining_usd is not None:
                            self._key_remaining_usd = max(
                                0.0, self._key_remaining_usd - turn.cost_usd
                            )
                        if turn_cost_usd is not None:
                            turn_cost_usd += turn.cost_usd

                finish_reason = (turn.finish_reason or "").strip().lower()
                activity.append({
                    "kind": "provider",
                    "model": actual_model,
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
                    "max_output_tokens": self._max_output_tokens,
                    "output_utilization_pct": util_pct,
                    "cost_usd": turn.cost_usd,
                })

                # Check cancellation right after provider call returns
                if cancel_ev.is_set():
                    with self._lock:
                        return 200, {
                            "ok": False,
                            "status": "stopped",
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                            "text": "Stopped; late provider reply was discarded.",
                            "calculations": calculations,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "model": actual_model,
                            "usage": {
                                "prompt_tokens": turn_prompt_tokens,
                                "completion_tokens": turn_completion_tokens,
                                "cost_usd": turn_cost_usd,
                                "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                            },
                            "spending": self._spending_dict_locked(),
                        }

                usage_summary = {
                    "prompt_tokens": turn_prompt_tokens,
                    "completion_tokens": turn_completion_tokens,
                    "reasoning_tokens": rt,
                    "non_reasoning_completion_tokens": nrt,
                    "max_output_tokens": self._max_output_tokens,
                    "output_utilization_pct": util_pct,
                    "cost_usd": turn_cost_usd,
                    "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                }

                # WB-11: Explicitly distinguish refusal, provider error, truncation, and success.
                if finish_reason in ("content_filter", "refusal"):
                    with self._lock:
                        return 200, {
                            "ok": False,
                            "status": "refusal",
                            "termination": finish_reason,
                            "error_code": "provider_refusal",
                            "error": "The provider declined or filtered this response.",
                            "text": (
                                "Partial result: ThermalFEA completed the analytical calculation "
                                "before the provider declined to continue."
                                if calculations
                                else ""
                            ),
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                            "calculations": calculations,
                            "has_new_calculation": bool(calculations),
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "model": actual_model,
                            "usage": usage_summary,
                            "spending": self._spending_dict_locked(),
                        }

                if finish_reason == "error" or turn.choice_error:
                    with self._lock:
                        spending = self._spending_dict_locked()
                    if calculations:
                        return 200, {
                            "ok": True,
                            "status": "partial",
                            "termination": "error",
                            "error_code": "provider_finish_error",
                            "error": (
                                "OpenRouter terminated generation with a provider error; "
                                "preserving ThermalFEA's completed calculation."
                            ),
                            "text": (
                                "Partial result: ThermalFEA completed the analytical calculation, "
                                "but OpenRouter terminated generation with a provider error."
                            ),
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                            "attached_name": attached_info["name"] if attached_info else None,
                            "calculations": calculations,
                            "has_new_calculation": True,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "model": actual_model,
                            "usage": usage_summary,
                            "spending": spending,
                        }
                    return 502, {
                        "ok": False,
                        "status": "error",
                        "termination": "error",
                        "error_code": "provider_finish_error",
                        "error": "OpenRouter terminated generation with a provider error.",
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                        "calculations": [],
                        "has_new_calculation": False,
                        "active_calculation_id": None,
                        "activity": activity,
                        "model": actual_model,
                        "usage": usage_summary,
                        "spending": spending,
                    }

                if finish_reason == "length":
                    with self._lock:
                        spending = self._spending_dict_locked()
                    partial_text = turn.text.strip()
                    if not partial_text:
                        partial_text = (
                            "Partial result: ThermalFEA completed the analytical calculation, "
                            "but the model reached its output token limit before summarizing."
                            if calculations
                            else (
                                "Partial result: the model reached its output token limit "
                                "before completing the answer."
                            )
                        )
                    trunc_notice = _build_truncation_notice(
                        max_output_tokens=self._max_output_tokens,
                        completion_tokens=ct,
                        utilization_pct=util_pct,
                        reasoning_tokens=rt,
                        non_reasoning_tokens=nrt,
                        reasoning_effort=self._config.reasoning_effort,
                    )
                    return 200, {
                        "ok": True,
                        "status": "partial",
                        "termination": "length",
                        "truncated": True,
                        "truncation_notice": trunc_notice,
                        "truncation": {
                            "max_output_tokens": self._max_output_tokens,
                            "completion_tokens": ct,
                            "output_utilization_pct": util_pct,
                            "reasoning_tokens": rt,
                            "non_reasoning_completion_tokens": nrt,
                            "reasoning_effort": self._config.reasoning_effort,
                        },
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                        "text": partial_text,
                        "attached_name": attached_info["name"] if attached_info else None,
                        "calculations": calculations,
                        "has_new_calculation": bool(calculations),
                        "active_calculation_id": _last_calc_id(),
                        "activity": activity,
                        "model": actual_model,
                        "usage": usage_summary,
                        "spending": spending,
                    }

                # If no tool calls, finalize the turn!
                if not turn.tool_calls:
                    final_text = turn.text.strip()
                    if finish_reason not in ("", "stop"):
                        with self._lock:
                            spending = self._spending_dict_locked()
                        if final_text or calculations:
                            return 200, {
                                "ok": True,
                                "status": "partial",
                                "termination": finish_reason,
                                "request_id": request_id,
                                "conversation_id": conversation_id,
                                "text": final_text or (
                                    "Partial result: provider ended with unexpected status "
                                    f"({finish_reason})."
                                ),
                                "attached_name": (
                                    attached_info["name"] if attached_info else None
                                ),
                                "calculations": calculations,
                                "has_new_calculation": bool(calculations),
                                "active_calculation_id": _last_calc_id(),
                                "activity": activity,
                                "model": actual_model,
                                "usage": usage_summary,
                                "spending": spending,
                            }
                        return 502, {
                            "ok": False,
                            "status": "error",
                            "termination": finish_reason,
                            "error_code": "unexpected_termination",
                            "error": (
                                f"OpenRouter stopped unexpectedly (finish_reason={finish_reason})."
                            ),
                            "request_id": request_id,
                            "activity": activity,
                            "spending": spending,
                        }

                    if not final_text and calculations:
                        last_ev = calculations[-1]
                        final_text = (
                            "Partial result: ThermalFEA completed the analytical calculation "
                            f"({last_ev['label']}), but the model returned no summary text."
                        )
                        status_word = "partial"
                    elif not final_text:
                        with self._lock:
                            return 502, {
                                "ok": False,
                                "status": "error",
                                "termination": finish_reason or "stop",
                                "error_code": "empty_response",
                                "error": (
                                    "OpenRouter returned an empty response with no tool results."
                                ),
                                "request_id": request_id,
                                "activity": activity,
                                "spending": self._spending_dict_locked(),
                            }
                    else:
                        is_clarify = (not calculations) and ("?" in final_text)
                        status_word = "clarification_needed" if is_clarify else "answer_ready"

                    # Persist one compact complete exchange in server history (text only;
                    # internal reasoning_details are never persisted across turns, WB-12).
                    hist_assistant_text = final_text
                    if calculations:
                        calc_notes = "; ".join(
                            (
                                f"{c['label']}: Q={c['primary']['Q_W']:.2f} W, "
                                f"dT={c['primary']['dT_joint_K']:.2f} K"
                            )
                            for c in calculations
                        )
                        hist_assistant_text = (
                            f"{final_text}\n[Recorded ThermalFEA calculations: {calc_notes}]"
                        )
                    with self._lock:
                        if self._conv and self._conv.conversation_id == conversation_id:
                            self._conv.exchanges.append(
                                (user_msg, {"role": "assistant", "content": hist_assistant_text})
                            )
                            if len(self._conv.exchanges) > MAX_HISTORY_EXCHANGES:
                                self._conv.exchanges = self._conv.exchanges[-MAX_HISTORY_EXCHANGES:]
                        spending = self._spending_dict_locked()

                    return 200, {
                        "ok": True,
                        "status": status_word,
                        "termination": finish_reason or "stop",
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                        "text": final_text,
                        "attached_name": attached_info["name"] if attached_info else None,
                        "calculations": calculations,
                        "has_new_calculation": bool(calculations),
                        "active_calculation_id": _last_calc_id(),
                        "activity": activity,
                        "model": actual_model,
                        "usage": usage_summary,
                        "spending": spending,
                    }

                # Execute model-requested tool calls sequentially (B4)
                turn_messages.append(turn.assistant_message)
                for tc in turn.tool_calls:
                    if cancel_ev.is_set():
                        break
                    if tool_calls_used >= MAX_TOOL_CALLS_PER_ASK:
                        with self._lock:
                            spending = self._spending_dict_locked()
                        return 200, {
                            "ok": bool(calculations),
                            "status": "partial" if calculations else "error",
                            "error_code": "tool_limit_reached",
                            "error": (
                                f"Stopped after reaching the {MAX_TOOL_CALLS_PER_ASK}-tool-call "
                                "limit for one question."
                            ),
                            "text": (
                                "Partial result: reached the per-question tool-call limit."
                                if calculations
                                else ""
                            ),
                            "request_id": request_id,
                            "conversation_id": conversation_id,
                            "calculations": calculations,
                            "active_calculation_id": _last_calc_id(),
                            "activity": activity,
                            "model": actual_model,
                            "usage": {
                                "prompt_tokens": turn_prompt_tokens,
                                "completion_tokens": turn_completion_tokens,
                                "cost_usd": turn_cost_usd,
                                "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                            },
                            "spending": spending,
                        }

                    tool_calls_used += 1
                    t_tool0 = time.perf_counter()
                    if tc.parse_error is not None or tc.arguments is None:
                        ok = False
                        tool_result: dict[str, Any] = {
                            "error": tc.parse_error or "Invalid arguments."
                        }
                        ev = None
                        summary = "Rejected malformed arguments"
                        target_desc = tc.name
                    else:
                        ok, tool_result, ev, summary = run_read_only_tool(
                            entry.snapshot,
                            entry.wall,
                            tc.name,
                            tc.arguments,
                            calc_id_factory=_next_calc_id,
                        )
                        if tc.name == "inspect_wall":
                            target_desc = str(
                                tc.arguments.get("object_id") or entry.wall["model_name"]
                            )
                        else:
                            h_arg = tc.arguments.get("h_W_m2K")
                            target_desc = (
                                f"Joint (h = {h_arg} W/(m²·K))"
                                if h_arg is not None
                                else "Joint (baseline)"
                            )
                    t_tool_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)

                    activity.append({
                        "kind": "tool",
                        "tool": tc.name,
                        "description": summary,
                        "target": target_desc,
                        "ok": ok,
                        "outcome": "ok" if ok else "rejected",
                        "elapsed_ms": t_tool_ms,
                    })
                    if ok and ev is not None:
                        calculations.append(ev)

                    turn_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.call_id,
                        "content": json.dumps(tool_result, allow_nan=False),
                    })

            # Exhausted MAX_PROVIDER_CALLS_PER_ASK without final text
            with self._lock:
                spending = self._spending_dict_locked()
            if calculations:
                return 200, {
                    "ok": True,
                    "status": "partial",
                    "request_id": request_id,
                    "conversation_id": conversation_id,
                    "text": (
                        f"Partial result: reached the {MAX_PROVIDER_CALLS_PER_ASK}-turn "
                        "provider limit after completing ThermalFEA's analytical calculation."
                    ),
                    "calculations": calculations,
                    "active_calculation_id": calculations[-1]["id"],
                    "activity": activity,
                    "model": actual_model,
                    "usage": {
                        "prompt_tokens": turn_prompt_tokens,
                        "completion_tokens": turn_completion_tokens,
                        "cost_usd": turn_cost_usd,
                        "elapsed_ms": round(turn_elapsed_s * 1000.0, 1),
                    },
                    "spending": spending,
                }
            return 200, {
                "ok": False,
                "status": "error",
                "error_code": "max_turns_reached",
                "error": (
                    f"Stopped after {MAX_PROVIDER_CALLS_PER_ASK} provider calls "
                    "without a final answer."
                ),
                "request_id": request_id,
                "activity": activity,
                "spending": spending,
            }
        finally:
            with self._lock:
                if self._busy_request_id == request_id:
                    self._busy_request_id = None
                    self._cancel_event = None
                    self._in_provider_call = False


def make_offline_fixture_config() -> OpenRouterConfig:
    """Create disposable fake credentials for the isolated ``--live-fixture`` test harness."""
    return OpenRouterConfig(
        api_key="or-offline-test-fixture-not-a-real-key",
        model="offline-fixture/thermal-wall-sim",
        max_usd=5.0,
        is_fixture=True,
    )


def make_offline_fixture_transport(*, delay_s: float = 0.0) -> HttpTransport:
    """Create an offline fake OpenRouter HTTP transport for browser & integration testing.

    Never makes outbound network calls and never precomputes ThermalFEA numbers: it emits
    realistic OpenRouter ``tool_calls`` wire JSON, reads the real ``role="tool"`` results
    produced by :mod:`workbench_analytical`, and composes concise explanations from them.
    """
    call_counter = {"n": 0}

    def _json_resp(obj: dict[str, Any], code: int = 200) -> tuple[int, dict[str, str], bytes]:
        return code, {"content-type": "application/json"}, json.dumps(obj).encode("utf-8")

    def _transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, str], bytes]:
        if delay_s > 0.0:
            time.sleep(delay_s)

        if method == "GET" and url == f"{OPENROUTER_API_BASE}/key":
            return _json_resp({
                "data": {
                    "label": "Offline Fixture Key",
                    "limit": 5.0,
                    "limit_remaining": 4.95,
                    "limit_reset": None,
                    "usage": 0.05,
                    "is_free_tier": False,
                    "include_byok_in_limit": False,
                    "byok_usage": 0.0,
                }
            })

        if method != "POST" or url != f"{OPENROUTER_API_BASE}/chat/completions":
            err = {"error": {"message": f"Unexpected fixture URL: {method} {url}"}}
            return _json_resp(err, 404)

        req = json.loads((body or b"{}").decode("utf-8"))
        model = str(req.get("model") or "offline-fixture/thermal-wall-sim")
        messages = req.get("messages") or []
        call_counter["n"] += 1
        cid = call_counter["n"]

        # Find the latest user message and any tool results appended after it
        last_user_idx = max(
            (i for i, m in enumerate(messages) if m.get("role") == "user"),
            default=-1,
        )
        user_content = (
            str(messages[last_user_idx].get("content") or "") if last_user_idx >= 0 else ""
        )
        q_match = re.search(r"Engineer question:\s*(.+)$", user_content, flags=re.S)
        question = (q_match.group(1) if q_match else user_content).strip()
        q_lower = question.lower()

        attached_id_match = re.search(r'"id":\s*"([^"]+)"', user_content)
        attached_id = attached_id_match.group(1) if attached_id_match else None

        tool_results: list[dict[str, Any]] = []
        for m in messages[last_user_idx + 1:]:
            if m.get("role") == "tool":
                try:
                    tool_results.append(json.loads(str(m.get("content") or "{}")))
                except Exception:  # noqa: BLE001
                    tool_results.append({})

        usage = {
            "prompt_tokens": 320 + 60 * len(tool_results),
            "completion_tokens": 55,
            "total_tokens": 375 + 60 * len(tool_results),
            "cost": 0.0004,
        }

        def _reply_text(text: str) -> tuple[int, dict[str, str], bytes]:
            return _json_resp({
                "id": f"gen-fixture-{cid}",
                "model": model,
                "choices": [{
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }],
                "usage": usage,
            })

        def _reply_tools(
            calls: list[tuple[str, dict[str, Any]]],
        ) -> tuple[int, dict[str, str], bytes]:
            wire = [
                {
                    "id": f"call_fix_{cid}_{k + 1}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for k, (name, args) in enumerate(calls)
            ]
            return _json_resp({
                "id": f"gen-fixture-{cid}",
                "model": model,
                "choices": [{
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {"role": "assistant", "content": None, "tool_calls": wire},
                }],
                "usage": usage,
            })

        # 1. Read-only / write / solve request -> direct explanation, zero tool calls
        if re.search(r"\b(apply|modify the model|run the solver|solve|fem|mesh|save)\b", q_lower):
            return _reply_text(
                "This Live OpenRouter workspace is read-only. I cannot apply changes to the "
                "model, approve proposals, or run the finite-element solver; the source wall "
                "remains unchanged. I can still inspect the wall or compute hypothetical 1D "
                "steady conduction estimates."
            )

        # 2. Ambiguous design goal ("Improve the joint") -> text-only clarification
        if "improve" in q_lower and not re.search(r"\d", q_lower):
            return _reply_text(
                "What is your design goal for the joint? Under fixed face temperatures, "
                "reducing heat loss calls for lower conductance (higher joint resistance), "
                "whereas improving thermal contact calls for higher conductance (lower joint "
                "temperature drop). Which goal should we explore?"
            )

        # 3. Follow-up numeric trial ("What about 1,500 instead?", "1,000 to 2,000", "doubling")
        trial_h: float | None = None
        range_match = re.search(
            r"from\s+[\d,]+(?:\.\d+)?\s+to\s+([\d,]+(?:\.\d+)?)", q_lower
        )
        if range_match:
            trial_h = float(range_match.group(1).replace(",", ""))
        else:
            num_match = re.search(r"\b([\d,]+(?:\.\d+)?)\b", q_lower)
            trial_keys = ("instead", "what about", "try", "h", "conductance", "compare")
            if num_match and any(k in q_lower for k in trial_keys):
                trial_h = float(num_match.group(1).replace(",", ""))
            elif "doubl" in q_lower:
                trial_h = 2000.0 if "wall_asymmetric" not in user_content else 1200.0

        if trial_h is not None:
            comp_res = next((r for r in tool_results if "calculation_id" in r), None)
            if comp_res is None:
                if not tool_results:
                    return _reply_tools(
                        [("inspect_wall", {}), ("compare_joint", {"h_W_m2K": trial_h})]
                    )
                return _reply_tools([("compare_joint", {"h_W_m2K": trial_h})])
            base = comp_res.get("baseline") or {}
            hyp = comp_res.get("hypothetical") or base
            pct = float(comp_res.get("heat_rate_change_pct") or 0.0)
            q_dir = "increases" if pct >= 0 else "decreases"
            h_disp = hyp.get("h_W_m2K", trial_h)
            lead = (
                "No — with fixed face temperatures, increasing conductance lowers the joint "
                "resistance and lets more heat pass through the wall."
                if ("reduce heat loss" in q_lower and pct > 0)
                else f"Comparing h = {h_disp:g} W/(m²·K) against the unchanged source baseline:"
            )
            return _reply_text(
                f"{lead} Heat rate {q_dir} by {abs(pct):.1f}% (from {base.get('Q_W', 0):.2f} W to "
                f"{hyp.get('Q_W', 0):.2f} W), while the joint temperature drop changes from "
                f"{base.get('dT_joint_K', 0):.2f} K to {hyp.get('dT_joint_K', 0):.2f} K. "
                "The source model remains unchanged."
            )

        # 4. Heat rate / assumption question (e.g., Asymmetric wall step 6)
        if any(k in q_lower for k in ("how much heat", "heat crosses", "heat rate", "assumption")):
            comp_res = next((r for r in tool_results if "calculation_id" in r), None)
            wall_res = next((r for r in tool_results if r.get("scope") == "wall_summary"), None)
            if comp_res is None or wall_res is None:
                return _reply_tools([("inspect_wall", {}), ("compare_joint", {})])
            base = comp_res.get("baseline") or {}
            uncov = wall_res.get("uncovered_exteriors") or {}
            seg_count = int(uncov.get("segment_count") or 0)
            adiabatic_names = [
                e.get("name") for e in wall_res.get("explicit_adiabatic_edges") or []
            ]
            if seg_count > 0:
                insul = ", ".join(adiabatic_names) or "the bottom edge"
                return _reply_text(
                    f"About {base.get('Q_W', 0):.2f} W crosses this wall with a "
                    f"{base.get('dT_joint_K', 0):.2f} K temperature drop across the joint "
                    f"(total resistance {base.get('R_total_K_W', 0):.3f} K/W). The key assumption "
                    f"is the unassigned top edge ({seg_count} segments): no condition was assigned "
                    f"there, so this 1D steady estimate assumes zero flux, while explicit "
                    f"insulation is assigned only to {insul}."
                )
            return _reply_text(
                f"The baseline 1D steady estimate is {base.get('Q_W', 0):.2f} W across the wall "
                f"with a {base.get('dT_joint_K', 0):.2f} K drop at the joint "
                f"(total resistance {base.get('R_total_K_W', 0):.3f} K/W). Both horizontal edges "
                "have explicit adiabatic conditions."
            )

        # 5. Inspect / "What connects these parts?"
        if not tool_results:
            args = {"object_id": attached_id} if attached_id else {}
            return _reply_tools([("inspect_wall", args)])
        insp = tool_results[-1]
        if insp.get("scope") == "object":
            obj = insp.get("object") or {}
            props = obj.get("properties_SI") or {}
            if obj.get("group") == "Interfaces":
                between = " and ".join(props.get("between") or ["HotSlab", "ColdSlab"])
                return _reply_text(
                    f"{obj.get('name', 'Joint')} connects {between} across a physical area of "
                    f"{props.get('area_m2', 0):.3f} m² with contact conductance "
                    f"h = {props.get('conductance_W_m2K', 0):,.0f} W/(m²·K) "
                    f"(joint resistance {props.get('resistance_K_W', 0):.3f} K/W)."
                )
            obj_name = obj.get("name", "object")
            obj_kind = obj.get("kind", "")
            return _reply_text(
                f"Inspected {obj_name} ({obj_kind}) with SI properties: {json.dumps(props)}."
            )
        joint = insp.get("joint") or {}
        between = " and ".join(joint.get("between") or ["HotSlab", "ColdSlab"])
        h_j = joint.get("conductance_W_m2K", 0)
        return _reply_text(
            f"One thermal contact ({joint.get('name', 'Joint')}) connects {between} across "
            f"{joint.get('area_m2', 0):.3f} m² at h = {h_j:,.0f} W/(m²·K)."
        )

    return _transport
