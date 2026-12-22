"""Server-owned execution records, event stream, context projection, and usage ledgers (2C.0).

Implements the canonical server-side data structures shared by live Agent Inspector polling,
completed Activity views, and ``thermalfea-investigation/1`` exports (AD-05, AD-07, AD-09,
AD-10, AD-12, AD-13).
"""

from __future__ import annotations

import copy
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .workbench_analytical import summarize_attached_object
from .workbench_trace import make_event_envelope, utc_now_iso

MAX_ATTACHED_REFERENCES = 16
MAX_ATTACHED_SUMMARY_BYTES = 8192
TOOL_HEADROOM_TOKENS = 512
HISTORY_POLICY_VERSION = "workbench-history/2"
PRIOR_TOOL_PAYLOAD_EXCLUSION_REASON = "prior_raw_tool_messages_not_replayed"


def history_policy_note(mode: str, recent_n: int | None = None) -> str:
    """Plain-language description of what earlier exchanges contribute (WB-23)."""
    if mode == "current_only":
        return (
            "No earlier exchanges are sent. Tool requests and results from the current "
            "question are sent only while it runs."
        )
    lead = (
        f"The last {recent_n} completed exchanges"
        if mode == "recent" and recent_n
        else "Earlier exchanges"
    )
    return (
        f"{lead} can include assistant replies and calculation summaries. "
        "Original tool requests and results are excluded."
    )


@dataclass
class UsageLedger:
    """Content-free cumulative usage counter (kept separate for real vs. simulated modes)."""

    provider_calls: int = 0
    prompt_tokens: int = 0
    prompt_tokens_calls: int = 0
    completion_tokens: int = 0
    completion_tokens_calls: int = 0
    reasoning_tokens: int | None = None
    reasoning_tokens_calls: int = 0
    reported_usd: float = 0.0
    cost_known_calls: int = 0
    missing_cost_calls: int = 0
    interrupted_questions: int = 0
    unobserved_in_flight_calls: int = 0

    def record_call(
        self,
        *,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        reasoning_tokens: int | None,
        cost_usd: float | None,
    ) -> None:
        self.provider_calls += 1
        if prompt_tokens is not None:
            self.prompt_tokens += int(prompt_tokens)
            self.prompt_tokens_calls += 1
        if completion_tokens is not None:
            self.completion_tokens += int(completion_tokens)
            self.completion_tokens_calls += 1
        if reasoning_tokens is not None:
            self.reasoning_tokens = (self.reasoning_tokens or 0) + int(reasoning_tokens)
            self.reasoning_tokens_calls += 1
        if cost_usd is not None and math.isfinite(cost_usd):
            self.reported_usd += float(cost_usd)
            self.cost_known_calls += 1
        else:
            self.missing_cost_calls += 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_calls": self.provider_calls,
            "prompt_tokens": (
                self.prompt_tokens
                if self.prompt_tokens_calls > 0 or self.provider_calls == 0
                else None
            ),
            "prompt_tokens_calls": self.prompt_tokens_calls,
            "completion_tokens": (
                self.completion_tokens
                if self.completion_tokens_calls > 0 or self.provider_calls == 0
                else None
            ),
            "completion_tokens_calls": self.completion_tokens_calls,
            "reasoning_tokens": self.reasoning_tokens,
            "reasoning_tokens_calls": self.reasoning_tokens_calls,
            "reported_usd": (
                round(self.reported_usd, 6)
                if self.cost_known_calls > 0 or self.provider_calls == 0
                else None
            ),
            "reported_usd_decimal": (
                f"{self.reported_usd:.6f}"
                if self.cost_known_calls > 0 or self.provider_calls == 0
                else None
            ),
            "cost_known_calls": self.cost_known_calls,
            "missing_cost_calls": self.missing_cost_calls,
            "interrupted_questions": self.interrupted_questions,
            "unobserved_in_flight_calls": self.unobserved_in_flight_calls,
            "incomplete_coverage": (
                self.unobserved_in_flight_calls > 0
                or self.missing_cost_calls > 0
                or (self.provider_calls > 0 and self.prompt_tokens_calls < self.provider_calls)
                or (
                    self.provider_calls > 0
                    and self.completion_tokens_calls < self.provider_calls
                )
            ),
        }


