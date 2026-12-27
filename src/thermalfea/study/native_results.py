"""Headless, read-only views of one solved run (3C architecture, "Result field data").

Every function takes an open :class:`~thermalfea.post.results.Results` (or a mesh) and returns
JSON-ready dicts. Numbers are computed by the native ``post``, ``physics`` and ``meshing``
functions; this module selects, converts units (:mod:`thermalfea.core.units`) and labels.

Values called ``value`` sit beside a ``unit`` label and are in the display units of the given
:class:`~thermalfea.core.units.UnitSettings` (default: those of the results). Keys ending in
``_m``, ``_s``, ``_K``, ``_W`` or ``_Pa`` are SI. A value that does not exist is ``None``,
never NaN. Nothing is extrapolated outside the mesh.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import numpy as np
from numpy import ndarray

from ..core.errors import ModelError
from ..core.functions import Constant
from ..core.mesh import Mesh
from ..core.registry import element
from ..core.units import UnitSettings, from_si, unit_label
from ..meshing import quality as mesh_quality
from ..model.bcs import Convection, CorrelationConvection
from ..model.model import part_name
from ..post import path as path_mod
from ..post import recovery
from ..post.flow import flow_regime, stream_summary, wall_temperature
from ..post.measurements import _owner_facets, measure
from ..post.plots import (
    FIELDS,
    _thin,
    display_triangulation,
    field_display_values,
    nearest_nodes,
)
from ..post.results import Results
from ..post.summary import text_summary
from . import comparison

#: Public quantity id -> native field key of :data:`thermalfea.post.plots.FIELDS`.
QUANTITY_FIELDS: dict[str, str] = {
    "temperature": "T",
    "flux_magnitude": "qmag",
    "flux_x": "qx",
    "flux_y": "qy",
    "gradient_magnitude": "gradmag",
    "gradient_x": "gradx",
    "gradient_y": "grady",
}
MAX_SAMPLES = 5000
_JOIN = 1e-9


# ------------------------------------------------------------------------------ helpers


def _field_key(quantity: str) -> tuple[str, str]:
    """Public quantity id and native key of a quantity given as either."""
    if quantity in QUANTITY_FIELDS:
        return quantity, QUANTITY_FIELDS[quantity]
    for public, native in QUANTITY_FIELDS.items():
        if quantity == native:
            return public, native
    raise ModelError(f"unknown quantity {quantity!r}; choose from {', '.join(QUANTITY_FIELDS)}")


def _units(res: Results, units: UnitSettings | None) -> UnitSettings:
    return res.display_units if units is None else units


def _num(value: Any) -> float | None:
    """A finite float, or ``None``."""
    if value is None:
        return None
    v = float(value)
    return v if math.isfinite(v) else None


def _nums(values: Any) -> list:
    """A (nested) list of floats with non-finite entries replaced by ``None``."""
    arr = np.asarray(values, dtype=float)
    if np.isfinite(arr).all():
        return arr.tolist()
    return np.where(np.isfinite(arr), arr.astype(object), None).tolist()


def _shown(value: Any, quantity: str, units: UnitSettings) -> dict[str, Any]:
    """``{"value", "unit"}`` of an SI number."""
    v = _num(value)
    return {
        "value": None if v is None else float(from_si(v, quantity, units)),
        "unit": unit_label(quantity, units),
    }


def _field_unit(key: str, units: UnitSettings) -> str:
    return field_display_values(key, 0.0, units)[1]


def _field_values(key: str, si: ndarray | float, units: UnitSettings) -> ndarray:
    return field_display_values(key, si, units)[0]


def _label(key: str) -> str:
    return FIELDS[key][3]


def _step(res: Results, step: int | None) -> int:
    return res._step(-1 if step is None else int(step))


def _head(res: Results, step: int, units: UnitSettings) -> dict[str, Any]:
    time = float(res.times[step])
    return {
        "run_id": res.run_id,
        "step": step,
        "time_s": time,
        "time": _shown(time, "time", units),
    }


def _regions(res: Results) -> dict[int, dict[str, Any]]:
    """Region id -> ``address``, ``name``, ``part_id`` and ``selection``."""
    model = res.model
    by_selection = {} if model is None else {r.selection: r for r in model.regions}
    out = {}
    for rid, data in res.problem.regions.items():
        region = by_selection.get(data.name)
        out[int(rid)] = {
            "address": f"part:{region.uid if region else data.name}",
            "name": part_name(region) if region else data.name,
            "part_id": (region.part_id or None) if region else None,
            "uid": region.uid if region else data.name,
            "selection": data.name,
        }
    return out


def _part_regions(res: Results, part: str) -> set[int]:
    """Region ids of a part given by address, region uid, part uid or name."""
    found = {
        rid
        for rid, info_ in _regions(res).items()
        if part in (info_["address"], info_["uid"], info_["part_id"], info_["name"])
    }
    if not found:
        names = ", ".join(sorted(i["name"] for i in _regions(res).values()))
        raise ModelError(f"unknown part {part!r} (parts: {names or 'none'})")
    return found


def _bc(res: Results, name: str) -> Any:
    model = res.model
    return next((b for b in (model.bcs if model else []) if b.name == name), None)


def _source_address(res: Results, name: str) -> str | None:
    model = res.model
    if model is None:
        return None
    for kind, items in (("load", model.bcs), ("stream", model.streams)):
        for item in items:
            if item.name == name:
                return f"{kind}:{item.uid or item.name}"
    return None


# ------------------------------------------------------------------------- containment


def _containing(mesh: Mesh, points: ndarray) -> list[list[tuple[int, int, int, ndarray]]]:
    """Every element holding each point: ``(element id, block, row, local coordinates)``.

    The inverse map and the inside test are those of :mod:`thermalfea.post.path`; unlike
    ``path.locate`` all holding elements are kept, so both sides of an interface are seen.
    """
    out: list[list[tuple[int, int, int, ndarray]]] = [[] for _ in range(points.shape[0])]
    index = path_mod._index(mesh)
    for ib, block in enumerate(mesh.blocks):
        lo, hi = index.box_lo[ib], index.box_hi[ib]
        pad = path_mod.INSIDE_TOL * np.maximum(hi - lo, np.finfo(float).tiny)
        lo, hi = lo - pad, hi + pad
        chunk = max(1, path_mod._BOX_CHUNK // max(1, lo.shape[0]))
        et = element(block.etype)
        for start in range(0, points.shape[0], chunk):
            pts = points[start : start + chunk]
            inside = np.all((pts[:, None] >= lo[None]) & (pts[:, None] <= hi[None]), axis=2)
            pi, rows = np.nonzero(inside)
            if pi.size == 0:
                continue
            xi, ok = path_mod._newton(et, mesh.nodes[block.conn[rows]], pts[pi])
            ok &= path_mod._inside_polygon(et, np.where(ok[:, None], xi, 0.0))
            for j in np.flatnonzero(ok):
                out[start + pi[j]].append((int(block.elem_ids[rows[j]]), ib, int(rows[j]), xi[j]))
    for hits in out:
        hits.sort(key=lambda h: h[0])
    return out


def _sides(mesh: Mesh, hits: list) -> list[list]:
    """Group holding elements: same region and connected through shared nodes.

    Contact interfaces have duplicate nodes, so their two sides never join.
    """
    groups: list[tuple[int, set[int], list]] = []
    for hit in hits:
        block = mesh.blocks[hit[1]]
        region = int(block.region[hit[2]])
        nodes = set(block.conn[hit[2]].tolist())
        members = [hit]
        rest = []
        for g_region, g_nodes, g_members in groups:
            if g_region == region and g_nodes & nodes:
                nodes |= g_nodes
                members = g_members + members
            else:
                rest.append((g_region, g_nodes, g_members))
        groups = [*rest, (region, nodes, members)]
    return sorted((sorted(g[2], key=lambda h: h[0]) for g in groups), key=lambda g: g[0][0])


def _located(hits: list) -> path_mod.Located:
    return path_mod.Located(
        np.array([h[0] for h in hits], dtype=np.int64),
        np.array([h[1] for h in hits], dtype=np.int64),
        np.array([h[2] for h in hits], dtype=np.int64),
        np.array([h[3] for h in hits], dtype=float).reshape(len(hits), -1),
    )


def _evaluate(res: Results, located: path_mod.Located, T: ndarray, key: str) -> ndarray:
    """SI values of a native field at located points."""
    source, component = path_mod.PATH_FIELDS[key]
    if source == "T":
        return path_mod.interpolate(res.mesh, located, T)
    vec = path_mod._gradient_flux(res, located, T, source)
    return np.linalg.norm(vec, axis=1) if component is None else vec[:, component]


def _side_values(
    res: Results, step: int, hits: list, quantities: Sequence[str], units: UnitSettings
) -> list[dict[str, Any]]:
    mesh, regions = res.mesh, _regions(res)
    T = np.asarray(res.temperature(step), dtype=float)
    out = []
    for group in _sides(mesh, hits):
        rid = int(mesh.blocks[group[0][1]].region[group[0][2]])
        located = _located(group)
        values = {}
        for quantity in quantities:
            public, key = _field_key(quantity)
            si = _evaluate(res, located, T, key)
            shown = _field_values(key, si, units)
            entry = {"value": _num(shown[0]), "unit": _field_unit(key, units)}
            if len(group) > 1 and not np.allclose(shown, shown[0], rtol=1e-9, atol=1e-9):
                entry["element_range"] = [_num(shown.min()), _num(shown.max())]
            values[public] = entry
        out.append(
            {
                "part": regions[rid]["address"],
                "part_name": regions[rid]["name"],
                "element": group[0][0],
                "values": values,
            }
        )
    return out


def _outside(x: float, y: float) -> ModelError:
    return ModelError(
        f"the point ({x:g}, {y:g}) m is outside the model; no value is extrapolated, "
        "choose a point inside a part"
    )


# -------------------------------------------------------------------------------- info


def info(res: Results, units: UnitSettings | None = None) -> dict[str, Any]:
    """Describe a run: steps, quantities and the named objects that can be queried.

    Parameters
    ----------
    res : Results
        An open results file.
    units : UnitSettings, optional
        Display units; default those of the results.

    Returns
    -------
    dict
        ``run_id, status, analysis, kind, axisymmetric, bounds_m, n_nodes,
        n_nodes_doubled_at_contacts, n_elements, n_steps,
        steps, quantities, parts, selections, streams, contacts, loads, networks,
        cell_families, heat_flows, term_results, convergence, result_items``.
    """
    units = _units(res, units)
    mesh, model = res.mesh, res.model
    times, dt, iterations, converged = res.times, res.dt, res.iterations, res.converged
    steps = [
        {
            "index": i,
            "time_s": float(times[i]),
            "dt_s": float(dt[i]),
            "iterations": int(iterations[i]),
            "converged": bool(converged[i]),
        }
        for i in range(times.size)
    ]
    counts: dict[str, int] = {}
    for block in mesh.blocks:
        counts[block.etype] = counts.get(block.etype, 0) + int(block.conn.shape[0])

    def named(kind: str, items: Sequence[Any], **extra: Any) -> list[dict[str, Any]]:
        return [
            {"address": f"{kind}:{i.uid or i.name}", "name": i.name,
             **{k: f(i) for k, f in extra.items()}}
            for i in items
        ]

    networks: list[dict[str, Any]] = []
    if model is not None and model.network is not None:
        networks = [
            {
                "nodes": [f"node:{n.id}" for n in model.network.nodes],
                "branches": [f"branch:{b.id}" for b in model.network.branches],
            }
        ]
    return {
        "run_id": res.run_id,
        "status": res.status,
        "analysis": str(res.meta["analysis"]),
        "kind": res.meta["settings"]["kind"],
        "axisymmetric": bool(mesh.axisymmetric),
        "bounds_m": [*map(float, mesh.nodes.min(axis=0)), *map(float, mesh.nodes.max(axis=0))],
        "n_nodes": int(mesh.n_nodes),
        # a thermal contact gives each side its own node at the same place
        "n_nodes_doubled_at_contacts": int(
            mesh.n_nodes - len(np.unique(mesh.nodes, axis=0))) if model and model.contacts else 0,
        "n_elements": int(mesh.n_elements),
        "n_steps": int(times.size),
        "steps": steps,
        "quantities": [
            {"id": public, "label": _label(key), "unit": _field_unit(key, units)}
            for public, key in QUANTITY_FIELDS.items()
        ],
        "parts": [
            {"address": p["address"], "name": p["name"]} for p in _regions(res).values()
        ],
        "selections": [
            {"address": f"selection:{n}", "name": n, "dim": s.dim}
            for n, s in (model.selections.items() if model else [])
        ],
        "streams": named("stream", model.streams if model else [], mode=lambda s: s.mode),
        "contacts": named("contact", model.contacts if model else [],
                          selection=lambda c: c.selection),
        "loads": named("load", model.bcs if model else [], selection=lambda b: b.selection,
                       type=lambda b: type(b).__name__, active=lambda b: b.active),
        "networks": networks,
        "cell_families": counts,
        "heat_flows": res.heat_flow_names,
        "term_results": res.term_result_names,
        "convergence": {
            "iterations": [s["iterations"] for s in steps],
            "converged": [s["converged"] for s in steps],
            "residual_history_stored": False,
        },
        "result_items": [
            {"name": i.name, "kind": type(i).__name__.removesuffix("Item").lower()}
            for i in (model.result_items if model else [])
        ],
    }


# ------------------------------------------------------------------------ mesh and field


def _rings(mesh: Mesh) -> dict[int, list[int]]:
    """Element id -> closed outline through the edge nodes (first node repeated)."""
    rings: dict[int, list[int]] = {}
    for block in mesh.blocks:
        facets = np.asarray(element(block.etype).facets)
        # facet rows are (start, end, mid...): walk start then mid nodes of every edge
        order = np.concatenate([facets[:, :1], facets[:, 2:]], axis=1).ravel()
        ring = block.conn[:, np.concatenate([order, order[:1]])]
        for eid, row in zip(block.elem_ids.tolist(), ring.tolist(), strict=True):
            rings[eid] = row
    return rings


def _element_order(mesh: Mesh) -> ndarray:
    """Global element id of each position in the concatenated blocks."""
    return np.concatenate([b.elem_ids for b in mesh.blocks])


def mesh_arrays(mesh: Mesh) -> dict[str, Any]:
    """Drawing arrays and quality of any mesh (no results needed).

    Parameters
    ----------
    mesh : Mesh
        A 2D mesh, node coordinates in metres.

    Returns
    -------
    dict
        ``nodes`` [m]; ``elements`` (global ids, ascending) with parallel ``outlines``,
        ``family``, ``region``, ``centroids_m``; ``triangles`` with ``triangle_element``
        (position in ``elements``); ``quality`` (``min_angle_deg``, ``aspect_ratio``,
        ``jacobian_ratio``); ``summary``; ``worst`` per measure; ``counts``; ``n_nodes``,
        ``n_elements``, ``axisymmetric``, ``simplified``.
    """
    report = mesh_quality.report(mesh)
    ids = report.elem_ids
    rings = _rings(mesh)
    display = display_triangulation(mesh)
    order = _element_order(mesh)
    centroids = mesh.element_centroids()
    region = np.zeros(centroids.shape[0], dtype=int)
    conn: dict[int, list[int]] = {}
    for block in mesh.blocks:
        region[block.elem_ids] = block.region
        conn.update(zip(block.elem_ids.tolist(), block.conn.tolist(), strict=True))
    worst = {}
    for measure_name, key in (
        ("min_angle", "min_angle_deg"),
        ("aspect_ratio", "aspect_ratio"),
        ("jacobian_ratio", "jacobian_ratio"),
    ):
        if not ids.size:
            break
        eid = report.worst(1, measure_name)[0]
        value = getattr(report, measure_name)[int(np.searchsorted(ids, eid))]
        worst[key] = {
            "element": eid,
            "value": _num(value),
            "nodes": conn[eid],
            "centroid_m": centroids[eid].tolist(),
        }
    return {
        "nodes": mesh.nodes[:, :2].tolist(),
        "elements": ids.tolist(),
        "outlines": [rings[int(e)] for e in ids],
        "family": report.etype.tolist(),
        "region": region[ids].tolist(),
        "centroids_m": centroids[ids, :2].tolist(),
        "triangles": display.triangles.tolist(),
        "triangle_element": np.searchsorted(ids, order[display.element]).tolist(),
        "quality": {
            "min_angle_deg": _nums(report.min_angle),
            "aspect_ratio": _nums(report.aspect_ratio),
            "jacobian_ratio": _nums(report.jacobian_ratio),
        },
        "summary": {k: _num(v) for k, v in report.summary().items()},
        "worst": worst,
        "counts": dict(report.counts),
        "n_nodes": int(mesh.n_nodes),
        "n_elements": int(mesh.n_elements),
        "axisymmetric": bool(mesh.axisymmetric),
        "simplified": False,
    }


def field(
    res: Results,
    quantity: str = "temperature",
    step: int | None = None,
    units: UnitSettings | None = None,
    parts: Sequence[str] | None = None,
    averaging: str = "nodal",
) -> dict[str, Any]:
    """One result field ready to draw.

    Parameters
    ----------
    res : Results
    quantity : str
        A key of :data:`QUANTITY_FIELDS` (or the native key).
    step : int, optional
        Stored step; negative counts from the end; default the last.
    units : UnitSettings, optional
    parts : sequence of str, optional
        Part addresses, uids or names to include; default all.
    averaging : {"nodal", "element"}
        ``nodal`` is the desktop contour (flux and gradient averaged within each part,
        discontinuous between parts); ``element`` shows the centroid value per element
        (flux and gradient only).

    Returns
    -------
    dict
        The "Result field data" contract: ``run_id, step, time_s, time, quantity, unit,
        label, min, max, min_at, max_at, nodes, triangles, values, values_at, edges,
        triangle_part, parts, averaging, simplified``. ``values`` is flat, one per node
        (``values_at == "node"``) or one per triangle corner (``"corner"``).
    """
    units = _units(res, units)
    public, key = _field_key(quantity)
    source, component = path_mod.PATH_FIELDS[key]
    step = _step(res, step)
    mesh = res.mesh
    if averaging not in ("nodal", "element"):
        raise ModelError("averaging must be 'nodal' or 'element'")
    if averaging == "element" and source == "T":
        raise ModelError("temperature is a nodal field; use averaging 'nodal'")
    display = display_triangulation(mesh)
    regions = _regions(res)
    wanted = set(regions)
    if parts is not None:
        wanted = set().union(*(_part_regions(res, p) for p in parts))
    keep = np.isin(display.region, list(wanted))
    triangles = display.triangles[keep]
    tri_region = display.region[keep]
    if not triangles.size:
        raise ModelError("the chosen parts have nothing to draw")
    used = np.unique(triangles)
    local = np.full(mesh.n_nodes, -1)
    local[used] = np.arange(used.size)

    values_at = "node"
    if source == "T":
        si = np.asarray(res.temperature(step), dtype=float)
        values = _field_values(key, si[used], units)
        at_nodes = used
    elif averaging == "element":
        T = np.asarray(res.temperature(step), dtype=float)
        solve = recovery.element_flux if source == "flux" else recovery.element_gradient
        vec = solve(mesh, res.problem, T)
        raw = np.linalg.norm(vec, axis=1) if component is None else vec[:, component]
        ids = _element_order(mesh)[display.element[keep]]
        values = np.repeat(_field_values(key, raw[ids], units), 3)
        at_nodes, values_at = triangles.ravel(), "corner"
    else:
        raw_regions = res.flux(step) if source == "flux" else res.gradient(step)
        corner = np.full(triangles.shape, np.nan)
        for rid, (nodes, vec) in raw_regions.items():
            pick = tri_region == rid
            if not pick.any():
                continue
            full = np.full(mesh.n_nodes, np.nan)
            full[nodes] = np.linalg.norm(vec, axis=1) if component is None else vec[:, component]
            corner[pick] = full[triangles[pick]]
        values = _field_values(key, corner.ravel(), units)
        at_nodes, values_at = triangles.ravel(), "corner"
    values = np.asarray(values, dtype=float)
    finite = np.isfinite(values)
    low = int(np.nanargmin(values)) if finite.any() else None
    high = int(np.nanargmax(values)) if finite.any() else None

    order = _element_order(mesh)
    shown_elements = np.unique(order[display.element[keep]])
    rings = _rings(mesh)
    part_ids = sorted(wanted & {int(r) for r in tri_region})
    part_index = {rid: i for i, rid in enumerate(part_ids)}
    return {
        **_head(res, step, units),
        "quantity": public,
        "unit": _field_unit(key, units),
        "label": f"{_label(key)} [{_field_unit(key, units)}]",
        "min": None if low is None else float(values[low]),
        "max": None if high is None else float(values[high]),
        "min_at": None if low is None else mesh.nodes[at_nodes[low], :2].tolist(),
        "max_at": None if high is None else mesh.nodes[at_nodes[high], :2].tolist(),
        "nodes": mesh.nodes[used, :2].tolist(),
        "triangles": local[triangles].tolist(),
        "values": _nums(values),
        "values_at": values_at,
        "edges": [local[rings[int(e)]].tolist() for e in shown_elements],
        "triangle_part": [part_index[int(r)] for r in tri_region],
        "parts": [
            {"address": regions[r]["address"], "name": regions[r]["name"]} for r in part_ids
        ],
        "averaging": averaging,
        "simplified": False,
    }


def vectors(
    res: Results,
    step: int | None = None,
    max_arrows: int = 2000,
    density: int | None = None,
    units: UnitSettings | None = None,
) -> dict[str, Any]:
    """Heat-flux arrows at element centroids.

    ``density`` keeps about that many arrows across the larger model dimension (1 to 200), as
    the native vector plot does; ``max_arrows`` stays the upper limit.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, unit, points`` [m], ``q``, ``magnitude``,
        ``elements, total, simplified`` and ``reason`` when arrows were left out.
    """
    units = _units(res, units)
    step = _step(res, step)
    if max_arrows < 1:
        raise ModelError("max_arrows must be at least 1")
    mesh = res.mesh
    flux = res.element_flux(step)
    centroids = mesh.element_centroids()
    ids = np.flatnonzero(np.all(np.isfinite(centroids), axis=1))
    total = ids.size
    if density is not None:
        if not 1 <= int(density) <= 200:
            raise ModelError("arrows across must be between 1 and 200")
        if total:
            ids = ids[_thin(centroids[ids, :2], int(density))]
    if ids.size > max_arrows:
        density = max(1, int(math.sqrt(max_arrows)) * 2)
        chosen = _thin(centroids[ids, :2], density)
        while chosen.size > max_arrows and density > 1:
            density = max(1, int(density * 0.8))
            chosen = _thin(centroids[ids, :2], density)
        ids = ids[chosen[:max_arrows]]
    q = np.asarray(from_si(flux[ids, :2], "heat_flux", units), dtype=float)
    out = {
        **_head(res, step, units),
        "unit": unit_label("heat_flux", units),
        "points": centroids[ids, :2].tolist(),
        "q": _nums(q),
        "magnitude": _nums(np.linalg.norm(q, axis=1)),
        "elements": ids.tolist(),
        "total": int(total),
        "simplified": bool(ids.size < total),
    }
    if out["simplified"]:
        out["reason"] = (
            f"{ids.size} of {total} element arrows shown, one per grid cell (limit {max_arrows})"
        )
    return out


def summary(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """The native text summary of one stored step."""
    step = _step(res, step)
    units = _units(res, units)
    before = res._display_units
    res.display_units = units
    try:
        text = text_summary(res, step)
    finally:
        res._display_units = before
    return {**_head(res, step, units), "text": text}


# ------------------------------------------------------------------------------- probes


def probe(
    res: Results,
    step: int | None,
    x_m: float,
    y_m: float,
    quantities: Sequence[str] = ("temperature",),
    units: UnitSettings | None = None,
) -> dict[str, Any]:
    """Values at one point, separately for every part or contact side holding it.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, x_m, y_m, interface, sides`` where each side has
        ``part, part_name, element, values{quantity: {value, unit[, element_range]}}``.

    Raises
    ------
    ModelError
        If the point is outside the mesh.
    """
    units = _units(res, units)
    step = _step(res, step)
    hits = _containing(res.mesh, np.array([[x_m, y_m]], dtype=float))[0]
    if not hits:
        raise _outside(x_m, y_m)
    sides = _side_values(res, step, hits, quantities, units)
    return {
        **_head(res, step, units),
        "x_m": float(x_m),
        "y_m": float(y_m),
        "interface": len(sides) > 1,
        "sides": sides,
    }


def nodal_probe(
    res: Results, step: int | None, node: int, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Temperature of one node and the recovered flux and gradient of each part there.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, node, x_m, y_m, temperature{value, unit},
        sides[{part, part_name, values}]``.
    """
    units = _units(res, units)
    step = _step(res, step)
    mesh = res.mesh
    if not 0 <= node < mesh.n_nodes:
        raise ModelError(f"node {node} is out of range; the mesh has {mesh.n_nodes} nodes")
    regions = _regions(res)
    recovered = {"flux": res.flux(step), "gradient": res.gradient(step)}
    sides = []
    for rid in sorted(recovered["flux"]):
        nodes, _ = recovered["flux"][rid]
        at = np.flatnonzero(nodes == node)
        if not at.size:
            continue
        values = {}
        for public, key in QUANTITY_FIELDS.items():
            if key == "T":
                continue
            source, component = path_mod.PATH_FIELDS[key]
            vec = recovered["flux" if source == "flux" else "gradient"][rid][1][at[0]]
            si = np.linalg.norm(vec) if component is None else vec[component]
            values[public] = {
                "value": _num(_field_values(key, si, units)),
                "unit": _field_unit(key, units),
            }
        sides.append(
            {"part": regions[rid]["address"], "part_name": regions[rid]["name"],
             "values": values}
        )
    return {
        **_head(res, step, units),
        "node": int(node),
        "x_m": float(mesh.nodes[node, 0]),
        "y_m": float(mesh.nodes[node, 1]),
        "temperature": _shown(res.temperature(step)[node], "temperature", units),
        "sides": sides,
    }


