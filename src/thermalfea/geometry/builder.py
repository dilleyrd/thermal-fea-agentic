"""Replays a model's geometry operations in gmsh (Data §4).

``build(model)`` runs every :class:`~thermalfea.model.geometry_ops.GeometryOp` in order
with the OpenCASCADE kernel and returns a :class:`BuiltGeometry`. The gmsh model stays
alive in the :class:`~thermalfea.geometry.gmsh_session.GmshSession` for the mesher.

Each operation class has a handler registered with :func:`handler`, so a new operation
(for example a 3D extrusion) is a new handler, not a change to the build loop.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from types import ModuleType
from typing import Any
from uuid import uuid4

import numpy as np
from numpy import ndarray

from ..core.errors import GeometryError
from ..model import geometry_ops as ops
from ..model.model import Model
from ..model.selections import Fingerprint
from .gmsh_session import GmshSession
from .importers import import_shapes
from .topology import (
    BooleanMap,
    EntityMap,
    Reidentification,
    Topology,
    capture_topology,
)

log = logging.getLogger(__name__)

DimTag = tuple[int, int]

POINT_DIM, CURVE_DIM, SURFACE_DIM = 0, 1, 2
_MIN_SPLINE_POINTS = 2
_MIN_POLYGON_VERTICES = 3
_CURVE_END_COUNT = 2  # an open curve has a start and an end point
#: Number of points sampled along each curve for display.
POLYLINE_POINTS = 40
#: Relative tolerance when re-identifying an entity by its bounding box and measure.
SIGNATURE_TOL = 1e-7


@dataclass(frozen=True)
class ConstructionShape:
    """A point or curve that bounds no surface: its operation, sampled line [m], length [m]."""

    op_id: str
    dim: int
    line: ndarray
    length: float


@dataclass
class BuiltGeometry:
    """Result of building a model's geometry.

    Attributes
    ----------
    serial : int
        Identifies the gmsh model this object describes (``GmshSession.serial``).
    op_entities : dict of str to list of (dim, tag)
        The entities each geometry operation currently owns.
    surfaces, curves, points : dict of int to Fingerprint
        Final entities by tag, with their fingerprints.
    curve_surfaces : dict of int to list of int
        For each curve, the tags of the surfaces it bounds (two on an interface).
    point_curves : dict of int to list of int
        For each point, the tags of the curves that end at it (M11.60).
    curve_polylines : dict of int to ndarray, shape (n, 3)
        Sampled points along each curve [m], for display.
    bbox : tuple of 6 float
        ``xmin, ymin, zmin, xmax, ymax, zmax`` of the whole geometry [m].
    """

    serial: int
    op_entities: dict[str, list[DimTag]] = field(default_factory=dict)
    surfaces: dict[int, Fingerprint] = field(default_factory=dict)
    curves: dict[int, Fingerprint] = field(default_factory=dict)
    points: dict[int, Fingerprint] = field(default_factory=dict)
    curve_surfaces: dict[int, list[int]] = field(default_factory=dict)
    point_curves: dict[int, list[int]] = field(default_factory=dict)
    curve_polylines: dict[int, ndarray] = field(default_factory=dict)
    bbox: tuple[float, float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    build_id: str = field(default_factory=lambda: uuid4().hex)
    topology: Topology = field(default_factory=Topology)
    pre_fragment: Topology = field(default_factory=Topology)
    fragment_map: tuple[EntityMap, ...] = ()
    boolean_maps: tuple[BooleanMap, ...] = ()
    reidentifications: tuple[Reidentification, ...] = ()
    selection_resolution: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: points and curves that bound no surface; they are drawn but never meshed
    construction: tuple[ConstructionShape, ...] = ()

    @property
    def diagonal(self) -> float:
        """Length of the bounding-box diagonal [m]."""
        half = len(self.bbox) // 2
        return sum((self.bbox[half + i] - self.bbox[i]) ** 2 for i in range(half)) ** 0.5

    def entities(self, dim: int) -> dict[int, Fingerprint]:
        """Return the final entities of one dimension, by tag."""
        return {POINT_DIM: self.points, CURVE_DIM: self.curves, SURFACE_DIM: self.surfaces}[dim]


class BuildContext:
    """State shared by the operation handlers during one build."""

    def __init__(self, gmsh: ModuleType) -> None:
        self.gmsh = gmsh
        self.occ = gmsh.model.occ
        self.op_entities: dict[str, list[DimTag]] = {}
        #: end-point tags of the curves made by curve operations, for ordering loops
        self.curve_ends: dict[int, tuple[int, int]] = {}
        self.pre_fragment: Topology = Topology()
        self.topology: Topology = Topology()
        self.fragment_map: tuple[EntityMap, ...] = ()
        self.construction: list[ConstructionShape] = []
        self.boolean_maps: list[BooleanMap] = []
        self.reidentifications: list[Reidentification] = []

    def entities(self, op_id: str) -> list[DimTag]:
        """Entities owned by an earlier operation."""
        try:
            return self.op_entities[op_id]
        except KeyError:
            raise GeometryError(f"refers to unknown or later operation {op_id!r}") from None

    def tags(self, op_ids: list[str], dim: int) -> list[int]:
        """Tags of the entities of dimension ``dim`` owned by the given operations."""
        out: list[int] = []
        for op_id in op_ids:
            found = [t for d, t in self.entities(op_id) if d == dim]
            if not found:
                raise GeometryError(f"operation {op_id!r} has no entity of dimension {dim}")
            out.extend(found)
        return out

    def single(self, op_id: str, dim: int) -> int:
        """Tag of the one entity of dimension ``dim`` owned by an operation."""
        found = self.tags([op_id], dim)
        if len(found) != 1:
            raise GeometryError(f"operation {op_id!r} has {len(found)} entities, expected one")
        return found[0]

    # ------------------------------------------------------------------ tag tracking
    #
    # An OCC boolean reports what became of its *input* entities (outDimTagsMap), but it
    # also renumbers their boundary curves and points without saying so. Operations that
    # own such lower-dimensional entities (Point, Line, Arc, Spline) would then silently
    # point at a different curve. They are therefore re-identified geometrically: an
    # entity is the same one only if an entity with the same bounding box and measure
    # still exists; otherwise the operation loses it.

    def signature(self, entity: DimTag) -> ndarray:
        """Bounding box and measure of an entity: seven numbers that identify it."""
        dim, tag = entity
        measure = self.occ.getMass(dim, tag) if dim > POINT_DIM else 0.0
        return np.array([*self.occ.getBoundingBox(dim, tag), measure])

    def snapshot(self, exclude: list[DimTag] = ()) -> dict[DimTag, ndarray]:  # type: ignore[assignment]
        """Signatures of every owned entity except ``exclude``, taken before a change."""
        skip = set(exclude)
        out: dict[DimTag, ndarray] = {}
        for owned in self.op_entities.values():
            for entity in owned:
                if entity not in skip and entity not in out:
                    out[entity] = self.signature(entity)
        return out

    def reidentify(self, before: dict[DimTag, ndarray], *, stage: str = "op") -> None:
        """Re-find the entities of a :meth:`snapshot` after gmsh may have renumbered them.

        Each entity keeps its tag if the entity now carrying that tag uniquely matches
        its signature, moves to a match, or is dropped when missing. Several matches are
        normally coincident copies of one entity; the first is followed and the transition is
        recorded as ambiguous. Transitions are kept in :attr:`reidentifications`.
        """
        current: dict[int, tuple[ndarray, ndarray]] = {}
        table: dict[DimTag, list[DimTag]] = {}
        owners_of: dict[DimTag, tuple[str, ...]] = {
            entity: tuple(op_id for op_id, ents in self.op_entities.items() if entity in ents)
            for entity in before
        }
        matched_map: dict[DimTag, list[DimTag]] = {}
        for entity, sig in before.items():
            dim, tag = entity
            if dim not in current:
                tags = np.array([int(t) for _, t in self.occ.getEntities(dim)], dtype=np.int64)
                sigs = np.array([self.signature((dim, int(t))) for t in tags]).reshape(-1, sig.size)
                current[dim] = (tags, sigs)
            tags, sigs = current[dim]
            tol = SIGNATURE_TOL * max(1.0, float(np.abs(sig).max()))
            same = np.all(np.abs(sigs - sig) <= tol, axis=1) if tags.size else np.zeros(0, bool)
            matched_map[entity] = [(dim, int(t)) for t in tags[same]]

        for entity, candidates in matched_map.items():
            contribs = owners_of[entity]
            if not candidates:
                self.reidentifications.append(
                    Reidentification(stage, entity, (), "missing", contribs)
                )
                table[entity] = []
                continue
            if len(candidates) == 1:
                target = candidates[0]
                # Two coincident entities merged into one are one entity of both operations.
                if target != entity:
                    self.reidentifications.append(
                        Reidentification(stage, entity, (target,), "changed", contribs)
                    )
                    table[entity] = [target]
                continue
            # Multiple candidates match the geometric signature.
            if entity in candidates:
                # Its own tag still carries the same geometry. Coincident entities (two parts
                # drawn with their own lines on one interface) share a signature, so a second
                # match is not a reason to forget this one (as in the original program).
                continue
            self.reidentifications.append(
                Reidentification(stage, entity, tuple(candidates), "ambiguous", contribs)
            )
            # same box and size: follow the first, as in the original, and keep the record above
            table[entity] = [candidates[0]]
        self.apply_table(table)

    def apply_table(self, table: dict[DimTag, list[DimTag]]) -> None:
        """Replace entities by what they became in every operation and in ``curve_ends``."""
        if not table:
            return
        self.remap(list(table), list(table.values()))
        ends: dict[int, tuple[int, int]] = {}
        for curve, points in self.curve_ends.items():
            new_curve = table.get((CURVE_DIM, curve), [(CURVE_DIM, curve)])
            new_points = [table.get((POINT_DIM, p), [(POINT_DIM, p)]) for p in points]
            if new_curve and all(new_points):
                ends[new_curve[0][1]] = (new_points[0][0][1], new_points[1][0][1])
        self.curve_ends = ends

    def remap(self, inputs: list[DimTag], mapping: list[list[DimTag]]) -> None:
        """Update every operation's entities after an OCC boolean.

        ``mapping[i]`` lists what input entity ``inputs[i]`` became (``outDimTagsMap``);
        an empty list means it was consumed.
        """
        table = {entity: list(children) for entity, children in zip(inputs, mapping, strict=True)}
        for op_id, owned in self.op_entities.items():
            updated: list[DimTag] = []
            for entity in owned:
                for child in table.get(entity, [entity]):
                    if child not in updated:
                        updated.append(child)
            self.op_entities[op_id] = updated

    def forget(self, removed: list[DimTag]) -> None:
        """Drop removed entities from every operation's list."""
        gone = set(removed)
        for op_id, owned in self.op_entities.items():
            self.op_entities[op_id] = [e for e in owned if e not in gone]

    def record_curve_ends(self, entities: list[DimTag]) -> None:
        """Record the end points of curves whose ends are not known yet.

        Used for curves made by a copy, which the curve operations did not create. The
        model is synchronised so that gmsh can report each curve's boundary points.
        """
        unknown = [t for d, t in entities if d == CURVE_DIM and t not in self.curve_ends]
        if not unknown:
            return
        self.occ.synchronize()
        for tag in unknown:
            ends = self.gmsh.model.getBoundary([(CURVE_DIM, tag)], combined=False, oriented=False)
            if len(ends) == _CURVE_END_COUNT:
                self.curve_ends[tag] = (int(ends[0][1]), int(ends[1][1]))

    def descendants(self, entities: list[DimTag]) -> list[DimTag]:
        """Boundary curves and points of entities, recursively (not the entities themselves)."""
        frontier = [e for e in entities if e[0] > POINT_DIM]
        if not frontier:
            return []
        self.occ.synchronize()
        found: dict[DimTag, None] = {}
        while frontier:
            lower = [
                (int(d), int(t))
                for d, t in self.gmsh.model.getBoundary(frontier, combined=False, oriented=False)
            ]
            found.update(dict.fromkeys(lower))
            frontier = [e for e in lower if e[0] > POINT_DIM]
        return list(found)

    def curve_end_points(self) -> dict[int, frozenset[int]]:
        """End-point tags of every curve now in the model."""
        self.occ.synchronize()
        out: dict[int, frozenset[int]] = {}
        for _, tag in self.gmsh.model.getEntities(CURVE_DIM):
            ends = self.gmsh.model.getBoundary([(CURVE_DIM, tag)], combined=False, oriented=False)
            out[int(tag)] = frozenset(int(t) for _, t in ends)
        return out

    def move(self, move_fn: Callable[[list[DimTag]], None], targets: list[DimTag]) -> None:
        """Apply a transform to ``targets`` in place and keep the operations' entities.

        ``move_fn`` is one of the ``occ`` transforms (translate, rotate, ...) with its
        parameters bound. gmsh keeps the tags of the moved surfaces and curves but may
        renumber the points (and curves) below them, and the signature check of
        :meth:`reidentify` would take their new positions for a loss. Every owned point
        and curve below the targets is therefore followed explicitly: a probe point is
        placed at each such point and moved with the targets, which gives the new position
        without formulas; a curve is the one whose end points are the moved end points.
        """
        lower = set(self.descendants(targets))
        owned = {e for entities in self.op_entities.values() for e in entities}
        tracked = [e for e in lower if e in owned]
        points = [e for e in tracked if e[0] == POINT_DIM]
        curves = [e for e in tracked if e[0] == CURVE_DIM]
        for curve in curves:  # the end points are needed after the move
            self.record_curve_ends([curve])
        before = self.snapshot(exclude=targets + list(lower))
        probes = []
        for _, tag in points:
            x0, y0, _, x1, y1, _ = self.occ.getBoundingBox(POINT_DIM, tag)
            probes.append(self.occ.addPoint(0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.0))
        move_fn(targets + [(POINT_DIM, p) for p in probes])
        probe_sigs = [self.signature((POINT_DIM, p)) for p in probes]
        self.occ.remove([(POINT_DIM, p) for p in probes])
        table: dict[DimTag, list[DimTag]] = {}
        if points:
            tags = np.array([int(t) for _, t in self.occ.getEntities(POINT_DIM)], dtype=np.int64)
            sigs = np.array([self.signature((POINT_DIM, int(t))) for t in tags]).reshape(-1, 7)
            for entity, sig in zip(points, probe_sigs, strict=True):
                tol = SIGNATURE_TOL * max(1.0, float(np.abs(sig).max()))
                same = np.all(np.abs(sigs - sig) <= tol, axis=1)
                found = [int(t) for t in tags[same]]
                if entity[1] not in found:
                    table[entity] = [(POINT_DIM, found[0])] if found else []
        if curves:
            point_of = {e: table.get(e, [e]) for e in points}
            now = self.curve_end_points()
            for entity in curves:
                ends = self.curve_ends.get(entity[1])
                if ends is None:
                    continue
                new_ends = set()
                for p in ends:
                    new_p = point_of.get((POINT_DIM, p), [(POINT_DIM, p)])
                    new_ends.update(t for _, t in new_p)
                found = [t for t, e in now.items() if e == frozenset(new_ends)]
                if entity[1] not in found:
                    table[entity] = [(CURVE_DIM, found[0])] if found else []
        self.apply_table(table)
        self.reidentify(before)

    def ordered_loop(self, curve_tags: list[int]) -> list[int]:
        """Return the curves of a closed loop in chain order.

        gmsh needs the curves of a loop in the order they connect. Curves whose end
        points are known are chained by shared points; if any is unknown the given order
        is kept.
        """
        if not curve_tags or any(t not in self.curve_ends for t in curve_tags):
            return list(curve_tags)
        remaining = list(curve_tags)
        first = remaining.pop(0)
        chain = [first]
        start, end = self.curve_ends[first]
        while remaining:
            for tag in remaining:
                a, b = self.curve_ends[tag]
                if end in (a, b):
                    end = b if a == end else a
                    chain.append(tag)
                    remaining.remove(tag)
                    break
            else:
                raise GeometryError("the curves do not form a single closed loop")
        if end != start:
            raise GeometryError("the curves do not form a closed loop")
        return chain


