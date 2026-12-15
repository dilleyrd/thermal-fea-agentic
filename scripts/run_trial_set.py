"""Run live trials sequentially under the cumulative spending cap.

Usage: python scripts/run_trial_set.py OUT_DIR LEDGER.json SPEC.json [SPEC.json ...]

Before each trial the cumulative spend in LEDGER plus a reserve (USD 3.00, above the costliest
trial observed) must stay within the cap; otherwise the remaining trials are not started and
are reported as not run. Each trial's cost (estimated or client-reported) is appended. For
sealed (blind) specs only the id and cost are printed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

RESERVE = 3.0


def spent(ledger: dict) -> float:
    return round(sum(e["usd"] for e in ledger["entries"]), 4)


def main() -> int:
    out, ledger_path = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for spec in sys.argv[3:]:
        ledger = json.loads(ledger_path.read_text("utf-8"))
        tid = json.loads(Path(spec).read_text("utf-8"))["id"]
        if spent(ledger) + RESERVE > ledger["cap_usd"]:
            print(json.dumps({"id": tid, "status": "not_run", "reason": "spending cap",
                              "spent": spent(ledger)}), flush=True)
            continue
        proc = subprocess.run([sys.executable, str(Path(__file__).with_name("live_trials.py")),
                               spec, str(out)], capture_output=True, text=True,
                              encoding="utf-8")
        rec_path = out / tid / "trial.json"
        cost = 0.0
        if rec_path.is_file():
            rec = json.loads(rec_path.read_text("utf-8"))
            cost = float(rec.get("cost_usd_est") or rec.get("cost_usd_reported_by_client") or 0)
        ledger["entries"].append({"what": f"trial {tid}", "usd": round(cost, 4)})
        ledger_path.write_text(json.dumps(ledger, indent=1), "utf-8")
        line = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "{}"
        sealed = "blind" in str(spec)
        print(json.dumps({"id": tid, "cost": round(cost, 4), "spent": spent(ledger)})
              if sealed else line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
