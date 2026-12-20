"""Provider-neutral conversational intent classification for Workbench replies (WB-25).

Separates four facts about a completed live question that were previously conflated:

1. How execution ended (``status`` / ``termination``; owned by the live controller).
2. What the reply asks of the engineer (``intent`` and ``next_action``; this module).
3. How ThermalFEA knows that (``intent_basis``: explicit model signal, inferred, unknown).
4. Whether ThermalFEA generated new evidence (``evidence_generated``; tool records).

The explicit signal is a single trailing control line requested by a small versioned
system-prompt rule. It is parsed strictly, removed from the user-visible body, and recorded
separately. Unmarked replies fall back to a conservative, general text heuristic that only
recognizes clear direct requests for a missing goal, choice or constraint. Neither the
signal nor the heuristic grants engineering authority: an intent label never approves,
applies, discloses or runs anything.
"""

from __future__ import annotations

import re
from typing import Any

INTENT_SCHEMA = "workbench-intent/1"
INTENT_SIGNAL_VERSION = "thermalfea-intent-marker/1"
#: 2C.2A.2: parser policy that produced a signal record. /1 (implicit, older records) knew
#: only standalone marker lines; /2 also recognizes one exact inline terminal suffix; /3 keeps
#: that suffix literal when the last line is code (indented block, or a fence left open by
#: character and length). Standalone-line handling is the same in /2 and /3.
INTENT_PARSER_POLICY = "thermalfea-intent-parser/3"

INTENT_VALUES: tuple[str, ...] = ("answer", "clarification", "unknown")
INTENT_BASES: tuple[str, ...] = ("explicit_signal", "inferred", "unknown")
NEXT_ACTIONS: tuple[str, ...] = ("user_input", "none", "unknown")
SIGNAL_STATUSES: tuple[str, ...] = (
    "valid",
    "absent",
    "malformed",
    "conflicting",
    "not_evaluated",
)

#: System-prompt rule appended to the live wall instructions (kept short and generic).
INTENT_MARKER_RULE = (
    "8. End every final reply (a reply without tool calls) with one separate last line that "
    "contains exactly [[thermalfea-intent: answer]] when the reply answers the request, or "
    "[[thermalfea-intent: clarification]] when you need the engineer to choose a goal, give a "
    "constraint or supply missing information before you can continue. Do not use this "
    "marker anywhere else.\n"
)

_MARKER_LINE_RE = re.compile(r"^\s*\[\[\s*thermalfea-intent\s*:(?P<val>[^\]]*)\]\]\s*$", re.I)
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
#: 2C.2A.2: one exact canonical token after visible prose on the last non-blank line,
#: separated by horizontal whitespace. Trailing horizontal whitespace is ignored.
_INLINE_SUFFIX_RE = re.compile(
    r"^(?P<prose>.*\S)(?P<suffix>[ \t]+\[\[thermalfea-intent: (?P<val>answer|clarification)\]\]"
    r"[ \t]*)$"
)
_ANY_MARKER_RE = re.compile(r"\[\[\s*thermalfea-intent\s*:", re.I)
#: Fence-like line (any indent, conservatively). Closers need the same character, at least
#: the opening length and nothing but whitespace after the run.
_FENCE_RUN_RE = re.compile(r"^[ \t]*(?P<run>`{3,}|~{3,})")
_ATX_HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
MAX_CLASSIFY_CHARS = 20_000

