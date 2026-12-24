"""One rule for comparing two verified runs, used by Evaluate and by both assistant tools (3F).

A heat rate may be subtracted from another only when both describe the same engineering
target: the same place on the same parts, with the same heat-flow area, at the same time. The
place comes from the geometry stored with each result, not from a name and not from a geometry
tag, mesh node or element number. Those numbers change when a hole is drilled or a mesh is
refined, and the edge at the far side is still the same edge.

All values are SI. A difference is always comparison minus baseline. When a difference has no
meaning the two readings stay available and the reason is given, with a stable code.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np

from ..physics.batches import element_thickness
from ..post.measurements import _owner_regions, _owners_for_regions, _parent_regions
from ..post.results import Results
from . import plate_definition as pdef

#: what a percentage in a comparison means; shown beside every one
PERCENT_LABEL = "100 × difference ÷ baseline"
#: relative tolerance on lengths and areas, and on positions as a fraction of the model size
_REL = 1e-6
#: a baseline this small beside the largest heat rate of its run is only numerical residue
_ZERO = 1e-6
#: margin of a stored bounding box [m]
_PAD = 1e-7

Reason = tuple[str, str]


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= _REL * max(abs(a), abs(b), 1e-12)


# ------------------------------------------------------------------------------- targets
def heat_targets(res: Results) -> dict[str, dict[str, Any]]:
    """The engineering target of every stored heat rate of a result, by load or stream name.

    ``uid, kind, role, owners, owner_names, extent_m, center_m, length_m, area_m2, scale_m``;
    ``located`` is ``False`` when the place cannot be established from what is stored.
    """
    model = res.model
    if model is None:
        return {n: {"name": n, "located": False} for n in res.heat_flow_names}
    items = {b.name: (b, [b.selection]) for b in model.bcs if getattr(b, "selection", None)}
    items |= {s.name: (s, list(s.walls)) for s in model.streams}
    definition, _problems = pdef.definition_from_model(model)
    roles = {pdef.condition_name(e): e for e in pdef.EDGES} if definition else {}
    nodes = res.mesh.nodes[:, :2]
    scale = float(np.linalg.norm(nodes.max(axis=0) - nodes.min(axis=0)))
    out = {}
    for name in res.heat_flow_names:
        item, selections = items.get(name, (None, []))
        out[name] = {"name": name, "uid": getattr(item, "uid", "") or "",
                     "kind": type(item).__name__ if item is not None else None,
                     "role": roles.get(name), "scale_m": scale,
                     **_place(res, selections)}
    return out


def _span(low: np.ndarray, high: np.ndarray) -> list[float]:
    """Bounds without the 1e-7 m that the geometry kernel adds around a bounding box."""
    return [round(float(low.min()) + _PAD, 9) + 0.0, round(float(high.max()) - _PAD, 9) + 0.0]


def _place(res: Results, names: list[str]) -> dict[str, Any]:
    """Owners, extent, length and heat-flow area of the selections of one load."""
    model, mesh = res.model, res.mesh
    found = [model.selections.get(n) for n in names]
    pairs = [(t, fp) for s in found if s for t, fp in zip(s.tags, s.fingerprints, strict=True)]
    if not pairs or any(s is None for s in found) or len({fp.dim for _t, fp in pairs}) != 1:
        return {"located": False}
    dim, tags = pairs[0][1].dim, {t for t, _fp in pairs}
    measure = sum(fp.measure for _t, fp in pairs)
    weight = [fp.measure if measure > 0 else 1.0 for _t, fp in pairs]
    center = np.average([fp.center[:2] for _t, fp in pairs], axis=0, weights=weight)
    boxes = np.array([fp.bbox for _t, fp in pairs])
    out: dict[str, Any] = {
        "located": True, "dim": dim, "measure": measure, "center_m": center.tolist(),
        "extent_m": {"x": _span(boxes[:, 0], boxes[:, 3]), "y": _span(boxes[:, 1], boxes[:, 4])},
        "length_m": measure if dim == 1 else None, "area_m2": None}
    owners: set[str] = set()
    if dim == mesh.dim - 1:
        thickness, parent = element_thickness(res.problem), _parent_regions(mesh)
        region_ids, area = set(), 0.0
        for tag, fp in pairs:
            facets = mesh.facets_on([tag])
            if not facets:
                return {"located": False}
            elems = np.concatenate([fb.parent_elem for fb in facets])
            region_ids |= {int(r) for r in parent[elems]}
            depth = (2 * math.pi * fp.center[0] if mesh.axisymmetric
                     else float(np.mean(thickness[elems])))
            area += fp.measure * depth
        out["area_m2"] = area
        owners = set(_owners_for_regions(_owner_regions(res), region_ids))
        if not owners:
            owners = {f"region:{res.problem.regions[r].name}" for r in region_ids}
    else:
        for region in model.regions:
            sel = model.selections.get(region.selection)
            if sel is not None and sel.dim == dim and set(sel.tags) & tags:
                owners.add(getattr(region, "part_id", "") or f"region:{region.selection}")
    parts = {p.uid: p.name for p in model.parts}
    return {**out, "owners": sorted(owners),
            "owner_names": sorted(parts.get(o, o.removeprefix("region:")) for o in owners)}


def place_reason(a: dict[str, Any], b: dict[str, Any]) -> Reason | None:
    """Why two targets are not the same place, or ``None``.

    The edges of a rectangular plate are identified by their role: the right edge of a wider
    plate is still its right edge, provided that its length and area are the same.
    """
    plate = bool(a.get("role")) and a.get("role") == b.get("role")
    if not plate and not (a.get("located") and b.get("located")):
        return "target_unknown", "the boundary definition could not be matched"
    if plate:
        if not (_close(a["length_m"], b["length_m"]) and _close(a["area_m2"], b["area_m2"])):
            return ("area_changed",
                    "the edge length or heat-flow area differs between the two cases")
        return None
    if a["dim"] != b["dim"] or a["owners"] != b["owners"]:
        return "owner_changed", (
            "it belongs to different parts in the two runs "
            f"({', '.join(a['owner_names']) or 'none'}; {', '.join(b['owner_names']) or 'none'})")
    tol = _REL * max(a["scale_m"], b["scale_m"])
    here, there = ([*t["extent_m"]["x"], *t["extent_m"]["y"], *t["center_m"]] for t in (a, b))
    if any(abs(x - y) > tol for x, y in zip(here, there, strict=True)):
        return "extent_changed", "it covers a different place in the two runs"
    if not _close(a["measure"], b["measure"]):
        return "extent_changed", "its length differs between the two runs"
    if a["area_m2"] is not None and not _close(a["area_m2"], b["area_m2"]):
        return "area_changed", "its heat-flow area differs between the two runs"
    return None


def pair_targets(a: dict[str, dict[str, Any]], b: dict[str, dict[str, Any]],
                 names: Sequence[str] | None = None) -> list[tuple[str | None, str | None]]:
    """Which heat rate of the baseline belongs to which of the comparison.

    The stored identifier of the load decides. Without a common identifier the same kind of
    load at the same place is the same target. A shared name comes last, and only so that both
    readings appear on one line: :func:`place_reason` still decides about the difference.
    ``names`` limits the list, in that order; the default is every heat rate, baseline first.
    """
    pairs: dict[str, str] = {}
    free = list(b)

    def take(test: Any) -> None:
        for x in a:
            if x in pairs:
                continue
            hits = [y for y in free if test(a[x], b[y])]
            if len(hits) == 1:
                pairs[x] = hits[0]
                free.remove(hits[0])

    take(lambda p, q: bool(p.get("uid")) and p["uid"] == q.get("uid"))
    take(lambda p, q: p.get("kind") == q.get("kind") and place_reason(p, q) is None)
    take(lambda p, q: p["name"] == q["name"])
    rows: list[tuple[str | None, str | None]] = [(x, pairs.get(x)) for x in a]
    rows += [(None, y) for y in free]
    if names is None:
        return rows
    out: list[tuple[str | None, str | None]] = []
    for name in names:
        hits = [r for r in rows if name in r]
        out += [r for r in hits or [(name, name)] if r not in out]
    return out


# ----------------------------------------------------------------------------- eligibility
def basis(res: Results, step: int = -1) -> dict[str, Any]:
    """The time and geometry basis on which a stored step may be compared."""
    return {"kind": res.meta["settings"]["kind"], "time_s": float(res.times[step]),
            "axisymmetric": bool(res.mesh.axisymmetric)}


def basis_reason(a: dict[str, Any], b: dict[str, Any]) -> Reason | None:
    """Why no value of two stored steps may be subtracted, or ``None``."""
    if a["kind"] != b["kind"]:
        return "time_basis", (f"different time bases: {a['kind']} baseline and {b['kind']} "
                              "comparison")
    if a["kind"] == "transient" and not math.isclose(a["time_s"], b["time_s"], rel_tol=1e-9,
                                                     abs_tol=1e-9):
        return "different_times", (f"the chosen steps are at different times ({a['time_s']:g} s "
                                   f"and {b['time_s']:g} s)")
    if a["axisymmetric"] != b["axisymmetric"]:
        return "different_symmetry", "a planar and an axisymmetric run do not share a basis"
    return None


def difference(a: float | None, b: float | None, reason: Reason | None = None,
               scale: float | None = None) -> dict[str, Any]:
    """Signed difference of two SI values, and its percentage when ``scale`` is given.

    ``scale`` is the largest heat rate of the baseline run [W]. It decides whether the
    baseline is large enough to divide by. An absent value is never read as zero.
    """
    known = all(isinstance(x, (int, float)) and math.isfinite(x) for x in (a, b))
    if reason is None and not known:
        reason = "value_missing", "a value is missing"
    out: dict[str, Any] = {"difference": b - a if reason is None else None,
                           "reason_code": reason[0] if reason else None,
                           "reason": reason[1] if reason else None}
    if scale is None:
        return out
    out |= {"percent": None, "percent_reason": out["reason"]}
    if reason is None:
        if a == 0 or abs(a) <= _ZERO * scale:
            out["percent_reason"] = "the baseline is zero, or too small beside the other heat " \
                                    "rates of its run, to divide by"
        else:
            out["percent"] = 100.0 * (b - a) / a
    return out


def heat_rows(a: dict[str, Any], b: dict[str, Any], names: Sequence[str] | None = None
              ) -> list[dict[str, Any]]:
    """Compared heat rates of two readings from :func:`heat_reading`, in SI."""
    why, out = basis_reason(a["basis"], b["basis"]), []
    scale = max((abs(v) for v in a["heat_W"].values() if v is not None), default=0.0)
    for x, y in pair_targets(a["targets"], b["targets"], names):
        ta, tb = a["targets"].get(x or ""), b["targets"].get(y or "")
        va, vb = a["heat_W"].get(x or ""), b["heat_W"].get(y or "")
        reason = why
        if ta is None or tb is None:
            if (ta or tb or {}).get("role"):
                reason = ("absent_in_baseline" if ta is None else "absent_in_comparison",
                          "this edge has a fixed temperature in only one of the two cases")
            else:
                missing = [s for s, t in (("baseline", ta), ("comparison", tb)) if t is None]
                reason = ("absent_in_both" if len(missing) > 1 else f"absent_in_{missing[0]}",
                          "; ".join(f"the {s} has no heat flow for {(y or x)!r}"
                                    for s in missing))
        elif reason is None:
            reason = place_reason(ta, tb)
        out.append({"name": y or x, "baseline_name": x if ta else None,
                    "comparison_name": y if tb else None,
                    "role": (ta or tb or {}).get("role"), "baseline_target": ta,
                    "comparison_target": tb, "baseline": va, "comparison": vb,
                    **difference(va, vb, reason, scale)})
    return out


def heat_reading(res: Results, step: int = -1) -> dict[str, Any]:
    """Every stored heat rate of one step [W], with its target and the basis of the step."""
    return {"basis": basis(res, step), "targets": heat_targets(res),
            "heat_W": {n: float(res.heat_flow(n)[step]) for n in res.heat_flow_names}}


__all__ = ["PERCENT_LABEL", "basis", "basis_reason", "difference", "heat_reading", "heat_rows",
           "heat_targets", "pair_targets", "place_reason"]
