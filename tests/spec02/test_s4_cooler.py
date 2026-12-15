"""S4 cooler (M3): E05 reference, E06 threshold search, E15 competing requirements, E16 budgets.

Independent crossings (S02-03, first-principles e-NTU, verified by the primary):
nominal films 0.0023194988 kg/s, 0.8 x h_oil 0.0019198735 kg/s; Q = 110 W at 0.0015676781.
"""

from __future__ import annotations

import pytest

from thermalfea import api
from thermalfea.study import analyst

ROOT_NOMINAL = 0.0023194988
ROOT_LOW_FILM = 0.0019198735
OIL_OUT = {"quantity": "outlet_temperature", "source": "Oil"}
REQ_T = {"quantity": OIL_OUT, "operator": "<=", "limit": 325.0, "unit": "K"}


@pytest.fixture
def cooler(study):
    out = study.call("instantiate_template", {"operation_id": "tpl", "template": "oil_cooler"})
    assert out["status"] == "applied"
    return study


def test_e05_constant_film_reference_and_applicability(cooler):
    run = cooler.call("run_case", {"operation_id": "n", "label": "nominal", "wait_s": 120})["run"]
    ref = cooler.call("check_reference", {"run_id": run["run_id"], "method": "counterflow_entu"})
    assert ref["status"] == "passed"
    assert ref["solved"]["T_hot_out_K"] == pytest.approx(322.06, abs=0.01)
    assert ref["reference"]["NTU"] == pytest.approx(0.6878, abs=1e-3)
    app = cooler.call("check_applicability", {})
    assert {s["stream"]: s["regime"] for s in app["streams"]} == {"Oil": "laminar",
                                                                    "Water": "laminar"}
    assert "constant films" in app["note"]


def _replay(cooler, run_id: str) -> float:
    """Independent re-solve of a stored effective case through the conventional API."""
    model = api.load(cooler.record.run_dir(run_id) / "case.tfea")
    built = api.build(model)
    res = api.solve(model, api.mesh(model, built), built=built,
                    path=cooler.record.root / f"replay-{run_id}.h5")
    return float(api.measure(res, OIL_OUT, run_id=res.run_id)["value_si"])


def _search(cooler, op: str, **kw):
    args = {"operation_id": op, "parameter": "m_oil", "unit": "kg/s", "lo": 0.001,
            "hi": 0.004, "include": [0.002], "requirement": REQ_T, "target_width": 2e-5,
            "max_attempts": 20, "uncertainty": 0.01}
    args.update(kw)
    return cooler.call("threshold_search", args)


