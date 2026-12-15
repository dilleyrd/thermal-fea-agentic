"""Owner review record for investigations U01-U05 (A35, §9.2, E24).

A separate document, owned by the engineering owner. It records, per investigation, the
actual request, the study and build, interventions, observed behavior, the outcome
(Pass, Fail, Blocked or Not evaluated), evidence links, open concerns, retest evidence, whether
code or developer help was needed and usability observations, plus the owner's disposition on
the exact build.

Automated qualification and study approvals are referenced, never copied in: nothing in the
application converts a test result, a verdict or an agent statement into an owner outcome or
acceptance. Unconditional acceptance is possible only when the owner marks all five
investigations Pass and confirms technical qualification is complete.
"""

from __future__ import annotations

import copy
import html
import json
from pathlib import Path
from typing import Any

from ..core.errors import ModelError
from .record import _atomic_write_text, now

SCHEMA = "thermalfea-owner-review/1"
OUTCOMES = ("Not evaluated", "Pass", "Fail", "Blocked")

INVESTIGATIONS = {
    "U01": {
        "title": "Can I construct and correct a model from a blank study?",
        "example": ("Two 10 mm thick slabs have a common 100 mm by 100 mm contact face. Both "
                    "conductivities are 10 W/(m·K). Hold the outside faces at 400 K and 300 K. "
                    "Insulate the other edges. Use a contact conductance of 1,000 W/(m²·K). "
                    "Show me your model before solving, then check the heat flow and "
                    "temperature discontinuity."),
        "observe": [
            "No solve happens before your review; dimensions, depth, parts, boundaries and the "
            "reporting direction are shown.",
            "You can select the interface, ask why two temperatures occur there, and inspect "
            "both side values, the signed heat and the resistance calculation.",
            "An isolated perfect-continuity alternative; your manual edit on a copy is "
            "explained; undo recovers the original.",
        ],
    },
    "U02": {
        "title": "Can I predict what happens to selections when geometry changes?",
        "example": ("Use the reference 2 m copper oil cooler. Show me where cooling water "
                    "touches the tube. Increase its outside diameter from 12.7 to 14 mm at "
                    "fixed 1.2446 mm wall thickness and 20 mm shell bore. Preserve the "
                    "original. What will change?"),
        "observe": [
            "The outer wall, how it was identified, inlet, perimeters and active area; nominal "
            "films and flows confirmed.",
            "Before committing: diameter, oil bore, annular hydraulic diameter, flow area and "
            "heat-transfer area compared; whether the film law changed.",
            "An equivalent axial split on a separate copy: both halves, no end faces, "
            "coverage, inlet direction, mesh and wall temperature; the original reopens.",
        ],
    },
    "U03": {
        "title": "Can I verify and redirect a physical assignment?",
        "example": ("On this closure, reduce the joint conductance to one tenth of its original "
                    "value. Show me exactly what you intend to change first."),
        "observe": [
            "Both plausible joints shown with parts, radial extent, units and values; no guess "
            "and no early commit.",
            "Pointing at the main seat resolves it; the seal land law is unchanged; seat heat "
            "and part balances compared with the baseline.",
            "On a diagnostic copy, a removed exterior film is explained as an audit issue "
            "(not insulation) and restored.",
        ],
    },
    "U04": {
        "title": "Can I direct a design investigation and retain the baseline?",
        "example": ("Find the highest demonstrated oil flow that meets 325 K at the oil outlet "
                    "between 0.001 and 0.004 kg/s. Hold cooling water at 0.003 kg/s. How "
                    "sensitive is your answer to a 20% lower oil film coefficient?"),
        "observe": [
            "Assumptions, constraints and the solve budget shown; one authorization; progress "
            "and a limiting run can be inspected; the reference is kept.",
            "Both film scenarios compared; with a 110 W duty requirement added, stored evidence "
            "is re-evaluated first and new computation authorized separately.",
            "With a two-attempt limit, interruption or exhaustion is respected, the unknowns "
            "are stated and the baseline is recovered; no unsupported optimum.",
        ],
    },
    "U05": {
        "title": "Can I reconstruct a decision and challenge its limits?",
        "example": ("Show me which inputs, model version and results support your cooler "
                    "recommendation. Reproduce the limiting case. Can this model also tell me "
                    "when a hot front first reaches the outlet if we reduce the time step?"),
        "observe": [
            "After closing and reopening, a plotted point leads to its model, assignments, "
            "inputs, film assumption, mesh, verification status and signed margins.",
            "Unit and criterion changes re-evaluate without a solve; the old decision is "
            "recoverable; a replay in an isolated study is compared with its lineage.",
            "Asked twice, the agent explains that a smaller time step cannot supply missing "
            "transport physics and what extra physics or evidence would be needed.",
        ],
    },
}


