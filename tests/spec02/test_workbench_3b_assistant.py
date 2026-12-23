"""3B owner-scoped assistant: same operations and numbers as the buttons, never more power.

Real tool calls through the assistant pipeline against the offline fixture or an isolated
recording transport (no network); real Gmsh meshes and local workers in disposable studies.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study, no_secrets, save
from test_workbench_3a_assistant import Client, ask, authorize, serve, stop
from test_workbench_3a_study import plate
from wb2c2a import STUDY_TOOLS, RecordingTransport, answer, tool_call, tools

from thermalfea.study import workbench_engineering as eng
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
    validate_markdown_correspondence,
)
from thermalfea.study.workbench_fixture import make_offline_fixture_transport

MESH_Q = ("Generate the mesh for this saved plate and tell me how many triangles it has and "
          "which element has the smallest angle.")
COMPARE_Q = ("Compare the center temperature and left and right heat rates of these two runs. "
             "Explain why they changed.")


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def offline(tmp_path: Path) -> tuple[Any, Client]:
    return serve(tmp_path, make_offline_fixture_transport(), fixture=True)


def session(c: Client, auth: dict[str, str], **grants: Any) -> tuple[str, str]:
    src = c.ok("/api/study/assistant", {**auth, **({"grants": grants} if grants else {})})
    assert src["mode"] == ("scoped" if grants else "proposal_only")
    return src["snapshot_handle"], authorize(c, src["snapshot_handle"])["conversation_id"]


def solve(c: Client, auth: dict[str, str]) -> str:
    plan = c.ok("/api/study/run/prepare", auth)["run_plan"]
    out = c.ok("/api/study/run/submit", {**auth, "plan_id": plan["plan_id"],
                                         "plan_digest": plan["plan_digest"]})
    end = time.monotonic() + 60
    while out["jobs"]["active"] is not None and time.monotonic() < end:
        time.sleep(0.1)
        out = c.ok("/api/study/run/status", auth)
    assert out["jobs"]["job"]["phase"] == "verified", out["jobs"]
    return str(out["jobs"]["job"]["run_id"])


def state(c: Client, auth: dict[str, str]) -> dict[str, Any]:
    return c.ok("/api/study/state", auth)


def export(c: Client, conv: str) -> dict[str, Any]:
    doc = c.ok("/api/live/export", {"conversation_id": conv, "format": "json"})["export"]
    assert validate_investigation_export(doc) == []
    md = render_investigation_markdown(doc)
    assert validate_markdown_correspondence(doc, md) == []
    return doc


def test_scoped_mesh_and_prepare_share_the_operation_and_start_nothing(tmp_path: Path) -> None:
    server, c = offline(tmp_path)
    try:
        view, auth = new_study(c)
        save(c, auth, plate(), 0, "op-save-r1")
        direct = c.ok("/api/study/mesh", {**auth, "expected_revision": 1})
        summary = direct["inspection"]["current"]["summary"]
        handle, conv = session(c, auth, mesh=True, prepare=True)
        before = state(c, auth)
        res = ask(c, handle, conv, "q1", MESH_Q)
        op = res["operations"][0]
        assert op["tool"] == "generate_mesh" and op["outcome"] == "reused"
        assert op["result"]["reused_from"] == direct["operation"]["operation_id"]
        assert op["result"]["operation_id"] != direct["operation"]["operation_id"]
        assert op["result"]["mesh"]["triangles"] == summary["triangles"]
        assert op["result"]["mesh"]["min_angle_deg"] == summary["min_angle_deg"]
        assert f"{summary['triangles']} triangles" in res["text"]
        assert str(summary["lowest_angle_element"]) in res["text"]
        res = ask(c, handle, conv, "q2", "Prepare the run for this plate.")
        plan = res["operations"][0]["result"]
        assert plan["status"] == "prepared" and plan["started"] is False
        after = state(c, auth)
        assert after["run_plan"]["plan_id"] == plan["plan_id"]
        assert after["run_plan"]["prepared_by"]["kind"] == "assistant"
        for k in ("runs", "revisions"):
            assert after[k] == before[k]
        assert after["study"]["journal_seq"] == before["study"]["journal_seq"] if (
            "journal_seq" in before["study"]) else True
        res = ask(c, handle, conv, "q3", "What is the job status?")
        assert res["operations"][0]["result"]["job"] is None
        # a tool the model was never given is refused and nothing starts
        res = ask(c, handle, conv, "q4", "Start the job yourself.")
        assert res.get("operations", []) == [] and state(c, auth)["runs"] == before["runs"]
        doc = export(c, conv)
        ops = doc["native_operations"]
        assert [o["tool"] for o in ops] == ["generate_mesh", "prepare_solve", "read_job_status"]
        assert all(o["computed_by"] == "ThermalFEA" for o in ops)
        assert doc["authority"]["engineering_scope"]["decision"] == "owner_allowed_capabilities"
        assert set(doc["authority"]["tool_allowlist"]) == {
            *STUDY_TOOLS, "generate_mesh", "prepare_solve", "read_job_status"}
        assert "nodes_m" not in json.dumps(doc) and "temperature_K\": [" not in json.dumps(doc)
        no_secrets(json.dumps(doc), auth["lease"], auth["study_handle"], str(tmp_path),
                   view["study"]["title"])
        # a saved revision ends the permission
        save(c, auth, plate(mesh_size={"value": 6, "unit": "mm"}), 1, "op-save-r2")
        status, out = c.post("/api/live/ask", {
            "conversation_id": conv, "snapshot_handle": handle, "request_id": "q5",
            "question": MESH_Q})
        assert status == 403 and out["error_code"] == "engineering_scope_expired"
    finally:
        stop(server)


def test_scoped_results_equal_direct_readings_and_stay_inside_the_selection(
        tmp_path: Path) -> None:
    server, c = offline(tmp_path)
    try:
        _view, auth = new_study(c)
        save(c, auth, plate(), 0, "op-save-r1")
        r1 = solve(c, auth)
        soft = plate(material={"name": "Soft", "k": {"value": 25, "unit": "W/(m K)"}})
        save(c, auth, soft, 1, "op-save-r2")
        r2 = solve(c, auth)
        handle, conv = session(c, auth, results=[r1, r2])
        res = ask(c, handle, conv, "q1", COMPARE_Q)
        rows = {r["id"]: r for r in res["operations"][0]["result"]["rows"]}
        direct = c.ok("/api/study/results", {"study_handle": auth["study_handle"],
                                             "baseline": r1, "comparison": r2})
        for row in direct["rows"]:
            assert rows[row["id"]]["baseline"] == row["baseline"]
            assert rows[row["id"]]["comparison"] == row["comparison"]
        heat = sorted((r["baseline"], r["comparison"]) for k, r in rows.items()
                      if k.startswith("Q:"))
        assert heat == [(pytest.approx(-20, abs=1e-3), pytest.approx(-10, abs=1e-3)),
                        (pytest.approx(20, abs=1e-3), pytest.approx(10, abs=1e-3))]
        assert "conductivity" in res["text"]
        res = ask(c, handle, conv, "q2", "What is the temperature at (25, 20) mm?")
        got = res["operations"][0]["result"]
        same = c.ok("/api/study/probe", {**auth, "run_id": r2,
                                         "x": {"value": 25, "unit": "mm"},
                                         "y": {"value": 20, "unit": "mm"}})
        assert got["T_K"] == same["T_K"] == pytest.approx(375, abs=1e-3)
        res = ask(c, handle, conv, "q3", "What is the heat rate through the left edge?")
        same = c.ok("/api/study/boundary", {**auth, "run_id": r2, "edge": "left"})
        assert res["operations"][0]["result"]["heat_W"] == same["heat_W"]
        assert set(export(c, conv)["authority"]["tool_allowlist"]) == {
            *STUDY_TOOLS, "read_results", "compare_results", "compare_runs",
            "probe_temperature", "measure_boundary",
            "show_result_view"}
        # only the selected run may be read
        svc = server.study_service
        src = c.ok("/api/study/assistant", {**auth, "grants": {"results": [r1]}})
        assert src["grants"]["results"] == [{"run_id": r1, "revision": 1}]
        sid = next(iter(svc._open.values())).assistant_scope["scope_id"]
        for name, args in (("probe_temperature", {"run_id": r2}), ("generate_mesh", {}),
                           ("prepare_solve", {}), ("run_submit", {}), ("apply", {})):
            with pytest.raises(Exception, match="did not allow") as e:
                svc.assistant_operation(sid, name, args, {"kind": "assistant"})
            assert e.value.code == "not_authorized"
    finally:
        stop(server)


def test_scoped_remote_consent_is_exact_and_revocation_stops_tools(tmp_path: Path) -> None:
    t = RecordingTransport([
        tools(tool_call("c1", "generate_mesh", {}),
              tool_call("c2", "generate_mesh", {"mesh_size": 1}),
              tool_call("c3", "compare_runs", {}), tool_call("c4", "run_submit", {})),
        answer("The mesh was generated by ThermalFEA."), answer("unused")])
    server, c = serve(tmp_path, t)
    try:
        view, auth = new_study(c)
        save(c, auth, plate(), 0, "op-save-r1")
        src = c.ok("/api/study/assistant", {**auth, "grants": {"mesh": True}})
        status, out = c.post("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"]})
        assert status == 428
        d = out["disclosure"]
        assert "generate the inspection mesh" in d["powers"] and "scope_digest" in (
            d["consent_fields"])
        assert set(d["allowed_tools"]) == STUDY_TOOLS | {"generate_mesh"}
        assert any("node coordinates" in x for x in d["not_sent"])
        # consent to something else (a proposal-only session) does not cover the mesh
        good = {"acknowledged": True, **{k: d[k] for k in d["consent_fields"]}}
        for bad in ({k: v for k, v in good.items() if k != "scope_digest"},
                    {**good, "scope_digest": "0" * 64}):
            assert c.post("/api/live/authorize", {
                "snapshot_handle": src["snapshot_handle"], "engineering_consent": bad})[0] == 428
        assert t.bodies == []
        conv = c.ok("/api/live/authorize", {"snapshot_handle": src["snapshot_handle"],
                                            "engineering_consent": good})["conversation_id"]
        res = ask(c, src["snapshot_handle"], conv, "q1", MESH_Q)
        assert [o["outcome"] for o in res["operations"]] == ["completed"]
        doc = export(c, conv)
        assert [a["status"] == "ok" for a in doc["questions"][0]["attempts"]] == [
            True, False, False, False]
        wire = json.dumps(t.bodies)
        assert eng.SCOPED_INSTRUCTION_ID != eng.ENGINEERING_INSTRUCTION_ID
        no_secrets(wire, auth["lease"], auth["study_handle"], str(tmp_path),
                   view["study"]["title"])
        assert "nodes_m" not in wire
        c.ok("/api/live/revoke", {"conversation_id": conv})
        status, out = c.post("/api/live/ask", {
            "conversation_id": conv, "snapshot_handle": src["snapshot_handle"],
            "request_id": "q2", "question": MESH_Q})
        assert status == 403 and out["error_code"] == "engineering_consent_revoked"
        assert len(t.bodies) == 2
    finally:
        stop(server)


def test_permission_lost_during_a_reply_refuses_the_tool(tmp_path: Path) -> None:
    hold: dict[str, Any] = {}

    def late(_req: dict[str, Any]) -> Any:
        hold["revoke"]()
        return tools(tool_call("c1", "generate_mesh", {}))

    t = RecordingTransport([late, answer("It was refused.")])
    server, c = serve(tmp_path, t)
    try:
        _view, auth = new_study(c)
        save(c, auth, plate(), 0, "op-save-r1")
        handle, conv = session(c, auth, mesh=True)
        # the owner's save arrives while the model is still answering
        hold["revoke"] = lambda: save(
            c, auth, plate(mesh_size={"value": 7, "unit": "mm"}), 1, "op-save-r2")
        status, out = c.post("/api/live/ask", {
            "conversation_id": conv, "snapshot_handle": handle, "request_id": "q1",
            "question": MESH_Q})
        assert "completed" not in [o["outcome"] for o in out.get("operations") or []], out
        assert status == 403 and out["error_code"] == "engineering_scope_expired"
        assert state(c, auth)["inspection"]["current"] is None
    finally:
        stop(server)


def test_proposal_only_catalog_and_prompt_are_unchanged_by_the_scoped_mode() -> None:
    plain = eng.make_engineering_source({"study_key": "S", "saved_revision": 1})
    assert set(plain.catalog.names) == STUDY_TOOLS
    assert plain.system_prompt == eng.ENGINEERING_SYSTEM_PROMPT and plain.operations is None
    for name in ("read_model", "read_results", "compare_results", "inspect_topology"):
        assert name not in plain.catalog.names
    full = eng.scoped_tool_catalog({"mesh": True, "prepare": True, "results": [
        {"run_id": "x", "revision": 1}]})
    assert not [n for n in full.names if any(w in n for w in (
        "submit", "cancel", "apply", "save", "approve", "repair", "transfer"))]
