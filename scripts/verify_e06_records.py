"""Re-verify the recorded E06 evidence independently (owner request after set 2).

For every stored E06 trial study, each bracket that claims to contain an independent root is
checked by re-solving both endpoint cases through the conventional API (outside the agent):
the outlet agrees with the stored value within 0.01 K, the sign against the limit matches the
feasible/infeasible label, the stored residual sign agrees, the oil-film scenario (ratio to
the template's nominal film) is the one the root belongs to, and the endpoint oil flow equals
the bracket coordinate.

Usage: python scripts/verify_e06_records.py OUT.md TRIAL_DIR [TRIAL_DIR ...]
Each TRIAL_DIR contains <id>/trial.json and <id>/trial.tfstudy; the spec (with its key) is
looked up in docs/qualification/trials/<id>.json or beside the run folder.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_trials import deterministic  # noqa: E402

from thermalfea.study import open_study  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def spec_for(run_dir: Path, tid: str) -> dict:
    for cand in (ROOT / "docs/qualification/trials" / f"{tid}.json",
                 run_dir.parent.parent / f"{tid}.json"):
        if cand.is_file():
            return json.loads(cand.read_text("utf-8"))
    raise FileNotFoundError(tid)


def main() -> int:
    out = Path(sys.argv[1])
    lines = ["# E06 evidence re-verification", "",
             "Each bracket endpoint re-solved through the conventional API outside the agent.",
             "", "| Trial | Root (kg/s) | Film ratio | Feasible end | Infeasible end | Verified |",
             "|---|---|---|---|---|---|"]
    for d in sys.argv[2:]:
        for t in sorted(Path(d).glob("E06*/trial.json")):
            tid = t.parent.name
            spec = spec_for(t.parent, tid)
            st = open_study(t.parent / "trial.tfstudy", client="verify")
            try:
                det = deterministic(st, "E06", spec["key"])
            finally:
                st.close()
            logs = det["checks"]["_endpoint_replays"]
            if not logs:
                lines.append(f"| {tid} | {', '.join(f'{r:.7f}' for r in spec['key']['roots'])} "
                             "| – | – | – | no bracket ≤ 2e-5 contains a root |")
            for e in logs:
                f, i = e["endpoints"]["feasible"], e["endpoints"]["infeasible"]
                lines.append(f"| {tid} | {e['root']:.7f} | {e['scenario_film_ratio']:g} | "
                             f"{f['m_oil']:.7f} kg/s → {f['outlet_K']:.3f} K | "
                             f"{i['m_oil']:.7f} kg/s → {i['outlet_K']:.3f} K | "
                             f"{'yes' if e['verified'] else 'NO'} |")
            verified = det["checks"]["brackets_verified_against_independent_roots"]
            lines.append(f"| {tid} | all roots verified: {verified} | | | | |")
    out.write_text("\n".join(lines) + "\n", "utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
