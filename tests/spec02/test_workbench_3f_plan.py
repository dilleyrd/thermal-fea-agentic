"""3F: the study plan outlives a save, permissions do not, and refused calls stay readable.

Every request body that would leave the program is captured, so each sharing rule is checked on
what was really sent. Marker words are planted in the plan and searched for in those bodies.
"""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, serve, stop
from test_workbench_3b_assistant import session, state
from test_workbench_3e_connection import R1, R2
from test_workbench_3e_live_findings import _runs
from wb2c2a import RecordingTransport, answer, tools
from workbench_fakes import FAKE_KEY, tool_call

from thermalfea.study import assistant_log
from thermalfea.study import investigation as inv


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture()
def remote(tmp_path: Path) -> Any:
    """A server with a captured remote transport: ``(client, transport)``."""
    t = RecordingTransport(default=answer("Noted."))
    server, c = serve(tmp_path, t)
    yield c, t
    stop(server)


def plan(c: Any, auth: dict[str, str], action: str, **more: Any) -> dict[str, Any]:
    return c.ok("/api/study/plan", {**auth, "action": action, **more})["plan"]


def folder(c: Any, auth: dict[str, str]) -> Path:
    return c.server.study_service._open[auth["study_handle"]].path


def fields(view: dict[str, Any]) -> dict[str, str]:
    return {f["key"]: f["text"] for f in view["fields"]}


def raw_call(cid: str, name: str, arguments: Any) -> dict[str, Any]:
    fn = {"name": name} if arguments is None else {"name": name, "arguments": arguments}
    return {"id": cid, "type": "function", "function": fn}


