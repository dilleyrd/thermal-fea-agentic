"""Mesh generation with gmsh and extraction into a plain :class:`Mesh` (Data §2).

``generate(model, built)`` meshes the geometry held by the gmsh session, then copies the
result into NumPy arrays: nodes renumbered to dense 0-based indices, elements grouped by
registered element type, and one facet per element side lying on a geometry curve,
oriented with its parent element on the left.
"""

from __future__ import annotations

import logging
from types import ModuleType

import numpy as np
from numpy import ndarray

from ..core.errors import MeshError, ModelError
from ..core.mesh import ElementBlock, FacetBlock, Mesh, jacobians
from ..core.registry import ElementType, element, element_by_gmsh_type
from ..geometry.builder import BuiltGeometry
from ..geometry.gmsh_session import GmshSession
from ..model.model import Model
from ..model.selections import StaleSelectionError, resolve
from ..model.settings import Refinement

log = logging.getLogger(__name__)

_ALGORITHMS = {"delaunay": 5, "frontal": 6, "frontal_quad": 8}
_PART_DIM = 2  # parts are surfaces
_SPATIAL = 3  # gmsh always returns three coordinates per node
_LINE_ENDS = 2  # a line facet is identified by its two end nodes (stored first)
_DISTANCE_SAMPLING = 100  # points per curve used by gmsh's distance field
_TRANSFINITE_SIDES = (3, 4)  # a transfinite surface has three or four sides
_MAX_SIDES_PER_EDGE = 2  # boundary edge: one element; interface edge: two


def _top_dim(built: BuiltGeometry) -> int:
    """Dimension of the meshed entities: the highest dimension that has entities."""
    for dim in (2, 1, 0):
        if built.entities(dim):
            return dim
    raise MeshError("the geometry is empty; there is nothing to mesh")


# ------------------------------------------------------------------------- generation


def apply_settings(gmsh: ModuleType, model: Model, built: BuiltGeometry, dim: int) -> None:
    """Translate the model's :class:`MeshSettings` into gmsh options and constraints."""
    settings = model.mesh_settings
    option = gmsh.option.setNumber
    option("Mesh.MeshSizeMin", 0.0)
    option("Mesh.MeshSizeMax", settings.global_size)
    option("Mesh.MeshSizeExtendFromBoundary", 1)
    option("Mesh.MeshSizeFromPoints", 1)
    option("Mesh.MeshSizeFromCurvature", 0)
    option("Mesh.Algorithm", _ALGORITHMS[settings.algorithm])
    option("Mesh.ElementOrder", settings.order)
    option("Mesh.SecondOrderIncomplete", 1)  # 8-node, not 9-node, quads
    option("Mesh.Smoothing", settings.smoothing_passes)
    option("Mesh.RecombineAll", 0)
    # constraints and fields of an earlier generation must not leak into this one
    gmsh.model.mesh.removeConstraints()
    for field_tag in gmsh.model.mesh.field.list():
        gmsh.model.mesh.field.remove(field_tag)
    gmsh.model.mesh.setSize(gmsh.model.getEntities(0), settings.global_size)
    if settings.element_shape == "quad":
        for tag in built.entities(dim):
            gmsh.model.mesh.setRecombine(dim, tag)
    if settings.part_sizes and dim == _PART_DIM:
        _apply_part_size_controls(gmsh, model, built)
    else:
        _apply_size_controls(gmsh, model, built)
    _apply_structured(gmsh, model, built, dim)


def _selection_tags(model: Model, built: BuiltGeometry, name: str, dims: tuple[int, ...]) -> tuple:
    """Dimension and current tags of a selection used by a mesh control."""
    selection = model.selections.get(name)
    if selection is None:
        raise MeshError(f"mesh settings refer to unknown selection {name!r}")
    if selection.dim not in dims:
        raise MeshError(
            f"selection {name!r} has dimension {selection.dim}; this mesh control needs "
            f"dimension {' or '.join(map(str, dims))}"
        )
    try:
        return selection.dim, resolve(selection, built)
    except StaleSelectionError as exc:
        raise MeshError(str(exc)) from None