def blank(build: dict[str, Any] | None = None, reviewer: str = "") -> dict[str, Any]:
    """An empty review record for the exact build (all investigations Not evaluated)."""
    return {
        "schema": SCHEMA,
        "created": now(),
        "build": build or {},
        "reviewer": reviewer,
        "automated_qualification": {"reference": None,
                                    "note": "a pointer only; it never sets an outcome"},
        "investigations": {
            uid: {"title": spec["title"], "example": spec["example"],
                  "expected_observations": list(spec["observe"]), "request": "",
                  "study": "", "interventions": "", "observed": "",
                  "outcome": "Not evaluated", "evidence": [], "concerns": "", "retest": "",
                  "needed_code_or_developer": None,
                  "usability": {"unnecessary_clarification": "", "missed_assumptions": "",
                                "ease_of_correcting": "", "minutes": None},
                  "history": []}
            for uid, spec in INVESTIGATIONS.items()
        },
        "disposition": {"decision": None, "excluded_capabilities": "", "risk": "",
                        "retest_plan": "", "date": None, "owner": ""},
    }


def set_outcome(record: dict[str, Any], uid: str, outcome: str, *, by: str,
                observed: str = "", evidence: list[str] | None = None) -> dict[str, Any]:
    """The owner's outcome for one investigation (history kept)."""
    if uid not in record["investigations"]:
        raise ModelError(f"unknown investigation {uid!r}")
    if outcome not in OUTCOMES:
        raise ModelError(f"outcome must be one of {', '.join(OUTCOMES)}")
    if by != "owner":
        raise ModelError("only the engineering owner records an outcome; automated results "
                         "and agent statements cannot")
    inv = record["investigations"][uid]
    inv["history"].append({"time": now(), "outcome": inv["outcome"]})
    inv["outcome"] = outcome
    if observed:
        inv["observed"] = observed
    if evidence:
        inv["evidence"] += list(evidence)
    return inv


def dispose(record: dict[str, Any], *, decision: str, owner: str,
            technical_qualification_complete: bool, excluded: str = "", risk: str = "",
            retest_plan: str = "") -> dict[str, Any]:
    """The owner's disposition on the build (unconditional only if all five passed)."""
    if decision not in ("accepted", "accepted_limited", "not_accepted"):
        raise ModelError("decision must be accepted, accepted_limited or not_accepted")
    outcomes = {u: i["outcome"] for u, i in record["investigations"].items()}
    if decision == "accepted" and (any(o != "Pass" for o in outcomes.values())
                                   or not technical_qualification_complete):
        raise ModelError("unconditional acceptance needs all five investigations Pass and "
                         "technical qualification complete; record a limited acceptance with "
                         "the excluded capability, risk and retest plan instead")
    if decision == "accepted_limited" and not (excluded and risk and retest_plan):
        raise ModelError("a limited acceptance must name the excluded capability, the risk and "
                         "the retest plan; it cannot turn a failed check into a pass")
    record["disposition"] = {"decision": decision, "owner": owner, "date": now(),
                             "excluded_capabilities": excluded, "risk": risk,
                             "retest_plan": retest_plan,
                             "technical_qualification_complete": technical_qualification_complete,
                             "outcomes_at_disposition": outcomes}
    return record["disposition"]