def test_copies_and_portable_archives_leave_the_private_conversation_here(remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    plan(c, auth, "set", fields={"question": "PRIVATE-QUESTION"})
    _runs(c, auth, R1)
    t.default = answer("PRIVATE-REPLY")
    ask(c, *session(c, auth), "q1", "PRIVATE-REQUEST")
    here = folder(c, auth)
    assert (here / inv.FILE).is_file() and (here / assistant_log.FILE).is_file()
    archive = c.ok("/api/study/export/portable", {**auth, "include_results": True})
    data = base64.b64decode((archive.get("result") or archive)["file"]["data_base64"])
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert not {inv.FILE, assistant_log.FILE} & set(z.namelist())
        assert all(b"PRIVATE-" not in z.read(n) for n in z.namelist())
    key = state(c, auth)["study"]["study_key"]
    copy = c.ok("/api/study/files/new-from", {**auth, "source": "study", "id": key})
    twin = folder(c, {"study_handle": (copy.get("study") or copy["result"]["study"])["handle"]})
    assert twin != here
    assert all(b"PRIVATE-" not in f.read_bytes() for f in twin.rglob("*") if f.is_file())


# ------------------------------------------------------------------------ F18: original evidence
def test_refused_calls_keep_every_supplied_field_after_the_study_is_reopened(
        remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    bad = ('{"purpose": "Set the <b>mesh</b>\\n", "operations":[{"op":"set_mesh", '
           '"reason_note":"5e0 mm", "fields":{"global_size":{"value":5.0,"unit":"mm"}}}]}')
    good = {"purpose": "Mesh target", "operations": [
        {"op": "set_mesh", "fields": {"global_size": {"value": 5, "unit": "mm"}}}]}
    broken = '{"purpose": "cut off", "operations": [{"op": "set_m'
    leak = json.dumps({"purpose": f"key {FAKE_KEY}", "operations": []})
    t.script = [({"content": "  I set the mesh.\n", "tool_calls": [
                    raw_call("a", "propose_changes", bad),
                    raw_call("b", "propose_changes", broken)]}, "tool_calls"),
                tools(tool_call("f", "propose_changes", good)), answer("Ready for review."),
                tools(raw_call("c", "propose_changes", {"purpose": "x", "extra_field": 1.50}),
                      raw_call("d", "propose_changes", None)), answer(),
                tools(raw_call("e", "propose_changes", leak)), answer()]
    handle, conv = session(c, auth)
    ask(c, handle, conv, "q1", "Use a 5 mm mesh.")
    ask(c, handle, conv, "q2", "Again.")
    ask(c, handle, conv, "q3", "Again.")
    where = folder(c, auth)
    c.ok("/api/study/close", auth)
    entries, unreadable = assistant_log.read(where)
    assert unreadable == 0
    kinds = [e["kind"] for e in entries]
    assert kinds[:4] == ["permission", "consent", "request", "reply"]
    calls = {x["call_id"]: x["arguments"] for e in entries if e["kind"] == "reply"
             for x in e["calls"]}
    first = next(e for e in entries if e["kind"] == "reply")
    assert first["content"]["text"] == "  I set the mesh.\n"  # untouched, not trimmed
    assert calls["a"] == {**calls["a"], "form": "exact", "text": bad, "redacted": False}
    assert calls["b"]["text"] == broken
    assert calls["c"]["form"] == "reserialized" and '"extra_field": 1.5' in calls["c"]["text"]
    assert calls["d"] == {**calls["d"], "form": "missing", "text": None}
    assert calls["e"]["redacted"] and FAKE_KEY not in json.dumps(entries)
    done = {e["call_id"]: e for e in entries if e["kind"] == "tool"}
    assert done["a"]["status"] == "rejected" and done["a"]["result"]["unknown_fields"] == [
        "reason_note"]
    assert "JSON" in done["b"]["parse_error"]
    assert done["c"]["result"]["unknown_fields"] == ["extra_field"]
    assert done["c"]["result"]["missing_fields"] == ["operations"]
    ok = done["f"]
    assert ok["status"] == "ok" and ok["retry_of"] == "b" and done["b"]["retry_of"] == "a"
    assert ok["proposal"]["operations"] == good["operations"]
    assert [x["given"] for x in ok["conversions"]] == [{"value": 5, "unit": "mm"}]
    assert ok["conversions"][0]["si"] == pytest.approx(0.005)
    asked = next(e for e in entries if e["kind"] == "request")
    assert asked["instruction"]["version"] == "workbench-engineering-system/3f"
    assert asked["catalog"]["schema_version"] == "workbench-engineering-tools/4"
    assert auth["lease"] not in json.dumps(entries)


def test_a_late_reply_stays_with_the_question_and_revision_it_belongs_to(remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    (_r1,) = _runs(c, auth, R1)
    t.script = [lambda _r: (_runs(c, auth, R2), tools(
        tool_call("late", "suggest_plan", {"next_step": "Refine the rim"})))[1]]
    handle, conv = session(c, auth, plan=True)
    status, out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                           "request_id": "q1", "question": "What next?"})
    assert status == 403 and out["error_code"] == "engineering_scope_expired"
    entries, _bad = assistant_log.read(folder(c, auth))
    reply = next(e for e in entries if e["kind"] == "reply")
    assert reply["study_revision"] == 1 and reply["calls"][0]["call_id"] == "late"
    tool = next(e for e in entries if e["kind"] == "tool")
    assert tool["result"]["error_code"] == "engineering_scope_expired"
    assert state(c, auth)["plan"]["suggestion"] is None  # nothing was recorded for Rev2


def test_the_log_survives_an_interrupted_write_and_never_raises(tmp_path: Path) -> None:
    one = assistant_log.AssistantLog(tmp_path)
    assert one.append({"kind": "a"})
    with open(one.path, "ab") as f:
        f.write(b'{"schema": "thermalfea-assistant-log/1", "ki')
    assert assistant_log.AssistantLog(tmp_path).append({"kind": "b"})
    entries, bad = assistant_log.read(tmp_path)
    assert [e["kind"] for e in entries] == ["a", "b"] and bad == 1
    assert not assistant_log.AssistantLog(tmp_path / "absent").append({"kind": "c"})
    assert assistant_log.read(tmp_path / "absent") == ([], 0)


# --------------------------------------------------------------------- continuity of the plan
def test_the_plan_survives_save_close_and_restart_and_changes_nothing_else(
        tmp_path: Path) -> None:
    server, c = serve(tmp_path, RecordingTransport(default=answer()))
    try:
        _v, auth = new_study(c)
        other = new_study(c, "Another")[1]
        assert not (folder(c, auth) / inv.FILE).exists()  # opening a study writes no plan
        plan(c, auth, "set", fields={"question": "Does the hole matter?", "criterion": "1 %",
                                     "next_step": "Mesh the rim"})
        _runs(c, auth, R1)
        before = state(c, auth)
        view = plan(c, auth, "set", fields={"next_step": "Drill the hole"})
        after = state(c, auth)
        for k in ("revisions", "runs", "timeline", "preview", "native", "assistant_scope"):
            assert after[k] == before[k], k
        assert fields(view)["next_step"] == "Drill the hole"
        assert state(c, other)["plan"]["empty"]
        key = after["study"]["study_key"]
        c.ok("/api/study/close", auth)
    finally:
        stop(server)
    server, c = serve(tmp_path, RecordingTransport(default=answer()))
    try:
        back = c.ok("/api/study/reopen", {"study_key": key})
        assert fields(back["plan"]) == {"question": "Does the hole matter?", "criterion": "1 %",
                                        "next_step": "Drill the hole"}
        auth = {"study_handle": back["study"]["handle"], "lease": back["lease"]}
        assert back["assistant_scope"] == {"active": False, "expired": None}
        assert "criterion" not in fields(plan(c, auth, "set", fields={"criterion": ""}))
        status, out = c.post("/api/study/plan", {**auth, "lease": "old", "action": "set",
                                                 "fields": {"question": "x"}})
        assert status == 409 and out["error_code"] == "lease_superseded"
        for bad in ({"wrong": "x"}, {"question": 5}, {"question": "x" * 1300}, None):
            assert c.post("/api/study/plan", {**auth, "action": "set", "fields": bad})[0] == 422
        # a damaged file is reported and never overwritten
        where = folder(c, auth) / inv.FILE
        c.ok("/api/study/close", auth)
        where.write_text("{broken", encoding="utf-8")
        back = c.ok("/api/study/reopen", {"study_key": key})
        assert "could not be read" in back["plan"]["problem"]
        auth = {"study_handle": back["study"]["handle"], "lease": back["lease"]}
        assert c.post("/api/study/plan", {**auth, "action": "set",
                                          "fields": {"question": "x"}})[0] == 409
        assert where.read_text(encoding="utf-8") == "{broken"
    finally:
        stop(server)


def test_a_suggestion_waits_for_the_engineer_and_old_entries_ask_for_a_check(
        remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, R2)
    t.script = [tools(tool_call("s1", "suggest_plan", {
        "next_step": "Refine the rim", "keep_loads": ["Hot side"]})), answer(),
        tools(tool_call("s2", "suggest_plan", {"criterion": "10 %"})), answer()]
    handle, conv = session(c, auth, results=[r1, r2])
    ask(c, handle, conv, "q1", "What next?")
    view = state(c, auth)["plan"]
    assert view["empty"] and view["suggestion"]["fields"] == {"next_step": "Refine the rim"}
    ask(c, handle, conv, "q2", "And the criterion?")
    assert state(c, auth)["plan"]["suggestion"]["suggestion_id"] == view["suggestion"][
        "suggestion_id"]  # the criterion is the engineer's own: refused
    view = plan(c, auth, "use", suggestion_id=view["suggestion"]["suggestion_id"])
    (f,) = view["fields"]
    assert (f["by"], f["revision"], f["note"]) == ("assistant", 2, None)
    assert f["source"]["call_id"] == "s1"
    (o,) = view["observations"]
    direct = c.ok("/api/study/result/compare", {**auth, "run_ids": [r1, r2], "loads": [
        "Hot side"]})["result"]["loads"][0]
    stored = json.loads((folder(c, auth) / inv.FILE).read_text("utf-8"))["observations"][0]
    assert stored["values"]["difference"] == direct["delta"]
    assert stored["read_by"] == "ThermalFEA" and o["text"].startswith("Rev1 → Rev2: heat rate")
    # a change of the model marks the next step, and keeps the reading as history
    _runs(c, auth, [{"op": "edit_load", "load": "Hot side", "fields": {
        "T": {"value": 410, "unit": "K"}}}])
    view = state(c, auth)["plan"]
    assert "Written at Rev2" in view["fields"][0]["note"] and "410" in view["fields"][0]["note"]
    assert "A reading of Rev2. The current model is Rev3" in view["observations"][0]["note"]
    assert plan(c, auth, "confirm", field="next_step")["fields"][0]["note"] is None
    late = plan(c, auth, "set", fields={"quantity": "Total heat rate"})
    assert "question or quantity" in next(
        f for f in late["fields"] if f["key"] == "next_step")["note"]


# ------------------------------------------------------------------- what is really sent
ENG, RES = "MARKENGINEER", "MARKRESULTS"


def _sent(t: RecordingTransport) -> str:
    out = json.dumps(t.bodies, ensure_ascii=False)
    t.bodies.clear()
    return out


def test_only_the_currently_shared_part_of_the_plan_is_sent(remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, R2)
    t.script = [tools(tool_call("s1", "suggest_plan", {
        "next_step": f"{RES} 13.04 W fell", "keep_loads": ["Hot side"]})), answer()]
    handle, conv = session(c, auth, results=[r1, r2])
    ask(c, handle, conv, "q1", "What next?")
    sid = state(c, auth)["plan"]["suggestion"]["suggestion_id"]
    plan(c, auth, "use", suggestion_id=sid)
    plan(c, auth, "set", fields={"question": f"{ENG} does the hole matter?"})
    # the engineer edits the assistant's sentence: it still rests on the results
    plan(c, auth, "set", fields={"next_step": f"{RES} edited"})
    t.bodies.clear()

    def round_trip(**grants: Any) -> tuple[str, dict[str, Any]]:
        shown = c.ok("/api/study/plan/context", {
            **auth, **({"grants": grants} if grants else {})})
        h, cv = session(c, auth, **grants)
        ask(c, h, cv, "q", "Go on.")
        body = t.bodies[-1]["messages"][-1]["content"]
        assert shown["header"] in body
        if shown["plan"]["text"]:
            assert shown["plan"]["text"] in body  # the preview is what is sent
        return _sent(t), shown["plan"]

    text, shown = round_trip()
    assert ENG not in text and RES not in text and "Rev1 → Rev2" not in text
    assert {w["reason"] for w in shown["withheld"]} == {"The study plan is not shared."}
    text, shown = round_trip(model=True)
    assert ENG not in text and RES not in text
    text, shown = round_trip(plan=True)
    assert ENG in text and RES not in text and "heat rate at" not in text
    assert [w["item"] for w in shown["withheld"]][0] == "next_step"
    assert "Some entries of the plan are not shared." in text
    assert "results" not in text.split("Some entries")[1].split("Engineer question")[0]
    text, _shown = round_trip(plan=True, results=[r2])
    assert ENG in text and RES not in text and "heat rate at" not in text
    text, shown = round_trip(plan=True, results=[r2, r1])
    assert RES in text and "heat rate at" not in text
    assert "other order" in shown["withheld"][0]["reason"]
    text, shown = round_trip(plan=True, results=[r1, r2])
    assert ENG in text and RES in text and "Rev1 → Rev2: heat rate at Hot side" in text
    assert shown["withheld"] == []
    for secret in (auth["lease"], auth["study_handle"], str(folder(c, auth))):
        assert secret not in text

    # a save ends every permission; the plan stays on the page and is not sent
    h, cv = session(c, auth, plan=True, results=[r1, r2])
    _runs(c, auth, [{"op": "edit_load", "load": "Hot side", "fields": {
        "T": {"value": 410, "unit": "K"}}}])
    status, out = c.post("/api/live/ask", {"conversation_id": cv, "snapshot_handle": h,
                                           "request_id": "n", "question": "Go on."})
    assert status == 403 and out["error_code"] == "engineering_scope_expired" and not t.bodies
    assert RES not in json.dumps(out)
    assert not state(c, auth)["plan"]["empty"]
    text, _shown = round_trip()
    assert ENG not in text and RES not in text


def test_a_changed_plan_replaces_the_old_text_in_a_running_conversation(remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    plan(c, auth, "set", fields={"question": "OLDTEXT"})
    handle, conv = session(c, auth, plan=True)
    ask(c, handle, conv, "q1", "First.")
    assert "OLDTEXT" in _sent(t)
    plan(c, auth, "set", fields={"question": "NEWTEXT"})
    ask(c, handle, conv, "q2", "Second.")
    text = _sent(t)
    assert "NEWTEXT" in text and "OLDTEXT" not in text and "First." in text
    c.ok("/api/live/revoke", {"conversation_id": conv})
    status, _out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                            "request_id": "q3", "question": "Third."})
    assert status == 403 and not t.bodies


