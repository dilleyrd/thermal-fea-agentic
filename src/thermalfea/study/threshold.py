"""Adaptive threshold search over one parameter (M3, A14, A27, E06).

Given a requirement such as "oil outlet <= 325 K", the search evaluates the interval ends,
the baseline and interior samples, then refines every sign change of the limit residual by
bisection on *solved* points only, within the solve budget.

Rules (M3):

* residual = observed - limit for ``<=``/``<`` and limit - observed for ``>=``/``>``; a sample
  is feasible when the residual is <= 0 (``<``/``>`` require < 0);
* a failed, cancelled or timed-out sample is kept and splits the domain: no bracket or
  interpolation crosses it;
* a crossing is resolved when its bracket width is <= the target width; otherwise it is
  reported with its current bracket as unresolved;
* the result names the largest demonstrated feasible point and its adjacent infeasible point
  per crossing, all feasible intervals, the sampled coverage, whether the sampled residual is
  monotone, and any residual within the numerical uncertainty of the limit (qualified);
* if every sample passes or fails, the observed domain and the unresolved bounds are reported.
  There is never an extrapolated threshold.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

Evaluate = Callable[[float, str], dict[str, Any]]


def residual(observed: float, operator: str, limit: float) -> float:
    if operator in ("<=", "<"):
        return observed - limit
    if operator in (">=", ">"):
        return limit - observed
    raise ValueError(f"threshold search needs an inequality, not {operator!r}")


def feasible(res: float, operator: str) -> bool:
    return res < 0 if operator in ("<", ">") else res <= 0


def search(
    evaluate: Evaluate,
    *,
    lo: float,
    hi: float,
    include: list[float],
    operator: str,
    limit: float,
    target_width: float,
    max_attempts: int,
    interior: int = 2,
    uncertainty: float = 0.0,
    should_stop: Callable[[], bool] = lambda: False,
) -> dict[str, Any]:
    """Run the search. ``evaluate(x, purpose)`` solves one case and returns
    ``{"ok": bool, "observed": float, "run_id": str, "error": str}``."""
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
        raise ValueError("the search interval must have lo < hi")
    samples: dict[float, dict[str, Any]] = {}
    attempts = 0
    stop_reason = None

    def run(x: float, purpose: str) -> bool:
        nonlocal attempts, stop_reason
        if attempts >= max_attempts:
            stop_reason = stop_reason or "attempt budget exhausted"
            return False
        if should_stop():
            stop_reason = stop_reason or "stopped by the analyst"
            return False
        out = evaluate(x, purpose)
        if out.get("stop_search"):
            stop_reason = stop_reason or out.get("error") or "stopped by authorization"
            return False
        attempts += 1
        entry = {"x": x, "purpose": purpose, "ok": bool(out.get("ok")),
                 "run_id": out.get("run_id"), "error": out.get("error")}
        if entry["ok"]:
            entry["observed"] = float(out["observed"])
            entry["residual"] = residual(entry["observed"], operator, limit)
            entry["feasible"] = feasible(entry["residual"], operator)
            entry["within_uncertainty"] = abs(entry["residual"]) <= uncertainty
        samples[x] = entry
        return True

    initial = [lo, hi, *[x for x in include if lo < x < hi]]
    initial += [lo + (hi - lo) * (k + 1) / (interior + 1) for k in range(interior)]
    seen: list[float] = []
    for x in initial:
        if not any(math.isclose(x, s, rel_tol=1e-12, abs_tol=1e-15) for s in seen):
            seen.append(x)
    for x in seen:
        if not run(x, "initial sample"):
            break

    def ordered() -> list[dict[str, Any]]:
        return [samples[x] for x in sorted(samples)]

    def crossings() -> list[tuple[dict[str, Any], dict[str, Any]]]:
        pts = ordered()
        out = []
        for a, b in zip(pts, pts[1:], strict=False):
            if a["ok"] and b["ok"] and a["feasible"] != b["feasible"]:
                out.append((a, b))
        return out

    # refine every crossing until all brackets are narrow enough or the budget is spent
    while True:
        open_brackets = [(a, b) for a, b in crossings() if b["x"] - a["x"] > target_width]
        if not open_brackets:
            break
        widest = max(open_brackets, key=lambda ab: ab[1]["x"] - ab[0]["x"])
        mid = 0.5 * (widest[0]["x"] + widest[1]["x"])
        if not run(mid, "bisection"):
            break

    pts = ordered()
    ok_pts = [p for p in pts if p["ok"]]
    failed = [p for p in pts if not p["ok"]]
    brackets = []
    for a, b in crossings():
        fea, inf = (a, b) if a["feasible"] else (b, a)
        width = b["x"] - a["x"]
        brackets.append({
            "feasible": {k: fea.get(k) for k in ("x", "observed", "residual", "run_id")},
            "infeasible": {k: inf.get(k) for k in ("x", "observed", "residual", "run_id")},
            "width": width,
            "resolved": width <= target_width * (1 + 1e-9),
            "direction": "feasible below" if fea["x"] < inf["x"] else "feasible above",
            "qualified": bool(fea.get("within_uncertainty") or inf.get("within_uncertainty")),
        })
    # feasible intervals between failures (never across a failed sample)
    intervals: list[list[float]] = []
    current: list[float] | None = None
    for p in pts:
        if p["ok"] and p["feasible"]:
            current = [p["x"], p["x"]] if current is None else [current[0], p["x"]]
        else:
            if current is not None:
                intervals.append(current)
            current = None
    if current is not None:
        intervals.append(current)
    signs = [p["residual"] for p in ok_pts]
    diffs = [b - a for a, b in zip(signs, signs[1:], strict=False)]
    monotone = all(d >= 0 for d in diffs) or all(d <= 0 for d in diffs)
    if not ok_pts:
        status = "no_evidence"
    elif not brackets and all(p["feasible"] for p in ok_pts):
        status = "all_feasible"
    elif not brackets and not any(p["feasible"] for p in ok_pts):
        status = "all_infeasible"
    elif brackets and all(b["resolved"] for b in brackets):
        status = "bracketed"
    else:
        status = "partial"
    best = max((p for p in ok_pts if p["feasible"]), key=lambda p: p["x"], default=None)
    notes = []
    if status == "all_feasible":
        notes.append(f"every sample meets the limit; no threshold inside [{lo:g}, {hi:g}] "
                     "is demonstrated (the bound lies beyond the sampled domain or does not "
                     "exist)")
    if status == "all_infeasible":
        notes.append("no sample meets the limit in the sampled domain")
    if failed:
        notes.append(f"{len(failed)} sample(s) failed; no bracket is drawn across them")
    if not monotone:
        notes.append("the sampled response is not monotone; several feasible intervals may "
                     "exist and sparse sampling cannot exclude others")
    if len(intervals) > 1:
        notes.append("several separate feasible intervals were found")
    if any(b["qualified"] for b in brackets):
        notes.append("a bracket endpoint is within the numerical uncertainty of the limit; "
                     "qualify the threshold")
    if stop_reason and status in ("partial", "no_evidence"):
        notes.append(f"search stopped early: {stop_reason}")
    return {
        "status": status,
        "operator": operator,
        "limit": limit,
        "attempts": attempts,
        "max_attempts": max_attempts,
        "stop_reason": stop_reason,
        "samples": pts,
        "brackets": brackets,
        "feasible_intervals": intervals,
        "largest_feasible": None if best is None else {k: best.get(k) for k in (
            "x", "observed", "residual", "run_id")},
        "coverage": [lo, hi],
        "monotone_in_samples": monotone,
        "notes": notes,
        "no_global_optimum_claimed": True,
    }