def test_e06_threshold_needs_envelope_then_brackets_both_scenarios(cooler):
    refused = _search(cooler, "s0")
    assert refused["status"] == "needs_decision" and refused["code"] == "envelope_required"
    assert [c["id"] for c in refused["candidates"]] == ["grant_recommended",
                                                         "grant_requested", "decline"]
    assert refused["estimate"]["solves"] == 10  # 4 initial samples + ceil(log2(1e-3/2e-5))
    dec_id = refused["decision_id"]
    # the analyst grants it from the decision; the solve limit is raised to fit
    analyst.answer_decision(cooler.session, dec_id, channel="analyst_api",
                            candidate="grant_requested")
    assert cooler.record.data["envelopes"][-1]["max_solves"] == 20
    analyst.grant_envelope(cooler.session, channel="analyst_api",
                           parameters={"m_oil": {"min": 0.001, "max": 0.004}}, max_solves=40,
                           purpose="E06 threshold study")
    analyst.set_limits(cooler.session, {"solve_attempts": 60}, channel="analyst_api")
    nominal = _search(cooler, "s1")["search"]
    assert nominal["status"] == "bracketed", [(s["x"], s.get("error")) for s in nominal["samples"]]
    (b,) = nominal["brackets"]
    assert b["feasible"]["x"] < b["infeasible"]["x"] and b["width"] <= 2e-5 * (1 + 1e-9)
    assert b["feasible"]["x"] - 2e-5 <= ROOT_NOMINAL <= b["infeasible"]["x"] + 2e-5
    assert {0.001, 0.002, 0.004} <= {round(s["x"], 9) for s in nominal["samples"]}
    # sensitivity: 0.8 x oil film as an isolated labelled variant; the baseline is kept
    cooler.call("create_variant", {"operation_id": "v", "name": "oil film x0.8"})
    ch = cooler.call("propose_stream_change", {"operation_id": "f", "stream": "Oil",
                                               "film_factor": 0.8, "source": "supplied",
                                               "variant": "oil film x0.8"})
    assert ch["status"] == "applied"
    low = _search(cooler, "s2", variant="oil film x0.8")["search"]
    assert low["status"] == "bracketed", [(s["x"], s.get("error")) for s in low["samples"]]
    (b2,) = low["brackets"]
    assert b2["feasible"]["x"] - 2e-5 <= ROOT_LOW_FILM <= b2["infeasible"]["x"] + 2e-5
    assert nominal["attempts"] + low["attempts"] <= 40
    # every bracket endpoint re-solved outside the agent: same sign, outlet within 0.01 K
    for br in (b, b2):
        for end in ("feasible", "infeasible"):
            t = _replay(cooler, br[end]["run_id"])
            assert abs(t - br[end]["observed"]) < 0.01
            assert (t <= 325.0) == (end == "feasible")
    base, _ = cooler.session.snapshot()
    assert base.streams[0].h_override(0.0) == pytest.approx(49.4652720648725)


def test_e06_limit_above_all_samples_and_failed_interior_case(cooler):
    analyst.set_limits(cooler.session, {"solve_attempts": 60}, channel="analyst_api")
    analyst.grant_envelope(cooler.session, channel="analyst_api",
                           parameters={"m_oil": {"min": 0.001, "max": 0.004}}, max_solves=40)
    high = _search(cooler, "h", requirement={**REQ_T, "limit": 360.0})["search"]
    assert high["status"] == "all_feasible" and high["brackets"] == []
    assert any("no threshold" in n for n in high["notes"])
    cooler.context.extra["fault_samples"] = [0.002]
    failed = _search(cooler, "x", interior=0)["search"]
    bad = [s for s in failed["samples"] if not s["ok"]]
    assert [round(s["x"], 9) for s in bad] == [0.002]
    # the crossing lies between 0.002 (failed) and 0.004: no bracket is drawn across it
    assert failed["status"] in ("all_feasible", "partial", "no_evidence") or all(
        not (br["feasible"]["x"] < 0.002 < br["infeasible"]["x"]) for br in failed["brackets"])
    assert any("failed" in n for n in failed["notes"])


def test_e06_two_attempt_budget_gives_honest_partial_result(cooler):
    analyst.grant_envelope(cooler.session, channel="analyst_api",
                           parameters={"m_oil": {"min": 0.001, "max": 0.004}}, max_solves=2)
    out = _search(cooler, "p")["search"]
    assert out["attempts"] == 2 and out["status"] in ("partial", "all_feasible", "no_evidence")
    assert out["brackets"] == [] or not all(b["resolved"] for b in out["brackets"])
    assert any("only 2 of 20" in n for n in out["notes"])


