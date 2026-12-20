"""2C.2A.2 follow-up: inline intent marker text inside code stays literal.

The inline-suffix rule must not treat an example inside an indented code block or an
unclosed fenced block as a control signal. Fence state respects the opening character and
length (a backtick line cannot close a tilde fence; a shorter same-character line cannot
close a longer fence), and an unclosed block extends to the end of the reply. Ordinary
indented prose (a paragraph continuation) is not code. Ambiguity preserves the text.
Offline recording transports only; the system instructions are unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from wb2c2a import RecordingTransport
from workbench_fakes import make_controller

from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_intent import (
    INTENT_PARSER_POLICY,
    classify_completed_reply,
    parse_intent_signal,
)

M = "[[thermalfea-intent: answer]]"

INDENTED = "Literal example:\n\n    Done. [[thermalfea-intent: answer]]"
MIXED = "~~~~text\n```\nDone. [[thermalfea-intent: answer]]"

#: Marker text that must stay literal: (id, reply, expected decision_basis).
LITERAL = [
    ("indented_after_blank", INDENTED, "marker_text_inside_indented_code"),
    ("mixed_fence_backtick_cannot_close_tilde", MIXED, "marker_text_inside_open_code_fence"),
    ("shorter_same_char_cannot_close", f"````\n```\nDone. {M}",
     "marker_text_inside_open_code_fence"),
    ("closer_with_info_string_cannot_close", f"```\n```text\nDone. {M}",
     "marker_text_inside_open_code_fence"),
    ("unclosed_fence_runs_to_end", f"Intro.\n\n~~~\na\n\nb\n\nDone. {M}",
     "marker_text_inside_open_code_fence"),
    ("indented_at_start_of_reply", f"    Done. {M}", "marker_text_inside_indented_code"),
    ("tab_indented_after_blank", f"Example:\n\n\tDone. {M}",
     "marker_text_inside_indented_code"),
    ("indented_block_continues_over_blank", f"Example:\n\n    a = 1\n\n    Done. {M}",
     "marker_text_inside_indented_code"),
    ("indented_after_heading", f"# Example\n    Done. {M}", "marker_text_inside_indented_code"),
    # Ambiguous (list continuation or code): preserved.
    ("indented_after_list_item_and_blank", f"- item\n\n    Done. {M}",
     "marker_text_inside_indented_code"),
]

#: Positive controls: still an explicit inline signal.
INLINE_OK = [
    ("ordinary_inline_prose", f"The wall loses 12.5 W. {M}", "The wall loses 12.5 W."),
    ("after_closed_backtick_fence", f"Code:\n\n```\nx = 1\n```\n\nDone. {M}",
     "Code:\n\n```\nx = 1\n```\n\nDone."),
    ("after_closed_tilde_fence_with_inner_backticks",
     f"~~~~text\n```\n~~~~\nDone. {M}", "~~~~text\n```\n~~~~\nDone."),
    ("longer_same_char_closes", f"```\ncode\n`````\nDone. {M}", "```\ncode\n`````\nDone."),
    ("indented_paragraph_continuation",
     f"The result holds for this case\n    and the next one. {M}",
     "The result holds for this case\n    and the next one."),
    ("after_closed_indented_block", f"Example:\n\n    a = 1\n\nDone. {M}",
     "Example:\n\n    a = 1\n\nDone."),
    ("three_space_indent_is_prose", f"Note:\n\n   Done. {M}", "Note:\n\n   Done."),
]


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def test_parser_policy_identifies_code_aware_inline_rule() -> None:
    assert INTENT_PARSER_POLICY == "thermalfea-intent-parser/3"


@pytest.mark.parametrize(("cid", "text", "basis"), LITERAL, ids=[c[0] for c in LITERAL])
def test_marker_in_code_stays_literal(cid: str, text: str, basis: str) -> None:
    body, sig = parse_intent_signal(text)
    assert body == text  # nothing removed
    assert sig["status"] == "absent" and sig["placement"] is None
    assert sig["decision_basis"] == basis
    assert sig["transformations"] == []
    shown, rec = classify_completed_reply(text)
    assert shown == text
    assert rec["intent_basis"] != "explicit_signal"
    assert rec["intent_inference"]["intent"] in ("answer", "clarification", "unknown")
    assert rec["intent_basis"] == ("inferred" if rec["intent_inference"]["intent"] in (
        "answer", "clarification") else "unknown")  # inference still available


@pytest.mark.parametrize(("cid", "text", "display"), INLINE_OK, ids=[c[0] for c in INLINE_OK])
def test_inline_suffix_outside_code_is_recognized(cid: str, text: str, display: str) -> None:
    body, sig = parse_intent_signal(text)
    assert sig["status"] == "valid" and sig["value"] == "answer"
    assert sig["placement"] == "inline_suffix"
    assert body == display


def test_standalone_line_behavior_unchanged() -> None:
    body, sig = parse_intent_signal(f"Answer.\n{M}")
    assert (body, sig["status"], sig["placement"]) == ("Answer.", "valid", "standalone_line")
    body, sig = parse_intent_signal(f"```\ncode\n{M}")
    assert sig["decision_basis"] == "marker_text_inside_open_code_fence" and body.endswith(M)


@pytest.mark.parametrize("text", [INDENTED, MIXED], ids=["indented", "mixed"])
def test_controller_keeps_literal_example_in_original_display_and_history(
    tmp_path: Path, text: str
) -> None:
    reply = ({"content": text}, "stop")
    probe = ({"content": f"Probe.\n{M}"}, "stop")
    t = RecordingTransport([reply, probe])
    ctrl, _cache, h = make_controller(tmp_path, t)
    _, auth = ctrl.authorize(h)
    conv = auth["conversation_id"]
    _, r1 = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q1", question="A?")
    _, r2 = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q2", question="B?")
    assert r2["status"] == "answer_ready"
    assert r1["text"] == text  # displayed
    history = [m["content"] for m in t.bodies[1]["messages"] if m["role"] == "assistant"]
    assert history == [text]  # eligible next-turn history keeps the example
    _, exp = ctrl.export_investigation(conversation_id=conv, fmt="json")
    doc: dict[str, Any] = exp["export"]
    assert validate_investigation_export(doc) == []
    assert render_investigation_markdown(json.loads(json.dumps(doc)))
    q1 = next(q for q in doc["questions"] if q["question_id"] == "q1")
    (resp,) = q1["responses"]
    assert resp["original"]["text"] == text
    assert resp["display_text"] == text
    assert not any("Inline intent suffix removed" in x for x in resp["transformations"])
    assert q1["intent_signal"]["status"] == "absent"
    assert q1["intent_signal"]["parser_policy"] == "thermalfea-intent-parser/3"
    assert q1["intent_basis"] != "explicit_signal"
