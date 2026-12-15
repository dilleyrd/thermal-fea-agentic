"""Kernel topology and per-side physical measures for a single geometry build."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

import numpy as np

from ..model.selections import ALL_SELECTION, fingerprint_matches

if TYPE_CHECKING:
    from types import ModuleType

    from ..model.model import Model, RegionAssignment
    from .builder import BuiltGeometry

DimTag = tuple[int, int]
POINT_DIM, CURVE_DIM, SURFACE_DIM = 0, 1, 2
_DIMS = (POINT_DIM, CURVE_DIM, SURFACE_DIM)
_COORDS = 3
_EDGE_ENDPOINTS = 2


@dataclass(frozen=True)
class Side:
    """Incidence of a curve in a surface and the sampled outward unit normal."""

    domain: int
    orientation: int | None
    normal: tuple[float, ...] | None


@dataclass(frozen=True)
class EntityFacts:
    """Immutable CAD evidence, with distances in meters and angles in radians."""

    tag: int
    kind: str
    center: tuple[float, ...]
    measure: float
    kernel_bounds: tuple[float, ...]
    bounds: tuple[float, ...]
    bounds_exact: bool
    contributors: tuple[str, ...]
    direct_contributors: tuple[str, ...]
    parents: tuple[int, ...]
    children: tuple[int, ...]
    sides: tuple[Side, ...] = ()
    tangent: tuple[float, ...] | None = None
    normal: tuple[float, ...] | None = None
    orientation_point: tuple[float, ...] | None = None
    parameter: float | None = None


@dataclass(frozen=True)
class Topology:
    """Kernel evidence whose tags are valid only in this stage of this build."""

    domains: tuple[EntityFacts, ...] = ()
    boundaries: tuple[EntityFacts, ...] = ()
    vertices: tuple[EntityFacts, ...] = ()
    edges: tuple[EntityFacts, ...] = ()
    domain_dim: int = SURFACE_DIM

    def entities(self, dim: int) -> tuple[EntityFacts, ...]:
        if self.domain_dim == 3:
            return (self.vertices, self.edges, self.boundaries, self.domains)[dim]
        return (self.vertices, self.boundaries, self.domains)[dim]


@dataclass(frozen=True)
class EntityMap:
    source: DimTag
    targets: tuple[DimTag, ...]


@dataclass(frozen=True)
class BooleanMap:
    operation: str
    kind: str
    inputs: tuple[EntityMap, ...]


@dataclass(frozen=True)
class Reidentification:
    stage: str
    source: DimTag
    candidates: tuple[DimTag, ...]
    state: str
    contributors: tuple[str, ...]


def _bounds(points: list[tuple[float, ...]]) -> tuple[float, ...]:
    columns = list(zip(*points, strict=True))
    return tuple(map(min, columns)) + tuple(map(max, columns))


def _unit(vector: np.ndarray) -> tuple[float, ...] | None:
    norm = float(np.linalg.norm(vector))
    if norm <= 0.0 or not math.isfinite(norm):
        return None
    return tuple(float(v) for v in vector / norm)


def _curve_orientation(model: Any, facts: EntityFacts) -> EntityFacts:
    try:
        lo, hi = model.getParametrizationBounds(CURVE_DIM, facts.tag)
        parameter = float((lo[0] + hi[0]) / 2)
        point = tuple(float(v) for v in model.getValue(CURVE_DIM, facts.tag, [parameter]))
        tangent = _unit(model.getDerivative(CURVE_DIM, facts.tag, [parameter]))
    except Exception:  # the kernel may not parameterize an imported geometry type
        return facts
    if len(point) != _COORDS or not all(map(math.isfinite, (*point, parameter))):
        return facts
    return replace(facts, tangent=tangent, orientation_point=point, parameter=parameter)


def _surface_orientation(model: Any, facts: EntityFacts) -> EntityFacts:
    if facts.kind != "Plane":
        return facts
    try:
        lo, hi = model.getParametrizationBounds(SURFACE_DIM, facts.tag)
        params = (lo + hi) / 2
        normal = _unit(model.getNormal(facts.tag, params))
        point = tuple(float(v) for v in model.getValue(SURFACE_DIM, facts.tag, params))
    except Exception:  # optional CAD orientation data
        return facts
    if len(point) != _COORDS or not all(map(math.isfinite, point)):
        return facts
    return replace(facts, normal=normal, orientation_point=point)


def _side_normal(model: Any, edge: EntityFacts, domain: EntityFacts) -> tuple[float, ...] | None:
    """Determine the outward direction at the sample using the CAD face interior."""
    if edge.orientation_point is None or edge.tangent is None or domain.normal is None:
        return None
    point = np.asarray(edge.orientation_point)
    candidate = np.cross(edge.tangent, domain.normal)
    for fraction in (1e-6, 1e-5, 1e-4, 1e-3):
        delta = candidate * (fraction * edge.measure)
        try:
            positive = model.isInside(SURFACE_DIM, domain.tag, point + delta)
            negative = model.isInside(SURFACE_DIM, domain.tag, point - delta)
        except Exception:  # interior classification is optional for imported CAD
            return None
        if positive != negative:
            return _unit(-candidate if positive else candidate)
    return None


def _entity_facts(
    model: Any, occ: Any, dim: int, tag: int, direct_contributors: tuple[str, ...]
) -> EntityFacts:
    parents, children = model.getAdjacencies(dim, tag)
    if dim == POINT_DIM:
        center = tuple(float(v) for v in model.getValue(dim, tag, []))
        measure = 0.0
        bounds = center + center
    else:
        center = tuple(float(v) for v in occ.getCenterOfMass(dim, tag))
        measure = float(occ.getMass(dim, tag))
        bounds = tuple(float(v) for v in model.getBoundingBox(dim, tag))
    return EntityFacts(
        tag, model.getType(dim, tag) or "unknown", center, measure, bounds, bounds,
        dim == POINT_DIM, direct_contributors, direct_contributors,
        tuple(sorted({int(t) for t in parents})), tuple(sorted({int(t) for t in children})),
    )


def capture_topology(gmsh: ModuleType, op_entities: dict[str, list[DimTag]]) -> Topology:
    """Take a snapshot while the synchronized OpenCASCADE model is available."""
    model, occ = gmsh.model, gmsh.model.occ
    owners: dict[DimTag, list[str]] = defaultdict(list)
    for op, entities in op_entities.items():
        for entity in entities:
            owners[entity].append(op)
    points, edges, domains = (
        {
            int(tag): _entity_facts(model, occ, dim, int(tag), tuple(owners[(dim, tag)]))
            for _, tag in model.getEntities(dim)
        }
        for dim in _DIMS
    )
    for tag, edge in edges.items():
        if edge.kind == "Line" and len(edge.children) == _EDGE_ENDPOINTS:
            edge = replace(
                edge, bounds=_bounds([points[t].center for t in edge.children]), bounds_exact=True,
            )
        edges[tag] = _curve_orientation(model, edge)
    for tag, domain in domains.items():
        boundary = [edges[t] for t in domain.children]
        if domain.kind == "Plane" and boundary and all(e.bounds_exact for e in boundary):
            extreme_points = [point for e in boundary for point in (e.bounds[:3], e.bounds[3:])]
            domain = replace(domain, bounds=_bounds(extreme_points), bounds_exact=True)
        domains[tag] = _surface_orientation(model, domain)
    orientations: dict[tuple[int, int], set[int]] = defaultdict(set)
    for tag in domains:
        for _, signed_tag in model.getBoundary([(SURFACE_DIM, tag)], combined=False, oriented=True):
            orientations[(tag, abs(signed_tag))].add(1 if signed_tag > 0 else -1)
    for tag, edge in edges.items():
        sides = []
        contributors = list(edge.contributors)
        for parent in edge.parents:
            domain = domains[parent]
            signs = orientations[(parent, tag)]
            orientation = next(iter(signs)) if len(signs) == 1 else None
            sides.append(Side(parent, orientation, _side_normal(model, edge, domain)))
            contributors.extend(domain.contributors)
        edges[tag] = replace(
            edge,
            contributors=tuple(dict.fromkeys(contributors)),
            sides=tuple(sides),
        )
    for tag, point in points.items():
        contributors = dict.fromkeys(point.contributors)
        for parent in point.parents:
            contributors.update(dict.fromkeys(edges[parent].contributors))
        points[tag] = replace(point, contributors=tuple(contributors))
    return Topology(tuple(domains.values()), tuple(edges.values()), tuple(points.values()))


def _domain_tags(model: Model, built: BuiltGeometry, reference: str) -> set[int]:
    if reference == ALL_SELECTION:
        return set(built.surfaces)
    selection = model.selections.get(reference)
    if selection is None:
        matches = [s for s in model.selections.values() if s.uid and s.uid == reference]
        if len(matches) != 1:
            return set()
        selection = matches[0]
    if selection.dim != SURFACE_DIM:
        return set()
    report = built.selection_resolution.get(selection.name)
    if report is not None:
        if report["state"] == "resolved":
            return set(report["tags"]) & built.surfaces.keys()
        return set()
    if len(selection.tags) != len(selection.fingerprints) or len(set(selection.tags)) != len(
        selection.tags
    ):
        return set()
    for tag, fp in zip(selection.tags, selection.fingerprints, strict=True):
        if tag not in built.surfaces or not fingerprint_matches(
            fp, built.surfaces[tag], built.diagonal
        ):
            return set()
    return set(selection.tags)


def _owners(model: Model, built: BuiltGeometry) -> dict[int, dict[str, Any]]:
    parts: dict[int, list[tuple[str, str]]] = defaultdict(list)
    regions: dict[int, list[RegionAssignment]] = defaultdict(list)
    for part in model.parts:
        for tag in set().union(*(_domain_tags(model, built, ref) for ref in part.selections)):
            parts[tag].append((part.uid, part.name))
    for region in model.regions:
        for tag in _domain_tags(model, built, region.selection):
            regions[tag].append(region)
    owners = {}
    for tag in built.surfaces:
        part = parts[tag][0] if len(parts[tag]) == 1 else None
        region = regions[tag][0] if len(regions[tag]) == 1 else None
        thickness = None
        # Legacy standalone region assignments have no authored part to check.
        if region is not None and (not region.part_id or (part and part[0] == region.part_id)):
            try:
                value = float(region.thickness)
                if math.isfinite(value) and value > 0.0:
                    thickness = value
            except (TypeError, ValueError, OverflowError):
                pass
        owners[tag] = {
            "part_id": part[0] if part else None,
            "part_name": part[1] if part else None,
            "part_ids": [uid for uid, _ in parts[tag]],
            "region_id": (region.uid or None) if region else None,
            "region_ids": [r.uid for r in regions[tag] if r.uid],
            "region_count": len(regions[tag]),
            "thickness": None if model.axisymmetric else thickness,
        }
    return owners


def _physical_measure(
    entity: EntityFacts, axisymmetric: bool, thickness: float | None
) -> tuple[float | None, str | None]:
    if axisymmetric:
        radius = entity.center[0]
        if radius < 0.0 or (entity.bounds_exact and entity.bounds[0] < 0.0):
            return None, "negative_radius"
        # Full revolution integrates 2*pi*x; the OCC centroid supplies its first moment.
        weight = math.tau * radius
    elif thickness is None:
        return None, "unknown_thickness"
    else:
        weight = thickness
    measure = entity.measure * weight
    return (measure, None) if math.isfinite(measure) else (None, "non_finite_measure")


def _common(e: EntityFacts, unit: str | None) -> dict[str, Any]:
    return {
        "tag": e.tag, "type": e.kind, "center": list(e.center), "measure": e.measure,
        "measure_unit": unit, "bounds": list(e.bounds), "bounds_exact": e.bounds_exact,
        "contributors": list(e.contributors), "direct_contributors": list(e.direct_contributors),
    }


def _vector(v: tuple[float, ...] | None) -> list[float] | None:
    return list(v) if v is not None else None


def _boundary_classification(sides: list[dict[str, Any]]) -> str:
    if not sides:
        return "unconnected"
    if len(sides) == 1:
        return "exterior"
    if len(sides) > 2:
        return "unsupported"
    a, b = (side.get("part_id") for side in sides)
    if a is None or b is None:
        return "shared"
    return "partition" if a == b else "cross_part"


def _inventory(
    snapshot: Topology, axisymmetric: bool, owners: dict[int, dict[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    domains, boundaries, vertices = [], [], []
    basis = "geometry_axisymmetric_revolution" if axisymmetric else "geometry_planar_thickness"
    for entity in snapshot.domains:
        owner = owners.get(entity.tag, {}) if owners is not None else {}
        volume, reason = (
            _physical_measure(entity, axisymmetric, owner.get("thickness"))
            if owners is not None else (None, "pre_fragment")
        )
        domains.append({
            **_common(entity, "m^2"),
            **owner,
            "boundaries": list(entity.children),
            "normal": _vector(entity.normal),
            "orientation_point": _vector(entity.orientation_point),
            "volume": volume,
            "volume_unit": "m^3",
            "volume_unknown": reason,
            "measure_basis": basis,
        })
    for entity in snapshot.boundaries:
        sides = []
        for side in entity.sides:
            owner = owners.get(side.domain, {}) if owners is not None else {}
            area, reason = (
                _physical_measure(entity, axisymmetric, owner.get("thickness"))
                if owners is not None
                else (None, "pre_fragment")
            )
            sides.append({
                "domain": side.domain,
                **owner,
                "orientation": side.orientation,
                "normal": _vector(side.normal),
                "area": area,
                "area_unit": "m^2",
                "area_unknown": reason,
                "measure_basis": basis,
            })
        thicknesses = [side.get("thickness") for side in sides]
        unequal = None
        if not axisymmetric and len(thicknesses) == 2 and None not in thicknesses:
            unequal = not math.isclose(*thicknesses, rel_tol=1e-12)
        zero_axis = (
            axisymmetric
            and entity.bounds_exact
            and abs(entity.bounds[0]) <= 1e-12
            and abs(entity.bounds[_COORDS]) <= 1e-12
        )
        boundaries.append({
            **_common(entity, "m"),
            "domains": list(entity.parents),
            "vertices": list(entity.children),
            "sides": sides,
            "classification": _boundary_classification(sides),
            "shared": len(sides) > 1,
            "unequal_thickness": unequal,
            "tangent": _vector(entity.tangent),
            "orientation_point": _vector(entity.orientation_point),
            "parameter": entity.parameter,
            "orientation_is_constant": entity.kind == "Line" and entity.tangent is not None,
            "zero_axis_area": zero_axis,
        })
    for entity in snapshot.vertices:
        vertices.append({**_common(entity, None), "boundaries": list(entity.parents)})
    return {"domains": domains, "boundaries": boundaries, "vertices": vertices}


def _fragment_changes(built: BuiltGeometry) -> list[dict[str, Any]]:
    before = {e.tag: e for e in built.pre_fragment.domains}
    final = {e.tag: e for e in built.topology.domains}
    changes = []
    parents: dict[int, list[int]] = defaultdict(list)
    sizes = {}
    for mapping in built.fragment_map:
        _, source = mapping.source
        tags = [tag for dim, tag in mapping.targets if dim == SURFACE_DIM and tag in final]
        sizes[source] = len(tags)
        for tag in tags:
            parents[tag].append(source)
        state = "missing"
        if len(tags) > 1:
            state = "split"
        elif tags:
            a, b = before[source], final[tags[0]]
            state = "unchanged" if (a.center, a.measure) == (b.center, b.measure) else "changed"
        changes.append({
            "dim": SURFACE_DIM, "state": state, "before_tags": [source], "tags": tags,
            "contributors": list(before[source].contributors), "stage": "fragment",
        })
    for tag, sources in sorted(parents.items()):
        if len(sources) > 1:
            changes.append({
                "dim": SURFACE_DIM, "state": "merged", "before_tags": sources, "tags": [tag],
                "contributors": list(final[tag].contributors), "stage": "fragment",
                "whole_domains": all(sizes[source] == 1 for source in sources),
            })
    return changes


def _entities_coincident(a: EntityFacts, b: EntityFacts, scale: float) -> bool:
    """True when two topologically distinct entities share center, measure and bounds."""
    tol = 1e-9 * max(1.0, scale)
    if abs(a.measure - b.measure) > tol * max(1.0, a.measure, b.measure):
        return False
    if any(abs(ca - cb) > tol for ca, cb in zip(a.center, b.center, strict=True)):
        return False
    return all(abs(ba - bb) <= tol for ba, bb in zip(a.bounds, b.bounds, strict=True))


def _coincident_disconnected(pre_fragment: Topology, scale: float) -> list[dict[str, Any]]:
    """Detect coincident but topologically distinct entities prior to fragmentation (Decision 2)."""
    found: list[dict[str, Any]] = []
    for dim, group in (
        (CURVE_DIM, pre_fragment.boundaries),
        (SURFACE_DIM, pre_fragment.domains),
    ):
        items = list(group)
        for i, first in enumerate(items):
            for second in items[i + 1 :]:
                if dim == CURVE_DIM and set(first.parents) & set(second.parents):
                    continue
                if _entities_coincident(first, second, scale):
                    found.append({
                        "dim": dim,
                        "tags": [first.tag, second.tag],
                        "domains": (
                            [list(first.parents), list(second.parents)]
                            if dim == CURVE_DIM
                            else [[first.tag], [second.tag]]
                        ),
                        "contributors": [list(first.contributors), list(second.contributors)],
                        "center": list(first.center),
                        "measure": first.measure,
                        "status": "coincident_disconnected",
                    })
    return found


def _mapping(mapping: EntityMap) -> dict[str, Any]:
    return {"source": list(mapping.source), "targets": [list(t) for t in mapping.targets]}


def inspect_geometry(model: Model, built: BuiltGeometry) -> dict[str, Any]:
    """Read one build's topology and resolved owner measures as JSON-safe SI records.

    Geometry and orientation come from the stored CAD stages. Current part and region
    assignments apply to the final stage. Missing or unsupported facts are reported as
    ``None``. Tags are local to their build and stage.
    """
    frag_changes = _fragment_changes(built)
    unexpected_merges = [c for c in frag_changes if c["state"] == "merged"]
    return {
        "build_id": built.build_id,
        "serial": built.serial,
        "analysis": model.analysis,
        **_inventory(built.topology, model.axisymmetric, _owners(model, built)),
        "pre_fragment": _inventory(built.pre_fragment, model.axisymmetric),
        "coincident_disconnected": _coincident_disconnected(built.pre_fragment, built.diagonal),
        "unexpected_merges": unexpected_merges,
        "fragment_map": [_mapping(m) for m in built.fragment_map],
        "boolean_maps": [
            {
                "operation": b.operation,
                "kind": b.kind,
                "inputs": [_mapping(m) for m in b.inputs],
            }
            for b in built.boolean_maps
        ],
        "changes": frag_changes
        + [
            {
                "dim": r.source[0],
                "state": r.state,
                "stage": r.stage,
                "before_tags": [r.source[1]],
                "tags": [tag for _, tag in r.candidates] if r.state == "changed" else [],
                "candidates": [list(c) for c in r.candidates],
                "contributors": list(r.contributors),
            }
            for r in built.reidentifications
        ],
    }
