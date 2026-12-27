"""Temperature limits and named design cases of a study (3G).

Both are study inputs of the engineer and stay in ``plan.json`` beside the model: a limit or the
name of a case changes no model, makes no revision and gives no permission.

* ``limits`` is one versioned set: for each named part the highest temperature allowed, its unit
  and where it comes from. Changing it makes the next version.
* ``cases`` links a name (for example "Degraded") to one verified run, and to the case it is to be
  compared with.

ThermalFEA decides with the native :func:`~thermalfea.post.measurements.evaluate_criteria` on the
stored results. The page always shows a verdict under the limits in force now. Each verdict is
also written to the history of the plan with the version it used, and stays there unchanged when
the limits change: the rule of :func:`~thermalfea.post.measurements.record_verdict`.

This module works on plain dictionaries and open results. The study service holds the locks and
reads the runs (:mod:`thermalfea.study.workbench_cases`).
"""

from __future__ import annotations

import copy
import math
from typing import Any

from ..core.errors import ModelError
from ..core.units import UnitSettings, to_si, unit_label, units_of
from ..model.model import Model
from ..post.measurements import evaluate_criteria
from ..post.results import Results
from . import native_results as nres
from . import native_words as words
from .investigation import PlanError, _note
from .record import new_id, now
from .revision_label import rev_name

SCHEMA = "thermalfea-design-cases/1"
MAX_CASES = 24
MAX_NAME = 60
STATES = {"passed": "within the limit", "failed": "above the limit",
          "unavailable": "not available", "indeterminate": "not decided",
          "unevaluated": "no limit set"}


# ------------------------------------------------------------------------------ the limits
def limits_of(plan: dict[str, Any]) -> dict[str, Any]:
    """The limits in force: ``{version, items[{part_id, part, address, limit, unit, basis}]}``."""
    return plan.get("limits") or {"version": 0, "items": []}


def set_limits(plan: dict[str, Any], rows: Any, model: Model, revision: int, *,
               source: str | None = None) -> bool:
    """Replace the set of limits; ``False`` when nothing differs from the version in force."""
    if not isinstance(rows, list):
        raise PlanError("Give the limits as a list of parts.")
    regions = {}
    for r in model.regions:
        if r.part_id:
            regions.setdefault(r.part_id, f"part:{r.uid}")
    parts = {p.uid: p for p in model.parts if p.uid in regions}
    items = []
    for row in rows:
        part = parts.get(str((row or {}).get("part_id") or "")) if isinstance(row, dict) else None
        if part is None:
            raise PlanError("A limit belongs to a part of the saved model. Choose the part again.")
        if any(i["part_id"] == part.uid for i in items):
            raise PlanError(f"{part.name} has two limits. Give one.")
        value, unit = row.get("limit"), row.get("unit")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(
                value):
            raise PlanError(f"{part.name}: the limit must be a number.")
        if unit not in units_of("temperature"):
            raise PlanError(f"{part.name}: choose a temperature unit for the limit.")
        if to_si(float(value), "temperature", UnitSettings(temperature=unit)) <= 0:
            raise PlanError(f"{part.name}: the limit is below absolute zero.")
        basis = str(row.get("basis") or "").strip()
        if not basis or len(basis) > 300:
            raise PlanError(f"{part.name}: say in up to 300 characters where the limit comes "
                            "from.")
        items.append({"part_id": part.uid, "part": part.name, "address": regions[part.uid],
                      "limit": float(value), "unit": unit, "basis": basis})
    old = limits_of(plan)
    if items == old["items"]:
        return False
    plan["limits"] = {"version": old["version"] + 1, "items": items, "by": "engineer",
                      "revision": revision, "time": now()}
    _note(plan, "limits_set", "engineer", revision, limits=copy.deepcopy(plan["limits"]),
          replaces_version=old["version"] or None, source=source)
    return True


def limit_text(item: dict[str, Any]) -> str:
    unit = unit_label("temperature", UnitSettings(temperature=item["unit"]))
    return f"{item['part']}: peak temperature ≤ {item['limit']:g} {unit}"


