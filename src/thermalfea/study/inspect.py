"""Compact engineering summaries of a model and its geometry (A04, A09, A10, A31).

Summaries carry names, owners, physical areas and volumes, units, sources and *highlight
handles* (``{"dim": 1, "tags": [...], "build_id": ...}``) that the desktop uses to show a target.
They never include meshes or result arrays; large listings are paginated.
"""

from __future__ import annotations

from typing import Any

from ..core.functions import Constant
from ..model.model import Model
from .build import part_name

_BC_VALUES = {"FixedTemperature": ("T", "K"), "HeatFlux": ("q", "W/m^2"),
              "HeatFlow": ("P", "W"), "Convection": ("h", "W/(m^2 K)")}


def _fn(value: Any) -> Any:
    if isinstance(value, Constant):
        return float(value.value)
    if value is None:
        return None
    return {"function": type(value).__name__, "text": str(getattr(value, "text", value))}


def model_summary(model: Model) -> dict[str, Any]:
    """Parts, materials, loads, contacts, streams, parameters and outputs in SI with units."""
    region_of = {r.selection: r for r in model.regions}
    parts = []
    for p in model.parts:
        regs = [region_of[s] for s in p.selections if s in region_of]
        mats = sorted({r.material for r in regs})
        parts.append({
            "name": p.name,
            "materials": mats,
            "conductivity_W_mK": {m: _fn(model.materials[m].k) for m in mats
                                  if m in model.materials},
            "thickness_m": None if model.axisymmetric else sorted({r.thickness for r in regs}),
        })
    loads = []
    for bc in model.bcs:
        kind = type(bc).__name__
        entry: dict[str, Any] = {"name": bc.name, "kind": kind, "target": bc.selection,
                                 "active": bc.active}
        if kind in _BC_VALUES:
            attr, unit = _BC_VALUES[kind]
            entry["value"] = _fn(getattr(bc, attr))
            entry["unit"] = unit
            if kind == "HeatFlow":
                entry["meaning"] = "total heat flow over the whole target [W]"
            elif kind == "HeatFlux":
                entry["meaning"] = "distributed heat flux per unit area [W/m^2]"
        if kind == "Convection":
            entry["ambient_K"] = _fn(bc.T_inf)
        loads.append(entry)
    contacts = [{
        "name": c.name, "target": c.selection,
        "between": [part_name(model, s) for s in c.sides],
        "conductance": _fn(c.conductance), "unit": "W/(m^2 K)",
        "treatment": "finite contact conductance (temperature jump allowed)",
    } for c in model.contacts]
    streams = [{
        "name": s.name, "fluid": s.fluid, "walls": list(s.walls),
        "mass_flow_kg_s": _fn(s.mass_flow), "inlet_K": _fn(s.T_inlet),
        "film_override_W_m2K": _fn(s.h_override), "path": s.path,
        "flow_area_m2": s.flow_area, "wetted_perimeter_m": s.wetted_perimeter,
    } for s in model.streams]
    return {
        "name": model.name,
        "analysis": model.analysis,
        "dimension_note": ("x is the radius; heat flows are for the full 360-degree ring"
                           if model.axisymmetric else
                           "planar: heat flows are for the stated out-of-plane thickness"),
        "units": "SI (K, m, W) unless stated",
        "parts": parts,
        "loads": loads,
        "contacts": contacts,
        "streams": streams,
        "parameters": {k: {kk: v.get(kk) for kk in ("unit", "default", "expression", "min",
                                                     "max") if v.get(kk) is not None}
                       for k, v in (model.parameters or {}).items()},
        "configurations": sorted((model.configurations or {}).keys()),
        "requests": [r.get("name") for r in model.requests],
        "criteria": [{k: c.get(k) for k in ("name", "request", "operator", "limit", "unit")}
                     for c in model.criteria],
        "mesh_size_m": model.mesh_settings.global_size,
        "solution": model.solution.kind,
    }