@dataclass
class QuestionRecord:
    """Server-owned canonical execution record and monotonic event stream for one question."""

    request_id: str
    order: int
    question: str
    source_revision: int | None
    attached_object_ids: list[str]
    attached_objects: list[dict[str, Any]]
    profile_snapshot: dict[str, Any]
    started_at_utc: str
    started_mono: float
    status: str = "running"
    termination: str | None = None
    error: str | None = None
    limit_notice: str | None = None
    incomplete: bool = True
    clarification: bool = False
    intent: dict[str, Any] | None = None
    response_text: str = ""
    user_wire_prompt: str = ""
    finished_at_utc: str | None = None
    invocations: list[dict[str, Any]] = field(default_factory=list)
    attempts: list[dict[str, Any]] = field(default_factory=list)
    calculations: list[dict[str, Any]] = field(default_factory=list)
    #: Immutable read-only inspection records (2C.1 general tools), separate from calculations.
    inspections: list[dict[str, Any]] = field(default_factory=list)
    #: Data categories actually transmitted for this question (imported sources, 2C.1).
    shared_categories: list[dict[str, Any]] = field(default_factory=list)
    activity: list[dict[str, Any]] = field(default_factory=list)
    context_records: list[dict[str, Any]] = field(default_factory=list)
    history_projection: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    accounting_adjustments: list[dict[str, Any]] = field(default_factory=list)
    next_seq: int = 1
    terminal_emitted: bool = False
    terminal_status_code: int = 200
    terminal_response: dict[str, Any] | None = None
    stop_requested: bool = False
    latest_trace: dict[str, Any] | None = None
    #: 2C.2A: sanitized per-call request records and original reply records.
    requests: list[dict[str, Any]] = field(default_factory=list)
    responses: list[dict[str, Any]] = field(default_factory=list)
    #: 3A: proposals recorded by proposal-only engineering tools (never applied here).
    proposals: list[dict[str, Any]] = field(default_factory=list)
    #: 3B: ThermalFEA operations a scoped engineering tool did or was refused.
    operations: list[dict[str, Any]] = field(default_factory=list)

    def emit(
        self,
        event_type: str,
        *,
        elapsed_ms: float,
        payload: dict[str, Any] | None = None,
        invocation_index: int | None = None,
        attempt_index: int | None = None,
        call_id: str | None = None,
        calculation_id: str | None = None,
        links: dict[str, Any] | None = None,
        is_terminal: bool = False,
    ) -> dict[str, Any] | None:
        if is_terminal and self.terminal_emitted:
            return None
        ev = make_event_envelope(
            seq=self.next_seq,
            event_type=event_type,
            request_id=self.request_id,
            elapsed_ms=elapsed_ms,
            payload=payload,
            invocation_index=invocation_index,
            attempt_index=attempt_index,
            call_id=call_id,
            calculation_id=calculation_id,
            links=links,
        )
        self.next_seq += 1
        self.events.append(ev)
        if is_terminal:
            self.terminal_emitted = True
            self.finished_at_utc = utc_now_iso()
        return ev

    @property
    def is_compatible_history(self) -> bool:
        """True when this question completed cleanly and can enter model-facing history."""
        return (
            self.status in ("answer_ready", "clarification_needed")
            and bool(self.response_text.strip())
            and bool(self.user_wire_prompt.strip())
        )


