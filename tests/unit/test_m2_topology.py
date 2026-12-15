"""M2 verification: topology snapshots, per-side physical measures, coincidence and lineage."""

from __future__ import annotations

import math

import pytest

from thermalfea import api
from thermalfea.core.errors import GeometryError
from thermalfea.geometry.topology import (
    EntityFacts,
    Side,
    Topology,
    inspect_geometry,
)
from thermalfea.model import geometry_ops as ops
from thermalfea.model.selections import Fingerprint, Selection, StaleSelectionError, resolve


def test_planar_measures_sides_normals_and_classification() -> None:
    """F03/F04/T02/T03: exact bounds, outward normals, partition vs cross-part, planar measures."""
    model = api.new_model(name="three-blocks")
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, 0.1, 0.1, id="a1")
    geo.rectangle(0.1, 0.0, 0.1, 0.1, id="a2")
    geo.rectangle(0.2, 0.0, 0.1, 0.1, id="b1")
    built = api.build(model)

    api.select_surfaces(model, built, "s_a1", where=lambda s: s.center[0] < 0.1)
    api.select_surfaces(model, built, "s_a2", where=lambda s: 0.1 < s.center[0] < 0.2)
    api.select_surfaces(model, built, "s_b1", where=lambda s: s.center[0] > 0.2)

    # Before assigning regions, thickness is unknown -> physical measures are None with reason.
    unassigned = inspect_geometry(model, built)
    assert unassigned["build_id"] == built.build_id
    assert unassigned["serial"] == built.serial
    assert all(d["volume"] is None and d["volume_unknown"] == "unknown_thickness"
               for d in unassigned["domains"])

    part_a = api.create_part(model, "PartA", ["s_a1", "s_a2"])
    part_b = api.create_part(model, "PartB", ["s_b1"])
    api.assign_region(model, "s_a1", material="Copper (pure)", thickness=0.01)
    api.assign_region(model, "s_a2", material="Copper (pure)", thickness=0.01)
    api.assign_region(model, "s_b1", material="Aluminum, Pure", thickness=0.02)

    info = inspect_geometry(model, built)
    assert len(info["domains"]) == 3
    by_x = sorted(info["domains"], key=lambda d: d["center"][0])
    # Exact straight-edge bounds have zero gmsh 1e-7 padding.
    assert by_x[0]["bounds_exact"] is True
    assert by_x[0]["bounds"][0] == pytest.approx(0.0, abs=1e-15)
    assert by_x[0]["bounds"][3] == pytest.approx(0.1, abs=1e-15)
    assert by_x[0]["measure"] == pytest.approx(0.01, rel=1e-12)
    assert by_x[0]["volume"] == pytest.approx(0.0001, rel=1e-12)
    assert by_x[0]["part_id"] == part_a.uid
    assert by_x[2]["volume"] == pytest.approx(0.0002, rel=1e-12)
    assert by_x[2]["part_id"] == part_b.uid

    # Shared edge at x=0.1 is a same-part partition with equal thickness.
    part_edge = next(
        b for b in info["boundaries"] if b["shared"] and abs(b["center"][0] - 0.1) < 1e-9
    )
    assert part_edge["classification"] == "partition"
    assert part_edge["unequal_thickness"] is False
    assert len(part_edge["sides"]) == 2
    # Outward normals from the two adjacent faces must point in opposite directions.
    n0, n1 = part_edge["sides"][0]["normal"], part_edge["sides"][1]["normal"]
    assert n0 is not None and n1 is not None
    assert sum(a * b for a, b in zip(n0, n1, strict=True)) == pytest.approx(-1.0, abs=1e-9)

    # Shared edge at x=0.2 is cross-part with unequal thickness (0.01 vs 0.02 m -> Decision 1).
    cross_edge = next(
        b for b in info["boundaries"] if b["shared"] and abs(b["center"][0] - 0.2) < 1e-9
    )
    assert cross_edge["classification"] == "cross_part"
    assert cross_edge["unequal_thickness"] is True
    areas = sorted(side["area"] for side in cross_edge["sides"])
    assert areas == pytest.approx([0.001, 0.002], rel=1e-12)


