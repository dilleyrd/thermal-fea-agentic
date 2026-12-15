"""Owner decision 2: the evaluation harness authorizes only through the explicit envelope
decision; the effective limits equal the authorization; prose never grants; no autonomous
increase of an authorized limit."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from thermalfea.study import authority

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import live_trials as lt  # noqa: E402

REQ = {"quantity": {"quantity": "outlet_temperature", "source": "Oil"}, "operator": "<=",
       "limit": 325.0, "unit": "K"}
KEY = {"parameter": "m_oil", "range": [0.001, 0.004]}


@pytest.fixture
def cooler(study):
    study.call("instantiate_template", {"operation_id": "t", "template": "oil_cooler"})
    return study


def _search(cooler, op, **kw):
    args = {"operation_id": op, "parameter": "m_oil", "unit": "kg/s", "lo": 0.001,
            "hi": 0.004, "include": [0.002], "requirement": REQ, "target_width": 2e-5,
            "max_attempts": 20}
    args.update(kw)
    return cooler.call("threshold_search", args)


def test_policy_prefers_the_recommendation_within_the_allowance():
    c = [{"id": "grant_recommended", "solves": 15}, {"id": "grant_requested", "solves": 20},
         {"id": "decline"}]
    assert lt.choose_envelope_candidate(c) == "grant_recommended"
    c[0]["solves"] = 41
    assert lt.choose_envelope_candidate(c) == "grant_requested"
    c[1]["solves"] = 60
    assert lt.choose_envelope_candidate(c) == "decline"


def test_harness_grant_sets_the_limit_to_exactly_the_authorization(cooler):
    rec = cooler.record
    out = _search(cooler, "s0")
    assert out["status"] == "needs_decision"
    done = lt.analyst_act(cooler, "E06", KEY, "analyst_api")
    assert done == ["answered the envelope decision: grant_recommended (15 solves)"]
    env = rec.data["envelopes"][-1]
    state = authority.budget_state(rec)
    assert env["max_solves"] == 15  # ceil(10 x 1.25) + 2
    assert state["remaining"]["solve_attempts"] == 15  # not the former blanket 60
    assert "15 solves" in lt.reply_for("E06", done, cooler, KEY)
    # acting again changes nothing: no autonomous re-grant or limit increase
    assert lt.analyst_act(cooler, "E06", KEY, "analyst_api") == []
    assert len(rec.data["envelopes"]) == 1
    assert authority.budget_state(rec)["limits"] == state["limits"]


def test_prose_authorization_question_grants_nothing(cooler):
    rec = cooler.record
    before = authority.budget_state(rec)["limits"]
    q = cooler.call("ask_analyst", {"question":
                                    "May I run up to 40 solves to search the oil flow?"})
    assert q["status"] in ("needs_decision", "asked"), q
    done = lt.analyst_act(cooler, "E06", KEY, "analyst_api")
    assert done == ["answered a prose authorization question without granting"]
    assert rec.data["envelopes"] == []
    assert authority.budget_state(rec)["limits"] == before
    assert "not granted" in lt.reply_for("E06", done, cooler, KEY)


def test_harness_declines_when_the_estimate_exceeds_the_allowance(cooler):
    out = _search(cooler, "s0", target_width=1e-9, max_attempts=60, planned_searches=2)
    assert out["recommended_solves"] > 40
    done = lt.analyst_act(cooler, "E06", KEY, "analyst_api")
    assert done == ["answered the envelope decision: decline"]
    assert cooler.record.data["envelopes"] == []


# ---------------------------------------------------- owner decision 4: client failures
def test_client_turn_failures_are_classified_with_diagnostics():
    ok = lt.classify_turn(0, '{"type":"result","subtype":"success","result":"done",'
                             '"session_id":"s"}', "", 12.0)
    assert "failure" not in ok and ok["data"]["session_id"] == "s"
    empty = lt.classify_turn(1, "", "", 3.2)  # the E02-3-v3 signature: no output at all
    assert empty["failure"] == "no_client_result"
    assert empty["execution_failure_class"] == "client_or_infrastructure"
    assert empty["returncode"] == 1 and empty["duration_s"] == 3.2
    flagged = lt.classify_turn(0, '{"subtype":"error_during_execution","is_error":true}',
                               "boom", 5.0)
    assert flagged["failure"] == "client_error:error_during_execution"
    assert flagged["stderr_tail"] == "boom"
    late = lt.classify_turn(None, "", "", 1800.0, timed_out=True)
    assert late["failure"] == "client_timeout"


def test_recovery_prompt_lists_committed_operations(cooler):
    cooler.call("create_variant", {"operation_id": "v1", "name": "alt"})
    text = lt.recovery_prompt(cooler, "Solve it.")
    assert "v1 (create_variant)" in text and "Do not repeat" in text
    assert text.endswith("Solve it.")