@dataclass
class ConversationState:
    """Server-owned single active conversation, canonical transcript, and evidence store."""

    conversation_id: str
    snapshot_handle: str
    sample_key: str
    model: str
    created_at: float
    consent_at_utc: str
    source_snapshot: dict[str, Any]
    active_profile: dict[str, Any]
    questions: list[QuestionRecord] = field(default_factory=list)
    questions_by_id: dict[str, QuestionRecord] = field(default_factory=dict)
    transitions: list[dict[str, Any]] = field(default_factory=list)
    conversation_events: list[dict[str, Any]] = field(default_factory=list)
    evidence_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: 3A: proposal records by ID, with the owner decisions linked to each.
    proposals_by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    used_profiles: dict[str, dict[str, Any]] = field(default_factory=dict)
    denied_actions: list[dict[str, Any]] = field(default_factory=list)
    interventions: list[dict[str, Any]] = field(default_factory=list)
    next_question_order: int = 1
    next_calc_seq: int = 1
    next_inspection_seq: int = 1
    next_conv_event_seq: int = 1
    #: Frozen :class:`~thermalfea.study.workbench_source.SourceContext` (2C.1).
    source_context: Any = None
    #: Session-only sharing grant for an imported source (2C.1); None for samples.
    grant: Any = None
    #: 3A.1: the owner's consent record for a proposal-only engineering source (scope,
    #: destination, model, data classes); None for other sources.
    engineering_consent: dict[str, Any] | None = None
    #: 2C.2A: conversation-scoped safe content entries referenced by request records.
    content_store: Any = None
    #: 2C.2A: inspection IDs the engineer chose to include in later questions (ordered).
    selected_evidence: list[str] = field(default_factory=list)

    def record_used_profile(self, profile_snapshot: dict[str, Any]) -> None:
        key = (
            f"{profile_snapshot['profile_id']}:v{profile_snapshot['revision']}:"
            f"{profile_snapshot['settings_fingerprint'][:12]}"
        )
        if key not in self.used_profiles:
            self.used_profiles[key] = copy.deepcopy(profile_snapshot)

    def emit_conversation_event(
        self,
        event_type: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ev = make_event_envelope(
            seq=self.next_conv_event_seq,
            event_type=event_type,
            request_id=None,
            elapsed_ms=0.0,
            payload=payload,
        )
        self.next_conv_event_seq += 1
        self.conversation_events.append(ev)
        return ev

    @property
    def exchanges(self) -> list[tuple[dict[str, Any], dict[str, Any]]]:
        """Backward-compatible list of completed (user, assistant) message pairs."""
        out: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for q in self.questions:
            if q.is_compatible_history:
                out.append((
                    {"role": "user", "content": q.user_wire_prompt},
                    {"role": "assistant", "content": q.response_text},
                ))
        return out


def validate_references(
    snapshot: dict[str, Any],
    *,
    attached_object_id: Any = None,
    attached_object_ids: Any = None,
    summarizer: Callable[[str], dict[str, Any] | None] | None = None,
    source_identity: str | None = None,
) -> tuple[bool, list[str], list[dict[str, Any]], str, str]:
    """Validate ordered explicit references against the authorized snapshot (AD-09, AD-10, C09).

    ``summarizer`` (2C.1) supplies the permitted per-source summary (default: the wall
    summary); ``source_identity`` overrides the identity recorded on each summary.
    Returns ``(ok, ordered_ids, frozen_summaries, error_code, error_message)``.
    Rejects the entire send if any reference is ambiguous, duplicated, stale, foreign,
    unsupported, or exceeds size limits.
    """
    if attached_object_id is not None and attached_object_ids is not None:
        return (
            False,
            [],
            [],
            "ambiguous_references",
            "Provide either attached_object_ids or legacy attached_object_id, not both.",
        )

    raw_ids: list[Any]
    if attached_object_ids is not None:
        if not isinstance(attached_object_ids, list):
            return (
                False,
                [],
                [],
                "invalid_attachment",
                "attached_object_ids must be a list of object IDs.",
            )
        raw_ids = attached_object_ids
    elif attached_object_id is not None:
        if not isinstance(attached_object_id, str) or not attached_object_id.strip():
            return (
                False,
                [],
                [],
                "invalid_attachment",
                "attached_object_id must be a non-empty string when provided.",
            )
        raw_ids = [attached_object_id]
    else:
        return True, [], [], "", ""

    if len(raw_ids) > MAX_ATTACHED_REFERENCES:
        return (
            False,
            [],
            [],
            "references_too_large",
            f"Too many explicit references ({len(raw_ids)} > {MAX_ATTACHED_REFERENCES}). "
            "Remove references and try again.",
        )

    ordered_ids: list[str] = []
    seen: set[str] = set()
    summaries: list[dict[str, Any]] = []
    rev = (snapshot.get("study") or {}).get("revision")
    src = (snapshot.get("meta") or {}).get("source") or {}
    source_id = (
        source_identity
        if source_identity is not None
        else str(src.get("sample_key") or src.get("label") or "wall")
    )

    for raw in raw_ids:
        if not isinstance(raw, str) or not raw.strip():
            return (
                False,
                [],
                [],
                "invalid_attachment",
                "Every explicit reference ID must be a non-empty string.",
            )
        oid = raw.strip()
        if oid in seen:
            return (
                False,
                [],
                [],
                "duplicate_reference",
                f"Duplicate explicit reference {oid!r}. Remove the duplicate and resend.",
            )
        seen.add(oid)
        summary = (
            summarizer(oid) if summarizer is not None else summarize_attached_object(snapshot, oid)
        )
        if summary is None:
            return (
                False,
                [],
                [],
                "invalid_attachment",
                f"Explicit reference {oid!r} does not exist in the current authorized snapshot "
                "(stale, foreign, or unsupported object ID). Remove or update it before sending.",
            )
        frozen = copy.deepcopy(summary)
        frozen["source_revision"] = rev
        frozen["source_identity"] = source_id
        frozen["units"] = "SI (m, K, W)"
        frozen["disclosure_status"] = "authorized_explicit_reference"
        ordered_ids.append(oid)
        summaries.append(frozen)

    if summaries:
        encoded_bytes = len(json.dumps(summaries, ensure_ascii=False, allow_nan=False).encode())
        if encoded_bytes > MAX_ATTACHED_SUMMARY_BYTES:
            return (
                False,
                [],
                [],
                "references_too_large",
                f"Combined explicit reference summaries ({encoded_bytes:,} bytes) exceed the "
                f"{MAX_ATTACHED_SUMMARY_BYTES:,}-byte limit. Remove a reference and resend.",
            )

    return True, ordered_ids, summaries, "", ""


def project_history(
    questions: list[QuestionRecord],
    settings: dict[str, Any],
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], dict[str, Any]]:
    """Deterministically project canonical transcript into model-facing history (AD-05, C07).

    Returns ``(history_exchanges, projection_report)`` including exact included question IDs,
    excluded question IDs with explicit reasons, and policy metadata.

    The report is the single server-side statement of the effective history policy used by
    the context preview, the actual provider request and the recorded projection (WB-23).
    Prior raw tool requests/results are never replayed: ``effective`` retention is always
    ``False`` regardless of what the profile requested.
    """
    mode = str(settings.get("history_mode") or "full")
    recent_n = int(settings.get("recent_exchanges") or 6)
    requested_retain = settings.get("retain_prior_tool_payloads") is True

    compatible: list[QuestionRecord] = []
    excluded_map: dict[str, dict[str, Any]] = {}
    for q in questions:
        if q.is_compatible_history:
            compatible.append(q)
        else:
            reason = (
                f"excluded_incomplete_status:{q.status}"
                if q.status != "running"
                else "excluded_in_progress"
            )
            excluded_map[q.request_id] = {
                "question_id": q.request_id,
                "order": q.order,
                "status": q.status,
                "reason": reason,
            }

    if mode == "full":
        selected = list(compatible)
    elif mode == "current_only":
        selected = []
        for q in compatible:
            excluded_map[q.request_id] = {
                "question_id": q.request_id,
                "order": q.order,
                "status": q.status,
                "reason": "excluded_by_current_only_policy",
            }
    else:  # "recent"
        cutoff = max(0, len(compatible) - recent_n)
        for q in compatible[:cutoff]:
            excluded_map[q.request_id] = {
                "question_id": q.request_id,
                "order": q.order,
                "status": q.status,
                "reason": f"excluded_by_recent_{recent_n}_policy",
            }
        selected = compatible[cutoff:]

    selected_ids = [q.request_id for q in selected]
    excluded_list = [
        excluded_map[q.request_id] for q in questions if q.request_id in excluded_map
    ]

    exchanges: list[tuple[dict[str, Any], dict[str, Any]]] = []
    calc_notes_on = str(settings.get("prior_tool_information")
                        or "calculation_summaries") != "none"
    for q in selected:
        asst_content = q.response_text
        # Append concise recorded calculation note if calculations ran so history retains SI facts
        # (2C.2A: "Previous tool information: None" omits these notes).
        if q.calculations and calc_notes_on:
            calc_notes = [
                f"[ThermalFEA {c.get('id')}: {c.get('executedCase') or c.get('label')}, "
                f"Q={c['primary']['Q_W']:.2f} W, "
                f"dT_joint={c['primary']['dT_joint_K']:.2f} K]"
                for c in q.calculations
                if isinstance(c.get("primary"), dict)
            ]
            if calc_notes:
                asst_content = f"{asst_content}\n\n" + "\n".join(calc_notes)
        exchanges.append((
            {"role": "user", "content": q.user_wire_prompt},
            {"role": "assistant", "content": asst_content},
        ))

    report = {
        "history_mode": mode,
        "requested_recent_exchanges": recent_n if mode == "recent" else None,
        # v1 key now states the EFFECTIVE behavior; an executed turn can never claim True.
        "retain_prior_tool_payloads": False,
        "history_policy_version": HISTORY_POLICY_VERSION,
        "policy_note": history_policy_note(mode, recent_n if mode == "recent" else None),
        "prior_tool_payloads": {
            "requested": requested_retain,
            "effective": False,
            "support_status": "unsupported" if requested_retain else "not_requested",
            "exclusion_reason": PRIOR_TOOL_PAYLOAD_EXCLUSION_REASON,
            "history_content": (
                "none"
                if mode == "current_only"
                else ("assistant_replies_and_calculation_summaries" if calc_notes_on
                      else "assistant_replies_only")
            ),
            "active_turn_tool_messages": "sent_within_current_question_only",
        },
        "total_prior_questions": len(questions),
        "compatible_prior_questions": len(compatible),
        "included_count": len(selected_ids),
        "excluded_count": len(excluded_list),
        "included_question_ids": selected_ids,
        "excluded_questions": excluded_list,
    }
    return exchanges, report


