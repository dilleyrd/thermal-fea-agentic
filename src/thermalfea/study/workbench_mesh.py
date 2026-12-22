"""Read-only projection of a native plate mesh for the Workbench (3B).

One projection serves two sources that must never be confused:

* an **inspection mesh**, generated on request from the saved revision, held in memory only
  and never solved; and
* a **run mesh**, read from a verified run's own stored results (never regenerated).

:func:`project` takes a validated native :class:`~thermalfea.core.mesh.Mesh` of linear
triangles and the rectangle and edge conditions of *that* case. It checks the arithmetic a
reader relies on (area, bounds, side lengths, exterior coverage), joins
:func:`thermalfea.meshing.quality.report` by element id and returns a compact summary plus,
separately, the arrays a drawing needs. Nothing here meshes, solves or writes.

Conventions (also returned as ``conventions``): SI units; node numbers are the 0-based row
of the native node array; element numbers are the native global ``elem_ids`` (0-based,
unique), not row positions; each triangle lists its nodes counterclockwise.

Boundary association. Exterior edges are the triangle sides used by exactly one triangle,
reconstructed from connectivity. Each must lie on exactly one side of the case's rectangle
within ``1e-9 x max(width, height)``. The native facet tags (stored in the results file, or
from the mesh just generated) must name the same segments, one geometry curve per side, or
the association fails visibly.

Content identity. ``mesh_id`` is ``mesh-`` plus the first 16 hex digits of the SHA-256 of,
in order: an ASCII header with the schema and array shapes, the node coordinates [m] as
little-endian float64 in row order (x, y), the connectivity as little-endian int64 in row
order and the element ids as little-endian int64. Boundary associations are not part of it;
``boundary_digest`` covers them. Equal ids mean equal arrays, whichever operation made
them; they never mean that one source was used by the other.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

import numpy as np
from numpy import ndarray

from ..core.errors import MeshError
from ..core.mesh import Mesh
from ..meshing import quality
from . import plate_definition as pdef

CONTENT_SCHEMA = "thermalfea-mesh-content/1"
#: Relative tolerance for total area, side lengths and position on the rectangle.
REL_TOL = 1e-8
_ON_SIDE = 1e-9
#: Limit of one inspection. Gmsh cannot be interrupted inside the server process, so the
#: request itself is bounded: 60,000 triangles take about 2.5 s to generate and about 5 MB
#: to send, and still redraw promptly. A saved revision above it can be solved and
#: measured; only its triangles are not drawn.
MAX_DRAWN_TRIANGLES = 60_000

CONVENTIONS = {
    "units": "SI: coordinates and lengths in m, areas in m², angles in degrees",
    "node_numbers": "0-based row in the native node array",
    "element_numbers": "native global element id (0-based), not a row position",
    "triangle_nodes": "three corner nodes, counterclockwise",
    "content_id": f"{CONTENT_SCHEMA}: SHA-256 of the exact node, connectivity and element-id "
                  "arrays; boundary associations are digested separately",
}
METRICS = {
    "min_angle_deg": "smallest interior angle of a triangle (60 is equilateral)",
    "aspect_ratio": "longest side divided by shortest side of a triangle (1 is equilateral)",
    "side_length": "straight distance between two connected corner nodes",
    "note": "Shape metrics describe the triangles. They do not establish solution accuracy.",
}


def estimated_triangles(width: float, height: float, size: float) -> float:
    """Upper estimate of the native triangle count of a plate [m].

    Near-equilateral triangles of side ``size`` cover ``0.433 size**2`` each; the perimeter
    term covers thin plates, where every boundary segment needs its own triangle.
    """
    return 2.4 * width * height / size**2 + 2.0 * (width + height) / size


def inspection_limit_problem(norm: dict[str, Any]) -> str | None:
    """Why a saved plate is too large to mesh for inspection (``None``: it is not)."""
    w, h, s = norm["width_m"], norm["height_m"], norm["mesh_size_m"]
    est = estimated_triangles(w, h, s)
    if est <= MAX_DRAWN_TRIANGLES:
        return None
    # smallest target that meets the limit: solve 2.4 w h / s² + 2 (w + h) / s = limit
    a, b, c = float(MAX_DRAWN_TRIANGLES), -2.0 * (w + h), -2.4 * w * h
    need = (-b + math.sqrt(b * b - 4.0 * a * c)) / (2.0 * a)
    digits = 2 - math.floor(math.log10(need * 1000.0)) - 1
    shown = math.ceil(need * 1000.0 * 10**digits) / 10**digits
    return (f"A target of {s * 1000:g} mm would give about {est:,.0f} triangles. Inspection is "
            f"limited to {MAX_DRAWN_TRIANGLES:,} so it finishes and draws promptly. Use a "
            f"target of {shown:g} mm or larger, or solve without inspecting. Nothing was "
            "generated and the target was not changed.")


def content_id(mesh: Mesh) -> str:
    """Stable identifier of the exact nodes and triangles (see module docstring)."""
    b = _triangles(mesh)
    h = hashlib.sha256(
        f"{CONTENT_SCHEMA};T3;nodes={mesh.nodes.shape};conn={b.conn.shape}".encode("ascii"))
    h.update(np.ascontiguousarray(mesh.nodes, dtype="<f8").tobytes())
    h.update(np.ascontiguousarray(b.conn, dtype="<i8").tobytes())
    h.update(np.ascontiguousarray(b.elem_ids, dtype="<i8").tobytes())
    return f"mesh-{h.hexdigest()[:16]}"


def _triangles(mesh: Mesh) -> Any:
    blocks = [b for b in mesh.blocks if b.conn.shape[0]]
    if mesh.dim != 2 or len(blocks) != 1 or blocks[0].etype != "T3":
        kinds = ", ".join(sorted({b.etype for b in blocks})) or "none"
        raise MeshError(f"only linear triangles can be displayed; this mesh has {kinds}")
    return blocks[0]


def _exterior(conn: ndarray) -> tuple[ndarray, ndarray]:
    """All unique sides, and the directed sides that belong to exactly one triangle."""
    sides = np.concatenate([conn[:, [0, 1]], conn[:, [1, 2]], conn[:, [2, 0]]])
    unique, first, count = np.unique(np.sort(sides, axis=1), axis=0, return_index=True,
                                     return_counts=True)
    if count.max() > 2:
        raise MeshError(f"{int((count > 2).sum())} side(s) belong to more than two triangles")
    return unique, sides[first[count == 1]]


def _native_tags(mesh: Mesh) -> dict[tuple[int, int], int]:
    out: dict[tuple[int, int], int] = {}
    for fb in mesh.facets:
        for (a, b), tag in zip(fb.conn[:, :2].tolist(), fb.entity.tolist(), strict=True):
            out[(min(a, b), max(a, b))] = int(tag)
    return out


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= REL_TOL * max(abs(a), abs(b))


def project(mesh: Mesh, case: dict[str, Any], *, tag_source: str
            ) -> tuple[dict[str, Any], dict[str, Any]]:
    """Check one native mesh against its own case; return ``(summary, arrays)``.

    Parameters
    ----------
    mesh : Mesh
        Native mesh of linear triangles.
    case : dict
        ``width_m``, ``height_m``, ``depth_m``, ``mesh_size_m`` [m] and ``edges`` (as in a
        normalized plate definition) of the case this mesh belongs to.
    tag_source : str
        Where the facet tags come from, in words ("stored in the results file", ...).

    Raises
    ------
    MeshError
        If the mesh is invalid, does not cover the rectangle or its boundary association is
        missing or ambiguous. Nothing is repaired or approximated.
    """
    mesh.validate()
    block = _triangles(mesh)
    nodes, conn = mesh.nodes, block.conn
    w, h, depth = float(case["width_m"]), float(case["height_m"]), float(case["depth_m"])
    xy = nodes[conn]
    u, v = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
    area = 0.5 * (u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])  # signed, independent of the Jacobian
    if not np.all(area > 0.0):
        raise MeshError(f"{int((~(area > 0.0)).sum())} triangle(s) are degenerate or inverted")
    lo, hi = nodes.min(axis=0), nodes.max(axis=0)
    tol = _ON_SIDE * max(w, h)
    if np.abs(np.concatenate([lo, hi]) - np.array([0.0, 0.0, w, h])).max() > tol:
        raise MeshError("the mesh does not span this case's rectangle")
    total = math.fsum(area.tolist())
    if not _close(total, w * h):
        raise MeshError("the triangles do not cover this case's rectangle")

    unique, exterior = _exterior(conn)
    ends = nodes[exterior]  # (m, 2, 2)
    on = {"left": np.abs(ends[:, :, 0]).max(axis=1) <= tol,
          "right": np.abs(ends[:, :, 0] - w).max(axis=1) <= tol,
          "bottom": np.abs(ends[:, :, 1]).max(axis=1) <= tol,
          "top": np.abs(ends[:, :, 1] - h).max(axis=1) <= tol}
    if not np.all(np.sum([on[e] for e in pdef.EDGES], axis=0) == 1):
        raise MeshError("an exterior segment lies on no side, or on more than one side, of the "
                        "rectangle; the boundary association is ambiguous")
    tags = _native_tags(mesh)
    if len(tags) != exterior.shape[0]:
        raise MeshError("the native boundary segments and the exterior triangle sides differ")
    boundaries: list[dict[str, Any]] = []
    facets: dict[str, list[list[int]]] = {}
    used: set[int] = set()
    for edge in pdef.EDGES:
        seg = exterior[on[edge]]
        along = nodes[seg][:, :, 1 if edge in ("left", "right") else 0].min(axis=1)
        seg = seg[np.argsort(along, kind="stable")]
        length = math.fsum(np.linalg.norm(nodes[seg[:, 1]] - nodes[seg[:, 0]], axis=1).tolist())
        if not _close(length, h if edge in ("left", "right") else w):
            raise MeshError(f"the {edge} segments do not cover that side exactly once")
        named = {tags.get((min(a, b), max(a, b)), -1) for a, b in seg.tolist()}
        if len(named) != 1 or -1 in named or named & used:
            raise MeshError(f"the native tags of the {edge} segments do not name one curve")
        used |= named
        spec = case["edges"][edge]
        facets[edge] = seg.tolist()
        boundaries.append({
            "edge": edge, "label": pdef.EDGE_LABEL[edge], "condition": pdef.condition_name(edge),
            "kind": spec["kind"], "temperature_K": spec.get("T_K"),
            "segments": int(seg.shape[0]), "nodes": int(np.unique(seg).size),
            "length_m": length, "heat_flow_area_m2": length * depth,
            "native_curve_tag": named.pop()})

    q = quality.report(mesh)
    row = np.argsort(block.elem_ids, kind="stable")  # report rows are ascending element ids
    angle, aspect = np.empty(row.size), np.empty(row.size)
    angle[row], aspect[row] = q.min_angle, q.aspect_ratio
    sides = np.linalg.norm(nodes[unique[:, 1]] - nodes[unique[:, 0]], axis=1)
    worst = q.worst(1, "min_angle")[0]
    summary = {
        "mesh_id": content_id(mesh),
        "boundary_digest": hashlib.sha256(repr(
            [(b["edge"], b["native_curve_tag"], facets[b["edge"]]) for b in boundaries]
        ).encode("ascii")).hexdigest()[:16],
        "element_type": "linear triangle (T3)",
        "nodes": mesh.n_nodes, "triangles": mesh.n_elements, "invalid_triangles": 0,
        "target_size_m": float(case["mesh_size_m"]),
        "shortest_side_m": float(sides.min()), "longest_side_m": float(sides.max()),
        "min_angle_deg": float(angle.min()), "lowest_angle_element": int(worst),
        "max_aspect_ratio": float(aspect.max()),
        "area_m2": total,
        "exterior_segments": int(exterior.shape[0]),
        "exterior_nodes": int(np.unique(exterior).size),
        "boundaries": boundaries,
        "association": f"exterior triangle sides matched to the rectangle and to the native "
                       f"curve tags {tag_source}",
        "conventions": CONVENTIONS, "metrics": METRICS,
    }
    arrays = {
        "nodes_m": nodes.tolist(), "triangles": conn.tolist(),
        "element_ids": block.elem_ids.tolist(), "min_angle_deg": angle.tolist(),
        "aspect_ratio": aspect.tolist(), "facets": facets,
    }
    return summary, arrays


def compact(summary: dict[str, Any]) -> dict[str, Any]:
    """The summary without definitions, for an assistant's tool result (no arrays exist)."""
    keep = ("mesh_id", "element_type", "nodes", "triangles", "invalid_triangles",
            "target_size_m", "shortest_side_m", "longest_side_m", "min_angle_deg",
            "lowest_angle_element", "max_aspect_ratio", "area_m2")
    return {**{k: summary[k] for k in keep},
            "boundaries": [{k: b[k] for k in ("edge", "segments", "length_m",
                                              "heat_flow_area_m2")}
                           for b in summary["boundaries"]]}
