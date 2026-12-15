"""Interface inventory, coverage audit, review exceptions and compiled readback (F11–F15, F25).

All inspection functions are Qt-free and gmsh-free. ``readback_assignments`` reads
independently from the instantiated ``CompiledProblem`` (mesh facets, elements, DOFs,
compiled terms and constraints) rather than echoing authored model inputs.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict, deque
from typing import TYPE_CHECKING, Any

import numpy as np

from ..core.errors import ModelError
from ..core.mesh import Mesh
from ..physics.body_loads import HeatGenerationTerm, HeatPowerTerm, _BodyLoadTerm
from ..physics.contact import ContactTerm
from ..physics.kernel import facet_geometry, gfactor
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
from .serialize import to_json

if TYPE_CHECKING:
    from ..geometry.builder import BuiltGeometry
    from ..solver.problem import CompiledProblem

CURVE_DIM, SURFACE_DIM = 1, 2
_TEMP_REFERENCE_BCS = (FixedTemperature, Convection, CorrelationConvection, RadiationAmbient)


# ------------------------------------------------------------------ scoped reviews (F15, CR-04)

_REVIEW_IGNORED_TOP_KEYS = frozenset({
    "reviews",
    "requests",
    "criteria",
    "result_items",
    "display_units",
    "name",
    "template",
})


def review_fingerprint(model: Model) -> str:
    """Deterministic digest of engineering model state excluding review/presentation fields.

    Recording a review or changing display units, output requests, or labels does not
    change this fingerprint, whereas modifying geometry, materials, regions, thicknesses,
    BCs, contacts, streams, parameters, or part membership changes it so obsolete
    approvals automatically expire even on an unchanged ``build_id``.
    """
    payload = to_json(model)
    filtered = {k: v for k, v in payload.items() if k not in _REVIEW_IGNORED_TOP_KEYS}
    # Ignore pure display labels on parts while retaining part UIDs and domain selections.
    if isinstance(filtered.get("parts"), list):
        filtered["parts"] = [
            {k: v for k, v in p.items() if k != "name"} if isinstance(p, dict) else p
            for p in filtered["parts"]
        ]
    raw = json.dumps(filtered, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def record_review(
    model: Model,
    code: str,
    subject: str,
    reason: str,
    *,
    build_id: str | None = None,
    revision: int | None = None,
    fingerprint: str | None = None,
    unscoped: bool = False,
) -> dict[str, Any]:
    """Record a scoped engineering review/exception against a specific issue and state.

    By default (``unscoped=False``), when no explicit integer ``revision`` or
    ``fingerprint`` is provided, the current :func:`review_fingerprint` of ``model``
    is stored so the approval survives save/reopen and unrelated display edits while
    expiring automatically after relevant engineering edits. Pass ``unscoped=True`` to
    explicitly record an unscoped review (which must also omit ``build_id`` and
    ``revision``).
    """
    if not code.strip() or not reason.strip():
        raise ModelError("a review exception requires both an issue code and a written reason")
    if unscoped:
        eff_build = None
        eff_rev = None
        eff_fp = None
    else:
        eff_build = build_id
        eff_rev = revision
        eff_fp = (
            fingerprint
            if fingerprint is not None
            else (None if revision is not None else review_fingerprint(model))
        )
    record = {
        "code": code.strip(),
        "subject": subject,
        "reason": reason.strip(),
        "build_id": eff_build,
        "revision": eff_rev,
        "fingerprint": eff_fp,
    }
    model.reviews.append(record)
    ensure_ids(model)
    return record


def is_reviewed(
    model: Any,
    code: str,
    subject: str,
    *,
    build_id: str | None = None,
    revision: int | None = None,
    fingerprint: str | None = None,
) -> bool:
    """Return True if a matching review covers ``(code, subject)`` and satisfies every scope.

    Every non-``None`` scope stored on a review (``build_id``, ``revision``, ``fingerprint``)
    must match the caller-supplied evidence; missing context never satisfies a declared
    scope restriction. Wildcard ``subject == "*"`` matches any subject for the same code.
    """
    eff_fp: str | None = fingerprint
    fp_computed = fingerprint is not None
    for rev in getattr(model, "reviews", ()) or ():
        if rev.get("code") != code:
            continue
        if rev.get("subject") not in (subject, "*"):
            continue
        if rev.get("build_id") is not None and rev["build_id"] != build_id:
            continue
        if rev.get("revision") is not None and rev["revision"] != revision:
            continue
        if rev.get("fingerprint") is not None:
            if not fp_computed:
                eff_fp = review_fingerprint(model) if isinstance(model, Model) else None
                fp_computed = True
            if rev["fingerprint"] != eff_fp:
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


def interface_inventory(
    model: Model, built: BuiltGeometry, *, revision: int | None = None
) -> dict[str, Any]:
    """Derive the shared-boundary interface inventory from actual topology adjacency (F11, F12)."""
    ensure_ids(model)
    fp = review_fingerprint(model)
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
            model,
            "unreviewed-continuity",
            pair_key,
            build_id=built.build_id,
            revision=revision,
            fingerprint=fp,
        ) or is_reviewed(
            model,
            "unreviewed-continuity",
            f"curve:{edge.tag}",
            build_id=built.build_id,
            revision=revision,
            fingerprint=fp,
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
    model: Model,
    built: BuiltGeometry,
    mesh: Mesh | None = None,
    *,
    revision: int | None = None,
) -> dict[str, Any]:
    """Per-part and global audit of regions, exteriors, overlaps, conflicts & components (F14)."""
    ensure_ids(model)
    fp = review_fingerprint(model)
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
            model,
            "uncovered-exterior",
            f"curve:{edge.tag}",
            build_id=built.build_id,
            revision=revision,
            fingerprint=fp,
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
    interfaces = interface_inventory(model, built, revision=revision)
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


def mesh_coverage_audit(
    model: Model, mesh: Mesh, *, revision: int | None = None
) -> dict[str, Any]:
    """Mesh-backed interface and exterior audit when ``built`` is unavailable (CR-01).

    Derives boundary adjacency, planar/axisymmetric side areas, contact treatments,
    exterior coverage, and connected thermal components directly from ``mesh`` blocks
    and facets without touching the geometry kernel.
    """
    ensure_ids(model)
    fp = review_fingerprint(model)

    # Map region id -> owner info using stored selection tags.
    all_regions = sorted({int(r) for block in mesh.blocks for r in np.unique(block.region)})
    owners: dict[int, dict[str, Any]] = {
        rid: {"part_id": None, "part_name": None, "region_uid": None, "thickness": None}
        for rid in all_regions
    }
    for part in model.parts:
        for sname in part.selections:
            tags = all_regions if sname == "all" else list(
                getattr(model.selections.get(sname), "tags", ())
            )
            for t in tags:
                if int(t) in owners:
                    owners[int(t)]["part_id"] = part.uid
                    owners[int(t)]["part_name"] = part.name
    for reg in model.regions:
        tags = all_regions if reg.selection == "all" else list(
            getattr(model.selections.get(reg.selection), "tags", ())
        )
        for t in tags:
            if int(t) in owners:
                owners[int(t)]["region_uid"] = reg.uid
                owners[int(t)]["thickness"] = float(reg.thickness)
                if owners[int(t)]["part_id"] is None and reg.part_id:
                    owners[int(t)]["part_id"] = reg.part_id
                    p = next((pt for pt in model.parts if pt.uid == reg.part_id), None)
                    owners[int(t)]["part_name"] = p.name if p is not None else reg.selection

    node_regs = _node_region_lookup(mesh)
    entity_regions: dict[int, set[int]] = defaultdict(set)
    entity_geom_len: dict[int, float] = defaultdict(float)
    entity_axis_area: dict[int, float] = defaultdict(float)
    entity_zero_axis: dict[int, bool] = {}

    for fb in mesh.facets:
        coords = mesh.nodes[fb.conn]
        fg = facet_geometry(fb, mesh.nodes)
        dS = fg.dS
        g_axis = (
            gfactor(fg.xgp, True, 1.0, mesh.dim) if mesh.axisymmetric else None
        )
        for i, ent in enumerate(fb.entity):
            etag = int(ent)
            row = fb.conn[i]
            shared = set.intersection(*(node_regs.get(int(n), set()) for n in row))
            entity_regions[etag].update(shared)
            entity_geom_len[etag] += float(dS[i].sum())
            if g_axis is not None:
                entity_axis_area[etag] += float((g_axis[i] * dS[i]).sum())
            r_vals = coords[i, :, 0]
            is_zero = bool(mesh.axisymmetric and np.all(np.abs(r_vals) <= 1e-12))
            entity_zero_axis[etag] = entity_zero_axis.get(etag, True) and is_zero

    contacts_by_curve: dict[int, list[Any]] = defaultdict(list)
    for contact in model.contacts:
        sel = model.selections.get(contact.selection)
        if sel is not None:
            for tag in sel.tags:
                contacts_by_curve[int(tag)].append(contact)

    curve_bcs: dict[int, list[Any]] = defaultdict(list)
    curve_streams: dict[int, list[str]] = defaultdict(list)
    domain_temp_refs: dict[int, list[str]] = defaultdict(list)
    for bc in model.bcs:
        if not bc.active:
            continue
        sel = model.selections.get(bc.selection)
        if sel is None:
            continue
        if sel.dim == CURVE_DIM:
            for t in sel.tags:
                curve_bcs[int(t)].append(bc)
                if isinstance(bc, _TEMP_REFERENCE_BCS):
                    for rid in entity_regions.get(int(t), ()):
                        domain_temp_refs[rid].append(bc.name)
        elif sel.dim == 0 and isinstance(bc, FixedTemperature):
            for n in mesh.point_nodes.values():
                for rid in node_regs.get(int(n), ()):
                    domain_temp_refs[rid].append(bc.name)
    for stream in model.streams:
        for wname in stream.walls:
            sel = model.selections.get(wname)
            if sel is None:
                continue
            for t in sel.tags:
                curve_streams[int(t)].append(stream.name)
                for rid in entity_regions.get(int(t), ()):
                    domain_temp_refs[rid].append(f"stream:{stream.name}")

    interfaces_list: list[dict[str, Any]] = []
    exteriors: list[dict[str, Any]] = []
    uncovered_exteriors: list[dict[str, Any]] = []
    total_ext = total_loaded = total_insul = total_implicit = 0.0

    for etag in sorted(entity_regions):
        parents = sorted(entity_regions[etag])
        length = entity_geom_len[etag]
        if len(parents) >= 2:
            sides = []
            for dom in parents:
                dinfo = owners.get(dom, {})
                thick = dinfo.get("thickness")
                area = (
                    entity_axis_area[etag]
                    if mesh.axisymmetric
                    else (length * float(thick) if thick is not None else None)
                )
                sides.append({
                    "domain": dom,
                    "part_id": dinfo.get("part_id"),
                    "part_name": dinfo.get("part_name"),
                    "region_uid": dinfo.get("region_uid"),
                    "thickness": thick,
                    "area": area,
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
            unequal = (
                not mesh.axisymmetric
                and len(thicks) == 2
                and None not in thicks
                and not math.isclose(float(thicks[0]), float(thicks[1]), rel_tol=1e-12)
            )
            matched = contacts_by_curve.get(etag, [])
            if classification == "unsupported":
                treatment = "unsupported"
            elif len(matched) > 1:
                treatment = "duplicate_contact"
            elif len(matched) == 1:
                treatment = "contact"
            else:
                treatment = "continuity"
            pair_key = (
                f"interface:{min(parents)}-{max(parents)}"
                if len(parents) == 2
                else f"curve:{etag}"
            )
            reviewed = is_reviewed(
                model, "unreviewed-continuity", pair_key, revision=revision, fingerprint=fp
            ) or is_reviewed(
                model, "unreviewed-continuity", f"curve:{etag}", revision=revision, fingerprint=fp
            )
            interfaces_list.append({
                "curve": etag,
                "subject": pair_key,
                "length": length,
                "classification": classification,
                "treatment": treatment,
                "sides": sides,
                "unequal_thickness": unequal,
                "contacts": [
                    {
                        "name": c.name,
                        "uid": c.uid,
                        "legacy": bool(c.legacy),
                        "sides": list(c.sides),
                    }
                    for c in matched
                ],
                "reviewed": reviewed,
            })
        elif len(parents) == 1:
            dom = parents[0]
            dinfo = owners.get(dom, {})
            thick = dinfo.get("thickness")
            area = (
                entity_axis_area[etag]
                if mesh.axisymmetric
                else (length * float(thick) if thick is not None else None)
            )
            zero_axis = entity_zero_axis.get(etag, False)
            bcs_here = curve_bcs.get(etag, [])
            streams_here = curve_streams.get(etag, [])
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
                model, "uncovered-exterior", f"curve:{etag}", revision=revision, fingerprint=fp
            )
            entry = {
                "curve": etag,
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
            a_val = area or 0.0
            total_ext += a_val
            if classification == "loaded":
                total_loaded += a_val
            elif classification == "explicit_insulation":
                total_insul += a_val
            elif not zero_axis:
                total_implicit += a_val
                uncovered_exteriors.append(entry)

    # Connected thermal components across shared facets.
    adj: dict[int, set[int]] = {r: set() for r in all_regions}
    for parents in entity_regions.values():
        plist = list(parents)
        for i in range(len(plist)):
            for j in range(i + 1, len(plist)):
                adj[plist[i]].add(plist[j])
                adj[plist[j]].add(plist[i])
    visited: set[int] = set()
    component_reports: list[dict[str, Any]] = []
    unanchored: list[dict[str, Any]] = []
    for rid in all_regions:
        if rid in visited:
            continue
        comp: set[int] = set()
        q = deque([rid])
        visited.add(rid)
        while q:
            cur = q.popleft()
            comp.add(cur)
            for nxt in adj[cur]:
                if nxt not in visited:
                    visited.add(nxt)
                    q.append(nxt)
        refs = sorted({r for d in comp for r in domain_temp_refs.get(d, ())})
        part_ids = sorted({owners[d]["part_id"] for d in comp if owners.get(d, {}).get("part_id")})
        rep = {
            "component": len(component_reports),
            "domains": sorted(comp),
            "parts": part_ids,
            "temperature_references": refs,
            "anchored": bool(refs),
        }
        component_reports.append(rep)
        if model.solution.kind == "steady" and not refs:
            unanchored.append(rep)

    return {
        "build_id": None,
        "global": {
            "exterior_area_m2": total_ext,
            "loaded_area_m2": total_loaded,
            "explicit_insulation_area_m2": total_insul,
            "implicit_zero_flux_area_m2": total_implicit,
        },
        "parts": [],
        "exteriors": exteriors,
        "uncovered_exteriors": uncovered_exteriors,
        "additive_overlaps": [],
        "conflicting_temperatures": [],
        "components": component_reports,
        "unanchored_components": unanchored,
        "interfaces": {
            "build_id": None,
            "interfaces": interfaces_list,
            "partitions": [i for i in interfaces_list if i["classification"] == "partition"],
            "cross_part": [i for i in interfaces_list if i["classification"] == "cross_part"],
            "coincident_disconnected": [],
            "unexpected_merges": [],
        },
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
            # CR-07: Physical support bounds use compiled facet node coordinates
            # (vertices and midside nodes on quadratic/curved facets); integration-point
            # bounds are reported separately under ``quadrature_bounds``.
            node_pts = np.concatenate(
                [mesh.nodes[b.conn.ravel()] for b, _ in term._sides], axis=0
            )
            gp_pts = np.concatenate(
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
                **_coords_summary(node_pts),
                "quadrature_bounds": _coords_summary(gp_pts),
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


_READBACK_META_KEYS = frozenset({
    "kind",
    "target",
    "name",
    "tolerance",
    "rel_tol",
    "length_abs_tol",
    "area_abs_tol",
    "volume_abs_tol",
    "power_abs_tol",
    "required",
    "uid",
    "owner_mode",
    "description",
})
_READBACK_COMMON_CHECKS = frozenset({
    "owner",
    "owners",
    "x",
    "y",
    "min_x",
    "max_x",
    "min_y",
    "max_y",
})
_READBACK_KIND_CHECKS: dict[str, frozenset[str]] = {
    "load": _READBACK_COMMON_CHECKS | {"area", "volume", "power_W", "basis"},
    "contact": _READBACK_COMMON_CHECKS | {"area", "require_split_dofs"},
    "stream": _READBACK_COMMON_CHECKS | {"mode"},
    "region": _READBACK_COMMON_CHECKS | {"material", "thickness"},
}
# Quantity-specific default absolute tolerances (SI); relative tolerance defaults to 1e-6.
_DEFAULT_LENGTH_ABS_TOL = 1e-6  # m
_DEFAULT_AREA_ABS_TOL = 1e-12  # m^2 (1 um^2; avoids masking small-feature area errors)
_DEFAULT_VOLUME_ABS_TOL = 1e-15  # m^3
_DEFAULT_POWER_ABS_TOL = 1e-9  # W


def _is_real_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _observed_owners(kind: str, observed: dict[str, Any]) -> list[str] | None:
    if "owners" in observed and observed["owners"] is not None:
        return [str(o) for o in observed["owners"]]
    if kind == "region":
        pid = observed.get("part_id")
        return [str(pid)] if pid else []
    if kind == "contact":
        assoc = observed.get("association") or {}
        sides = assoc.get("sides")
        if sides:
            return [str(s) for s in sides]
    return None


def evaluate_readback(
    readback: dict[str, Any],
    expectations: list[dict[str, Any]],
    *,
    strict: bool = False,
) -> dict[str, Any]:
    """Compare compiled support against expectations and record every comparison (F25, CR-03).

    Default tolerances (SI) unless explicitly overridden by ``tolerance``, ``rel_tol``,
    ``length_abs_tol``, ``area_abs_tol``, ``volume_abs_tol``, or ``power_abs_tol``:
    - Length bounds (``x``, ``y``, ``min_x``, ``max_x``, ``min_y``, ``max_y``):
      ``abs_tol = 1e-6 m``.
    - Area (``area``): ``rel_tol = 1e-6``, ``abs_tol = 1e-12 m^2``.
    - Volume (``volume``): ``rel_tol = 1e-6``, ``abs_tol = 1e-15 m^3``.
    - Power (``power_W``): ``rel_tol = 1e-6``, ``abs_tol = 1e-9 W``.

    Owner checks default to ``owner_mode="exclusive"`` (the assignment's observed owners
    must equal the expected owner set); pass ``owner_mode="member"`` for membership checks.
    Unrecognized or inapplicable check keys produce an explicit
    ``readback-invalid-expectation`` finding instead of being ignored.
    """
    findings: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    by_kind = {
        "load": {r["name"]: r for r in readback.get("loads", [])},
        "contact": {r["name"]: r for r in readback.get("contacts", [])},
        "stream": {r["name"]: r for r in readback.get("streams", [])},
        "region": {r["selection"]: r for r in readback.get("regions", [])},
    }

    for exp in expectations:
        if not isinstance(exp, dict):
            findings.append({
                "severity": "error",
                "code": "readback-invalid-expectation",
                "kind": "expectation",
                "name": "",
                "message": f"expectation must be a mapping, got {type(exp).__name__}",
            })
            checks.append({
                "kind": "expectation", "target": "", "check": "schema", "status": "invalid"
            })
            continue

        kind = str(exp.get("kind", "load"))
        target = str(exp.get("target", exp.get("name", "")))
        raw_required = exp.get("required", True)
        if not isinstance(raw_required, bool):
            findings.append({
                "severity": "error",
                "code": "readback-invalid-expectation",
                "kind": kind,
                "name": target,
                "message": (
                    f"invalid required flag {raw_required!r} on {kind} {target!r}; expected bool"
                ),
            })
            checks.append({
                "kind": kind, "target": target, "check": "required", "status": "invalid"
            })
            continue
        required = raw_required
        sev = "error" if (strict or required) else "warning"

        if kind not in _READBACK_KIND_CHECKS:
            findings.append({
                "severity": sev,
                "code": "readback-invalid-expectation",
                "kind": kind,
                "name": target,
                "message": (
                    f"unsupported readback expectation kind {kind!r}; "
                    f"expected one of {sorted(_READBACK_KIND_CHECKS)}"
                ),
            })
            checks.append({"kind": kind, "target": target, "check": "kind", "status": "invalid"})
            continue

        # Validate every declared tolerance (generic and quantity-specific) as finite >= 0.
        tol_invalid = False
        for tol_key in (
            "tolerance",
            "rel_tol",
            "length_abs_tol",
            "area_abs_tol",
            "volume_abs_tol",
            "power_abs_tol",
        ):
            if tol_key in exp:
                raw_tol = exp[tol_key]
                if not _is_real_number(raw_tol) or float(raw_tol) < 0.0:
                    findings.append({
                        "severity": sev,
                        "code": "readback-invalid-expectation",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"invalid {tol_key} {raw_tol!r} on {kind} {target!r}; "
                            "expected a finite nonnegative number"
                        ),
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": tol_key, "status": "invalid"
                    })
                    tol_invalid = True
        if tol_invalid:
            continue

        explicit_tol = float(exp["tolerance"]) if "tolerance" in exp else None
        rel_tol = float(exp["rel_tol"]) if "rel_tol" in exp else 1e-6
        len_tol = (
            float(exp["length_abs_tol"])
            if "length_abs_tol" in exp
            else (explicit_tol if explicit_tol is not None else _DEFAULT_LENGTH_ABS_TOL)
        )
        area_tol = (
            float(exp["area_abs_tol"])
            if "area_abs_tol" in exp
            else (explicit_tol if explicit_tol is not None else _DEFAULT_AREA_ABS_TOL)
        )
        vol_tol = (
            float(exp["volume_abs_tol"])
            if "volume_abs_tol" in exp
            else (explicit_tol if explicit_tol is not None else _DEFAULT_VOLUME_ABS_TOL)
        )
        pwr_tol = (
            float(exp["power_abs_tol"])
            if "power_abs_tol" in exp
            else (explicit_tol if explicit_tol is not None else _DEFAULT_POWER_ABS_TOL)
        )

        raw_owner_mode = exp.get("owner_mode", "exclusive")
        if not isinstance(raw_owner_mode, str) or raw_owner_mode not in ("exclusive", "member"):
            findings.append({
                "severity": sev,
                "code": "readback-invalid-expectation",
                "kind": kind,
                "name": target,
                "message": (
                    f"invalid owner_mode {raw_owner_mode!r} on {kind} {target!r}; "
                    "expected 'exclusive' or 'member'"
                ),
            })
            checks.append({
                "kind": kind, "target": target, "check": "owner_mode", "status": "invalid"
            })
            continue
        owner_mode = raw_owner_mode

        allowed_checks = _READBACK_KIND_CHECKS[kind]
        unknown_keys = sorted(
            k for k in exp if k not in _READBACK_META_KEYS and k not in allowed_checks
        )
        for bad_key in unknown_keys:
            findings.append({
                "severity": sev,
                "code": "readback-invalid-expectation",
                "kind": kind,
                "name": target,
                "message": (
                    f"unsupported readback check key {bad_key!r} for {kind} {target!r}; "
                    f"supported keys are {sorted(allowed_checks)}"
                ),
            })
            checks.append({"kind": kind, "target": target, "check": bad_key, "status": "invalid"})

        observed = by_kind[kind].get(target)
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
            checks.append({"kind": kind, "target": target, "check": "exists", "status": "mismatch"})
            continue

        checks.append({"kind": kind, "target": target, "check": "exists", "status": "passed"})

        # Owner / owners check (exclusive by default; member opt-in).
        if "owner" in exp:
            raw_owner = exp["owner"]
            if not isinstance(raw_owner, str) or not raw_owner.strip():
                findings.append({
                    "severity": sev,
                    "code": "readback-invalid-expectation",
                    "kind": kind,
                    "name": target,
                    "message": (
                        f"owner expectation on {kind} {target!r} must be a non-empty string, "
                        f"got {raw_owner!r}"
                    ),
                })
                checks.append({
                    "kind": kind, "target": target, "check": "owner", "status": "invalid"
                })
            else:
                want = raw_owner
                got = _observed_owners(kind, observed)
                if got is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled {kind} {target!r} has unavailable owner evidence",
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": "owner", "status": "unavailable"
                    })
                else:
                    ok = (set(got) == {want}) if owner_mode == "exclusive" else (want in got)
                    if not ok:
                        findings.append({
                            "severity": sev,
                            "code": "readback-owner-mismatch",
                            "kind": kind,
                            "name": target,
                            "message": (
                                f"compiled {kind} {target!r} is attached to owner(s) {got}, "
                                f"expected {want!r} ({owner_mode})"
                            ),
                            "expected": want,
                            "observed": got,
                        })
                        checks.append({
                            "kind": kind, "target": target, "check": "owner", "status": "mismatch"
                        })
                    else:
                        checks.append({
                            "kind": kind, "target": target, "check": "owner", "status": "passed"
                        })

        if "owners" in exp:
            raw_owners = exp["owners"]
            if (
                not isinstance(raw_owners, (list, tuple, set))
                or not raw_owners
                or any(not isinstance(o, str) or not o.strip() for o in raw_owners)
            ):
                findings.append({
                    "severity": sev,
                    "code": "readback-invalid-expectation",
                    "kind": kind,
                    "name": target,
                    "message": (
                        f"owners expectation on {kind} {target!r} must be a non-empty "
                        f"sequence of non-empty strings, got {raw_owners!r}"
                    ),
                })
                checks.append({
                    "kind": kind, "target": target, "check": "owners", "status": "invalid"
                })
            else:
                want_set = {str(o) for o in raw_owners}
                got = _observed_owners(kind, observed)
                if got is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled {kind} {target!r} has unavailable owner evidence",
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": "owners", "status": "unavailable"
                    })
                else:
                    got_set = set(got)
                    ok = (
                        (got_set == want_set)
                        if owner_mode == "exclusive"
                        else (want_set <= got_set)
                    )
                    if not ok:
                        findings.append({
                            "severity": sev,
                            "code": "readback-owner-mismatch",
                            "kind": kind,
                            "name": target,
                            "message": (
                                f"compiled {kind} {target!r} has owners {sorted(got_set)}, "
                                f"expected {sorted(want_set)} ({owner_mode})"
                            ),
                            "expected": sorted(want_set),
                            "observed": sorted(got_set),
                        })
                        checks.append({
                            "kind": kind, "target": target, "check": "owners", "status": "mismatch"
                        })
                    else:
                        checks.append({
                            "kind": kind, "target": target, "check": "owners", "status": "passed"
                        })

        for axis_key, field_min, field_max in (
            ("x", "x_min", "x_max"),
            ("y", "y_min", "y_max"),
        ):
            if axis_key in exp:
                rng = exp[axis_key]
                invalid_rng = (
                    not isinstance(rng, (list, tuple))
                    or len(rng) != 2
                    or (rng[0] is None and rng[1] is None)
                    or (rng[0] is not None and not _is_real_number(rng[0]))
                    or (rng[1] is not None and not _is_real_number(rng[1]))
                    or (
                        rng[0] is not None
                        and rng[1] is not None
                        and float(rng[0]) > float(rng[1])
                    )
                )
                if invalid_rng:
                    findings.append({
                        "severity": sev,
                        "code": "readback-invalid-expectation",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"{axis_key} bound on {kind} {target!r} must be an ordered "
                            f"[min, max] pair with at least one finite bound, got {rng!r}"
                        ),
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": axis_key, "status": "invalid"
                    })
                    continue
                lo, hi = rng
                got_min, got_max = observed.get(field_min), observed.get(field_max)
                if got_min is None or got_max is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled {kind} {target!r} has unavailable {axis_key} bounds",
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": axis_key, "status": "unavailable"
                    })
                elif (lo is not None and got_min < float(lo) - len_tol) or (
                    hi is not None and got_max > float(hi) + len_tol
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
                    checks.append({
                        "kind": kind, "target": target, "check": axis_key, "status": "mismatch"
                    })
                else:
                    checks.append({
                        "kind": kind, "target": target, "check": axis_key, "status": "passed"
                    })

        for bound_key, obs_key in (
            ("min_x", "x_min"),
            ("max_x", "x_max"),
            ("min_y", "y_min"),
            ("max_y", "y_max"),
        ):
            if bound_key in exp:
                if not _is_real_number(exp[bound_key]):
                    findings.append({
                        "severity": sev,
                        "code": "readback-invalid-expectation",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"{bound_key} on {kind} {target!r} must be a finite number, "
                            f"got {exp[bound_key]!r}"
                        ),
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": bound_key, "status": "invalid"
                    })
                    continue
                want = float(exp[bound_key])
                got = observed.get(obs_key)
                if got is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled {kind} {target!r} has unavailable {obs_key}",
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": bound_key, "status": "unavailable"
                    })
                elif abs(float(got) - want) > len_tol:
                    findings.append({
                        "severity": sev,
                        "code": "readback-location-mismatch",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"compiled {kind} {target!r} has {obs_key}={got}, "
                            f"expected {want:g} m (±{len_tol:g})"
                        ),
                        "expected": want,
                        "observed": got,
                        "unit": "m",
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": bound_key, "status": "mismatch"
                    })
                else:
                    checks.append({
                        "kind": kind, "target": target, "check": bound_key, "status": "passed"
                    })

        for check_key, obs_key, unit, abs_tol, code in (
            ("area", "area_m2", "m^2", area_tol, "readback-area-mismatch"),
            ("volume", "volume_m3", "m^3", vol_tol, "readback-volume-mismatch"),
            ("power_W", "integrated_power_W", "W", pwr_tol, "readback-power-mismatch"),
            ("thickness", "thickness", "m", len_tol, "readback-thickness-mismatch"),
        ):
            if check_key in exp and check_key in allowed_checks:
                if not _is_real_number(exp[check_key]):
                    findings.append({
                        "severity": sev,
                        "code": "readback-invalid-expectation",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"{check_key} on {kind} {target!r} must be a finite number, "
                            f"got {exp[check_key]!r}"
                        ),
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": check_key, "status": "invalid"
                    })
                    continue
                want = float(exp[check_key])
                got = observed.get(obs_key)
                if got is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"compiled {kind} {target!r} has unavailable {check_key} evidence"
                        ),
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": check_key, "status": "unavailable"
                    })
                elif not math.isclose(float(got), want, rel_tol=rel_tol, abs_tol=abs_tol):
                    findings.append({
                        "severity": sev,
                        "code": code,
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"compiled {kind} {target!r} {check_key} is {got} {unit}, "
                            f"expected {want:g} {unit}"
                        ),
                        "expected": want,
                        "observed": got,
                        "unit": unit,
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": check_key, "status": "mismatch"
                    })
                else:
                    checks.append({
                        "kind": kind, "target": target, "check": check_key, "status": "passed"
                    })

        for str_key in ("basis", "mode", "material"):
            if str_key in exp and str_key in allowed_checks:
                raw_str = exp[str_key]
                if not isinstance(raw_str, str) or not raw_str.strip():
                    findings.append({
                        "severity": sev,
                        "code": "readback-invalid-expectation",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"{str_key} on {kind} {target!r} must be a non-empty string, "
                            f"got {raw_str!r}"
                        ),
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": str_key, "status": "invalid"
                    })
                    continue
                want = raw_str
                got = observed.get(str_key)
                if got is None:
                    findings.append({
                        "severity": sev,
                        "code": "readback-unavailable",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled {kind} {target!r} has unavailable {str_key}",
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": str_key, "status": "unavailable"
                    })
                elif str(got) != want:
                    findings.append({
                        "severity": sev,
                        "code": f"readback-{str_key}-mismatch",
                        "kind": kind,
                        "name": target,
                        "message": (
                            f"compiled {kind} {target!r} has {str_key}={got!r}, expected {want!r}"
                        ),
                        "expected": want,
                        "observed": got,
                    })
                    checks.append({
                        "kind": kind, "target": target, "check": str_key, "status": "mismatch"
                    })
                else:
                    checks.append({
                        "kind": kind, "target": target, "check": str_key, "status": "passed"
                    })

        if "require_split_dofs" in exp and kind == "contact":
            raw_split = exp["require_split_dofs"]
            if not isinstance(raw_split, bool):
                findings.append({
                    "severity": sev,
                    "code": "readback-invalid-expectation",
                    "kind": kind,
                    "name": target,
                    "message": (
                        f"require_split_dofs on {kind} {target!r} must be a boolean, "
                        f"got {raw_split!r}"
                    ),
                })
                checks.append({
                    "kind": kind,
                    "target": target,
                    "check": "require_split_dofs",
                    "status": "invalid",
                })
            elif raw_split:
                if not observed.get("split_dofs_distinct"):
                    findings.append({
                        "severity": sev,
                        "code": "readback-unsplit-contact",
                        "kind": kind,
                        "name": target,
                        "message": f"compiled contact {target!r} does not have distinct split DOFs",
                    })
                    checks.append({
                        "kind": kind,
                        "target": target,
                        "check": "require_split_dofs",
                        "status": "mismatch",
                    })
                else:
                    checks.append({
                        "kind": kind,
                        "target": target,
                        "check": "require_split_dofs",
                        "status": "passed",
                    })

    return {"findings": findings, "checks": checks}


def check_readback(
    readback: dict[str, Any],
    expectations: list[dict[str, Any]],
    *,
    strict: bool = False,
) -> list[dict[str, Any]]:
    """Compare independently read compiled support against declared expectations (F25, T11)."""
    return evaluate_readback(readback, expectations, strict=strict)["findings"]