# --------------------------------------------------------------------------------- path


def _boundary_chain(res: Results, selection_name: str, side: set[int] | None) -> ndarray:
    """Node ids along a boundary selection, joined end to end through its mesh edges."""
    model, mesh = res.model, res.mesh
    selection = model.selections.get(selection_name) if model else None
    if selection is None or selection.dim != mesh.dim - 1:
        raise ModelError(f"choose a boundary selection for the path (got {selection_name!r})")
    facets = mesh.facets_on(selection.tags)
    if not facets:
        raise ModelError(f"the selection {selection_name!r} has no mesh edges in this run")
    on_contact = any(
        set(selection.tags) & set(model.selections[c.selection].tags)
        for c in model.contacts
        if c.selection in model.selections
    )
    if on_contact and side is None:
        raise ModelError(
            f"{selection_name!r} is a contact interface; give 'side' (a part) for its temperature"
        )
    if side is not None:
        facets = _owner_facets(mesh, facets, side)
    links: dict[int, list[int]] = {}
    for fb in facets:
        conn = fb.conn
        if conn.shape[1] > 2:
            conn = np.concatenate([conn[:, :1], conn[:, 2:], conn[:, 1:2]], axis=1)
        for row in conn.tolist():
            for a, b in zip(row[:-1], row[1:], strict=True):
                links.setdefault(a, []).append(b)
                links.setdefault(b, []).append(a)
    ends = [n for n, v in links.items() if len(v) == 1]
    if any(len(v) > 2 for v in links.values()) or len(ends) not in (0, 2):
        raise ModelError(f"the boundaries of {selection_name!r} do not join end to end")
    start = min(ends or links, key=lambda n: tuple(mesh.nodes[n, :2]))
    chain, previous = [start], None
    while True:
        here = chain[-1]
        onward = [n for n in links[here] if n != previous]
        if not onward or (len(chain) > 1 and here == start):
            break
        previous = here
        chain.append(onward[0])
    if len(set(chain)) != len(links):
        raise ModelError(f"the boundaries of {selection_name!r} do not join end to end")
    return np.asarray(chain, dtype=int)


