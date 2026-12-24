"""One live ask turn, decomposed into small steps (2C.1 refactor of the controller ask).

Reading order:

1. ``LiveWorkbenchController.ask`` (``workbench_live``) validates the request, admits the
   question under the controller lock (gate, ledger, record, ``question_accepted`` and
   ``context_assembled`` events) and builds an :class:`AskRun`.
2. :meth:`AskRun.execute` is the bounded provider loop:
   :meth:`provider_turn` (admission under the lock, one provider call, failure accounting),
   :meth:`record_turn` (usage, invocation record, ``provider_completed``),
   :meth:`terminate` (late settlement after Stop, model mismatch, provider error, refusal,
   truncation, final text) and :meth:`dispatch_tools` (registry dispatch, attempt records,
   evidence, repeated-failure guard). :meth:`finalize_limit` handles an exhausted loop.
3. :meth:`finalize` writes the single terminal event, trace and response.

There is one lifecycle, one cancellation signal, one dispatch gate and one usage ledger
(all owned by the controller). The controller lock is never held during provider I/O or
tool execution. Everything source-specific (catalog, instructions, wall data or inspection
index) comes from the frozen :class:`~thermalfea.study.workbench_source.SourceContext`.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import secrets
import threading
import time
from typing import TYPE_CHECKING, Any

from .assistant_log import conversions, original
from .openrouter_adapter import OpenRouterError, chat_completion
from .record import canonical
from .workbench_events import QuestionRecord, check_context_capacity
from .workbench_intent import classify_completed_reply, not_evaluated_intent, parse_intent_signal
from .workbench_profiles import classify_model_identity
from .workbench_requests import (
    ContentStore,
    blocked_request_record,
    build_request_record,
    build_response_record,
    settle_request,
)
from .workbench_source import SourceContext
from .workbench_tools import ToolResult
from .workbench_trace import (
    arg_rules_from_schemas,
    build_sanitized_tool_attempt,
    estimate_input_context,
    link_rejections_and_recoveries,
    redact_text,
    summarize_question_trace,
    utc_now_iso,
)

if TYPE_CHECKING:
    from .workbench_live import LiveWorkbenchController

__all__ = ["AskRun"]

Result = tuple[int, dict[str, Any]]
#: characters of one tool result kept in the study's log; a longer one is only named
MAX_RETURNED = 60_000


def _build_truncation_notice(
    *,
    max_output_tokens: int,
    completion_tokens: int | None,
    utilization_pct: float | None,
    reasoning_tokens: int | None,
    non_reasoning_tokens: int | None,
    reasoning_effort: str | None,
    evidence_note: str = "Completed calculations were preserved.",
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
        f"longer explanations. {evidence_note} No automatic retry was attempted."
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


class AskRun:
    """State and steps of one admitted question (created only by the controller)."""

    def __init__(
        self,
        ctrl: LiveWorkbenchController,
        *,
        conv: Any = None,
        source: SourceContext,
        conversation_id: str,
        req_id: str,
        question: str,
        refs_list: list[dict[str, Any]],
        cancel_ev: threading.Event,
        t_ask0: float,
        qrec: QuestionRecord,
        prof_snap: dict[str, Any],
        history_copy: list[tuple[dict[str, Any], dict[str, Any]]],
        history_projection: dict[str, Any],
        user_prompt: str,
        eng_header: str,
        attached_json: str,
        api_key: str,
        context_block: dict[str, Any] | None = None,
        plan_context: dict[str, Any] | None = None,
    ) -> None:
        self.ctrl = ctrl
        self.conv = conv
        self.source = source
        self.conversation_id = conversation_id
        self.req_id = req_id
        self.q_clean = question
        self.refs_list = refs_list
        self.cancel_ev = cancel_ev
        self.t_ask0 = t_ask0
        self.qrec = qrec
        self.prof_snap = prof_snap
        self.history_copy = history_copy
        self.history_projection = history_projection
        self.user_prompt = user_prompt
        self.eng_header = eng_header
        self.attached_json = attached_json
        self.api_key = api_key
        self.plan_context = plan_context

        settings = prof_snap["settings"]
        self.model_id = str(settings["model"])
        self.max_output_tokens = int(settings["max_output_tokens"])
        self.reasoning_effort = settings.get("reasoning_effort")
        self.max_provider_calls = int(settings["max_provider_calls_per_ask"])
        self.max_tool_calls = int(settings["max_tool_calls_per_ask"])
        self.repeat_guard = int(settings["repeated_failure_guard"])
        self.context_capacity = settings.get("context_capacity_tokens")

        self.turn_messages: list[dict[str, Any]] = [
            {"role": "system", "content": source.system_prompt}
        ]
        for prev_u, prev_a in history_copy:
            self.turn_messages.append(prev_u)
            self.turn_messages.append(prev_a)
        # 2C.2A: the frozen context block (directory / retained results) is its own
        # application-labelled message right before the question, never part of the stored
        # question text, so it cannot accumulate in later history.
        self.context_block = context_block
        self.context_text = (context_block or {}).get("text")
        if self.context_text:
            self.turn_messages.append({"role": "user", "content": self.context_text})
        self.turn_messages.append({"role": "user", "content": user_prompt})

        self.inter_asst_msgs: list[dict[str, Any]] = []
        self.inter_tool_msgs: list[dict[str, Any]] = []
        self.turn_prompt_tokens = 0
        self.turn_completion_tokens = 0
        self.turn_cost_usd: float | None = 0.0
        self.turn_elapsed_s = 0.0
        self.tool_calls_used = 0
        self.provider_calls_used = 0
        self.actual_model: str | None = None
        self.last_identity_status = "unreported"
        self._arg_rules = arg_rules_from_schemas(source.catalog.wire_schemas)
        # Repeated-failure guard (2C.2A): in-memory comparison keys, never persisted.
        self._batch_failures: dict[str, dict[str, Any]] = {}
        self._streaks: dict[str, dict[str, Any]] = {}
        self.guard_record: dict[str, Any] | None = None
        self._current_request: dict[str, Any] | None = None
        self._response_rec: dict[str, Any] | None = None
        # Imported sources (2C.1): data categories queued for the next admitted send.
        self._pending_share: dict[str, int] = {}
        self._pending_ids: set[str] = set()
        if source.kind == "import":
            self._queue_share("question_text")
            self._queue_share("identity_line")
            for ref in refs_list:
                self._queue_share(f"reference:{ref.get('kind') or 'object'}")
                self._pending_ids.add(str(ref.get("id")))
            if history_copy:
                self._queue_share("history_exchange", len(history_copy))
            rep = (context_block or {}).get("report") or {}
            if self.context_text and rep.get("directory"):
                self._queue_share("object_directory")
                self._queue_share("directory_entry", rep["directory"]["count"])
            ev_inc = (rep.get("evidence") or {}).get("included") or []
            if self.context_text and ev_inc:
                self._queue_share("prior_inspection_result", len(ev_inc))

    def _queue_share(self, category: str, n: int = 1) -> None:
        self._pending_share[category] = self._pending_share.get(category, 0) + n

    def _commit_share_locked(self, inv_idx: int) -> None:
        """Record what this admitted call actually transmits (caller holds the lock)."""
        if self.source.kind != "import" or self.conv is None or self.conv.grant is None:
            return
        grant = self.conv.grant
        for cat, n in self._pending_share.items():
            grant.sent_categories[cat] = grant.sent_categories.get(cat, 0) + n
        grant.sent_object_ids.update(self._pending_ids)
        rec = {"invocation_index": inv_idx, "categories": dict(sorted(self._pending_share.items())),
               "object_ids": sorted(self._pending_ids)}
        self.qrec.shared_categories.append(rec)
        self.qrec.emit("data_shared", elapsed_ms=self._ms(), invocation_index=inv_idx,
                       payload={"grant_id": grant.grant_id, "destination": grant.destination,
                                "model": grant.model, **rec})
        self._pending_share = {}
        self._pending_ids = set()

    # ------------------------------------------------------------------ helpers
    @property
    def _lock(self) -> threading.Lock:
        return self.ctrl._lock

    def _ms(self) -> float:
        return (time.monotonic() - self.t_ask0) * 1000.0

    def _next_calc_id(self) -> str:
        with self._lock:
            c = self.ctrl._conv
            if c is None:
                return f"live-calc-{secrets.token_hex(4)}"
            cid = f"live-calc-{c.next_calc_seq}"
            c.next_calc_seq += 1
            return cid

    def _next_inspection_id(self) -> str:
        with self._lock:
            c = self.ctrl._conv
            if c is None:
                return f"inspection-{secrets.token_hex(4)}"
            iid = f"inspection-{c.next_inspection_seq}"
            c.next_inspection_seq += 1
            return iid

    def _last_calc_id(self) -> str | None:
        return self.qrec.calculations[-1]["id"] if self.qrec.calculations else None

    def _context(
        self,
        sent_asst: list[dict[str, Any]],
        sent_tool: list[dict[str, Any]],
        reported_prompt_tokens: int | None,
    ) -> dict[str, Any]:
        return estimate_input_context(
            system_prompt_text=self.source.system_prompt,
            tool_schemas=self.source.catalog.wire_schemas,
            engineering_header="\n\n".join(filter(None, (
                self.eng_header, (self.plan_context or {}).get("text")))),
            attached_objects=self.refs_list,
            attached_json=self.attached_json,
            history_exchanges=self.history_copy,
            current_question=self.q_clean,
            intermediate_assistant_messages=sent_asst,
            intermediate_tool_messages=sent_tool,
            reported_prompt_tokens=reported_prompt_tokens,
            api_key=self.api_key,
            history_projection=self.history_projection,
            context_capacity_tokens=self.context_capacity,
            output_reserve_tokens=self.max_output_tokens,
            context_block_text=self.context_text,
            context_block_report=(self.context_block or {}).get("report"),
        )

    def _calc_fields(self) -> dict[str, Any]:
        return {
            "calculations": copy.deepcopy(self.qrec.calculations),
            "has_new_calculation": bool(self.qrec.calculations),
            "active_calculation_id": self._last_calc_id(),
            "model": self.actual_model,
        }

    # ------------------------------------------------------------------ loop
    def execute(self) -> Result:
        """Bounded provider loop; returns the finalized ``(http_status, response)``."""
        while self.provider_calls_used < self.max_provider_calls:
            if self.cancel_ev.is_set():
                return self.finalize(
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
                        **self._calc_fields(),
                    },
                )
            outcome = self.provider_turn()
            if outcome is None:
                continue  # Stop acknowledged before admission (WB-33); loop finalizes
            if isinstance(outcome, tuple):
                return outcome
            turn, inv_idx = outcome["turn"], outcome["inv_idx"]
            self.record_turn(turn, inv_idx, outcome["sent_asst"], outcome["sent_tool"],
                             outcome["started_utc"])
            done = self.terminate(turn, inv_idx)
            if done is not None:
                return done
            done = self.dispatch_tools(turn, inv_idx)
            if done is not None:
                return done
        return self.finalize_limit()

    # ------------------------------------------------------------------ 3F: the study's log
    def _keep(self, kind: str, **entry: Any) -> None:
        """Add one entry to the private assistant log of the study (engineering only)."""
        if self.source.record is not None:
            self.source.record({
                "kind": kind, "conversation_id": self.conversation_id,
                "question_id": self.req_id, "study_revision": self.source.revision,
                "late": self.cancel_ev.is_set(), **entry})

    def _keep_request(self) -> None:
        """What was assembled for this question: instructions, tools, access and context."""
        prof, cat, ident = self.prof_snap, self.source.catalog, self.source.identity
        self._keep(
            "request", question=original(self.q_clean, api_key=self.api_key),
            header=self.eng_header, order=self.qrec.order, grants=ident.get("grants"),
            instruction=self._instruction(),
            catalog={"catalog_id": cat.catalog_id, "tools": sorted(cat.names),
                     **{k: cat.snapshot.get(k) for k in ("schema_version", "sha256")}},
            model=self.model_id, transport=self.ctrl.transport_kind,
            profile={k: prof.get(k) for k in ("profile_id", "revision")},
            history_questions=list(self.history_projection.get("included_question_ids") or []),
            plan=self.plan_context)

    def _keep_reply(self, turn: Any, inv_idx: int) -> None:
        """The reply and the argument text of every call, before anything is parsed or judged."""
        self._keep(
            "reply", invocation_index=inv_idx, model=turn.model, response_id=turn.response_id,
            finish_reason=turn.finish_reason, content_kind=turn.content_kind,
            content=original(turn.original_text, api_key=self.api_key),
            calls=[{"call_id": tc.call_id, "tool": redact_text(tc.name, api_key=self.api_key),
                    "arguments": original(None if tc.arguments_form == "missing" else
                                          tc.raw_arguments, form=tc.arguments_form,
                                          api_key=self.api_key)} for tc in turn.tool_calls])

    def _keep_tool(self, tc: Any, inv_idx: int, att: dict[str, Any], result: dict[str, Any],
                   converted: list[dict[str, Any]], version: str | None,
                   proposal: dict[str, Any] | None = None) -> None:
        """What ThermalFEA made of one call: checks, conversions, refusal or proposal."""
        same = [a for a in self.qrec.attempts if a["attempt_index"] < att["attempt_index"]
                and a["tool"] == att["tool"]]
        facts = {k: result[k] for k in (
            "outcome", "error", "error_code", "issues", "operation_index", "op",
            "unknown_fields", "missing_fields", "conversions_and_defaults", "normalized_si",
            "next", "reason", "need") if result.get(k) is not None}
        sent = redact_text(json.dumps(result, ensure_ascii=False, default=str),
                           api_key=self.api_key)
        returned = sent if len(sent) <= MAX_RETURNED else None  # what the assistant was told
        self._keep(
            "tool", invocation_index=inv_idx, attempt_index=att["attempt_index"],
            call_id=tc.call_id, tool=att["tool"], tool_version=version, status=att["status"],
            result=facts, returned=returned, parse_error=tc.parse_error, conversions=converted,
            native_operation_id=att.get("native_operation_id"),
            retry_of=(same[-1]["call_id"] if same and same[-1]["status"] == "rejected" else None),
            proposal=None if proposal is None else {k: copy.deepcopy(proposal.get(k)) for k in (
                "proposal_id", "tool", "purpose", "operations", "definition", "changes", "notes",
                "results", "assumptions", "base") if proposal.get(k) is not None})

    # ------------------------------------------------------------------ step 1: provider
    def provider_turn(self) -> dict[str, Any] | Result | None:
        """Admit and perform one provider call. ``None`` means Stop won admission."""
        ctrl = self.ctrl
        self.provider_calls_used += 1
        inv_idx = self.provider_calls_used
        sent_inter_asst = list(self.inter_asst_msgs)
        sent_inter_tool = list(self.inter_tool_msgs)
        inv_started_utc = utc_now_iso()
        if inv_idx > 1:
            # WB-42: the configured capacity check before EVERY dispatch, on the input this
            # call would actually carry (history, context block once, this question's tool
            # exchanges so far). The first call was checked at admission with the same
            # estimator. No truncation, retry or policy change: the call is not made.
            est = self._context(sent_inter_asst, sent_inter_tool, None)
            cap = check_context_capacity(
                total_input_bytes=est["total_bytes"],
                max_output_tokens=self.max_output_tokens,
                context_capacity_tokens=self.context_capacity,
            )
            if cap["exceeds_capacity"]:
                self.provider_calls_used -= 1
                return self.finalize_context_exhausted(cap, est)
        # WB-33: admission and cancellation are decided under one lock, so a Stop
        # acknowledged before this point prevents the call; an admitted call settles.
        blocked: tuple[str, str] | None = None
        with self._lock:
            admitted = not self.cancel_ev.is_set()
            if admitted and self.source.kind in ("import", "engineering"):
                # 2C.1: the grant is re-checked before every outbound call, including
                # continuations after tool results; 3A.1: so is an engineering scope.
                blocked = ctrl._sharing_problem_locked(self.conv, self.source, self.model_id)
                admitted = blocked is None
            if admitted:
                ctrl._in_provider_call = True
                self._commit_share_locked(inv_idx)
        if blocked is not None:
            self.provider_calls_used -= 1
            return self._finalize_blocked(blocked, inv_idx)
        if not admitted:
            self.provider_calls_used -= 1
            return None
        with self._lock:
            ctrl._in_provider_call = True
            self.qrec.emit(
                "provider_started",
                elapsed_ms=self._ms(),
                invocation_index=inv_idx,
                payload={
                    "gateway": "openrouter",
                    "requested_model": self.model_id,
                    "max_output_tokens": self.max_output_tokens,
                    "reasoning_effort": self.reasoning_effort,
                    "message_count": len(self.turn_messages),
                },
            )

        t_call0 = time.monotonic()
        self._current_request = None
        try:
            turn = chat_completion(
                self.api_key,
                self.model_id,
                self.turn_messages,
                self.source.catalog.wire_schemas,
                max_tokens=self.max_output_tokens,
                reasoning_effort=self.reasoning_effort,
                timeout_s=ctrl._timeout_s,
                transport=ctrl._transport,
                on_request=lambda body, n: self._record_request(body, n, inv_idx),
                request_options=ctrl.config.request_options,
            )
        except OpenRouterError as exc:
            if self._current_request is not None:
                with self._lock:
                    settle_request(
                        self._current_request,
                        "cancelled" if self.cancel_ev.is_set() else (
                            "receipt_unknown" if exc.uncertain_charge else "failed"),
                        note=f"{exc.code}: the provider's receipt of this request is unknown."
                        if exc.uncertain_charge else exc.code)
            return self._provider_failed(exc, inv_idx, t_call0, inv_started_utc,
                                         sent_inter_asst, sent_inter_tool)
        finally:
            with self._lock:
                ctrl._in_provider_call = False
        return {"turn": turn, "inv_idx": inv_idx, "sent_asst": sent_inter_asst,
                "sent_tool": sent_inter_tool, "started_utc": inv_started_utc}

    # ------------------------------------------------------------------ request records
    def request_meta(self, inv_idx: int) -> dict[str, Any]:
        """Identity of one call: links, model, source, profile, prompt, catalog, scope."""
        src, prof = self.source, self.prof_snap
        grant = getattr(self.conv, "grant", None) if self.conv is not None else None
        settings = {k: v for k, v in prof["settings"].items() if k not in ("api_key",)}
        return {
            "conversation_id": self.conversation_id,
            "question_id": self.req_id,
            "invocation_index": inv_idx,
            "gateway": "openrouter",
            "model": self.model_id,
            "transport": self.ctrl.transport_kind,
            "source": {
                "kind": src.kind,
                "sample_key": src.sample_key or None,
                "snapshot_id": getattr(src.index, "snapshot_id", None),
                "revision": src.revision,
                "projection_digest": getattr(src.index, "projection_digest", None),
            },
            "profile": {"profile_id": prof.get("profile_id"), "revision": prof.get("revision"),
                        "settings_fingerprint": prof.get("settings_fingerprint"),
                        "settings": settings},
            "catalog": {"catalog_id": src.catalog.catalog_id,
                        "schema_version": src.catalog.snapshot.get("schema_version"),
                        "sha256": src.catalog.snapshot.get("sha256")},
            "limits": {"max_provider_calls": self.max_provider_calls,
                       "max_tool_calls": self.max_tool_calls,
                       "repeated_failure_guard": self.repeat_guard,
                       "max_output_tokens": self.max_output_tokens},
            "authorization_scope": (
                {"scope_id": grant.scope_id, "grant_id": grant.grant_id,
                 "destination": grant.destination}
                if grant is not None else {"scope_id": "sample-conversation-consent"}),
            "history": {
                "included_question_ids": list(
                    self.history_projection.get("included_question_ids") or []),
                "excluded": [
                    {"question_id": e.get("question_id"), "reason": e.get("reason")}
                    for e in self.history_projection.get("excluded_questions") or []],
            },
            "context_policy": copy.deepcopy(
                ((self.context_block or {}).get("report") or {}).get("policy")),
            "context_block": self._block_summary(),
            "exclusions": self._exclusions(),
            **({"evidence_visibility": self._evidence_visibility()}
               if self.source.kind == "import" else {}),
        }

    def _evidence_visibility(self) -> dict[str, Any]:
        """2C.2A.2: which recorded inspection payloads this call carries, and which not.

        ``current_turn``: results of this question's earlier calls (sent as tool messages).
        ``supplied_prior``: earlier questions' results replayed in the context block.
        ``excluded_prior``: earlier results that exist locally but are not in this request,
        grouped by reason (``unknown`` when no reason was recorded). An ID mentioned in an
        assistant message never implies its payload was supplied.
        """
        rep = (self.context_block or {}).get("report") or {}
        ev = rep.get("evidence") or {}
        supplied = [str(i) for i in (ev.get("included") or [])] if self.context_text else []
        current = [str(i["inspection_id"]) for i in self.qrec.inspections]
        prior: list[str] = []
        for q in (self.conv.questions if self.conv is not None else []):
            if q.request_id == self.req_id:
                continue
            prior.extend(str(i["inspection_id"]) for i in q.inspections)
        why = {str(x.get("id")): str(x.get("reason")) for x in rep.get("exclusions") or []
               if x.get("kind") == "prior_inspection_result" and x.get("id")}
        mode = ev.get("mode") or (rep.get("policy") or {}).get("prior_tool_information")
        groups: dict[str, list[str]] = {}
        for iid in prior:
            if iid in supplied:
                continue
            if iid in why:
                reason = why[iid]
            elif mode in ("none", "calculation_summaries"):
                reason = f"policy_{mode}"
            elif mode == "selected":
                reason = "not_selected"
            else:
                reason = "unknown"
            groups.setdefault(reason, []).append(iid)
        return {
            "schema": "workbench-evidence-visibility/1",
            "current_turn": current,
            "supplied_prior": supplied,
            "excluded_prior": [{"reason": r, "ids": ids} for r, ids in sorted(groups.items())],
            "note": "Local records only. An inspection ID mentioned in an assistant message "
                    "does not mean its payload was sent with this call.",
        }

    def _block_summary(self) -> dict[str, Any] | None:
        rep = (self.context_block or {}).get("report")
        if not rep:
            return None
        d, ev = rep.get("directory"), rep.get("evidence") or {}
        return {
            "present": bool(self.context_text),
            "bytes": rep.get("block_bytes", 0),
            "directory": ({k: d[k] for k in ("mode", "count", "bytes", "scope")} if d else None),
            "evidence_mode": ev.get("mode"),
            "evidence_included": list(ev.get("included") or []),
            "applicable_calculation_summaries": ev.get("applicable_summaries"),
        }

    def _exclusions(self) -> list[dict[str, Any]]:
        """Local exclusion metadata with reason and scope (never the excluded content)."""
        out = [{"kind": "history_exchange", "id": e.get("question_id"), "reason": e.get("reason"),
                "scope": "previous conversation"}
               for e in self.history_projection.get("excluded_questions") or []]
        rep = (self.context_block or {}).get("report") or {}
        for x in rep.get("exclusions") or []:
            out.append({"kind": x.get("kind"), "id": x.get("id"), "reason": x.get("reason"),
                        "scope": "previous tool information"})
        pol = rep.get("policy") or {}
        if self.source.kind == "import" and pol.get("object_directory") == "off":
            out.append({"kind": "object_directory", "id": None, "reason": "policy_off",
                        "scope": "object directory"})
        if self.source.kind == "import" and pol.get("prior_tool_information") in (
                "none", "calculation_summaries"):
            out.append({"kind": "prior_inspection_results", "id": None,
                        "reason": f"policy_{pol.get('prior_tool_information')}",
                        "scope": "previous tool information"})
        return out

    def _instruction(self) -> dict[str, Any]:
        import hashlib

        from .workbench_engineering import instruction_version
        from .workbench_export import INSTRUCTION_VERSION
        from .workbench_inspection import INSPECTION_INSTRUCTION_VERSION

        version = INSTRUCTION_VERSION
        if self.source.kind == "import":
            version = INSPECTION_INSTRUCTION_VERSION
        elif self.source.kind == "engineering":
            version = instruction_version(self.source.instruction_id)
        return {
            "instruction_id": self.source.instruction_id,
            "version": version,
            "sha256": hashlib.sha256(self.source.system_prompt.encode("utf-8")).hexdigest(),
        }

    def _store(self) -> ContentStore:
        conv = self.ctrl._conv
        if conv is None:
            return ContentStore()
        if conv.content_store is None:
            conv.content_store = ContentStore()
        return conv.content_store

    def _record_request(self, body: dict[str, Any], n_bytes: int, inv_idx: int) -> None:
        """Adapter hook: the exact body about to be sent becomes the sanitized record."""
        with self._lock:
            rec = build_request_record(
                body, n_bytes, store=self._store(), meta=self.request_meta(inv_idx),
                layout={"history_question_ids": list(
                    self.history_projection.get("included_question_ids") or []),
                    "context_block": bool(self.context_text)},
                arg_rules=self._arg_rules, api_key=self.api_key,
                instruction=self._instruction())
            self.qrec.requests.append(rec)
            self._current_request = rec
        if inv_idx == 1:
            self._keep_request()

    def _record_response(self, turn: Any, inv_idx: int) -> dict[str, Any]:
        self._keep_reply(turn, inv_idx)
        transforms = []
        if turn.original_text is not None and turn.original_text != turn.original_text.strip():
            transforms.append("leading and trailing whitespace trimmed for display")
        rec = build_response_record(
            invocation_index=inv_idx, original=turn.original_text,
            content_kind=turn.content_kind, display_text=None, history_text=None,
            transformations=transforms, accompanies_tool_requests=bool(turn.tool_calls),
            api_key=self.api_key)
        with self._lock:
            self.qrec.responses.append(rec)
        return rec

    def _provider_failed(
        self,
        exc: OpenRouterError,
        inv_idx: int,
        t_call0: float,
        inv_started_utc: str,
        sent_inter_asst: list[dict[str, Any]],
        sent_inter_tool: list[dict[str, Any]],
    ) -> Result:
        ctrl = self.ctrl
        qrec = self.qrec
        err_ms = round((time.monotonic() - t_call0) * 1000.0, 1)
        err_ctx = self._context(sent_inter_asst, sent_inter_tool, None)
        err_msg = redact_text(str(exc), api_key=self.api_key)
        with self._lock:
            ctrl._in_provider_call = False
            led = ctrl._active_ledger_locked()
            if exc.uncertain_charge and not qrec.stop_requested:
                ctrl._unknown_charge_advisory = True
                ctrl._unknown_charge_reason = err_msg
            if qrec.stop_requested and led.unobserved_in_flight_calls > 0:
                # Error occurred after stop; leave unobserved if uncertain_charge
                if not exc.uncertain_charge:
                    led.unobserved_in_flight_calls -= 1
            inv_fail = {
                "kind": "provider",
                "invocation_index": inv_idx,
                **ctrl._executor_fields(),
                "gateway": "openrouter",
                "requested_model": self.model_id,
                "provider_reported_model": None,
                "actual_model": None,
                "model": None,
                "model_identity_status": "unreported",
                "model_metadata_malformed": False,
                "upstream_provider": None,
                "response_id": None,
                "instruction_id": self.source.instruction_id,
                "catalog_id": self.source.catalog.catalog_id,
                "profile_ref": f"{self.prof_snap['profile_id']}:v{self.prof_snap['revision']}",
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
                "max_output_tokens": self.max_output_tokens,
                "output_utilization_pct": None,
                "cost_usd": None,
                "model_mismatch": False,
                "input_context": err_ctx,
            }
            qrec.invocations.append(inv_fail)
            qrec.context_records.append({"invocation_index": inv_idx, **err_ctx})
            qrec.activity.append(inv_fail)
            qrec.emit(
                "provider_failed",
                elapsed_ms=self._ms(),
                invocation_index=inv_idx,
                payload={
                    "error_code": exc.code,
                    "error": err_msg,
                    "elapsed_ms": err_ms,
                    "uncertain_charge": exc.uncertain_charge,
                },
            )

        if self.cancel_ev.is_set():
            return self.finalize(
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
                    **self._calc_fields(),
                },
            )

        http_code = (
            429
            if exc.code == "provider_rate_limited"
            else (400 if exc.code == "context_overflow" else 502)
        )
        status_val = "partial" if self._has_evidence() else "error"
        return self.finalize(
            http_code,
            status_val=status_val,
            termination_val=exc.code,
            terminal_event_type="question_failed",
            err_msg=err_msg,
            incomplete_val=True,
            payload_body={
                "ok": False,
                "status": status_val,
                "termination": exc.code,
                "error_code": exc.code,
                "error": err_msg,
                **self._calc_fields(),
            },
        )

    def _finalize_blocked(self, blocked: tuple[str, str], inv_idx: int) -> Result:
        code, msg = blocked
        with self._lock:
            self.qrec.requests.append(blocked_request_record(self.request_meta(inv_idx), code))
            self.qrec.emit("sharing_blocked", elapsed_ms=self._ms(), invocation_index=inv_idx,
                           payload={"error_code": code, "note": "No provider call was made."})
        status_val = "partial" if self._has_evidence() else "error"
        return self.finalize(
            403,
            status_val=status_val,
            termination_val=code,
            terminal_event_type="question_failed",
            err_msg=msg,
            incomplete_val=True,
            payload_body={"ok": False, "status": status_val, "termination": code,
                          "error_code": code, "error": msg, **self._calc_fields()},
        )

    # ------------------------------------------------------------------ step 2: record
    def record_turn(
        self,
        turn: Any,
        inv_idx: int,
        sent_inter_asst: list[dict[str, Any]],
        sent_inter_tool: list[dict[str, Any]],
        inv_started_utc: str,
    ) -> None:
        """Account usage once and record the invocation and ``provider_completed`` event."""
        ctrl = self.ctrl
        qrec = self.qrec
        self.actual_model = turn.model
        self.last_identity_status = classify_model_identity(self.model_id, self.actual_model)
        self.turn_elapsed_s += turn.elapsed_s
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
            self.turn_prompt_tokens += pt
        if ct is not None:
            self.turn_completion_tokens += ct
        self._usage = {"pt": pt, "ct": ct, "rt": rt, "nrt": nrt, "util_pct": util_pct}

        with self._lock:
            led = ctrl._active_ledger_locked()
            was_stopped_in_flight = qrec.stop_requested or self.cancel_ev.is_set()
            if was_stopped_in_flight and led.unobserved_in_flight_calls > 0:
                led.unobserved_in_flight_calls -= 1
            led.record_call(
                prompt_tokens=pt,
                completion_tokens=ct,
                reasoning_tokens=rt,
                cost_usd=turn.cost_usd,
            )
            if turn.cost_usd is None:
                self.turn_cost_usd = None
                ctrl._unknown_charge_advisory = True
                ctrl._unknown_charge_reason = (
                    "OpenRouter response omitted usage.cost (advisory notice; "
                    "does not block further requests)."
                )
            elif self.turn_cost_usd is not None:
                self.turn_cost_usd += turn.cost_usd

        if self._current_request is not None:
            with self._lock:
                settle_request(self._current_request, "returned", usage=turn.usage)
        self._response_rec = self._record_response(turn, inv_idx)
        finish_reason = (turn.finish_reason or "").strip().lower()
        self._finish_reason = finish_reason
        call_input_ctx = self._context(sent_inter_asst, sent_inter_tool, pt)
        model_mismatch = self.last_identity_status == "mismatch"
        params_sent: dict[str, Any] = {
            "model": self.model_id,
            "max_tokens": self.max_output_tokens,
            "temperature": 0.2,
            "tool_choice": "auto",
            "stream": False,
        }
        params_omitted: list[str] = []
        if self.reasoning_effort is not None:
            params_sent["reasoning"] = {"effort": self.reasoning_effort}
        else:
            params_omitted.append("reasoning")

        inv_entry = {
            "kind": "provider",
            "invocation_index": inv_idx,
            **ctrl._executor_fields(),
            "gateway": "openrouter",
            "requested_model": self.model_id,
            "provider_reported_model": self.actual_model,
            "actual_model": self.actual_model,
            "model": self.actual_model,
            "model_identity_status": self.last_identity_status,
            "model_metadata_malformed": bool(turn.model_metadata_malformed),
            "upstream_provider": turn.provider_name,
            "response_id": turn.response_id,
            "instruction_id": self.source.instruction_id,
            "catalog_id": self.source.catalog.catalog_id,
            "profile_ref": f"{self.prof_snap['profile_id']}:v{self.prof_snap['revision']}",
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
            "max_output_tokens": self.max_output_tokens,
            "output_utilization_pct": util_pct,
            "cost_usd": turn.cost_usd,
            "model_mismatch": model_mismatch,
            "input_context": call_input_ctx,
        }
        with self._lock:
            qrec.invocations.append(inv_entry)
            qrec.context_records.append({"invocation_index": inv_idx, **call_input_ctx})
            qrec.activity.append(inv_entry)
            qrec.emit(
                "provider_completed",
                elapsed_ms=self._ms(),
                invocation_index=inv_idx,
                payload={
                    "requested_model": self.model_id,
                    "provider_reported_model": self.actual_model,
                    "actual_model": self.actual_model,
                    "model_identity_status": self.last_identity_status,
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

    # ------------------------------------------------------------------ step 3: terminate
    def _usage_block(self, *, full: bool) -> dict[str, Any]:
        u = self._usage
        block: dict[str, Any] = {
            "prompt_tokens": self.turn_prompt_tokens,
            "completion_tokens": self.turn_completion_tokens,
        }
        if full:
            block.update({
                "reasoning_tokens": u["rt"],
                "non_reasoning_completion_tokens": u["nrt"],
                "max_output_tokens": self.max_output_tokens,
                "output_utilization_pct": u["util_pct"],
            })
        block["cost_usd"] = self.turn_cost_usd
        block["elapsed_ms"] = round(self.turn_elapsed_s * 1000.0, 1)
        return block

    def terminate(self, turn: Any, inv_idx: int) -> Result | None:
        """Return a finalized result if this turn ends the question, else ``None``."""
        qrec = self.qrec
        finish_reason = self._finish_reason
        u = self._usage

        # If Stop fired while this provider call was in flight: record accounting
        # adjustment separately and NEVER resurrect assistant text or dispatch tools (C06)
        if self.cancel_ev.is_set() or qrec.stop_requested:
            adj = {
                "ts_utc": utc_now_iso(),
                "invocation_index": inv_idx,
                "note": "In-flight provider call settled after Stop; response discarded.",
                "prompt_tokens": u["pt"],
                "completion_tokens": u["ct"],
                "reasoning_tokens": u["rt"],
                "cost_usd": turn.cost_usd,
            }
            with self._lock:
                if self._current_request is not None:
                    settle_request(self._current_request, "returned_after_stop",
                                   note="Response arrived after Stop and was discarded.")
                qrec.accounting_adjustments.append(adj)
                qrec.emit(
                    "accounting_adjustment",
                    elapsed_ms=self._ms(),
                    invocation_index=inv_idx,
                    payload=adj,
                )
            return self.finalize(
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
                    **self._calc_fields(),
                },
            )

        # Unexpected provider model substitution check (AD-04, C04)
        if self.last_identity_status == "mismatch":
            mm_msg = (
                f"Unexpected model mismatch: requested {self.model_id!r}, but provider "
                f"returned {self.actual_model!r}. Execution halted without changing your "
                "selected profile; review the returned model before continuing."
            )
            with self._lock:
                qrec.emit(
                    "provider_failed",
                    elapsed_ms=self._ms(),
                    invocation_index=inv_idx,
                    payload={
                        "error_code": "model_mismatch",
                        "requested_model": self.model_id,
                        "actual_model": self.actual_model,
                    },
                )
            status_val = "partial" if self._has_evidence() else "error"
            return self.finalize(
                200 if self._has_evidence() else 502,
                status_val=status_val,
                termination_val="model_mismatch",
                terminal_event_type="question_failed",
                err_msg=mm_msg,
                incomplete_val=True,
                payload_body={
                    "ok": False,
                    "status": status_val,
                    "termination": "model_mismatch",
                    "error_code": "model_mismatch",
                    "error": mm_msg,
                    "text": mm_msg,
                    **self._calc_fields(),
                },
            )

        # Explicit termination checks (WB-11 / 2B.1)
        if finish_reason == "error" or turn.choice_error:
            err_detail = turn.choice_error or "OpenRouter terminated with an error."
            if qrec.calculations:
                return self.finalize(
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
                            turn.text or "Provider terminated with an error after calculations."
                        ),
                        "calculations": copy.deepcopy(qrec.calculations),
                        "has_new_calculation": True,
                        "active_calculation_id": self._last_calc_id(),
                        "model": self.actual_model,
                    },
                )
            return self.finalize(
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
                    "model": self.actual_model,
                },
            )

        if finish_reason in ("content_filter", "refusal"):
            ref_msg = turn.text or "The model or provider declined or filtered this response."
            self._describe_response(ref_msg, None, "Refusal: shown, not added to history.")
            return self.finalize(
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
                    **self._calc_fields(),
                },
            )

        if finish_reason == "length":
            self._describe_response(turn.text or None, None,
                                    "Truncated reply: shown as partial, not added to history.")
            trunc_notice = _build_truncation_notice(
                max_output_tokens=self.max_output_tokens,
                completion_tokens=u["ct"],
                utilization_pct=u["util_pct"],
                reasoning_tokens=u["rt"],
                non_reasoning_tokens=u["nrt"],
                reasoning_effort=self.reasoning_effort,
                evidence_note=self._evidence_note(),
            )
            return self.finalize(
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
                        "max_output_tokens": self.max_output_tokens,
                        "completion_tokens": u["ct"],
                        "output_utilization_pct": u["util_pct"],
                        "reasoning_tokens": u["rt"],
                        "non_reasoning_completion_tokens": u["nrt"],
                        "reasoning_effort": self.reasoning_effort,
                    },
                    "text": (
                        turn.text
                        or "The model reached its output token limit before writing text."
                    ),
                    **self._calc_fields(),
                    "usage": self._usage_block(full=True),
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
                self._describe_response(None, None, "No visible text remained after the "
                                        "control marker; not shown as an answer and excluded "
                                        "from later history.")
                return self.finalize_empty_reply()
            reply_text, intent_rec = classify_completed_reply(turn.text or "")
            sig = intent_rec.get("intent_signal") or {}
            self._describe_response(
                reply_text, reply_text,
                None if sig.get("status") == "absent"
                else "Inline intent suffix removed for display and history; the original reply "
                "is kept unchanged." if sig.get("placement") == "inline_suffix"
                else "Intent marker line removed for display and history.")
            is_clarify = intent_rec["intent"] == "clarification"
            status_val = "clarification_needed" if is_clarify else "answer_ready"
            return self.finalize(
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
                    **self._calc_fields(),
                    "usage": self._usage_block(full=True),
                },
            )
        return None

    def _describe_response(self, display: str | None, history: str | None,
                           transformation: str | None) -> None:
        rec = self._response_rec
        if rec is None:
            return
        with self._lock:
            rec["display_text"] = None if display is None else redact_text(
                display, api_key=self.api_key)
            rec["history_text"] = None if history is None else redact_text(
                history, api_key=self.api_key)
            if transformation:
                rec["transformations"].append(transformation)

    # ------------------------------------------------------------------ step 4: tools
    def dispatch_tools(self, turn: Any, inv_idx: int) -> Result | None:
        """Execute requested tools through the frozen catalog; ``None`` continues the loop."""
        self._describe_response(
            None, None,
            "Accompanied tool requests: not displayed as a reply; sent back unchanged with the "
            "tool results in this question's later model calls only."
            if (self._response_rec or {}).get("original", {}).get("text") else None)
        self.turn_messages.append(turn.assistant_message)
        self.inter_asst_msgs.append(turn.assistant_message)
        self._batch_failures = {}
        for tc in turn.tool_calls:
            if self.cancel_ev.is_set():
                break
            done = self._dispatch_one(tc, inv_idx)
            if done is not None:
                return done
        if self.cancel_ev.is_set():
            return None  # Stop has priority; the loop finalizes as stopped
        return self._evaluate_repeat_guard(inv_idx)

    def _send_tool_message(self, call_id: str, payload: dict[str, Any]) -> None:
        tool_wire_msg = {
            "role": "tool",
            "tool_call_id": call_id,
            "content": json.dumps(payload, allow_nan=False),
        }
        self.turn_messages.append(tool_wire_msg)
        self.inter_tool_msgs.append(tool_wire_msg)

    def _dispatch_one(self, tc: Any, inv_idx: int) -> Result | None:
        ctrl = self.ctrl
        qrec = self.qrec
        catalog = self.source.catalog
        with self._lock:
            qrec.emit(
                "tool_requested",
                elapsed_ms=self._ms(),
                invocation_index=inv_idx,
                call_id=tc.call_id,
                payload={"tool": tc.name},
            )

        if self.tool_calls_used >= self.max_tool_calls:
            err_payload = {
                "error": (
                    f"Per-question tool attempt limit ({self.max_tool_calls}) reached; "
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
                api_key=self.api_key,
                arg_rules=self._arg_rules,
            )
            with self._lock:
                qrec.attempts.append(skipped_attempt)
                qrec.limit_notice = (
                    f"Reached the per-question tool attempt limit "
                    f"({self.tool_calls_used} of {self.max_tool_calls} tool attempts used); "
                    "additional requested calls were skipped."
                )
                qrec.emit(
                    "tool_rejected",
                    elapsed_ms=self._ms(),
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
            self.turn_messages.append(tool_wire_msg)
            self.inter_tool_msgs.append(tool_wire_msg)
            self._keep_tool(tc, inv_idx, skipped_attempt, err_payload, [], None)
            return None

        self.tool_calls_used += 1
        att_idx = len(qrec.attempts) + 1
        t_tool0 = time.perf_counter()
        spec = catalog.get(tc.name)
        evidence: dict[str, Any] | None = None
        inspection: dict[str, Any] | None = None
        proposal: dict[str, Any] | None = None
        operation: dict[str, Any] | None = None
        converted: list[dict[str, Any]] = []
        if tc.parse_error:
            ok = False
            tool_result: dict[str, Any] = {"error": tc.parse_error}
            summary = "Invalid JSON tool arguments"
        elif spec is None:
            # Fail closed: names outside this source's frozen catalog never execute.
            ok = False
            tool_result = {"error": f"Tool {tc.name!r} is not allowed in read-only mode."}
            summary = f"Blocked unknown tool {tc.name}"
            with self._lock:
                if ctrl._conv is not None:
                    ctrl._conv.denied_actions.append({
                        "ts_utc": utc_now_iso(),
                        "request_id": self.req_id,
                        "tool": tc.name,
                        "reason": "tool_not_in_read_only_allowlist",
                    })
        else:
            with self._lock:
                qrec.emit(
                    "tool_started",
                    elapsed_ms=self._ms(),
                    invocation_index=inv_idx,
                    attempt_index=att_idx,
                    call_id=tc.call_id,
                    payload={"tool": tc.name},
                )
            with conversions() as converted:
                res = self._execute(spec, tc, inv_idx, att_idx)
            ok, tool_result, summary = res.ok, res.payload, res.summary
            evidence, inspection = res.evidence, res.inspection
            proposal = res.proposal if ok else None
            operation = res.operation
            if inspection is not None and ok:
                iid = self._next_inspection_id()
                inspection = {"inspection_id": iid, **inspection}
                tool_result = {**tool_result, "inspection_id": iid}
            if proposal is not None:
                apid = f"aprop-{secrets.token_hex(5)}"
                proposal = {"proposal_id": apid, **proposal}
                tool_result = {**tool_result, "proposal_id": apid}
        t_tool_ms = round((time.perf_counter() - t_tool0) * 1000.0, 2)

        target_desc = ""
        if isinstance(tc.arguments, dict) and spec is not None:
            target_desc = spec.target_desc(tc.arguments)
        calc_id = evidence["id"] if (ok and evidence is not None) else None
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
            api_key=self.api_key,
            arg_rules=self._arg_rules,
        )
        if proposal is not None:
            att_record["proposal_id"] = proposal["proposal_id"]
        if inspection is not None and ok:
            att_record["inspection_id"] = inspection["inspection_id"]
            att_record["resolution"] = copy.deepcopy(inspection.get("resolution"))
        elif not ok and isinstance(tool_result.get("outcome"), str):
            att_record["outcome"] = tool_result["outcome"]
            for key, src_key in (("candidate_ids", "candidates"),
                                 ("suggestion_ids", "suggestions")):
                items = tool_result.get(src_key)
                if isinstance(items, list):
                    att_record[key] = [str(x["id"]) for x in items
                                       if isinstance(x, dict) and "id" in x]
        with self._lock:
            if operation is not None:
                self._record_operation(tc, inv_idx, att_idx, spec, operation, t_tool_ms)
                att_record["native_operation_id"] = qrec.operations[-1]["native_operation_id"]
            qrec.attempts.append(att_record)
            act = {
                "kind": "tool",
                "invocation_index": inv_idx,
                "attempt_index": att_idx,
                "tool": tc.name,
                "description": att_record["summary"],
                "target": att_record["target"],
                "ok": ok,
                "outcome": "ok" if ok else "rejected",
                "elapsed_ms": t_tool_ms,
                "calculation_id": calc_id,
            }
            if inspection is not None and ok:
                act["inspection_id"] = inspection["inspection_id"]
            qrec.activity.append(act)
            if proposal is not None:
                act["proposal_id"] = proposal["proposal_id"]
            if ok:
                self._record_success(tc, inv_idx, att_idx, att_record, summary, t_tool_ms,
                                     calc_id, evidence, inspection)
                if proposal is not None:
                    self._record_proposal(tc, inv_idx, att_idx, proposal)
            else:
                qrec.emit(
                    "tool_rejected",
                    elapsed_ms=self._ms(),
                    invocation_index=inv_idx,
                    attempt_index=att_idx,
                    call_id=tc.call_id,
                    payload={
                        "tool": tc.name,
                        "error": att_record["result_lines"][0].removeprefix(
                            "Validation error: ") if att_record["result_lines"] else "",
                        "unknown_keys": att_record["unknown_keys"],
                        "elapsed_ms": t_tool_ms,
                        **(
                            {"outcome": tool_result["outcome"]}
                            if isinstance(tool_result.get("outcome"), str)
                            else {}
                        ),
                    },
                )

        self._keep_tool(tc, inv_idx, att_record, tool_result, converted,
                        spec.version if spec is not None else None, proposal)
        self._send_tool_message(tc.call_id, tool_result)
        if self.source.kind == "import":
            self._queue_share(f"tool_result:{tc.name}")
            if inspection is not None and ok:
                self._pending_ids.update(str(i) for i in inspection.get("matched_ids", []))
        if not ok:
            self._note_failure(tc, att_record, tool_result)
        return None

    def _execute(self, spec: Any, tc: Any, inv_idx: int, att_idx: int) -> Any:
        """Run one validated tool; a scoped operation needs its authorization now (3B)."""
        ctrl = self.ctrl
        if spec.authority_class != "owner_scoped_operation":
            return spec.execute(self.source, tc.arguments, self._next_calc_id)
        with self._lock:
            problem = ctrl._engineering_problem_locked(ctrl._conv, self.source) if (
                ctrl._conv is not None and ctrl._conv.conversation_id == self.conversation_id
            ) else ("conversation_replaced", "This assistant conversation is no longer active.")
            if problem is not None and ctrl._conv is not None:
                ctrl._conv.denied_actions.append({
                    "ts_utc": utc_now_iso(), "request_id": self.req_id, "tool": tc.name,
                    "reason": problem[0]})
        if problem is not None:
            return ToolResult(
                ok=False, summary=f"{tc.name} refused: {problem[0]}",
                payload={"outcome": "refused", "error_code": problem[0], "error": problem[1]},
                operation={"tool": tc.name, "outcome": "refused", "error_code": problem[0],
                           "error": problem[1], "result": None})
        who = {"kind": "assistant", "conversation_id": self.conversation_id,
               "question_id": self.req_id, "attempt_index": att_idx,
               "invocation_index": inv_idx, "call_id": tc.call_id,
               "catalog_id": self.source.catalog.catalog_id, "tool_version": spec.version}
        run = self.source.operations
        ctx = dataclasses.replace(self.source, operations=lambda n, a: run(n, a, who))
        return spec.execute(ctx, tc.arguments, self._next_calc_id)

    def _record_operation(self, tc: Any, inv_idx: int, att_idx: int, spec: Any,
                          operation: dict[str, Any], elapsed_ms: float) -> None:
        """Keep one native operation, done or refused (caller holds the lock)."""
        ident = self.source.identity
        rec = {
            "native_operation_id": f"nop-{secrets.token_hex(5)}", **copy.deepcopy(operation),
            "tool_version": spec.version, "catalog_id": self.source.catalog.catalog_id,
            "study_key": ident.get("study_key"), "study_revision": ident.get("revision"),
            "arguments": copy.deepcopy(tc.arguments) if isinstance(tc.arguments, dict) else None,
            "authorization": {"kind": "owner_scoped_session",
                              "grants": copy.deepcopy(ident.get("grants"))},
            "computed_by": "ThermalFEA", "elapsed_ms": elapsed_ms, "ts_utc": utc_now_iso(),
            "source_question_id": self.req_id, "source_question_order": self.qrec.order,
            "source_attempt_index": att_idx, "source_invocation_index": inv_idx,
            "call_id": tc.call_id,
        }
        self.qrec.operations.append(rec)

    def _record_success(
        self,
        tc: Any,
        inv_idx: int,
        att_idx: int,
        att_record: dict[str, Any],
        summary: str,
        t_tool_ms: float,
        calc_id: str | None,
        evidence: dict[str, Any] | None,
        inspection: dict[str, Any] | None,
    ) -> None:
        """Emit validated/completed/evidence events (caller holds the lock)."""
        qrec = self.qrec
        qrec.emit(
            "tool_validated",
            elapsed_ms=self._ms(),
            invocation_index=inv_idx,
            attempt_index=att_idx,
            call_id=tc.call_id,
            payload={"tool": tc.name, "submitted_args": att_record["submitted_args"]},
        )
        completed_payload: dict[str, Any] = {
            "tool": tc.name,
            "summary": summary,
            "elapsed_ms": t_tool_ms,
            "result_lines": att_record["result_lines"],
        }
        if inspection is not None:
            completed_payload["inspection_id"] = inspection["inspection_id"]
            completed_payload["resolution"] = copy.deepcopy(inspection.get("resolution"))
        qrec.emit(
            "tool_completed",
            elapsed_ms=self._ms(),
            invocation_index=inv_idx,
            attempt_index=att_idx,
            call_id=tc.call_id,
            calculation_id=calc_id,
            payload=completed_payload,
        )
        if evidence is not None:
            ev_copy = copy.deepcopy(evidence)
            ev_copy["sourceQuestionId"] = self.req_id
            ev_copy["sourceQuestionOrder"] = qrec.order
            ev_copy["sourceAttemptIndex"] = att_idx
            qrec.calculations.append(ev_copy)
            if self.ctrl._conv is not None:
                self.ctrl._conv.evidence_by_id[ev_copy["id"]] = ev_copy
            qrec.emit(
                "evidence_recorded",
                elapsed_ms=self._ms(),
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
        if inspection is not None:
            rec = copy.deepcopy(inspection)
            rec["source_question_id"] = self.req_id
            rec["source_question_order"] = qrec.order
            rec["source_attempt_index"] = att_idx
            rec["source_invocation_index"] = inv_idx  # 2C.2A.2: origin call for traceability
            qrec.inspections.append(rec)
            qrec.emit(
                "evidence_recorded",
                elapsed_ms=self._ms(),
                invocation_index=inv_idx,
                attempt_index=att_idx,
                call_id=tc.call_id,
                payload={
                    "evidence_type": "inspection",
                    "inspection_id": rec["inspection_id"],
                    "tool": rec["tool"],
                    "matched_ids": rec.get("matched_ids", []),
                    "complete": rec.get("complete"),
                    # 2C.2A.2: the originating snapshot, for labels on older evidence.
                    "source_snapshot_id": (rec.get("source") or {}).get("snapshot_id"),
                    "source_revision": (rec.get("source") or {}).get("revision"),
                },
            )

    def _record_proposal(self, tc: Any, inv_idx: int, att_idx: int,
                         proposal: dict[str, Any]) -> None:
        """Keep one proposal record (caller holds the lock). Nothing is applied here."""
        rec = copy.deepcopy(proposal)
        rec["source_question_id"] = self.req_id
        rec["source_question_order"] = self.qrec.order
        rec["source_attempt_index"] = att_idx
        rec["source_invocation_index"] = inv_idx
        rec["call_id"] = tc.call_id
        self.qrec.proposals.append(rec)
        if self.ctrl._conv is not None:
            self.ctrl._conv.proposals_by_id[rec["proposal_id"]] = rec
        self.qrec.emit(
            "proposal_recorded",
            elapsed_ms=self._ms(),
            invocation_index=inv_idx,
            attempt_index=att_idx,
            call_id=tc.call_id,
            payload={"proposal_id": rec["proposal_id"], "tool": rec.get("tool"),
                     "study_key": rec.get("study_key"), "applied": False},
        )

    @staticmethod
    def _comparison_key(tc: Any, tool_result: dict[str, Any]) -> str:
        """In-memory equality key for one failed decision (never stored or displayed).

        Built before any presentation sanitization from the tool name, the complete typed
        arguments (sorted keys, case and types preserved) and a stable failure category.
        Call IDs, timing, error prose and display abbreviations are not part of it.
        Unparseable arguments compare by their exact raw text, in memory only.
        """
        if isinstance(tool_result.get("outcome"), str):
            category = tool_result["outcome"]
        elif tc.parse_error:
            category = "unparseable_arguments"
        else:
            category = "rejected"
        if tc.parse_error or not isinstance(tc.arguments, dict):
            args_key: Any = ["raw", str(getattr(tc, "raw_arguments", ""))]
        else:
            try:
                args_key = ["typed", canonical(tc.arguments)]
            except Exception:  # noqa: BLE001 (non-finite or odd values: compare raw text)
                args_key = ["raw", str(getattr(tc, "raw_arguments", ""))]
        return json.dumps([str(tc.name), args_key, category], ensure_ascii=False)

    def _note_failure(
        self, tc: Any, att_record: dict[str, Any], tool_result: dict[str, Any]
    ) -> None:
        """Group this batch's failed attempts by comparison key (identical siblings share)."""
        key = self._comparison_key(tc, tool_result)
        entry = self._batch_failures.setdefault(key, {
            "tool": att_record["tool"],
            "target": att_record.get("target") or "",
            "failure_category": (
                tool_result["outcome"] if isinstance(tool_result.get("outcome"), str)
                else ("unparseable_arguments" if tc.parse_error else "rejected")
            ),
            "attempt_indexes": [],
        })
        entry["attempt_indexes"].append(att_record["attempt_index"])

    def _has_evidence(self) -> bool:
        return bool(self.qrec.calculations or self.qrec.inspections)

    def _evidence_note(self) -> str:
        """Plain statement of what this question recorded (replaces a blanket notice)."""
        counts = (("calculation", len(self.qrec.calculations)),
                  ("inspection", len(self.qrec.inspections)),
                  ("proposal", len(self.qrec.proposals)),
                  ("study operation", sum(
                      op.get("outcome") == "completed" for op in self.qrec.operations)))
        parts = [f"{n} {what}{'s' if n != 1 else ''}" for what, n in counts if n]
        if not parts:
            return "No calculations or inspections were recorded for this question."
        verb = "were" if sum(n for _what, n in counts) > 1 else "was"
        return f"{' and '.join(parts)} from this question {verb} kept."

    def _evaluate_repeat_guard(self, inv_idx: int) -> Result | None:
        """Repeated-failure guard over model decisions (2C.2A; replaces the C11 rule).

        Each provider invocation is one decision. A failed request signature counts at most
        once per decision, and only continues a streak when the same signature also failed
        in the immediately preceding decision, whose rejection was delivered in this
        decision's request. A signature absent from a decision resets. Signatures are
        independent, so sibling successes cannot mask a recurring failure and distinct
        targets never combine. Evaluated after the admitted batch has been accounted.
        """
        new_streaks: dict[str, dict[str, Any]] = {}
        for key, entry in self._batch_failures.items():
            prev = self._streaks.get(key)
            if prev is not None and prev["last_invocation"] == inv_idx - 1:
                streak = {**prev, "count": prev["count"] + 1,
                          "rounds": prev["rounds"] + [inv_idx],
                          "attempt_indexes": prev["attempt_indexes"] + entry["attempt_indexes"]}
            else:
                streak = {**entry, "count": 1, "rounds": [inv_idx],
                          "attempt_indexes": list(entry["attempt_indexes"])}
            streak["last_invocation"] = inv_idx
            new_streaks[key] = streak
        self._streaks = new_streaks
        self._batch_failures = {}
        tripped = [s for s in new_streaks.values() if s["count"] >= self.repeat_guard]
        if not tripped:
            return None
        qrec = self.qrec
        unsent = [a["attempt_index"] for a in qrec.attempts
                  if int(a.get("invocation_index") or 0) == inv_idx]
        first = tripped[0]
        record = {
            "schema": "workbench-repeat-guard/1",
            "threshold": self.repeat_guard,
            "observed_count": first["count"],
            "reason": "same_request_failed_in_consecutive_model_calls",
            "signatures": [
                {"tool": s["tool"], "target": s["target"],
                 "failure_category": s["failure_category"], "observed_count": s["count"],
                 "rounds": s["rounds"], "attempt_indexes": s["attempt_indexes"]}
                for s in tripped
            ],
            "unsent_feedback_attempt_indexes": unsent,
            "unsent_feedback_note": (
                "The results of the final model call's tool requests were recorded but not "
                "sent to the model, because the guard stopped before another model call."
            ),
        }
        self.guard_record = record
        rounds = ", ".join(f"#{r}" for r in first["rounds"])
        target = f" ({first['target']})" if first["target"] else ""
        cat = ("" if first["failure_category"] == "rejected"
               else f" ({first['failure_category']})")
        guard_note = (
            f"Stopped by the repeated-failure guard: the same {first['tool']} request"
            f"{target} was rejected{cat} in {first['count']} "
            f"consecutive model calls ({rounds}); the threshold is {self.repeat_guard}. "
            "The model received the earlier rejections; the last results were not sent. "
            f"{self._evidence_note()} No automatic retry was made."
        )
        has_ev = self._has_evidence()
        status_val = "partial" if has_ev else "error"
        return self.finalize(
            200,
            status_val=status_val,
            termination_val="repeated_failure_guard",
            terminal_event_type="question_partial" if has_ev else "question_failed",
            err_msg=guard_note,
            incomplete_val=True,
            limit_note=guard_note,
            payload_body={
                "ok": has_ev,
                "status": status_val,
                "termination": "repeated_failure_guard",
                "error_code": "repeated_failure_guard",
                "error": guard_note,
                "limit_notice": guard_note,
                "text": guard_note,
                "repeat_guard": copy.deepcopy(record),
                **self._calc_fields(),
            },
        )

    # ------------------------------------------------------------------ step 5: finalize
    def finalize_limit(self) -> Result:
        """The loop exhausted ``max_provider_calls`` without final text."""
        qrec = self.qrec
        limit_note = (
            f"Stopped at the per-question model-call limit "
            f"({self.provider_calls_used} of {self.max_provider_calls} model calls used). "
            f"{self._evidence_note()} Ask a follow-up or adjust the active "
            "profile's model-call limit in Agent Inspector."
        )
        if self._has_evidence():
            return self.finalize(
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
                    "active_calculation_id": self._last_calc_id(),
                    "model": self.actual_model,
                    "usage": self._usage_block(full=False),
                },
            )
        return self.finalize(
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
                "model": self.actual_model,
            },
        )

    def finalize_context_exhausted(self, cap: dict[str, Any], est: dict[str, Any]) -> Result:
        """WB-42: a follow-up call would exceed the configured context capacity.

        Nothing is dispatched. Completed calls, tool evidence and usage stay recorded.
        """
        note = (
            f"The next model call was not sent: {cap['note']} "
            f"{self.provider_calls_used} model call(s) completed. {self._evidence_note()} "
            "Nothing was truncated or retried; raise the profile's context capacity, narrow "
            "the history or context policy, or ask a narrower follow-up."
        )
        self.qrec.emit("context_capacity_exhausted", elapsed_ms=self._ms(),
                       invocation_index=self.provider_calls_used + 1,
                       payload={"capacity": cap, "estimated_total_bytes": est["total_bytes"],
                                "context_block": est.get("context_block")})
        has_ev = self._has_evidence()
        status_val = "partial" if has_ev else "error"
        return self.finalize(
            200,
            status_val=status_val,
            termination_val="context_budget_exceeded",
            terminal_event_type="question_partial" if has_ev else "question_failed",
            err_msg=note,
            incomplete_val=True,
            limit_note=note,
            payload_body={
                "ok": has_ev,
                "status": status_val,
                "termination": "context_budget_exceeded",
                "error_code": "context_budget_exceeded",
                "error": note,
                "limit_notice": note,
                "capacity": cap,
                **self._calc_fields(),
                "model": self.actual_model,
            },
        )

    def finalize_empty_reply(self) -> Result:
        """WB-27: no visible reply text after control metadata; record as incomplete."""
        diag = (
            "The model finished without any visible reply text (empty, whitespace or only "
            "a control marker). No answer or clarification was recorded and nothing from "
            "this reply is reused as conversation history."
        )
        has_calc = self._has_evidence()
        status_val = "partial" if has_calc else "error"
        return self.finalize(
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
                **self._calc_fields(),
            },
        )

    def finalize(
        self,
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
    ) -> Result:
        """Write the single terminal event, the immutable trace and the response."""
        ctrl = self.ctrl
        qrec = self.qrec
        self._keep("end", status=status_val, termination=termination_val, error=err_msg,
                   invocations=self.provider_calls_used, tool_calls=self.tool_calls_used,
                   cost_usd=self.turn_cost_usd)
        with self._lock:
            qrec.status = status_val
            qrec.termination = termination_val
            qrec.error = err_msg
            qrec.incomplete = incomplete_val
            qrec.limit_notice = limit_note
            qrec.clarification = is_clarification
            qrec.intent = copy.deepcopy(
                intent_record if intent_record is not None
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
                    f"Per-question tool attempt limit ({self.max_tool_calls}) reached; "
                    f"{skipped_n} additional tool call(s) were skipped without executing."
                )
            terminal_payload: dict[str, Any] = {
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
            }
            if qrec.inspections:
                terminal_payload["inspections_count"] = len(qrec.inspections)
            if self.guard_record is not None:
                terminal_payload["repeat_guard"] = copy.deepcopy(self.guard_record)
            qrec.emit(
                terminal_event_type,
                elapsed_ms=self._ms(),
                payload=terminal_payload,
                is_terminal=True,
            )
            trace = summarize_question_trace(
                request_id=self.req_id,
                question=self.q_clean,
                attached_objects=self.refs_list,
                wall=self.source.wall or {},
                status=status_val,
                termination=termination_val,
                error_message=err_msg,
                incomplete=incomplete_val,
                question_elapsed_ms=self._ms(),
                max_provider_calls=self.max_provider_calls,
                max_tool_calls=self.max_tool_calls,
                repeated_failure_guard=self.repeat_guard,
                invocations=copy.deepcopy(qrec.invocations),
                attempts=copy.deepcopy(qrec.attempts),
                limit_notice=eff_limit_note,
                profile_snapshot=copy.deepcopy(self.prof_snap),
                history_projection=copy.deepcopy(self.history_projection),
                events=copy.deepcopy(qrec.events),
            )
            trace.update(_intent_view(qrec))
            if self.guard_record is not None:
                trace["repeat_guard"] = copy.deepcopy(self.guard_record)
            if self.source.kind == "import":
                # 2C.2A: no wall labels on imported sources.
                trace["source_kind"] = "import"
                trace["model_name"] = str(self.source.identity.get("source_kind") or "import")
                trace["source_revision"] = self.source.revision
            qrec.latest_trace = trace
            out = dict(payload_body)
            out.update(_intent_view(qrec))
            out["request_id"] = self.req_id
            out["conversation_id"] = self.conversation_id
            if qrec.responses:
                out["original_response"] = copy.deepcopy(qrec.responses[-1])
            out["requested_model"] = self.model_id
            out["provider_reported_model"] = self.actual_model
            out["model_identity_status"] = self.last_identity_status
            out["activity"] = copy.deepcopy(qrec.activity)
            if self.source.kind == "import":
                out["inspections"] = copy.deepcopy(qrec.inspections)
                out["source_kind"] = "import"
            if self.source.kind == "engineering":
                out["proposals"] = copy.deepcopy(qrec.proposals)
                out["source_kind"] = "engineering"
                if qrec.operations:
                    out["operations"] = copy.deepcopy(qrec.operations)
            out["trace"] = trace
            out["usage_totals"] = ctrl._usage_summary_locked()
            out["spending"] = ctrl._spending_dict_locked()
            qrec.terminal_status_code = http_code
            qrec.terminal_response = copy.deepcopy(out)
            return http_code, out
