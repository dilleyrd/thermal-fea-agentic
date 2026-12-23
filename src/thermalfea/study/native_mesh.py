"""Mesh plan and mesh inspection for any 2D model (3C, UX-04).

:func:`plan` explains, before anything is meshed, which size applies where, which rules are
overridden and why, and roughly how many cells to expect. :func:`inspect` checks a generated
native mesh and describes what was realized: cell families, sizes per part and per
controlled boundary, and quality. The solver duplicates the nodes of a contact interface
itself, so an inspection mesh shows them once and a run mesh twice. Nothing here changes a setting,
and quality numbers are reported without pass limits.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

import numpy as np
from numpy import ndarray

from ..core.errors import MeshError, ModelError
from ..core.mesh import Mesh
from ..core.units import UnitSettings, from_si, unit_label
from ..geometry.builder import BuiltGeometry
from ..meshing.mesher import part_targets
from ..model.model import Model, part_name
from ..model.selections import StaleSelectionError, resolve
from . import native_results as nres
from .workbench_mesh import MAX_DRAWN_TRIANGLES

#: Area of an equilateral triangle of side 1.
_TRI = math.sqrt(3.0) / 4.0
_SHELLS = 40
_REL = 1e-9
ALGORITHMS = {"frontal": "Frontal-Delaunay", "delaunay": "Delaunay",
              "frontal_quad": "Frontal-Delaunay for quads"}


def _tags(model: Model, built: BuiltGeometry, name: str, dims: tuple[int, ...]) -> list[int]:
    selection = model.selections.get(name)
    if selection is None or selection.dim not in dims:
        return []
    try:
        return [int(t) for t in resolve(selection, built)]
    except (StaleSelectionError, ModelError):
        return []


def _finer(a: float, b: float) -> bool:
    return a < b * (1.0 - _REL)


def plan(model: Model, built: BuiltGeometry, units: UnitSettings | None = None
         ) -> dict[str, Any]:
    """Effective mesh settings of a built model (sizes in m plus display text).

    Returns
    -------
    dict
        ``settings``; ``surfaces`` with the target that applies and its source; ``rules``
        with ``status`` (effective, partly, overridden, missing) and a reason;
        ``estimate`` of the cell count with its basis; ``too_large`` with the reason when an
        inspection would exceed the drawing limit.
    """
    units = units or model.display_units
    ms = model.mesh_settings

    def text(size: float) -> str:
        return f"{from_si(size, 'length', units):.4g} {unit_label('length', units)}"

    problems: list[str] = []
    try:
        base = part_targets(model, built)
    except MeshError as exc:
        problems.append(str(exc))
        base = dict.fromkeys(built.surfaces, ms.global_size)
    sized = {t: name for name in ms.part_sizes for t in _tags(model, built, name, (2,))}
    owner = {t: part_name(r) for r in model.regions
             for t in _tags(model, built, r.selection, (2,))}
    label = {r.selection: part_name(r) for r in model.regions}
    mapped = {t for n in ms.structured_surfaces for t in _tags(model, built, n, (2,))}
    if not ms.part_sizes and ms.refinements:
        far = min(r.size_max for r in ms.refinements)
        base = {t: min(s, far) for t, s in base.items()}

    def around(dim: int, tag: int) -> float:
        surfaces = ([tag] if dim == 2 else built.curve_surfaces.get(tag, []) if dim == 1 else
                    [s for c in built.point_curves.get(tag, [])
                     for s in built.curve_surfaces.get(c, [])])
        return min((base[s] for s in surfaces if s in base), default=ms.global_size)

    rules: list[dict[str, Any]] = [{
        "address": "mesh:settings", "kind": "global", "label": "Whole model",
        "size_m": ms.global_size, "text": text(ms.global_size), "count": len(base),
        **({"status": "effective", "reason": ""} if not sized else
           {"status": "partly", "reason": "parts with their own target do not use it"}
           if len(sized) < len(base) else
           {"status": "overridden", "reason": "every part has its own target"})}]

    def rule(table: str, name: str, dim: int, size: float) -> None:
        tags = _tags(model, built, name, (dim,))
        row = {"address": f"meshrule:{table}:{name}", "kind": table,
               "label": label.get(name, name), "size_m": size, "text": text(size),
               "count": len(tags), "status": "effective", "reason": ""}
        if not tags:
            row.update(status="missing", reason="its selection matches nothing")
        else:
            limit = {t: (base[t] if dim == 2 else around(dim, t)) for t in tags}
            lost = [t for t in tags if _finer(limit[t], size)]
            if lost:
                row.update(status="overridden" if len(lost) == len(tags) else "partly",
                           reason=f"the surrounding target {text(min(limit[t] for t in lost))} "
                                  "is finer, and the finer request applies")
            if dim == 1 and all(set(built.curve_surfaces.get(t, [])) & mapped for t in tags):
                row.update(status="overridden",
                           reason="the mapped mesh there uses divisions instead of sizes")
        rules.append(row)

    for name, size in ms.part_sizes.items():
        rule("part_sizes", name, 2, size)
        shared = [c for c, ss in built.curve_surfaces.items() if len(ss) > 1
                  and any(sized.get(s) == name for s in ss)]
        finer = [c for c in shared if _finer(around(1, c), size)]
        if finer and rules[-1]["status"] == "effective":
            rules[-1]["reason"] = (f"{len(finer)} shared boundar{'y' if len(finer) == 1 else 'ies'}"
                                   " use the finer neighbour; cells grow from there")
    for name, size in ms.curve_sizes.items():
        rule("curve_sizes", name, 1, size)
    for name, size in ms.point_sizes.items():
        rule("point_sizes", name, 0, size)
    for name, n in ms.curve_divisions.items():
        tags = _tags(model, built, name, (1,))
        rules.append({"address": f"meshrule:curve_divisions:{name}", "kind": "curve_divisions",
                      "label": label.get(name, name), "size_m": None, "text": f"{n} divisions",
                      "count": len(tags), "status": "effective" if tags else "missing",
                      "reason": ("exact count; sizes do not change it" if tags else
                                 "its selection matches nothing")})
    for name in ms.structured_surfaces:
        tags = _tags(model, built, name, (2,))
        rules.append({"address": f"meshrule:structured:{name}", "kind": "structured",
                      "label": label.get(name, name), "size_m": None, "text": "mapped mesh",
                      "count": len(tags), "status": "effective" if tags else "missing",
                      "reason": ("size rules inside it do not apply" if tags else
                                 "its selection matches nothing")})
    for i, r in enumerate(ms.refinements):
        tags = _tags(model, built, r.selection, (0, 1))
        dim = model.selections[r.selection].dim if tags else 1
        row = {"address": f"meshrule:refinement:{i}", "kind": "refinement",
               "label": label.get(r.selection, r.selection), "size_m": r.size_min,
               "size_far_m": r.size_max, "dist_min_m": r.dist_min, "dist_max_m": r.dist_max,
               "text": f"{text(r.size_min)} within {text(r.dist_min)}, growing to "
                       f"{text(r.size_max)} at {text(r.dist_max)}",
               "count": len(tags), "status": "effective", "reason": ""}
        if not tags:
            row.update(status="missing", reason="its selection matches nothing")
        elif not _finer(r.size_min, min(around(dim, t) for t in tags)) and _finer(
                min(around(dim, t) for t in tags), r.size_min):
            row.update(status="overridden", reason="the surrounding target is already finer")
        elif not ms.part_sizes and _finer(r.size_max, ms.global_size):
            row["reason"] = (f"its far size {text(r.size_max)} is finer than the global target "
                             "and applies to the whole model")
        rules.append(row)

    surfaces = [{"surface": t, "part": owner.get(t), "target_m": s, "text": text(s),
                 "source": ("mapped mesh" if t in mapped else
                            f"part target of {label.get(sized[t], sized[t])}" if t in sized
                            else "global target" if not _finer(s, ms.global_size)
                            else "far size of a refinement"),
                 "area_m2": float(built.surfaces[t].measure)} for t, s in sorted(base.items())]
    estimate = _estimate(model, built, base)
    too_large = None
    if estimate > MAX_DRAWN_TRIANGLES:
        too_large = (f"These settings would give about {estimate:,.0f} cells. Inspection is "
                     f"limited to {MAX_DRAWN_TRIANGLES:,} so it finishes and draws promptly. "
                     "Use larger sizes, or solve without inspecting. Nothing was generated and "
                     "no setting was changed.")
    second = ms.order == 2
    quad = ms.element_shape == "quad"
    return {
        "settings": {"global_size_m": ms.global_size, "global_text": text(ms.global_size),
                     "shape": ms.element_shape, "order": ms.order,
                     "families": ([("Q8" if second else "Q4")] if quad or mapped else [])
                     + ["T6" if second else "T3"],
                     "algorithm": ms.algorithm, "algorithm_label": ALGORITHMS.get(
                         ms.algorithm, ms.algorithm), "smoothing": ms.smoothing_passes},
        "surfaces": surfaces, "rules": rules, "problems": problems,
        "overridden": sum(r["status"] in ("overridden", "partly") and r["kind"] != "global"
                          for r in rules),
        "estimate": {"cells": round(estimate), "basis": "surface areas, targets and refinement "
                     "distances; the generated count will differ"},
        "too_large": too_large,
    }


def _estimate(model: Model, built: BuiltGeometry, base: dict[int, float]) -> float:
    """Rough upper cell count of the requested sizes."""
    ms = model.mesh_settings
    cell = 0.8 if ms.element_shape == "quad" else _TRI
    total = sum(float(built.surfaces[t].measure) / (cell * s * s) for t, s in base.items() if s > 0)
    total += sum(2.0 * float(fp.measure) / max(min((base[s] for s in built.curve_surfaces.get(t, [])
                                                    if s in base), default=ms.global_size), 1e-12)
                 for t, fp in built.curves.items())
    for name, size in ms.curve_sizes.items():
        total += sum(4.0 * float(built.curves[t].measure) / size
                     for t in _tags(model, built, name, (1,)) if size > 0)
    whole = sum(float(fp.measure) for fp in built.surfaces.values())
    for r in ms.refinements:
        tags = _tags(model, built, r.selection, (0, 1))
        if not tags or not 0.0 < r.size_min <= r.size_max or not r.dist_max > r.dist_min:
            continue
        length = (sum(float(built.curves[t].measure) for t in tags)
                  if model.selections[r.selection].dim == 1 else 0.0)
        sides = 1.0 if all(len(built.curve_surfaces.get(t, [])) == 1 for t in tags) else 2.0
        edges = np.linspace(0.0, r.dist_max, _SHELLS + 1)
        left = whole
        for a, b in zip(edges[:-1], edges[1:], strict=True):
            d = 0.5 * (a + b)
            grow = min(1.0, max(0.0, (d - r.dist_min) / (r.dist_max - r.dist_min)))
            size = r.size_min + grow * (r.size_max - r.size_min)
            shell = min(left, sides * (length + 2.0 * math.pi * d) * (b - a))
            left -= shell
            total += shell / (cell * size * size)
    return total


# --------------------------------------------------------------------------- inspection
def content_id(mesh: Mesh) -> str:
    """Stable identifier of the exact nodes and cells of any mesh.

    Linear-triangle meshes keep the identifier of
    :func:`thermalfea.study.workbench_mesh.content_id`.
    """
    from .workbench_mesh import CONTENT_SCHEMA
    from .workbench_mesh import content_id as t3_id

    blocks = [b for b in mesh.blocks if b.conn.shape[0]]
    if len(blocks) == 1 and blocks[0].etype == "T3":
        return t3_id(mesh)
    h = hashlib.sha256(f"{CONTENT_SCHEMA};general;nodes={mesh.nodes.shape}".encode("ascii"))
    h.update(np.ascontiguousarray(mesh.nodes, dtype="<f8").tobytes())
    for b in blocks:
        h.update(f";{b.etype};{b.conn.shape}".encode("ascii"))
        h.update(np.ascontiguousarray(b.conn, dtype="<i8").tobytes())
        h.update(np.ascontiguousarray(b.elem_ids, dtype="<i8").tobytes())
    return f"mesh-{h.hexdigest()[:16]}"


def _corner_sides(mesh: Mesh) -> tuple[ndarray, ndarray]:
    """Corner-to-corner side lengths [m] and the region of each side's cell."""
    lengths, regions = [], []
    for b in mesh.blocks:
        n = 3 if b.etype.startswith("T") else 4
        xy = mesh.nodes[b.conn[:, :n], :2]
        lengths.append(np.linalg.norm(xy - np.roll(xy, -1, axis=1), axis=2).ravel())
        regions.append(np.repeat(np.asarray(b.region, dtype=int), n))
    return np.concatenate(lengths), np.concatenate(regions)