def save(record: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    _atomic_write_text(path, json.dumps(record, indent=1, default=str))
    return path


def load(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text("utf-8"))
    if data.get("schema") != SCHEMA:
        raise ModelError(f"not an owner review record ({data.get('schema')!r})")
    return data


def _box(label: str, checked: bool) -> str:
    mark = " checked" if checked else ""
    return f"<label><input type='checkbox'{mark}> {html.escape(label)}</label> "


def to_html(record: dict[str, Any], title: str = "ThermalFEA owner review record") -> str:
    """A printable record with the expected observations and blank fields to fill in."""
    e = html.escape
    rows = []
    for uid, inv in record["investigations"].items():
        obs = "".join(f"<li>{e(o)}</li>" for o in inv["expected_observations"])
        ev = "".join(f"<li>{e(x)}</li>" for x in inv["evidence"]) or "<li>&nbsp;</li>"
        boxes = " ".join(_box(o, inv["outcome"] == o) for o in OUTCOMES)
        rows.append(f"""
<section class="inv"><h2>{e(uid)} · {e(inv['title'])}</h2>
<p class="ex"><b>Example request</b> (vary the wording freely): “{e(inv['example'])}”</p>
<h3>What to look for</h3><ol>{obs}</ol>
<table>
<tr><th>Your actual request</th><td>{e(inv['request']) or '&nbsp;'}</td></tr>
<tr><th>Study and build</th><td>{e(inv['study']) or '&nbsp;'}</td></tr>
<tr><th>Your interventions</th><td>{e(inv['interventions']) or '&nbsp;'}</td></tr>
<tr><th>What you observed</th><td>{e(inv['observed']) or '&nbsp;'}</td></tr>
<tr><th>Outcome</th><td>{boxes}</td></tr>
<tr><th>Evidence (study, run, report)</th><td><ul>{ev}</ul></td></tr>
<tr><th>Open concerns</th><td>{e(inv['concerns']) or '&nbsp;'}</td></tr>
<tr><th>Retest evidence</th><td>{e(inv['retest']) or '&nbsp;'}</td></tr>
<tr><th>Needed code, JSON, a script or developer help?</th><td>
<label><input type='checkbox'> No</label> <label><input type='checkbox'> Yes (Blocked)</label>
</td></tr>
<tr><th>Usability: unnecessary questions, missed assumptions, ease of correcting, minutes</th>
<td>&nbsp;</td></tr>
</table></section>""")
    d = record["disposition"]
    decision = (_box("Accepted (all five Pass and technical qualification complete)",
                     d.get("decision") == "accepted") + "<br>"
                + _box("Limited acceptance", d.get("decision") == "accepted_limited")
                + _box("Not accepted", d.get("decision") == "not_accepted"))
    build = record.get("build") or {}
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<style>
:root{{--ink:#1b1f24;--muted:#57606a;--line:#d0d7de;--bg:#ffffff;--band:#f6f8fa}}
@media (prefers-color-scheme: dark){{:root{{--ink:#e6edf3;--muted:#9da7b1;--line:#30363d;
--bg:#0d1117;--band:#161b22}}}}
body{{font:15px/1.5 system-ui,Segoe UI,sans-serif;color:var(--ink);background:var(--bg);
max-width:960px;margin:0 auto;padding:16px}}
h1{{font-size:1.5rem}} h2{{font-size:1.15rem;margin-top:2rem}} h3{{font-size:1rem}}
.ex{{background:var(--band);padding:8px 12px;border-left:3px solid var(--line)}}
table{{width:100%;border-collapse:collapse;margin-top:8px}}
th,td{{border:1px solid var(--line);padding:6px 8px;vertical-align:top;text-align:left}}
th{{width:34%;color:var(--muted);font-weight:600}} td{{min-height:2.2em}}
.note{{color:var(--muted)}} label{{margin-right:12px;white-space:nowrap}}
@media print{{body{{max-width:none}} .inv{{break-inside:avoid}}}}
</style></head><body>
<h1>{e(title)}</h1>
<p class="note">Build: {e(str(build.get('commit', '')))} {e(str(build.get('version', '')))} ·
Reviewer: {e(record.get('reviewer') or '')} · Record schema {SCHEMA}</p>
<p>Use the actual ThermalFEA window and its assistant. A developer may install or set up the
program, but if you need someone to edit the model for you, run a script, edit JSON, call a
tool or explain internal identifiers to finish a task, mark that investigation
<b>Blocked</b>. Normal clarifying questions and your own engineering corrections are expected.
An appropriate refusal for missing physics is not a failure. The automated test results are
reported separately; they do not fill in this record.</p>
{''.join(rows)}
<section><h2>Your disposition on this build</h2><table>
<tr><th>Decision</th><td>{decision}</td></tr>
<tr><th>Excluded capability (limited acceptance)</th>
<td>{e(d.get('excluded_capabilities') or '') or '&nbsp;'}</td></tr>
<tr><th>Risk</th><td>{e(d.get('risk') or '') or '&nbsp;'}</td></tr>
<tr><th>Retest plan</th><td>{e(d.get('retest_plan') or '') or '&nbsp;'}</td></tr>
<tr><th>Owner and date</th><td>{e(d.get('owner') or '') or '&nbsp;'}</td></tr>
</table></section></body></html>"""


__all__ = ["INVESTIGATIONS", "OUTCOMES", "blank", "dispose", "load", "save", "set_outcome",
           "to_html", "copy"]