def _apply_size_controls(gmsh: ModuleType, model: Model, built: BuiltGeometry) -> None:
    """Point sizes, curve sizes and distance-based refinements (as a background field)."""
    settings = model.mesh_settings
    field = gmsh.model.mesh.field
    fields: list[int] = []
    for name, size in settings.point_sizes.items():
        if not size > 0.0:
            raise MeshError(f"point size for {name!r} must be positive")
        _, tags = _selection_tags(model, built, name, (0,))
        gmsh.model.mesh.setSize([(0, t) for t in tags], size)
    for name, size in settings.curve_sizes.items():
        if not size > 0.0:
            raise MeshError(f"curve size for {name!r} must be positive")
        _, tags = _selection_tags(model, built, name, (1,))
        tag = field.add("Constant")
        field.setNumbers(tag, "CurvesList", tags)
        field.setNumber(tag, "IncludeBoundary", 1)
        field.setNumber(tag, "VIn", size)
        field.setNumber(tag, "VOut", settings.global_size)
        fields.append(tag)
    for r in settings.refinements:
        fields.append(_refinement_field(gmsh, model, built, r))
    if fields:
        combined = field.add("Min")
        field.setNumbers(combined, "FieldsList", fields)
    else:
        # gmsh keeps the tag of a removed background field, and a later quadratic quad
        # mesh then reads the deleted field (an access violation that leaves the session
        # unusable). A background field is therefore always set; the global size is the
        # upper bound anyway (Mesh.MeshSizeMax), so this one changes no element size.
        combined = field.add("MathEval")
        field.setString(combined, "F", repr(float(settings.global_size)))
    field.setAsBackgroundMesh(combined)


def _refinement_field(gmsh: ModuleType, model: Model, built: BuiltGeometry, r: Refinement) -> int:
    """Threshold field of one distance refinement; returns its gmsh tag."""
    field = gmsh.model.mesh.field
    if not r.selection:
        raise MeshError("a refinement has no selection; choose the points or curves it uses")
    if not (0.0 < r.size_min <= r.size_max and 0.0 <= r.dist_min < r.dist_max):
        raise MeshError(
            f"refinement on {r.selection!r} needs 0 < size_min <= size_max and "
            "0 <= dist_min < dist_max"
        )
    sel_dim, tags = _selection_tags(model, built, r.selection, (0, 1))
    distance = field.add("Distance")
    field.setNumbers(distance, "PointsList" if sel_dim == 0 else "CurvesList", tags)
    field.setNumber(distance, "Sampling", _DISTANCE_SAMPLING)
    threshold = field.add("Threshold")
    field.setNumber(threshold, "InField", distance)
    field.setNumber(threshold, "SizeMin", r.size_min)
    field.setNumber(threshold, "SizeMax", r.size_max)
    field.setNumber(threshold, "DistMin", r.dist_min)
    field.setNumber(threshold, "DistMax", r.dist_max)
    return threshold


def part_targets(model: Model, built: BuiltGeometry) -> dict[int, float]:
    """Target element size [m] of every surface: its part size, else the global size.

    A surface named by several part sizes takes the finest of them.
    """
    targets: dict[int, float] = {}
    for name, size in model.mesh_settings.part_sizes.items():
        if not size > 0.0:
            raise MeshError(f"part size for {name!r} must be positive")
        _, tags = _selection_tags(model, built, name, (_PART_DIM,))
        for tag in tags:
            targets[tag] = min(size, targets.get(tag, size))
    return {t: targets.get(t, model.mesh_settings.global_size) for t in built.entities(_PART_DIM)}