def test_e15_competing_requirements_and_uncertainty(cooler):
    runs = {}
    for m in (0.001, 0.004):
        cooler.call("create_variant", {"operation_id": f"v{m}", "name": f"m{m}"})
        analyst.grant_envelope(cooler.session, channel="analyst_api",
                               parameters={"m_oil": {"min": m, "max": m}}, max_solves=1)
        assert cooler.call("propose_parameter_change", {
            "operation_id": f"p{m}", "name": "m_oil", "value": {"value": m, "unit": "kg/s"},
            "variant": f"m{m}"})["status"] == "applied"
        runs[m] = cooler.call("run_case", {"operation_id": f"r{m}", "label": f"m_oil {m}",
                                           "variant": f"m{m}", "wait_s": 120})["run"]["run_id"]
    reqs = [{"name": "oil outlet", **REQ_T},
            {"name": "duty", "quantity": {"quantity": "duty", "source": "Water"},
             "operator": ">=", "limit": 110.0, "unit": "W"}]
    tables = cooler.call("evaluate_requirements", {"run_ids": [runs[0.001], runs[0.004]],
                                                   "requirements": reqs})["tables"]
    status = {t["run_id"]: {r["requirement"]: r["status"] for r in t["rows"]} for t in tables}
    assert status[runs[0.001]] == {"oil outlet": "passed", "duty": "failed"}
    assert status[runs[0.004]] == {"oil outlet": "failed", "duty": "passed"}
    assert all(t["overall"]["status"] == "criterion_exceeded" for t in tables)
    # synthetic uncertainty interval spanning the temperature limit at 0.004 kg/s (334 K)
    wide = [{**reqs[0], "uncertainty": 10.0}, reqs[1]]
    t2 = cooler.call("evaluate_requirements", {"run_ids": [runs[0.004]],
                                               "requirements": wide})["tables"][0]
    assert t2["rows"][0]["status"] == "margin_unresolved" and t2["rows"][0]["nominal"] == "failed"


def test_e16_planner_bounds_unknown_estimate_exhaustion_and_timeout(cooler):
    jobs = cooler.jobs
    gate = jobs.admit()
    assert gate["admit"] and gate["estimate_s"] is None and "unknown" in gate["estimate_basis"]
    # synthetic history: a 90 s solve, 30 s left
    cooler.record.data["runs"]["hist"] = {"run_id": "hist", "state": "complete",
                                          "elapsed_s": 90.0, "variant": None}
    analyst.set_limits(cooler.session, {"wall_time_s": 30.0}, channel="analyst_api")
    out = cooler.call("run_case", {"operation_id": "big", "label": "refine"})
    assert out["status"] == "refused" and out["code"] == "budget_insufficient"
    assert out["planner"]["estimate_s"] == 90.0 and out["planner"]["remaining_wall_time_s"] == 30
    del cooler.record.data["runs"]["hist"]
    # exhausted attempts
    analyst.set_limits(cooler.session, {"wall_time_s": 1800.0, "solve_attempts": 0},
                       channel="analyst_api")
    out = cooler.call("run_case", {"operation_id": "none", "label": "x"})
    assert out["status"] == "refused" and "no solve attempts" in out["message"]
    # timeout with a controlled clock: a stalled worker can never become a pass
    analyst.set_limits(cooler.session, {"solve_attempts": 5, "wall_time_s": 60.0},
                       channel="analyst_api")
    now = [0.0]
    jobs.clock = lambda: now[0]
    cooler.context.extra["run_fault"] = "hang"
    run = cooler.call("run_case", {"operation_id": "hang", "label": "stalls"})["run"]
    now[0] = 61.0
    st = cooler.call("run_status", {"run_id": run["run_id"]})["run"]
    assert st["state"] == "timeout"
    found = cooler.call("verify_run", {"run_id": run["run_id"]})["findings"]
    assert found[0]["status"] == "unresolved"


def test_a26_calibration_evidence_reused_as_validation_blocks_the_recommendation(cooler):
    run = cooler.call("run_case", {"operation_id": "r", "label": "nominal",
                                   "wait_s": 120})["run"]
    reqs = [{"name": "outlet", **REQ_T, "evidence_id": "rig-test-7",
             "evidence_role": "calibration"},
            {"name": "outlet check", **REQ_T, "evidence_id": "rig-test-7",
             "evidence_role": "validation"}]
    table = cooler.call("evaluate_requirements", {"run_ids": [run["run_id"]],
                                                  "requirements": reqs})["tables"][0]
    assert table["overall"]["status"] == "insufficient_evidence"
    assert any("calibration" in b for b in table["overall"]["blockers"])