def _path_points(res: Results, spec: dict[str, Any]) -> tuple[ndarray, ndarray, set[int] | None]:
    kind = spec.get("kind", "two_points")
    kind = {"line": "two_points", "polyline": "points"}.get(kind, kind)
    side = _part_regions(res, spec["side"]) if spec.get("side") else None
    samples = int(spec.get("samples", 100))
    if not 2 <= samples <= MAX_SAMPLES:
        raise ModelError(f"a path needs 2 to {MAX_SAMPLES} samples, not {samples}")
    mesh = res.mesh
    if kind == "boundaries":
        chain = _boundary_chain(res, str(spec.get("selection", "")), side)
        xy = mesh.nodes[chain, :2]
        s = np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(xy, axis=0), axis=1))])
    elif kind in ("two_points", "points"):
        points = [tuple(map(float, p)) for p in spec.get("points", [])]
        if len(points) < 2:
            raise ModelError("the path needs at least two points")
        if kind == "two_points":
            points = points[:2]
            if spec.get("snap"):
                index = nearest_nodes(mesh, points)
                points = [tuple(map(float, mesh.nodes[i, :2])) for i in index]
        s, xy = path_mod.polyline_points(points, samples)
    else:
        raise ModelError(f"unknown path kind {kind!r}; use two_points, points or boundaries")
    if spec.get("reverse"):
        xy, s = xy[::-1], (s[-1] - s)[::-1]
    return np.asarray(xy, dtype=float), np.asarray(s, dtype=float), side