def _apply_part_size_controls(gmsh: ModuleType, model: Model, built: BuiltGeometry) -> None:
    """Size controls when some parts have their own target size.

    Each surface has a base size: its part size, else the global size (or a refinement's far
    size where that is finer, as without part sizes). The requested size is the finest of
    the base sizes of the surfaces meeting at a location and of every local request there.
    Shared curves therefore take the finer side, and gmsh grows the elements from them into
    the coarser part.
    """
    settings = model.mesh_settings
    mesh = gmsh.model.mesh
    field = mesh.field
    parts = part_targets(model, built)
    sized: set[int] = set()
    for name in settings.part_sizes:
        sized.update(_selection_tags(model, built, name, (_PART_DIM,))[1])
    far = min([settings.global_size, *(r.size_max for r in settings.refinements)])
    base = {t: (size if t in sized else min(size, far)) for t, size in parts.items()}
    largest = max([settings.global_size, *parts.values()])
    gmsh.option.setNumber("Mesh.MeshSizeMax", largest)

    by_size: dict[float, list[int]] = {}
    for tag, size in base.items():
        by_size.setdefault(size, []).append(tag)
    fields: list[int] = []

    def constant(key: str, tags: list[int], size: float) -> None:
        tag = field.add("Constant")
        field.setNumbers(tag, key, tags)
        field.setNumber(tag, "IncludeBoundary", 1)
        field.setNumber(tag, "VIn", size)
        field.setNumber(tag, "VOut", largest)
        fields.append(tag)

    for size, tags in sorted(by_size.items()):
        constant("SurfacesList", sorted(tags), size)
    # geometry points: the finest surface that meets there, else the global size
    at_point: dict[int, float] = {}
    for tag, size in base.items():
        for _, p in gmsh.model.getBoundary(
            [(_PART_DIM, tag)], combined=False, oriented=False, recursive=True
        ):
            at_point[int(p)] = min(size, at_point.get(int(p), size))
    for point, size in at_point.items():
        mesh.setSize([(0, point)], size)

    for name, size in settings.point_sizes.items():
        if not size > 0.0:
            raise MeshError(f"point size for {name!r} must be positive")
        _, tags = _selection_tags(model, built, name, (0,))
        for t in tags:
            mesh.setSize([(0, t)], min(size, at_point.get(t, size)))
    for name, size in settings.curve_sizes.items():
        if not size > 0.0:
            raise MeshError(f"curve size for {name!r} must be positive")
        constant("CurvesList", _selection_tags(model, built, name, (1,))[1], size)
    for r in settings.refinements:
        threshold = _refinement_field(gmsh, model, built, r)
        field.setNumber(threshold, "StopAtDistMax", 1)  # beyond it the base size applies
        fields.append(threshold)
    combined = field.add("Min")
    field.setNumbers(combined, "FieldsList", fields)
    field.setAsBackgroundMesh(combined)


def _boundary_loops(gmsh: ModuleType, dim: int, surface: int) -> list[list[int]]:
    """Boundary curves of a surface, split into closed loops and ordered along each loop.

    The loops are found from the curves' end points: curves that share a point belong to
    the same loop.
    """
    curves = [abs(int(t)) for _, t in gmsh.model.getBoundary([(dim, surface)])]
    ends: dict[int, list[int]] = {}
    for c in curves:
        found = gmsh.model.getBoundary([(dim - 1, c)], combined=False, oriented=False)
        ends[c] = [int(t) for _, t in found]
    loops: list[list[int]] = []
    remaining = list(curves)
    while remaining:
        chain = [remaining.pop(0)]
        point = ends[chain[0]][-1]
        while True:
            nxt = next((c for c in remaining if point in ends[c]), None)
            if nxt is None:
                break
            remaining.remove(nxt)
            chain.append(nxt)
            point = ends[nxt][0] if ends[nxt][-1] == point else ends[nxt][-1]
        loops.append(chain)
    return loops


def _components(groups: list[list[int]]) -> list[set[int]]:
    """Merge groups of curves that share a curve (union-find on the curve tags)."""
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for group in groups:
        root = find(group[0])
        for c in group[1:]:
            parent[find(c)] = root
    out: dict[int, set[int]] = {}
    for c in list(parent):
        out.setdefault(find(c), set()).add(c)
    return list(out.values())


