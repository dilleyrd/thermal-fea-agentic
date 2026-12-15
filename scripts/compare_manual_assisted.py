"""§10 comparison: the same cooler threshold task done manually (conventional API, scripted by
the coding team) and with assistance (the recorded E06 live trials).

Usage: ``python scripts/compare_manual_assisted.py TRIALS_DIR OUT.json``

Manual workflow: instantiate the packaged cooler, then for each film scenario bisect the oil
flow on solved cases until the bracket is <= 2e-5 kg/s, each case through ``thermalfea.api``.
It records solves, elapsed time and the brackets. Assisted figures (solves, elapsed, analyst
interventions, corrections) come from ``TRIALS_DIR/E06-*/trial.json``. No productivity
conclusion is drawn: the numbers describe these runs only.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from thermalfea import api
from thermalfea.study.templates import instantiate

LIMIT = 325.0


def outlet(model, m_oil: float, film_factor: float, folder: Path, n: int) -> float:
    case, _ = api.materialize_configuration(model, None, overrides={"m_oil": m_oil})
    oil = next(s for s in case.streams if s.name == "Oil")
    oil.h_override = type(oil.h_override)(float(oil.h_override.value) * film_factor)
    built = api.build(case)
    res = api.solve(case, api.mesh(case, built), built=built, path=folder / f"m{n}.h5")
    return float(api.measure(res, {"quantity": "outlet_temperature", "source": "Oil"},
                             run_id=res.run_id)["value_si"])


def manual(film_factor: float, folder: Path) -> dict:
    model, _ = instantiate("oil_cooler", {})
    t0 = time.perf_counter()
    lo, hi, n = 0.001, 0.004, 0
    f_lo = outlet(model, lo, film_factor, folder, n)
    n += 1
    f_hi = outlet(model, hi, film_factor, folder, n)
    n += 1
    assert f_lo <= LIMIT < f_hi, "no crossing in the interval"
    while hi - lo > 2e-5:
        mid = 0.5 * (lo + hi)
        f = outlet(model, mid, film_factor, folder, n)
        n += 1
        lo, hi = (mid, hi) if f <= LIMIT else (lo, mid)
    return {"film_factor": film_factor, "bracket_kg_s": [lo, hi], "solves": n,
            "elapsed_s": round(time.perf_counter() - t0, 1)}


def main() -> int:
    trials = Path(sys.argv[1])
    with tempfile.TemporaryDirectory() as tmp:
        man = [manual(1.0, Path(tmp)), manual(0.8, Path(tmp))]
    assisted = []
    for f in sorted(trials.glob("E06-*/trial.json")):
        d = json.loads(f.read_text("utf-8"))
        assisted.append({k: d.get(k) for k in ("id", "path", "status", "solves", "elapsed_s",
                                               "interventions", "cost_usd_est",
                                               "cost_usd_reported_by_client")})
    out = {"manual_scripted": man, "assisted_live": assisted,
           "note": ("manual = coding-team script through the conventional API (no analyst "
                    "time measured); assisted = live E06 trials with the simulated analyst. "
                    "Not a productivity claim.")}
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1), "utf-8")
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
