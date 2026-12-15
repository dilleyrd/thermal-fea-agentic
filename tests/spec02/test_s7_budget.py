"""Budget estimation, explicit authorization and pre-dispatch validation (owner decisions 1-3)."""

from __future__ import annotations

import pytest

from thermalfea.study import analyst, authority
from thermalfea.study.budget import estimate, search_solves

OIL = {"quantity": "outlet_temperature", "source": "Oil"}
REQ = {"quantity": OIL, "operator": "<=", "limit": 325.0, "unit": "K"}


def test_search_estimate_matches_the_search_algorithm():
    est = search_solves(lo=0.001, hi=0.004, target_width=2e-5, include=[0.002], interior=2)
    assert est["initial_samples"] == 4 and est["bisections_per_crossing"] == 6
    assert est["solves"] == 10


def test_investigation_estimate_with_contingency_and_limitations():
    plan = {"searches": [{"scenario": "nominal", "lo": 0.001, "hi": 0.004,
                          "target_width": 2e-5, "include": [0.002]},
                         {"scenario": "0.8 film", "lo": 0.001, "hi": 0.004,
                          "target_width": 2e-5, "include": [0.002]}],
            "single_runs": 2, "refinements": [{"levels": 3}]}
    state = {"remaining": {"solve_attempts": 12, "refinements": 3, "wall_time_s": 1800.0}}
    out = estimate(plan, per_solve_s=1.0, state=state)
    assert out["estimated_solves"] == 25
    assert out["recommended_solves"] == 34  # ceil(25 x 1.25) + 2 retries
    assert any("12 solve attempts left" in x for x in out["limitations"])
    unknown = estimate(plan, per_solve_s=None, state=state)
    assert unknown["estimated_wall_time_s"] is None and "unknown" in unknown["time_basis"]


@pytest.fixture
def cooler(study):
    study.call("instantiate_template", {"operation_id": "t", "template": "oil_cooler"})
    return study


def test_envelope_decision_recommends_and_limits_follow_only_explicit_grants(cooler):
    rec = cooler.record
    before = authority.budget_state(rec)["limits"]["solve_attempts"]
    out = cooler.call("threshold_search", {
        "operation_id": "s", "parameter": "m_oil", "unit": "kg/s", "lo": 0.001, "hi": 0.004,
        "include": [0.002], "requirement": REQ, "target_width": 2e-5, "max_attempts": 6,
        "planned_searches": 2})
    assert out["status"] == "needs_decision" and out["recommended_solves"] == 27
    ids = {c["id"]: c for c in out["candidates"]}
    assert ids["grant_recommended"]["solves"] == 27 and ids["grant_requested"]["solves"] == 12
    assert "Estimated need: 10 solves per search" in out["question"]
    # nothing changes until the analyst decides; a conversational answer grants nothing
    assert authority.budget_state(rec)["limits"]["solve_attempts"] == before
    assert rec.data["envelopes"] == []
    analyst.answer_decision(cooler.session, out["decision_id"], channel="analyst_api",
                            candidate="grant_recommended")
    env = rec.data["envelopes"][-1]
    state = authority.budget_state(rec)
    assert env["max_solves"] == 27 and env["channel"] == "analyst_api"
    assert state["remaining"]["solve_attempts"] == 27  # effective limit = authorization


def test_text_answer_to_an_envelope_decision_grants_nothing(cooler):
    out = cooler.call("threshold_search", {
        "operation_id": "s", "parameter": "m_oil", "unit": "kg/s", "lo": 0.001, "hi": 0.004,
        "requirement": REQ, "target_width": 2e-5, "max_attempts": 10})
    analyst.answer_decision(cooler.session, out["decision_id"], channel="analyst_api",
                            text="sure, go ahead with 40")
    assert cooler.record.data["envelopes"] == []
    assert authority.budget_state(cooler.record)["limits"]["solve_attempts"] == 12


@pytest.mark.parametrize("quantity, unit, message", [
    ({"request": "oil_outlet"}, "K", "quantity None"),
    ({"quantity": "oil_outlet"}, "K", "not one of"),
    ({"quantity": "outlet_temperature", "source": "Oyl"}, "K", "needs a source"),
    ({"quantity": "outlet_temperature", "source": "Oil"}, "W", "not a temperature unit"),
    ({"quantity": "max_temperature"}, "K", "needs a selection"),
])
def test_malformed_requirement_is_refused_before_any_solve(cooler, quantity, unit, message):
    analyst.grant_envelope(cooler.session, channel="analyst_api",
                           parameters={"m_oil": {"min": 0.001, "max": 0.004}}, max_solves=10)
    out = cooler.call("threshold_search", {
        "operation_id": "bad", "parameter": "m_oil", "unit": "kg/s", "lo": 0.001,
        "hi": 0.004, "requirement": {"quantity": quantity, "operator": "<=", "limit": 325.0,
                                     "unit": unit},
        "target_width": 2e-5, "max_attempts": 10})
    assert out["status"] == "error" and message in out["message"]
    assert cooler.record.data["runs"] == {}  # nothing dispatched
    assert authority.budget_state(cooler.record)["used"]["solve_attempts"] == 0


def test_malformed_refinement_quantity_consumes_no_budget(cooler):
    out = cooler.call("refinement_study", {
        "operation_id": "r", "kind": "spatial", "factors": [1, 0.5, 0.25],
        "quantity": {"quantity": "outlet_temperature", "source": "Nope"},
        "tolerance": 0.01, "unit": "K"})
    assert out["status"] == "error"
    state = authority.budget_state(cooler.record)
    assert state["used"]["refinements"] == 0 and cooler.record.data["runs"] == {}