def test_axisymmetric_revolution_measures_and_zero_area_axis() -> None:
    """F04/§8: axisymmetric tube areas match pi*D*L and r=0 axis reports zero area explicitly."""
    # Nominal oil cooler copper tube: OD=0.0127, wall=0.0012446, L=2.0 m.
    od = 0.0127
    wall = 0.0012446
    r_out = od / 2.0
    r_in = r_out - wall
    length = 2.0

    tube = api.new_model(name="tube", analysis="axisymmetric")
    api.Geometry(tube).rectangle(r_in, 0.0, wall, length, id="tube_wall")
    built = api.build(tube)
    api.assign_region(tube, "all", material="Copper (pure)")
    info = inspect_geometry(tube, built)

    inner = next(b for b in info["boundaries"] if abs(b["center"][0] - r_in) < 1e-9)
    outer = next(b for b in info["boundaries"] if abs(b["center"][0] - r_out) < 1e-9)
    assert inner["sides"][0]["area"] == pytest.approx(math.pi * (2 * r_in) * length, rel=1e-12)
    assert outer["sides"][0]["area"] == pytest.approx(math.pi * od * length, rel=1e-12)
    assert inner["sides"][0]["measure_basis"] == "geometry_axisymmetric_revolution"
    expected_vol = math.pi * (r_out**2 - r_in**2) * length
    assert info["domains"][0]["volume"] == pytest.approx(expected_vol, rel=1e-12)

    # Solid cylinder touching axis r=0: axis boundary is present with zero area and flagged.
    rod = api.new_model(name="rod", analysis="axisymmetric")
    api.Geometry(rod).rectangle(0.0, 0.0, 0.05, 0.2, id="rod")
    built_rod = api.build(rod)
    api.assign_region(rod, "all", material="Copper (pure)")
    rod_info = inspect_geometry(rod, built_rod)
    axis_edges = [b for b in rod_info["boundaries"] if b["zero_axis_area"]]
    assert len(axis_edges) == 1
    assert axis_edges[0]["sides"][0]["area"] == pytest.approx(0.0, abs=1e-15)


def test_coincident_disconnected_geometry_and_unexpected_merge() -> None:
    """Owner Decision 2 (F03, F11, T02): pre-fragment coincidence, unexpected merges, proximity."""
    # Case 1: two identical overlapping rectangles -> coincident pre-fragment & unexpected merge.
    dup_model = api.new_model(name="coincident-domains")
    geo = api.Geometry(dup_model)
    geo.rectangle(0.0, 0.0, 0.1, 0.1, id="r1")
    geo.rectangle(0.0, 0.0, 0.1, 0.1, id="r2")
    built_dup = api.build(dup_model)
    info_dup = inspect_geometry(dup_model, built_dup)

    assert len(info_dup["pre_fragment"]["domains"]) == 2
    assert len(info_dup["domains"]) == 1
    assert any(c["dim"] == 2 for c in info_dup["coincident_disconnected"])
    assert len(info_dup["unexpected_merges"]) == 1
    merge = info_dup["unexpected_merges"][0]
    assert merge["whole_domains"] is True
    assert set(merge["contributors"]) == {"r1", "r2"}

    # Case 2: two touching rectangles -> coincident pre-fragment edges, clean conformal shared edge.
    touch_model = api.new_model(name="touching")
    geo2 = api.Geometry(touch_model)
    geo2.rectangle(0.0, 0.0, 0.1, 0.1, id="left")
    geo2.rectangle(0.1, 0.0, 0.1, 0.1, id="right")
    built_touch = api.build(touch_model)
    info_touch = inspect_geometry(touch_model, built_touch)
    assert any(c["dim"] == 1 for c in info_touch["coincident_disconnected"])
    assert info_touch["unexpected_merges"] == []
    assert sum(1 for b in info_touch["boundaries"] if b["shared"]) == 1

    # Case 3: close but separated bodies (1e-4 m gap) -> NEVER linked from proximity.
    gap_model = api.new_model(name="separated")
    geo3 = api.Geometry(gap_model)
    geo3.rectangle(0.0, 0.0, 0.1, 0.1, id="left")
    geo3.rectangle(0.1001, 0.0, 0.1, 0.1, id="right")
    built_gap = api.build(gap_model)
    info_gap = inspect_geometry(gap_model, built_gap)
    assert info_gap["coincident_disconnected"] == []
    assert info_gap["unexpected_merges"] == []
    assert all(not b["shared"] for b in info_gap["boundaries"])


