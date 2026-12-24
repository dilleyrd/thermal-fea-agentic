"""3C assistant on general models: proposals, scoped reading, once, and direct equivalence.

The offline fixture stands in for a model; every tool call runs through the real pipeline and
study service, with real Gmsh meshes and local workers in disposable studies.
"""

from __future__ import annotations

import base64
import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
import test_workbench_3a_assistant as harness_3a
from test_workbench_3a1_assistant_scope import new_study, no_secrets
from test_workbench_3a_assistant import Client, ask, authorize, serve, stop
from test_workbench_3b_assistant import export, offline, session, solve, state
from test_workbench_3c_native import dxf, two_parts
from wb2c2a import RecordingTransport, answer

from thermalfea.study.workbench_fixture import make_offline_fixture_config

TWO = ("Create two adjoining 50 x 40 mm rectangles, 10 mm deep, each with k = 50 W/(m·K), 400 K "
       "at the left, 300 K at the right, insulated top and bottom, and contact conductance "
       "1,000 W/(m²·K). Use a 5 mm global mesh.")
HOLE = ("Cut a hole with radius 5 mm at (43, 20) mm in the left part, use a left part target of "
        "2 mm and refine toward 0.25 mm near the rim.")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture()
def lab(tmp_path: Path) -> Any:
    server, c = offline(tmp_path)
    yield c
    stop(server)


def seq(c: Client) -> int:
    c.seq += 1
    return c.seq


def save(c: Client, auth: dict[str, str]) -> int:
    pv = c.ok("/api/study/model/review", {**auth, "draft_seq": seq(c)})["preview"]
    return c.ok("/api/study/apply", {
        **auth, "proposal_id": pv["proposal_id"], "candidate_hash": pv["candidate_hash"],
        "expected_revision": pv["base_revision"],
        "operation_id": f"apply-{c.seq:06d}"})["revision"]


def adopt(c: Client, auth: dict[str, str], conv: str, pid: str, **more: Any
          ) -> tuple[int, dict[str, Any]]:
    return c.post("/api/study/adopt", {**auth, "conversation_id": conv, "proposal_id": pid,
                                       **more})


