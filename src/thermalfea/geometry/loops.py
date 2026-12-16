"""Pure-NumPy boundary polyline chaining for 2D surface loops.

Shared by headless exporters (such as the browser Workbench snapshot) without
importing ``thermalfea.gui`` or ``gmsh``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from numpy import ndarray

if TYPE_CHECKING:
    from .builder import BuiltGeometry

_XY = 2


def chain_loops(polylines: list[ndarray], tol: float) -> list[ndarray]:
    """Join open 2D polylines end-to-end into closed surface loops.

    Parameters
    ----------
    polylines : list of ndarray, shape (n_i, >=2)
        Sampled boundary curves [m] belonging to one surface.
    tol : float
        Endpoint matching tolerance [m].

    Returns
    -------
    list of ndarray, shape (k, 2)
        Closed loops [m] with the first vertex not repeated at the end.
    """
    pending = [np.asarray(line, dtype=float)[:, :_XY] for line in polylines if len(line) >= _XY]
    loops: list[ndarray] = []
    while pending:
        loop = pending.pop(0)
        while np.linalg.norm(loop[0] - loop[-1]) > tol and pending:
            end = loop[-1]
            for i, cand in enumerate(pending):
                if np.linalg.norm(cand[0] - end) <= tol:
                    loop = np.concatenate([loop, cand[1:]])
                elif np.linalg.norm(cand[-1] - end) <= tol:
                    loop = np.concatenate([loop, cand[-2::-1]])
                else:
                    continue
                pending.pop(i)
                break
            else:
                break
        if np.linalg.norm(loop[0] - loop[-1]) <= tol:
            loop = loop[:-1]
        loops.append(loop)
    return loops


def surface_loops(built: BuiltGeometry) -> dict[int, list[list[list[float]]]]:
    """Extract JSON-serializable 2D boundary loops [m] for each surface in ``built``."""
    tol = 1e-6 * max(built.diagonal, 1e-12)
    members: dict[int, list[ndarray]] = {}
    for curve_tag, surf_tags in built.curve_surfaces.items():
        poly = built.curve_polylines.get(curve_tag)
        if poly is None:
            continue
        xy = np.asarray(poly, dtype=float)[:, :_XY]
        for stag in surf_tags:
            members.setdefault(int(stag), []).append(xy)
    out: dict[int, list[list[list[float]]]] = {}
    for stag in sorted(built.surfaces):
        if stag not in members:
            continue
        loops = chain_loops(members[stag], tol)
        out[int(stag)] = [[[float(p[0]), float(p[1])] for p in loop] for loop in loops]
    return out