def path(
    res: Results,
    step: int | Sequence[int] | None,
    spec: dict[str, Any],
    units: UnitSettings | None = None,
) -> dict[str, Any]:
    """A quantity along a path, one curve per step.

    Parameters
    ----------
    res : Results
    step : int, sequence of int or None
        Stored step(s); default the last.
    spec : dict
        ``kind`` (``two_points``/``line``, ``points``/``polyline``, ``boundaries``),
        ``points`` [m], ``selection``, ``side`` (part), ``samples``, ``snap``, ``reverse``,
        ``axis`` (``distance``/``x``/``y``), ``quantity``.
    units : UnitSettings, optional

    Returns
    -------
    dict
        ``run_id, quantity, unit, label, axis, axis_label, axis_unit, x`` (display),
        ``s_m, points`` [m], ``inside, gaps`` (index ranges outside the mesh),
        ``series[{step, time_s, time, values}], interface_points[{index, s_m, x_m, y_m,
        sides[{step, part, part_name, value}]}]``.
    """
    units = _units(res, units)
    public, key = _field_key(spec.get("quantity", "temperature"))
    xy, s, side = _path_points(res, spec)
    if step is None or isinstance(step, (int, np.integer)):
        steps = [_step(res, step)]
    else:
        steps = [_step(res, i) for i in step]
        if not steps:
            raise ModelError("give at least one stored step")
    mesh = res.mesh
    holding = _containing(mesh, xy)
    if side is not None:
        holding = [
            [h for h in hits if int(mesh.blocks[h[1]].region[h[2]]) in side] for hits in holding
        ]
    inside = [bool(h) for h in holding]
    if not any(inside):
        raise ModelError("the whole path is outside the model; no value is extrapolated")
    hit_index = [i for i, ok in enumerate(inside) if ok]
    first = _located([holding[i][0] for i in hit_index])
    series = []
    for k in steps:
        values = np.full(len(holding), np.nan)
        T = np.asarray(res.temperature(k), dtype=float)
        values[hit_index] = _field_values(key, _evaluate(res, first, T, key), units)
        time = float(res.times[k])
        series.append(
            {"step": k, "time_s": time, "time": _shown(time, "time", units),
             "values": _nums(values)}
        )
    interfaces = []
    for i in hit_index:
        if len(_sides(mesh, holding[i])) < 2:
            continue
        sides = []
        for k in steps:
            for entry in _side_values(res, k, holding[i], [public], units):
                sides.append(
                    {"step": k, "part": entry["part"], "part_name": entry["part_name"],
                     "value": entry["values"][public]["value"]}
                )
        interfaces.append(
            {"index": i, "s_m": float(s[i]), "x_m": float(xy[i, 0]),
             "y_m": float(xy[i, 1]), "sides": sides}
        )
    gaps: list[list[int]] = []
    for i, ok in enumerate(inside):
        if ok:
            continue
        if gaps and gaps[-1][1] == i - 1:
            gaps[-1][1] = i
        else:
            gaps.append([i, i])
    axis = spec.get("axis", "distance")
    if axis not in ("distance", "x", "y"):
        raise ModelError("axis must be 'distance', 'x' or 'y'")
    horizontal = s if axis == "distance" else xy[:, 0 if axis == "x" else 1]
    names = {"x": "r", "y": "z"} if mesh.axisymmetric else {"x": "x", "y": "y"}
    return {
        "run_id": res.run_id,
        "quantity": public,
        "unit": _field_unit(key, units),
        "label": f"{_label(key)} [{_field_unit(key, units)}]",
        "axis": axis,
        "axis_label": "Distance along the path" if axis == "distance" else names[axis],
        "axis_unit": unit_label("length", units),
        "x": _nums(from_si(horizontal, "length", units)),
        "s_m": s.tolist(),
        "points": xy.tolist(),
        "inside": inside,
        "gaps": gaps,
        "series": series,
        "interface_points": interfaces,
    }