def _apply_structured(gmsh: ModuleType, model: Model, built: BuiltGeometry, dim: int) -> None:
    """Transfinite curve divisions and transfinite (structured) surfaces.

    Sides that must carry the same number of elements (opposite pairs of a four-sided
    surface, all sides of a three-sided one) are joined into connected components over
    all structured surfaces, so the result does not depend on the order of the surfaces.
    A component takes the explicit division count of its curves, or else the largest
    automatic count among them.
    """
    settings = model.mesh_settings
    targets = part_targets(model, built) if settings.part_sizes and dim == _PART_DIM else {}
    curve_target: dict[int, float] = {}
    explicit: dict[int, int] = {}
    named: dict[int, str] = {}
    for name, n in settings.curve_divisions.items():
        if n < 1:
            raise MeshError(f"curve divisions for {name!r} must be at least 1")
        _, tags = _selection_tags(model, built, name, (1,))
        explicit.update(dict.fromkeys(tags, int(n)))

    groups: list[list[int]] = []
    surfaces_done: list[int] = []
    for name in settings.structured_surfaces:
        _, surfaces = _selection_tags(model, built, name, (dim,))
        for surface in surfaces:
            loops = _boundary_loops(gmsh, dim, surface)
            if len(loops) > 1:
                raise MeshError(
                    f"structured meshing needs a 3- or 4-sided surface without holes; a "
                    f"surface of selection {name!r} has a hole"
                )
            boundary = loops[0]
            if len(boundary) not in _TRANSFINITE_SIDES:
                raise MeshError(
                    f"structured meshing needs a 3- or 4-sided surface; a surface of "
                    f"selection {name!r} has {len(boundary)} boundary curves"
                )
            if len(boundary) == min(_TRANSFINITE_SIDES):
                groups.append(boundary)
            else:
                groups.extend([boundary[0::2], boundary[1::2]])
            for c in boundary:
                named.setdefault(c, name)
                size = targets.get(surface, settings.global_size)
                curve_target[c] = min(size, curve_target.get(c, size))
            surfaces_done.append(surface)

    divisions = dict(explicit)
    for component in _components(groups):
        given = {explicit[c] for c in component if c in explicit}
        if len(given) > 1:
            names = sorted({named[c] for c in component})
            raise MeshError(
                f"structured surface in {names}: opposite sides (or sides shared with "
                f"another structured surface) have different numbers of divisions "
                f"{sorted(given)}"
            )
        n = given.pop() if given else max(
            max(1, round(built.curves[c].measure / curve_target[c])) for c in component
        )
        divisions.update(dict.fromkeys(component, n))
    for surface in surfaces_done:
        gmsh.model.mesh.setTransfiniteSurface(surface)

    for curve, n in divisions.items():
        gmsh.model.mesh.setTransfiniteCurve(curve, n + 1)


# ------------------------------------------------------------------------- extraction


def _reversal_permutation(et: ElementType) -> ndarray:
    """Node permutation that reverses the orientation of an element with line facets.

    The corners are reversed keeping the first one, and each mid-side node follows the
    side it lies on. Derived from the registered facet table, so it holds for any element
    whose facets form a closed chain of lines.
    """
    facets = np.asarray(et.facets)
    corners = facets[:, 0]
    new_corners = np.concatenate([corners[:1], corners[:0:-1]])
    perm = list(new_corners)
    by_ends = {frozenset((int(f[0]), int(f[1]))): f for f in facets}
    n = len(new_corners)
    for i in range(n):  # loop over the sides of one reference element
        side = by_ends[frozenset((int(new_corners[i]), int(new_corners[(i + 1) % n])))]
        perm.extend(int(v) for v in side[:1:-1])
    return np.asarray(perm, dtype=np.int64)


