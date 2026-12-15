"""S5 replay and saved evidence: E10, E22, E23 (A19, A24, A34)."""

from __future__ import annotations

from pathlib import Path

import pytest
from spec02_helpers import two_slab_text

from thermalfea.core.functions import Constant
from thermalfea.study import analyst, authority, open_study, replay
from thermalfea.study.record import StudyRecord


def _u01_with_manual_edit(study) -> str:
    two_slab_text(study)
    store = study.session.store
    store.manual_edit(lambda m: setattr(next(b for b in m.bcs if b.name == "Cold face"), "T",
                                        Constant(310.0)), "cold face 310 K")
    store.undo()
    run = study.call("run_case", {"operation_id": "r", "label": "U01 joint",
                                  "wait_s": 120})["run"]
    assert study.call("check_reference", {"run_id": run["run_id"],
                                          "method": "series_slabs"})["status"] == "passed"
    study.call("evaluate_requirements", {"run_ids": [run["run_id"]], "requirements": [
        {"name": "joint heat", "quantity": {"quantity": "contact_heat", "source": "Joint",
                                            "side": "HotSlab"},
         "operator": ">=", "limit": 300.0, "unit": "W"}]})
    return run["run_id"]


def test_e22_inspect_without_solving_then_replay_into_a_new_study(study, tmp_path: Path):
    rid = _u01_with_manual_edit(study)
    src_root = study.record.root
    study.close()
    source = StudyRecord.open(src_root)
    seen = replay.inspect_saved(source)
    assert seen["solves"] == 0 and seen["gaps"] == []
    assert seen["runs"][0]["results_available"]
    p = replay.plan(source)
    assert p["blockers"] == [] and p["estimate"]["solves"] == 1
    assert [s["kind"] for s in p["steps"]].count("manual") == 1
    target = open_study(tmp_path / "replay.tfstudy", create=True, title="replay")
    try:
        out = replay.replay(src_root, target, p)
        assert out["status"] == "stopped" and out["checkpoint"]["code"] == "replay_not_authorized"
        replay.authorize(target.record, p, channel="analyst_api")
        out = replay.replay(src_root, target, p)
        assert out["status"] == "complete", out
        (run,) = out["runs"]
        assert run["status"] == "reproduced" and run["new"] != rid
        names = {c["quantity"] for c in run["comparisons"]}
        assert {"heat_flow_W", "jump_K", "observed"} <= names
        assert target.record.data["approvals"] == []  # no approval was transferred
        assert StudyRecord.open(src_root).data["runs"].keys() == {rid}  # original unchanged
    finally:
        target.close()


def test_e22_u02_nominal_and_14mm_cases(study, tmp_path: Path):
    study.call("instantiate_template", {"operation_id": "t", "template": "oil_cooler"})
    nominal = study.call("run_case", {"operation_id": "n", "label": "nominal",
                                      "wait_s": 120})["run"]
    study.call("check_reference", {"run_id": nominal["run_id"], "method": "counterflow_entu"})
    study.call("create_variant", {"operation_id": "v", "name": "OD 14 mm"})
    analyst.grant_envelope(study.session, channel="analyst_api",
                           parameters={"D_o": {"min": 14.0, "max": 14.0}}, max_solves=1)
    assert study.call("propose_parameter_change", {
        "operation_id": "d", "name": "D_o", "value": {"value": 14.0, "unit": "mm"},
        "variant": "OD 14 mm"})["status"] == "applied"
    wall = study.call("inspect_target", {"selection": "water_wall",
                                         "variant": "OD 14 mm"})["target"]
    assert wall["physical_area"]["value"] == pytest.approx(0.08796459, rel=1e-7)
    base_wall = study.call("inspect_target", {"selection": "water_wall"})["target"]
    assert base_wall["physical_area"]["value"] == pytest.approx(0.07979645, rel=1e-7)
    big = study.call("run_case", {"operation_id": "b", "label": "D_o 14 mm",
                                  "variant": "OD 14 mm", "wait_s": 120})["run"]
    ref = study.call("check_reference", {"run_id": big["run_id"],
                                         "method": "counterflow_entu"})
    assert ref["status"] == "passed", ref
    src = study.record.root
    study.close()
    p = replay.plan(StudyRecord.open(src))
    target = open_study(tmp_path / "u02-replay.tfstudy", create=True, title="u02 replay")
    try:
        replay.authorize(target.record, p, channel="analyst_api")
        out = replay.replay(src, target, p)
        assert out["status"] == "complete", out
        assert {r["label"] for r in out["runs"]} == {"nominal", "D_o 14 mm"}
        assert all(r["status"] == "reproduced" for r in out["runs"])
    finally:
        target.close()


