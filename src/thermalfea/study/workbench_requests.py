"""Per-call request records and original replies (2C.2A, AD-17).

Reading order:

1. ``openrouter_adapter.chat_completion`` builds the request body and serializes it once.
   Right before the transport is called it hands that exact body object and its byte
   length to ``on_request``. Nothing else assembles a "display version" of the request.
2. :func:`build_request_record` turns that body into a sanitized, ordered record: messages
   in array order (role, origin, tool-call linkage, evidence IDs, new or repeated), tool
   definitions as their own field, other settings, and exact wire byte counts. Message
   text is stored once per conversation in a :class:`ContentStore` and referenced by ID.
3. :func:`build_response_record` keeps the decoded user-visible reply text exactly as
   returned (before trimming or intent-marker removal) next to the displayed text and the
   text that entered history, with each transformation named.

Never stored: credentials, headers, private reasoning or signature blobs, system prompt
text (version and fingerprint only), unsupported argument values or local paths.
Redaction is applied to text before it is stored and is marked; removed values are not
kept and are never replaced by a fingerprint of a secret.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from .workbench_trace import (
    ArgRules,
    invalid_fragments,
    redact_text,
    safe_arg_value,
    safe_key_name,
    scrub_fragments,
    utc_now_iso,
)

REQUEST_SCHEMA = "workbench-request-record/1"
RESPONSE_SCHEMA = "workbench-response-record/1"
ASSEMBLY_POLICY_VERSION = "workbench-assembly/2c2a"
_OPAQUE_KEYS = ("reasoning_details", "reasoning", "reasoning_content")

__all__ = [
    "ASSEMBLY_POLICY_VERSION",
    "ContentStore",
    "REQUEST_SCHEMA",
    "RESPONSE_SCHEMA",
    "build_request_record",
    "build_response_record",
    "fence_for",
]


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _wire_bytes(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8"))


@dataclass
class ContentStore:
    """Immutable, conversation-scoped safe content entries referenced by request records."""

    entries: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Entry IDs that appeared in any earlier call of this conversation.
    seen: set[str] = field(default_factory=set)

    def add(self, kind: str, role: str, text: str | None, *, meta: dict[str, Any] | None = None,
            first_seen: dict[str, Any] | None = None, key_text: str | None = None) -> str:
        basis = key_text if key_text is not None else (text or "")
        eid = "c-" + _sha(f"{kind}\n{role}\n{basis}")[:16]
        if eid not in self.entries:
            self.entries[eid] = {
                "id": eid,
                "kind": kind,
                "role": role,
                "text": text,
                "text_bytes": len(text.encode("utf-8")) if text is not None else None,
                "sha256": _sha(text) if text is not None else None,
                "first_seen": first_seen or {},
                **(meta or {}),
            }
        return eid

    def subset(self, ids: set[str]) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in sorted(self.entries.items()) if k in ids}


def _safe_call(tc: dict[str, Any], rules: ArgRules, api_key: str | None) -> dict[str, Any]:
    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
    name = str(fn.get("name") or "")
    raw = fn.get("arguments")
    out: dict[str, Any] = {"call_id": str(tc.get("id") or ""),
                           "tool": safe_key_name(name) if name in rules else "<unlisted tool>"}
    try:
        parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
    except Exception:  # noqa: BLE001
        out["arguments"] = None
        out["arguments_note"] = "Arguments were not valid JSON (not shown)."
        return out
    if not isinstance(parsed, dict) or name not in rules:
        out["arguments"] = None
        out["arguments_note"] = "Arguments not shown (unsupported tool or non-object)."
        return out
    allowed = rules[name]
    out["arguments"] = {k: safe_arg_value(parsed[k], allowed[k], api_key=api_key)
                        for k in allowed if k in parsed}
    unknown = [safe_key_name(k) for k in sorted(map(str, parsed)) if k not in allowed]
    if unknown:
        out["unsupported_keys"] = unknown
    return out


def _evidence_ids(text: str) -> list[str]:
    try:
        body = json.loads(text)
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(body, dict):
        return []
    return [str(body[k]) for k in ("inspection_id", "calculation_id")
            if isinstance(body.get(k), str)]


def build_request_record(
    body: dict[str, Any],
    body_bytes: int,
    *,
    store: ContentStore,
    meta: dict[str, Any],
    layout: dict[str, Any],
    arg_rules: ArgRules,
    api_key: str | None,
    instruction: dict[str, Any],
) -> dict[str, Any]:
    """Sanitized ordered record of one serialized request (``body`` is what was sent).

    ``layout`` names the history question IDs in order (one user and one assistant
    message each) so every message can state where it came from.
    """
    qid, inv = meta["question_id"], meta["invocation_index"]
    hist_ids: list[str] = list(layout.get("history_question_ids") or [])
    first = {"question_id": qid, "invocation_index": inv}
    msgs = body.get("messages") or []
    call_frags: dict[str, list[str]] = {}
    call_ids_seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    used: list[str] = []
    for i, m in enumerate(msgs):
        role = str(m.get("role") or "")
        content = m.get("content")
        row: dict[str, Any] = {"ordinal": i + 1, "role": role, "bytes": _wire_bytes(m)}
        if i == 0 and role == "system":
            eid = store.add("system_instructions", role, None, key_text=instruction["sha256"],
                            meta={"instruction_id": instruction["instruction_id"],
                                  "instruction_version": instruction.get("version"),
                                  "availability": "withheld",
                                  "note": "System instructions are identified by version and "
                                          "fingerprint only."},
                            first_seen=first)
            row.update(origin="system", availability="withheld")
        elif 1 <= i <= 2 * len(hist_ids):
            hq = hist_ids[(i - 1) // 2]
            text = redact_text(str(content or ""), api_key=api_key)
            eid = store.add("user_message" if role == "user" else "assistant_reply", role,
                            text, first_seen=first)
            row.update(origin="history", source_question_id=hq,
                       availability="redacted" if text != str(content or "") else "included")
        elif role == "user" and layout.get("context_block") and i == 2 * len(hist_ids) + 1:
            text = redact_text(str(content or ""), api_key=api_key)
            eid = store.add("context_block", role, text, first_seen=first)
            row.update(origin="context_block", source_question_id=qid,
                       availability="redacted" if text != str(content or "") else "included",
                       note="Application-supplied directory and retained results for this "
                            "question only; not part of the stored question text.")
        elif role == "user" and i == 2 * len(hist_ids) + 1 + int(bool(layout.get(
                "context_block"))):
            text = redact_text(str(content or ""), api_key=api_key)
            eid = store.add("user_message", role, text, first_seen=first)
            row.update(origin="current_question", source_question_id=qid,
                       availability="redacted" if text != str(content or "") else "included")
        elif role == "assistant":
            calls = [_safe_call(tc, arg_rules, api_key) for tc in m.get("tool_calls") or []
                     if isinstance(tc, dict)]
            for tc in m.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                try:
                    parsed = json.loads(fn.get("arguments") or "{}")
                except Exception:  # noqa: BLE001
                    parsed = None
                frags = invalid_fragments(str(fn.get("name") or ""), parsed, arg_rules)
                if frags:
                    call_frags[str(tc.get("id") or "")] = frags
            visible = content if isinstance(content, str) else (
                "".join(str(b.get("text") or "") for b in content
                        if isinstance(b, dict) and b.get("type") == "text")
                if isinstance(content, list) else "")
            text = redact_text(visible or "", api_key=api_key)
            opaque = sum(_wire_bytes(m[k]) for k in _OPAQUE_KEYS if m.get(k) is not None)
            safe = {"text": text, "tool_calls": calls}
            eid = store.add("assistant_tool_request", role, text,
                            key_text=json.dumps(safe, sort_keys=True, ensure_ascii=False),
                            meta={"tool_calls": calls}, first_seen=first)
            row.update(origin="current_turn", source_question_id=qid,
                       tool_call_ids=[c["call_id"] for c in calls],
                       availability="included")
            call_ids_seen.update(c["call_id"] for c in calls)
            if opaque:
                row["opaque_fields_omitted_bytes"] = opaque
        elif role == "tool":
            tid = str(m.get("tool_call_id") or "")
            raw = str(content or "")
            text = redact_text(scrub_fragments(raw, call_frags.get(tid, [])), api_key=api_key)
            eid = store.add("tool_result", role, text, meta={"tool_call_id": tid},
                            first_seen=first)
            row.update(origin="current_turn", source_question_id=qid, tool_call_id=tid,
                       evidence_ids=_evidence_ids(raw),
                       availability="redacted" if text != raw else "included")
            if tid not in call_ids_seen:
                row["linkage_note"] = "No earlier assistant request in this call carries this ID."
        else:
            text = redact_text(str(content or ""), api_key=api_key)
            eid = store.add("other", role, text, first_seen=first)
            row.update(origin="other", availability="included")
        row["entry_id"] = eid
        row["inclusion"] = "repeated" if eid in store.seen else "new"
        used.append(eid)
        rows.append(row)
    tools_out = []
    for j, t in enumerate(body.get("tools") or []):
        fn = t.get("function") if isinstance(t, dict) else {}
        text = json.dumps(t, ensure_ascii=False, sort_keys=True)
        eid = store.add("tool_definition", "tools", text,
                        meta={"name": str((fn or {}).get("name") or "")}, first_seen=first)
        tools_out.append({"ordinal": j + 1, "name": str((fn or {}).get("name") or ""),
                          "entry_id": eid, "bytes": _wire_bytes(t),
                          "inclusion": "repeated" if eid in store.seen else "new"})
        used.append(eid)
    store.seen.update(used)
    settings = {k: v for k, v in body.items() if k not in ("messages", "tools")}
    return {
        "schema": REQUEST_SCHEMA,
        "request_record_id": f"{qid}:call-{inv}",
        **meta,
        "assembly_policy_version": ASSEMBLY_POLICY_VERSION,
        "instruction": dict(instruction),
        "messages": rows,
        "tools": tools_out,
        "settings": settings,
        "byte_counts": {
            "body_bytes": int(body_bytes),
            "messages_bytes": sum(r["bytes"] for r in rows),
            "tools_bytes": sum(t["bytes"] for t in tools_out),
            "note": "Exact UTF-8 bytes of the serialized request. Stored text may be shorter "
                    "where content is withheld or redacted.",
        },
        "lifecycle": [{"state": "attempted", "at_utc": utc_now_iso()}],
        "state": "attempted",
        "usage": None,
        "unknowns": [
            "Gateway transformations and the provider's internal representation are not "
            "observable; this is the application request as serialized.",
        ],
    }


def blocked_request_record(meta: dict[str, Any], code: str) -> dict[str, Any]:
    """A request that was assembled but blocked before dispatch (its contents were not sent)."""
    return {
        "schema": REQUEST_SCHEMA,
        "request_record_id": f"{meta['question_id']}:call-{meta['invocation_index']}",
        **meta,
        "assembly_policy_version": ASSEMBLY_POLICY_VERSION,
        "messages": [],
        "tools": [],
        "settings": {},
        "byte_counts": None,
        "lifecycle": [{"state": "blocked_before_dispatch", "at_utc": utc_now_iso(),
                       "reason": code}],
        "state": "blocked_before_dispatch",
        "usage": None,
        "note": "Blocked before dispatch: nothing from this request was sent.",
    }


def settle_request(rec: dict[str, Any], state: str, *, usage: dict[str, Any] | None = None,
                   note: str | None = None) -> None:
    """Advance a record's lifecycle (returned, failed, cancelled, receipt_unknown)."""
    entry: dict[str, Any] = {"state": state, "at_utc": utc_now_iso()}
    if note:
        entry["note"] = note
    rec["lifecycle"].append(entry)
    rec["state"] = state
    if usage is not None:
        rec["usage"] = {
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "reasoning_tokens": usage.get("reasoning_tokens"),
            "basis": "provider_reported" if usage.get("prompt_tokens") is not None
            else "unavailable",
        }