def _element_blocks(
    gmsh: ModuleType, built: BuiltGeometry, dim: int, index_of: ndarray, nodes: ndarray
) -> list[ElementBlock]:
    conn_by_type: dict[str, list[ndarray]] = {}
    region_by_type: dict[str, list[ndarray]] = {}
    for tag in sorted(built.entities(dim)):
        types, _, node_tags = gmsh.model.mesh.getElements(dim, tag)
        for gmsh_type, flat in zip(types, node_tags, strict=True):
            try:
                et = element_by_gmsh_type(int(gmsh_type))
            except ModelError:
                raise MeshError(
                    f"gmsh produced elements of unsupported type {int(gmsh_type)}"
                ) from None
            if et.dim != dim:
                raise MeshError(f"element type {et.name} cannot be used in a {dim}D mesh")
            conn = index_of[np.asarray(flat, dtype=np.int64).reshape(-1, et.n_nodes)]
            conn_by_type.setdefault(et.name, []).append(conn)
            region_by_type.setdefault(et.name, []).append(
                np.full(conn.shape[0], tag, dtype=np.int32)
            )
    blocks: list[ElementBlock] = []
    next_id = 0
    for name in sorted(conn_by_type):
        et = element(name)
        conn = np.concatenate(conn_by_type[name])
        # gmsh orients elements with the surface normal, which may point to -z
        centre = et.quadrature[0].mean(axis=0, keepdims=True)
        inverted = np.linalg.det(jacobians(name, nodes[conn], centre)[:, 0]) < 0.0
        if inverted.any():
            conn[inverted] = conn[inverted][:, _reversal_permutation(et)]
        n = conn.shape[0]
        blocks.append(
            ElementBlock(
                etype=name,
                conn=conn,
                region=np.concatenate(region_by_type[name]),
                elem_ids=np.arange(next_id, next_id + n, dtype=np.int64),
            )
        )
        next_id += n
    if not blocks:
        raise MeshError("gmsh produced no elements")
    return blocks


def _side_table(blocks: list[ElementBlock], n_nodes: int) -> dict[str, tuple[ndarray, ...]]:
    """All element sides, per facet type, sorted by (end-node key, region, element id)."""
    parts: dict[str, list[tuple[ndarray, ndarray, ndarray]]] = {}
    for b in blocks:
        et = element(b.etype)
        sides = b.conn[:, et.facets]  # (e, n_sides, n_side_nodes)
        n_sides = sides.shape[1]
        flat = sides.reshape(-1, sides.shape[-1])
        parts.setdefault(et.facet_type, []).append(
            (flat, np.repeat(b.elem_ids, n_sides), np.repeat(b.region, n_sides))
        )
    table: dict[str, tuple[ndarray, ...]] = {}
    for facet_type, items in parts.items():
        conn = np.concatenate([i[0] for i in items])
        elem = np.concatenate([i[1] for i in items])
        region = np.concatenate([i[2] for i in items])
        key = _end_key(conn, n_nodes)
        order = np.lexsort((elem, region, key))
        table[facet_type] = (key[order], conn[order], elem[order])
    return table


def _end_key(conn: ndarray, n_nodes: int) -> ndarray:
    """One integer per side or edge, the same for both directions of travel."""
    ends = np.sort(conn[:, :_LINE_ENDS], axis=1)
    return ends[:, 0] * np.int64(n_nodes) + ends[:, 1]


def _facet_blocks(
    gmsh: ModuleType,
    built: BuiltGeometry,
    dim: int,
    index_of: ndarray,
    blocks: list[ElementBlock],
    n_nodes: int,
) -> list[FacetBlock]:
    sides = _side_table(blocks, n_nodes)
    collected: dict[str, list[tuple[ndarray, ndarray, ndarray]]] = {}
    for tag in sorted(built.entities(dim - 1)):
        types, _, node_tags = gmsh.model.mesh.getElements(dim - 1, tag)
        for gmsh_type, flat in zip(types, node_tags, strict=True):
            try:
                ft = element_by_gmsh_type(int(gmsh_type))
            except ModelError:
                raise MeshError(
                    f"gmsh produced boundary elements of unsupported type {int(gmsh_type)}"
                ) from None
            if ft.name not in sides:
                raise MeshError(f"boundary elements of type {ft.name} match no element side")
            edges = index_of[np.asarray(flat, dtype=np.int64).reshape(-1, ft.n_nodes)]
            key, side_conn, side_elem = sides[ft.name]
            wanted = _end_key(edges, n_nodes)
            first = np.searchsorted(key, wanted, side="left")
            count = np.searchsorted(key, wanted, side="right") - first
            bad = (count < 1) | (count > _MAX_SIDES_PER_EDGE)
            if bad.any():
                raise MeshError(
                    f"curve {tag}: {int(bad.sum())} edge(s) do not lie on exactly one or "
                    "two elements"
                )
            # the first match has the lowest region id; its side is already oriented with
            # that element on the left, mid-side node included
            collected.setdefault(ft.name, []).append(
                (side_conn[first], np.full(edges.shape[0], tag, dtype=np.int32), side_elem[first])
            )
    return [
        FacetBlock(
            etype=name,
            conn=np.concatenate([c[0] for c in items]),
            entity=np.concatenate([c[1] for c in items]),
            parent_elem=np.concatenate([c[2] for c in items]),
        )
        for name, items in sorted(collected.items())
    ]


