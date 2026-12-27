"""One rule for comparing two verified runs, used by Evaluate and by both assistant tools (3F).

A heat rate may be subtracted from another only when both describe the same engineering
target: the same place on the same parts, with the same heat-flow area, at the same time. The
place comes from the geometry stored with each result, not from a name and not from a geometry
tag, mesh node or element number. Those numbers change when a hole is drilled or a mesh is
refined, and the edge at the far side is still the same edge.

Totals do not prove a place. Two separate edge segments can have the same common extent, center,
length and area as two others. So the single members are compared too, each with its own position,
size, shape and owner. When their correspondence is not certain, no difference is given.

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
#: version of the rules that decide which loads of two runs correspond and when a difference is
#: given. Raise it when they change: a kept comparison of other rules is then checked again.
#: 1, never recorded, is 3F as first released; 2 compares the single members of a target.
RULES = 2
#: margin of a stored bounding box [m]
_PAD = 1e-7
#: tolerance on the product moment of a member, as a fraction of its diagonal squared: wide
#: enough for the straight sides of a coarse mesh on an arc, far below a mirrored shape
_SHAPE = 0.02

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


def _member(fp: Any) -> dict[str, Any]:
    """One entity without its number: where it is and how large. Shape and owner follow."""
    (x0, y0), (x1, y1) = fp.bbox[:2], fp.bbox[3:5]
    low, high = (x0 + _PAD, y0 + _PAD), (x1 - _PAD, y1 - _PAD)
    # a box thinner than its margin is a line along an axis
    box = [min(low[0], fp.center[0]), min(low[1], fp.center[1]),
           max(high[0], fp.center[0]), max(high[1], fp.center[1])]
    return {"dim": fp.dim, "center": list(fp.center[:2]), "box": box, "measure": fp.measure,
            "depth_m": None, "owners": [], "ends": None, "moment": None}


def _diagonal(m: dict[str, Any]) -> float:
    return math.hypot(m["box"][2] - m["box"][0], m["box"][3] - m["box"][1])


def _product_moment(nodes: np.ndarray, conn: np.ndarray, center: Sequence[float]) -> float:
    """Integral of (x - xc)(y - yc) over straight-sided simplices, divided by their measure.

    It tells a shape from its mirror image, which has the same box, center and size.
    """
    xy = nodes[conn][:, :, :2] - np.asarray(center[:2])
    n = conn.shape[1]
    if n == 2:
        size = np.linalg.norm(xy[:, 1] - xy[:, 0], axis=1)
    else:
        a, b = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
        size = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
    x, y = xy[..., 0], xy[..., 1]
    part = ((x * y).sum(axis=1) + x.sum(axis=1) * y.sum(axis=1)) / (n * (n + 1))
    return float((size * part).sum() / size.sum())


def _shape(member: dict[str, Any], nodes: np.ndarray,
           facets: Sequence[tuple[str, np.ndarray]]) -> None:
    """The two ends of a straight edge, or the product moment of a curved one, from its facets.

    Coordinates are read, never node numbers, so another mesh gives the same description.
    """
    corners = np.concatenate([conn[:, :2] for _etype, conn in facets])
    if abs(_diagonal(member) - member["measure"]) <= 1e-5 * member["measure"] + 4 * _PAD:
        points = nodes[np.unique(corners)][:, :2]
        x0, y0, x1, y1 = member["box"]
        along = points[:, 0] if x1 - x0 >= y1 - y0 else points[:, 1]
        member["ends"] = [points[int(np.argmin(along))].tolist(),
                          points[int(np.argmax(along))].tolist()]
    else:
        member["moment"] = _product_moment(nodes, corners, member["center"])


def _surface_shapes(res: Results, members: list[dict[str, Any]], tags: set[int]) -> None:
    """Shape of the selected surfaces. A full rectangle needs no more than its box.

    The mesh knows the regions but not the single surfaces. The moment is therefore that of all
    selected surfaces together, and only when whole regions are selected.
    """
    if all(_close((m["box"][2] - m["box"][0]) * (m["box"][3] - m["box"][1]), m["measure"])
           for m in members):
        for m in members:
            m["ends"] = [m["box"][:2], m["box"][2:]]
        return
    model, ids, held = res.model, set(), set()
    for rid, region in res.problem.regions.items():
        sel = model.selections.get(region.name)
        if sel is not None and sel.tags and set(sel.tags) <= tags:
            ids.add(rid)
            held |= set(sel.tags)
    if held != tags:
        return
    simplices = []
    for block in res.mesh.blocks:
        conn = block.conn[np.isin(block.region, list(ids))]
        corners = 4 if block.etype.upper().startswith("Q") else 3
        simplices += [conn[:, [0, 1, 2]]] + ([conn[:, [0, 2, 3]]] if corners == 4 else [])
    total = sum(m["measure"] for m in members)
    center = np.average([m["center"] for m in members], axis=0,
                        weights=[m["measure"] for m in members])
    moment = _product_moment(res.mesh.nodes, np.concatenate(simplices), center) if total else 0.0
    for m in members:
        m["moment"] = moment


def _joined(members: list[dict[str, Any]], scale: float) -> list[dict[str, Any]]:
    """The members with straight pieces of one line put together where one ends at the next.

    An edge that a new corner cuts in two is still the same edge. Nothing else is combined.
    """
    tol, out = _REL * scale, list(members)

    def join(p: dict[str, Any], q: dict[str, Any]) -> dict[str, Any] | None:
        if p["dim"] != 1 or not (p["ends"] and q["ends"]) or p["owners"] != q["owners"] or (
                p["depth_m"] is not None and not _close(p["depth_m"], q["depth_m"])):
            return None
        for i in (0, 1):
            for j in (0, 1):
                a, m, n, b = (np.asarray(v) for v in (p["ends"][1 - i], p["ends"][i],
                                                      q["ends"][j], q["ends"][1 - j]))
                u, v = m - a, b - n
                length = float(np.linalg.norm(b - a))
                if (np.linalg.norm(m - n) <= tol and float(u @ v) > 0
                        and abs(u[0] * v[1] - u[1] * v[0]) <= tol * length
                        and _close(length, p["measure"] + q["measure"])):
                    ends = sorted((a.tolist(), b.tolist()))
                    return {**p, "ends": ends, "measure": p["measure"] + q["measure"],
                            "center": ((a + b) / 2).tolist(),
                            "box": [*np.minimum(a, b).tolist(), *np.maximum(a, b).tolist()]}
        return None

    done = False
    while not done:
        done = True
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                if (one := join(out[i], out[j])) is not None:
                    out = [m for k, m in enumerate(out) if k not in (i, j)] + [one]
                    done = False
                    break
            if not done:
                break
    return out


def _same_member(p: dict[str, Any], q: dict[str, Any], tol: float) -> bool:
    if p["dim"] != q["dim"] or p["owners"] != q["owners"] or not _close(
            p["measure"], q["measure"]):
        return False
    if any(abs(x - y) > tol for k in ("box", "center") for x, y in zip(p[k], q[k], strict=True)):
        return False
    if p["dim"] == 0:
        return True
    if p["ends"] and q["ends"]:
        return any(all(math.dist(a, b) <= tol for a, b in zip(p["ends"], ends, strict=True))
                   for ends in (q["ends"], q["ends"][::-1]))
    return (p["moment"] is not None and q["moment"] is not None
            and abs(p["moment"] - q["moment"]) <= _SHAPE * _diagonal(p) ** 2)


def _members_reason(a: dict[str, Any], b: dict[str, Any], tol: float) -> Reason | None:
    """Why the single members of two targets with equal totals do not correspond."""
    left, right = a.get("members"), b.get("members")
    if not left or not right:
        return "target_unknown", "the single boundaries of the load could not be read"
    rest = list(right)
    for m in left:
        hit = next((q for q in rest if _same_member(m, q, tol)), None)
        if hit is None:
            break
        rest.remove(hit)
    else:
        if not rest:
            return None
    return "members_changed", (
        "it covers other boundary segments in the two runs, although their common extent, "
        "length and area agree. Read the two values separately, or give the load the same "
        "segments in both revisions" if a["dim"] == 1 else
        "the regions it covers in the two runs cannot be matched one by one. Read the two values "
        "separately, or give the load the same regions in both revisions")


def _place(res: Results, names: list[str]) -> dict[str, Any]:
    """Owners, extent, length, heat-flow area and members of the selections of one load."""
    model, mesh = res.model, res.mesh
    found = [model.selections.get(n) for n in names]
    # an entity that two of the selections name is one place
    pairs = list({t: (t, fp) for s in found if s
                  for t, fp in zip(s.tags, s.fingerprints, strict=True)}.values())
    if not pairs or any(s is None for s in found) or len({fp.dim for _t, fp in pairs}) != 1:
        return {"located": False}
    dim, tags = pairs[0][1].dim, {t for t, _fp in pairs}
    scale = float(np.linalg.norm(np.ptp(mesh.nodes[:, :2], axis=0)))
    measure = sum(fp.measure for _t, fp in pairs)
    weight = [fp.measure if measure > 0 else 1.0 for _t, fp in pairs]
    center = np.average([fp.center[:2] for _t, fp in pairs], axis=0, weights=weight)
    boxes = np.array([fp.bbox for _t, fp in pairs])
    out: dict[str, Any] = {
        "located": True, "dim": dim, "measure": measure, "center_m": center.tolist(),
        "extent_m": {"x": _span(boxes[:, 0], boxes[:, 3]), "y": _span(boxes[:, 1], boxes[:, 4])},
        "length_m": measure if dim == 1 else None, "area_m2": None}
    owners: set[str] = set()
    members = [_member(fp) for _t, fp in pairs]
    if dim == mesh.dim - 1:
        thickness, parent = element_thickness(res.problem), _parent_regions(mesh)
        region_ids, area, by_part = set(), 0.0, _owner_regions(res)
        for member, (tag, fp) in zip(members, pairs, strict=True):
            facets = mesh.facets_on([tag])
            if not facets:
                return {"located": False}
            elems = np.concatenate([fb.parent_elem for fb in facets])
            mine = {int(r) for r in parent[elems]}
            region_ids |= mine
            depth = (2 * math.pi * fp.center[0] if mesh.axisymmetric
                     else float(np.mean(thickness[elems])))
            area += fp.measure * depth
            member["depth_m"] = None if mesh.axisymmetric else depth
            member["owners"] = _owners_for_regions(by_part, mine) or sorted(
                f"region:{res.problem.regions[r].name}" for r in mine)
            _shape(member, mesh.nodes, [(fb.etype, fb.conn) for fb in facets])
        out["area_m2"] = area
        owners = set(_owners_for_regions(by_part, region_ids))
        if not owners:
            owners = {f"region:{res.problem.regions[r].name}" for r in region_ids}
    else:
        for region in model.regions:
            sel = model.selections.get(region.selection)
            if sel is not None and sel.dim == dim and set(sel.tags) & tags:
                owners.add(getattr(region, "part_id", "") or f"region:{region.selection}")
        if dim == mesh.dim:
            _surface_shapes(res, members, tags)
    parts = {p.uid: p.name for p in model.parts}
    return {**out, "owners": sorted(owners), "members": _joined(members, scale),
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
    return _members_reason(a, b, tol)


def pair_targets(a: dict[str, dict[str, Any]], b: dict[str, dict[str, Any]],
                 names: Sequence[str] | None = None) -> list[tuple[str | None, str | None]]:
    """Which heat rate of the baseline belongs to which of the comparison.

    The stored identifier of the load decides. Without a common identifier the same kind of
    load at the same place is the same target. A shared name comes last, and only so that both
    readings appear on one line: :func:`place_reason` still decides about the difference.
    A match counts only when it is the only one on both sides.
    ``names`` limits the list, in that order; the default is every heat rate, baseline first.
    """
    pairs: dict[str, str] = {}
    free = list(b)

    def take(test: Any) -> None:
        hits = {x: [y for y in free if test(a[x], b[y])] for x in a if x not in pairs}
        for x, found in hits.items():
            if len(found) == 1 and sum(found[0] in ys for ys in hits.values()) == 1:
                pairs[x] = found[0]
                free.remove(found[0])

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


def _shown(target: dict[str, Any] | None) -> dict[str, Any] | None:
    """A target for a reply: the members only decide, their coordinates are not passed on."""
    return target and {k: v for k, v in target.items() if k != "members"}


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
                    "role": (ta or tb or {}).get("role"), "baseline_target": _shown(ta),
                    "comparison_target": _shown(tb), "baseline": va, "comparison": vb,
                    **difference(va, vb, reason, scale)})
    return out


def heat_reading(res: Results, step: int = -1) -> dict[str, Any]:
    """Every stored heat rate of one step [W], with its target and the basis of the step."""
    return {"basis": basis(res, step), "targets": heat_targets(res),
            "heat_W": {n: float(res.heat_flow(n)[step]) for n in res.heat_flow_names}}


__all__ = ["PERCENT_LABEL", "RULES", "basis", "basis_reason", "difference", "heat_reading",
           "heat_rows", "heat_targets", "pair_targets", "place_reason"]
