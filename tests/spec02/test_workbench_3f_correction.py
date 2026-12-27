"""3F correction: one-sided readings, results that stop being valid, and distinct boundary sets.

C1 to C3 of the independent review of ``7d78412``. The studies are real: a local server, real
solver jobs and a transport that keeps every request body. Damage is written to the results of
these disposable studies only, and taken back.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, serve, stop
from test_workbench_3b_assistant import session, state
from test_workbench_3e_connection import R1, R2, mm
from test_workbench_3e_live_findings import _runs
from test_workbench_3f_comparison import _one, _reading, _target
from test_workbench_3f_plan import _isolate_env, folder, plan, remote  # noqa: F401
from wb2c2a import RecordingTransport, answer, tools
from workbench_fakes import tool_call

from thermalfea.study import comparison as rule
from thermalfea.study import investigation as inv
from thermalfea.study.workbench_results import compact_compare

VENT = [{"op": "add_load", "kind": "fixed_temperature", "name": "Vent", "target": {
    "part": "Left part", "status": "exterior", "y": [40, 40], "unit": "mm"},
    "fields": {"T": {"value": 350, "unit": "K"}}}]


def _facts(where: Path) -> tuple[int, ...]:
    d = json.loads((where / "study.json").read_text("utf-8"))
    return tuple(len(d.get(k) or ()) for k in ("revisions", "approvals", "runs", "proposals"))


def _stored(where: Path) -> dict[str, Any]:
    return json.loads((where / inv.FILE).read_text("utf-8"))


def _reopen(c: Any, key: str) -> tuple[dict[str, Any], dict[str, str]]:
    view = c.ok("/api/study/reopen", {"study_key": key})
    return view, {"study_handle": view["study"]["handle"], "lease": view["lease"]}


# ------------------------------------------------------------------------ C1: one side is absent
def test_a_reading_that_only_one_run_has_is_kept_shown_exported_and_removed(
        tmp_path: Path) -> None:
    t = RecordingTransport(default=answer())
    server, c = serve(tmp_path, t)
    try:
        v, auth = new_study(c)
        r1, r2 = _runs(c, auth, R1, VENT)
        key, where = v["study"]["study_key"], folder(c, auth)
        before = _facts(where)
        plan(c, auth, "keep", run_ids=[r1, r2], load="Vent", pair=[None, "Vent"])
        view = plan(c, auth, "keep", run_ids=[r2, r1], load="Vent")
        assert len(plan(c, auth, "keep", run_ids=[r2, r1], load="Vent")["observations"]) == 2
        want = [r"^Rev1 → Rev2: heat rate at Vent not available → −43\.6286 W; no difference "
                r"\(the baseline has no heat flow for 'Vent'\)$",
                r"^Rev2 → Rev1: heat rate at Vent −43\.6286 W → not available; no difference "
                r"\(the comparison has no heat flow for 'Vent'\)$"]

        def shown(rows: list[dict[str, Any]]) -> None:
            assert len(rows) == 2 and all(re.search(w, o["text"]) for w, o in zip(
                want, rows, strict=True)), rows
        shown(view["observations"])
        shown(state(c, auth)["plan"]["observations"])
        assert [o["values"]["difference"] for o in _stored(where)["observations"]] == [None, None]
        for fmt in ("markdown", "json"):
            text = c.ok("/api/study/history/export", {**auth, "format": fmt})["text"]
            assert text.count("not available → −43.6286 W") >= 1
        # what is shared says the same, in the order that is shared
        grants = {"plan": True, "results": [r1, r2]}
        shared = c.ok("/api/study/plan/context", {**auth, "grants": grants})["plan"]
        ask(c, *session(c, auth, **grants), "q1", "Go on.")
        sent = t.bodies[-1]["messages"][-1]["content"]
        assert shared["text"] in sent and "not available → −43.6286 W" in sent
        assert "−43.6286 W → not available" not in sent
        assert _facts(where) == before  # no revision, approval, job or proposal
    finally:
        stop(server)
    server, c = serve(tmp_path, t)
    try:
        view, auth = _reopen(c, key)
        shown(view["plan"]["observations"])
        for o in view["plan"]["observations"]:
            view = {"plan": plan(c, auth, "remove", observation_id=o["id"])}
        assert view["plan"]["observations"] == []
    finally:
        stop(server)


def test_an_entry_of_the_earlier_program_opens_the_study_again(remote: Any) -> None:  # noqa: F811
    """``7d78412`` stored such an entry, failed to show it, and could not open the study again."""
    c, _t = remote
    v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, VENT)
    where = folder(c, auth)
    old = plan(c, auth, "keep", run_ids=[r1, r2], load="Vent")["observations"][0]["id"]
    c.ok("/api/study/close", auth)
    doc = _stored(where)
    for o in (doc["observations"][0], doc["history"][0]["observation"]):
        del o["values"]["reason_code"]  # 3F did not store it
    (where / inv.FILE).write_text(json.dumps(doc), "utf-8")
    view, auth = _reopen(c, v["study"]["study_key"])
    assert "not available → −43.6286 W" in view["plan"]["observations"][0]["text"]
    assert _stored(where) == doc  # reading it changed nothing
    assert plan(c, auth, "remove", observation_id=old)["empty"]
    assert "not available" in c.ok("/api/study/history/export", {
        **auth, "format": "markdown"})["text"]


def test_a_suggested_one_sided_reading_can_be_used(remote: Any) -> None:  # noqa: F811
    c, t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, VENT)
    t.script = [tools(tool_call("s", "suggest_plan", {"keep_loads": ["Vent"]})), answer()]
    ask(c, *session(c, auth, results=[r1, r2]), "q1", "Keep it?")
    before = _facts(folder(c, auth))
    sid = state(c, auth)["plan"]["suggestion"]["suggestion_id"]
    view = plan(c, auth, "use", suggestion_id=sid)
    assert "not available" in view["observations"][0]["text"] and view["suggestion"] is None
    assert _facts(folder(c, auth)) == before


def test_a_plan_that_cannot_be_shown_or_written_is_not_stored(
        remote: Any, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    c, _t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, VENT)
    plan(c, auth, "set", fields={"question": "Kept"})
    where = folder(c, auth)
    good = (where / inv.FILE).read_bytes()
    body = {**auth, "action": "keep", "run_ids": [r1, r2], "load": "Vent"}

    def broken(*_a: Any) -> None:
        raise OSError("disk full")

    def unreadable(_o: Any) -> str:
        raise TypeError("no text")
    for target, name, with_, code in ((inv, "store", broken, "plan_not_saved"),
                                      (inv, "observation_text", unreadable, "internal_error")):
        with monkeypatch.context() as m:
            m.setattr(target, name, with_)
            status, out = c.post("/api/study/plan", body)
            assert status == 500 and out["error_code"] == code
        assert (where / inv.FILE).read_bytes() == good
        assert state(c, auth)["plan"]["observations"] == []
    status, out = c.post("/api/study/plan", {**body, "load": "Nothing"})
    assert status == 422 and "no heat rate at 'Nothing'" in out["error"]
    assert (where / inv.FILE).read_bytes() == good
    assert len(plan(c, auth, "keep", run_ids=[r1, r2], load="Vent")["observations"]) == 1


# ------------------------------------------------- C2: permission is not evidence of a result
NUMBER = "Rev1 → Rev2: heat rate at Hot side 13.3333 W → 13.0362 W"


def _results(where: Path, run: str) -> Path:
    (f,) = [p for p in (where / "runs" / run).rglob("*.h5")]
    return f


def _next(c: Any, handle: str, conv: str, rid: str) -> tuple[int, dict[str, Any]]:
    return c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                    "request_id": rid, "question": "Go on."})


@pytest.fixture()
def shared(remote: Any) -> Iterator[Any]:  # noqa: F811
    """A solved pair with a kept reading, and a suggested text that repeats its number."""
    c, t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, R2)
    plan(c, auth, "keep", run_ids=[r1, r2], load="Hot side")
    t.script = [tools(tool_call("s", "suggest_plan", {"next_step": "MARK 13.036 W"})), answer()]
    ask(c, *session(c, auth, results=[r1, r2]), "s1", "Next?")
    plan(c, auth, "use", suggestion_id=state(c, auth)["plan"]["suggestion"]["suggestion_id"])
    t.bodies.clear()
    f = _results(folder(c, auth), r2)
    good = f.read_bytes()
    yield SimpleNamespace(c=c, t=t, auth=auth, runs=[r1, r2], file=f, good=good,
                          other=_results(folder(c, auth), r1).read_bytes(),
                          grants={"plan": True, "results": [r1, r2]})
    f.write_bytes(good)


def _sent(t: RecordingTransport) -> str:
    out = json.dumps(t.bodies, ensure_ascii=False)
    t.bodies.clear()
    return out


@pytest.mark.parametrize("refresh", [False, True])
@pytest.mark.parametrize("damage", ["cut", "other run"])
def test_a_reading_is_not_sent_after_its_results_stop_being_valid(
        shared: Any, damage: str, refresh: bool) -> None:
    c, t, auth = shared.c, shared.t, shared.auth
    handle, conv = session(c, auth, **shared.grants)
    ask(c, handle, conv, "q1", "First.")
    first = _sent(t)
    assert NUMBER in first and "MARK" in first
    shared.file.write_bytes(shared.other if damage == "other run"
                            else shared.good[:len(shared.good) // 2])
    if refresh:
        view = state(c, auth)
        assert view["assistant_scope"]["expired"]["reason"] == (
            "the stored results of Rev2 no longer pass verification")
        assert "no longer pass verification" in view["plan"]["observations"][0]["note"]
        assert "no longer the verified ones" in view["plan"]["fields"][0]["note"]
    for rid in ("q2", "q3"):  # the first refusal ends the permission, the next one stays
        status, out = _next(c, handle, conv, rid)
        assert status == 403 and out["error_code"] == "engineering_scope_expired"
        assert "no longer pass" in out["error"] and out["error"].count("No provider call") == 1
    assert not t.bodies
    # neither a preview nor a new permission takes the run
    for route in ("plan/context", "assistant"):
        status, out = c.post(f"/api/study/{route}", {**auth, "grants": shared.grants})
        assert status == 409 and out["error_code"] == "run_not_usable"
    # the plan alone can be shared: both numbers stay here, with the reason on the page only
    preview = c.ok("/api/study/plan/context", {**auth, "grants": {"plan": True}})["plan"]
    ask(c, *session(c, auth, plan=True), "p1", "Go on.")
    text = _sent(t)
    assert "13.0" not in text and "MARK" not in text and len(preview["withheld"]) == 2
    # the private history keeps what was read, and does not call it verified
    kept = next(e for e in c.ok("/api/study/history", auth)["events"]
                if e["title"].startswith("Kept"))
    details = c.ok("/api/study/history", {**auth, "event_id": kept["id"]})["event"]["details"]
    assert NUMBER in details["reading"] and details["label"] == "unknown"
    assert "Rev2 no longer pass" in details["problems"][0]
    # the original bytes: the ended conversation stays ended, a new permission works
    shared.file.write_bytes(shared.good)
    assert _next(c, handle, conv, "q4")[0] == 403 and not t.bodies
    ask(c, *session(c, auth, **shared.grants), "q5", "Again.")
    text = _sent(t)
    assert NUMBER in text and "MARK" in text and "First." not in text


def test_the_results_reading_brings_the_warning_and_the_end_of_the_permission(
        shared: Any) -> None:
    """Evaluate reads the results again: header, kept reading and permission agree."""
    c, auth = shared.c, shared.auth
    handle, conv = session(c, auth, **shared.grants)
    read = c.ok("/api/study/results", {"study_handle": auth["study_handle"]})
    assert read["plan_notes"] == {} and read["assistant_scope"] == {"active": True, "expired": None}
    shared.file.write_bytes(shared.good[:len(shared.good) // 2])
    read = c.ok("/api/study/results", {"study_handle": auth["study_handle"]})
    assert [r["solution_available"] for r in read["facts"]["runs"]].count(False) == 1
    kept = state(c, auth)["plan"]["observations"][0]["id"]
    assert "Rev2 no longer pass verification" in read["plan_notes"][kept]
    assert not read["assistant_scope"]["active"] and read["assistant_scope"]["expired"]["results"]
    assert _next(c, handle, conv, "q1")[0] == 403 and not shared.t.bodies


def test_results_that_fail_during_a_question_stop_the_next_call(shared: Any) -> None:
    c, t = shared.c, shared.t

    def cut(_r: Any) -> Any:
        shared.file.write_bytes(shared.good[:1000])
        return tools(tool_call("x", "compare_runs", {}))
    t.script = [cut, answer("Never reached.")]
    handle, conv = session(c, shared.auth, **shared.grants)
    status, out = _next(c, handle, conv, "q1")
    assert status == 403 and out["error_code"] == "engineering_scope_expired"
    assert len(t.bodies) == 1


def test_a_reading_of_other_results_than_the_run_has_is_withheld(shared: Any) -> None:
    """The run is verified and permitted; the kept reading names an earlier result of it."""
    c, t, auth = shared.c, shared.t, shared.auth
    where, key = folder(c, auth), state(c, auth)["study"]["study_key"]
    c.ok("/api/study/close", auth)
    doc = _stored(where)
    doc["observations"][0]["runs"][1]["results_run_id"] = "earlier-result"
    doc["fields"]["next_step"]["basis"]["results"][shared.runs[1]] = "earlier-result"
    (where / inv.FILE).write_text(json.dumps(doc), "utf-8")
    _view, auth = _reopen(c, key)
    preview = c.ok("/api/study/plan/context", {**auth, "grants": shared.grants})["plan"]
    assert preview["text"] is None and len(preview["withheld"]) == 2
    assert all("no longer the verified ones" in w["reason"] for w in preview["withheld"])
    ask(c, *session(c, auth, **shared.grants), "q1", "Go on.")
    assert "Kept reading" not in (text := _sent(t)) and "MARK" not in text
    # it can be read again; the old entry stays until the engineer removes it
    view = plan(c, auth, "keep", run_ids=shared.runs, load="Hot side")
    assert [bool(o["note"]) for o in view["observations"]] == [True, False]


def test_valid_readings_need_their_own_permission_and_order(shared: Any) -> None:
    c, t, auth = shared.c, shared.t, shared.auth
    r1, r2 = shared.runs
    for grants, sent in (({"results": [r1, r2]}, False), ({"plan": True, "results": [r2, r1]},
                                                          False), (shared.grants, True)):
        ask(c, *session(c, auth, **grants), "q", "Go on.")
        assert (NUMBER in _sent(t)) is sent
    # an old revision is no reason to withhold: the reading names the revisions it belongs to
    _runs(c, auth, [{"op": "edit_load", "load": "Hot side", "fields": {
        "T": {"value": 410, "unit": "K"}}}])
    ask(c, *session(c, auth, **shared.grants), "q", "Go on.")
    assert NUMBER in _sent(t)


def test_the_cause_of_a_recheck_is_named_as_it_is() -> None:
    p = inv.empty()
    inv.set_fields(p, {"next_step": "Refine", "question": "SECRET"}, 1)

    def line(causes: list[str]) -> str:
        text = inv.shared_context(p, {"plan": True}, {"next_step": causes})["text"]
        return next(x for x in text.splitlines() if x.startswith("- Next step"))
    assert "changed" not in line([]) and "changed" not in line(["evidence"])
    assert line(["model"]).endswith("written before the model changed): Refine")
    assert "before the question or quantity changed" in line(["objective"])
    assert "the model and the question or quantity changed" in line(["model", "objective"])
    # nothing is sent on trust: a reading without a check of its results stays here
    p["observations"].append({"id": "o", "runs": [{"run_id": "r", "revision": 3,
                              "results_run_id": "x"}], "load": {"name": "Hot side"},
                              "values": {"baseline": None, "comparison": 12.956}})
    grants = {"plan": True, "results": [{"run_id": "r"}]}
    for evidence in (None, {}, {"r": None}, {"r": "y"}):
        out = inv.shared_context(p, grants, None, evidence)
        assert "12.956" not in out["text"] and "of Rev3" in out["withheld"][0]["reason"]
    assert "12.956" in inv.shared_context(p, grants, None, {"r": "x"})["text"]


def test_the_page_says_what_changed_and_the_request_does_too(remote: Any) -> None:  # noqa: F811
    c, t = remote
    _v, auth = new_study(c)
    plan(c, auth, "set", fields={"next_step": "Refine the rim"})
    view = plan(c, auth, "set", fields={"question": "Does the hole matter?"})
    assert "the model changed" not in str(view["fields"])
    ask(c, *session(c, auth, plan=True), "q", "Go on.")
    assert "written before the question or quantity changed" in (text := _sent(t))
    assert "written before the model" not in text


def test_without_a_profile_the_study_points_to_connection(remote: Any) -> None:  # noqa: F811
    c, _t = remote
    _v, auth = new_study(c)
    src = c.ok("/api/study/assistant", auth)
    c.server.live_controller._active_profile = None
    status, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
    assert status == 400 and out["error_code"] == "no_active_profile"
    assert "Open Connection" in out["error"] and "Profiles & settings" not in out["error"]


# --------------------------------------------------------------- C3: totals do not prove a place
def _seg(x0: float, y0: float, x1: float, y1: float, **more: Any) -> dict[str, Any]:
    length = float(np.hypot(x1 - x0, y1 - y0))
    return {"dim": 1, "center": [(x0 + x1) / 2, (y0 + y1) / 2], "measure": length,
            "box": [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)], "depth_m": 0.01,
            "owners": ["p1"], "ends": [[x0, y0], [x1, y1]], "moment": None, **more}


def _load(*members: dict[str, Any], **more: Any) -> dict[str, Any]:
    """A target with the totals of its members, as the stored results give them."""
    size = sum(m["measure"] for m in members)
    boxes = np.array([m["box"] for m in members])
    center = np.average([m["center"] for m in members], axis=0, weights=[
        m["measure"] for m in members])
    return _target(members=rule._joined(list(members), 0.1), measure=size, length_m=size,
                   area_m2=size * 0.01, center_m=center.tolist(), extent_m={
                       "x": [boxes[:, 0].min(), boxes[:, 2].max()],
                       "y": [boxes[:, 1].min(), boxes[:, 3].max()]}, **more)


A = (_seg(0, 0, 0, 0.01), _seg(0.1, 0.03, 0.1, 0.04))
B = (_seg(0, 0.03, 0, 0.04), _seg(0.1, 0, 0.1, 0.01))


def test_other_segments_with_the_same_totals_are_not_the_same_target() -> None:
    a, b = _load(*A), _load(*B)
    assert a["center_m"] == pytest.approx(b["center_m"]) and a["extent_m"] == b["extent_m"]
    for x, y in ((a, b), (b, a)):
        row = _one(_reading((x, 10.0)), _reading((y, 9.0)))
        assert (row["baseline"], row["comparison"]) == (10.0, 9.0)
        assert (row["difference"], row["percent"], row["reason_code"]) == (
            None, None, "members_changed")
        assert "same segments in both revisions" in row["reason"]
        assert "members" not in row["baseline_target"]
    # the same members in another order, and drawn from the other end, are the same target
    turned = [{**m, "ends": m["ends"][::-1]} for m in A[::-1]]
    assert _one(_reading((a, 10.0)), _reading((_load(*turned), 9.0)))["difference"] == -1.0
    renamed = _load(*A, name="Inlet", uid="u9")
    assert _one(_reading((a, 10.0)), _reading((renamed, 9.0)))["difference"] == -1.0
    gone = _one(_reading((a, 10.0)), _reading((_load(A[0]), 9.0)))
    assert gone["reason_code"] == "extent_changed"
    unknown = _one(_reading((a, 10.0)), _reading(({**a, "members": []}, 9.0)))
    assert unknown["reason_code"] == "target_unknown" and unknown["difference"] is None


def test_only_pieces_of_one_line_are_put_together() -> None:
    whole = _load(_seg(0, 0, 0, 0.04))
    parts = _load(_seg(0, 0.03, 0, 0.04), _seg(0, 0, 0, 0.01), _seg(0, 0.03, 0, 0.01))
    assert len(parts["members"]) == 1 and rule.place_reason(whole, parts) is None
    corner = _load(_seg(0, 0, 0, 0.01), _seg(0, 0, 0.01, 0))
    assert len(corner["members"]) == 2
    owners = _load(_seg(0, 0, 0, 0.01), _seg(0, 0.01, 0, 0.02, owners=["p2"]))
    depth = _load(_seg(0, 0, 0, 0.01), _seg(0, 0.01, 0, 0.02, depth_m=0.02))
    assert len(owners["members"]) == len(depth["members"]) == 2


def test_mirrored_shapes_with_one_box_are_told_apart() -> None:
    up, down = _load(_seg(0, 0, 0.03, 0.04)), _load(_seg(0, 0.04, 0.03, 0))
    assert rule.place_reason(up, up) is None
    assert rule.place_reason(up, down)[0] == "members_changed"
    # a curve is described by its mesh coordinates: a finer mesh is the same, a mirror is not
    def arc(n: int, sign: int) -> float:
        s = np.linspace(-1, 1, n + 1)
        nodes = np.column_stack([s, sign * s ** 3])
        conn = np.column_stack([np.arange(n), np.arange(1, n + 1)])
        return rule._product_moment(nodes, conn, (0.0, 0.0))
    box = _seg(-1, -1, 1, 1, ends=None, measure=3.1)
    coarse, fine, mirror = ({**box, "moment": arc(n, s)} for n, s in ((6, 1), (60, 1), (60, -1)))
    assert rule._same_member(coarse, fine, 1e-7)
    assert not rule._same_member(fine, mirror, 1e-7)
    assert not rule._same_member(fine, {**box, "moment": None}, 1e-7)


def test_a_match_that_is_not_the_only_one_is_no_identity() -> None:
    """Two loads lie on one boundary: position alone cannot say which one became the other."""
    a = _reading((_target(name="P", uid="1"), 5.0), (_target(name="Q", uid="2"), 6.0))
    b = _reading((_target(name="R", uid="3"), 7.0))
    rows = rule.heat_rows(a, b)
    assert {(r["baseline_name"], r["comparison_name"]) for r in rows} == {
        ("P", None), ("Q", None), (None, "R")}
    assert all(r["difference"] is None for r in rows)


CORNERS = [[0, 0], [30, 0], [100, 0], [100, 10], [100, 30], [100, 40], [0, 40], [0, 30], [0, 10]]


def _ends(*tags: int) -> dict[str, Any]:
    """Edges by their number, as a click on the drawing sends them (in the order of CORNERS)."""
    return {"dim": 1, "entities": list(tags)}


BODY = [{"op": "add_geometry", "kind": "polygon", "id": "body", "fields": {
            "vertices": {"points": CORNERS, "unit": "mm"}}},
        {"op": "add_material", "name": "Solid", "fields": {"k": {"value": 50, "unit": "W/(m·K)"}}},
        {"op": "add_part", "name": "Body", "target": {"geometry": ["body"]}, "material": "Solid",
         "thickness": mm(10)},
        {"op": "add_selection", "name": "Ends", "target": _ends(9, 5)},
        {"op": "add_load", "kind": "fixed_temperature", "name": "Heater",
         "target": {"selection": "Ends"}, "fields": {"T": {"value": 400, "unit": "K"}}},
        {"op": "add_load", "kind": "convection", "name": "Sink", "target": {
            "x": [0, 30], "y": [0, 0], "unit": "mm"}, "fields": {
            "h": {"value": 1000, "unit": "W/(m²·K)"}, "T_inf": {"value": 300, "unit": "K"}}},
        {"op": "set_mesh", "fields": {"global_size": mm(4)}}]


def _pick(*tags: int) -> dict[str, Any]:
    return {"op": "edit_selection", "selection": "Ends", "mode": "replace", "target": _ends(*tags)}


def test_real_boundary_sets_are_compared_the_same_way_everywhere(remote: Any) -> None:  # noqa: F811
    """Rev1 heats lower left and upper right, Rev2 the other two; Rev3 is Rev1 on another mesh."""
    c, t = remote
    _v, auth = new_study(c)
    r1, r2, r3 = _runs(c, auth, BODY, [_pick(7, 3)], [
        _pick(5, 9), {"op": "set_mesh", "fields": {"global_size": mm(2)}},
        {"op": "edit_load", "load": "Heater", "name": "Heating"}])
    where = folder(c, auth)

    def everywhere(ids: list[str], name: str) -> tuple[Any, ...]:
        """One row by Evaluate, compare_runs, compare_results and the plan."""
        rows = {x["name"]: x for x in c.ok("/api/study/result/compare", {
            **auth, "run_ids": ids})["result"]["loads"]}
        row = rows[name]
        want = (row["baseline"], row["comparison"], row["delta"], row["percent"],
                row.get("reason_code"))
        flat = next(r for r in compact_compare(where, ids)["rows"] if r["id"] == f"Q:{name}")
        assert tuple(flat.get(k) for k in ("baseline", "comparison", "delta", "percent",
                                           "reason_code")) == want
        t.script = [tools(tool_call("k", "compare_results", {"quantity": "T"})), answer()]
        got = ask(c, *session(c, auth, results=ids), "q", "Compare.")["operations"][0]["result"]
        tool = next(x for x in got["result"]["loads"] if x["name"] == name)
        assert (tool["baseline"], tool["comparison"], tool["delta"], tool["percent"],
                tool.get("reason_code")) == want and tool.get("reason") == row.get("reason")
        assert '"members"' not in json.dumps(got["result"]["loads"])
        text = plan(c, auth, "keep", run_ids=ids, load=name)["observations"][-1]["text"]
        kept = _stored(where)["observations"][-1]["values"]
        assert tuple(kept[k] for k in ("baseline", "comparison", "difference", "percent",
                                       "reason_code")) == want
        assert ("no difference" in text) is (want[2] is None)
        assert text.replace("|", "") in c.ok("/api/study/history/export", {
            **auth, "format": "json"})["text"]
        return want

    a, b, d, p, code = everywhere([r1, r2], "Heater")
    assert a - b > 4 and (d, p, code) == (None, None, "members_changed")  # really other physics
    assert everywhere([r2, r1], "Heater") == (b, a, None, None, "members_changed")
    # other numbers of nodes, another order of the members, another name: the same place
    a3, b3, d3, p3, code3 = everywhere([r1, r3], "Heating")
    assert a3 == a and code3 is None and d3 == b3 - a3 and p3 == pytest.approx(100 * d3 / a3)
    assert abs(p3) < 2
    back = everywhere([r3, r1], "Heater")
    assert back[2] == -d3 and back[3] == pytest.approx(-100 * d3 / b3)


def test_an_edge_that_a_new_corner_divides_is_still_the_same_edge(remote: Any) -> None:  # noqa: F811
    c, _t = remote
    _v, auth = new_study(c)
    side = {"op": "add_load", "kind": "fixed_temperature", "name": "Right", "target": {
        "x": [100, 100], "unit": "mm"}, "fields": {"T": {"value": 350, "unit": "K"}}}
    plain = [[0, 0], [30, 0], [100, 0], [100, 40], [0, 40], [0, 10]]
    r1, r2 = _runs(c, auth, [
        {**BODY[0], "fields": {"vertices": {"points": plain, "unit": "mm"}}}, *BODY[1:3],
        side, BODY[5], BODY[6]],
        [{"op": "edit_geometry", "feature": "body", "fields": {
            "vertices": {"points": CORNERS, "unit": "mm"}}}])
    rows = {x["name"]: x for x in c.ok("/api/study/result/compare", {
        **auth, "run_ids": [r1, r2]})["result"]["loads"]}
    assert rows["Right"]["delta"] is not None and abs(rows["Right"]["percent"]) < 2


def test_a_name_that_passed_to_another_load_keeps_the_row_that_was_chosen(
        remote: Any) -> None:  # noqa: F811
    c, t = remote
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, [
        {"op": "edit_load", "load": "Hot side", "name": "Inlet"},
        {"op": "edit_load", "load": "Cold side", "name": "Hot side"}])
    body = {**auth, "action": "keep", "run_ids": [r1, r2], "load": "Hot side"}
    status, out = c.post("/api/study/plan", body)
    assert status == 422 and "Hot side → Inlet; Cold side → Hot side" in out["error"]
    status, _out = c.post("/api/study/plan", {**body, "pair": ["Hot side", "Hot side"]})
    assert status == 422 and state(c, auth)["plan"]["observations"] == []
    view = c.ok("/api/study/plan", {**body, "pair": ["Cold side", "Hot side"]})["plan"]
    assert "Hot side (Cold side in Rev1) −13.3333 W → −13.3333 W" in view["observations"][0]["text"]
    view = plan(c, auth, "keep", run_ids=[r1, r2], load="Inlet")
    assert "Inlet (Hot side in Rev1) 13.3333 W → 13.3333 W" in view["observations"][1]["text"]
    # the assistant learns that the name is not enough, and nothing is suggested
    t.script = [tools(tool_call("s", "suggest_plan", {"keep_loads": ["Hot side"]})), answer()]
    ask(c, *session(c, auth, results=[r1, r2]), "q1", "Keep it?")
    assert "names different loads" in json.dumps(t.bodies[-1], ensure_ascii=False)
    assert state(c, auth)["plan"]["suggestion"] is None