def test_owner_walkthrough_with_the_scripted_assistant(lab: Client) -> None:
    c = lab
    _v, auth = new_study(c)
    handle, conv = session(c, auth)
    res = ask(c, handle, conv, "q1", TWO)
    prop = res["proposals"][0]
    assert prop["tool"] == "propose_changes" and prop["checked"] and prop["geometry_ok"]
    assert prop["operations"][-1]["fields"]["global_size"] == {"value": 4.0, "unit": "mm"}
    assert not state(c, auth)["native"]["dirty"]  # recorded, not applied
    status, view = adopt(c, auth, conv, prop["proposal_id"], auto=True)
    assert status == 200, view
    assert view["preview"]["kind"] == "model" and view["native"]["undo"] == [prop["purpose"]]
    # the owner corrects the scripted 4 mm; the original stays in the record
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "Mesh size", "operations":
         [{"op": "set_mesh", "fields": {"global_size": {"value": 5, "unit": "mm"}}}]})
    pv = c.ok("/api/study/model/review", {**auth, "draft_seq": seq(c)})["preview"]
    assert pv["origin"]["proposal_id"] == prop["proposal_id"]
    assert pv["origin"]["owner_corrections"] == ["Mesh size"]
    assert [s["actor"] for s in pv["steps"]] == ["assistant", "owner"]
    assert save(c, auth) == 1

    # inspection and preparation only: nothing is solved
    handle, conv = session(c, auth, mesh=True, prepare=True)
    res = ask(c, handle, conv, "q2", "Generate the mesh and tell me about its elements.")
    op = res["operations"][0]
    assert op["tool"] == "generate_mesh" and op["outcome"] == "completed", op
    assert op["result"]["mesh"]["families"] == {"T3": op["result"]["mesh"]["cells"]}
    res = ask(c, handle, conv, "q3", "Prepare the run.")
    assert res["operations"][0]["result"]["started"] is False
    assert state(c, auth)["runs"] == []
    r1 = solve(c, auth)

    # reading needs the model permission; asking for it grants nothing
    handle, conv = session(c, auth)
    res = ask(c, handle, conv, "q4", HOLE)
    want = res["operations"][0]
    assert want["tool"] == "request_access" and want["result"]["need"] == ["model"]
    handle, conv = session(c, auth, model=True, once=True)
    res = ask(c, handle, conv, "q5", HOLE)
    prop = res["proposals"][0]
    assert [o["op"] for o in prop["operations"]] == ["cut_hole", "set_mesh_rule",
                                                    "set_refinement"]
    assert not [i for i in prop["issues"] if i["severity"] == "error"], prop["issues"]
    again = ask(c, handle, conv, "q6", "What is in this model?")
    assert again["operations"][0]["error_code"] == "allowed_once"
    # a newer owner edit is not displaced without a choice
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "Hotter", "operations": [
        {"op": "edit_load", "load": "Hot side", "fields": {"T": {"value": 401, "unit": "K"}}}]})
    status, out = adopt(c, auth, conv, prop["proposal_id"])
    assert status == 409 and out["error_code"] == "draft_changed"
    c.ok("/api/study/model/undo", {**auth, "draft_seq": seq(c)})
    status, view = adopt(c, auth, conv, prop["proposal_id"])
    assert status == 200, view
    assert save(c, auth) == 2
    r2 = solve(c, auth)

    handle, conv = session(c, auth, model=True, results=[r1, r2])
    res = ask(c, handle, conv, "q7", "Compare the two runs at (80, 20) mm.")
    got = res["operations"][0]["result"]
    assert (got["baseline"]["run_id"], got["comparison"]["run_id"]) == (r1, r2)
    hot = next(x for x in got["result"]["loads"] if x["name"] == "Hot side")
    assert hot["baseline"] == pytest.approx(100 / 7.5, rel=1e-9) and hot["delta"] < 0
    direct = c.ok("/api/study/result/compare", {**auth, "run_ids": [r1, r2], "loads": [
        "Hot side"]})["result"]["loads"][0]
    assert hot.pop("place") == {"owner_names": ["Left part"], "extent_m": {
        "x": [0.0, 0.0], "y": [0.0, 0.04]}, "length_m": 0.04, "area_m2": pytest.approx(4e-4)}
    assert all(direct[k] == v for k, v in hot.items())
    res = ask(c, handle, conv, "q8", "What is the temperature at the interface?")
    sides = res["operations"][0]["result"]["result"]["contacts"][0]["sides"]
    assert {s["part_name"] for s in sides} == {"Left part", "Right part"}
    res = ask(c, handle, conv, "q9", "Prepare a report of this run.")
    assert res["operations"][0]["result"]["kind"] == "report_html"

    # reversed order is another permission; the saved revision ends every permission
    handle2, conv2 = session(c, auth, results=[r2, r1])
    res = ask(c, handle2, conv2, "q10", "Compare the two runs.")
    assert res["operations"][0]["result"]["baseline"]["run_id"] == r2
    doc = export(c, conv2)
    no_secrets(json.dumps(doc), auth["lease"], auth["study_handle"], str(Path.home()))
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "Finer", "operations": [
        {"op": "set_refinement", "index": 0, "size_min": {"value": 0.2, "unit": "mm"}}]})
    save(c, auth)
    status, out = c.post("/api/live/ask", {"conversation_id": conv2, "snapshot_handle": handle2,
                                           "request_id": "q11", "question": "Compare them."})
    assert status == 403 and out["error_code"] == "engineering_scope_expired"


def test_direct_and_assistant_give_the_same_model(lab: Client) -> None:
    c = lab
    ops = two_parts()
    _v, a = new_study(c, "Direct")
    c.ok("/api/study/model/edit", {**a, "draft_seq": seq(c), "label": "x", "operations": ops})
    first = c.ok("/api/study/model/review", {**a, "draft_seq": seq(c)})["preview"]
    _v, b = new_study(c, "Assisted")
    handle, conv = session(c, b)
    res = ask(c, handle, conv, "q1", "scripted operations: " + json.dumps(ops))
    status, view = adopt(c, b, conv, res["proposals"][0]["proposal_id"])
    assert status == 200
    assert view["preview"]["candidate_physical"] == first["candidate_physical"]
    assert view["preview"]["changes"] == first["changes"]


