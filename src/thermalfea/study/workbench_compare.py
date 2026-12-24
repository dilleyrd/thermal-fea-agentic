"""Read-only projection of stored measurements for the Workbench's Evaluate stage (3A.2).

Every number shown in Evaluate comes from :func:`thermalfea.study.workbench_verify.read_one`,
the same native readback as the offline verification command: the selected run's own case,
stored field and named reactions. Nothing is solved, meshed, repaired, cached on disk or
filled in from a formula, and one run never stands in for another.

Only a run that is bound to a saved baseline revision **and** verified by the shared evidence
rule and every readback check may be compared. Other runs stay listed with their reasons.
Differences are ``comparison - baseline`` in SI at full precision; a difference is withheld,
with the reason, when the two values do not describe the same physical quantity (another
probe point, another boundary extent, or a condition that exists in only one case). Heat rates
follow the shared rule in :mod:`thermalfea.study.comparison`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.units import UnitSettings
from ..model.compare import model_changes
from ..model.serialize import from_json
from ..post.results import Results
from . import comparison as rule
from . import plate_definition as pdef
from . import run_identity
from . import workbench_verify as verify
from .record import StudyRecord

#: relative tolerance for "the same" input, point or extent (SI values read from saved cases)
_REL = 1e-9
#: input rows: key in ``read_run()["case"]``, label, unit quantity
_INPUTS = (("k_W_mK", "Conductivity", "W/(m·K)"), ("width_m", "Width", "m"),
           ("height_m", "Height", "m"), ("depth_m", "Depth", "m"),
           ("mesh_target_m", "Mesh target size (setting)", "m"))


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= _REL * max(abs(a), abs(b), 1e-12)


def _edges(record: StudyRecord, read: dict[str, Any]) -> list[dict[str, Any]]:
    """The four edge conditions of the run's saved case, with extent and heat-flow area."""
    model = from_json(record.get_model(read["identity"]["revision_model_hash"]))
    definition, _problems = pdef.definition_from_model(model)
    norm, _issues = pdef.validate_definition(definition) if definition else (None, [])
    if norm is None:
        return []
    out = []
    ranges = pdef.edge_ranges(norm)
    for edge in pdef.EDGES:
        spec = norm["edges"][edge]
        length = norm["height_m"] if edge in ("left", "right") else norm["width_m"]
        out.append({"edge": edge, "label": pdef.EDGE_LABEL[edge],
                    "condition": pdef.condition_name(edge), "kind": spec["kind"],
                    "temperature_K": spec.get("T_K"), "position_m": ranges[edge],
                    "length_m": length, "area_m2": length * norm["depth_m"]})
    return out


def run_entry(record: StudyRecord, run: dict[str, Any]) -> dict[str, Any]:
    """One selectable (or excluded) run, from the shared binding and evidence rule."""
    c = run_identity.classify_run(record.data, run, record=record)
    return {"run_id": run.get("run_id"), "revision": c["revision"], "binding": c["binding"],
            "current": c["current"], "lifecycle": c["lifecycle"], "evidence": c["evidence"],
            "recorded_complete": c["recorded_complete"], "eligible": c["solution_available"],
            # being historical is not a reason for exclusion
            "reasons": [] if c["solution_available"] else [
                x for x in c["reasons"] if not x.startswith("solved Rev")],
            "finished": run.get("ended")}


def measure(record: StudyRecord, run_id: str) -> dict[str, Any]:
    """Stored measurements of one run, or the reasons it has none (never another run's)."""
    run = (record.data.get("runs") or {}).get(run_id)
    if run is None:
        return {"run_id": run_id, "eligible": False,
                "reasons": ["this study has no run with that identifier"]}
    entry = run_entry(record, run)
    if not entry["eligible"]:
        return entry
    r = verify.read_one(record, run)
    if not r["verified"]:
        return {**entry, "eligible": False, "reasons": [
            r.get("error") or "the stored results failed verification: "
            + ", ".join(k for k, v in r["checks"].items() if not v)]}
    path = run_identity.results_path(record, run)
    assert path is not None  # read_one verified it
    edges = _edges(record, r)
    by_condition = {e["condition"]: e for e in edges}
    return {
        **entry, "case": r["case"], "mesh": {k: r["mesh"][k] for k in ("nodes", "elements")},
        "probe": r["probe"], "field": r["field"],
        "reactions": [{**x, "edge": by_condition.get(x["source"], {}).get("edge"),
                       "boundary": by_condition.get(x["source"])} for x in r["reactions"]],
        "insulated": [e["label"] for e in edges if e["kind"] == "adiabatic"],
        "edges": edges, "heat": rule.heat_reading(Results(path)),
        "imbalance_W": r["energy_balance"].get("imbalance"),
        "identity": {
            "study_key": record.data.get("study_id"), "revision": entry["revision"],
            "job_run_id": run_id, "job_results_run_id": r["identity"]["job_results_run_id"],
            "file_run_id": r["identity"]["file_run_id"], "case_hash": r["identity"]["case_hash"],
            "operation_id": run.get("operation_id"), "evidence": r["evidence"],
            "checks": sorted(k for k, v in r["checks"].items() if v)},
    }