def extract(gmsh: ModuleType, model: Model, built: BuiltGeometry, dim: int) -> Mesh:
    """Copy the current gmsh mesh into a :class:`Mesh`."""
    all_tags, coords, _ = gmsh.model.mesh.getNodes()
    all_tags = np.asarray(all_tags, dtype=np.int64)
    if all_tags.size == 0:
        raise MeshError("gmsh produced no nodes")
    coords = np.asarray(coords, dtype=float).reshape(-1, _SPATIAL)

    # nodes used by the elements, renumbered densely in order of their gmsh tag
    used_tags = []
    for tag in built.entities(dim):
        _, _, node_tags = gmsh.model.mesh.getElements(dim, tag)
        used_tags.extend(np.asarray(t, dtype=np.int64) for t in node_tags)
    if not used_tags:
        raise MeshError("gmsh produced no elements")
    used = np.unique(np.concatenate(used_tags))
    index_of = np.full(int(all_tags.max()) + 1, -1, dtype=np.int64)
    index_of[used] = np.arange(used.size)
    position = np.full(int(all_tags.max()) + 1, -1, dtype=np.int64)
    position[all_tags] = np.arange(all_tags.size)
    nodes = coords[position[used], :dim].copy()

    blocks = _element_blocks(gmsh, built, dim, index_of, nodes)
    facets = _facet_blocks(gmsh, built, dim, index_of, blocks, used.size)

    point_nodes: dict[int, int] = {}
    for tag in built.points:
        tags, _, _ = gmsh.model.mesh.getNodes(0, tag)
        if len(tags) and index_of[int(tags[0])] >= 0:
            point_nodes[tag] = int(index_of[int(tags[0])])

    node_sets: dict[str, ndarray] = {}
    for name, selection in model.selections.items():
        try:
            tags = resolve(selection, built)
        except StaleSelectionError:
            continue  # reported by validation, not here
        found = [
            np.asarray(gmsh.model.mesh.getNodes(selection.dim, t, includeBoundary=True)[0])
            for t in tags
        ]
        idx = index_of[np.concatenate(found).astype(np.int64)] if found else np.empty(0, int)
        node_sets[name] = np.unique(idx[idx >= 0])

    return Mesh(
        dim=dim,
        nodes=nodes,
        blocks=blocks,
        facets=facets,
        node_sets=node_sets,
        point_nodes=point_nodes,
        axisymmetric=model.axisymmetric,
    )


def generate(model: Model, built: BuiltGeometry) -> Mesh:
    """Mesh a built geometry.

    Parameters
    ----------
    model : Model
        Supplies the mesh settings, the selections and the analysis type.
    built : BuiltGeometry
        The current build of the model; its gmsh model must still be in the session.

    Returns
    -------
    Mesh
        Validated mesh. The region id of an element is the tag of its surface; the
        entity of a facet is the tag of its curve.

    Raises
    ------
    MeshError
        If gmsh fails or produces something unusable.
    GeometryError
        If the geometry has been rebuilt since ``built`` was made.
    """
    dim = _top_dim(built)
    with GmshSession.get().use(built.serial) as gmsh:
        try:
            gmsh.model.mesh.clear()
            apply_settings(gmsh, model, built, dim)
            gmsh.model.mesh.generate(dim)
        except MeshError:
            raise
        except Exception as exc:  # gmsh raises plain Exception
            raise MeshError(f"gmsh could not mesh the geometry: {exc}") from exc
        mesh = extract(gmsh, model, built, dim)
    mesh.validate()
    log.info("mesh: %d nodes, %d elements", mesh.n_nodes, mesh.n_elements)
    return mesh
