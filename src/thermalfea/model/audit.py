"""Interface inventory, coverage audit, review exceptions and compiled readback (F11–F15, F25).

All inspection functions are Qt-free and gmsh-free. ``readback_assignments`` reads
independently from the instantiated ``CompiledProblem`` (mesh facets, elements, DOFs,
compiled terms and constraints) rather than echoing authored model inputs.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from typing import TYPE_CHECKING, Any

import numpy as np

from ..core.errors import ModelError
from ..core.mesh import Mesh
from ..physics.body_loads import HeatGenerationTerm, HeatPowerTerm, _BodyLoadTerm
from ..physics.contact import ContactTerm
from ..physics.prescribed import FixedTemperatureConstraint
from ..physics.radiation_ambient import RadiationAmbientTerm
from ..physics.surface_loads import (
    ConvectionTerm,
    FacetTerm,
    HeatFlowTerm,
    HeatFluxTerm,
)
from ..solver.terms import State
from .bcs import (
    Adiabatic,
    Convection,
    CorrelationConvection,
    FixedTemperature,
    RadiationAmbient,
)
from .identity import ensure_ids
from .model import Model

if TYPE_CHECKING:
    from ..geometry.builder import BuiltGeometry
    from ..solver.problem import CompiledProblem

CURVE_DIM, SURFACE_DIM = 1, 2
_TEMP_REFERENCE_BCS = (FixedTemperature, Convection, CorrelationConvection, RadiationAmbient)


# ------------------------------------------------------------------ scoped reviews (F15)


def record_review(
    model: Model,
    code: str,
    subject: str,
    reason: str,
    *,
    build_id: str | None = None,
    revision: int | None = None,
) -> dict[str, Any]:
    """Record a scoped engineering review/exception against a specific issue and revision."""
    if not code.strip() or not reason.strip():
        raise ModelError("a review exception requires both an issue code and a written reason")
    record = {
        "code": code.strip(),
        "subject": subject,
        "reason": reason.strip(),
        "build_id": build_id,
        "revision": revision,
    }
    model.reviews.append(record)
    ensure_ids(model)
    return record


def is_reviewed(
    model: Model,
    code: str,
    subject: str,
    *,
    build_id: str | None = None,
    revision: int | None = None,
) -> bool:
    """Return True if a matching scoped review covers ``(code, subject)`` on this build/revision."""
    for rev in model.reviews:
        if rev.get("code") != code:
            continue
        if rev.get("subject") not in (subject, "*"):
            continue
        if rev.get("build_id") is not None and build_id is not None and rev["build_id"] != build_id:
            continue
        if rev.get("revision") is not None and revision is not None and rev["revision"] != revision:
            continue
        return True
    return False


# ------------------------------------------------------------------ helpers


def _selection_tags(model: Model, built: BuiltGeometry, name: str) -> list[int]:
    report = built.selection_resolution.get(name)
    if report is not None:
        return list(report["tags"]) if report["state"] == "resolved" else []
    sel = model.selections.get(name)
    return list(sel.tags) if sel is not None else []


def _domain_owners(model: Model, built: BuiltGeometry) -> dict[int, dict[str, Any]]:
    """Map surface tag -> part_id, part_name, region_uid, thickness."""
    part_by_tag: dict[int, list[tuple[str, str]]] = defaultdict(list)
    for part in model.parts:
        tags: set[int] = set()
        for sref in part.selections:
            tags.update(_selection_tags(model, built, sref))
        for t in tags:
            part_by_tag[t].append((part.uid, part.name))

    reg_by_tag: dict[int, list[Any]] = defaultdict(list)
    for region in model.regions:
        for t in _selection_tags(model, built, region.selection):
            reg_by_tag[t].append(region)

    out: dict[int, dict[str, Any]] = {}
    for tag in built.surfaces:
        part = part_by_tag[tag][0] if len(part_by_tag[tag]) == 1 else None
        reg = reg_by_tag[tag][0] if len(reg_by_tag[tag]) == 1 else None
        thick = None
        if not model.axisymmetric and reg is not None:
            val = float(reg.thickness)
            if math.isfinite(val) and val > 0.0:
                thick = val
        out[tag] = {
            "part_id": part[0] if part else None,
            "part_name": part[1] if part else None,
            "region_uid": reg.uid if reg else None,
            "region_selection": reg.selection if reg else None,
            "thickness": thick,
        }
    return out


def _curve_area_for_domain(
    model: Model, curve: Any, domain_info: dict[str, Any]
) -> float | None:
    if model.axisymmetric:
        return float(curve.measure * math.tau * curve.center[0])
    thick = domain_info.get("thickness")
    return None if thick is None else float(curve.measure * thick)


# ------------------------------------------------------------------ F11 interface inventory


def interface_inventory(model: Model, built: BuiltGeometry) -> dict[str, Any]:
    """Derive the shared-boundary interface inventory from actual topology adjacency (F11, F12)."""
    ensure_ids(model)
    owners = _domain_owners(model, built)
    contacts_by_curve: dict[int, list[Any]] = defaultdict(list)
    for contact in model.contacts:
        for tag in _selection_tags(model, built, contact.selection):
            contacts_by_curve[int(tag)].append(contact)

    interfaces: list[dict[str, Any]] = []
    for edge in built.topology.boundaries:
        if len(edge.parents) < 2:
            continue
        sides = []
        for dom in edge.parents:
            dinfo = owners.get(dom, {})
            sides.append({
                "domain": dom,
                "part_id": dinfo.get("part_id"),
                "part_name": dinfo.get("part_name"),
                "region_uid": dinfo.get("region_uid"),
                "thickness": dinfo.get("thickness"),
                "area": _curve_area_for_domain(model, edge, dinfo),
                "area_unit": "m^2",
            })
        if len(sides) > 2:
            classification = "unsupported"
        else:
            p0, p1 = sides[0]["part_id"], sides[1]["part_id"]
            if p0 is None or p1 is None:
                classification = "shared_unowned"
            elif p0 == p1:
                classification = "partition"
            else:
                classification = "cross_part"

        thicks = [s["thickness"] for s in sides]
        unequal_thickness = (
            not model.axisymmetric
            and len(thicks) == 2
            and None not in thicks
            and not math.isclose(float(thicks[0]), float(thicks[1]), rel_tol=1e-12)
        )
        matched_contacts = contacts_by_curve.get(edge.tag, [])
        if classification == "unsupported":
            treatment = "unsupported"
        elif len(matched_contacts) > 1:
            treatment = "duplicate_contact"
        elif len(matched_contacts) == 1:
            treatment = "contact"
        else:
            treatment = "continuity"

        pair_key = (
            f"interface:{min(edge.parents)}-{max(edge.parents)}"
            if len(edge.parents) == 2
            else f"curve:{edge.tag}"
        )
        reviewed = is_reviewed(
            model, "unreviewed-continuity", pair_key, build_id=built.build_id
        ) or is_reviewed(
            model, "unreviewed-continuity", f"curve:{edge.tag}", build_id=built.build_id
        )
        interfaces.append({
            "curve": edge.tag,
            "subject": pair_key,
            "length": edge.measure,
            "classification": classification,
            "treatment": treatment,
            "sides": sides,
            "unequal_thickness": unequal_thickness,
            "contacts": [
                {
                    "name": c.name,
                    "uid": c.uid,
                    "legacy": bool(c.legacy),
                    "sides": list(c.sides),
                }
                for c in matched_contacts
            ],
            "reviewed": reviewed,
        })

    # Keep pre-fragment coincident disconnected candidates and unexpected merges distinct.
    from ..geometry.topology import _coincident_disconnected, _fragment_changes

    coincident = _coincident_disconnected(built.pre_fragment, built.diagonal)
    merges = [c for c in _fragment_changes(built) if c["state"] == "merged"]
    return {
        "build_id": built.build_id,
        "interfaces": interfaces,
        "partitions": [i for i in interfaces if i["classification"] == "partition"],
        "cross_part": [i for i in interfaces if i["classification"] == "cross_part"],
        "unsupported": [i for i in interfaces if i["classification"] == "unsupported"],
        "disconnected_candidates": coincident,
        "unexpected_merges": merges,
    }


# ------------------------------------------------------------------ F14 coverage & conflict audit


def _connected_components(built: BuiltGeometry) -> list[set[int]]:
    """Connected domain components joined by conformal shared boundaries."""
    adj: dict[int, set[int]] = {tag: set() for tag in built.surfaces}
    for edge in built.topology.boundaries:
        if len(edge.parents) >= 2:
            for a in edge.parents:
                for b in edge.parents:
                    if a != b and a in adj and b in adj:
                        adj[a].add(b)
    visited: set[int] = set()
    components: list[set[int]] = []
    for tag in sorted(adj):
        if tag in visited:
            continue
        comp: set[int] = set()
        q = deque([tag])
        visited.add(tag)
        while q:
            cur = q.popleft()
            comp.add(cur)
            for nxt in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        components.append(comp)
    return components


def _fixed_temp_conflicts(
    model: Model, built: BuiltGeometry, mesh: Mesh | None = None
) -> list[dict[str, Any]]:
    """Detect conflicting FixedTemperature constraints at shared vertices/DOFs (Decision 3)."""
    fixed_bcs = [
        (i, bc) for i, bc in enumerate(model.bcs)
        if bc.active and isinstance(bc, FixedTemperature)
    ]
    if len(fixed_bcs) < 2:
        return []

    sample_times = [0.0]
    if model.solution.kind == "transient" and model.solution.end_time > 0.0:
        sample_times.append(float(model.solution.end_time))

    conflicts: list[dict[str, Any]] = []
    if mesh is not None:
        # Check exact shared mesh DOFs (later BC wins in solver/problem.py).
        node_claims: dict[int, list[tuple[int, FixedTemperature]]] = defaultdict(list)
        for order_idx, bc in fixed_bcs:
            sel = model.selections.get(bc.selection)
            if sel is None:
                continue
            tags = _selection_tags(model, built, bc.selection)
            if sel.dim == 0:
                nodes = [mesh.point_nodes[t] for t in tags if t in mesh.point_nodes]
            else:
                chunks = [fb.conn.ravel() for fb in mesh.facets_on(tags)]
                nodes = np.unique(np.concatenate(chunks)).tolist() if chunks else []
            for n in set(nodes):
                node_claims[int(n)].append((order_idx, bc))
        for node, claims in sorted(node_claims.items()):
            if len(claims) < 2:
                continue
            xy = mesh.nodes[node]
            for t in sample_times:
                vals = [
                    float(bc.T(t=t, x=float(xy[0]), y=float(xy[1])))
                    for _, bc in claims
                ]
                if max(vals) - min(vals) > 1e-9:
                    winner = claims[-1][1].name
                    dims = [
                        model.selections[bc.selection].dim
                        for _, bc in claims
                        if bc.selection in model.selections
                    ]
                    conflicts.append({
                        "location_kind": "node",
                        "dof": node,
                        "coordinates": xy.tolist(),
                        "time": t,
                        "contributors": [bc.name for _, bc in claims],
                        "contributor_dims": dims,
                        "values_K": vals,
                        "winner": winner,
                    })
                    break
        return conflicts

    # Geometry-level shared vertex check before meshing.
    curve_map = {e.tag: e for e in built.topology.boundaries}
    point_map = {e.tag: e for e in built.topology.vertices}
    vertex_claims: dict[int, list[tuple[int, FixedTemperature]]] = defaultdict(list)
    for order_idx, bc in fixed_bcs:
        sel = model.selections.get(bc.selection)
        if sel is None:
            continue
        tags = _selection_tags(model, built, bc.selection)
        verts: set[int] = set()
        if sel.dim == 0:
            verts.update(tags)
        elif sel.dim == 1:
            for ctag in tags:
                if ctag in curve_map:
                    verts.update(curve_map[ctag].children)
        for v in verts:
            vertex_claims[v].append((order_idx, bc))
    for vtag, claims in sorted(vertex_claims.items()):
        if len(claims) < 2 or vtag not in point_map:
            continue
        pt = point_map[vtag].center
        for t in sample_times:
            vals = [float(bc.T(t=t, x=pt[0], y=pt[1])) for _, bc in claims]
            if max(vals) - min(vals) > 1e-9:
                dims = [
                    model.selections[bc.selection].dim
                    for _, bc in claims
                    if bc.selection in model.selections
                ]
                conflicts.append({
                    "location_kind": "vertex",
                    "vertex": vtag,
                    "coordinates": list(pt[:2]),
                    "time": t,
                    "contributors": [bc.name for _, bc in claims],
                    "contributor_dims": dims,
                    "values_K": vals,
                    "winner": claims[-1][1].name,
                })
                break
    return conflicts


def coverage_audit(
    model: Model, built: BuiltGeometry, mesh: Mesh | None = None
) -> dict[str, Any]:
    """Per-part and global audit of regions, exteriors, overlaps, conflicts & components (F14)."""
    ensure_ids(model)
    owners = _domain_owners(model, built)
    curve_bcs: dict[int, list[Any]] = defaultdict(list)
    curve_streams: dict[int, list[str]] = defaultdict(list)
    domain_temp_refs: dict[int, list[str]] = defaultdict(list)
    curve_map = {e.tag: e for e in built.topology.boundaries}

    for bc in model.bcs:
        if not bc.active:
            continue
        sel = model.selections.get(bc.selection)
        if sel is None:
            continue
        tags = _selection_tags(model, built, bc.selection)
        if sel.dim == CURVE_DIM:
            for ctag in tags:
                curve_bcs[ctag].append(bc)
                if isinstance(bc, _TEMP_REFERENCE_BCS) and ctag in curve_map:
                    for dom in curve_map[ctag].parents:
                        domain_temp_refs[dom].append(f"bc:{bc.name}")
        elif sel.dim == 0 and isinstance(bc, _TEMP_REFERENCE_BCS):
            for vtag in tags:
                for ctag in built.point_curves.get(vtag, ()):
                    if ctag in curve_map:
                        for dom in curve_map[ctag].parents:
                            domain_temp_refs[dom].append(f"bc:{bc.name}")

    for stream in model.streams:
        for w in stream.walls:
            for ctag in _selection_tags(model, built, w):
                curve_streams[ctag].append(stream.name)
                if ctag in curve_map:
                    for dom in curve_map[ctag].parents:
                        domain_temp_refs[dom].append(f"stream:{stream.name}")

    exteriors: list[dict[str, Any]] = []
    part_summary: dict[str, dict[str, Any]] = {}
    for part in model.parts:
        part_summary[part.uid] = {
            "part_id": part.uid,
            "part_name": part.name,
            "exterior_area_m2": 0.0,
            "explicit_insulation_area_m2": 0.0,
            "implicit_zero_flux_area_m2": 0.0,
            "loaded_area_m2": 0.0,
            "zero_axis_curves": [],
            "uncovered_curves": [],
            "additive_overlaps": [],
        }

    total_ext_area = 0.0
    total_explicit_insul = 0.0
    total_implicit_zero = 0.0
    total_loaded = 0.0
    additive_overlaps: list[dict[str, Any]] = []
    uncovered_exteriors: list[dict[str, Any]] = []

    for edge in built.topology.boundaries:
        if len(edge.parents) != 1:
            continue
        dom = edge.parents[0]
        dinfo = owners.get(dom, {})
        area = _curve_area_for_domain(model, edge, dinfo)
        zero_axis = (
            model.axisymmetric
            and edge.bounds_exact
            and abs(edge.bounds[0]) <= 1e-12
            and abs(edge.bounds[3]) <= 1e-12
        )
        bcs_here = curve_bcs.get(edge.tag, [])
        streams_here = curve_streams.get(edge.tag, [])
        adiabatic_here = [b.name for b in bcs_here if isinstance(b, Adiabatic)]
        active_loads = [b.name for b in bcs_here if not isinstance(b, Adiabatic)]
        contributors = [*active_loads, *[f"stream:{s}" for s in streams_here]]

        if zero_axis:
            classification = "symmetry_axis"
        elif contributors:
            classification = "loaded"
        elif adiabatic_here:
            classification = "explicit_insulation"
        else:
            classification = "implicit_zero_flux"

        reviewed = is_reviewed(
            model, "uncovered-exterior", f"curve:{edge.tag}", build_id=built.build_id
        )
        entry = {
            "curve": edge.tag,
            "domain": dom,
            "part_id": dinfo.get("part_id"),
            "part_name": dinfo.get("part_name"),
            "area": area,
            "area_unit": "m^2",
            "zero_axis_area": zero_axis,
            "classification": classification,
            "contributors": contributors,
            "adiabatic": adiabatic_here,
            "reviewed": reviewed,
        }
        exteriors.append(entry)

        # Count union area ONCE per curve (never multiplied by number of contributors!).
        a_val = area or 0.0
        total_ext_area += a_val
        p_rec = part_summary.get(dinfo.get("part_id") or "")
        if p_rec is not None:
            p_rec["exterior_area_m2"] += a_val

        if zero_axis:
            if p_rec is not None:
                p_rec["zero_axis_curves"].append(edge.tag)
        elif classification == "loaded":
            total_loaded += a_val
            if p_rec is not None:
                p_rec["loaded_area_m2"] += a_val
            if len(contributors) > 1:
                overlap = {
                    "curve": edge.tag,
                    "area": area,
                    "contributors": contributors,
                }
                additive_overlaps.append(overlap)
                if p_rec is not None:
                    p_rec["additive_overlaps"].append(overlap)
        elif classification == "explicit_insulation":
            total_explicit_insul += a_val
            if p_rec is not None:
                p_rec["explicit_insulation_area_m2"] += a_val
        else:
            total_implicit_zero += a_val
            uncovered_exteriors.append(entry)
            if p_rec is not None:
                p_rec["implicit_zero_flux_area_m2"] += a_val
                p_rec["uncovered_curves"].append(edge.tag)

    # Check connected thermal components for steady temperature reference!
    components = _connected_components(built)
    component_reports: list[dict[str, Any]] = []
    unanchored_components: list[dict[str, Any]] = []
    for idx, comp in enumerate(components):
        refs = sorted({r for d in comp for r in domain_temp_refs.get(d, ())})
        part_ids = sorted({owners[d]["part_id"] for d in comp if owners.get(d, {}).get("part_id")})
        rep = {
            "component": idx,
            "domains": sorted(comp),
            "parts": part_ids,
            "temperature_references": refs,
            "anchored": bool(refs),
        }
        component_reports.append(rep)
        if model.solution.kind == "steady" and not refs:
            unanchored_components.append(rep)

    conflicts = _fixed_temp_conflicts(model, built, mesh)
    interfaces = interface_inventory(model, built)
    return {
        "build_id": built.build_id,
        "global": {
            "exterior_area_m2": total_ext_area,
            "loaded_area_m2": total_loaded,
            "explicit_insulation_area_m2": total_explicit_insul,
            "implicit_zero_flux_area_m2": total_implicit_zero,
        },
        "parts": list(part_summary.values()),
        "exteriors": exteriors,
        "uncovered_exteriors": uncovered_exteriors,
        "additive_overlaps": additive_overlaps,
        "conflicting_temperatures": conflicts,
        "components": component_reports,
        "unanchored_components": unanchored_components,
        "interfaces": interfaces,
    }


# ------------------------------------------------------------------ F25 compiled readback


def _coords_summary(points: np.ndarray) -> dict[str, Any]:
    if points.size == 0:
        return {"bbox": None, "centroid": None}
    pts = points.reshape(-1, points.shape[-1])
    mins = pts.min(axis=0).tolist()
    maxs = pts.max(axis=0).tolist()
    centroid = pts.mean(axis=0).tolist()
    return {
        "bbox": [*mins, *maxs],
        "centroid": centroid,
        "x_min": float(mins[0]),
        "x_max": float(maxs[0]),
        "y_min": float(mins[1]),
        "y_max": float(maxs[1]),
    }


def _node_region_lookup(mesh: Mesh) -> dict[int, set[int]]:
    out: dict[int, set[int]] = {}
    for block in mesh.blocks:
        for row, reg in zip(block.conn, block.region, strict=True):
            r_int = int(reg)
            for n in row:
                out.setdefault(int(n), set()).add(r_int)
    return out


def _region_part_lookup(problem: CompiledProblem) -> dict[int, str | None]:
    model = problem.model
    if model is None:
        return {int(rid): None for rid in problem.regions}
    by_sel = {r.selection: (r.part_id or None) for r in model.regions}
    return {int(rid): by_sel.get(rdata.name) for rid, rdata in problem.regions.items()}


def readback_assignments(
    problem: CompiledProblem, *, t: float = 0.0
) -> dict[str, Any]:
    """Independently inspect effective assignments from the compiled problem (F25).

    Reads instantiated mesh blocks, facet batches, node coordinates, constraints,
    active terms, stream cells and split DOFs directly from ``problem`` rather than
    echoing the input ``Model``.
    """
    mesh = problem.mesh
    node_regs = _node_region_lookup(mesh)
    reg_part = _region_part_lookup(problem)
    u0 = np.full(problem.dofs.n_dofs, 300.0)
    zero_state = State(u=u0, u_prev=u0, t=float(t), dt=0.0, dofs=problem.dofs)

    # 1. Regions readback
    regions_rb: list[dict[str, Any]] = []
    for rid, rdata in sorted(problem.regions.items()):
        coords_list = []
        n_elems = 0
        for block in mesh.blocks:
            mask = block.region == rid
            if mask.any():
                n_elems += int(mask.sum())
                coords_list.append(mesh.nodes[block.conn[mask].ravel()])
        pts = np.concatenate(coords_list, axis=0) if coords_list else np.empty((0, mesh.dim))
        regions_rb.append({
            "region_id": int(rid),
            "selection": rdata.name,
            "part_id": reg_part.get(int(rid)),
            "material": rdata.material.name,
            "k_300K": float(rdata.material.k(T=300.0)),
            "thickness": None if mesh.axisymmetric else float(rdata.thickness),
            "element_count": n_elems,
            **_coords_summary(pts),
        })

    # 2. Active compiled terms (surface loads, body loads, contacts, streams)
    loads_rb: list[dict[str, Any]] = []
    contacts_rb: list[dict[str, Any]] = []
    streams_rb: list[dict[str, Any]] = []

    for term in problem.terms:
        if isinstance(term, ContactTerm):
            pts = np.concatenate(
                [b.geom.xgp.reshape(-1, mesh.dim) for b, _ in term._sides], axis=0
            )
            area = float(sum((b.g * b.geom.dS).sum() for b, _ in term._sides))
            n_facets = sum(b.conn.shape[0] for b, _ in term._sides)
            near_dofs = np.unique(np.concatenate([b.dofs.ravel() for b, _ in term._sides]))
            far_dofs = np.unique(np.concatenate([far.ravel() for _, far in term._sides]))
            split_ok = not bool(np.intersect1d(near_dofs, far_dofs).size)
            contacts_rb.append({
                "name": term.name,
                "facet_count": n_facets,
                "area_m2": area,
                "near_dof_count": int(near_dofs.size),
                "far_dof_count": int(far_dofs.size),
                "split_dofs_distinct": split_ok,
                "observed_region_pairs": [list(p) for p in term._observed_pairs],
                "association": term.association(),
                "conductance_t": float(term.h(t=t)) if not term.h.depends_on_position else None,
                **_coords_summary(pts),
            })
            continue

        if isinstance(term, FacetTerm):
            batches = term._batches
            if not batches:
                continue
            pts = np.concatenate(
                [mesh.nodes[b.conn.ravel()] for b in batches], axis=0
            )
            parent_regs = sorted({
                r
                for b in batches
                for row in b.conn
                for r in set.intersection(*(node_regs.get(int(n), set()) for n in row))
            })
            part_ids = sorted({reg_part[r] for r in parent_regs if reg_part.get(r)})
            area = term.area()
            entry: dict[str, Any] = {
                "name": term.name,
                "kind": type(term).__name__,
                "facet_count": sum(b.conn.shape[0] for b in batches),
                "region_ids": parent_regs,
                "owners": part_ids,
                "owner": part_ids[0] if len(part_ids) == 1 else None,
                "area_m2": area,
                **_coords_summary(pts),
            }
            if isinstance(term, HeatFlowTerm):
                entry["basis"] = "W"
                pwr = term.boundary_heat(zero_state)
                entry["integrated_power_W"] = pwr
                entry["effective_flux_W_m2"] = pwr / area if area > 0 else 0.0
            elif isinstance(term, HeatFluxTerm):
                entry["basis"] = "W/m^2"
                if not term.q.depends_on_T:
                    entry["integrated_power_W"] = term.boundary_heat(zero_state)
            elif isinstance(term, ConvectionTerm):
                entry["basis"] = "convection"
                h_fn = getattr(term, "h", None)
                if h_fn is not None and not h_fn.depends_on_T and not h_fn.depends_on_position:
                    entry["h_W_m2K"] = float(h_fn(t=t))
                t_inf = getattr(term, "T_inf", None)
                if t_inf is not None and not t_inf.depends_on_position:
                    entry["T_inf_K"] = float(t_inf(t=t))
            elif isinstance(term, RadiationAmbientTerm):
                entry["basis"] = "radiation"
                if not term.T_inf.depends_on_position:
                    entry["T_inf_K"] = float(term.T_inf(t=t))
            else:
                entry["basis"] = "facet_law"
            loads_rb.append(entry)
            continue

        if isinstance(term, _BodyLoadTerm):
            batches = term._batches
            if not batches:
                continue
            pts = np.concatenate(
                [mesh.nodes[b.conn.ravel()] for b in batches], axis=0
            )
            vol = float(sum((b.g * b.geom.dV).sum() for b in batches))
            entry = {
                "name": term.name,
                "kind": type(term).__name__,
                "element_count": sum(b.conn.shape[0] for b in batches),
                "volume_m3": vol,
                **_coords_summary(pts),
            }
            if isinstance(term, HeatPowerTerm):
                entry["basis"] = "W"
                entry["integrated_power_W"] = term.boundary_heat(zero_state)
                entry["effective_generation_W_m3"] = (
                    entry["integrated_power_W"] / vol if vol > 0 else 0.0
                )
            elif isinstance(term, HeatGenerationTerm):
                entry["basis"] = "W/m^3"
                if not term.Q.depends_on_T:
                    entry["integrated_power_W"] = term.boundary_heat(zero_state)
            loads_rb.append(entry)
            continue

        # Stream terms (avoid circular top-level import by checking class attributes)
        if hasattr(term, "stream") and hasattr(term, "fluid_dofs"):
            stream_obj = term.stream
            wall_batches = getattr(term, "_batches", [])
            pts = (
                np.concatenate([mesh.nodes[b.conn.ravel()] for b in wall_batches], axis=0)
                if wall_batches
                else np.empty((0, mesh.dim))
            )
            s_nodes = getattr(term, "s_nodes", None)
            streams_rb.append({
                "name": term.name,
                "mode": stream_obj.mode,
                "inlet_dof": int(term.fluid_dofs[0]) if len(term.fluid_dofs) else None,
                "n_fluid_dofs": int(len(term.fluid_dofs)),
                "s_range": (
                    [float(s_nodes[0]), float(s_nodes[-1])]
                    if s_nodes is not None and len(s_nodes)
                    else None
                ),
                "inlet_coords": list(stream_obj.path[0]) if stream_obj.path else None,
                "facet_count": sum(b.conn.shape[0] for b in wall_batches),
                **_coords_summary(pts),
            })

    # 3. Constraints readback (FixedTemperature)
    for con in problem.constraints:
        if isinstance(con, FixedTemperatureConstraint):
            dofs, vals = con.values(t)
            node_set = set(int(n) for n in con.nodes)
            regs = sorted({
                int(block.region[i])
                for block in mesh.blocks
                for i, row in enumerate(block.conn)
                if any(int(n) in node_set for n in row)
            })
            part_ids = sorted({reg_part[r] for r in regs if reg_part.get(r)})
            loads_rb.append({
                "name": con.name,
                "kind": "FixedTemperatureConstraint",
                "basis": "K",
                "node_count": int(con.nodes.size),
                "dof_count": int(dofs.size),
                "region_ids": regs,
                "owners": part_ids,
                "owner": part_ids[0] if len(part_ids) == 1 else None,
                "T_min_K": float(vals.min()) if vals.size else None,
                "T_max_K": float(vals.max()) if vals.size else None,
                **_coords_summary(con._coords),
            })

    return {
        "regions": regions_rb,
        "loads": loads_rb,
        "contacts": contacts_rb,
        "streams": streams_rb,
    }


def check_readback(
    readback: dict[str, Any],
    expectations: list[dict[str, Any]],
    *,
    strict: bool = False,
) -> list[dict[str, Any]]:
    """Compare independently read compiled support against declared expectations (F25, T11)."""
    findings: list[dict[str, Any]] = []
    by_kind = {
        "load": {r["name"]: r for r in readback.get("loads", [])},
        "contact": {r["name"]: r for r in readback.get("contacts", [])},
        "stream": {r["name"]: r for r in readback.get("streams", [])},
        "region": {r["selection"]: r for r in readback.get("regions", [])},
    }

    for exp in expectations:
        kind = str(exp.get("kind", "load"))
        target = str(exp.get("target", exp.get("name", "")))
        tol = float(exp.get("tolerance", 1e-6))
        rel_tol = float(exp.get("rel_tol", 1e-6))
        required = bool(exp.get("required", True))
        sev = "error" if (strict or required) else "warning"

        observed = by_kind.get(kind, {}).get(target)
        if observed is None:
            findings.append({
                "severity": sev,
                "code": "readback-missing",
                "kind": kind,
                "name": target,
                "message": f"compiled {kind} {target!r} is missing from the compiled problem",
                "expected": target,
                "observed": None,
            })
            continue

        if "owner" in exp and exp["owner"] is not None:
            want = str(exp["owner"])
            got = observed.get("owners", [])
            if want not in got:
                findings.append({
                    "severity": sev,
                    "code": "readback-owner-mismatch",
                    "kind": kind,
                    "name": target,
                    "message": (
                        f"compiled {kind} {target!r} is attached to owner(s) {got}, "
                        f"expected {want!r}"
                    ),
                    "expected": want,
                    "observed": got,
                })

        for axis_key, field_min, field_max in (
            ("x", "x_min", "x_max"),
            ("y", "y_min", "y_max"),
        ):
            if axis_key in exp and exp[axis_key] is not None:
                lo, hi = exp[axis_key]
                got_min, got_max = observed.get(field_min), observed.get(field_max)
                if got_min is None or got_max is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled {kind} {target!r} has unavailable {axis_key} bounds",
                    })
                elif (lo is not None and got_min < float(lo) - tol) or (
                    hi is not None and got_max > float(hi) + tol
                ):
                    findings.append({
                        "severity": sev,
                        "code": "readback-location-mismatch",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"compiled {kind} {target!r} has {axis_key} support "
                            f"[{got_min:g}, {got_max:g}] m, outside expected [{lo}, {hi}] m"
                        ),
                        "expected": [lo, hi],
                        "observed": [got_min, got_max],
                        "unit": "m",
                    })

        for bound_key, obs_key in (
            ("min_x", "x_min"),
            ("max_x", "x_max"),
            ("min_y", "y_min"),
            ("max_y", "y_max"),
        ):
            if bound_key in exp and exp[bound_key] is not None:
                want = float(exp[bound_key])
                got = observed.get(obs_key)
                if got is None or abs(float(got) - want) > tol:
                    findings.append({
                        "severity": sev,
                        "code": "readback-location-mismatch",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"compiled {kind} {target!r} has {obs_key}={got}, "
                            f"expected {want:g} m (±{tol:g})"
                        ),
                        "expected": want,
                        "observed": got,
                        "unit": "m",
                    })

        if "area" in exp and exp["area"] is not None:
            want = float(exp["area"])
            got = observed.get("area_m2")
            if got is None or not math.isclose(float(got), want, rel_tol=rel_tol, abs_tol=tol):
                findings.append({
                    "severity": sev,
                    "code": "readback-area-mismatch",
                    "kind": kind,
                    "name": target,
                    "message": (
                        f"compiled {kind} {target!r} active area is {got} m^2, "
                        f"expected {want:g} m^2"
                    ),
                    "expected": want,
                    "observed": got,
                    "unit": "m^2",
                })

        if "power_W" in exp and exp["power_W"] is not None:
            want = float(exp["power_W"])
            got = observed.get("integrated_power_W")
            if got is None or not math.isclose(float(got), want, rel_tol=rel_tol, abs_tol=tol):
                findings.append({
                    "severity": sev,
                    "code": "readback-power-mismatch",
                    "kind": kind,
                    "name": target,
                    "message": (
                        f"compiled {kind} {target!r} integrates {got} W, expected {want:g} W"
                    ),
                    "expected": want,
                    "observed": got,
                    "unit": "W",
                })

        if exp.get("require_split_dofs") and kind == "contact":
            if not observed.get("split_dofs_distinct"):
                findings.append({
                    "severity": sev,
                    "code": "readback-unsplit-contact",
                    "kind": kind,
                    "name": target,
                    "message": f"compiled contact {target!r} does not have distinct split DOFs",
                })

    return findings
