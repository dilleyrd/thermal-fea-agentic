"""M2 verification logic, requirement rows, decision precedence and the report gate."""

from __future__ import annotations

import pytest

from thermalfea.study import checks
from thermalfea.study.report import check_narrative


def _levels(values, res=(10, 20, 40, 80)):
    return [{"resolution": r, "value": v} for r, v in zip(res, values, strict=False)]


def test_sequence_monotone_contracting_within_tolerance_passes():
    f = checks.sequence_verdict(_levels([100.0, 100.4, 100.5, 100.525]), tolerance=0.05,
                                unit="K")
    assert f["status"] == "passed"
    assert f["observed"]["ratio"] == pytest.approx(0.25)


@pytest.mark.parametrize("values, reason", [
    ([100.0, 100.4, 100.2, 100.3], "oscillation"),
    ([100.0, 100.4, 100.9, 101.5], "do not contract"),
    ([100.0, 100.3], "fewer than 3"),
    ([100.0, 101.0, 101.5], "exceeds the tolerance"),
])
def test_sequence_inconclusive_is_unresolved_with_data(values, reason):
    f = checks.sequence_verdict(_levels(values), tolerance=0.05, unit="K")
    assert f["status"] == "unresolved"
    assert reason in f["observed"]["reason"]
    assert f["observed"]["levels"]  # the underlying data is returned


def test_sequence_moving_peak_is_unresolved():
    levels = [{"resolution": r, "value": v, "location": loc}
              for r, v, loc in ((10, 1.0, "a"), (20, 1.01, "a"), (40, 1.012, "b"))]
    assert "location" in checks.sequence_verdict(levels, tolerance=1.0, unit="K"
                                                 )["observed"]["reason"]


def test_converged_but_unbalanced_run_fails_conservation():
    run = {"run_id": "r1", "state": "complete", "run_status": "complete"}
    bad = {"heat_in": [100.0], "heat_out": [99.0], "imbalance": [1.0]}
    found = {f["category"]: f["status"] for f in checks.run_findings(run, bad)}
    assert found == {"model_validity": "passed", "solver_convergence": "passed",
                     "conservation": "failed"}
    overall = checks.overall_recommendation([{"requirement": "q", "status": "passed"}],
                                            checks.run_findings(run, bad))
    assert overall["status"] == "insufficient_evidence" and not overall["unqualified"]


def test_timeout_never_passes():
    found = checks.run_findings({"run_id": "r", "state": "timeout"}, None)
    assert found[0]["status"] == "unresolved"
    assert checks.overall_recommendation([], found)["unqualified"] is False


def test_uncertainty_straddling_limit_reports_nominal_separately():
    row = checks.requirement_row(
        {"name": "T_out", "operator": "<=", "limit": 325.0, "unit": "K"},
        {"status": "passed", "observed": 324.9, "margin": 0.1, "evidence": {"run_id": "r"}},
        uncertainty=0.3)
    assert row["status"] == "margin_unresolved" and row["nominal"] == "passed"
    overall = checks.overall_recommendation([row])
    assert overall["status"] == "nominal_only" and not overall["unqualified"]


def test_violation_takes_precedence_over_unknowns():
    rows = [{"requirement": "a", "status": "failed"}, {"requirement": "b", "status": "pending"}]
    assert checks.overall_recommendation(rows)["status"] == "criterion_exceeded"


def test_calibration_reuse_as_validation_is_flagged():
    issues = checks.independence_issues([
        {"evidence_id": "test-7", "role": "calibration"},
        {"evidence_id": "test-7", "role": "validation", "requirement": "h_oil"},
    ])
    assert issues and "calibration" in issues[0]


def test_report_gate_refuses_contradiction_and_untraceable_numbers():
    manifest = {"runs": [{"value": 333.3333333, "limit": 325.0}]}
    ok = check_narrative("The joint carries 333.33 W.", manifest,
                         ["supported_within_evaluated_domain"])
    assert ok == []
    assert check_narrative("The joint carries 412 W.", manifest,
                           ["supported_within_evaluated_domain"])
    claims = check_narrative("The design meets all requirements.", manifest,
                             ["criterion_exceeded"])
    assert claims and "contradicts" in claims[0]
    qualified = check_narrative("The design does not meet all requirements.", manifest,
                                ["criterion_exceeded"])
    assert qualified == []