# --- Conservative fallback vocabulary (general dialogue cues, not sample wording) ----------
_OFFER_ANYWHERE = re.compile(
    r"\b(would you like|do you want|want me to|if you(?:'d| would)? like|happy to|"
    r"anything else|else would you|shall we also)\b",
    re.I,
)
_OFFER_START = re.compile(r"^(shall|should|can|may|could)\s+i\b", re.I)
_WH_START = re.compile(r"^(which|what)\b", re.I)
_ADDRESSES_USER = re.compile(
    r"\b(?:do|did|would|will|can)\s+you\b|\b(?:should|shall|must|do)\s+(?:i|we)\b|"
    r"\byou\s+(?:want|prefer|need|have|mean|intend)\b",
    re.I,
)
_YOUR = re.compile(r"\byour\b", re.I)
_CHOICE_NOUN = re.compile(
    r"\b(goal|goals|objective|objectives|direction|option|options|target|targets|"
    r"constraint|constraints|preference|priority|priorities|requirement|requirements|"
    r"limit|limits|criterion|criteria|outcome)\b",
    re.I,
)
_DIRECT_REQUEST = re.compile(
    r"\b(do you have (?:a|an|any) (?:preferred|specific|particular|target|required)|"
    r"(?:could|can|would) you (?:please )?(?:specify|clarify|confirm|choose|select|provide|"
    r"tell me|let me know)|please (?:specify|clarify|confirm|choose|select|provide|tell me))\b",
    re.I,
)
_DEFERRAL = re.compile(
    r"\b(before i (?:can )?\w+|i need (?:one|a|some|more|your)?\s*\w*\s*"
    r"(?:clarification|input|decision|information)|(?:don[’']t|do not) want to guess|"
    r"need to know|tell me which|let me know which)\b",
    re.I,
)


def _strip_for_analysis(text: str) -> str:
    """Remove code, quotations and table rows so examples are never read as requests."""
    lines_out: list[str] = []
    in_fence = False
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = line.strip()
        if stripped.startswith(">"):
            continue  # block quotation
        if stripped.startswith("|") and stripped.endswith("|"):
            continue  # table row (choices are read from prose questions, not cells)
        lines_out.append(line)
    s = "\n".join(lines_out)
    s = re.sub(r"`[^`\n]*`", " ", s)  # inline code
    s = re.sub(r"\\\(.*?\\\)|\\\[.*?\\\]|\$\$.*?\$\$", " ", s, flags=re.S)  # math
    s = re.sub(r"“[^”\n]{0,200}”|‘[^’\n]{0,200}’", " ", s)  # curly quotations
    s = re.sub(r'"[^"\n]{0,200}"', " ", s)  # straight quotations
    s = s.replace("**", "").replace("__", "")
    return s


def _sentences(text: str) -> list[str]:
    parts: list[str] = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)", text):
        flat = " ".join(block.split())
        if not flat:
            continue
        parts.extend(p.strip() for p in re.split(r"(?<=[.!?])\s+", flat) if p.strip())
    return parts


def parse_intent_signal(text: str) -> tuple[str, dict[str, Any]]:
    """Strictly parse trailing intent marker lines from a completed reply.

    Only marker lines at the very end of the reply (after trailing whitespace) and outside
    any open code fence count. They are removed from the returned body and recorded in the
    signal. Marker-like text anywhere else is left untouched and ignored.

    Returns
    -------
    tuple[str, dict]
        ``(visible_body, signal)`` where ``signal`` has ``status``, ``value`` and ``raw``.
    """
    src = str(text or "")
    lines = src.split("\n")
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    raw: list[str] = []
    cut = end
    while cut > 0 and _MARKER_LINE_RE.match(lines[cut - 1]):
        raw.insert(0, lines[cut - 1].strip())
        cut -= 1
    if not raw:
        return _parse_inline_suffix(src, lines, end)
    fence_count = sum(1 for ln in lines[:cut] if _FENCE_RE.match(ln))
    if fence_count % 2 == 1:
        # Marker sits inside an unclosed code block: treat as literal text, not control.
        return src, _absent("marker_text_inside_open_code_fence")
    body = "\n".join(lines[:cut]).rstrip()
    values: list[str] = []
    malformed = False
    for r in raw:
        m = _MARKER_LINE_RE.match(r)
        val = (m.group("val") if m else "").strip().lower()
        if val in ("answer", "clarification"):
            values.append(val)
        else:
            malformed = True
    distinct = sorted(set(values))
    if len(distinct) > 1:
        status, value = "conflicting", None
    elif malformed and not distinct:
        status, value = "malformed", None
    elif malformed:
        status, value = "conflicting", None
    else:
        status, value = "valid", distinct[0]
    return body, {"status": status, "value": value, "raw": raw[:4],
                  "parser_policy": INTENT_PARSER_POLICY, "placement": "standalone_line",
                  "format": "canonical" if status == "valid" and len(raw) == 1 else (
                      "duplicate_lines" if status == "valid" else "invalid"),
                  "recognized_value": value, "raw_suffix": None,
                  "decision_basis": "trailing_marker_lines",
                  "transformations": ["marker_lines_removed_from_display_and_history"]}


