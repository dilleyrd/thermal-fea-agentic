"""Headless unit tests for M3 parameters, configurations, and templates (F16-F18, T10)."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import pytest

from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.materials.material import Material
from thermalfea.model.bcs import Convection, HeatFlux, Stream
from thermalfea.model.cases import (
    apply_parameters,
    clone_configuration,
    compare_configurations,
    define_configuration,
    effective_configuration,
    evaluate_parameters,
    instantiate_template,
    load_template,
    materialize_configuration,
    save_template,
)
from thermalfea.model.geometry_ops import Circle, ImportFile, Rectangle, Transform
from thermalfea.model.identity import ensure_ids
from thermalfea.model.model import InitialCondition, Model, Part, RegionAssignment
from thermalfea.model.selections import Fingerprint, Selection
from thermalfea.model.serialize import from_json, to_json
from thermalfea.model.settings import MeshSettings, Refinement


def _sample_cooler_model() -> Model:
    copper = Material("Copper (pure)", 401.0, 8933.0, 385.0)
    fp_surf = Fingerprint(2, (0.01, 0.01, 0.0), 0.0004, (0.0, 0.0, 0.0, 0.02, 0.02, 0.0))
    fp_edge = Fingerprint(1, (0.0, 0.01, 0.0), 0.02, (0.0, 0.0, 0.0, 0.0, 0.02, 0.0))
    part = Part("tube_part", ["tube"], uid="part-tube")
    model = Model(
        name="cooler_param_test",
        geometry=[
            Rectangle("plate", 0.0, 0.0, 0.02, 0.02),
            Circle("bore", 0.01, 0.01, 0.006),
            Transform("rot", "rotate", ["plate"], {"angle": 0.0, "cx": 0.0, "cy": 0.0}),
        ],
        selections={
            "tube": Selection(
                "tube",
                2,
                [1],
                [fp_surf],
                uid="sel-tube",
                recipe={"x": [0.0, "$D_o"], "y": [0.0, 0.05], "tolerance": "$tol"},
                expectations={"area": "$A_tube", "count": 1},
            ),
            "inner_wall": Selection("inner_wall", 1, [2], [fp_edge], uid="sel-wall"),
        },
        materials={"Copper (pure)": copper},
        regions=[
            RegionAssignment(
                "tube",
                "Copper (pure)",
                thickness=0.01,
                uid="reg-tube",
                part_id="part-tube",
            )
        ],
        parts=[part],
        mesh_settings=MeshSettings(
            global_size=0.005,
            curve_sizes={"inner_wall": 0.002},
            refinements=[Refinement("inner_wall", 0.0005, 0.003, 0.0, 0.01)],
        ),
        bcs=[
            HeatFlux("heater", "inner_wall", 1000.0, uid="bc-heater"),
            Convection("ambient", "inner_wall", 25.0, 300.0, uid="bc-ambient"),
        ],
        streams=[
            Stream(
                name="oil",
                fluid="Water",
                mode="through_plane",
                walls=["inner_wall"],
                flow_area=1.0e-4,
                wetted_perimeter=0.03,
                cross_section="circular",
                mass_flow=0.05,
                T_inlet=350.0,
                uid="stream-oil",
            )
        ],
        parameters={
            "D_o": {"unit": "mm", "default": 14.0, "min": 8.0, "max": 30.0},
            "wall_t": {"unit": "mm", "default": 1.0, "min": 0.2, "max": 5.0},
            "D_shell": {"unit": "mm", "default": 20.0, "min": 15.0, "max": 40.0},
            "tol": {"unit": "mm", "default": 0.05, "min": 0.001, "max": 1.0},
            "D_i": {"unit": "mm", "expression": "D_o - 2 * wall_t"},
            "r_i": {"unit": "m", "expression": "D_i / 2"},
            "A_tube": {"unit": "m^2", "expression": "pi * D_i**2 / 4"},
            "P_tube": {"unit": "m", "expression": "π * D_i"},
            "A_ann": {"unit": "m^2", "expression": "pi * (D_shell**2 - D_o**2) / 4"},
            "D_h_ann": {"unit": "m", "expression": "4 * A_ann / (π * (D_shell + D_o))"},
            "T_in": {"unit": "°C", "default": 20.0},
            "dT_rise": {"unit": "Δ°C", "default": 15.0},
            "T_out": {"unit": "K", "expression": "T_in + dT_rise"},
            "q_wall": {"unit": "W/m^2", "default": 2500.0},
            "h_size": {"unit": "mm", "default": 2.0, "min": 0.1, "max": 10.0},
        },
        bindings=[
            {"target": "geometry/bore/radius", "parameter": "r_i"},
            {"target": "streams/oil/flow_area", "parameter": "A_tube"},
            {"target": "streams/oil/wetted_perimeter", "parameter": "P_tube"},
            {"target": "streams/oil/T_inlet", "parameter": "T_out"},
            {"target": "loads/heater/q", "parameter": "q_wall"},
            {"target": "mesh/refinements/inner_wall/size_min", "parameter": "h_size"},
        ],
        requests=[
            {"uid": "req-1", "name": "max_T", "kind": "max_temperature", "selection": "tube"}
        ],
        criteria=[
            {"uid": "crit-1", "name": "peak_limit", "metric": "max_T", "max": 420.0}
        ],
    )
    return model


def test_dimensioned_parameters_pi_and_bindings() -> None:
    model = _sample_cooler_model()
    before = to_json(model)

    si = evaluate_parameters(model)
    assert si["D_o"] == pytest.approx(0.014)
    assert si["D_i"] == pytest.approx(0.012)
    assert si["r_i"] == pytest.approx(0.006)
    assert si["A_tube"] == pytest.approx(math.pi * 0.012**2 / 4.0)
    assert si["P_tube"] == pytest.approx(math.pi * 0.012)
    assert si["A_ann"] == pytest.approx(math.pi * (0.020**2 - 0.014**2) / 4.0)
    assert si["D_h_ann"] == pytest.approx(0.020 - 0.014)
    assert si["T_in"] == pytest.approx(293.15)
    assert si["dT_rise"] == pytest.approx(15.0)
    assert si["T_out"] == pytest.approx(308.15)
    assert to_json(model) == before

    updated = apply_parameters(model, {"D_o": 16.0, "dT_rise": 25.0})
    assert to_json(model) == before

    assert updated.geometry[1].radius == pytest.approx(0.007)
    assert updated.streams[0].flow_area == pytest.approx(math.pi * 0.014**2 / 4.0)
    assert updated.streams[0].wetted_perimeter == pytest.approx(math.pi * 0.014)
    assert updated.streams[0].T_inlet == Constant(293.15 + 25.0)
    assert updated.bcs[0].q == Constant(2500.0)
    assert updated.mesh_settings.refinements[0].size_min == pytest.approx(0.002)
    assert updated.selections["tube"].recipe["x"] == pytest.approx([0.0, 0.016])
    assert updated.selections["tube"].recipe["tolerance"] == pytest.approx(0.00005)
    expected_area = math.pi * 0.014**2 / 4.0
    assert updated.selections["tube"].expectations["area"] == pytest.approx(expected_area)


def test_reversed_length_bound_raises_actionable_error() -> None:
    model = _sample_cooler_model()
    model.parameters["bad_len"] = {"unit": "mm", "default": 10.0, "min": 20.0, "max": 5.0}
    with pytest.raises(ModelError, match="min exceeds max"):
        evaluate_parameters(model)

    recipe_model = _sample_cooler_model()
    recipe_model.selections["tube"].recipe = {"x": ["$D_o", "$wall_t"]}
    with pytest.raises(ModelError, match="lower bound exceeds upper bound"):
        apply_parameters(recipe_model)


def test_temperature_difference_disambiguation() -> None:
    # Bare °C / degC / °F with quantity="temperature_difference" without delta designation fails.
    for bad_unit in ("°C", "degC", "°F", "degF"):
        bad = _sample_cooler_model()
        bad.parameters["dT_bad"] = {
            "unit": bad_unit,
            "quantity": "temperature_difference",
            "default": 10.0,
        }
        with pytest.raises(ModelError, match="delta"):
            evaluate_parameters(bad)

    # Bare °C without quantity is absolute and cannot be added to another absolute temperature
    # or bound to a temperature_difference target.
    bad_add = _sample_cooler_model()
    bad_add.parameters["T_amb"] = {"unit": "°C", "default": 25.0}
    bad_add.parameters["T_sum"] = {"unit": "K", "expression": "T_in + T_amb"}
    with pytest.raises(ModelError, match="cannot add two absolute temperatures"):
        evaluate_parameters(bad_add)

    bad_bind = _sample_cooler_model()
    bad_bind.bindings.append({"target": "solution/max_dT_per_step", "parameter": "T_in"})
    with pytest.raises(ModelError, match="temperature difference"):
        apply_parameters(bad_bind)

    # Explicit delta designations and subtraction of two absolute temperatures work cleanly.
    ok = _sample_cooler_model()
    ok.parameters["T_hot"] = {"unit": "degC", "default": 80.0}
    ok.parameters["dT_f"] = {"unit": "delta_degF", "default": 18.0}
    ok.parameters["dT_c"] = {"unit": "delta_degC", "expression": "T_hot - T_in"}
    ok.parameters["T_shifted"] = {"unit": "°C", "expression": "T_in + dT_f"}
    ok.bindings.append({"target": "solution/max_dT_per_step", "parameter": "dT_c"})
    si = evaluate_parameters(ok)
    assert si["dT_f"] == pytest.approx(10.0)
    assert si["dT_c"] == pytest.approx(60.0)
    assert si["T_shifted"] == pytest.approx(303.15)
    applied = apply_parameters(ok)
    assert applied.solution.max_dT_per_step == pytest.approx(60.0)


def test_dimensionally_invalid_expression_and_binding() -> None:
    bad_expr = _sample_cooler_model()
    bad_expr.parameters["bad"] = {"unit": "m", "expression": "D_i + A_tube"}
    with pytest.raises(ModelError, match="incompatible dimensions"):
        evaluate_parameters(bad_expr)

    bad_bind = _sample_cooler_model()
    bad_bind.bindings = [{"target": "geometry/plate/width", "parameter": "A_tube"}]
    with pytest.raises(ModelError, match="incompatible dimension, expected length"):
        apply_parameters(bad_bind)

    bad_angle = _sample_cooler_model()
    bad_angle.parameters["scale_factor"] = {"unit": "1", "default": 1.5}
    bad_angle.bindings = [{"target": "geometry/rot/params/angle", "parameter": "scale_factor"}]
    with pytest.raises(ModelError, match="incompatible dimension, expected angle"):
        apply_parameters(bad_angle)


def test_parameter_cycle_reports_cycle_path() -> None:
    model = _sample_cooler_model()
    model.parameters["cyc_a"] = {"unit": "m", "expression": "cyc_b + 0.001"}
    model.parameters["cyc_b"] = {"unit": "m", "expression": "cyc_a + 0.001"}
    with pytest.raises(ModelError) as exc_info:
        evaluate_parameters(model)
    msg = str(exc_info.value)
    assert "cycle" in msg
    assert "cyc_a" in msg and "cyc_b" in msg


def test_negative_bore_and_non_positive_geometry_rejected_without_mutation() -> None:
    model = _sample_cooler_model()
    before = to_json(model)

    with pytest.raises(ModelError, match="must be positive"):
        apply_parameters(model, {"D_o": 8.0, "wall_t": 5.0})
    assert to_json(model) == before

    rect_model = _sample_cooler_model()
    rect_model.parameters["zero_w"] = {"unit": "m", "default": 0.0}
    rect_model.bindings = [{"target": "geometry/plate/width", "parameter": "zero_w"}]
    rect_before = to_json(rect_model)
    with pytest.raises(ModelError, match="must be positive"):
        apply_parameters(rect_model)
    assert to_json(rect_model) == rect_before


def test_configurations_inheritance_compare_materialize_and_manifest(tmp_path: Path) -> None:
    ext_cad = tmp_path / "housing.step"
    ext_cad.write_bytes(b"STEP-DATA-BYTES")
    expected_sha = hashlib.sha256(b"STEP-DATA-BYTES").hexdigest()

    model = _sample_cooler_model()
    model.geometry.append(ImportFile("cad", "housing.step", "step"))
    model.initial_condition = InitialCondition("from_results", results_path="missing_init.tfea.h5")
    base_snapshot = to_json(model)

    parent = define_configuration(
        model,
        "high_bore",
        parameters={"D_o": 18.0},
        materials={"reg-tube": "Aluminum, Pure"},
        active={"bc-ambient": False},
        mesh_settings={"global_size": 0.003, "order": 2},
        solution={"kind": "transient", "end_time": 12.0, "theta": 0.5},
        requests=[{"name": "max_T", "kind": "max_temperature", "selection": "inner_wall"}],
        criteria=[{"name": "outlet_cap", "metric": "outlet_T", "max": 330.0}],
        description="Larger bore in aluminum",
    )
    assert parent["name"] == "high_bore"
    assert parent["uid"]

    child = define_configuration(
        model,
        "high_bore_hot",
        base="high_bore",
        parameters={"dT_rise": 30.0},
        active={"heater": True},
        mesh_settings={"smoothing_passes": 5},
    )
    assert child["base"] == "high_bore"

    cloned = clone_configuration(model, "high_bore_hot", "high_bore_clone")
    assert cloned["uid"] != child["uid"]
    assert cloned["parameters"] == child["parameters"]

    eff = effective_configuration(model, "high_bore_hot")
    assert eff["inheritance"] == ["high_bore", "high_bore_hot"]
    assert eff["parameters_si"]["D_o"] == pytest.approx(0.018)
    assert eff["parameters_si"]["D_i"] == pytest.approx(0.016)
    assert eff["parameters_si"]["dT_rise"] == pytest.approx(30.0)
    assert eff["materials"]["tube"] == "Aluminum, Pure"
    assert eff["active"]["ambient"] is False
    assert eff["active"]["heater"] is True
    assert eff["mesh_settings"]["order"] == 2
    assert eff["mesh_settings"]["smoothing_passes"] == 5
    assert eff["solution"]["kind"] == "transient"
    assert eff["solution"]["end_time"] == pytest.approx(12.0)

    diff = compare_configurations(model, None, "high_bore_hot")
    assert diff["left"] is None
    assert diff["right"] == "high_bore_hot"
    assert "D_o" in diff["differences"]["parameters_si"]
    assert diff["differences"]["materials"]["tube"] == {
        "left": "Copper (pure)",
        "right": "Aluminum, Pure",
    }
    assert diff["differences"]["active"]["ambient"] == {"left": True, "right": False}
    assert diff["differences"]["mesh_settings"]["order"] == {"left": 1, "right": 2}
    assert diff["differences"]["solution"]["kind"] == {"left": "steady", "right": "transient"}
    assert "max_T" in diff["differences"]["requests"]
    assert "outlet_cap" in diff["differences"]["criteria"]
    assert compare_configurations(model, "high_bore_hot", "high_bore_clone")["differences"] == {}

    mat_model, manifest = materialize_configuration(
        model, "high_bore_hot", overrides={"q_wall": 5000.0}, base_dir=tmp_path
    )
    # Input model's own geometry/regions/bcs remain untouched.
    assert model.geometry[1].radius == pytest.approx(0.006)
    assert model.regions[0].material == "Copper (pure)"
    assert model.bcs[1].active is True

    # Base identities are preserved in materialized copy.
    assert mat_model.parts[0].uid == model.parts[0].uid
    assert mat_model.selections["tube"].uid == model.selections["tube"].uid
    assert mat_model.regions[0].uid == model.regions[0].uid
    assert mat_model.bcs[0].uid == model.bcs[0].uid
    assert mat_model.streams[0].uid == model.streams[0].uid
    assert mat_model.requests[0]["uid"] == model.requests[0]["uid"]

    # Materialized values & library solid resolution.
    assert "Aluminum, Pure" in mat_model.materials
    assert mat_model.regions[0].material == "Aluminum, Pure"
    assert mat_model.bcs[1].active is False
    assert mat_model.bcs[0].q == Constant(5000.0)
    assert mat_model.geometry[1].radius == pytest.approx(0.008)
    assert mat_model.mesh_settings.global_size == pytest.approx(0.003)
    assert mat_model.mesh_settings.order == 2
    assert mat_model.solution.kind == "transient"
    assert len(mat_model.criteria) == 2

    # External dependencies manifest.
    assert manifest["configuration"] == "high_bore_hot"
    assert manifest["inheritance"] == ["high_bore", "high_bore_hot"]
    assert manifest["overrides"] == {"q_wall": 5000.0}
    deps = {d["kind"]: d for d in manifest["external_dependencies"]}
    assert deps["import_file"]["exists"] is True
    assert deps["import_file"]["sha256"] == expected_sha
    assert deps["initial_condition"]["exists"] is False
    assert deps["initial_condition"]["sha256"] is None

    # Original base model data (excluding configurations added above) is unchanged.
    check_base = to_json(model)
    check_base["configurations"] = base_snapshot["configurations"]
    assert check_base == base_snapshot


def test_configuration_cycles_and_invalid_overrides_preserve_siblings() -> None:
    model = _sample_cooler_model()
    define_configuration(model, "nominal", parameters={"D_o": 14.0}, description="Nominal baseline")
    snapshot = to_json(model)

    # Various invalid define_configuration calls must leave model and 'nominal' untouched.
    bad_refinement = {
        "selection": "inner_wall",
        "size_min": 0.01,
        "size_max": 0.001,
        "dist_min": 0.0,
        "dist_max": 0.01,
    }
    bad_calls = [
        {"parameters": {"D_o": 8.0, "wall_t": 5.0}},  # negative bore
        {"parameters": {"unknown_param": 1.0}},
        {"parameters": {"D_i": 10.0}},  # derived parameter override
        {"base": "nonexistent_parent"},
        {"materials": {"tube": "Unobtainium"}},
        {"active": {"no_such_bc": False}},
        {"mesh_settings": {"global_size": -0.01}},
        {"mesh_settings": {"refinements": [bad_refinement]}},
        {"solution": {"theta": 1.5}},
    ]
    for kwargs in bad_calls:
        with pytest.raises(ModelError):
            define_configuration(model, "broken", **kwargs)
        assert to_json(model) == snapshot

    # Inheritance cycle detection (via define_configuration self-cycle or multi-node cycle).
    with pytest.raises(ModelError, match="cycle"):
        define_configuration(model, "nominal", base="nominal")
    assert to_json(model) == snapshot

    define_configuration(model, "cfg_a", parameters={"D_o": 15.0})
    define_configuration(model, "cfg_b", base="cfg_a")
    snap2 = to_json(model)
    with pytest.raises(ModelError) as exc_info:
        define_configuration(model, "cfg_a", base="cfg_b")
    assert "cfg_a" in str(exc_info.value) and "cfg_b" in str(exc_info.value)
    assert to_json(model) == snap2


def test_configuration_round_trips_through_save_and_load(tmp_path: Path) -> None:
    model = _sample_cooler_model()
    define_configuration(
        model,
        "alt_flow",
        parameters={"D_o": 16.0, "dT_rise": 22.0},
        materials={"tube": "Aluminum, Pure"},
        active={"ambient": False},
        mesh_settings={"global_size": 0.0025},
        solution={"kind": "transient", "end_time": 5.0},
        description="Alternative round-trip case",
    )

    path = tmp_path / "cooler_cases.tfea"
    ensure_ids(model)
    path.write_text(json.dumps(to_json(model), sort_keys=True, indent=2), encoding="utf-8")
    reloaded = from_json(json.loads(path.read_text(encoding="utf-8")))

    assert reloaded.configurations == model.configurations
    assert effective_configuration(reloaded, "alt_flow") == effective_configuration(
        model, "alt_flow"
    )
    assert compare_configurations(reloaded, None, "alt_flow") == compare_configurations(
        model, None, "alt_flow"
    )
    mat_orig, _ = materialize_configuration(model, "alt_flow")
    mat_loaded, _ = materialize_configuration(reloaded, "alt_flow")
    assert to_json(mat_loaded) == to_json(mat_orig)


def test_templates_save_load_validation_instantiation_and_isolation(tmp_path: Path) -> None:
    model = _sample_cooler_model()
    # Make D_o a required input without a default.
    model.parameters["D_o"] = {"unit": "mm", "min": 8.0, "max": 30.0}
    define_configuration(
        model,
        "aluminum_alt",
        materials={"tube": "Aluminum, Pure"},
        parameters={"dT_rise": 20.0},
    )

    tpl_path = tmp_path / "cooler.tfea_template.json"
    saved = save_template(
        model,
        tpl_path,
        name="oil_cooler_template",
        version="1.0.0",
        required_inputs=["D_o"],
        constraints={"note": "D_o > 2 * wall_t"},
        vocabulary={"tube": "Solid tube domain"},
        description="Parametric cooler template",
    )
    assert saved["template_format"] == 1
    assert saved["required_inputs"] == ["D_o"]

    loaded_tpl = load_template(tpl_path)
    assert loaded_tpl["name"] == "oil_cooler_template"
    assert loaded_tpl["version"] == "1.0.0"

    # Reject future template format.
    future_path = tmp_path / "future.tfea_template.json"
    future_data = dict(loaded_tpl, template_format=99)
    future_path.write_text(json.dumps(future_data), encoding="utf-8")
    with pytest.raises(ModelError, match="unsupported template_format"):
        load_template(future_path)

    # Reject missing required input with actionable error naming the parameter.
    with pytest.raises(ModelError, match="D_o"):
        instantiate_template(tpl_path)

    # Instantiate with required input and configuration.
    instance = instantiate_template(
        tpl_path,
        inputs={"D_o": 16.0},
        name="cooler_run_1",
        configuration="aluminum_alt",
    )
    assert instance.name == "cooler_run_1"
    assert instance.template == {
        "name": "oil_cooler_template",
        "version": "1.0.0",
        "format": 1,
        "source": str(tpl_path),
    }
    assert instance.geometry[1].radius == pytest.approx(0.007)
    assert instance.regions[0].material == "Aluminum, Pure"
    assert instance.streams[0].T_inlet == Constant(293.15 + 20.0)

    # Verify fresh IDs (no collision with source model / template IDs).
    assert instance.parts[0].uid != model.parts[0].uid
    assert instance.selections["tube"].uid != model.selections["tube"].uid
    assert instance.regions[0].uid != model.regions[0].uid
    assert instance.bcs[0].uid != model.bcs[0].uid
    assert instance.streams[0].uid != model.streams[0].uid
    assert instance.requests[0]["uid"] != model.requests[0]["uid"]

    # Modifying the template file afterwards does not alter the existing instance.
    instance_before = to_json(instance)
    model.parameters["D_o"] = {"unit": "mm", "default": 24.0, "min": 8.0, "max": 30.0}
    save_template(model, tpl_path, name="oil_cooler_template", version="2.0.0")
    assert to_json(instance) == instance_before
    assert instance.template["version"] == "1.0.0"
    assert instance.geometry[1].radius == pytest.approx(0.007)