Handler = Callable[[BuildContext, ops.GeometryOp], list[DimTag]]
_HANDLERS: dict[type, Handler] = {}


def handler(cls: type) -> Callable[[Handler], Handler]:
    """Register the function that builds operations of class ``cls``."""

    def register(fn: Handler) -> Handler:
        _HANDLERS[cls] = fn
        return fn

    return register


# ---------------------------------------------------------------------------- primitives


@handler(ops.Point)
def _point(ctx: BuildContext, op: ops.Point) -> list[DimTag]:
    return [(POINT_DIM, ctx.occ.addPoint(op.x, op.y, 0.0))]


@handler(ops.Line)
def _line(ctx: BuildContext, op: ops.Line) -> list[DimTag]:
    p1, p2 = ctx.single(op.p1, POINT_DIM), ctx.single(op.p2, POINT_DIM)
    tag = ctx.occ.addLine(p1, p2)
    ctx.curve_ends[tag] = (p1, p2)
    return [(CURVE_DIM, tag)]


@handler(ops.Arc)
def _arc(ctx: BuildContext, op: ops.Arc) -> list[DimTag]:
    start, end = ctx.single(op.p_start, POINT_DIM), ctx.single(op.p_end, POINT_DIM)
    tag = ctx.occ.addCircleArc(start, ctx.single(op.p_center, POINT_DIM), end)
    ctx.curve_ends[tag] = (start, end)
    return [(CURVE_DIM, tag)]