def _row(rid: str, label: str, group: str, unit: str, a: Any, b: Any, *,
         reason: str | None = None, **extra: Any) -> dict[str, Any]:
    both = isinstance(a, (int, float)) and isinstance(b, (int, float))
    return {"id": rid, "label": label, "group": group, "unit": unit, "baseline": a,
            "comparison": b, "delta": (b - a) if both and reason is None else None,
            "withheld": reason, **extra}


def input_changes(record: StudyRecord, baseline: str, comparison: str,
                  units: UnitSettings | None = None) -> list[str]:
    """What differs between the models that two runs solved, in the words of the review (3E).

    The members of a selection with a rule are a cache. A geometry edit can leave it behind until
    something resolves the rule, so the rules are compared, and the geometry that decides them.
    """
    old, new = (record.get_model(record.data["runs"][r]["case_hash"])
                for r in (baseline, comparison))
    return model_changes(_without_cached_members(old), _without_cached_members(new),
                         units or from_json(new).display_units)


def _without_cached_members(model: dict[str, Any]) -> dict[str, Any]:
    return {**model, "selections": {
        name: {**sel, "fingerprints": []} if sel.get("recipe") else sel
        for name, sel in model.get("selections", {}).items()}}


def _heat_rows(a: dict[str, Any] | None, b: dict[str, Any] | None) -> list[dict[str, Any]]:
    """One row per heat rate; differences only where the shared rule allows them."""
    facts = {x["source"]: x for m in (b, a) if m for x in m["reactions"]}
    if a and b:
        compared = rule.heat_rows(a["heat"], b["heat"])
    else:
        only, side = a or b or {}, "baseline" if a else "comparison"
        compared = [{"name": n, "role": only["heat"]["targets"][n].get("role"),
                     "baseline": None, "comparison": None, side: v, f"{side}_name": n}
                    for n, v in only["heat"]["heat_W"].items()]
    rows = []
    for r in compared:
        ref = facts.get(r["name"], {})
        edge = pdef.EDGE_LABEL.get(r["role"])
        rows.append(_row(
            f"Q:{r['name']}", f"Heat rate, {edge} edge" if edge else r["name"], "measured", "W",
            r["baseline"], r["comparison"], reason=r.get("reason"), edge=r["role"],
            source=r["name"], method=ref.get("method"), aggregation=ref.get("aggregation"),
            sign=ref.get("sign"), reason_code=r.get("reason_code"), percent=r.get("percent"),
            percent_reason=r.get("percent_reason"), baseline_source=r.get("baseline_name"),
            comparison_source=r.get("comparison_name")))
    return rows


