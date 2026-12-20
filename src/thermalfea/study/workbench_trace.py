"""Pure diagnostic, sanitization, recovery-linking, and input-context helpers (2B.2).

All helpers operate strictly on in-memory data captured during one ``ask()`` turn.
They perform zero network calls, zero model invocations, and never retain credentials,
hidden system instructions, or private reasoning text/signatures in diagnostic outputs.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import re
from typing import Any

MAX_PREVIEW_BYTES = 2048
MAX_FIELD_CHARS = 260
EVENT_SCHEMA = "workbench-event/1"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with ``Z`` suffix."""
    return (
        _dt.datetime.now(_dt.UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def make_event_envelope(
    *,
    seq: int,
    event_type: str,
    request_id: str | None,
    elapsed_ms: float,
    payload: dict[str, Any] | None = None,
    invocation_index: int | None = None,
    attempt_index: int | None = None,
    call_id: str | None = None,
    calculation_id: str | None = None,
    links: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one sanitized, immutable server event envelope (AD-07, AD-12)."""
    return {
        "schema": EVENT_SCHEMA,
        "seq": int(seq),
        "ts_utc": utc_now_iso(),
        "elapsed_ms": round(float(elapsed_ms), 1),
        "type": str(event_type),
        "request_id": request_id,
        "invocation_index": invocation_index,
        "attempt_index": attempt_index,
        "call_id": call_id,
        "calculation_id": calculation_id,
        "payload": payload or {},
        "links": links or {},
    }

_SECRET_PATTERNS = (
    re.compile(r"sk-or-[A-Za-z0-9_\-]{6,}"),
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._\-]{8,}"),
)

# Historical display order of the wall tools' arguments (kept so sample records are
# unchanged). Which arguments exist always comes from the frozen catalog (2C.2A).
_ALLOWLIST_ARGS: dict[str, tuple[str, ...]] = {
    "inspect_wall": ("object_id",),
    "compare_joint": ("joint_id", "h_W_m2K", "basis_note"),
}
_SAFE_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,40}$")
INVALID_VALUE = "<value outside the tool schema; not shown>"
NON_SCALAR_VALUE = "<non-scalar value; not shown>"

ArgRules = dict[str, dict[str, dict[str, Any]]]


def arg_rules_from_schemas(tool_schemas: list[dict[str, Any]] | None) -> ArgRules:
    """Derive per-tool argument rules (name -> property schema) from wire schemas.

    The rules come from the exact frozen catalog sent with the question, so diagnostics
    and the tools can never disagree about which arguments exist. Order follows the
    schema, except that the two historical wall tools keep their recorded display order.
    """
    rules: ArgRules = {}
    for item in tool_schemas or []:
        fn = item.get("function") if isinstance(item, dict) else None
        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
            continue
        props = (fn.get("parameters") or {}).get("properties") or {}
        if not isinstance(props, dict):
            props = {}
        legacy = _ALLOWLIST_ARGS.get(fn["name"])
        order = list(legacy) if legacy and set(legacy) == set(props) else list(props)
        rules[fn["name"]] = {k: dict(props[k]) for k in order}
    return rules


_WALL_RULES: ArgRules = {
    name: {k: {} for k in keys} for name, keys in _ALLOWLIST_ARGS.items()
}


def safe_key_name(key: Any) -> str:
    """Return an unsupported argument key for display only if it is a plain identifier."""
    k = str(key)
    return k if _SAFE_KEY_RE.match(k) else "<unprintable key>"


def safe_arg_value(val: Any, prop: dict[str, Any], *, api_key: str | None = None) -> Any:
    """Render one recognized argument value for diagnostics, never echoing invalid input.

    Values outside a declared enum and non-scalar values are replaced by a marker.
    Scalars are redacted and bounded; opaque cursors are shown as bounded text and are
    never decoded. 3A: an object or array is shown only where the tool schema declares its
    structure (``properties`` / ``items``); its leaves follow the same scalar rules and
    undeclared keys are omitted. No earlier tool declares nested arguments.
    """
    ptype0 = prop.get("type") if isinstance(prop, dict) else None
    if isinstance(val, dict) and ptype0 == "object" and isinstance(prop.get("properties"), dict):
        sub = prop["properties"]
        return {k: safe_arg_value(val[k], sub[k], api_key=api_key) for k in sub if k in val}
    if isinstance(val, (list, tuple)) and ptype0 == "array" and isinstance(prop.get("items"),
                                                                           dict):
        limit = int(prop.get("maxItems") or 16)
        return [safe_arg_value(v, prop["items"], api_key=api_key) for v in list(val)[:limit]]
    if isinstance(val, (dict, list, tuple)):
        return NON_SCALAR_VALUE
    enum = prop.get("enum") if isinstance(prop, dict) else None
    if isinstance(enum, list) and val not in enum:
        return INVALID_VALUE
    ptype = prop.get("type") if isinstance(prop, dict) else None
    if isinstance(val, str) and ptype in ("number", "integer", "boolean"):
        return INVALID_VALUE  # free text in a field that accepts no text
    return _sanitize_scalar(val, api_key=api_key)


def _string_leaves(val: Any) -> list[str]:
    if isinstance(val, str):
        return [val]
    if isinstance(val, dict):
        return [s for k, v in val.items() for s in (*_string_leaves(str(k)), *_string_leaves(v))]
    if isinstance(val, (list, tuple)):
        return [s for v in val for s in _string_leaves(v)]
    return []


def invalid_fragments(tool_name: str, raw_arguments: Any, arg_rules: ArgRules | None) -> list[str]:
    """Text forms of argument values that diagnostics must never show (in memory only).

    Covers values of unsupported keys and recognized values outside the schema, so an
    executor's error text or a target label cannot echo them into records or exports.
    """
    if not isinstance(raw_arguments, dict):
        return []
    rules = _WALL_RULES if arg_rules is None else arg_rules
    allowed = rules.get(tool_name, {})
    bad: list[Any] = []
    for k, v in raw_arguments.items():
        if k not in allowed:
            bad.append(v)
        elif safe_arg_value(v, allowed[k]) in (INVALID_VALUE, NON_SCALAR_VALUE):
            bad.append(v)
    # Only text can carry free-form content; numbers and booleans are shown as values.
    frags = {leaf for v in bad for leaf in _string_leaves(v) if len(leaf) >= 3}
    for leaf in list(frags):
        frags.add(json.dumps(leaf, ensure_ascii=False)[1:-1])  # escaped form inside JSON
    return sorted(frags, key=len, reverse=True)


def _scrub_obj(obj: Any, fragments: list[str]) -> Any:
    if isinstance(obj, str):
        return scrub_fragments(obj, fragments)
    if isinstance(obj, dict):
        return {scrub_fragments(str(k), fragments): _scrub_obj(v, fragments)
                for k, v in obj.items()}
    if isinstance(obj, list):
        return [_scrub_obj(v, fragments) for v in obj]
    return obj


def scrub_fragments(text: str, fragments: list[str]) -> str:
    out = text
    for f in fragments:
        if f in out:
            out = out.replace(f, "<invalid value>")
    return out


def redact_text(text: str, api_key: str | None = None) -> str:
    """Remove any configured API key or bearer/OpenRouter key pattern from text."""
    out = str(text or "")
    if api_key and api_key in out:
        out = out.replace(api_key, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


def sanitize_preview(
    text: str,
    *,
    api_key: str | None = None,
    max_bytes: int = MAX_PREVIEW_BYTES,
) -> dict[str, Any]:
    """Redact and bound a diagnostic preview while preserving pre-truncation byte length."""
    cleaned = redact_text(text, api_key=api_key)
    raw_bytes = cleaned.encode("utf-8")
    orig_len = len(raw_bytes)
    if orig_len <= max_bytes:
        return {"text": cleaned, "original_bytes": orig_len, "truncated": False}
    clipped = raw_bytes[:max_bytes].decode("utf-8", errors="ignore").rstrip()
    return {
        "text": f"{clipped}… [truncated; {orig_len:,} bytes total]",
        "original_bytes": orig_len,
        "truncated": True,
    }


def _sanitize_scalar(val: Any, *, api_key: str | None = None) -> Any:
    if val is None or isinstance(val, (bool, int)):
        return val
    if isinstance(val, float):
        return val if math.isfinite(val) else str(val)
    if isinstance(val, str):
        s = redact_text(val, api_key=api_key)
        if len(s) > MAX_FIELD_CHARS:
            return s[: MAX_FIELD_CHARS - 1].rstrip() + "…"
        return s
    return redact_text(str(val), api_key=api_key)[:MAX_FIELD_CHARS]


def _sanitize_json_bounded(
    obj: Any,
    *,
    api_key: str | None = None,
    max_bytes: int = MAX_PREVIEW_BYTES,
) -> tuple[Any, bool]:
    """Return a JSON-safe redacted copy and whether it had to be bounded."""
    try:
        raw = json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False)
    except Exception:  # noqa: BLE001
        raw = str(obj)
    prev = sanitize_preview(raw, api_key=api_key, max_bytes=max_bytes)
    return prev["text"], prev["truncated"]


def allocate_largest_remainders(weights: list[int], total_tokens: int) -> list[int]:
    """Allocate ``total_tokens`` proportionally to ``weights`` so integers sum exactly."""
    n = len(weights)
    if n == 0:
        return []
    safe_weights = [max(0, int(w)) for w in weights]
    total_w = sum(safe_weights)
    if total_tokens <= 0 or total_w <= 0:
        return [0] * n

    quotas = [(total_tokens * w) / total_w for w in safe_weights]
    floors = [math.floor(q) for q in quotas]
    remaining = int(total_tokens) - sum(floors)
    if remaining > 0:
        order = sorted(
            range(n),
            key=lambda i: (-(quotas[i] - floors[i]), i),
        )
        for idx in order[:remaining]:
            floors[idx] += 1
    return floors


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _json_utf8_len(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _format_sanitized_tool_call_preview(
    tool_name: str,
    raw_arguments_str: str,
    *,
    api_key: str | None = None,
    arg_rules: ArgRules | None = None,
) -> str:
    """Format a safe tool-call preview using the exact same rules as tool attempts (WB-16).

    Unsupported argument keys are listed by name only (values are NEVER included).
    Malformed JSON or unknown tools emit structural placeholders without raw text.
    """
    rules = _WALL_RULES if arg_rules is None else arg_rules
    clean_name = (
        safe_key_name(tool_name) if tool_name in rules
        else redact_text(tool_name, api_key=api_key)[:60]
    ) or "unknown_tool"
    allowed = rules.get(tool_name)
    if allowed is None:
        return f"{clean_name}(<unsupported tool; arguments omitted>)"
    try:
        parsed = json.loads(raw_arguments_str or "{}")
    except Exception:  # noqa: BLE001
        return f"{clean_name}(<invalid JSON arguments omitted>)"
    if not isinstance(parsed, dict):
        return f"{clean_name}(<non-object arguments omitted>)"
    parts: list[str] = []
    for k, prop in allowed.items():
        if k in parsed:
            val = safe_arg_value(parsed[k], prop, api_key=api_key)
            parts.append(f"{k}={json.dumps(val, ensure_ascii=False)}")
    unknown = [safe_key_name(k) for k in sorted(map(str, parsed.keys())) if k not in allowed]
    if unknown:
        parts.append(f"unsupported_keys={unknown!r}")
    return f"{clean_name}({', '.join(parts)})"


def _summarize_tool_schemas_preview(tool_schemas: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for item in tool_schemas:
        fn = item.get("function") if isinstance(item, dict) else None
        if not isinstance(fn, dict):
            continue
        name = str(fn.get("name") or "")
        desc = str(fn.get("description") or "")
        props = (fn.get("parameters") or {}).get("properties") or {}
        arg_names = ", ".join(sorted(props.keys())) if isinstance(props, dict) else ""
        lines.append(f"{name}({arg_names}): {desc}")
    return "\n".join(lines)


def estimate_input_context(
    *,
    system_prompt_text: str,
    tool_schemas: list[dict[str, Any]],
    engineering_header: str,
    attached_object: dict[str, Any] | None = None,
    attached_objects: list[dict[str, Any]] | None = None,
    attached_json: str = "",
    history_exchanges: list[tuple[dict[str, Any], dict[str, Any]]],
    current_question: str,
    intermediate_assistant_messages: list[dict[str, Any]],
    intermediate_tool_messages: list[dict[str, Any]],
    reported_prompt_tokens: int | None,
    api_key: str | None = None,
    history_projection: dict[str, Any] | None = None,
    context_capacity_tokens: int | None = None,
    output_reserve_tokens: int | None = None,
    context_block_text: str | None = None,
    context_block_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute B7 category byte weights, largest-remainder token estimates, and safe previews.

    Never exposes hidden system instructions or private reasoning/signature payloads.
    Opaque provider continuation fields are counted only in aggregate under Other / overhead.

    WB-42: ``context_block_text`` is the frozen optional context message (object directory
    and/or retained prior results) exactly as it is sent before the question. When present it
    is counted once, as its own ``context_block`` category of UTF-8 content bytes, in every
    invocation of the question (follow-ups included). It is never part of history or of the
    question text. Absent or empty, the result is identical to the pre-2C.2A.2 estimate.
    """
    refs_list: list[dict[str, Any]] = (
        list(attached_objects)
        if attached_objects is not None
        else ([attached_object] if attached_object else [])
    )
    arg_rules = arg_rules_from_schemas(tool_schemas)
    tool_names = list(arg_rules)
    if len(tool_names) > 1:
        names_text = ", ".join(tool_names[:-1]) + " and " + tool_names[-1]
    else:
        names_text = tool_names[0] if tool_names else "no tools"
    is_wall = set(tool_names) <= set(_ALLOWLIST_ARGS) and bool(tool_names)
    sys_desc = (
        "Read-only wall assistant rules and scope guidance (hidden prompt text omitted)."
        if is_wall
        else "Read-only inspection assistant rules and scope guidance "
        "(prompt text omitted; see its version and fingerprint)."
    )
    eng_desc = (
        "Active sample wall header and source revision supplied with this question."
        if is_wall
        else "Loaded source identity line (kind, revision, snapshot) supplied with this question."
    )
    sys_bytes = _utf8_len(system_prompt_text)
    tools_bytes = _json_utf8_len(tool_schemas)
    eng_bytes = _utf8_len(engineering_header)
    att_bytes = _utf8_len(attached_json) if refs_list and attached_json else 0

    hist_bytes = 0
    hist_lines: list[str] = []
    msg_descriptors: list[dict[str, Any]] = [
        {
            "role": "system",
            "category": "system_instructions",
            "bytes": sys_bytes,
            "preview_omitted": True,
        }
    ]
    for idx_h, (u_msg, a_msg) in enumerate(history_exchanges, start=1):
        u_txt = str(u_msg.get("content") or "")
        a_txt = str(a_msg.get("content") or "")
        u_b = _utf8_len(u_txt)
        a_b = _utf8_len(a_txt)
        hist_bytes += u_b + a_b
        q_match = re.search(r"Engineer question:\s*(.+)$", u_txt, flags=re.S)
        q_short = (q_match.group(1) if q_match else u_txt).strip().replace("\n", " ")
        a_short = a_txt.strip().replace("\n", " ")
        hist_lines.append(f"User: {q_short[:140]}\nAssistant: {a_short[:180]}")
        msg_descriptors.append({
            "role": "user",
            "category": "conversation_history",
            "history_index": idx_h,
            "bytes": u_b,
            "excerpt": redact_text(q_short[:120], api_key=api_key),
        })
        msg_descriptors.append({
            "role": "assistant",
            "category": "conversation_history",
            "history_index": idx_h,
            "bytes": a_b,
            "excerpt": redact_text(a_short[:120], api_key=api_key),
        })

    block_text = context_block_text or ""
    block_bytes = _utf8_len(block_text)
    if block_text:
        msg_descriptors.append({
            "role": "user",
            "category": "context_block",
            "bytes": block_bytes,
            "preview_omitted": True,
        })

    q_bytes = _utf8_len(current_question)
    msg_descriptors.append({
        "role": "user",
        "category": "current_question",
        "bytes": eng_bytes + att_bytes + q_bytes,
        "reference_count": len(refs_list),
        "excerpt": redact_text(current_question[:120], api_key=api_key),
    })

    # Intermediate assistant & tool-call descriptions (visible text + public tool_calls only).
    # Opaque reasoning fields (reasoning_details, reasoning, reasoning_content, extra_content)
    # are counted ONLY as aggregate byte size under Other / overhead and never serialized here.
    asst_bytes = 0
    opaque_bytes = 0
    invalid_call_fragments: dict[str, list[str]] = {}
    asst_preview_lines: list[str] = []
    for am in intermediate_assistant_messages:
        c = am.get("content")
        if isinstance(c, str) and c:
            asst_bytes += _utf8_len(c)
            asst_preview_lines.append(f"Assistant note: {c[:160]}")
        elif isinstance(c, list):
            for block in c:
                if isinstance(block, dict) and block.get("type") == "text":
                    t = str(block.get("text") or "")
                    asst_bytes += _utf8_len(t)
                else:
                    opaque_bytes += _json_utf8_len(block)
        for rkey in ("reasoning_details", "reasoning", "reasoning_content"):
            if rkey in am and am[rkey] is not None:
                opaque_bytes += _json_utf8_len(am[rkey])
        for tc in am.get("tool_calls") or []:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            pub_tc = {
                "id": str(tc.get("id") or ""),
                "type": str(tc.get("type") or "function"),
                "function": {
                    "name": str(fn.get("name") or ""),
                    "arguments": str(fn.get("arguments") or ""),
                },
            }
            asst_bytes += _json_utf8_len(pub_tc)
            for k_extra, v_extra in tc.items():
                if k_extra not in ("id", "type", "function") and v_extra is not None:
                    opaque_bytes += _json_utf8_len({k_extra: v_extra})
            try:
                parsed_args = json.loads(pub_tc["function"]["arguments"] or "{}")
            except Exception:  # noqa: BLE001
                parsed_args = None
            frags = invalid_fragments(pub_tc["function"]["name"], parsed_args, arg_rules)
            if frags:
                invalid_call_fragments[pub_tc["id"]] = frags
            asst_preview_lines.append(
                _format_sanitized_tool_call_preview(
                    pub_tc["function"]["name"],
                    pub_tc["function"]["arguments"],
                    api_key=api_key,
                    arg_rules=arg_rules,
                )
            )

    tool_res_bytes = 0
    tool_res_lines: list[str] = []
    for tm in intermediate_tool_messages:
        tcontent = str(tm.get("content") or "")
        tool_res_bytes += _utf8_len(tcontent)
        tid = str(tm.get("tool_call_id") or "")
        frags = invalid_call_fragments.get(tid)
        shown = scrub_fragments(tcontent, frags) if frags else tcontent
        tool_res_lines.append(f"[{tid}] {shown[:260]}")

    # Visible JSON message framing (roles, keys, delimiters) + aggregate opaque continuation bytes
    msg_count = (
        1  # system
        + 2 * len(history_exchanges)
        + 1  # current user
        + (1 if block_text else 0)  # WB-42: the context block is its own message
        + len(intermediate_assistant_messages)
        + len(intermediate_tool_messages)
    )
    framing_bytes = msg_count * 34 + (20 * len(refs_list)) + 24
    overhead_bytes = framing_bytes + opaque_bytes

    if len(refs_list) == 1:
        att_desc = f"Explicitly attached properties for {refs_list[0].get('name', 'object')}."
    elif len(refs_list) > 1:
        names = ", ".join(str(r.get("name") or r.get("id") or "object") for r in refs_list[:6])
        att_desc = f"{len(refs_list)} explicitly attached references ({names})."
    else:
        att_desc = (
            "No object references attached for this question "
            "(viewport selection alone is not sent)."
        )

    raw_categories: list[tuple[str, str, int, str, str | None, bool]] = [
        (
            "system_instructions",
            "System instructions",
            sys_bytes,
            sys_desc,
            None,
            True,
        ),
        (
            "tool_definitions",
            "Tool definitions",
            tools_bytes,
            f"Names, descriptions, and schemas for {names_text}.",
            _summarize_tool_schemas_preview(tool_schemas),
            False,
        ),
        (
            "engineering_context",
            "Engineering context",
            eng_bytes,
            eng_desc,
            engineering_header,
            False,
        ),
        (
            "attached_object",
            "Attached references" if len(refs_list) > 1 else "Attached object",
            att_bytes,
            att_desc,
            attached_json if refs_list else None,
            False,
        ),
        (
            "conversation_history",
            "Conversation history",
            hist_bytes,
            (
                f"{len(history_exchanges)} prior complete exchange(s) sent with this request."
                if history_exchanges
                else "No prior conversation history sent."
            ),
            "\n---\n".join(hist_lines) if hist_lines else None,
            False,
        ),
        *(
            [(
                "context_block",
                "Optional context block",
                block_bytes,
                _context_block_desc(context_block_report),
                None,
                True,
            )]
            if block_text
            else []
        ),
        (
            "current_question",
            "Current question",
            q_bytes,
            "Engineer's current message text (excluding header and attachment).",
            current_question,
            False,
        ),
        (
            "current_assistant_calls",
            "Current assistant and tool calls",
            asst_bytes,
            (
                "Intermediate assistant tool requests in this question."
                if intermediate_assistant_messages
                else "None yet on this invocation."
            ),
            "\n".join(asst_preview_lines) if asst_preview_lines else None,
            False,
        ),
        (
            "current_tool_results",
            "Current tool results",
            tool_res_bytes,
            (
                "Tool outputs and validation feedback returned to the model in this question."
                if intermediate_tool_messages
                else "No tool results sent on this invocation."
            ),
            "\n".join(tool_res_lines) if tool_res_lines else None,
            False,
        ),
        (
            "other_overhead",
            "Other / overhead",
            overhead_bytes,
            (
                "Message framing and aggregate opaque continuation metadata "
                "(values omitted; true provider-internal overhead is unknown)."
            ),
            None,
            True,
        ),
    ]

    weights = [c[2] for c in raw_categories]
    total_bytes = sum(weights)
    if isinstance(reported_prompt_tokens, int) and reported_prompt_tokens >= 0:
        est_tokens: list[int | None] = [
            int(v) for v in allocate_largest_remainders(weights, reported_prompt_tokens)
        ]
    else:
        est_tokens = [None] * len(raw_categories)

    categories_out: list[dict[str, Any]] = []
    for (key, label, w, desc, raw_prev, omitted), tok in zip(
        raw_categories, est_tokens, strict=True
    ):
        share_pct = round((100.0 * w) / total_bytes, 1) if total_bytes > 0 else 0.0
        prev_text: str | None = None
        prev_trunc = False
        if raw_prev is not None and not omitted:
            san = sanitize_preview(raw_prev, api_key=api_key)
            prev_text = san["text"]
            prev_trunc = san["truncated"]
        categories_out.append({
            "key": key,
            "label": label,
            "bytes": w,
            "share_pct": share_pct,
            "estimated_tokens": tok,
            "description": desc,
            "preview": prev_text,
            "preview_truncated": prev_trunc,
            "preview_omitted": omitted,
        })

    out_ctx: dict[str, Any] = {
        "reported_prompt_tokens": reported_prompt_tokens,
        "total_bytes": total_bytes,
        "estimated_input_tokens_from_bytes": max(1, math.ceil(total_bytes / 4.0))
        if total_bytes > 0
        else 0,
        "context_capacity_tokens": context_capacity_tokens,
        "context_capacity_provenance": (
            "profile_configured" if context_capacity_tokens is not None else "unknown"
        ),
        "output_reserve_tokens": output_reserve_tokens,
        "method_note": (
            "Estimated share by serialized UTF-8 byte size of outbound input components "
            "(largest-remainder allocation of reported input tokens; not independent "
            "tokenization or measured vendor overhead)."
        ),
        "categories": categories_out,
        "message_descriptors": msg_descriptors,
    }
    if history_projection is not None:
        out_ctx["history_projection"] = history_projection
    if block_text:
        rep = context_block_report or {}
        out_ctx["context_block"] = {
            "present": True,
            "content_bytes": block_bytes,
            "content_basis": "utf8_text_bytes_of_the_sent_block_message",
            "directory_entries": ((rep.get("directory") or {}).get("count")
                                  if (rep.get("directory") or {}).get("sent") else 0),
            "retained_results": len((rep.get("evidence") or {}).get("included") or []),
            "counted_once_per_invocation": True,
            "note": ("Content bytes of the block text. The serialized request (JSON framing, "
                     "escapes) is measured separately in the request record. Category tokens "
                     "are an allocation of the reported total, not provider billing per "
                     "category."),
        }
    return out_ctx


def _context_block_desc(report: dict[str, Any] | None) -> str:
    """One factual line for the WB-42 ``context_block`` category."""
    rep = report or {}
    parts = []
    d = rep.get("directory") or {}
    if d.get("sent"):
        parts.append(f"object directory ({d.get('count', 0)} identities)")
    n = len((rep.get("evidence") or {}).get("included") or [])
    if n:
        parts.append(f"{n} retained prior inspection result(s)")
    what = " and ".join(parts) if parts else "application context"
    return (f"Application-labelled {what}, sent once per model call before the question; "
            "never stored in history.")


def build_sanitized_tool_attempt(
    *,
    attempt_index: int,
    invocation_index: int,
    call_id: str,
    tool_name: str,
    raw_arguments: Any,
    parse_error: str | None,
    status: str,
    ok: bool,
    elapsed_ms: float,
    target_desc: str,
    summary: str,
    tool_result: dict[str, Any],
    calculation_id: str | None,
    api_key: str | None = None,
    arg_rules: ArgRules | None = None,
) -> dict[str, Any]:
    """Build a bounded, sanitized B3 tool-attempt record at execution time.

    ``arg_rules`` comes from the frozen catalog of the question (2C.2A); without it the
    historical wall rules apply. Recognized values outside the schema are replaced by a
    marker, and unsupported keys are listed by safe name only.
    """
    rules = _WALL_RULES if arg_rules is None else arg_rules
    allowed = rules.get(tool_name, {})
    frags = invalid_fragments(tool_name, raw_arguments, arg_rules)
    if frags:
        target_desc = scrub_fragments(target_desc, frags)
        summary = scrub_fragments(summary, frags)
        tool_result = _scrub_obj(tool_result, frags)
    submitted: dict[str, Any] = {}
    omitted_args: list[str] = []
    unknown_keys: list[str] = []
    args_note: str | None = None

    if parse_error:
        args_note = redact_text(parse_error, api_key=api_key)
    elif isinstance(raw_arguments, dict):
        for k, prop in allowed.items():
            if k in raw_arguments:
                submitted[k] = safe_arg_value(raw_arguments[k], prop, api_key=api_key)
            else:
                omitted_args.append(k)
        for k in sorted(map(str, raw_arguments.keys())):
            if k not in allowed:
                unknown_keys.append(safe_key_name(k))
    else:
        args_note = "Arguments were not a JSON object."

    # Human-readable result summary lines (SI units or exact validator message)
    result_lines: list[str] = []
    if not ok:
        err_msg = redact_text(str(tool_result.get("error") or summary), api_key=api_key)
        result_lines.append(f"Validation error: {err_msg}")
    elif tool_name == "inspect_wall":
        if tool_result.get("scope") == "object":
            obj = tool_result.get("object") or {}
            props = obj.get("properties_SI") or {}
            result_lines.append(f"Inspected {obj.get('name', 'object')} ({obj.get('kind', '')})")
            for pk, pv in list(props.items())[:8]:
                if pv is not None:
                    result_lines.append(f"{pk}: {_sanitize_scalar(pv, api_key=api_key)}")
        else:
            joint = tool_result.get("joint") or {}
            result_lines.append(
                f"Wall: {tool_result.get('model_name', 'Wall')} "
                f"(area = {tool_result.get('flow_area_m2', 0):.3f} m²)"
            )
            result_lines.append(
                f"Joint: {joint.get('name', 'Joint')} · "
                f"h = {joint.get('conductance_W_m2K', 0):g} W/(m²·K) · "
                f"R = {joint.get('resistance_K_W', 0):.3f} K/W"
            )
            uncov = tool_result.get("uncovered_exteriors") or {}
            result_lines.append(
                f"Uncovered exterior segments: {int(uncov.get('segment_count') or 0)}"
            )
    elif tool_name == "compare_joint":
        base = tool_result.get("baseline") or {}
        hyp = tool_result.get("hypothetical")
        mode = tool_result.get("mode")
        if mode == "hypothetical_comparison" and isinstance(hyp, dict):
            pct = float(tool_result.get("heat_rate_change_pct") or 0.0)
            result_lines.append(str(tool_result.get("executed_case") or summary))
            result_lines.append(
                f"Heat rate: {hyp.get('Q_W', 0):.2f} W (baseline {base.get('Q_W', 0):.2f} W, "
                f"{pct:+.1f}%)"
            )
            result_lines.append(
                f"Joint temperature drop: {hyp.get('dT_joint_K', 0):.2f} K "
                f"(baseline {base.get('dT_joint_K', 0):.2f} K)"
            )
            result_lines.append(
                f"Total resistance: {hyp.get('R_total_K_W', 0):.3f} K/W "
                f"(joint R = {hyp.get('R_joint_K_W', 0):.3f} K/W)"
            )
        else:
            result_lines.append(str(tool_result.get("executed_case") or summary))
            result_lines.append(
                f"Baseline heat rate: {base.get('Q_W', 0):.2f} W · "
                f"Joint temperature drop: {base.get('dT_joint_K', 0):.2f} K · "
                f"Total R: {base.get('R_total_K_W', 0):.3f} K/W"
            )
    elif summary:
        result_lines.append(redact_text(summary, api_key=api_key))

    result_json_preview, result_truncated = _sanitize_json_bounded(
        tool_result, api_key=api_key, max_bytes=MAX_PREVIEW_BYTES
    )

    return {
        "attempt_index": attempt_index,
        "invocation_index": invocation_index,
        "call_id": str(call_id)[:64],
        "tool": tool_name,
        "status": status,  # "ok" | "rejected" | "skipped"
        "ok": ok,
        "elapsed_ms": elapsed_ms,
        "target": redact_text(target_desc, api_key=api_key),
        "summary": redact_text(summary, api_key=api_key),
        "submitted_args": submitted,
        "omitted_args": omitted_args,
        "unknown_keys": unknown_keys,
        "args_note": args_note,
        "result_lines": result_lines,
        "result_preview": result_json_preview,
        "result_truncated": result_truncated,
        "calculation_id": calculation_id,
        "recovery": None,
    }


def link_rejections_and_recoveries(attempts: list[dict[str, Any]]) -> None:
    """Annotate rejected attempts with post-feedback recovery status (WB-17).

    A later successful call can only be considered a potential revision of a rejected call
    when it occurs in a **strictly later provider invocation** (after the model received
    the rejection feedback). Same-invocation sibling successes are never treated as
    corrections, and uncertain causality uses neutral wording.
    """
    claimed_recoveries: set[int] = set()
    for att in attempts:
        if att.get("status") != "rejected":
            continue
        if "outcome" in att:  # structured outcomes (inspection-family tools, 2C.2A)
            _link_by_target(att, attempts, claimed_recoveries)
            continue
        idx = int(att["attempt_index"])
        inv_idx = int(att.get("invocation_index") or 0)
        tool = att["tool"]

        # Strictly require a LATER provider invocation where rejection feedback was visible
        post_feedback_ok = [
            b
            for b in attempts
            if int(b.get("invocation_index") or 0) > inv_idx
            and b.get("status") == "ok"
            and b.get("tool") == tool
        ]
        if not post_feedback_ok:
            same_inv_ok = [
                b
                for b in attempts
                if int(b.get("invocation_index") or 0) == inv_idx
                and int(b["attempt_index"]) != idx
                and b.get("status") == "ok"
                and b.get("tool") == tool
            ]
            if same_inv_ok:
                sib_idx = int(same_inv_ok[0]["attempt_index"])
                att["recovery"] = {
                    "status": "unresolved",
                    "by_attempt_index": None,
                    "by_invocation_index": None,
                    "summary": (
                        f"Unresolved after feedback: attempt #{sib_idx} to {tool} succeeded "
                        f"in the same model call (#{inv_idx}) before this rejection was "
                        "returned; no later call followed."
                    ),
                }
            else:
                att["recovery"] = {
                    "status": "unresolved",
                    "by_attempt_index": None,
                    "by_invocation_index": None,
                    "summary": (
                        f"Unresolved: no later model call succeeded on {tool} in this question."
                    ),
                }
            continue

        a_args = att.get("submitted_args") or {}
        a_unknown = list(att.get("unknown_keys") or [])
        a_parse_err = bool(att.get("args_note"))
        err_text = " ".join(str(x) for x in (att.get("result_lines") or [])).lower()

        def _evaluate_revision(
            cand_attempt: dict[str, Any],
            _a_args: dict[str, Any] = a_args,
            _a_unknown: list[str] = a_unknown,
            _a_parse_err: bool = a_parse_err,
            _err_text: str = err_text,
            _tool: str = tool,
        ) -> tuple[bool, list[str]]:
            if _a_parse_err:
                return False, []
            b_args = cand_attempt.get("submitted_args") or {}
            b_unknown = list(cand_attempt.get("unknown_keys") or [])
            changes: list[str] = []

            if _a_unknown and not b_unknown:
                changes.append(f"removed unsupported argument(s): {', '.join(_a_unknown)}")

            if "joint_id" in _a_args and _a_args["joint_id"] != b_args.get("joint_id"):
                if "joint_id" in b_args:
                    changes.append(f"joint_id: {_a_args['joint_id']!r} → {b_args['joint_id']!r}")
                else:
                    changes.append(f"omitted invalid joint_id {_a_args['joint_id']!r}")
            if "object_id" in _a_args and _a_args["object_id"] != b_args.get("object_id"):
                if "object_id" in b_args:
                    changes.append(
                        f"object_id: {_a_args['object_id']!r} → {b_args['object_id']!r}"
                    )
                else:
                    changes.append(f"omitted invalid object_id {_a_args['object_id']!r}")
            if (
                "h_W_m2K" in _a_args
                and "h_W_m2K" in b_args
                and _a_args["h_W_m2K"] != b_args["h_W_m2K"]
            ):
                changes.append(f"h_W_m2K: {_a_args['h_W_m2K']!r} → {b_args['h_W_m2K']!r}")

            if not changes:
                return False, []

            # For compare_joint, distinguish a genuine revision of the same mode from an
            # unrelated subsequent trial (e.g. rejected baseline vs. later h_W_m2K trial,
            # or rejected h_W_m2K vs. later baseline-only call).
            if _tool == "compare_joint":
                a_has_h = "h_W_m2K" in _a_args
                b_has_h = "h_W_m2K" in b_args
                if a_has_h != b_has_h:
                    return False, []
                # If both supplied h_W_m2K and the error was joint_id/unknown_keys only,
                # changing h_W_m2K to a different value suggests a different trial, not a fix.
                if (
                    a_has_h
                    and b_has_h
                    and _a_args["h_W_m2K"] != b_args["h_W_m2K"]
                    and "h_w_m2k" not in _err_text
                ):
                    return False, []

            return True, changes

        # Prefer the first unclaimed later-invocation attempt that genuinely revises this call
        unclaimed = [
            b for b in post_feedback_ok if int(b["attempt_index"]) not in claimed_recoveries
        ]
        matched: tuple[dict[str, Any], list[str]] | None = None
        for b in unclaimed:
            is_rev, chg = _evaluate_revision(b)
            if is_rev:
                matched = (b, chg)
                break

        if matched is not None:
            cand, changes = matched
            cand_idx = int(cand["attempt_index"])
            cand_inv = int(cand.get("invocation_index") or 0)
            claimed_recoveries.add(cand_idx)
            att["recovery"] = {
                "status": "corrected",
                "by_attempt_index": cand_idx,
                "by_invocation_index": cand_inv,
                "summary": (
                    f"Followed in model call #{cand_inv} by valid call #{cand_idx} "
                    f"({'; '.join(changes)})."
                ),
            }
        else:
            cand = unclaimed[0] if unclaimed else post_feedback_ok[0]
            cand_idx = int(cand["attempt_index"])
            cand_inv = int(cand.get("invocation_index") or 0)
            att["recovery"] = {
                "status": "later_succeeded",
                "by_attempt_index": cand_idx,
                "by_invocation_index": cand_inv,
                "summary": (
                    f"Later model call #{cand_inv} succeeded on {tool} "
                    f"(attempt #{cand_idx}); causality is not assumed."
                ),
            }


_SELECTOR_KEYS = ("object_id", "name", "kind")


def _target_of(att: dict[str, Any]) -> dict[str, Any]:
    args = att.get("submitted_args") or {}
    return {k: args[k] for k in _SELECTOR_KEYS if k in args}


def _link_by_target(
    att: dict[str, Any], attempts: list[dict[str, Any]], claimed: set[int]
) -> None:
    """Recovery attribution for catalog tools other than the wall tools (2C.2A).

    A rejection is only labeled ``corrected`` when a valid call in a strictly later model
    call (the first opportunity after the rejection was delivered) demonstrably resolves
    the same target: it chose one of the returned candidates or suggestions, or it
    repeated the same exact selector with changed arguments. A later success on another
    target or operation is never attributed; same-call siblings are never corrections.
    """
    inv_idx = int(att.get("invocation_index") or 0)
    tool = att["tool"]
    target = _target_of(att)
    offered = set(att.get("candidate_ids") or []) | set(att.get("suggestion_ids") or [])
    later = [
        b for b in attempts
        if int(b.get("invocation_index") or 0) > inv_idx and b.get("status") == "ok"
        and int(b["attempt_index"]) not in claimed
    ]
    for b in later:
        resolved = (b.get("resolution") or {}).get("object_id")
        how: str | None = None
        if resolved and resolved in offered:
            how = "chose a returned candidate"
        elif (
            b.get("tool") == tool and target and _target_of(b) == target
            and (b.get("submitted_args") or {}) != (att.get("submitted_args") or {})
        ):
            how = "same target with revised arguments"
        elif (
            b.get("tool") == tool and target and _target_of(b) == target
            and att.get("unknown_keys") and not b.get("unknown_keys")
        ):
            how = "removed unsupported argument(s)"
        if how is None:
            continue
        b_idx = int(b["attempt_index"])
        b_inv = int(b.get("invocation_index") or 0)
        claimed.add(b_idx)
        att["recovery"] = {
            "status": "corrected",
            "by_attempt_index": b_idx,
            "by_invocation_index": b_inv,
            "basis": "target",
            "summary": (
                f"Followed in model call #{b_inv} by valid call #{b_idx} on the same target "
                f"({how}), after this rejection was returned in model call #{inv_idx + 1}."
            ),
        }
        return
    same_tool_later = [b for b in later if b.get("tool") == tool]
    if same_tool_later and not target:
        b = same_tool_later[0]
        b_idx = int(b["attempt_index"])
        b_inv = int(b.get("invocation_index") or 0)
        att["recovery"] = {
            "status": "later_succeeded",
            "by_attempt_index": b_idx,
            "by_invocation_index": b_inv,
            "basis": "chronology",
            "summary": (
                f"Later model call #{b_inv} succeeded on {tool} (attempt #{b_idx}); "
                "causality is not assumed."
            ),
        }
        return
    att["recovery"] = {
        "status": "unresolved",
        "by_attempt_index": None,
        "by_invocation_index": None,
        "basis": "target",
        "summary": (
            "Unresolved: no later model call in this question resolved this target."
            if target else
            f"Unresolved: no later model call succeeded on {tool} in this question."
        ),
    }


def summarize_question_trace(
    *,
    request_id: str,
    question: str,
    attached_object: dict[str, Any] | None = None,
    attached_objects: list[dict[str, Any]] | None = None,
    wall: dict[str, Any],
    status: str,
    termination: str | None,
    error_message: str | None,
    incomplete: bool,
    question_elapsed_ms: float,
    max_provider_calls: int,
    max_tool_calls: int,
    invocations: list[dict[str, Any]],
    attempts: list[dict[str, Any]],
    limit_notice: str | None = None,
    profile_snapshot: dict[str, Any] | None = None,
    history_projection: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None,
    repeated_failure_guard: int | None = None,
) -> dict[str, Any]:
    """Assemble the complete B3/B4/B6/B7/2C.0 per-question execution trace and summary."""
    link_rejections_and_recoveries(attempts)
    refs_list: list[dict[str, Any]] = (
        list(attached_objects)
        if attached_objects is not None
        else ([attached_object] if attached_object else [])
    )
    primary_ref = refs_list[0] if refs_list else None

    # Group attempts by invocation_index (without assuming alternating rows)
    by_inv: dict[int, list[dict[str, Any]]] = {}
    for att in attempts:
        by_inv.setdefault(int(att["invocation_index"]), []).append(att)

    inv_out: list[dict[str, Any]] = []
    for inv in invocations:
        idx = int(inv["invocation_index"])
        inv_copy = dict(inv)
        inv_copy["tool_attempts"] = by_inv.get(idx, [])
        inv_out.append(inv_copy)

    n_calls = len(inv_out)
    models_reported: list[str] = []
    requested_models: list[str] = []
    unreported_model_calls = 0
    for inv in inv_out:
        req_m = str(inv.get("requested_model") or "").strip()
        if req_m and req_m not in requested_models:
            requested_models.append(req_m)
        rep_raw = (
            inv.get("provider_reported_model")
            if "provider_reported_model" in inv
            else inv.get("actual_model", inv.get("model"))
        )
        m = str(rep_raw).strip() if isinstance(rep_raw, str) and rep_raw.strip() else ""
        if m:
            if m not in models_reported:
                models_reported.append(m)
        else:
            unreported_model_calls += 1

    # Full-precision sums with exact coverage counts (NEVER coerce None -> 0!)
    pt_vals = [inv["prompt_tokens"] for inv in inv_out if isinstance(inv.get("prompt_tokens"), int)]
    ct_vals = [
        inv["completion_tokens"] for inv in inv_out if isinstance(inv.get("completion_tokens"), int)
    ]
    rt_vals = [
        inv["reasoning_tokens"] for inv in inv_out if isinstance(inv.get("reasoning_tokens"), int)
    ]
    nrt_vals = [
        inv["non_reasoning_completion_tokens"]
        for inv in inv_out
        if isinstance(inv.get("non_reasoning_completion_tokens"), int)
    ]
    cost_vals = [
        float(inv["cost_usd"])
        for inv in inv_out
        if isinstance(inv.get("cost_usd"), (int, float))
        and not isinstance(inv.get("cost_usd"), bool)
        and math.isfinite(float(inv["cost_usd"]))
    ]

    provider_time_ms = round(
        sum(float(inv.get("elapsed_ms") or 0.0) for inv in inv_out), 1
    )
    attempted = [a for a in attempts if a.get("status") != "skipped"]
    skipped = [a for a in attempts if a.get("status") == "skipped"]
    succeeded = [a for a in attempted if a.get("status") == "ok"]
    rejected = [a for a in attempted if a.get("status") == "rejected"]
    tool_time_ms = round(sum(float(a.get("elapsed_ms") or 0.0) for a in attempted), 2)

    # Cumulative input context across invocations (repeated context counts each call sent)
    cum_cats: dict[str, dict[str, Any]] = {}
    cum_order: list[str] = []
    cum_total_bytes = 0
    for inv in inv_out:
        ctx = inv.get("input_context")
        if not isinstance(ctx, dict):
            continue
        cum_total_bytes += int(ctx.get("total_bytes") or 0)
        for cat in ctx.get("categories") or []:
            k = str(cat["key"])
            if k not in cum_cats:
                cum_order.append(k)
                cum_cats[k] = {
                    "key": k,
                    "label": cat["label"],
                    "bytes": 0,
                    "estimated_tokens": 0,
                    "tokens_complete": True,
                }
            cum_cats[k]["bytes"] += int(cat.get("bytes") or 0)
            if isinstance(cat.get("estimated_tokens"), int):
                cum_cats[k]["estimated_tokens"] += int(cat["estimated_tokens"])
            else:
                cum_cats[k]["tokens_complete"] = False

    cum_list: list[dict[str, Any]] = []
    for k in cum_order:
        row = cum_cats[k]
        b = row["bytes"]
        cum_list.append({
            "key": k,
            "label": row["label"],
            "bytes": b,
            "share_pct": round((100.0 * b) / cum_total_bytes, 1) if cum_total_bytes > 0 else 0.0,
            "estimated_tokens": row["estimated_tokens"] if row["tokens_complete"] else None,
        })

    return {
        "request_id": request_id,
        "question": question[:400],
        "attached_object": (
            {
                "id": primary_ref.get("id"),
                "name": primary_ref.get("name"),
                "kind": primary_ref.get("kind"),
            }
            if primary_ref
            else None
        ),
        "attached_objects": [
            {
                "id": r.get("id"),
                "name": r.get("name"),
                "kind": r.get("kind"),
            }
            for r in refs_list
        ],
        "profile_snapshot": profile_snapshot,
        "history_projection": history_projection,
        "sample_key": wall.get("sample_key") or "",
        "model_name": wall.get("model_name") or "Wall",
        "source_revision": wall.get("source_revision"),
        "models_reported": models_reported,
        "requested_models": requested_models,
        "unreported_model_calls": unreported_model_calls,
        "status": status,
        "termination": termination,
        "error": error_message,
        "limit_notice": limit_notice,
        "incomplete": incomplete,
        "limits": {
            "max_provider_calls": max_provider_calls,
            "max_tool_calls": max_tool_calls,
            "repeated_failure_guard": repeated_failure_guard,
        },
        "counts": {
            "provider_calls": n_calls,
            "tool_attempts": len(attempted),
            "tool_succeeded": len(succeeded),
            "tool_rejected": len(rejected),
            "tool_skipped": len(skipped),
        },
        "summary": {
            "provider_time_ms": provider_time_ms,
            "tool_time_ms": tool_time_ms,
            "question_elapsed_ms": round(question_elapsed_ms, 1),
            "prompt_tokens": sum(pt_vals) if pt_vals else None,
            "prompt_tokens_calls": len(pt_vals),
            "completion_tokens": sum(ct_vals) if ct_vals else None,
            "completion_tokens_calls": len(ct_vals),
            "reasoning_tokens": sum(rt_vals) if rt_vals else None,
            "reasoning_tokens_calls": len(rt_vals),
            "non_reasoning_completion_tokens": sum(nrt_vals) if nrt_vals else None,
            "non_reasoning_calls": len(nrt_vals),
            "cost_usd": sum(cost_vals) if cost_vals else None,
            "cost_known_calls": len(cost_vals),
            "cost_complete": len(cost_vals) == n_calls and n_calls > 0,
            "cost_approximate": len(cost_vals) > 1,
        },
        "cumulative_input_context": {
            "total_bytes": cum_total_bytes,
            "reported_prompt_tokens": (
                sum(pt_vals) if len(pt_vals) == n_calls and n_calls > 0 else None
            ),
            "note": (
                f"Cumulative input processed across {n_calls} provider call(s). "
                "Repeated context counts on each call where sent; this is not "
                "context-window occupancy, billable cost, or unique tokens."
            ),
            "categories": cum_list,
        },
        "invocations": inv_out,
        "events": list(events or []),
    }