def build_response_record(
    *,
    invocation_index: int,
    original: str | None,
    content_kind: str,
    display_text: str | None,
    history_text: str | None,
    transformations: list[str],
    accompanies_tool_requests: bool,
    api_key: str | None,
) -> dict[str, Any]:
    """Original visible reply text beside the displayed and history text (never rebuilt)."""
    if original is None:
        availability, safe = ("absent", None)
    else:
        safe = redact_text(original, api_key=api_key)
        availability = "empty" if original == "" else (
            "redacted" if safe != original else "present")
    return {
        "schema": RESPONSE_SCHEMA,
        "invocation_index": invocation_index,
        "original": {
            "availability": availability,
            "text": safe,
            "bytes": len(original.encode("utf-8")) if original is not None else None,
            "content_kind": content_kind,
            "redaction_note": "A secret-like value was removed before storage; it is not kept."
            if availability == "redacted" else None,
        },
        "display_text": display_text,
        "history_text": history_text,
        "transformations": transformations,
        "accompanies_tool_requests": accompanies_tool_requests,
    }


def fence_for(text: str) -> str:
    """A backtick fence longer than any backtick run in ``text`` (collision-safe)."""
    longest = run = 0
    for ch in text:
        run = run + 1 if ch == "`" else 0
        longest = max(longest, run)
    return "`" * max(3, longest + 1)