@handler(ops.Spline)
def _spline(ctx: BuildContext, op: ops.Spline) -> list[DimTag]:
    if len(op.points) < _MIN_SPLINE_POINTS:
        raise GeometryError("a spline needs at least two points")
    points = ctx.tags(op.points, POINT_DIM)
    tag = ctx.occ.addSpline(points)
    ctx.curve_ends[tag] = (points[0], points[-1])
    return [(CURVE_DIM, tag)]


@handler(ops.Rectangle)
def _rectangle(ctx: BuildContext, op: ops.Rectangle) -> list[DimTag]:
    if op.width <= 0.0 or op.height <= 0.0:
        raise GeometryError("rectangle width and height must be positive")
    if not 0.0 <= op.corner_radius < 0.5 * min(op.width, op.height):
        # OpenCASCADE builds a self-overlapping face for a larger radius without an error
        raise GeometryError("the corner radius must be less than half the shorter side")
    tag = ctx.occ.addRectangle(
        op.x, op.y, 0.0, op.width, op.height, roundedRadius=op.corner_radius
    )
    return [(SURFACE_DIM, tag)]


@handler(ops.Circle)
def _circle(ctx: BuildContext, op: ops.Circle) -> list[DimTag]:
    if op.radius <= 0.0:
        raise GeometryError("circle radius must be positive")
    return [(SURFACE_DIM, ctx.occ.addDisk(op.xc, op.yc, 0.0, op.radius, op.radius))]