def _boundary_index(facts: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {int(b["tag"]): b for b in facts["boundaries"]}


def _extent(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not entries:
        return None
    xs = [v for b in entries for v in (b["bounds"][0], b["bounds"][3])]
    ys = [v for b in entries for v in (b["bounds"][1], b["bounds"][4])]
    return {"x_m": [min(xs), max(xs)], "y_m": [min(ys), max(ys)]}


def assignments_on(model: Model, dim: int, tags: list[int], *, exclude: str | None = None
                   ) -> list[dict[str, Any]]:
    """Loads and contacts already assigned to any of these entities (overlap detection)."""
    out = []
    for item in [*model.bcs, *model.contacts]:
        if item.name == exclude or not getattr(item, "active", True):
            continue
        sel = model.selections.get(item.selection)
        if sel is None or sel.dim != dim:
            continue
        shared = sorted(set(sel.tags) & set(tags))
        if shared:
            out.append({"name": item.name, "kind": type(item).__name__,
                        "shared_members": len(shared)})
    return out


def target_facts(model: Model, built: Any, selection: str) -> dict[str, Any]:
    """Members, owners, physical area, extent, checks and uses of one selection."""
    from .. import api

    prev = api.preview_selection(model, built, selection)
    facts = api.inspect_geometry(model, built)
    index = _boundary_index(facts)
    entries = [index[t] for t in prev["tags"] if t in index] if prev["dim"] == 1 else []
    adjacent = sorted({
        s.get("part_name") or "unowned" for b in entries for s in b.get("sides", [])
    })
    return {
        "selection": selection,
        "state": prev["state"],
        "members": len(prev["tags"]),
        "owners": prev.get("owner_names", []),
        "adjacent_parts": adjacent,
        "kind": ("shared interface" if any(len(b.get("domains", [])) > 1 for b in entries)
                 else "exterior boundary") if entries else "domain",
        "physical_area": prev.get("physical_area"),
        "physical_volume": prev.get("physical_volume"),
        "geometric_measure": prev.get("geometric_measure"),
        "extent": _extent(entries),
        "reasons": {str(k): v for k, v in prev.get("reasons", {}).items()},
        "checks": [c for c in prev.get("checks", [])],
        "used_by": [str(u) for u in prev.get("uses", [])],
        "issues": prev.get("issues", []),
        "highlight": {"dim": prev["dim"], "tags": list(prev["tags"]),
                      "build_id": prev.get("build_id"),
                      "side_markers": side_markers(facts, entries)},
        "already_assigned": assignments_on(model, prev["dim"], list(prev["tags"]),
                                           exclude=_user_of(model, selection)),
    }


def side_markers(facts: dict[str, Any], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One labelled point per side of a shared boundary, just inside each owning domain (A10).

    The point lies on the segment from the boundary's midpoint toward the domain's centre, at
    a fraction of the way that keeps it close to the interface.
    """
    centres = {int(d["tag"]): d["center"] for d in facts["domains"]}
    out: list[dict[str, Any]] = []
    for b in entries:
        if len(b.get("domains", [])) < 2:
            continue
        mx = 0.5 * (b["bounds"][0] + b["bounds"][3])
        my = 0.5 * (b["bounds"][1] + b["bounds"][4])
        for side in b.get("sides", []):
            c = centres.get(int(side["domain"]))
            if c is None:
                continue
            out.append({"part": side.get("part_name") or "unowned", "curve": int(b["tag"]),
                        "x": mx + 0.35 * (c[0] - mx), "y": my + 0.35 * (c[1] - my),
                        "area_m2": side.get("area")})
    return out


def _user_of(model: Model, selection: str) -> str | None:
    for item in [*model.bcs, *model.contacts]:
        if item.selection == selection:
            return item.name
    return None


def boundary_inventory(
    model: Model, built: Any, *, part: str | None = None, kind: str | None = None,
    offset: int = 0, limit: int = 50,
) -> dict[str, Any]:
    """Boundary entities with owners, physical area and current assignments (paginated)."""
    from .. import api

    facts = api.inspect_geometry(model, built)
    assigned: dict[int, list[str]] = {}
    for item in [*model.bcs, *model.contacts]:
        sel = model.selections.get(item.selection)
        for t in (sel.tags if sel else []):
            assigned.setdefault(int(t), []).append(item.name)
    rows = []
    for b in facts["boundaries"]:
        owners = [s.get("part_name") or "unowned" for s in b.get("sides", [])]
        shared = len(b.get("domains", [])) > 1
        if part is not None and part not in owners:
            continue
        if kind == "exterior" and shared or kind == "shared" and not shared:
            continue
        area = sum(float(s["area"]) for s in b.get("sides", [])[:1] if s.get("area"))
        rows.append({
            "handle": {"dim": 1, "tags": [int(b["tag"])], "build_id": facts["build_id"]},
            "kind": "shared" if shared else "exterior",
            "owners": owners,
            "length_m": b["measure"],
            "physical_area_m2": area,
            "extent": _extent([b]),
            "assigned": assigned.get(int(b["tag"]), []),
        })
    page = rows[offset: offset + limit]
    return {"total": len(rows), "offset": offset, "items": page,
            "next_offset": offset + limit if offset + limit < len(rows) else None}


def contact_candidates(model: Model, built: Any, *, parts: list[str] | None = None
                       ) -> list[dict[str, Any]]:
    """Existing contacts (optionally restricted to a part pair) with location and area."""
    out = []
    for c in model.contacts:
        names = [part_name(model, s) for s in c.sides]
        if parts and sorted(names) != sorted(parts):
            continue
        facts = target_facts(model, built, c.selection)
        out.append({
            "contact": c.name,
            "between": names,
            "conductance_W_m2K": _fn(c.conductance),
            "physical_area": facts["physical_area"],
            "extent": facts["extent"],
            "owners": facts["owners"],
            "highlight": facts["highlight"],
        })
    return out