def test_the_assistant_finds_an_uploaded_drawing_and_reads_the_summary(lab: Client) -> None:
    c = lab
    _v, auth = new_study(c)
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x",
                                   "operations": two_parts()})
    save(c, auth)
    run = solve(c, auth)
    asset = c.ok("/api/study/files/upload", {**auth, "name": "bracket.dxf", "data_base64":
                 base64.b64encode(dxf(80, 20)).decode()})["asset"]["id"]
    handle, conv = session(c, auth, model=True, results=[run])
    svc = c.server.study_service
    scope = next(iter(svc._open.values())).assistant_scope["scope_id"]
    files = svc.assistant_operation(scope, "read_model", {}, {})["uploaded_files"]
    assert files == [{"asset": asset, "name": "bracket.dxf"}]
    ops = [{"op": "import_geometry", "asset": files[0]["asset"], "id": "cad", "scale": 0.001}]
    res = ask(c, handle, conv, "q1", "scripted operations: " + json.dumps(ops))
    assert res["proposals"][0]["geometry_ok"], res["proposals"][0]
    got = svc.assistant_operation(scope, "read_results", {"run_id": run, "reading": "summary"},
                                  {})
    text = json.dumps(got)
    assert "Hot side" in text
    no_secrets(text, auth["lease"], auth["study_handle"], str(Path.home()))


def test_a_prepared_chart_takes_its_numbers_from_the_stored_run(lab: Client) -> None:
    from thermalfea.study.workbench_study import StudyRouteError

    c = lab
    _v, auth = new_study(c)
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x",
                                   "operations": two_parts()})
    save(c, auth)
    run = solve(c, auth)
    session(c, auth, results=[run])
    svc = c.server.study_service
    scope = next(iter(svc._open.values())).assistant_scope["scope_id"]

    def prepare(**options: Any) -> dict[str, Any]:
        return svc.assistant_operation(scope, "prepare_export", {
            "kind": "chart_csv", "run_id": run, "options": options}, {})

    made_up = [{"label": "T", "x": [0, 1], "y": [1, 2], "x_unit": "mm", "y_unit": "K"}]
    spec = {"kind": "two_points", "points": [[0, 0.02], [0.05, 0.02]], "samples": 3}
    for bad in ({"series": made_up}, {"series": made_up, "reading": "path", "spec": spec},
                {"reading": "info", "spec": {}}):
        with pytest.raises(StudyRouteError) as err:
            prepare(**bad)
        assert err.value.code == "invalid_export"
    out = prepare(reading="path", spec=spec)
    file = c.ok("/api/study/export/chart_csv", {**auth, **out["body"]})["file"]
    text = base64.b64decode(file["data_base64"]).decode("utf-8")
    direct = c.ok("/api/study/result/path", {**auth, "run_id": run, "spec": spec})["result"]
    rows = [r.split(",") for r in text.strip().splitlines()[-3:]]
    assert [float(r[-1]) for r in rows] == pytest.approx(direct["series"][0]["values"], rel=1e-9)
    assert direct["series"][0]["values"][0] == pytest.approx(400 if direct["unit"] == "K"
                                                             else 126.85)


