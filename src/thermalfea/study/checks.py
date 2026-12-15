"""Verification findings, mesh/time sequence verdicts and requirement tables (M2, A15, A25, A26).

The application issues every numerical verdict from stored evidence. A finding keeps model
validity, solver convergence, conservation, spatial and temporal verification, reference
agreement, physical applicability and the engineering decision separate (A15). A converged
solve never implies acceptance; acceptance is an analyst disposition recorded elsewhere.

Statuses: ``passed``, ``failed``, ``unresolved`` (evidence exists but is inconclusive),
``unavailable`` (evidence missing), ``not_applicable``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

CATEGORIES = (
    "model_validity",
    "solver_convergence",
    "conservation",
    "spatial_verification",
    "temporal_verification",
    "reference_agreement",
    "physical_applicability",
    "requirement",
    "decision",
)

#: M2 v1 conservation criterion: |imbalance| <= REL * throughput, with an absolute floor.
BALANCE_REL = 1e-6
BALANCE_ABS_FLOOR_W = 1e-9


def finding(
    category: str,
    status: str,
    *,
    test: str,
    criterion: str,
    observed: Any = None,
    unit: str | None = None,
    source: Any = None,
    implication: str = "",
) -> dict[str, Any]:
    if category not in CATEGORIES:
        raise ValueError(f"unknown finding category {category!r}")
    return {"category": category, "status": status, "test": test, "criterion": criterion,
            "observed": observed, "unit": unit, "source": source, "implication": implication}


def run_findings(run: dict[str, Any], balance: dict[str, Sequence[float]] | None) -> list[dict]:
    """Validity, convergence and conservation findings of one run record."""
    src = {"run_id": run["run_id"]}
    out: list[dict[str, Any]] = []
    state = run.get("state")
    if state == "failed":
        err = run.get("error") or "failed"
        invalid = "Model" in str(run.get("error_type")) or "readback" in err
        out.append(finding(
            "model_validity" if invalid else "solver_convergence", "failed",
            test="run completed", criterion="the solve completes", observed=err, source=src,
            implication="no result from this run may be used",
        ))
        return out
    if state in ("timeout", "cancelled", "interrupted"):
        out.append(finding(
            "solver_convergence", "unresolved", test="run completed",
            criterion="the solve completes", observed=state, source=src,
            implication="partial results only; a timed-out or cancelled run cannot pass",
        ))
        return out
    if state != "complete":
        out.append(finding("solver_convergence", "unavailable", test="run completed",
                           criterion="the solve completes", observed=state, source=src))
        return out
    out.append(finding("model_validity", "passed", test="validation and compiled readback",
                       criterion="no validation error; compiled assignments match expectations",
                       observed="no blocking issue", source=src))
    run_status = run.get("run_status")
    out.append(finding(
        "solver_convergence", "passed" if run_status in (None, "complete") else "failed",
        test="native convergence flags", criterion="every stored step converged",
        observed=run_status or "complete", source=src,
    ))
    out.append(balance_finding(balance, src))
    return out


def balance_finding(balance: dict[str, Sequence[float]] | None, source: Any,
                    rel: float = BALANCE_REL) -> dict[str, Any]:
    """Global energy conservation of the last stored step (generation + signed heat = storage).

    The residual is normalized by the heat throughput ``max(heat_in, heat_out)``; when the
    throughput is below the absolute floor the absolute imbalance is judged instead.
    """
    crit = f"|imbalance| <= {rel:g} x throughput (absolute floor {BALANCE_ABS_FLOOR_W:g} W)"
    if not balance or "imbalance" not in balance:
        return finding("conservation", "unavailable", test="global energy balance",
                       criterion=crit, source=source)
    imb = float(balance["imbalance"][-1])
    thr = max(abs(float(balance.get("heat_in", [0.0])[-1])),
              abs(float(balance.get("heat_out", [0.0])[-1])))
    if thr < BALANCE_ABS_FLOOR_W:
        ok, observed, unit = abs(imb) <= BALANCE_ABS_FLOOR_W, imb, "W"
    else:
        ok, observed, unit = abs(imb) <= rel * thr, imb / thr, "1"
    return finding(
        "conservation", "passed" if ok else "failed", test="global energy balance",
        criterion=crit, observed=observed, unit=unit, source=source,
        implication="" if ok else "the solution does not conserve energy; do not use it",
    )


def reference_finding(name: str, observed: float, reference: float, *, unit: str,
                      tol_abs: float | None = None, tol_rel: float | None = None,
                      source: Any = None) -> dict[str, Any]:
    """Agreement of a solved quantity with an independent reference."""
    diff = observed - reference
    limits = []
    ok = True
    if tol_abs is not None:
        limits.append(f"|diff| <= {tol_abs:g} {unit}")
        ok = ok and abs(diff) <= tol_abs
    if tol_rel is not None:
        limits.append(f"|diff|/|ref| <= {tol_rel:g}")
        ok = ok and abs(diff) <= tol_rel * abs(reference)
    return finding(
        "reference_agreement", "passed" if ok else "failed", test=name,
        criterion=" and ".join(limits) or "reported only",
        observed={"value": observed, "reference": reference, "difference": diff}, unit=unit,
        source=source,
    )


def sequence_verdict(
    levels: Sequence[dict[str, Any]],
    *,
    tolerance: float,
    unit: str,
    kind: str = "spatial",
) -> dict[str, Any]:
    """Judge a systematically refined sequence (coarse to fine) of one quantity (M2).

    Each level is ``{"resolution": n, "value": v}`` with optional ``"location"``. A trend is
    *demonstrated* only with at least three levels whose successive differences keep their sign
    and contract (``0 < r < 1``), whose last difference is within ``tolerance`` and whose
    Richardson-type remainder ``|d2| r / (1 - r)`` is also within it. Oscillation, stagnation,
    growth, a moving extremum or too few levels give ``unresolved`` with the data. An error bound
    is never inferred from the last difference alone.
    """
    category = "spatial_verification" if kind == "spatial" else "temporal_verification"
    data = [dict(level) for level in levels]
    crit = (f"three or more refined levels, monotone contracting differences, last difference "
            f"and extrapolated remainder <= {tolerance:g} {unit}")
    if len(data) < 3:
        return finding(category, "unresolved", test=f"{kind} refinement sequence",
                       criterion=crit, observed={"levels": data, "reason": "fewer than 3 levels"},
                       unit=unit)
    res = [float(level["resolution"]) for level in data]
    if any(b <= a for a, b in zip(res, res[1:], strict=False)):
        return finding(category, "unresolved", test=f"{kind} refinement sequence",
                       criterion=crit, observed={"levels": data,
                                                 "reason": "resolution is not increasing"},
                       unit=unit)
    vals = [float(level["value"]) for level in data]
    diffs = [b - a for a, b in zip(vals, vals[1:], strict=False)]
    locs = [level.get("location") for level in data]
    reason = None
    if any(loc is not None for loc in locs) and len({str(loc) for loc in locs[-2:]}) > 1:
        reason = "the extremum location changes between the finest levels"
    d1, d2 = diffs[-2], diffs[-1]
    if reason is None and any(d == 0.0 for d in diffs[-2:]) and abs(d2) > tolerance:
        reason = "stagnation"
    if reason is None and d1 * d2 < 0:
        reason = "oscillation: successive differences change sign"
    ratio = None
    remainder = None
    if reason is None and d1 != 0.0:
        ratio = d2 / d1
        if not 0.0 <= ratio < 1.0:
            reason = f"differences do not contract (ratio {ratio:.3g})"
        else:
            remainder = abs(d2) * ratio / (1.0 - ratio) if ratio > 0 else 0.0
    if reason is None and abs(d2) > tolerance:
        reason = f"last difference {abs(d2):.4g} {unit} exceeds the tolerance"
    if reason is None and remainder is not None and remainder > tolerance:
        reason = f"extrapolated remainder {remainder:.4g} {unit} exceeds the tolerance"
    observed = {"levels": data, "differences": diffs, "ratio": ratio, "remainder": remainder}
    if reason is not None:
        observed["reason"] = reason
        return finding(category, "unresolved", test=f"{kind} refinement sequence",
                       criterion=crit, observed=observed, unit=unit,
                       implication="no demonstrated trend; report the data, not a bound")
    return finding(category, "passed", test=f"{kind} refinement sequence", criterion=crit,
                   observed=observed, unit=unit)


# ------------------------------------------------------------- requirement table
def requirement_row(
    requirement: dict[str, Any],
    verdict: dict[str, Any] | None,
    *,
    uncertainty: float | None = None,
    stale: bool = False,
) -> dict[str, Any]:
    """One A26 row from a stored criterion verdict and an optional uncertainty half-width."""
    row = {
        "requirement": requirement.get("name"),
        "quantity": requirement.get("request"),
        "operator": requirement.get("operator"),
        "limit": requirement.get("limit"),
        "unit": requirement.get("unit"),
        "status": "pending",
        "observed": None,
        "margin": None,
        "uncertainty": uncertainty,
        "evidence": None,
        "nominal": None,
        "note": "",
    }
    if verdict is None:
        row["note"] = "no stored evidence yet"
        return row
    row["evidence"] = (verdict.get("evidence") or {}).get("run_id")
    row["observed"] = verdict.get("observed")
    row["margin"] = verdict.get("margin")
    status = verdict.get("status")
    row["nominal"] = status
    if status in ("passed", "failed") and uncertainty is not None and row["margin"] is not None:
        if abs(float(row["margin"])) <= float(uncertainty):
            row["status"] = "margin_unresolved"
            row["note"] = (f"nominal {status}; the uncertainty interval (±{uncertainty:g}) "
                           "straddles the limit")
        else:
            row["status"] = status
    else:
        row["status"] = status or "pending"
        if verdict.get("reason"):
            row["note"] = verdict["reason"]
    if stale:
        row["note"] = (row["note"] + "; " if row["note"] else "") + "evidence is historical"
        row["stale"] = True
    return row


def overall_recommendation(
    rows: Sequence[dict[str, Any]],
    findings: Sequence[dict[str, Any]] = (),
    *,
    stale: bool = False,
    open_issues: Sequence[str] = (),
) -> dict[str, Any]:
    """Apply the §4.5 decision-precedence rules to a requirement table and findings."""
    blockers: list[str] = []
    violated = [r["requirement"] for r in rows if r["status"] == "failed"]
    unresolved = [r["requirement"] for r in rows
                  if r["status"] in ("margin_unresolved", "indeterminate", "unavailable",
                                     "pending")]
    for f in findings:
        if f["status"] == "failed":
            blockers.append(f"{f['category']}: {f['test']} failed")
        elif f["status"] in ("unresolved", "unavailable") and f["category"] in (
            "model_validity", "solver_convergence", "conservation"
        ):
            blockers.append(f"{f['category']}: {f['test']} {f['status']}")
    if stale:
        blockers.append("the evidence is stale for the current model")
    blockers += list(open_issues)
    if violated:
        status = "criterion_exceeded"
    elif blockers:
        status = "insufficient_evidence"
    elif unresolved:
        status = "insufficient_evidence" if any(
            r["status"] != "margin_unresolved" for r in rows
            if r["requirement"] in unresolved) else "nominal_only"
    elif rows:
        status = "supported_within_evaluated_domain"
    else:
        status = "insufficient_evidence"
    return {
        "status": status,
        "violated": violated,
        "unresolved": unresolved,
        "blockers": blockers,
        "unqualified": status == "supported_within_evaluated_domain",
        "note": "a bounded recommendation; engineering acceptance is reserved for the analyst",
    }


def independence_issues(rows: Sequence[dict[str, Any]]) -> list[str]:
    """Flag evidence used both as calibration data and as purported validation (A26)."""
    calibration = {r["evidence_id"] for r in rows if r.get("role") == "calibration"}
    return [
        f"{r['evidence_id']} was used for calibration and cannot also validate "
        f"{r.get('requirement', 'the model')}"
        for r in rows
        if r.get("role") == "validation" and r.get("evidence_id") in calibration
    ]


def is_finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and math.isfinite(value)