def _absent(basis: str) -> dict[str, Any]:
    """No explicit signal. ``basis`` separates "no marker" from literal marker text."""
    return {"status": "absent", "value": None, "raw": [], "parser_policy": INTENT_PARSER_POLICY,
            "placement": None, "format": None, "recognized_value": None, "raw_suffix": None,
            "decision_basis": basis, "transformations": []}


def _indent_width(line: str) -> int:
    """Leading indentation in columns (tab stops every four columns)."""
    width = 0
    for ch in line:
        if ch == " ":
            width += 1
        elif ch == "\t":
            width += 4 - width % 4
        else:
            break
    return width


def _code_context(lines: list[str], idx: int) -> str | None:
    """Return ``"fenced"`` or ``"indented"`` when ``lines[idx]`` is code, else ``None``.

    A conservative Markdown reading for the inline-suffix rule (2C.2A.2, parser /3). A fence
    stays open until a line of the same character, at least as long, with nothing after the
    run; an unclosed fence runs to the end. A line indented four or more columns is code when
    it starts the reply or follows a blank line, a heading, a closed fence or other indented
    code; a paragraph continuation is not. Ambiguous readings (for example a list item
    continuation) count as code so the text is preserved.
    """
    fence: tuple[str, int] | None = None
    can_start_indented = True  # start of reply: not inside a paragraph
    in_indented = False
    for i, line in enumerate(lines[: idx + 1]):
        last = i == idx
        if fence is not None:
            if last:
                return "fenced"
            m = _FENCE_RUN_RE.match(line)
            run = m.group("run") if m else ""
            if run and run[0] == fence[0] and len(run) >= fence[1] and not line[m.end():].strip():
                fence = None
                can_start_indented = True
            continue
        if not line.strip():
            can_start_indented = True  # an indented block also continues over blank lines
            continue
        if _indent_width(line) >= 4 and (can_start_indented or in_indented):
            if last:
                return "indented"
            in_indented = True
            can_start_indented = False
            continue
        in_indented = False
        m = _FENCE_RUN_RE.match(line)
        if m:
            if last:
                return "fenced"
            fence = (m.group("run")[0], len(m.group("run")))
            continue
        can_start_indented = bool(_ATX_HEADING_RE.match(line))
    return None


def _parse_inline_suffix(src: str, lines: list[str], end: int) -> tuple[str, dict[str, Any]]:
    """2C.2A.2: recognize one exact terminal suffix such as ``Result. [[thermalfea-intent:
    answer]]`` (explicit but noncanonical). Anything ambiguous stays literal text.

    Not a signal: marker text in the middle of a line, inside inline code, an open code
    fence or an indented code block, in a block quotation, adjacent to prose without
    whitespace, after another marker, or with a value outside the supported vocabulary.
    The original reply is never edited; only the returned display/history body omits a
    recognized suffix.
    """
    if end == 0:
        return src, _absent("no_marker")
    if not _ANY_MARKER_RE.search(src):
        return src, _absent("no_marker")
    last = lines[end - 1]
    m = _INLINE_SUFFIX_RE.match(last)
    if m is None:
        return src, _absent("marker_text_not_a_terminal_signal")
    prose = m.group("prose")
    if prose.lstrip().startswith(">"):
        return src, _absent("marker_text_in_block_quotation")
    if _ANY_MARKER_RE.search(prose):
        return src, _absent("marker_text_not_a_terminal_signal")
    if prose.count("`") % 2 == 1:
        return src, _absent("marker_text_inside_inline_code")
    code = _code_context(lines, end - 1)
    if code == "fenced":
        return src, _absent("marker_text_inside_open_code_fence")
    if code == "indented":
        return src, _absent("marker_text_inside_indented_code")
    val = m.group("val")
    body = "\n".join([*lines[:end - 1], prose]).rstrip()
    return body, {"status": "valid", "value": val, "raw": [f"[[thermalfea-intent: {val}]]"],
                  "parser_policy": INTENT_PARSER_POLICY, "placement": "inline_suffix",
                  "format": "noncanonical_inline", "recognized_value": val,
                  "raw_suffix": m.group("suffix"),
                  "decision_basis": "exact_terminal_suffix_after_prose",
                  "transformations": ["inline_suffix_removed_from_display_and_history"]}