@handler(ops.Polygon)
def _polygon(ctx: BuildContext, op: ops.Polygon) -> list[DimTag]:
    n = len(op.vertices)
    if n < _MIN_POLYGON_VERTICES:
        raise GeometryError("a polygon needs at least three vertices")
    points = [ctx.occ.addPoint(x, y, 0.0) for x, y in op.vertices]
    lines = [ctx.occ.addLine(points[i], points[(i + 1) % n]) for i in range(n)]
    loop = ctx.occ.addCurveLoop(lines)
    return [(SURFACE_DIM, ctx.occ.addPlaneSurface([loop]))]


@handler(ops.SurfaceFromCurves)
def _surface_from_curves(ctx: BuildContext, op: ops.SurfaceFromCurves) -> list[DimTag]:
    loops = [
        ctx.occ.addCurveLoop(ctx.ordered_loop(ctx.tags(curves, CURVE_DIM)))
        for curves in (op.curves, *op.holes)
    ]
    return [(SURFACE_DIM, ctx.occ.addPlaneSurface(loops))]


# ------------------------------------------------------- booleans, transforms, delete


@handler(ops.Boolean)
def _boolean(ctx: BuildContext, op: ops.Boolean) -> list[DimTag]:
    objects = [e for op_id in op.objects for e in ctx.entities(op_id)]
    tools = [e for op_id in op.tools for e in ctx.entities(op_id)]
    if not objects or not tools:
        raise GeometryError("a boolean needs at least one object and one tool")
    operation = {"union": ctx.occ.fuse, "cut": ctx.occ.cut, "intersect": ctx.occ.intersect}[
        op.kind
    ]
    before = ctx.snapshot(exclude=objects + tools)
    result, mapping = operation(objects, tools)
    inputs = objects + tools
    ctx.boolean_maps.append(
        BooleanMap(
            operation=op.id,
            kind=op.kind,
            inputs=tuple(
                EntityMap(src, tuple((int(d), int(t)) for d, t in targets))
                for src, targets in zip(inputs, mapping, strict=True)
            ),
        )
    )
    ctx.remap(inputs, mapping)
    ctx.reidentify(before, stage=f"boolean:{op.id}")
    return [(int(d), int(t)) for d, t in result]


