"""Offline regressions for Workbench 2C.0.3 controller corrections (WB-27).

WB-27: a reply whose visible body is empty after the intent control marker is separated
(marker-only, whitespace or no content) must never become a successful answer or
clarification, and the application's own diagnostic must never enter later history.
All tests use injected recording transports and temporary profile stores.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from workbench_fakes import RecordingTransport, make_controller, tool_call

from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)

DIAGNOSTIC = "The model returned an empty response."


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


def _session(tmp_path: Path, script: list[Any]):  # noqa: ANN202
    transport = RecordingTransport(script)
    ctrl, _cache, handle = make_controller(tmp_path, transport)
    st, auth = ctrl.authorize(handle)
    assert st == 200
    return ctrl, transport, auth["conversation_id"], handle


def _ask(ctrl, cid, handle, rid, q):  # noqa: ANN001, ANN202
    return ctrl.ask(conversation_id=cid, snapshot_handle=handle, request_id=rid, question=q)


def _terminal_events(trace: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        e for e in trace["events"]
        if e["type"].startswith("question_") and e["type"] != "question_accepted"
    ]


@pytest.mark.parametrize(
    "content",
    [
        "[[thermalfea-intent: answer]]",
        "[[thermalfea-intent: clarification]]",
        "  \n\t \n",
        "",
        None,
        "\n\n[[thermalfea-intent: answer]]\n",
    ],
)
def test_wb27_empty_visible_reply_is_incomplete_without_calculation(
    tmp_path: Path, content: str | None
) -> None:
    ctrl, transport, cid, handle = _session(tmp_path, [
        ({"content": content}, "stop"),
        ({"content": "Q = 333.33 W."}, "stop"),
    ])
    st, r1 = _ask(ctrl, cid, handle, "q1", "What is the heat rate?")
    assert r1["status"] == "error", r1
    assert r1["termination"] == "empty_reply"
    assert r1["error_code"] == "empty_reply"
    assert r1["ok"] is False
    assert r1["intent"] == "unknown" and r1["intent_basis"] == "unknown"
    assert r1["intent_signal"]["status"] == "not_evaluated"
    assert r1["clarification"] is False
    assert r1["error"]  # visible diagnostic for the engineer
    terminal = _terminal_events(r1["trace"])
    assert [e["type"] for e in terminal] == ["question_failed"]
    assert len(transport.bodies) == 1  # no automatic retry or extra request

    # Usage of the empty call is still accounted exactly once.
    assert r1["usage_totals"]["real"]["provider_calls"] == 1

    # The next prompt carries no prior exchange and never the app diagnostic.
    st2, r2 = _ask(ctrl, cid, handle, "q2", "And the joint drop?")
    assert st2 == 200 and r2["status"] == "answer_ready"
    wire = json.dumps(transport.bodies[1]["messages"], ensure_ascii=False)
    assert DIAGNOSTIC not in wire
    non_system = json.dumps(transport.bodies[1]["messages"][1:], ensure_ascii=False)
    assert "thermalfea-intent" not in non_system
    assert [m["role"] for m in transport.bodies[1]["messages"]] == ["system", "user"]

    _, exp = ctrl.export_investigation(conversation_id=cid, fmt="both")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    q1 = doc["questions"][0]
    assert q1["status"] == "error" and q1["incomplete"] is True
    assert q1["termination"] == "empty_reply"
    assert not (q1.get("response_text") or "").strip()
    assert exp["markdown"] == render_investigation_markdown(doc)
    assert "execution `error` / `empty_reply`" in exp["markdown"]
    proj = doc["questions"][1]["history_projection"]
    assert proj["included_count"] == 0
    assert any(
        e["question_id"] == "q1" and "excluded_incomplete_status" in e["reason"]
        for e in proj["excluded_questions"]
    )


def test_wb27_marker_only_after_calculation_keeps_evidence_as_partial(tmp_path: Path) -> None:
    ctrl, transport, cid, handle = _session(tmp_path, [
        ({"content": None, "tool_calls": [tool_call("call_1", "compare_joint", {})]},
         "tool_calls"),
        ({"content": "[[thermalfea-intent: clarification]]"}, "stop"),
        ({"content": "Follow-up answer."}, "stop"),
    ])
    st, r1 = _ask(ctrl, cid, handle, "q1", "Improve the joint.")
    assert r1["status"] == "partial" and r1["termination"] == "empty_reply"
    assert r1["trace"]["incomplete"] is True
    assert r1["error_code"] == "empty_reply"
    assert len(r1["calculations"]) == 1 and r1["evidence_generated"] is True
    assert r1["intent"] == "unknown"
    assert [e["type"] for e in _terminal_events(r1["trace"])] == ["question_partial"]
    assert len(transport.bodies) == 2

    _ask(ctrl, cid, handle, "q2", "Next question.")
    wire = json.dumps(transport.bodies[2]["messages"], ensure_ascii=False)
    assert DIAGNOSTIC not in wire
    assert [m["role"] for m in transport.bodies[2]["messages"]] == ["system", "user"]

    _, exp = ctrl.export_investigation(conversation_id=cid, fmt="both")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    q1 = doc["questions"][0]
    assert q1["status"] == "partial" and len(q1["evidence_ids"]) == 1
    assert doc["evidence"][0]["source_question_id"] == "q1"


@pytest.mark.parametrize(
    ("content", "status", "text"),
    [
        ("Q = 333.33 W.\n\n[[thermalfea-intent: answer]]", "answer_ready", "Q = 333.33 W."),
        ("Which target heat rate?\n[[thermalfea-intent: clarification]]",
         "clarification_needed", "Which target heat rate?"),
        ("Use this line:\n```text\n[[thermalfea-intent: answer]]\n```",
         "answer_ready", "Use this line:\n```text\n[[thermalfea-intent: answer]]\n```"),
        ("Q = 333.33 W.", "answer_ready", "Q = 333.33 W."),
    ],
)
def test_wb27_ordinary_replies_and_literal_code_unchanged(
    tmp_path: Path, content: str, status: str, text: str
) -> None:
    ctrl, _t, cid, handle = _session(tmp_path, [({"content": content}, "stop")])
    _, r = _ask(ctrl, cid, handle, "q1", "Heat rate?")
    assert r["status"] == status and r["text"] == text
    assert [e["type"] for e in _terminal_events(r["trace"])] == ["question_completed"]


def test_wb27_validator_rejects_completed_status_with_blank_text(tmp_path: Path) -> None:
    ctrl, _t, cid, handle = _session(tmp_path, [({"content": "Q = 333.33 W."}, "stop")])
    _ask(ctrl, cid, handle, "q1", "Heat rate?")
    _, exp = ctrl.export_investigation(conversation_id=cid, fmt="json")
    doc = exp["export"]
    assert validate_investigation_export(doc) == []
    doc["questions"][0]["response_text"] = "   "
    errs = validate_investigation_export(doc)
    assert any("blank response_text" in e for e in errs), errs