def test_proposal_without_permission_does_not_reveal_the_model(lab: Client) -> None:
    c = lab
    _v, auth = new_study(c)
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x",
                                   "operations": two_parts()})
    handle, conv = session(c, auth)
    bad = [{"op": "edit_load", "load": "guess", "fields": {"T": {"value": 1, "unit": "K"}}}]
    res = ask(c, handle, conv, "q1", "scripted operations: " + json.dumps(bad))
    assert res.get("proposals", []) == []
    text = json.dumps(res)
    assert "Hot side" not in text and "Left part" not in text and "Request access" in text
    good = [{"op": "set_mesh", "fields": {"global_size": {"value": 4, "unit": "mm"}}}]
    res = ask(c, handle, conv, "q2", "scripted operations: " + json.dumps(good))
    assert len(res["proposals"]) == 1
    sent = json.dumps(export(c, conv)["questions"])
    assert "Hot side" not in sent
    # each read tool is refused without its permission, also when called by name
    svc = c.server.study_service if hasattr(c.server, "study_service") else None
    if svc is not None:
        ost = next(iter(svc._open.values()))
        from thermalfea.study.workbench_study import StudyRouteError

        for name, args in (("read_model", {}), ("read_object", {"address": "x"}),
                           ("inspect_topology", {"dim": 1}),
                           ("read_results", {"run_id": "run-x", "reading": "info"}),
                           ("compare_results", {})):
            with pytest.raises(StudyRouteError) as err:
                svc.assistant_operation(ost.assistant_scope["scope_id"], name, args, {})
            assert err.value.code == "not_authorized"


def test_remote_model_access_is_disclosed_and_replaces_the_earlier_scope(tmp_path: Path) -> None:
    t = RecordingTransport([answer("unused")])
    server, c = serve(tmp_path, t)
    try:
        _v, auth = new_study(c)
        plain = c.ok("/api/study/assistant", auth)["snapshot_handle"]
        conv = authorize(c, plain)["conversation_id"]
        src = c.ok("/api/study/assistant", {**auth, "grants": {"model": True}})
        status, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        assert status == 428
        d = out["disclosure"]
        assert "read this study's draft model" in d["powers"]
        assert "the model's names and dimensions" not in d["not_sent"]
        assert any("dimensions" in x for x in d["sent"]) and "scope_digest" in d["consent_fields"]
        # the plain conversation belongs to the replaced scope: nothing more is sent
        status, out = c.post("/api/live/ask", {
            "conversation_id": conv, "snapshot_handle": plain, "request_id": "q",
            "question": "hello"})
        assert status == 403 and out["error_code"] == "engineering_scope_expired"
        assert t.bodies == []
    finally:
        stop(server)


def test_a_first_refinement_is_placed_at_the_hole_that_was_read(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(harness_3a, "make_offline_fixture_config", lambda: dataclasses.replace(
        make_offline_fixture_config(), max_provider_calls_per_ask=5))
    server, c = offline(tmp_path)
    try:
        _first_refinement(c)
    finally:
        stop(server)


def _first_refinement(c: Client) -> None:
    _v, auth = new_study(c)
    c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "Hole", "operations": [
        {"op": "add_geometry", "kind": "rectangle", "id": "left", "fields": {
            n: {"value": v, "unit": "mm"} for n, v in (
                ("x", 0), ("y", 0), ("width", 50), ("height", 40))}},
        {"op": "add_material", "name": "Solid", "fields": {
            "k": {"value": 50, "unit": "W/(m·K)"}}},
        {"op": "add_part", "name": "Left part", "target": {"geometry": ["left"]},
         "material": "Solid", "thickness": {"value": 10, "unit": "mm"}},
        {"op": "cut_hole", "object": "left", **{
            n: {"value": v, "unit": "mm"} for n, v in (("x", 30), ("y", 12), ("radius", 4))}}]})
    handle, conv = session(c, auth, model=True)
    res = ask(c, handle, conv, "f1", "In the left part use a target of 2 mm and refine toward "
                                     "0.25 mm near the rim.")
    assert [o["tool"] for o in res["operations"]] == ["read_model", "read_object"]
    assert res["termination"] != "max_turns_reached"
    rule, rim = res["proposals"][0]["operations"]
    assert rule["size"]["value"] == 2 and rim["size_min"]["value"] == 0.25
    assert rim["target"]["x"] == pytest.approx([26, 34])
    assert rim["target"]["y"] == pytest.approx([8, 16])
    assert not [i for i in res["proposals"][0]["issues"] if i["severity"] == "error"
                and "refinement" in str(i).lower()]