def _mirror_plane(params: dict[str, float]) -> tuple[float, float, float, float]:
    """Plane ``a x + b y + c z + d = 0`` containing the mirror line and the z axis."""
    x0, y0, x1, y1 = (params[k] for k in ("x0", "y0", "x1", "y1"))
    a, b = -(y1 - y0), x1 - x0
    norm = math.hypot(a, b)
    if norm == 0.0:
        raise GeometryError("the two points of a mirror line coincide")
    return a / norm, b / norm, 0.0, -(a * x0 + b * y0) / norm


@handler(ops.Transform)
def _transform(ctx: BuildContext, op: ops.Transform) -> list[DimTag]:
    targets = [e for op_id in op.targets for e in ctx.entities(op_id)]
    if not targets:
        raise GeometryError("a transform needs at least one target")
    if op.copy:
        targets = [(int(d), int(t)) for d, t in ctx.occ.copy(targets)]
        ctx.record_curve_ends(targets)
    q = op.params

    def move(entities: list[DimTag]) -> None:
        try:
            if op.kind == "translate":
                ctx.occ.translate(entities, q["dx"], q["dy"], 0.0)
            elif op.kind == "rotate":
                ctx.occ.rotate(entities, q["cx"], q["cy"], 0.0, 0.0, 0.0, 1.0, q["angle"])
            elif op.kind == "mirror":
                ctx.occ.mirror(entities, *_mirror_plane(q))
            else:
                f = q["factor"]
                if f <= 0.0:
                    raise GeometryError("scale factor must be positive")
                ctx.occ.dilate(entities, q["cx"], q["cy"], 0.0, f, f, f)
        except KeyError as exc:
            raise GeometryError(f"{op.kind} transform lacks parameter {exc}") from None

    if op.copy:
        move(targets)
    else:
        # moving a shape moves (and may renumber) what lies below it; see BuildContext.move
        ctx.move(move, targets)
    return targets