def _stats(v: ndarray) -> dict[str, float]:
    return {"min_m": float(v.min()), "median_m": float(np.median(v)), "max_m": float(v.max())}


def inspect(mesh: Mesh, model: Model, built: BuiltGeometry) -> dict[str, Any]:
    """Check one native mesh and describe what was realized (arrays under ``arrays``).

    Raises
    ------
    MeshError
        For an invalid mesh (bad connectivity, inverted or degenerate cells).
    """
    mesh.validate()
    arrays = nres.mesh_arrays(mesh)
    side, region = _corner_sides(mesh)
    owner = {t: r for r in model.regions for t in _tags(model, built, r.selection, (2,))}
    target = {x["surface"]: x["target_m"] for x in plan(model, built)["surfaces"]}
    parts = []
    for key in dict.fromkeys(getattr(owner.get(int(t)), "uid", None) for t in np.unique(region)):
        tags = [int(t) for t in np.unique(region)
                if getattr(owner.get(int(t)), "uid", None) == key]
        r = owner.get(tags[0])
        cells: dict[str, int] = {}
        for b in mesh.blocks:
            n = int(np.isin(np.asarray(b.region), tags).sum())
            if n:
                cells[b.etype] = cells.get(b.etype, 0) + n
        parts.append({"part": part_name(r) if r else "no part assigned",
                      "address": f"part:{r.uid}" if r else None, "surfaces": tags, "cells": cells,
                      "target_m": min((target[t] for t in tags if t in target), default=None),
                      "sides": _stats(side[np.isin(region, tags)])})
    boundaries = []
    ms = model.mesh_settings
    wanted = [("curve_sizes", n, s) for n, s in ms.curve_sizes.items()]
    wanted += [("curve_divisions", n, None) for n in ms.curve_divisions]
    wanted += [("refinement", r.selection, r.size_min) for r in ms.refinements]
    by_curve: dict[int, list[ndarray]] = {}
    for fb in mesh.facets:
        seg = np.linalg.norm(mesh.nodes[fb.conn[:, 1], :2] - mesh.nodes[fb.conn[:, 0], :2],
                             axis=1)
        for tag in np.unique(fb.entity).tolist():
            by_curve.setdefault(int(tag), []).append(seg[fb.entity == tag])
    for kind, name, size in wanted:
        found = [x for t in _tags(model, built, name, (1,)) for x in by_curve.get(t, [])]
        if found:
            seg = np.concatenate(found)
            boundaries.append({"rule": kind, "selection": name, "requested_m": size,
                               "segments": int(seg.size), "sides": _stats(seg)})
    q = arrays["quality"]
    return {
        "mesh_id": content_id(mesh), "nodes": int(mesh.n_nodes), "cells": int(mesh.n_elements),
        "families": arrays["counts"], "invalid_cells": 0, "parts": parts,
        "controlled_boundaries": boundaries,
        "sides": _stats(side), "quality": {
            "min_angle_deg": min((v for v in q["min_angle_deg"] if v is not None), default=None),
            "max_aspect_ratio": max((v for v in q["aspect_ratio"] if v is not None),
                                    default=None),
            "min_jacobian_ratio": min((v for v in q["jacobian_ratio"] if v is not None),
                                      default=None)},
        "worst": arrays["worst"],
        "note": "Shape measures describe the cells. They do not establish solution accuracy.",
        "arrays": arrays,
    }