def check_context_capacity(
    *,
    total_input_bytes: int,
    max_output_tokens: int,
    context_capacity_tokens: int | None,
) -> dict[str, Any]:
    """Check estimated input + output/tool reserve against known capacity (C08)."""
    est_input = max(1, math.ceil(total_input_bytes / 4.0)) if total_input_bytes > 0 else 0
    reserve = int(max_output_tokens) + TOOL_HEADROOM_TOKENS
    if context_capacity_tokens is None:
        return {
            "capacity_known": False,
            "context_capacity_tokens": None,
            "estimated_input_tokens": est_input,
            "output_and_tool_reserve_tokens": reserve,
            "exceeds_capacity": False,
            "note": (
                "Model context capacity is unknown unless set on the profile; "
                "no local pre-send window cap was applied."
            ),
        }
    exceeds = (est_input + reserve) > int(context_capacity_tokens)
    return {
        "capacity_known": True,
        "context_capacity_tokens": int(context_capacity_tokens),
        "estimated_input_tokens": est_input,
        "output_and_tool_reserve_tokens": reserve,
        "exceeds_capacity": exceeds,
        "note": (
            f"Estimated input ({est_input:,} tokens) + output/tool reserve ({reserve:,} tokens) "
            f"exceeds configured capacity ({context_capacity_tokens:,} tokens)."
            if exceeds
            else (
                f"Estimated input ({est_input:,} tokens) + output/tool reserve "
                f"({reserve:,} tokens) fits within configured capacity "
                f"({context_capacity_tokens:,} tokens)."
            )
        ),
    }