@handler(ops.Delete)
def _delete(ctx: BuildContext, op: ops.Delete) -> list[DimTag]:
    targets = [e for op_id in op.targets for e in ctx.entities(op_id)]
    before = ctx.snapshot(exclude=targets)
    ctx.occ.remove(targets, recursive=True)
    ctx.forget(targets)
    ctx.reidentify(before)
    return []


@handler(ops.ImportFile)
def _import_file(ctx: BuildContext, op: ops.ImportFile) -> list[DimTag]:
    return import_shapes(ctx.occ, op.path, op.format, op.scale)


# ----------------------------------------------------------------- finishing the model


def _fragment_and_clean(ctx: BuildContext) -> None:
    """Make the surfaces conformal and drop construction geometry.

    One ``occ.fragment`` over all surfaces makes neighbouring regions share their curves.
    Curves and points that bound no surface afterwards (construction points, unused
    lines) are removed, so that nothing is meshed without a parent element.
    """
    occ, model = ctx.occ, ctx.gmsh.model
    occ.synchronize()
    ctx.pre_fragment = capture_topology(ctx.gmsh, ctx.op_entities)
    surfaces = [(int(d), int(t)) for d, t in occ.getEntities(SURFACE_DIM)]
    if len(surfaces) > 1:
        before = ctx.snapshot(exclude=surfaces)
        _, mapping = occ.fragment(surfaces, [])
        ctx.fragment_map = tuple(
            EntityMap(src, tuple((int(d), int(t)) for d, t in targets))
            for src, targets in zip(surfaces, mapping, strict=True)
        )
        ctx.remap(surfaces, mapping)
        ctx.reidentify(before, stage="fragment")
    else:
        ctx.fragment_map = tuple(EntityMap(s, (s,)) for s in surfaces)
    occ.synchronize()
    for dim in range(SURFACE_DIM - 1, -1, -1):
        dangling = [
            (dim, int(tag))
            for _, tag in model.getEntities(dim)
            if len(model.getAdjacencies(dim, tag)[0]) == 0
        ]
        if dangling:
            ctx.construction += _construction(ctx, dangling)
            occ.remove(dangling, recursive=False)
            occ.synchronize()
    alive = {(int(d), int(t)) for d, t in model.getEntities()}
    for op_id, owned in ctx.op_entities.items():
        ctx.op_entities[op_id] = [e for e in owned if e in alive]
    ctx.topology = capture_topology(ctx.gmsh, ctx.op_entities)


