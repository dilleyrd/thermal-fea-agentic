"""B1: a result permission carries the owner's comparison order, and ends when withdrawn.

Offline: the scripted fixture or an isolated recording transport; local workers in disposable
studies.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study, save
from test_workbench_3a_assistant import Client, ask, serve, stop
from test_workbench_3a_study import plate
from test_workbench_3b_assistant import COMPARE_Q, export, offline, session, solve, state
from wb2c2a import RecordingTransport, answer, tool_call, tools

SOFT = {"name": "Soft", "k": {"value": 25, "unit": "W/(m K)"}}


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def two_runs(c: Client) -> tuple[dict[str, str], str, str]:
    _view, auth = new_study(c)
    save(c, auth, plate(), 0, "op-save-r1")
    r1 = solve(c, auth)
    save(c, auth, plate(material=SOFT), 1, "op-save-r2")
    return auth, r1, solve(c, auth)


def deltas(op: dict[str, Any]) -> tuple[float, float]:
    rows = {r["id"]: r["delta"] for r in op["result"]["rows"]}
    return rows["Q:Left condition"], rows["Q:Right condition"]


def test_the_allowed_order_decides_the_signs_and_a_new_order_needs_a_new_permission(
        tmp_path: Path) -> None:
    server, c = offline(tmp_path)
    try:
        auth, r1, r2 = two_runs(c)
        before = state(c, auth)
        handle, conv = session(c, auth, results=[r1, r2])
        first = ask(c, handle, conv, "q1", COMPARE_Q)["operations"][0]
        assert deltas(first) == (pytest.approx(-10, abs=1e-3), pytest.approx(10, abs=1e-3))
        c.ok("/api/live/revoke", {"conversation_id": conv})
        status, out = c.post("/api/live/ask", {
            "conversation_id": conv, "snapshot_handle": handle, "request_id": "q2",
            "question": COMPARE_Q})
        assert status == 403 and out["error_code"] == "engineering_consent_revoked"
        old = export(c, conv)  # the original exchange stays readable, in its own order
        assert [o["tool"] for o in old["native_operations"]] == ["compare_runs"]
        assert deltas(old["native_operations"][0]) == deltas(first)
        assert [(g["run_id"], g["role"]) for g in
                old["native_operations"][0]["authorization"]["grants"]["results"]] == [
            (r1, "baseline"), (r2, "comparison")]

        handle, conv = session(c, auth, results=[r2, r1])
        swapped = ask(c, handle, conv, "q1", COMPARE_Q)["operations"][0]
        assert swapped["result"]["baseline"]["run_id"] == r2
        assert swapped["result"]["comparison"]["run_id"] == r1
        assert deltas(swapped) == (pytest.approx(10, abs=1e-3), pytest.approx(-10, abs=1e-3))
        table = c.ok("/api/study/results", {"study_handle": auth["study_handle"],
                                            "baseline": r2, "comparison": r1})
        assert deltas({"result": table}) == deltas(swapped)
        assert any(f"Rev2 ({r2}) as baseline and Rev1 ({r1}) as comparison" in p
                   for p in export(c, conv)["authority"]["powers"])

        handle, conv = session(c, auth, results=[r1])  # one run stays possible, without a role
        op = ask(c, handle, conv, "q1", "What is the heat rate through the left edge?")
        assert op["operations"][0]["result"]["source"]["run_id"] == r1
        assert "role" not in op["operations"][0]["authorization"]["grants"]["results"][0]
        after = state(c, auth)
        assert after["runs"] == before["runs"] and after["revisions"] == before["revisions"]
    finally:
        stop(server)


def test_a_result_read_after_withdrawal_is_refused_even_during_a_reply(tmp_path: Path) -> None:
    hold: dict[str, Any] = {}

    def late(_req: dict[str, Any]) -> Any:
        c.ok("/api/live/revoke", {"conversation_id": hold["conv"]})
        return tools(tool_call("c1", "compare_runs", {}))

    t = RecordingTransport([late, answer("unused")])
    server, c = serve(tmp_path, t)
    try:
        auth, r1, r2 = two_runs(c)
        src = c.ok("/api/study/assistant", {**auth, "grants": {"results": [r1, r2]}})
        _st, need = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        other = c.ok("/api/study/assistant", {**auth, "grants": {"results": [r2, r1]}})
        _st, need2 = c.post("/api/live/authorize", {"snapshot_handle": other["snapshot_handle"]})
        d, d2 = need["disclosure"], need2["disclosure"]
        assert d["scope_digest"] != d2["scope_digest"], "the order is part of the consent"
        wrong = {"acknowledged": True, **{k: d2[k] for k in d2["consent_fields"]},
                 "scope_digest": d["scope_digest"]}
        assert c.post("/api/live/authorize", {"snapshot_handle": other["snapshot_handle"],
                                              "engineering_consent": wrong})[0] == 428

        handle, hold["conv"] = session(c, auth, results=[r1, r2])
        _status, out = c.post("/api/live/ask", {
            "conversation_id": hold["conv"], "snapshot_handle": handle, "request_id": "q1",
            "question": COMPARE_Q})
        assert "completed" not in [o["outcome"] for o in out.get("operations") or []], out
        assert len(t.bodies) == 1 and "20.0" not in json.dumps(out.get("operations") or [])
    finally:
        stop(server)


def test_ending_an_earlier_session_late_does_not_stop_the_current_one(tmp_path: Path) -> None:
    hold: dict[str, Any] = {}

    def slow(_req: dict[str, Any]) -> Any:
        c.ok("/api/live/revoke", {"conversation_id": hold["old"]})
        return tools(tool_call("c1", "compare_runs", {}))

    t = RecordingTransport([slow, answer("Done.")])
    server, c = serve(tmp_path, t)
    try:
        auth, r1, r2 = two_runs(c)
        _h, hold["old"] = session(c, auth, results=[r1, r2])
        handle, conv = session(c, auth, results=[r2, r1])
        res = ask(c, handle, conv, "q1", COMPARE_Q)
        assert [o["outcome"] for o in res["operations"]] == ["completed"]
        assert deltas(res["operations"][0])[0] == pytest.approx(10, abs=1e-3)
    finally:
        stop(server)