# ------------------------------------------------------------------------------ history


def _term_series(
    res: Results, key: str, units: UnitSettings
) -> tuple[ndarray, str]:
    values = np.asarray(res.term_result(key), dtype=float)
    quantity, stored = res.term_result_units(key)
    if quantity:
        return np.asarray(from_si(values, quantity, units), float), unit_label(quantity, units)
    return values, stored


def _energy_unit(column: str, units: UnitSettings) -> str:
    return "-" if column == "relative_imbalance" else unit_label("power", units)


def _energy_values(column: str, values: Any, units: UnitSettings) -> ndarray:
    values = np.asarray(values, dtype=float)
    if column == "relative_imbalance":
        return values
    return np.asarray(from_si(values, "power", units), float)


def history(
    res: Results, spec: dict[str, Any], units: UnitSettings | None = None
) -> dict[str, Any]:
    """Time histories over every stored step.

    Parameters
    ----------
    res : Results
    spec : dict
        ``type`` with its arguments: ``point`` (``x_m, y_m, quantity``), ``node``
        (``node`` or ``nodes``), ``selection_stat`` (``selection, stat`` min/max/mean),
        ``heat_flow`` (``names``), ``contact`` / ``h_mean`` (``names``), ``energy``
        (``columns``), ``stream`` (``name, columns``).
    units : UnitSettings, optional

    Returns
    -------
    dict
        ``run_id, type, times_s, times, time_unit, series[{name, unit, values}]``.
    """
    units = _units(res, units)
    kind = spec.get("type")
    times = np.asarray(res.times, dtype=float)
    series: list[dict[str, Any]] = []

    def add(name: str, unit: str, values: Any, **extra: Any) -> None:
        if (n := int(np.asarray(values).shape[0])) != times.size:
            raise ModelError(f"the history {name!r} holds {n} step(s), but {times.size} times "
                             "are stored; it cannot be drawn against time")
        series.append({"name": name, "unit": unit, "values": _nums(values), **extra})

    def temperatures(nodes: ndarray) -> ndarray:
        kelvin = np.array([res.temperature(k)[nodes] for k in range(times.size)])
        return np.asarray(from_si(kelvin, "temperature", units), float)

    if kind == "node":
        nodes = np.atleast_1d(np.asarray(spec.get("nodes", spec.get("node")), dtype=int))
        for node in nodes.tolist():
            history_si = res.nodal_history(node)
            add(f"node {node}", unit_label("temperature", units),
                from_si(history_si, "temperature", units), node=node,
                x_m=float(res.mesh.nodes[node, 0]), y_m=float(res.mesh.nodes[node, 1]))
    elif kind == "selection_stat":
        name, stat = str(spec.get("selection", "")), spec.get("stat", "mean")
        stats = {"min": np.min, "max": np.max, "mean": np.mean}
        if stat not in stats:
            raise ModelError("stat must be min, max or mean")
        nodes = np.asarray(res.mesh.node_sets.get(name, []), dtype=int)
        if not nodes.size:
            raise ModelError(f"unknown or empty node set {name!r}")
        add(f"{stat} of {name} (nodes)", unit_label("temperature", units),
            stats[stat](temperatures(nodes), axis=1))
    elif kind == "point":
        x, y = float(spec["x_m"]), float(spec["y_m"])
        public, key = _field_key(spec.get("quantity", "temperature"))
        hits = _containing(res.mesh, np.array([[x, y]]))[0]
        if not hits:
            raise _outside(x, y)
        rows = [_side_values(res, k, hits, [public], units) for k in range(times.size)]
        for i, side in enumerate(rows[0]):
            add(f"{public} in {side['part_name']}", _field_unit(key, units),
                [r[i]["values"][public]["value"] for r in rows], part=side["part"])
    elif kind == "heat_flow":
        names = spec.get("names") or res.heat_flow_names
        if not names:
            raise ModelError("the results store no heat flow")
        for name in names:
            add(name, unit_label("power", units), from_si(res.heat_flow(name), "power", units),
                address=_source_address(res, name))
    elif kind in ("contact", "h_mean"):
        prefix = "contact_heat" if kind == "contact" else "h_mean"
        stored = res.term_result_names
        names = spec.get("names") or [
            k.partition(":")[2] for k in stored if k.startswith(prefix + ":")
        ]
        if not names:
            raise ModelError(f"the results store no {prefix}")
        for name in names:
            key = f"{prefix}:{name}"
            if kind == "contact" and f"directed_heat:{name}" in stored:
                key = f"directed_heat:{name}"
            values, unit = _term_series(res, key, units)
            add(name, unit, values, source_term=key)
    elif kind == "energy":
        balance = res.energy_balance()
        for column in spec.get("columns") or list(balance):
            if column not in balance:
                raise ModelError(f"no energy-balance column {column!r}")
            add(column, _energy_unit(column, units),
                _energy_values(column, balance[column], units))
    elif kind == "stream":
        name = str(spec.get("name", ""))
        data = res.stream(name)
        quantities = {
            "mass_flow": "mass_flow", "h_mean": "htc", "dp": "pressure",
            "T_in": "temperature", "T_out": "temperature", "heat": "power", "Re": None,
        }
        for column in spec.get("columns") or ["T_out", "heat"]:
            if column not in quantities or column not in data:
                raise ModelError(f"stream {name!r} has no stored {column!r}")
            quantity = quantities[column]
            add(column, unit_label(quantity, units) if quantity else "-",
                from_si(data[column], quantity, units) if quantity else data[column])
    else:
        raise ModelError(
            f"unknown history type {kind!r}; use node, point, selection_stat, heat_flow, "
            "contact, h_mean, energy or stream"
        )
    return {
        "run_id": res.run_id,
        "type": kind,
        "times_s": times.tolist(),
        "times": _nums(from_si(times, "time", units)),
        "time_unit": unit_label("time", units),
        "series": series,
    }