def infer_intent(body: str) -> dict[str, Any]:
    """Conservative fallback for unmarked replies (approximate by design).

    Returns ``{"intent", "rule", "excerpt"}`` with intent ``clarification`` only for a
    clear direct request addressed to the engineer for a missing goal, choice or
    constraint; ``answer`` when the reply contains no request at all (or only optional
    offers); and ``unknown`` otherwise.
    """
    analysed = _strip_for_analysis(str(body or "")[:MAX_CLASSIFY_CHARS])
    sentences = _sentences(analysed)
    has_deferral = bool(_DEFERRAL.search(analysed))
    questions: list[str] = []
    offers = 0
    for s in sentences:
        if _DIRECT_REQUEST.search(s) and not _OFFER_ANYWHERE.search(s):
            return {
                "intent": "clarification",
                "rule": "direct_request_for_input",
                "excerpt": s[:200],
            }
        if not s.endswith("?"):
            continue
        if _OFFER_ANYWHERE.search(s) or _OFFER_START.search(s):
            offers += 1
            continue
        questions.append(s)
    for q in questions:
        wh = bool(_WH_START.search(re.sub(r"^[^A-Za-z]+", "", q)) or re.search(
            r"[,:;]\s*(?:so\s+)?(which|what)\b", q, re.I
        ))
        if not wh:
            continue
        if _ADDRESSES_USER.search(q) or (_YOUR.search(q) and _CHOICE_NOUN.search(q)):
            return {
                "intent": "clarification",
                "rule": "question_addressed_to_engineer",
                "excerpt": q[:200],
            }
        if _CHOICE_NOUN.search(q) and has_deferral:
            return {
                "intent": "clarification",
                "rule": "choice_question_with_deferral",
                "excerpt": q[:200],
            }
    if not questions:
        return {
            "intent": "answer",
            "rule": "only_optional_offers" if offers else "no_request_found",
            "excerpt": None,
        }
    return {"intent": "unknown", "rule": "unclassified_question", "excerpt": questions[0][:200]}


def classify_completed_reply(text: str) -> tuple[str, dict[str, Any]]:
    """Classify a reply that finished normally (``finish_reason`` stop, no tool calls).

    Returns ``(visible_body, intent_record)``. ``intent_record`` contains ``intent``,
    ``intent_basis``, ``next_action``, ``intent_signal`` and ``intent_inference``.
    """
    body, signal = parse_intent_signal(text)
    inference = infer_intent(body)
    if signal["status"] == "valid":
        intent = signal["value"]
        basis = "explicit_signal"
    elif inference["intent"] in ("clarification", "answer"):
        intent = inference["intent"]
        basis = "inferred"
    else:
        intent = "unknown"
        basis = "unknown"
    consistency = None
    if signal["status"] == "valid" and inference["intent"] == "clarification" and (
        intent == "answer"
    ):
        consistency = "inference_disagrees"
    next_action = {"clarification": "user_input", "answer": "none"}.get(intent, "unknown")
    return body, {
        "intent_schema": INTENT_SCHEMA,
        "intent": intent,
        "intent_basis": basis,
        "next_action": next_action,
        "intent_signal": {**signal, "version": INTENT_SIGNAL_VERSION},
        "intent_inference": {**inference, "approximate": True},
        "intent_consistency": consistency,
    }


def not_evaluated_intent(reason: str) -> dict[str, Any]:
    """Intent record for questions that did not complete normally (stop, error, limits)."""
    return {
        "intent_schema": INTENT_SCHEMA,
        "intent": "unknown",
        "intent_basis": "unknown",
        "next_action": "unknown",
        "intent_signal": {
            "status": "not_evaluated",
            "value": None,
            "raw": [],
            "version": INTENT_SIGNAL_VERSION,
            "reason": reason,
        },
        "intent_inference": None,
        "intent_consistency": None,
    }
