"""3F: the engineering decision history links a request to its verified result, and says who.

The chain runs over the offline scripted investigation, so the refused call, its correction, the
engineer's own edit, the approval, the run and the kept reading are real records of one study.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, serve, stop
from test_workbench_3b_assistant import session, solve, state
from test_workbench_3c_assistant import offline, save, seq
from test_workbench_3e_connection import R1, R2
from test_workbench_3e_live_findings import _runs
from wb2c2a import RecordingTransport, answer, tools
from workbench_fakes import FAKE_KEY

from thermalfea.study import decision_history as dh
from thermalfea.study.workbench_study import OPERATOR_ENV

ASK = ("Investigate how the hole affects heat transfer through the assembly. Is the existing "
       "mesh sufficient for evaluating total heat transfer? Recommend a refinement strategy, "
       "explain why, and help me check it. Ask before saving changes or starting a solve.")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def events(c: Any, auth: dict[str, str], **want: Any) -> list[dict[str, Any]]:
    return c.ok("/api/study/history", {**auth, **want})["events"]


def one(c: Any, auth: dict[str, str], eid: str) -> dict[str, Any]:
    return c.ok("/api/study/history", {**auth, "event_id": eid})["event"]


def test_one_heat_rate_can_be_traced_to_the_request_after_reopening(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(OPERATOR_ENV, "Test operator")
    # the limits of a profile made in the page: the script needs eight tool calls
    monkeypatch.setattr("test_workbench_3a_assistant.make_offline_fixture_config",
                        _config)
    server, c = offline(tmp_path)
    try:
        _v, auth = new_study(c)
        r1, r2 = _runs(c, auth, R1, R2)
        handle, conv = session(c, auth, plan=True, model=True, mesh=True, results=[r1, r2])
        res = ask(c, handle, conv, "q1", ASK)
        assert res["status"] == "answer_ready", res
        (prop,) = res["proposals"]
        view = state(c, auth)
        c.ok("/api/study/plan", {**auth, "action": "use", "suggestion_id": view["plan"][
            "suggestion"]["suggestion_id"]})
        c.ok("/api/study/adopt", {**auth, "conversation_id": conv, "draft_seq": seq(c),
                                  "proposal_id": prop["proposal_id"]})
        c.ok("/api/study/model/edit", {
            **auth, "draft_seq": seq(c), "label": "Edited", "operations": [
                {"op": "set_refinement", "index": 0, "size_min": {"value": 0.8, "unit": "mm"}}]})
        save(c, auth)
        r3 = solve(c, auth)
        c.ok("/api/study/plan", {**auth, "action": "keep", "run_ids": [r2, r3],
                                 "load": "Hot side"})
        key = state(c, auth)["study"]["study_key"]
        c.ok("/api/study/close", auth)
        back = c.ok("/api/study/reopen", {"study_key": key})
        auth = {"study_handle": back["study"]["handle"], "lease": back["lease"]}

        every = events(c, auth)
        by = {e["id"]: e for e in every}
        assert [e["time"] for e in every] == sorted(e["time"] for e in every)
        assert all("details" not in e for e in every)
        # job <- authorization <- save <- review <- proposal <- reply <- request <- access
        chain, eid = [], f"job:{r3}"
        while eid:
            chain.append(by[eid]["kind"])
            eid = by[eid]["from"][0] if by[eid]["from"] else None
        assert chain == ["run", "run", "save", "review", "proposal", "reply", "request",
                         "access", "access"], chain  # sending allowed, reading allowed
        assert by[f"job:{r3}"]["state"] == "verified" and by[f"job:{r3}"]["who"] == "Solver"
        # nobody but the declared operator is shown as the person who decided
        people = {e["who"] for e in every if e["role"] == "engineer"}
        assert people == {"Test operator"}

        refused = next(e for e in every if e["state"] == "refused")
        full = one(c, auth, refused["id"])["details"]
        assert '"reason_note": "coarse polygon at the rim"' in full["original_arguments"]["text"]
        assert "reason_note" in json.dumps(full["outcome"])
        proposal = next(e for e in every if e["kind"] == "proposal")
        assert refused["id"] in proposal["from"]  # the correction names the call it corrects
        shown = one(c, auth, proposal["id"])["details"]
        size = next(v for v in shown["values"] if v["field"] == "size_min")
        assert (size["value"], size["label"]) == ("1 mm", "assistant_proposed")
        assert size["note"] == "The request does not state this value."
        assert any(x["given"] == {"value": 1, "unit": "mm"} and x["si"] == 0.001
                   for x in shown["conversions"])
        review = one(c, auth, next(e["id"] for e in reversed(every) if e["kind"] == "review"))
        labels = {(v["field"], v["value"]): v["label"] for v in review["details"]["values"]}
        assert labels[("size_min", "1 mm")] == "assistant_proposed"
        assert labels[("size_min", "0.8 mm")] in ("engineer_changed", "engineer_supplied")
        # what was really selected stands apart from the bounds the assistant sent
        assert "Rim: 1 boundary" in review["details"]["found_by_ThermalFEA"]
        job = one(c, auth, f"job:{r3}")["details"]
        assert job["label"] == "verified from run" and job["mesh"]

        # filters: revision, run, object with its sources, proposal
        assert {e["revision"] for e in events(c, auth, revision=3)} == {3}
        rows = events(c, auth, run_id=r3)
        assert {"job:" + r3} < {e["id"] for e in rows}
        assert any(e["kind"] == "plan" for e in rows)
        rows = events(c, auth, run_id=r3, sources=True)
        assert "request" in {e["kind"] for e in rows} and len(rows) < len(every)
        assert proposal["id"] in {e["id"] for e in events(c, auth,
                                                          proposal_id=prop["proposal_id"])}
        hot = next(o for e in every for o in e["objects"] if o["label"] == "Hot side")
        rows = events(c, auth, address=hot["address"], label="Hot side")
        assert rows and all(any(o["label"] == "Hot side" for o in e["objects"]) for e in rows)
        assert c.post("/api/study/history", {**auth, "event_id": "nope"})[0] == 404

        # both exports hold the same entries, and no path or handle
        doc = json.loads(c.ok("/api/study/history/export", {**auth, "format": "json"})["text"])
        assert [e["id"] for e in doc["events"]] == [e["id"] for e in every]
        md = c.ok("/api/study/history/export", {**auth, "format": "markdown"})["text"]
        assert md.count("\n## ") == len(every) and "reason\\_note" in md or "reason_note" in md
        for secret in (auth["lease"], auth["study_handle"], str(tmp_path), tmp_path.as_posix()):
            assert secret not in md and secret not in json.dumps(doc)
        # reading the history changed no record
        assert state(c, auth)["study"]["saved_revision"] == 3
    finally:
        stop(server)


def _config() -> Any:
    from thermalfea.study.workbench_fixture import make_offline_fixture_config

    return make_offline_fixture_config(max_provider_calls_per_ask=20, max_tool_calls_per_ask=50)


def test_escaped_and_malformed_originals_stay_inert_in_the_export(tmp_path: Path) -> None:
    t = RecordingTransport(default=answer())
    server, c = serve(tmp_path, t)
    try:
        _v, auth = new_study(c)
        t.script = [tools({"id": "m", "type": "function", "function": {
            "name": "propose_changes", "arguments": '{"purpose": "```\\n<img src=x>'}}),
            answer(f"![x](http://evil) <script>1</script> {FAKE_KEY}")]
        handle, conv = session(c, auth)
        ask(c, handle, conv, "q1", "# Not a heading\n```\n<b>bold</b>")
        md = c.ok("/api/study/history/export", {**auth, "format": "markdown"})["text"]
        assert FAKE_KEY not in md
        outside, fence = [], None
        for line in md.splitlines():
            ticks = len(line) - len(line.lstrip("`"))
            if fence is None and ticks >= 3:
                fence = ticks
            elif fence is not None and line == "`" * fence:
                fence = None
            elif fence is None:
                outside.append(line)
        text = "\n".join(outside)
        assert fence is None and "<b>" not in text and "<script>" not in text
        assert "\n# Not a heading" not in text and "![x](" not in text
        every = events(c, auth)
        bad = next(e for e in every if e["state"] == "refused")
        full = one(c, auth, bad["id"])["details"]
        assert full["original_arguments"]["text"] == '{"purpose": "```\\n<img src=x>'
    finally:
        stop(server)


def test_a_study_without_a_log_says_what_is_missing() -> None:
    data = {"study_id": "s", "revisions": [{"revision": 1, "proposal_id": "p1", "time": 3.0}],
            "history": [{"kind": "workbench_created", "time": 1.0}], "proposals": {"p1": {
                "id": "p1", "tool": "workbench_model", "created": 2.0, "base_revision": 0,
                "status": "applied", "changes": ["Added a hole"], "args": {
                    "origin": {"proposal_id": "lost"}, "steps": [{
                        "actor": "assistant", "label": "Added", "operations": [
                            {"op": "cut_hole", "radius": {"value": 5, "unit": "mm"}}]}]}}},
            "runs": {"run-1": {"revision": 1, "state": "complete", "ended": 5.0}}}
    from thermalfea.study.investigation import empty

    out = dh.build(data, [], empty(), {"run-1": {"solution_available": False,
                                                 "evidence_problems": ["no results"]}})
    review = next(e for e in out if e["kind"] == "review")
    assert review["details"]["original_message"] == dh.NOT_KEPT
    (row,) = review["details"]["values"]
    assert row["label"] == "assistant_proposed"
    assert row["note"] == "The request is not available."
    job = out[-1]
    assert job["state"] == "invalid" and job["details"]["label"] == "unknown"
    assert {e["who"] for e in out if e["role"] == "engineer"} == {"Engineer"}


def test_equal_numbers_do_not_change_who_chose_a_value() -> None:
    op = {"op": "cut_hole", "radius": {"value": 5, "unit": "mm"}}
    (row,) = dh.value_rows([op], actor="assistant", request="Cut a hole of radius 5 mm.")
    assert (row["label"], row["note"]) == ("assistant_proposed",
                                           "The same value stands in the request.")
    (row,) = dh.value_rows([op], actor="assistant", request="Use a 5 cm plate.")
    assert row["note"] == "The request does not state this value."
    (row,) = dh.value_rows([op], actor="assistant", request="", assumptions=["Radius 5 mm."])
    assert row["label"] == "assistant_derived"