def compare(a: dict[str, Any] | None, b: dict[str, Any] | None,
            changes: list[str] | None = None) -> dict[str, Any]:
    """Rows, input differences and attribution for two measured runs (either may be absent).

    ``changes`` are the model differences of two general models, from :func:`input_changes`.
    Without them a general pair states that its differences are unknown, never that none exist.
    """
    a = a if a and a.get("eligible") else None
    b = b if b and b.get("eligible") else None
    if a is None and b is None:
        return {"rows": [], "input_differences": [], "attribution": None}
    ca, cb = (a or {}).get("case", {}), (b or {}).get("case", {})
    rows = [_row(k, label, "input", unit, ca.get(k), cb.get(k)) for k, label, unit in _INPUTS]
    rows = [r for r in rows if r["baseline"] is not None or r["comparison"] is not None]
    diffs = [label for k, label, _u in _INPUTS if a and b and (
        (k in ca) != (k in cb) or (k in ca and not _close(ca[k], cb[k])))]
    general = a and b and not (a["edges"] and b["edges"])
    ea = {e["edge"]: e for e in (a or {}).get("edges", [])}
    eb = {e["edge"]: e for e in (b or {}).get("edges", [])}
    if a and b:
        for edge in pdef.EDGES:
            x, y = ea.get(edge), eb.get(edge)
            if (x or {}).get("kind") != (y or {}).get("kind"):
                diffs.append(f"{pdef.EDGE_LABEL[edge]} edge condition")
            elif x and y and x["kind"] == "fixed_temperature" and not _close(
                    x["temperature_K"], y["temperature_K"]):
                diffs.append(f"{pdef.EDGE_LABEL[edge]} edge temperature")
    for key, label in (("nodes", "Mesh nodes (stored run)"),
                       ("elements", "Mesh triangles (stored run)")):
        rows.append(_row(key, label, "mesh", "", (a or {}).get("mesh", {}).get(key),
                         (b or {}).get("mesh", {}).get(key)))
    pa, pb = (a or {}).get("probe"), (b or {}).get("probe")
    why = None
    if pa and pb and not all(_close(x, y) for x, y in zip(pa["point_m"], pb["point_m"],
                                                          strict=True)):
        why = "the plate center is at a different physical point in each case"
    if a and b and (other := rule.basis_reason(a["heat"]["basis"], b["heat"]["basis"])):
        why = other[1]
    if pa or pb:
        rows.append(_row("T_center", "Temperature at the plate center", "measured", "K",
                         (pa or {}).get("T_K"), (pb or {}).get("T_K"), reason=why,
                         baseline_point_m=(pa or {}).get("point_m"),
                         comparison_point_m=(pb or {}).get("point_m"),
                         method=(pa or pb or {}).get("method")))
    rows += _heat_rows(a, b)
    rows.append(_row("imbalance", "Energy imbalance", "check", "W",
                     (a or {}).get("imbalance_W"), (b or {}).get("imbalance_W")))
    text = None
    if a and b:
        if a["run_id"] == b["run_id"]:
            text = "Both selections are the same run."
        elif general:
            diffs = list(changes or [])
            if changes is None:
                text = "The input differences of these models were not determined."
            elif not changes:
                text = "No input differs between the two solved models."
            else:
                text = ("These entries are all differences between the two solved models. A "
                        "change of geometry or mesh settings also changes the mesh, so a "
                        "difference in a result contains both effects.")
        elif not diffs:
            text = "No input differs between the two saved cases."
        elif len(diffs) == 1:
            text = f"One input differs: {diffs[0].lower()}."
        else:
            text = (f"{len(diffs)} inputs differ ({', '.join(d.lower() for d in diffs)}); "
                    "a change cannot be attributed to a single one.")
    return {"rows": rows, "input_differences": diffs, "attribution": text}


def results(path: Path, baseline: str | None = None, comparison: str | None = None,
            ) -> dict[str, Any]:
    """The Evaluate view of one study folder (a fresh read; no lock, no write, no job).

    With no selection the newest eligible run is the comparison and the next older one the
    baseline. A requested run is never replaced: if it is not eligible its reasons are
    returned and no measurement or difference is shown for it.
    """
    record = StudyRecord.open(path)
    # oldest first: the record keeps its runs by identifier, which says nothing about their age
    entries = sorted((run_entry(record, r) for r in (record.data.get("runs") or {}).values()),
                     key=lambda e: (e["revision"] or 0, e["finished"] or 0.0))
    eligible = [e for e in entries if e["eligible"]]
    if baseline is None and comparison is None and eligible:
        comparison = eligible[-1]["run_id"]
        baseline = eligible[-2]["run_id"] if len(eligible) > 1 else None
    a = measure(record, baseline) if baseline else None
    b = measure(record, comparison) if comparison else None
    # a full readback that failed also withdraws the run from the list (R1: one verdict)
    failed = {x["run_id"]: x["reasons"] for x in (a, b) if x and not x["eligible"]}
    entries = [{**e, "eligible": False, "reasons": failed[e["run_id"]]}
               if e["eligible"] and e["run_id"] in failed else e for e in entries]
    return {"study_key": record.data.get("study_id"),
            "saved_revision": run_identity.current_revision(record.data),
            "jobs": len(entries), "runs": entries, "baseline": a, "comparison": b,
            **compare(a, b, input_changes(record, a["run_id"], b["run_id"])
                      if a and b and a["eligible"] and b["eligible"] else None)}