def judge(res: Results, limits: dict[str, Any]) -> dict[str, Any]:
    """The native verdict of one run against the limits, from the stored results.

    Every limit is a required criterion with the operator ``<=``, so an exact equality passes and
    the native precedence holds: a known failure, then a part without a value, then a pass.
    A transient run is not judged: its last step does not show the highest temperature in time.
    """
    items = limits["items"]
    if items and res.meta["settings"]["kind"] != "steady":
        return {"status": "unavailable", "limits_version": limits["version"], "parts": [
            _verdict(i, {"status": "unavailable", "reason": "the peak over time of a transient "
                         "run is not checked against a limit"}) for i in items]}
    requests = [{"uid": f"peak:{i['part_id']}", "quantity": "max_temperature",
                 "side": i["part_id"], "step": -1, "unit": i["unit"]} for i in items]
    criteria = [{"uid": f"limit:{i['part_id']}", "name": limit_text(i), "operator": "<=",
                 "request": f"peak:{i['part_id']}", "limit": i["limit"], "unit": i["unit"],
                 "version": limits["version"], "basis": i["basis"]} for i in items]
    got = evaluate_criteria(res, requests, criteria)
    return {"status": got["status"], "limits_version": limits["version"],
            "parts": [_verdict(i, c) for i, c in zip(items, got["required"], strict=True)]}


def _verdict(item: dict[str, Any], c: dict[str, Any]) -> dict[str, Any]:
    seen = c.get("evidence") or {}
    return {**{k: item[k] for k in ("part_id", "part", "address", "limit", "unit", "basis")},
            "status": c["status"], "state": STATES[c["status"]],
            "limit_K": c.get("limit_si"), "peak_K": c.get("observed_si"),
            "margin_K": c.get("margin_si"), "location": seen.get("location"),
            "equal_nodes": seen.get("equal_nodes"), "step": seen.get("step"),
            **({"reason": c["reason"]} if c.get("reason") else {})}


def limiting(verdict: dict[str, Any]) -> dict[str, Any]:
    """The part with the smallest margin; undecided while any part has no margin."""
    rows = verdict["parts"]
    missing = [r["part"] for r in rows if r["margin_K"] is None]
    if not rows or missing:
        return {"part": None, "margin_K": None, "reason": "no limit is set" if not rows else
                f"no value for {', '.join(missing)}"}
    low = min(rows, key=lambda r: r["margin_K"])
    ties = [r["part"] for r in rows if r["margin_K"] == low["margin_K"]]
    return {"part": " and ".join(ties), "margin_K": low["margin_K"]}


def record(plan: dict[str, Any], case: dict[str, Any], verdict: dict[str, Any], revision: int
           ) -> None:
    """Append a verdict to the history. The same verdict on the same results is kept once."""
    entry = {"case": {k: case[k] for k in ("id", "name", "run_id", "results_run_id",
                                           "revision")}, **copy.deepcopy(verdict)}
    last = [h["assessment"] for h in plan["history"] if h.get("action") == "assessed"
            and h["assessment"]["case"]["id"] == case["id"]][-1:]
    if last != [entry]:
        _note(plan, "assessed", "application", revision, assessment=entry)