def _construction(ctx: BuildContext, dangling: list[DimTag]) -> list[ConstructionShape]:
    """Display data of points and curves an operation made that bound no surface yet."""
    model = ctx.gmsh.model
    owners = {e: op_id for op_id, owned in ctx.op_entities.items() for e in owned}
    out = []
    for dim, tag in dangling:
        if (dim, tag) not in owners:
            continue  # the end point of a line, not something the owner made by itself
        if dim == POINT_DIM:
            line, length = np.asarray(model.getValue(dim, tag, [])).reshape(1, -1), 0.0
        else:
            lo, hi = model.getParametrizationBounds(dim, tag)
            line = np.asarray(model.getValue(dim, tag, np.linspace(
                lo[0], hi[0], POLYLINE_POINTS))).reshape(POLYLINE_POINTS, -1)
            length = float(ctx.occ.getMass(dim, tag))
        out.append(ConstructionShape(owners[(dim, tag)], dim, line, length))
    return out


def _fingerprint(ctx: BuildContext, dim: int, tag: int) -> Fingerprint:
    model = ctx.gmsh.model
    if dim == POINT_DIM:
        center = tuple(float(v) for v in model.getValue(dim, tag, []))
        return Fingerprint(dim, center, 0.0, center + center)
    return Fingerprint(
        dim,
        tuple(float(v) for v in ctx.occ.getCenterOfMass(dim, tag)),
        float(ctx.occ.getMass(dim, tag)),
        tuple(float(v) for v in model.getBoundingBox(dim, tag)),
    )


def _describe(ctx: BuildContext, serial: int) -> BuiltGeometry:
    """Collect the final entities, fingerprints, adjacency and display polylines."""
    model = ctx.gmsh.model
    built = BuiltGeometry(
        serial=serial,
        op_entities=ctx.op_entities,
        topology=ctx.topology,
        pre_fragment=ctx.pre_fragment,
        fragment_map=ctx.fragment_map,
        boolean_maps=tuple(ctx.boolean_maps),
        reidentifications=tuple(ctx.reidentifications),
        construction=tuple(ctx.construction),
    )
    for dim in (POINT_DIM, CURVE_DIM, SURFACE_DIM):
        target = built.entities(dim)
        for _, tag in model.getEntities(dim):
            target[int(tag)] = _fingerprint(ctx, dim, int(tag))
    for tag in built.curves:
        upward, downward = model.getAdjacencies(CURVE_DIM, tag)
        built.curve_surfaces[tag] = sorted(int(t) for t in upward)
        for point in downward:
            built.point_curves.setdefault(int(point), []).append(tag)
        lo, hi = model.getParametrizationBounds(CURVE_DIM, tag)
        u = np.linspace(lo[0], hi[0], POLYLINE_POINTS)
        built.curve_polylines[tag] = np.asarray(model.getValue(CURVE_DIM, tag, u)).reshape(
            POLYLINE_POINTS, -1
        )
    if built.points:
        built.bbox = tuple(float(v) for v in model.getBoundingBox(-1, -1))
    return built


# --------------------------------------------------------------------------------- build


def replay(ctx: BuildContext, model: Model) -> None:
    """Run every geometry operation of the model, filling ``ctx.op_entities``."""
    for op in model.geometry:
        if op.id in ctx.op_entities:
            raise GeometryError(f"duplicate geometry operation id {op.id!r}")
        fn = _HANDLERS.get(type(op))
        if fn is None:
            raise GeometryError(
                f"operation {op.id!r}: {type(op).__name__} is not supported by the builder"
            )
        try:
            ctx.op_entities[op.id] = fn(ctx, op)
        except GeometryError as exc:
            raise GeometryError(f"operation {op.id!r} ({type(op).__name__}): {exc}") from None
        except Exception as exc:  # gmsh raises plain Exception
            raise GeometryError(
                f"operation {op.id!r} ({type(op).__name__}) failed in gmsh: {exc}"
            ) from exc


def build(model: Model) -> BuiltGeometry:
    """Build the geometry of a model in gmsh.

    Parameters
    ----------
    model : Model
        Its ``geometry`` list is replayed in order.

    Returns
    -------
    BuiltGeometry
        Describes the gmsh model, which stays in the session for meshing.

    Raises
    ------
    GeometryError
        If an operation is invalid or gmsh fails; the message names the operation.
    """
    session = GmshSession.get()
    with session.fresh_model(session.next_model_name(model.name or "model")) as gmsh:
        ctx = BuildContext(gmsh)
        replay(ctx, model)
        try:
            _fragment_and_clean(ctx)
            return _describe(ctx, session.serial)
        except GeometryError:
            raise
        except Exception as exc:
            raise GeometryError(f"gmsh could not finish the geometry: {exc}") from exc
