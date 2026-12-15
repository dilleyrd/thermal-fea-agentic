"""M4 verification: typed attributes, selection recipes, expectations, T03 and T04."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.model import bcs
from thermalfea.model.recipes import preview_selection, resolve_case, set_attribute
from thermalfea.model.validate import validate


def test_t03_split_edge_total_power_and_fixed_flux_with_thickness_change(tmp_path: Path) -> None:
    """T03: 0.2 x 0.1 x 0.01 m rectangle, split 0.2 m edge, 50 W total vs 25,000 W/m^2 flux."""
    # Construct two equal 0.1 x 0.1 rectangles sharing x = 0.1 so the top 0.2 m edge is split!
    model = api.new_model(name="t03-plate")
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, 0.1, 0.1, id="left_half")
    geo.rectangle(0.1, 0.0, 0.1, 0.1, id="right_half")
    model.mesh_settings.global_size = 0.025
    built = api.build(model)

    part = api.create_part(model, "Plate", ["all"])
    api.assign_region(model, "all", material="Copper (pure)", thickness=0.01)

    # Declarative recipes for top (split 0.2 m edge) and bottom (opposite temperature reference).
    api.define_selection_recipe(
        model,
        "top",
        1,
        {"owner": part.uid, "status": "exterior", "y": [0.1, 0.1]},
        expectations={
            "nonempty": True,
            "owners": [part.uid],
            "count": 2,
            "connected": True,
            "span": {"axis": "x", "range": [0.0, 0.2]},
            "area": 0.002,
            "rel_tol": 1e-8,
        },
    )
    api.define_selection_recipe(
        model,
        "bottom",
        1,
        {"owner": part.uid, "status": "exterior", "y": [0.0, 0.0]},
        expectations={"nonempty": True, "span": {"axis": "x", "range": [0.0, 0.2]}},
    )
    model.bcs += [
        bcs.HeatFlow("heater", "top", P=Constant(50.0)),
        bcs.FixedTemperature("sink", "bottom", T=Constant(300.0)),
    ]

    mesh = api.mesh(model, built)
    res_map = resolve_case(model, built, mesh)
    assert res_map.ok
    assert res_map.selections["all"]["physical_volume"]["value"] == pytest.approx(0.0002, rel=1e-12)
    assert res_map.selections["all"]["mesh"]["measure"] == pytest.approx(0.0002, rel=1e-10)
    assert res_map.selections["top"]["member_count"] == 2
    assert res_map.selections["top"]["physical_area"]["value"] == pytest.approx(0.002, rel=1e-12)
    assert res_map.selections["top"]["mesh"]["measure"] == pytest.approx(0.002, rel=1e-10)

    # Solve with 50 W total power -> effective flux = 50 / 0.002 = 25,000 W/m^2, integrated = 50 W.
    out1 = api.solve(model, mesh, built=built, path=tmp_path / "t03_50w.tfea.h5")
    q_top = float(out1.heat_flow("heater")[-1])
    q_bot = float(out1.heat_flow("sink")[-1])
    assert q_top == pytest.approx(50.0, rel=1e-8)
    assert q_bot == pytest.approx(-50.0, rel=1e-8)
    assert q_top / res_map.selections["top"]["mesh"]["measure"] == pytest.approx(25000.0, rel=1e-8)

    # Double thickness to 0.02 m -> area = 0.004 m^2, 50 W total -> 12,500 W/m^2, still 50 W!
    model.regions[0].thickness = 0.02
    model.selections["top"].expectations["area"] = 0.004
    res_map2 = resolve_case(model, built, mesh)
    assert res_map2.ok
    assert res_map2.selections["top"]["physical_area"]["value"] == pytest.approx(0.004, rel=1e-12)
    out2 = api.solve(model, mesh, built=built, path=tmp_path / "t03_50w_2t.tfea.h5")
    q_top2 = float(out2.heat_flow("heater")[-1])
    assert q_top2 == pytest.approx(50.0, rel=1e-8)
    eff_flux2 = q_top2 / res_map2.selections["top"]["mesh"]["measure"]
    assert eff_flux2 == pytest.approx(12500.0, rel=1e-8)

    # Prescribed 25,000 W/m^2 fixed flux at double thickness (0.004 m^2) -> 100 W total!
    model.bcs[0] = bcs.HeatFlux("heater", "top", q=Constant(25000.0))
    out3 = api.solve(model, mesh, built=built, path=tmp_path / "t03_flux_2t.tfea.h5")
    assert float(out3.heat_flow("heater")[-1]) == pytest.approx(100.0, rel=1e-8)
    assert float(out3.heat_flow("sink")[-1]) == pytest.approx(-100.0, rel=1e-8)


def _cooler_recipe_model(*, split_axial: bool = True, reverse_order: bool = False):
    """Axisymmetric cooler tube with declarative recipes, expectations and counterflow streams."""
    od = 0.0127
    wall = 0.0012446
    r_out = od / 2.0
    r_in = r_out - wall
    length = 2.0

    model = api.new_model(name="cooler-t04", analysis="axisymmetric")
    geo = api.Geometry(model)
    if split_axial:
        if reverse_order:
            geo.rectangle(r_in, length / 2.0, wall, length / 2.0, id="tube_top")
            geo.rectangle(r_in, 0.0, wall, length / 2.0, id="tube_bot")
        else:
            geo.rectangle(r_in, 0.0, wall, length / 2.0, id="tube_bot")
            geo.rectangle(r_in, length / 2.0, wall, length / 2.0, id="tube_top")
    else:
        geo.rectangle(r_in, 0.0, wall, length, id="tube_whole")

    built = api.build(model)
    tube = api.create_part(model, "Tube", ["all"])
    api.assign_region(model, "all", material="Copper (pure)")
    set_attribute(model, "component", "tube", owner=tube.uid, kind="text", source="analyst")

    api.define_selection_recipe(
        model,
        "inner_wall",
        1,
        {"owner": tube.uid, "status": "exterior", "radius": [r_in, r_in], "tolerance": 1e-6},
        expectations={
            "nonempty": True,
            "owners": [tube.uid],
            "connected": True,
            "span": {"axis": "z", "range": [0.0, length]},
            "area": math.pi * (2 * r_in) * length,
            "rel_tol": 1e-6,
        },
    )
    api.define_selection_recipe(
        model,
        "outer_wall",
        1,
        {"owner": tube.uid, "status": "exterior", "radius": [r_out, r_out], "tolerance": 1e-6},
        expectations={
            "nonempty": True,
            "owners": [tube.uid],
            "connected": True,
            "span": {"axis": "z", "range": [0.0, length]},
            "area": math.pi * od * length,
            "rel_tol": 1e-6,
        },
    )
    model.streams += [
        bcs.Stream(
            name="oil",
            fluid="Engine oil",
            mode="in_plane",
            cross_section="circular",
            walls=["inner_wall"],
            path=[(r_in, 0.0), (r_in, length)],
            flow_area=math.pi * r_in**2,
            wetted_perimeter=math.tau * r_in,
            T_inlet=Constant(350.0),
            mass_flow=Constant(0.002),
            h_override=Constant(200.0),
        ),
        bcs.Stream(
            name="water",
            fluid="Water",
            mode="in_plane",
            cross_section="annulus_inner",
            diameter_ratio=od / 0.020,
            walls=["outer_wall"],
            path=[(r_out, length), (r_out, 0.0)],
            flow_area=math.pi * (0.01**2 - r_out**2),
            wetted_perimeter=math.tau * (0.01 + r_out),
            T_inlet=Constant(290.0),
            mass_flow=Constant(0.003),
            h_override=Constant(1000.0),
        ),
    ]
    return model, built, tube


def test_t04_split_cooler_reordered_tags_and_stream_direction() -> None:
    """T04 positive: split & reordered cooler resolves both walls, full span & counterflow."""
    model, built, tube = _cooler_recipe_model(split_axial=True, reverse_order=True)
    res = resolve_case(model, built)
    assert res.ok
    assert res.selections["outer_wall"]["member_count"] == 2
    assert res.selections["inner_wall"]["member_count"] == 2
    assert res.selections["outer_wall"]["owners"] == [tube.uid]
    assert all(c["passed"] for c in res.selections["outer_wall"]["checks"])
    # Oil goes y: 0 -> 2, water goes y: 2 -> 0 (opposite ordered curve tags!).
    assert res.streams["oil"]["state"] == "ok"
    assert res.streams["water"]["state"] == "ok"
    oil_tags = res.streams["oil"]["ordered_tags"]
    water_tags = res.streams["water"]["ordered_tags"]
    assert len(oil_tags) == 2 and len(water_tags) == 2
    assert built.curves[oil_tags[0]].center[1] < built.curves[oil_tags[1]].center[1]
    assert built.curves[water_tags[0]].center[1] > built.curves[water_tags[1]].center[1]


def test_t04_negative_cases_block_and_repair_persists(tmp_path: Path) -> None:
    """T04 negatives: conflict, missing, empty, cycle, extra end face, repair & reload."""
    # 1. Extra end face caught by span expectation (and full-extent radius test excludes it!).
    model, built, tube = _cooler_recipe_model(split_axial=True)
    # Deliberately loosen radius range so an end face at y=0 (spanning r_in..r_out) matches!
    r_in = 0.0127 / 2.0 - 0.0012446
    r_out = 0.0127 / 2.0
    model.selections["outer_wall"].recipe = {
        "union": [
            {"owner": tube.uid, "status": "exterior", "radius": [r_out, r_out], "tolerance": 1e-6},
            {"owner": tube.uid, "status": "exterior", "y": [0.0, 0.0], "tolerance": 1e-6},
        ]
    }
    issues = validate(model, built)
    assert any(i.code == "expectation-span" for i in issues)

    # 2. Repair by adding an explicit named exclusion -> survives save & headless reload!
    api.define_selection_recipe(
        model,
        "bottom_end",
        1,
        {"owner": tube.uid, "status": "exterior", "y": [0.0, 0.0], "tolerance": 1e-6},
    )
    model.selections["outer_wall"].recipe = {
        "owner": tube.uid,
        "status": "exterior",
        "radius": [r_in, r_out],
        "tolerance": 1e-6,
        "exclude": [
            "bottom_end",
            "inner_wall",
            {"owner": tube.uid, "status": "exterior", "y": [2.0, 2.0], "tolerance": 1e-6},
        ],
    }
    repaired = preview_selection(model, built, "outer_wall")
    assert repaired["state"] == "resolved"
    assert repaired["member_count"] == 2
    saved = tmp_path / "repaired_cooler.tfea"
    api.save(model, saved)
    reloaded = api.load(saved)
    rebuilt = api.build(reloaded)
    assert resolve_case(reloaded, rebuilt).ok

    # 3. Empty active recipe blocks with empty-selection.
    model_empty, built_empty, _ = _cooler_recipe_model(split_axial=False)
    model_empty.selections["outer_wall"].recipe = {"radius": [99.0, 100.0]}
    issues_empty = validate(model_empty, built_empty)
    assert any(i.code == "empty-selection" and i.name == "outer_wall" for i in issues_empty)

    # 4. Cyclic rule (including self-assigned attribute cycle!) raises with full cycle path.
    model_cyc, built_cyc, _ = _cooler_recipe_model(split_axial=False)
    set_attribute(model_cyc, "self_tag", "water", selection="outer_wall")
    model_cyc.selections["outer_wall"].recipe = {"attribute": {"self_tag": "water"}}
    with pytest.raises(ModelError, match="cyclic selection/attribute dependency"):
        resolve_case(model_cyc, built_cyc)
    assert any(i.code == "selection-cycle" for i in validate(model_cyc, built_cyc))

    # 5. Contradictory attributes on the same entity block with attribute-conflict.
    model_conf, built_conf, _ = _cooler_recipe_model(split_axial=False)
    model_conf.attributes.append({
        "name": "service", "selection": "outer_wall", "value": "water", "kind": "text",
    })
    model_conf.attributes.append({
        "name": "service", "selection": "outer_wall", "value": "oil", "kind": "text",
    })
    api.define_selection_recipe(
        model_conf, "cooled", 1, {"attribute": {"service": "water"}},
    )
    res_conf = resolve_case(model_conf, built_conf)
    assert not res_conf.ok
    assert any(i["code"] == "attribute-conflict" for i in res_conf.issues)
    assert res_conf.selections["cooled"]["state"] == "blocked"


def test_zero_area_axis_total_load_is_rejected() -> None:
    """F04: nonzero total heat flow over a zero-area axisymmetric axis is rejected."""
    model = api.new_model(name="axis-load", analysis="axisymmetric")
    api.Geometry(model).rectangle(0.0, 0.0, 0.05, 0.1, id="rod")
    built = api.build(model)
    api.assign_region(model, "all", material="Copper (pure)")
    api.define_selection_recipe(model, "axis", 1, {"radius": [0.0, 0.0], "tolerance": 1e-9})
    api.define_selection_recipe(model, "outer", 1, {"radius": [0.05, 0.05], "tolerance": 1e-9})
    model.bcs += [
        bcs.HeatFlow("bad_axis_load", "axis", P=Constant(10.0)),
        bcs.FixedTemperature("sink", "outer", T=Constant(300.0)),
    ]
    issues = validate(model, built)
    assert any(i.code == "zero-area-total-load" for i in issues)