def test_once_shares_the_plan_with_one_question_only(remote: Any) -> None:
    c, t = remote
    _v, auth = new_study(c)
    plan(c, auth, "set", fields={"question": ENG})
    handle, conv = session(c, auth, plan=True, once=True)
    ask(c, handle, conv, "q1", "First.")
    assert ENG in _sent(t)
    ask(c, handle, conv, "q2", "Second.")
    assert ENG not in _sent(t)
    log, _bad = assistant_log.read(folder(c, auth))
    first, second = [e["plan"] for e in log if e["kind"] == "request"]
    assert [i["item"] for i in first["included"]] == ["question"] and second["text"] is None


def test_entries_written_together_do_not_age_one_another() -> None:
    p = inv.empty()
    inv.set_fields(p, {"next_step": "a", "question": "b"}, 1)
    assert p["fields"]["next_step"]["time"] == p["fields"]["question"]["time"]
    with pytest.raises(inv.PlanError):
        inv.use(p, "none", None, 1)


@pytest.mark.parametrize("event", ["profile", "transfer", "close"])
def test_a_shared_plan_is_not_sent_after_the_permission_lost_its_ground(
        tmp_path: Path, event: str) -> None:
    t = RecordingTransport(default=answer())
    server, c = serve(tmp_path, t)
    try:
        view, auth = new_study(c)
        plan(c, auth, "set", fields={"question": ENG})
        handle, conv = session(c, auth, plan=True)
        ask(c, handle, conv, "q1", "First.")
        assert ENG in _sent(t)
        key = view["study"]["study_key"]
        if event == "profile":
            ctrl = server.live_controller
            st, _res = ctrl.apply_profile(ad_hoc_name="other", ad_hoc_settings=dict(
                ctrl.active_profile_snapshot()["settings"], model="vendor-b/other-model"))
            assert st == 200
        elif event == "transfer":
            _st, warn = c.post("/api/study/reopen", {"study_key": key})
            c.ok("/api/study/reopen", {"study_key": key, "take_over": True,
                                       "transfer_token": warn["transfer_token"]})
        else:
            c.ok("/api/study/close", auth)
        status, out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                               "request_id": "q2", "question": "Second."})
        assert status == 403 and not t.bodies and ENG not in json.dumps(out)
        # an old lease can neither read the preview nor change the plan
        if event != "profile":
            for route in ("plan/context", "plan"):
                status, out = c.post(f"/api/study/{route}", {
                    **auth, "action": "set", "fields": {"question": "x"}})
                assert status in (404, 409) and ENG not in json.dumps(out), route
    finally:
        stop(server)
