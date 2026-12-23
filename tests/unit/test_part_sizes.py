"""Part (surface) mesh sizes, 3C UX-04: coarser, finer, shared edges, refinements, storage."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

import thermalfea.api as api
from thermalfea.core.errors import MeshError, ModelError
from thermalfea.model.identity import ensure_ids
from thermalfea.model.selections import rename_selection, selection_users
from thermalfea.model.serialize import from_json, to_json
from thermalfea.model.settings import MeshSettings, Refinement


def two_parts(hole: bool = False):
    """Two adjoining 50 x 40 mm rectangles; selections left, right, seam and (rim)."""
    m = api.new_model(name="two parts")
    g = m.geometry
    from thermalfea.model.geometry_ops import Boolean, Circle, Rectangle

    g.append(Rectangle("L", 0.0, 0.0, 0.05, 0.04))
    g.append(Rectangle("R", 0.05, 0.0, 0.05, 0.04))
    if hole:
        g.append(Circle("H", 0.043, 0.02, 0.005))
        g.append(Boolean("cut", "cut", ["L"], ["H"]))
    m.mesh_settings = MeshSettings(global_size=0.005)
    built = api.build(m)
    api.select_surfaces(m, built, "left", lambda f: f.center[0] < 0.05)
    api.select_surfaces(m, built, "right", lambda f: f.center[0] > 0.05)
    api.select_curves(m, built, "seam", lambda f: abs(f.center[0] - 0.05) < 1e-9)
    api.select_curves(m, built, "far_left", lambda f: abs(f.center[0]) < 1e-9)
    if hole:
        api.select_curves(m, built, "rim", lambda f: 0.03 < f.center[0] < 0.049
                          and 0.01 < f.center[1] < 0.03)
    ensure_ids(m)
    return m, built


def edge_lengths(mesh, keep):
    """Lengths [m] of the triangle/quad sides of elements whose centroid satisfies ``keep``."""
    out = []
    for b in mesh.blocks:
        n = 3 if b.etype.lower().startswith("t") else 4
        xy = mesh.nodes[b.conn[:, :n], :2]
        mid = xy.mean(axis=1)
        xy = xy[[bool(keep(*p)) for p in mid]]
        out.append(np.linalg.norm(xy - np.roll(xy, -1, axis=1), axis=2).ravel())
    return np.concatenate(out)


def far_left(x, y):
    return x < 0.02


def far_right(x, y):
    return x > 0.08


@pytest.mark.parametrize("shape,order", [("tri", 1), ("tri", 2), ("quad", 1), ("quad", 2)])
def test_finer_part_target_applies_inside_the_part_only(shape, order):
    m, built = two_parts()
    m.mesh_settings.element_shape, m.mesh_settings.order = shape, order
    base = api.mesh(m, built)
    m.mesh_settings.part_sizes = {"left": 0.002}
    fine = api.mesh(m, built)
    assert np.median(edge_lengths(base, far_left)) == pytest.approx(0.005, rel=0.25)
    assert np.median(edge_lengths(fine, far_left)) == pytest.approx(0.002, rel=0.25)
    assert np.median(edge_lengths(fine, far_right)) == pytest.approx(0.005, rel=0.35)


def test_coarser_part_target_is_not_clamped_to_the_global_size():
    m, built = two_parts()
    m.mesh_settings.part_sizes = {"right": 0.01}
    mesh = api.mesh(m, built)
    assert np.median(edge_lengths(mesh, far_left)) == pytest.approx(0.005, rel=0.25)
    assert np.median(edge_lengths(mesh, far_right)) > 0.0075


def seam_spacing(mesh):
    x, y = mesh.nodes[:, 0], mesh.nodes[:, 1]
    return np.diff(np.unique(np.round(y[np.abs(x - 0.05) < 1e-9], 9)))


def test_shared_edge_takes_the_finer_side():
    m, built = two_parts()
    m.mesh_settings.part_sizes = {"left": 0.002, "right": 0.01}
    assert seam_spacing(api.mesh(m, built)).max() == pytest.approx(0.002, rel=0.1)


def test_local_requests_win_only_where_finer_and_a_far_size_does_not_override_a_part():
    m, built = two_parts(hole=True)
    s = m.mesh_settings
    s.part_sizes = {"left": 0.002, "right": 0.01}
    s.refinements = [Refinement("rim", 0.00025, 0.005, 0.0, 0.006)]
    mesh = api.mesh(m, built)
    rim = edge_lengths(mesh, lambda x, y: math.hypot(x - 0.043, y - 0.02) < 0.0053)
    assert np.median(rim) < 0.0004
    assert np.median(edge_lengths(mesh, far_left)) == pytest.approx(0.002, rel=0.25)
    assert np.median(edge_lengths(mesh, far_right)) > 0.007
    # a finer request on the boundary of a sized part
    s.refinements, s.curve_sizes = [], {"far_left": 0.001}
    x, y = api.mesh(m, built).nodes.T[:2]
    assert np.diff(np.sort(y[np.abs(x) < 1e-9])).max() == pytest.approx(0.001, rel=0.1)
    # a coarser one does not enlarge the part
    s.curve_sizes = {"far_left": 0.02}
    x, y = api.mesh(m, built).nodes.T[:2]
    assert np.diff(np.sort(y[np.abs(x) < 1e-9])).max() == pytest.approx(0.002, rel=0.1)


def test_structured_part_uses_its_own_target_for_automatic_divisions():
    m, built = two_parts()
    m.mesh_settings.structured_surfaces = ["left"]
    m.mesh_settings.part_sizes = {"left": 0.0025}
    assert len(seam_spacing(api.mesh(m, built))) == 16


def test_overlapping_part_sizes_take_the_finest():
    m, built = two_parts()
    m.mesh_settings.part_sizes = {"all": 0.01, "left": 0.0025}
    mesh = api.mesh(m, built)
    assert np.median(edge_lengths(mesh, far_left)) == pytest.approx(0.0025, rel=0.25)
    assert np.median(edge_lengths(mesh, far_right)) > 0.007


def test_errors_name_the_part_rule():
    m, built = two_parts()
    m.mesh_settings.part_sizes = {"nowhere": 0.002}
    with pytest.raises(MeshError, match="nowhere"):
        api.mesh(m, built)
    m.mesh_settings.part_sizes = {"seam": 0.002}
    with pytest.raises(MeshError, match="dimension"):
        api.mesh(m, built)
    with pytest.raises(ModelError, match="positive"):
        MeshSettings(global_size=0.01, part_sizes={"left": 0.0})


def test_stored_only_when_used_and_follows_renames():
    m, _ = two_parts()
    assert "part_sizes" not in to_json(m)["mesh_settings"]
    m.mesh_settings.part_sizes = {"left": 0.002}
    data = json.loads(json.dumps(to_json(m)))
    back = from_json(data)
    assert back.mesh_settings.part_sizes == {"left": 0.002}
    assert any("part size" in u.label for u in selection_users(back, "left"))
    rename_selection(back, "left", "hot")
    assert back.mesh_settings.part_sizes == {"hot": 0.002}