# ------------------------------------------------------------------------------- the cases
def cases_of(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return plan.get("cases") or []


def _case(plan: dict[str, Any], cid: Any) -> dict[str, Any]:
    hit = next((c for c in cases_of(plan) if c["id"] == cid), None)
    if hit is None:
        raise PlanError("That design case is no longer in the plan.")
    return hit


def set_case(plan: dict[str, Any], run: dict[str, Any], *, name: Any, reference: Any,
             revision: int, case_id: Any = None) -> dict[str, Any]:
    """Name a verified run as a design case, or change one. ``run`` is the evidence read now."""
    old = _case(plan, case_id) if case_id else None
    name = str(name or "").strip()
    if not name or len(name) > MAX_NAME or "\n" in name:
        raise PlanError(f"Name the design case in up to {MAX_NAME} characters.")
    others = [c for c in cases_of(plan) if c is not old]
    if any(c["name"].casefold() == name.casefold() for c in others):
        raise PlanError(f"There is already a design case named {name!r}.")
    if old is None and len(others) >= MAX_CASES:
        raise PlanError(f"The plan holds at most {MAX_CASES} design cases. Remove one first.")
    if reference:
        at, seen = _case(plan, reference), set()
        while at is not None:
            if old is not None and at["id"] == old["id"]:
                raise PlanError("A case cannot be compared with itself, also not over others.")
            if at["id"] in seen:
                break
            seen.add(at["id"])
            at = next((c for c in cases_of(plan) if c["id"] == at["reference"]), None)
    case = {"id": old["id"] if old else new_id("case"), "name": name,
            "reference": reference or None,
            **{k: run[k] for k in ("run_id", "results_run_id", "revision")}}
    if old is not None and {k: old[k] for k in case} == case:
        return old
    case["time"] = now()
    plan["cases"] = [case if c is old else c for c in cases_of(plan)] + ([] if old else [case])
    _note(plan, "case_set", "engineer", revision, case=copy.deepcopy(case),
          before=copy.deepcopy(old))
    return case


def remove_case(plan: dict[str, Any], cid: Any, revision: int) -> None:
    case = _case(plan, cid)
    users = [c["name"] for c in cases_of(plan) if c["reference"] == cid]
    if users:
        raise PlanError(f"{', '.join(users)} is compared with {case['name']}. Change that first.")
    plan["cases"] = [c for c in cases_of(plan) if c is not case]
    _note(plan, "case_removed", "engineer", revision, case=copy.deepcopy(case))


# ------------------------------------------------------------------------------ one run read
def read_run(res: Results, limits: dict[str, Any], units: UnitSettings) -> dict[str, Any]:
    """Peaks, verdict, inputs and balance checks of one stored run."""
    model = res.model or Model()
    peaks = nres.part_temperatures(res, None, units)
    si = UnitSettings()
    energy, sides = nres.energy(res, None, si), nres.contacts(res, None, si)["contacts"]
    verdict = judge(res, limits)
    whole = nres.field(res, "temperature", None, units)
    inputs = [{"name": b.name, "kind": "load", "text": words.load_value(b, units)}
              for b in model.bcs if b.active]
    inputs += [{"name": c.name, "kind": "contact", "text": words.contact_value(c, units)}
               for c in model.contacts]
    return {
        "peaks": peaks["parts"], "verdict": verdict, "limiting": limiting(verdict),
        "range": [whole["min"], whole["max"]], "unit": whole["unit"], "inputs": inputs,
        "mesh": {"nodes": int(res.mesh.n_nodes),
                 "elements": sum(len(b.elem_ids) for b in res.mesh.blocks)},
        "checks": {
            **{f"{k}_W": energy["terms"][k]["value"] for k in ("heat_in", "heat_out", "imbalance")},
            "flows": [{"name": f["name"], "heat_W": f["value_W"]} for f in energy["flows"]],
            "contacts": [{"name": c["name"], "heat_W": c["heat"]["value"],
                          "convention": c["convention"],
                          "side_means_K": {s["part_name"]: s["mean"]["value"]
                                           for s in c["sides"]},
                          "mean_jump_K": c["sides"][0]["mean"]["value"]
                          - c["sides"][1]["mean"]["value"] if len(c["sides"]) == 2 else None}
                         for c in sides],
            "films": [{"name": f["name"], "wall_mean_K": f["wall_temperature"]["value"],
                       "fluid_K": f["fluid_temperature"]["value"]}
                      for f in nres.films(res, None, si)["films"]]}}


def mesh_only(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Whether two stored models differ in their mesh settings and nothing else."""
    def names(value: Any) -> set[str]:
        """Every name and text inside the mesh settings: the selections a rule may use."""
        if isinstance(value, dict):
            return set(value) | {n for v in value.values() for n in names(v)}
        if isinstance(value, list):
            return {n for v in value for n in names(v)}
        return {value} if isinstance(value, str) else set()

    rules = names(before.get("mesh_settings")) | names(after.get("mesh_settings"))

    def rest(m: dict[str, Any]) -> dict[str, Any]:
        kept = {k: v for k, v in m.items() if k not in ("mesh_settings", "name", "selections")}
        kept["selections"] = {
            # the members of a rule are a cache; a selection of a mesh rule alone may be new
            n: {k: v for k, v in s.items() if k not in ("tags", "fingerprints")}
            if s.get("recipe") else s
            for n, s in (m.get("selections") or {}).items()
            if n not in rules or n in (before.get("selections") or {})
            and n in (after.get("selections") or {})}
        return kept
    return rest(before) == rest(after) and before.get("mesh_settings") != after.get(
        "mesh_settings")


# ------------------------------------------------------------------------------- the summary
def _c(kelvin: float | None) -> str:
    return "not available" if kelvin is None else f"{kelvin - 273.15:.3f} °C"


def _k(kelvin: float | None) -> str:
    return "not available" if kelvin is None else f"{kelvin:+.3f} K".replace("-", "−")


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    return ["| " + " | ".join(map(_cell, head)) + " |", "|" + "---|" * len(head),
            *("| " + " | ".join(map(_cell, r)) + " |" for r in rows), ""]


def refinement_words(row: dict[str, Any]) -> str | None:
    """What one mesh refinement showed about the verdicts of its reference case."""
    ref = row.get("reference") or {}
    old = {p["part_id"]: p for p in (ref.get("verdict") or {}).get("parts", [])}
    notes = []
    for p in (row.get("verdict") or {}).get("parts", []):
        was = old.get(p["part_id"])
        if was is None or p["margin_K"] is None or was["margin_K"] is None:
            notes.append(f"{p['part']}: no change known")
            continue
        change = p["peak_K"] - was["peak_K"]
        if was["status"] != p["status"]:
            notes.append(f"{p['part']}: the verdict changed with the mesh, so it is unresolved")
        elif abs(change) >= abs(p["margin_K"]):
            notes.append(f"{p['part']}: the peak moved {_k(change)}, as much as the margin or "
                         "more, so the verdict is unresolved")
        else:
            notes.append(f"{p['part']}: the peak moved {_k(change)}; the margin is "
                         f"{_k(p['margin_K'])}")
    return "; ".join(notes) or None


def render_summary(doc: dict[str, Any]) -> str:
    """The engineering summary of :func:`thermalfea.study.workbench_cases` as Markdown."""
    limits, rows = doc["limits"], doc["cases"]
    design, meshes = [r for r in rows if not r["mesh_check"]], [r for r in rows if r["mesh_check"]]
    out = [f"# {doc['title']}: design cases", "",
           f"Study `{doc['study_key']}`, saved {rev_name(doc['revision'])}. Every value is read "
           "from the stored results of the named run. A passed limit is a comparison of numbers, "
           "not a confirmation of the design.", ""]
    if doc["plan"]:
        out += ["## Question and assumptions", "",
                *(f"- **{f['label']}** ({f['by']}, {rev_name(f['revision'])}): {f['text']}"
                  for f in doc["plan"]), ""]
    out += [f"## Limits, version {limits['version']}" if limits["items"] else "## Limits", "",
            *([f"- {limit_text(i)}. Source: {i['basis']}" for i in limits["items"]]
              or ["No limit is set, so no case has a verdict."]), ""]
    parts = limits["items"] or doc["parts"]
    head = ["Case", "Run", "Compared with", *doc["varying"],
            *(f"{p.get('part') or p['name']}: peak and margin" for p in parts), "Limiting part"]

    def line(r: dict[str, Any]) -> list[Any]:
        run = f"{rev_name(r['revision'])} · {r['run_id'][:8]}"
        ref = (r.get("reference") or {}).get("name") or "none"
        if r.get("reason"):
            return [r["name"], run, ref, *["—"] * (len(head) - 4), f"not usable: {r['reason']}"]
        cells = []
        for p in parts:
            v = next((x for x in r["verdict"]["parts"] if x["part_id"] == p["part_id"]), None)
            peak = next((x for x in r["peaks"] if x["part_id"] == p["part_id"]), None)
            if v is None:
                cells.append(_c(peak and peak["max"] and peak["max"]["value_K"]))
            elif v["margin_K"] is None:
                cells.append(f"{v['state']}: {v.get('reason', '')}")
            else:
                cells.append(f"{_c(v['peak_K'])}, {_k(v['margin_K'])}, {v['state']}")
        text = {i["name"]: i["text"] for i in r["inputs"]}
        low = r["limiting"]
        return [r["name"], run, ref, *(text.get(n, "none") for n in doc["varying"]), *cells,
                f"{low['part']} ({_k(low['margin_K'])})" if low["part"] else low["reason"]]
    out += ["## Cases", "", *_table(head, [line(r) for r in design])]
    if doc["same"]:
        out += ["The same in all cases: " + "; ".join(
            f"{i['name']} {i['text']}" for i in doc["same"]) + ".", ""]
    out += ["## What changes against the reference", ""]
    for r in design:
        if r.get("reference"):
            moved = "; ".join(
                f"{c['name']} " + (f"{_k(c['si_K']['difference'])}" if c["delta"] is not None
                                   else f"no change given ({c['reason']})")
                for c in r["changes"] if any(c["part_id"] == p["part_id"] for p in parts))
            out.append(f"- **{r['name']}** against {r['reference']['name']}: "
                       + ("; ".join(r["input_differences"]) or "no input differs")
                       + (f". Change of the peaks: {moved}." if moved else "."))
    out += ["", "## Checks", "", *_table(
        ["Case", "Heat in", "Heat out", "Imbalance", "Contact heat", "Mean contact jump",
         "Mean cooled wall", "Mesh"],
        [[r["name"], f"{k['heat_in_W']:.6g} W", f"{k['heat_out_W']:.6g} W",
          f"{k['imbalance_W']:.2g} W",
          "; ".join(f"{c['name']} {c['heat_W']:.6g} W" for c in k["contacts"]) or "none",
          "; ".join(_k(c["mean_jump_K"]) for c in k["contacts"]) or "none",
          "; ".join(f"{f['name']} {_c(f['wall_mean_K'])}" for f in k["films"]) or "none",
          f"{r['mesh']['elements']} elements, {r['mesh']['nodes']} nodes"]
         for r in rows if (k := r.get("checks"))])]
    out += ["## Mesh sensitivity", ""]
    out += [f"- **{r['name']}** against {r['reference']['name']} ("
            f"{'; '.join(r['input_differences'])}): {refinement_words(r) or 'not available'}."
            for r in meshes if r.get("reference") and not r.get("reason")] or [
                "No refined run is named, so the effect of the mesh is unknown."]
    out += ["", "A change under refinement shows sensitivity. It is not an error bound.", ""]
    out += ["## Limits of this summary", "",
            "- It covers the modeled physics only. What the model leaves out can change the "
            "decision.", "- Peaks are nodal temperatures of the stored mesh.",
            "- Verdicts under earlier limits stay in the decision history with their version.",
            "", "## Sources", "", *_table(
                ["Case", "Revision", "Run", "Stored results", "Solved model"],
                [[r["name"], rev_name(r["revision"]), r["run_id"], r["results_run_id"],
                  r.get("case_hash") or "not available"] for r in rows])]
    return "\n".join(out).rstrip() + "\n"


__all__ = ["MAX_CASES", "SCHEMA", "STATES", "ModelError", "cases_of", "judge", "limit_text",
           "limiting", "limits_of", "mesh_only", "read_run", "record", "refinement_words",
           "remove_case", "render_summary", "set_case", "set_limits"]