def test_boolean_maps_and_selection_ambiguity_rejection() -> None:
    """F05: boolean maps recorded; ambiguous selection fingerprints fail instead of min-tag."""
    model = api.new_model(name="plate-with-hole")
    geo = api.Geometry(model)
    r = geo.rectangle(0.0, 0.0, 0.2, 0.1, id="outer")
    c = geo.circle(0.1, 0.05, 0.02, id="hole")
    geo.cut([r], [c], id="plate")
    built = api.build(model)
    info = inspect_geometry(model, built)
    assert len(info["boolean_maps"]) == 1
    assert info["boolean_maps"][0]["operation"] == "plate"
    assert info["boolean_maps"][0]["kind"] == "cut"

    # Synthetic ambiguity: two curves with identical fingerprints cannot silently pick min tag.
    fp = Fingerprint(1, (0.5, 0.5, 0.0), 1.0, (0.0, 0.5, 0.0, 1.0, 0.5, 0.0))
    built.curves[901] = fp
    built.curves[902] = fp
    sel = Selection("ambig", 1, [901], [fp])
    with pytest.raises(StaleSelectionError, match="ambiguous"):
        resolve(sel, built)


def test_failed_build_recovery_preserves_inspection_and_meshing() -> None:
    """F20/T08: failed build rolls back kernel state so prior build still meshes cleanly."""
    good = api.new_model(name="valid-case")
    api.Geometry(good).rectangle(0.0, 0.0, 0.1, 0.1, id="r")
    good.mesh_settings.global_size = 0.05
    built = api.build(good)
    api.assign_region(good, "all", material="Copper (pure)", thickness=0.01)

    bad = api.new_model(name="valid-case")
    bad.geometry.append(ops.Rectangle("r", 0.0, 0.0, 0.1, 0.1))
    bad.geometry.append(ops.Boolean("bad_cut", "cut", ["r"], ["nonexistent"]))
    with pytest.raises(GeometryError, match="nonexistent"):
        api.build(bad)

    assert inspect_geometry(good, built)["domains"][0]["volume"] == pytest.approx(1e-4, rel=1e-12)
    mesh = api.mesh(good, built)
    assert mesh.n_nodes > 0


def test_topology_is_dimension_independent_for_3d_readiness() -> None:
    """PLAN 3D readiness: Topology and Side accommodate 3D volumes/faces/edges/vertices."""
    v = EntityFacts(1, "Point", (0.0, 0.0, 0.0), 0.0, (0, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0),
                    True, ("box",), ("box",), (10,), ())
    e = EntityFacts(10, "Line", (0.5, 0.0, 0.0), 1.0, (0, 0, 0, 1, 0, 0), (0, 0, 0, 1, 0, 0),
                    True, ("box",), ("box",), (100,), (1,))
    f = EntityFacts(100, "Plane", (0.5, 0.5, 0.0), 1.0, (0, 0, 0, 1, 1, 0), (0, 0, 0, 1, 1, 0),
                    True, ("box",), ("box",), (1000,), (10,),
                    sides=(Side(1000, 1, (0.0, 0.0, -1.0)),))
    d = EntityFacts(1000, "Volume", (0.5, 0.5, 0.5), 1.0, (0, 0, 0, 1, 1, 1), (0, 0, 0, 1, 1, 1),
                    True, ("box",), ("box",), (), (100,))
    topo3d = Topology(domains=(d,), boundaries=(f,), edges=(e,), vertices=(v,), domain_dim=3)
    assert topo3d.entities(0) == (v,)
    assert topo3d.entities(1) == (e,)
    assert topo3d.entities(2) == (f,)
    assert topo3d.entities(3) == (d,)
    assert topo3d.boundaries[0].sides[0].normal == (0.0, 0.0, -1.0)