def test_e23_replay_stops_before_the_affected_action(study, tmp_path: Path):
    _u01_with_manual_edit(study)
    src = study.record.root
    study.close()
    source = StudyRecord.open(src)
    p = replay.plan(source)
    # expired authorization
    t1 = open_study(tmp_path / "t1.tfstudy", create=True)
    replay.authorize(t1.record, p, channel="analyst_api", expires_s=-1.0)
    assert replay.replay(src, t1, p)["checkpoint"]["code"] == "authorization_expired"
    t1.close()
    # exhausted budget: stops at the run, after the model steps
    t2 = open_study(tmp_path / "t2.tfstudy", create=True)
    analyst.set_limits(t2.session, {"solve_attempts": 0}, channel="analyst_api")
    replay.authorize(t2.record, p, channel="analyst_api")
    out = replay.replay(src, t2, p)
    assert out["status"] == "stopped" and out["checkpoint"]["code"] == "budget_insufficient"
    # retry after raising the limit: no duplicated operations
    analyst.set_limits(t2.session, {"solve_attempts": 5}, channel="analyst_api")
    n_ops = len([j for j in t2.record.data["journal"] if j["kind"] == "operation"])
    out = replay.replay(src, t2, p)
    assert out["status"] == "complete", out
    assert len([j for j in t2.record.data["journal"] if j["kind"] == "operation"]) == n_ops
    t2.close()
    # unknown operation and changed template input, in separate trials
    bad = dict(p, steps=[dict(s) for s in p["steps"]])
    bad["steps"][0]["blocked"] = "unknown operation 'run_python' in this version"
    t3 = open_study(tmp_path / "t3.tfstudy", create=True)
    replay.authorize(t3.record, bad, channel="analyst_api")
    assert replay.replay(src, t3, bad)["checkpoint"]["code"] in ("blocked", "plan_changed")
    t3.close()
    # a missing dependency (the manual edit's snapshot) is reported in the plan
    manual = next(j for j in source.data["journal"] if j["kind"] == "manual")
    (source.root / "models" / f"{manual['model_hash']}.tfea").unlink()
    p2 = replay.plan(StudyRecord.open(src))
    assert any("snapshot is missing" in b for b in p2["blockers"])


def test_e10_reopen_trace_historical_and_explicit_gap(study):
    rid = _u01_with_manual_edit(study)
    rep = study.call("write_report", {"title": "U01", "run_ids": [rid]})
    root = study.record.root
    study.close()
    again = open_study(root)  # no conversation exists or is needed
    try:
        run = again.record.data["runs"][rid]
        assert again.record.has_model(run["case_hash"])  # trace to the solved case model
        import json

        manifest = json.loads(Path(rep["files"][2]).read_text("utf-8"))
        stored = again.record.data["evidence"][rid]["references"][-1]["solved"]["heat_flow_W"]
        assert manifest["runs"][0]["references"][-1]["solved"]["heat_flow_W"] == stored
        # a dependent change makes the old evidence historical, not deleted
        assert again.call("propose_contact_change", {
            "operation_id": "c", "contact": "Joint", "factor": 0.5})["status"] == "applied"
        assert again.call("run_status", {"run_id": rid})["run"]["current"] is False
        assert rid in again.record.data["runs"]
        # a missing result file is an explicit gap
        (again.record.run_dir(rid) / "case.tfea.h5").unlink()
        gaps = replay.inspect_saved(again.record)["gaps"]
        assert gaps and "missing" in gaps[0]
        m = again.call("measure", {"run_id": rid, "quantity": "contact_heat",
                                   "source": "Joint"})
        assert m["status"] == "error" and "no stored results" in m["message"]
    finally:
        again.close()
    assert authority.DEFAULT_BUDGET["solve_attempts"] == 12
    assert pytest