# ----------------------------------------------------------------- balances and objects


def heat_flows(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Heat entering through every boundary condition and load at one step.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, unit, flows[{name, address, value, value_W}],
        convention``.
    """
    units = _units(res, units)
    step = _step(res, step)
    flows = []
    for name in res.heat_flow_names:
        watts = res.heat_flow(name)[step]
        flows.append(
            {"name": name, "address": _source_address(res, name), "value_W": _num(watts),
             **_shown(watts, "power", units)}
        )
    return {
        **_head(res, step, units),
        "unit": unit_label("power", units),
        "flows": flows,
        "convention": "positive when heat enters the body",
    }


def contacts(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Transferred heat and both side temperatures of every contact.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, contacts[{name, address, selection, heat{value,
        unit}, direction, convention, sides[{part, part_name, mean, min, max, nodes,
        points_m, temperatures}], reason}]``. Side temperatures are display values in
        ``unit`` of each side's ``mean``.
    """
    units = _units(res, units)
    step = _step(res, step)
    model, mesh = res.model, res.mesh
    regions = _regions(res)
    out = []
    for contact in model.contacts if model else []:
        entry: dict[str, Any] = {
            "name": contact.name,
            "address": f"contact:{contact.uid or contact.name}",
            "selection": contact.selection,
            "heat": {"value": None, "unit": unit_label("power", units)},
            "direction": None,
            "convention": (
                "positive from side A to side B, where A is the side of the stored facets"
            ),
            "sides": [],
        }
        sides: list[str] = []
        try:
            evidence = measure(
                res, {"quantity": "contact_heat", "source": contact.name, "step": step}
            )
            sides = list(evidence["direction"])
            entry["heat"] = _shown(evidence["value_si"], "power", units)
            names = {r["part_id"]: r["name"] for r in regions.values()}
            entry["direction"] = sides
            entry["convention"] = (
                f"positive from {names.get(sides[0], sides[0])} to "
                f"{names.get(sides[1], sides[1])}"
            )
        except ModelError as exc:
            entry["reason"] = str(exc)
            key = f"contact_heat:{contact.name}"
            if key in res.term_result_names:
                entry["heat"] = _shown(res.term_result(key)[step], "power", units)
        selection = model.selections.get(contact.selection)
        for part_id in sides:
            owned = {rid for rid, r in regions.items() if r["part_id"] == part_id}
            try:
                facets = _owner_facets(mesh, mesh.facets_on(selection.tags), owned)
                nodes = np.unique(np.concatenate([fb.conn.ravel() for fb in facets]))
                side: dict[str, Any] = {
                    "part": regions[min(owned)]["address"],
                    "part_name": regions[min(owned)]["name"],
                }
                for label, quantity in (
                    ("mean", "mean_temperature"),
                    ("min", "min_temperature"),
                    ("max", "max_temperature"),
                ):
                    value = measure(
                        res,
                        {"quantity": quantity, "selection": contact.selection,
                         "side": part_id, "step": step},
                    )["value_si"]
                    side[label] = _shown(value, "temperature", units)
                side["nodes"] = nodes.tolist()
                side["points_m"] = mesh.nodes[nodes, :2].tolist()
                side["temperatures"] = _nums(
                    from_si(res.temperature(step)[nodes], "temperature", units)
                )
                entry["sides"].append(side)
            except (ModelError, ValueError) as exc:
                entry["reason"] = str(exc)
        out.append(entry)
    return {**_head(res, step, units), "contacts": out}


def part_temperatures(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Highest and lowest temperature of every part, over the nodes of its own elements.

    A node on a bonded interface belongs to both parts; an opened contact has its own node on
    each side. The values and places are those of :func:`thermalfea.post.measurements.measure`.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, parts[{part_id, name, address, addresses, max, min,
        reason}], convention``. ``max`` and ``min`` are ``{value, unit, value_K, node, x_m, y_m,
        equal_nodes}`` or ``None`` with a ``reason``.
    """
    units = _units(res, units)
    step = _step(res, step)
    parts: dict[str, dict[str, Any]] = {}
    for region in _regions(res).values():
        entry = parts.setdefault(region["part_id"] or region["uid"], {
            "part_id": region["part_id"], "name": region["name"], "address": region["address"],
            "addresses": [], "max": None, "min": None})  # fmt: skip
        entry["addresses"].append(region["address"])
    for entry in parts.values():
        if entry["part_id"] is None:
            entry["reason"] = "the stored model does not name the part of these surfaces"
            continue
        for label in ("max", "min"):
            try:
                got = measure(res, {"quantity": f"{label}_temperature",
                                    "side": entry["part_id"], "step": step})
            except ModelError as exc:
                entry["reason"] = str(exc)
                continue
            place = got["location"]
            entry[label] = {
                **_shown(got["value_si"], "temperature", units), "value_K": got["value_si"],
                "node": place["node"], "x_m": place["coordinates_si"][0],
                "y_m": place["coordinates_si"][1], "equal_nodes": got["equal_nodes"]}  # fmt: skip
    return {**_head(res, step, units), "parts": list(parts.values()),
            "convention": "extreme nodal temperature over the elements of each part; one of "
                          "several equal places is shown as representative"}  # fmt: skip


def part_changes(
    a: dict[str, Any], b: dict[str, Any], reason: str | None, units: UnitSettings
) -> list[dict[str, Any]]:
    """Peak of each part in two :func:`part_temperatures` readings, and ``b`` minus ``a``.

    Parts are matched by their identity, never by name or order. ``reason`` says why the two
    steps may not be subtracted at all. A change is in kelvin or its display counterpart and has
    no percentage: a percentage of a temperature in degrees Celsius has no meaning.
    """
    sides = [{p["part_id"] or p["address"]: p for p in x["parts"]} for x in (a, b)]
    rows = []
    for key in dict.fromkeys([*sides[0], *sides[1]]):
        old, new = (s.get(key) for s in sides)
        ka, kb = (p["max"]["value_K"] if p and p["max"] else None for p in (old, new))
        why = reason
        if why is None and (old is None or new is None):
            why = f"the {'baseline' if old is None else 'comparison'} has no such part"
        if why is None and (ka is None or kb is None):
            why = (old if ka is None else new).get("reason") or "a value is missing"
        rows.append({
            "part_id": (new or old)["part_id"], "name": (new or old)["name"],
            "address": (new or old)["address"], "unit": unit_label("temperature", units),
            "baseline": _shown(ka, "temperature", units)["value"],
            "comparison": _shown(kb, "temperature", units)["value"],
            "delta": None if why else _shown(kb - ka, "temperature_difference", units)["value"],
            "delta_unit": unit_label("temperature_difference", units),
            "si_K": {"baseline": ka, "comparison": kb,
                     "difference": None if why else kb - ka},
            "baseline_place": old and old["max"], "comparison_place": new and new["max"],
            **({"reason": why} if why else {})})  # fmt: skip
    return rows


def energy(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Every stored energy-balance term of one step.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, terms{heat_in, heat_out, net, stored_rate,
        imbalance, relative_imbalance: {value, unit}}, flows`` (as :func:`heat_flows`),
        ``convention``.
    """
    units = _units(res, units)
    step = _step(res, step)
    terms = {
        column: {
            "value": _num(_energy_values(column, values[step], units)),
            "unit": _energy_unit(column, units),
        }
        for column, values in res.energy_balance().items()
    }
    return {
        **_head(res, step, units),
        "terms": terms,
        "flows": heat_flows(res, step, units)["flows"],
        "convention": (
            "heat positive into the body; imbalance = net - stored_rate; relative imbalance "
            "is signed, divided by the largest term"
        ),
    }


def films(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Coefficient, wall temperature and heat of every convection condition and stream.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, films[{name, address, type, selection, h,
        wall_temperature, fluid_temperature, heat, reasons}]``; heat is positive into
        the body. Stream films report the stream's stored mean ``h``; their ``heat`` is
        the heat picked up from the walls.
    """
    units = _units(res, units)
    step = _step(res, step)
    time = float(res.times[step])
    out = []
    for bc in res.model.bcs if res.model else []:
        if not isinstance(bc, (Convection, CorrelationConvection)) or not bc.active:
            continue
        reasons: list[str] = []
        h_value = fluid = wall = heat = None
        key = f"h_mean:{bc.name}"
        if key in res.term_result_names:
            h_value = res.term_result(key)[step]
        elif isinstance(bc, Convection) and isinstance(bc.h, Constant):
            h_value = bc.h(t=time)
        else:
            reasons.append("h varies over the surface or with temperature and is not stored")
        T_inf = bc.T_inf
        if isinstance(T_inf, Constant) or not (
            getattr(T_inf, "depends_on_position", False)
            or getattr(T_inf, "depends_on_T", False)
        ):
            fluid = T_inf(t=time)
        try:
            wall = measure(
                res,
                {"quantity": "mean_temperature", "selection": bc.selection, "step": step},
            )["value_si"]
        except ModelError as exc:
            reasons.append(str(exc))
        if bc.name in res.heat_flow_names:
            heat = res.heat_flow(bc.name)[step]
        out.append(
            {
                "name": bc.name,
                "address": f"load:{bc.uid or bc.name}",
                "type": type(bc).__name__,
                "selection": bc.selection,
                "h": _shown(h_value, "htc", units),
                "wall_temperature": _shown(wall, "temperature", units),
                "fluid_temperature": _shown(fluid, "temperature", units),
                "heat": _shown(heat, "power", units),
                "reasons": reasons,
            }
        )
    for row in stream_summary(res, step):
        try:
            wall = float(np.mean(wall_temperature(res, row.name, step)[1]))
            reasons = []
        except ModelError as exc:
            wall, reasons = None, [str(exc)]
        out.append(
            {
                "name": row.name,
                "address": _source_address(res, row.name),
                "type": "Stream",
                "selection": None,
                "h": _shown(row.h_mean, "htc", units),
                "wall_temperature": _shown(wall, "temperature", units),
                "fluid_temperature": _shown(row.T_in, "temperature", units),
                "heat": _shown(row.heat, "power", units),
                "reasons": reasons,
            }
        )
    return {**_head(res, step, units), "films": out}


_STREAM_COLUMNS = (
    ("mass_flow", "mass_flow"), ("h_mean", "htc"), ("dp", "pressure"),
    ("T_in", "temperature"), ("T_out", "temperature"), ("heat", "power"),
)


def stream_curves(
    res: Results, stream: str, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Fluid and mean wall temperature of an in-plane stream against its path coordinate.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, stream, s_unit, temperature_unit, fluid{s_m, s, T},
        wall{s_m, s, T}``.
    """
    units = _units(res, units)
    step = _step(res, step)
    s_wall, t_wall = wall_temperature(res, stream, step)
    s_fluid = np.asarray(res.stream(stream)["s"], dtype=float)
    t_fluid = res.fluid_temperature(stream, step)

    def curve(s: ndarray, t: ndarray) -> dict[str, list]:
        return {
            "s_m": s.tolist(),
            "s": _nums(from_si(s, "length", units)),
            "T": _nums(from_si(t, "temperature", units)),
        }

    return {
        **_head(res, step, units),
        "stream": stream,
        "s_unit": unit_label("length", units),
        "temperature_unit": unit_label("temperature", units),
        "fluid": curve(s_fluid, t_fluid),
        "wall": curve(s_wall, t_wall),
    }


def streams(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Stored numbers of every stream at one step.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, streams[{name, address, mode, regime, Re,
        mass_flow, h_mean, dp, T_in, T_out, heat}]``; dimensional entries are
        ``{value, unit}``.
    """
    units = _units(res, units)
    step = _step(res, step)
    out = []
    for row in stream_summary(res, step):
        out.append(
            {
                "name": row.name,
                "address": _source_address(res, row.name),
                "mode": row.mode,
                "regime": flow_regime(row.Re),
                "Re": _num(row.Re),
                **{
                    name: _shown(getattr(row, name), quantity, units)
                    for name, quantity in _STREAM_COLUMNS
                },
            }
        )
    return {**_head(res, step, units), "streams": out}


def network(
    res: Results, step: int | None = None, units: UnitSettings | None = None
) -> dict[str, Any]:
    """Branch flows and pressure drops of the flow network at one step.

    Returns
    -------
    dict
        ``run_id, step, time_s, time, branches[{address, id, from, to, kind, stream,
        mass_flow, dp, reason}], nodes[{address, id, pressure, inflow, reason}]``. Node
        ``pressure`` and ``inflow`` are the prescribed inputs; solved values are not stored.
    """
    units = _units(res, units)
    step = _step(res, step)
    net = res.model.network if res.model else None
    if net is None:
        return {**_head(res, step, units), "branches": [], "nodes": []}
    rows = {r.name: r for r in stream_summary(res, step)}
    branches = []
    for branch in net.branches:
        row = rows.get(branch.stream)
        entry = {
            "address": f"branch:{branch.id}",
            "id": branch.id,
            "from": branch.node_from,
            "to": branch.node_to,
            "kind": branch.kind,
            "stream": branch.stream,
            "mass_flow": _shown(row.mass_flow if row else None, "mass_flow", units),
            "dp": _shown(row.dp if row else None, "pressure", units),
        }
        if row is None:
            entry["reason"] = "only branches carrying a stream have stored results"
        branches.append(entry)
    nodes = [
        {
            "address": f"node:{n.id}",
            "id": n.id,
            "pressure": _shown(n.pressure, "pressure", units),
            "inflow": _shown(n.inflow, "mass_flow", units),
            "reason": "solved node pressures are not stored in the results",
        }
        for n in net.nodes
    ]
    return {**_head(res, step, units), "branches": branches, "nodes": nodes}


# --------------------------------------------------------------------------- comparison


def compare(
    res_a: Results,
    res_b: Results,
    quantity: str = "temperature",
    steps: int | Sequence[int | None] | None = None,
    probes: Sequence[Any] = (),
    loads: Sequence[str] | None = (),
    units: UnitSettings | None = None,
) -> dict[str, Any]:
    """Compare run B (comparison) with run A (baseline).

    Parameters
    ----------
    res_a, res_b : Results
    quantity : str
        A key of :data:`QUANTITY_FIELDS`, used for extrema and probes.
    steps : int, pair or None
        One step for both runs, or ``(baseline, comparison)``; default the last of each.
    probes : sequence
        ``{"x_m", "y_m"[, "name"]}`` or ``(x_m, y_m)``.
    loads : sequence of str
        Names of boundary conditions or loads whose heat flow is compared; ``None`` for all.
        :mod:`thermalfea.study.comparison` decides which belong together and may be subtracted.
    units : UnitSettings, optional
        Both runs are shown in these; default those of ``res_a``.

    Returns
    -------
    dict
        ``quantity, unit, baseline{run_id, step, time_s}, comparison{...}, compatible,
        reason, min, max, parts[..], probes[..], loads[..]``; each row has ``baseline, comparison,
        delta`` (comparison minus baseline) and ``reason`` when ``delta`` is ``None``. A load
        also has ``percent`` of the baseline or ``percent_reason``, its places in both runs and
        the SI values.
    """
    units = _units(res_a, units)
    public, key = _field_key(quantity)
    if steps is None or isinstance(steps, (int, np.integer)):
        pair = (steps, steps)
    else:
        pair = tuple(steps)
        if len(pair) != 2:
            raise ModelError("steps must be one index or (baseline, comparison)")
    runs = (res_a, res_b)
    index = [_step(r, s) for r, s in zip(runs, pair, strict=True)]
    times = [float(r.times[i]) for r, i in zip(runs, index, strict=True)]
    bases = [comparison.basis(r, i) for r, i in zip(runs, index, strict=True)]
    why_not = comparison.basis_reason(*bases)
    reason = why_not[1] if why_not else None

    delta_quantity = "temperature_difference" if key == "T" else None

    def row(a: float | None, b: float | None, to_show: Any, to_delta: Any,
            why: str | None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "baseline": None if a is None else _num(to_show(a)),
            "comparison": None if b is None else _num(to_show(b)),
            "delta": None,
        }
        why = why or reason
        if why is None and (a is None or b is None):
            why = "a value is missing"
        if why is None:
            out["delta"] = _num(to_delta(b - a))
        else:
            out["reason"] = why
        return out

    def show(si: float) -> float:
        return float(_field_values(key, si, units))

    def show_delta(si: float) -> float:
        if delta_quantity:
            return float(from_si(si, delta_quantity, units))
        return float(_field_values(key, si, units))

    def power(si: float) -> float:
        return float(from_si(si, "power", units))

    def extremum(res: Results, step: int, pick: Any) -> float | None:
        si = field(res, public, step, UnitSettings())
        values = [v for v in si["values"] if v is not None]
        return pick(values) if values else None

    extrema = {
        name: row(extremum(res_a, index[0], pick), extremum(res_b, index[1], pick),
                  show, show_delta, None)
        for name, pick in (("min", min), ("max", max))
    }
    probe_rows = []
    for item in probes:
        spec = item if isinstance(item, dict) else {"x_m": item[0], "y_m": item[1]}
        x, y = float(spec["x_m"]), float(spec["y_m"])
        values: list[float | None] = [None, None]
        problems = []
        for i, (res, label) in enumerate(zip(runs, ("baseline", "comparison"), strict=True)):
            hits = _containing(res.mesh, np.array([[x, y]]))[0]
            if not hits:
                problems.append(f"the point is outside the {label} model")
                continue
            sides = _side_values(res, index[i], hits, [public], UnitSettings())
            found = [s["values"][public]["value"] for s in sides]
            if not np.allclose(found, found[0], rtol=1e-9, atol=1e-9):
                problems.append(f"the point has different values per side in the {label}")
                continue
            values[i] = found[0]
        probe_rows.append(
            {"name": spec.get("name", f"({x:g}, {y:g})"), "x_m": x, "y_m": y,
             "unit": _field_unit(key, units),
             **row(values[0], values[1], show, show_delta, "; ".join(problems) or None)}
        )
    load_rows = []
    read = [comparison.heat_reading(r, i) for r, i in zip(runs, index, strict=True)]
    for r in comparison.heat_rows(*read, names=loads):
        si = {k: r[k] for k in ("baseline", "comparison", "difference")}
        shown = {k: None if v is None else _num(power(v)) for k, v in si.items()}
        load_rows.append({
            "name": r["name"], "unit": unit_label("power", units),
            "baseline": shown["baseline"], "comparison": shown["comparison"],
            "delta": shown["difference"], "percent": r["percent"],
            **({"reason": r["reason"], "reason_code": r["reason_code"]} if r["reason"] else {}),
            **({"percent_reason": r["percent_reason"]} if r["percent_reason"] else {}),
            "baseline_name": r["baseline_name"], "comparison_name": r["comparison_name"],
            "baseline_target": r["baseline_target"], "comparison_target": r["comparison_target"],
            "si_W": si})
    return {
        "quantity": public,
        "unit": _field_unit(key, units),
        "delta_unit": (unit_label(delta_quantity, units) if delta_quantity
                       else _field_unit(key, units)),
        "baseline": {"run_id": res_a.run_id, "step": index[0], "time_s": times[0]},
        "comparison": {"run_id": res_b.run_id, "step": index[1], "time_s": times[1]},
        "compatible": reason is None,
        "reason": reason,
        "reason_code": why_not[0] if why_not else None,
        "percent_of": comparison.PERCENT_LABEL,
        **extrema,
        "parts": part_changes(*(part_temperatures(r, i, units) for r, i in zip(
            runs, index, strict=True)), reason, units),
        "probes": probe_rows,
        "loads": load_rows,
    }


__all__ = [
    "QUANTITY_FIELDS", "compare", "contacts", "energy", "field", "films", "heat_flows",
    "history", "info", "mesh_arrays", "network", "nodal_probe", "part_changes",
    "part_temperatures", "path", "probe",
    "stream_curves", "streams", "vectors",
]
