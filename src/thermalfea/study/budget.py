"""Deterministic computational budget estimation (A27, owner decision after set 3).

Estimates the solves an investigation needs to reach its stated precision, including every
scenario and the verification activities, then recommends an authorization with contingency
and states any limitation of the current study limits. It never changes a limit: granting is
an analyst action (:mod:`thermalfea.study.analyst`).

Threshold search (M3, :mod:`.threshold`): the initial samples are both ends, the distinct
included values and the interior points. Each sign change then needs
``ceil(log2(widest initial gap / target_width))`` bisections in the worst case, because a
crossing may lie in the widest gap. Unknown crossing counts default to one per scenario (the
monotone case M3 assumes). A non-monotone response needs more and is reported by the search
itself.
"""

from __future__ import annotations

import math
from typing import Any

from ..core.errors import ModelError

DEFAULT_CONTINGENCY = 0.25
DEFAULT_RETRIES = 2


def search_solves(*, lo: float, hi: float, target_width: float, include: list[float] | None = None,
                  interior: int = 2, crossings: int = 1) -> dict[str, Any]:
    """Solves one threshold search needs (initial samples plus worst-case bisections)."""
    if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
        raise ModelError("the search interval needs lo < hi")
    if not (math.isfinite(target_width) and target_width > 0):
        raise ModelError("the target bracket width must be positive")
    if interior < 0 or crossings < 0:
        raise ModelError("interior and crossings must be nonnegative")
    pts = [lo, hi, *[x for x in (include or []) if lo < x < hi]]
    pts += [lo + (hi - lo) * (k + 1) / (interior + 1) for k in range(interior)]
    uniq: list[float] = []
    for x in sorted(pts):
        if not uniq or not math.isclose(x, uniq[-1], rel_tol=1e-12, abs_tol=1e-15):
            uniq.append(x)
    widest = max(b - a for a, b in zip(uniq, uniq[1:], strict=False))
    bisections = max(0, math.ceil(math.log2(widest / target_width))) if widest > target_width \
        else 0
    return {"initial_samples": len(uniq), "widest_initial_gap": widest,
            "bisections_per_crossing": bisections, "crossings": crossings,
            "solves": len(uniq) + crossings * bisections,
            "basis": f"{len(uniq)} initial samples + {crossings} x ceil(log2({widest:.6g} / "
                     f"{target_width:.6g})) = {bisections} bisections"}


def estimate(plan: dict[str, Any], *, per_solve_s: float | None,
             state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Recommended authorization for a whole investigation.

    ``plan``: ``{"searches": [{"scenario", "lo", "hi", "target_width", "include",
    "interior", "crossings"}], "single_runs": n, "refinements": [{"levels": k}],
    "contingency": 0.25, "retries": 2}``.
    """
    items = []
    for s in plan.get("searches", []) or []:
        est = search_solves(lo=float(s["lo"]), hi=float(s["hi"]),
                            target_width=float(s["target_width"]),
                            include=[float(v) for v in s.get("include", []) or []],
                            interior=int(s.get("interior", 2)),
                            crossings=int(s.get("crossings", 1)))
        items.append({"item": f"threshold search: {s.get('scenario', 'scenario')}", **est})
    runs = int(plan.get("single_runs", 0) or 0)
    if runs:
        items.append({"item": "single runs (baseline, references, verification)",
                      "solves": runs, "basis": f"{runs} runs"})
    for r in plan.get("refinements", []) or []:
        k = int(r["levels"])
        if k < 3:
            raise ModelError("a refinement study needs at least three levels (M2)")
        items.append({"item": f"refinement study ({r.get('kind', 'spatial')})", "solves": k,
                      "refinement_levels": k - 1, "basis": f"{k} levels"})
    base = sum(i["solves"] for i in items)
    frac = float(plan.get("contingency", DEFAULT_CONTINGENCY))
    retries = int(plan.get("retries", DEFAULT_RETRIES))
    recommended = math.ceil(base * (1.0 + frac)) + retries
    refinements = sum(i.get("refinement_levels", 0) for i in items)
    out: dict[str, Any] = {
        "items": items, "estimated_solves": base,
        "contingency": {"fraction": frac, "retries": retries},
        "recommended_solves": recommended,
        "recommended_refinements": refinements,
        "per_solve_s": per_solve_s,
        "time_basis": "mean of completed runs in this study" if per_solve_s is not None
        else "unknown: no completed run yet (an estimate, not a guarantee)",
        "estimated_wall_time_s": None if per_solve_s is None else recommended * per_solve_s,
        "limitations": [],
    }
    if state is not None:
        rem = state["remaining"]
        if rem["solve_attempts"] < recommended:
            out["limitations"].append(
                f"the study has {rem['solve_attempts']:g} solve attempts left; the recommended "
                f"authorization needs {recommended} (an analyst can raise the limit)")
        if refinements and rem["refinements"] < refinements:
            out["limitations"].append(
                f"{rem['refinements']:g} refinement levels left; {refinements} needed")
        if out["estimated_wall_time_s"] is not None and \
                rem["wall_time_s"] < out["estimated_wall_time_s"]:
            out["limitations"].append(
                f"{rem['wall_time_s']:.0f} s of solver time left; about "
                f"{out['estimated_wall_time_s']:.0f} s estimated")
    return out
