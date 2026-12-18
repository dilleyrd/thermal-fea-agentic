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


# ---------------------------------------------------------------------------
# WB-29: static asset containment is component-aware
# ---------------------------------------------------------------------------


def _raw_get(port: int, raw_path: str) -> tuple[int, str, bytes]:
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest("GET", raw_path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", f"127.0.0.1:{port}")
        conn.endheaders()
        resp = conn.getresponse()
        return resp.status, resp.getheader("Content-Type") or "", resp.read()
    finally:
        conn.close()


def test_wb29_static_root_rejects_prefix_sibling_and_serves_assets(tmp_path: Path) -> None:
    import threading

    from thermalfea.study.workbench import create_workbench_server, export_sample_snapshot

    web = tmp_path / "web" / "workbench"
    (web / "vendor" / "fonts").mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>ok</title>", encoding="utf-8")
    (web / "app.js").write_text("export const ok = 1;\n", encoding="utf-8")
    (web / "vendor" / "fonts" / "F.woff2").write_bytes(b"wOF2fake")
    sibling = tmp_path / "web" / "workbench-old"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("SIBLING-SECRET", encoding="utf-8")
    (tmp_path / "web" / "outside.txt").write_text("PARENT-SECRET", encoding="utf-8")

    server = create_workbench_server(
        lambda s: export_sample_snapshot("wall"),
        port=0,
        web_dir=web,
        available_samples=[{"key": "wall", "label": "Wall", "description": ""}],
        default_sample="wall",
        profile_store_path=tmp_path / "p.json",
    )
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        st, ctype, body = _raw_get(port, "/app.js")
        assert st == 200 and ctype.startswith("application/javascript") and b"ok" in body
        st, ctype, _ = _raw_get(port, "/vendor/fonts/F.woff2")
        assert st == 200 and ctype == "font/woff2"
        st, _, body = _raw_get(port, "/")
        assert st == 200 and b"<title>ok" in body
        for raw in (
            "/../workbench-old/secret.txt",
            "/..%2Fworkbench-old/secret.txt",
            "/../outside.txt",
            "/vendor/../../workbench-old/secret.txt",
        ):
            st, _, body = _raw_get(port, raw)
            assert st == 404, raw
            assert b"SECRET" not in body
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# WB-30: unchanged polls omit the trace; any change (incl. late accounting) re-sends it
# ---------------------------------------------------------------------------


def test_wb30_events_state_token_unchanged_and_late_accounting(tmp_path: Path) -> None:
    ctrl, _t, cid, handle = _session(tmp_path, [
        ({"content": None, "tool_calls": [tool_call("c1", "compare_joint", {})]}, "tool_calls"),
        ({"content": "Q = 333.33 W."}, "stop"),
    ])
    _ask(ctrl, cid, handle, "q1", "Heat rate?")
    st, full = ctrl.get_events(conversation_id=cid, request_id="q1", after_seq=0)
    assert st == 200 and full["unchanged"] is False and full["trace"] and full["usage"]
    token = full["state_token"]
    st, idle = ctrl.get_events(
        conversation_id=cid, request_id="q1", after_seq=full["last_seq"], since_token=token
    )
    assert idle["unchanged"] is True and idle["state_token"] == token
    assert "trace" not in idle and "usage" not in idle
    assert idle["terminal"] is True and idle["last_seq"] == full["last_seq"]

    full_bytes = len(json.dumps(full))
    idle_bytes = len(json.dumps(idle))
    assert idle_bytes * 10 < full_bytes  # controlled measurement, reported in CONTINUE.md

    # Late accounting with an unchanged event sequence must still be delivered.
    qrec = ctrl._conv.questions_by_id["q1"]  # noqa: SLF001 - focused white-box check
    with ctrl._lock:  # noqa: SLF001
        qrec.accounting_adjustments.append({"kind": "late_settlement", "cost_usd": 0.0002})
    st, late = ctrl.get_events(
        conversation_id=cid, request_id="q1", after_seq=full["last_seq"], since_token=token
    )
    assert late["unchanged"] is False and late["last_seq"] == full["last_seq"]
    assert late["trace"]["accounting_adjustments"][-1]["kind"] == "late_settlement"
    assert late["state_token"] != token

    # A reconnect/full sync (no token) always returns the complete trace.
    st, again = ctrl.get_events(conversation_id=cid, request_id="q1", after_seq=0)
    assert again["unchanged"] is False and again["trace"]["request_id"] == "q1"
