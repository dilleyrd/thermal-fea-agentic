"""Headless unit tests for M6 measurements and executable criteria (F22, F26, T09, T12)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import h5py
import numpy as np
import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.materials.material import Material
from thermalfea.model import bcs
from thermalfea.model.model import InitialCondition, Model
from thermalfea.model.settings import SolutionSettings
from thermalfea.post.measurements import evaluate_criteria, measure, record_verdict
from thermalfea.post.results import Results

# ------------------------------------------------------------------ helpers


def _set_meta_attrs(path: Path, **attrs: str) -> None:
    """Attach optional M6 metadata attributes directly to an HDF5 /meta group."""
    with h5py.File(path, "r+") as handle:
        meta = handle["meta"].attrs
        for key, value in attrs.items():
            meta[key] = value


def _build_transient_bar(tmp_path: Path) -> tuple[Model, Results, Path]:
    """Solve a 2D planar rectangle with transient heating and two stored positive times."""
    model = api.new_model("planar", name="transient-bar")
    api.Geometry(model).rectangle(0.0, 0.0, 0.1, 0.05)
    model.mesh_settings.global_size = 0.025
    built = api.build(model)
    api.select_curves(model, built, "left", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "right", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    api.select_curves(model, built, "top", where=lambda c: abs(c.center[1] - 0.05) < 1e-9)
    api.select_curves(model, built, "bottom", where=lambda c: abs(c.center[1]) < 1e-9)
    api.assign_region(model, "all", material="Copper (pure)", thickness=0.02)
    model.initial_condition = InitialCondition("uniform", value=Constant(300.0))
    model.bcs += [
        bcs.FixedTemperature("hot_end", "left", T=400.0),
        bcs.Convection("cool_end", "right", h=250.0, T_inf=300.0),
    ]
    model.solution = SolutionSettings(
        kind="transient",
        theta=1.0,
        initial_dt=5.0,
        end_time=40.0,
        auto_timestep=False,
        output="times",
        output_times=[10.0, 40.0],
    )
    mesh = api.mesh(model, built)
    path = tmp_path / "transient.tfea.h5"
    api.solve(model, mesh, built=built, path=path)
    _set_meta_attrs(path, run_id="run-trans-01", case_id="case-trans", status="complete")
    return model, Results(path), path


def _build_cooler_run(tmp_path: Path) -> tuple[Model, Results, Path]:
    """Solve a compact counterflow concentric-tube oil cooler run."""
    d_o = 0.500 * 0.0254
    wall = 0.049 * 0.0254
    d_i = d_o - 2.0 * wall
    d_s = 0.020
    length = 1.0

    model = api.new_model("axisymmetric", name="mini-oil-cooler")
    api.Geometry(model).rectangle(d_i / 2.0, 0.0, wall, length)
    model.mesh_settings.global_size = 0.05
    built = api.build(model)
    api.select_curves(
        model,
        built,
        "oil_wall",
        where=lambda c: abs(c.bbox[0] - d_i / 2.0) < 1e-6 and abs(c.bbox[3] - d_i / 2.0) < 1e-6,
    )
    api.select_curves(
        model,
        built,
        "water_wall",
        where=lambda c: abs(c.bbox[0] - d_o / 2.0) < 1e-6 and abs(c.bbox[3] - d_o / 2.0) < 1e-6,
    )
    api.assign_region(model, "all", material="Copper (pure)")
    model.streams += [
        bcs.Stream(
            name="Oil",
            fluid="Engine Oil (Unused)",
            mode="in_plane",
            walls=["oil_wall"],
            flow_area=math.pi * d_i**2 / 4.0,
            wetted_perimeter=math.pi * d_i,
            cross_section="circular",
            mass_flow=0.002,
            T_inlet=350.0,
            path=[(d_i / 2.0, 0.0), (d_i / 2.0, length)],
            h_override=120.0,
        ),
        bcs.Stream(
            name="Water",
            fluid="Water",
            mode="in_plane",
            walls=["water_wall"],
            flow_area=math.pi * (d_s**2 - d_o**2) / 4.0,
            wetted_perimeter=math.pi * (d_s + d_o),
            cross_section="annulus_inner",
            diameter_ratio=d_o / d_s,
            mass_flow=0.003,
            T_inlet=290.0,
            path=[(d_o / 2.0, length), (d_o / 2.0, 0.0)],
            h_override=600.0,
        ),
    ]
    mesh = api.mesh(model, built)
    path = tmp_path / "cooler.tfea.h5"
    api.solve(model, mesh, built=built, path=path)
    _set_meta_attrs(path, run_id="run-cooler-01", case_id="case-cooler", status="complete")
    return model, Results(path), path


def _build_two_slab_contact(
    tmp_path: Path,
    *,
    t_left: float = 400.0,
    t_right: float = 300.0,
    slab_length: float = 0.01,
    height: float = 0.1,
    thickness: float = 0.1,
    h_c: float = 1000.0,
    k: float = 10.0,
    name: str = "contact.tfea.h5",
) -> tuple[Model, Results, Path, str, str]:
    """Solve the §8 two-slab contact benchmark (10 mm slabs, area 0.01 m^2)."""
    model = api.new_model("planar", name="two-slab-benchmark")
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, slab_length, height, id="slab_a")
    geo.rectangle(slab_length, 0.0, slab_length, height, id="slab_b")
    model.mesh_settings.global_size = slab_length / 2.0
    built = api.build(model)
    api.select_surfaces(model, built, "left", where=lambda s: s.center[0] < slab_length)
    api.select_surfaces(model, built, "right", where=lambda s: s.center[0] > slab_length)
    api.select_curves(model, built, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(
        model, built, "east", where=lambda c: abs(c.center[0] - 2 * slab_length) < 1e-9
    )
    api.select_curves(model, built, "mid", where=lambda c: abs(c.center[0] - slab_length) < 1e-9)
    mat = Material("TestConductive", k, 8000.0, 400.0)
    model.materials["TestConductive"] = mat
    api.assign_region(model, "left", material="TestConductive", thickness=thickness)
    api.assign_region(model, "right", material="TestConductive", thickness=thickness)
    part_a = api.create_part(model, "SlabA", ["left"])
    part_b = api.create_part(model, "SlabB", ["right"])
    model.bcs += [
        bcs.FixedTemperature("hot_bc", "west", T=t_left),
        bcs.FixedTemperature("cold_bc", "east", T=t_right),
    ]
    model.contacts.append(
        bcs.Contact("joint", "mid", Constant(h_c), sides=[part_a.uid, part_b.uid])
    )
    api.ensure_ids(model)
    mesh = api.mesh(model, built)
    path = tmp_path / name
    api.solve(model, mesh, built=built, path=path)
    assoc = {"contacts": {"joint": {"sides": [part_a.uid, part_b.uid], "sign": 1}}}
    _set_meta_attrs(
        path,
        run_id=f"run-{name}",
        case_id="case-slab",
        status="complete",
        associations=json.dumps(assoc),
    )
    return model, Results(path), path, part_a.uid, part_b.uid


# ------------------------------------------------------------------ 1. Transient / T09


def test_transient_measurements_two_times_units_and_refusals(tmp_path: Path) -> None:
    """T09/F22: extract extrema with locations and wall mean at two stored times."""
    _, results, path = _build_transient_bar(tmp_path)
    assert [t for t in results.times if t > 0.0] == pytest.approx([10.0, 40.0])

    # Extract at both distinct stored positive times
    min_early = measure(
        results, {"quantity": "min_temperature", "selection": "right", "time": 10.0}
    )
    min_late = measure(
        results, {"quantity": "min_temperature", "selection": "right", "time": 40.0}
    )
    assert min_early["time"] == pytest.approx(10.0)
    assert min_late["time"] == pytest.approx(40.0)
    assert min_late["value_si"] > min_early["value_si"] > 300.0
    assert min_late["location"]["unit"] == "m"
    node_late = min_late["location"]["node"]
    np.testing.assert_allclose(
        min_late["location"]["coordinates_si"], results.mesh.nodes[node_late], atol=1e-12
    )
    assert results.temperature(min_late["step"])[node_late] == pytest.approx(min_late["value_si"])

    max_early = measure(
        results, {"quantity": "max_temperature", "selection": "top", "time": 10.0, "unit": "degC"}
    )
    assert max_early["unit"] == "degC"
    assert max_early["si_unit"] == "K"
    assert max_early["value_si"] == pytest.approx(400.0)
    assert max_early["value"] == pytest.approx(400.0 - 273.15)
    assert max_early["location"]["coordinates_si"][0] == pytest.approx(0.0, abs=1e-9)

    # Physical area-weighted wall mean supports both method names
    mean_phys = measure(
        results,
        {
            "quantity": "mean_temperature",
            "selection": "top",
            "time": 40.0,
            "method": "physical_area_weighted",
        },
    )
    mean_alias = measure(
        results,
        {
            "quantity": "mean_temperature",
            "selection": "top",
            "step": -1,
            "method": "area_weighted",
        },
    )
    mean_early = measure(
        results,
        {
            "quantity": "mean_temperature",
            "selection": "top",
            "time": 10.0,
            "method": "physical_area_weighted",
        },
    )
    assert mean_phys["basis"] == "fe_mesh_facets"
    assert mean_phys["method"] == "physical_area_weighted"
    assert mean_alias["method"] == "area_weighted"
    assert mean_phys["area_si"] == pytest.approx(0.1 * 0.02, rel=1e-12)
    assert mean_phys["value_si"] == pytest.approx(mean_alias["value_si"], rel=1e-13)
    assert 300.0 < mean_early["value_si"] < mean_phys["value_si"] < 400.0

    # Refusal checks: missing step/time, ambiguous step+time, subset on whole-load BC
    with pytest.raises(ModelError, match="out of range"):
        measure(results, {"quantity": "max_temperature", "step": 99})
    with pytest.raises(ModelError, match="does not identify a unique stored step"):
        measure(results, {"quantity": "max_temperature", "time": 25.0})
    with pytest.raises(ModelError, match="either a stored step or a time"):
        measure(results, {"quantity": "max_temperature", "step": 1, "time": 10.0})
    with pytest.raises(ModelError, match="subset heat integration is unavailable"):
        measure(results, {"quantity": "boundary_heat", "source": "hot_end", "selection": "top"})
    with pytest.raises(ModelError, match="unsupported"):
        measure(
            results,
            {"quantity": "mean_temperature", "selection": "top", "method": "nodal"},
        )

    # Partial / non-converged step handling: converged step works; unconverged fails
    with h5py.File(path, "r+") as handle:
        handle["steps/converged"][1] = False
        handle["meta"].attrs["status"] = "partial"
    partial_results = Results(path)

    with pytest.raises(ModelError, match="did not converge"):
        measure(partial_results, {"quantity": "max_temperature", "step": 1})

    converged_step = measure(partial_results, {"quantity": "max_temperature", "step": 2})
    assert converged_step["status"] == "available"
    assert converged_step["run_status"] == "partial"

    # In criteria on a partial run, numeric pass becomes indeterminate; failure stays failed
    reqs = [
        {
            "uid": "r-max",
            "name": "max_top",
            "quantity": "max_temperature",
            "selection": "top",
            "step": 2,
        }
    ]
    partial_eval = evaluate_criteria(
        partial_results,
        reqs,
        [
            {"uid": "c-pass", "request": "r-max", "operator": "<=", "limit": 450.0},
            {"uid": "c-fail", "request": "r-max", "operator": "<=", "limit": 350.0},
        ],
    )
    assert partial_eval["status"] == "failed"
    by_uid = {item["uid"]: item for item in partial_eval["required"]}
    assert by_uid["c-pass"]["status"] == "indeterminate"
    assert "partial" in by_uid["c-pass"]["reason"]
    assert by_uid["c-fail"]["status"] == "failed"


# ------------------------------------------------------------------ 2. Cooler & T12


def test_cooler_criteria_margins_boundaries_rounding_and_visibility(tmp_path: Path) -> None:
    """F26/T12: outlet T & duty, margins, equality, rounding, missing & optional."""
    _, results, _ = _build_cooler_run(tmp_path)

    oil_out = measure(results, {"quantity": "outlet_temperature", "source": "Oil"})
    oil_duty = measure(results, {"quantity": "duty", "source": "Oil"})
    water_duty = measure(results, {"quantity": "duty", "source": "Water"})
    imbalance = measure(results, {"quantity": "energy_balance", "source": "relative_imbalance"})

    assert oil_out["unit_quantity"] == "temperature"
    assert oil_out["value_si"] < 350.0
    # Oil cools down (negative heat picked up from walls); water heats up (positive)
    assert oil_duty["value_si"] < 0.0
    assert water_duty["value_si"] > 0.0
    assert abs(imbalance["value_si"]) < 1e-8

    requests = [
        {
            "uid": "req-tout",
            "name": "oil_outlet",
            "quantity": "outlet_temperature",
            "source": "Oil",
            "unit": "degC",
        },
        {
            "uid": "req-duty",
            "name": "water_duty",
            "quantity": "duty",
            "source": "Water",
            "unit": "W",
        },
        {
            "uid": "req-missing",
            "name": "ghost_stream",
            "quantity": "duty",
            "source": "NoSuchStream",
        },
    ]

    t_out_si = oil_out["value_si"]
    t_out_c = oil_out["value_si"] - 273.15
    q_water_si = water_duty["value_si"]

    # Simultaneous outlet temperature (pass) and minimum duty (fail)
    ev = evaluate_criteria(
        results,
        requests,
        [
            {
                "uid": "c-tout",
                "name": "max_oil_outlet",
                "request": "req-tout",
                "operator": "<=",
                "limit": t_out_c + 2.0,
                "unit": "degC",
                "basis": "thermal target",
            },
            {
                "uid": "c-duty",
                "name": "min_water_duty",
                "request": "req-duty",
                "operator": ">=",
                "limit": q_water_si + 25.0,
                "unit": "W",
                "basis": "heat rejection target",
            },
        ],
    )
    assert ev["status"] == "failed"
    req_map = {v["uid"]: v for v in ev["required"]}
    assert req_map["c-tout"]["status"] == "passed"
    assert req_map["c-tout"]["margin_si"] == pytest.approx(2.0, abs=1e-12)
    assert req_map["c-tout"]["margin"] == pytest.approx(2.0, abs=1e-12)
    assert req_map["c-duty"]["status"] == "failed"
    assert req_map["c-duty"]["margin_si"] == pytest.approx(-25.0, abs=1e-12)

    # Exact boundary: <= / >= pass with zero margin, < / > fail with zero margin
    boundary = evaluate_criteria(
        results,
        requests,
        [
            {"uid": "le", "request": "req-duty", "operator": "<=", "limit": q_water_si},
            {"uid": "ge", "request": "req-duty", "operator": ">=", "limit": q_water_si},
            {"uid": "lt", "request": "req-duty", "operator": "<", "limit": q_water_si},
            {"uid": "gt", "request": "req-duty", "operator": ">", "limit": q_water_si},
        ],
    )
    bmap = {v["uid"]: v for v in boundary["required"]}
    assert bmap["le"]["status"] == "passed" and bmap["le"]["margin_si"] == 0.0
    assert bmap["ge"]["status"] == "passed" and bmap["ge"]["margin_si"] == 0.0
    assert bmap["lt"]["status"] == "failed" and bmap["lt"]["margin_si"] == 0.0
    assert bmap["gt"]["status"] == "failed" and bmap["gt"]["margin_si"] == 0.0

    # Rounding-just-above-limit check: observed is limit + 1e-4
    limit_just_below = t_out_si - 1e-4
    rounding_ev = evaluate_criteria(
        results,
        requests,
        [
            {
                "uid": "c-round",
                "request": "req-tout",
                "operator": "<=",
                "limit": limit_just_below,
                "unit": "K",
            }
        ],
    )
    v_round = rounding_ev["required"][0]
    assert v_round["status"] == "failed"
    assert v_round["margin_si"] == pytest.approx(-1e-4, abs=1e-12)

    # Equality == / != with tolerance, plus invalid tolerance rejection
    eq_ev = evaluate_criteria(
        results,
        requests,
        [
            {
                "uid": "eq-ok",
                "request": "req-duty",
                "operator": "==",
                "limit": q_water_si + 0.05,
                "tolerance": 0.1,
            },
            {
                "uid": "eq-bad",
                "request": "req-duty",
                "operator": "==",
                "limit": q_water_si + 0.2,
                "tolerance": 0.1,
            },
            {
                "uid": "bad-tol",
                "request": "req-duty",
                "operator": "<=",
                "limit": q_water_si + 1.0,
                "tolerance": 0.1,
            },
        ],
    )
    eq_map = {v["uid"]: v for v in eq_ev["required"]}
    assert eq_map["eq-ok"]["status"] == "passed"
    assert eq_map["eq-ok"]["margin_si"] == pytest.approx(0.05, abs=1e-12)
    assert eq_map["eq-bad"]["status"] == "failed"
    assert eq_map["eq-bad"]["margin_si"] == pytest.approx(-0.1, abs=1e-12)
    assert eq_map["bad-tol"]["status"] == "indeterminate"

    # Known failure stays visible alongside missing/indeterminate; optional stays separate
    mixed_ev = evaluate_criteria(
        results,
        requests,
        [
            {
                "uid": "req-fail",
                "request": "req-duty",
                "operator": ">=",
                "limit": q_water_si + 50.0,
            },
            {"uid": "req-unavail", "request": "req-missing", "operator": ">", "limit": 0.0},
            {
                "uid": "req-indet",
                "request": "req-tout",
                "operator": "<=",
                "limit": 100.0,
                "unit": "W",
            },
            {
                "uid": "opt-fail",
                "request": "req-duty",
                "operator": "<",
                "limit": 0.0,
                "required": False,
            },
        ],
    )
    assert mixed_ev["status"] == "failed"
    assert [v["uid"] for v in mixed_ev["required"]] == ["req-fail", "req-unavail", "req-indet"]
    assert [v["status"] for v in mixed_ev["required"]] == [
        "failed",
        "unavailable",
        "indeterminate",
    ]
    assert len(mixed_ev["optional"]) == 1 and mixed_ev["optional"][0]["status"] == "failed"

    # Optional failure does NOT fail an otherwise passing required set
    opt_only_fail = evaluate_criteria(
        results,
        requests,
        [
            {"uid": "req-pass", "request": "req-duty", "operator": ">", "limit": 0.0},
            {
                "uid": "opt-fail",
                "request": "req-duty",
                "operator": "<",
                "limit": 0.0,
                "required": False,
            },
        ],
    )
    assert opt_only_fail["status"] == "passed"

    # Empty required criteria set -> "unevaluated"
    assert evaluate_criteria(results, requests, [])["status"] == "unevaluated"
    only_opt = evaluate_criteria(
        results,
        requests,
        [{"uid": "opt", "request": "req-duty", "operator": ">", "limit": 0.0, "required": False}],
    )
    assert only_opt["status"] == "unevaluated" and len(only_opt["optional"]) == 1


# ------------------------------------------------------------------ 3. Revision & zero solves


def test_revise_criteria_reevaluates_with_zero_solves_and_preserves_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F26/T12: revise limits, reevaluate with zero solves, keep prior verdicts."""
    _, results, _ = _build_cooler_run(tmp_path)
    requests = [{"uid": "req-duty", "name": "water_duty", "quantity": "duty", "source": "Water"}]
    observed = measure(results, requests[0])["value_si"]

    def _forbid_solve(*args, **kwargs):
        raise AssertionError("solver must not be called when revising criteria")

    monkeypatch.setattr(api, "solve", _forbid_solve)

    criteria_v1 = [
        {
            "uid": "c-duty",
            "name": "duty_check",
            "version": 1,
            "request": "req-duty",
            "operator": ">=",
            "limit": observed + 100.0,
        }
    ]
    eval_v1 = evaluate_criteria(results, requests, criteria_v1)
    history = record_verdict([], eval_v1)

    criteria_v2 = [
        {
            "uid": "c-duty",
            "name": "duty_check",
            "version": 2,
            "request": "req-duty",
            "operator": ">=",
            "limit": observed - 10.0,
        }
    ]
    eval_v2 = evaluate_criteria(results, requests, criteria_v2)
    history = record_verdict(history, eval_v2)

    # Mutate eval_v1 after recording to verify history retains an isolated snapshot
    eval_v1["required"][0]["status"] = "mutated"

    assert len(history) == 2
    assert history[0]["status"] == "failed"
    assert history[0]["required"][0]["version"] == 1
    assert history[0]["required"][0]["status"] == "failed"
    assert history[0]["required"][0]["margin_si"] == pytest.approx(-100.0, abs=1e-12)

    assert history[1]["status"] == "passed"
    assert history[1]["required"][0]["version"] == 2
    assert history[1]["required"][0]["margin_si"] == pytest.approx(10.0, abs=1e-12)


# ------------------------------------------------------------------ 4. Reference provenance


def test_reference_provenance_and_validation_warning(tmp_path: Path) -> None:
    """F26: analytical, measured, regression warning, shared_dependencies, invalid type."""
    _, results, _ = _build_cooler_run(tmp_path)
    requests = [{"uid": "req-tout", "quantity": "outlet_temperature", "source": "Oil"}]
    t_out = measure(results, requests[0])["value_si"]

    ev = evaluate_criteria(
        results,
        requests,
        [
            {
                "uid": "c-ana",
                "request": "req-tout",
                "operator": "<=",
                "limit": t_out + 5.0,
                "reference_type": "analytical",
                "shared_dependencies": False,
            },
            {
                "uid": "c-meas",
                "request": "req-tout",
                "operator": "<=",
                "limit": t_out + 5.0,
                "reference_type": "measured",
                "shared_dependencies": ["inlet_thermocouple"],
            },
            {
                "uid": "c-reg",
                "request": "req-tout",
                "operator": "<=",
                "limit": t_out + 5.0,
                "reference_type": "regression",
                "shared_dependencies": True,
            },
            {
                "uid": "c-bad",
                "request": "req-tout",
                "operator": "<=",
                "limit": t_out + 5.0,
                "reference_type": "speculative",
            },
        ],
    )
    by_uid = {v["uid"]: v for v in ev["required"]}

    assert by_uid["c-ana"]["status"] == "passed"
    assert by_uid["c-ana"]["reference_type"] == "analytical"
    assert by_uid["c-ana"]["shared_dependencies"] is False
    assert by_uid["c-ana"]["validation_warning"] is None

    assert by_uid["c-meas"]["status"] == "passed"
    assert by_uid["c-meas"]["reference_type"] == "measured"
    assert by_uid["c-meas"]["shared_dependencies"] == ["inlet_thermocouple"]
    assert by_uid["c-meas"]["validation_warning"] is None

    assert by_uid["c-reg"]["status"] == "passed"
    assert by_uid["c-reg"]["reference_type"] == "regression"
    assert by_uid["c-reg"]["shared_dependencies"] is True
    assert "physical" in by_uid["c-reg"]["validation_warning"].lower()

    assert by_uid["c-bad"]["status"] == "indeterminate"
    assert "reference_type" in by_uid["c-bad"]["reason"]
    assert ev["status"] == "indeterminate"


# ------------------------------------------------------------------ 5. Refusals & schema-1


def test_refusals_and_legacy_schema1_compatibility(tmp_path: Path) -> None:
    """F22/F24/F26/T12: reject wrong run_id, side, transient time, and contact assoc."""
    _, trans_results, _ = _build_transient_bar(tmp_path)

    # Substituted run_id
    with pytest.raises(ModelError, match="does not match stored run"):
        measure(trans_results, {"quantity": "max_temperature"}, run_id="substituted-run")
    with pytest.raises(ModelError, match="does not match stored run"):
        measure(trans_results, {"quantity": "max_temperature", "run_id": "substituted-run"})

    sub_eval = evaluate_criteria(
        trans_results,
        [{"uid": "req-t", "quantity": "max_temperature", "step": 1}],
        [{"uid": "c-sub", "request": "req-t", "operator": "<=", "limit": 500.0}],
        run_id="substituted-run",
    )
    assert sub_eval["required"][0]["status"] == "unavailable"

    # Transient criterion missing step/time refuses cleanly (measure() defaults to last step)
    assert measure(trans_results, {"quantity": "max_temperature"})["step"] == 2
    no_time_eval = evaluate_criteria(
        trans_results,
        [{"uid": "req-no-time", "quantity": "max_temperature"}],
        [{"uid": "c-no-time", "request": "req-no-time", "operator": "<=", "limit": 500.0}],
    )
    assert no_time_eval["status"] == "unavailable"
    assert "transient criterion needs" in no_time_eval["required"][0]["reason"]

    # Wrong part side
    with pytest.raises(ModelError, match="unknown stored part side"):
        measure(trans_results, {"quantity": "max_temperature", "side": "wrong-part-uid"})

    # Missing contact direction association + schema-1 legacy compatibility
    _, _, slab_path, part_a, _ = _build_two_slab_contact(tmp_path, name="legacy.tfea.h5")
    with h5py.File(slab_path, "r+") as handle:
        del handle["meta"].attrs["run_id"]
        del handle["meta"].attrs["associations"]
        handle["meta"].attrs["schema_version"] = 1
        del handle["terms"]
    legacy = Results(slab_path)

    # Non-contact, non-run-pinned queries work cleanly on legacy schema-1 files
    legacy_max = measure(legacy, {"quantity": "max_temperature"})
    assert legacy_max["run_id"] is None
    assert legacy_max["value_si"] == pytest.approx(400.0)
    legacy_bc = measure(legacy, {"quantity": "boundary_heat", "source": "hot_bc"})
    assert legacy_bc["value_si"] == pytest.approx(1000.0 / 3.0, rel=1e-6)
    legacy_eb = measure(legacy, {"quantity": "energy_balance"})
    assert abs(legacy_eb["value_si"]) < 1e-8

    # Explicit run_id or contact_heat refuses clearly on legacy schema-1 files
    with pytest.raises(ModelError, match="does not match stored run"):
        measure(legacy, {"quantity": "max_temperature"}, run_id="run-legacy")
    with pytest.raises(ModelError, match="no stored direction evidence"):
        measure(legacy, {"quantity": "contact_heat", "source": "joint", "side": part_a})


# ------------------------------------------------------------------ 6. Two-slab contact


def test_two_slab_contact_benchmark_and_swapped_sides(tmp_path: Path) -> None:
    """T06/T12/§8: 333.333333 W contact heat, directions, swapped hot/cold & mm."""
    _, results, _, part_a, part_b = _build_two_slab_contact(tmp_path, name="slab_nominal.tfea.h5")
    expected_q = 100.0 / (0.01 / (10.0 * 0.01) + 1.0 / (1000.0 * 0.01) + 0.01 / (10.0 * 0.01))
    assert expected_q == pytest.approx(1000.0 / 3.0, rel=1e-12)

    q_ab = measure(results, {"quantity": "contact_heat", "source": "joint", "side": part_a})
    q_ba = measure(
        results, {"quantity": "contact_heat", "source": "joint", "side": part_b, "unit": "kW"}
    )
    assert q_ab["direction"] == [part_a, part_b]
    assert q_ab["value_si"] == pytest.approx(expected_q, rel=1e-6)
    assert q_ba["direction"] == [part_b, part_a]
    assert q_ba["value_si"] == pytest.approx(-expected_q, rel=1e-6)
    assert q_ba["unit"] == "kW"
    assert q_ba["value"] == pytest.approx(-expected_q / 1000.0, rel=1e-6)

    # Opened contact interface temperature requires explicit side and shows 33.333333 K jump
    with pytest.raises(ModelError, match="requires an explicit part side"):
        measure(results, {"quantity": "mean_temperature", "selection": "mid"})
    t_hot_if = measure(
        results, {"quantity": "mean_temperature", "selection": "mid", "side": part_a}
    )
    t_cold_if = measure(
        results, {"quantity": "mean_temperature", "selection": "mid", "side": part_b}
    )
    assert t_hot_if["value_si"] == pytest.approx(366.6666666667, rel=1e-6)
    assert t_cold_if["value_si"] == pytest.approx(333.3333333333, rel=1e-6)
    assert (t_hot_if["value_si"] - t_cold_if["value_si"]) == pytest.approx(100.0 / 3.0, rel=1e-6)

    # Independent boundary balances and energy closure
    q_in = measure(results, {"quantity": "boundary_heat", "source": "hot_bc", "side": part_a})
    q_out = measure(results, {"quantity": "boundary_heat", "source": "cold_bc", "side": part_b})
    rel_imb = measure(results, {"quantity": "energy_balance", "source": "relative_imbalance"})
    assert q_in["value_si"] == pytest.approx(expected_q, rel=1e-6)
    assert q_out["value_si"] == pytest.approx(-expected_q, rel=1e-6)
    assert abs(rel_imb["value_si"]) < 1e-8

    # Wrong side on boundary_heat refuses clearly
    with pytest.raises(ModelError, match="does not bind to part side"):
        measure(results, {"quantity": "boundary_heat", "source": "hot_bc", "side": part_b})

    # Repeat after exchanging hot/cold sides and converting lengths from mm (10 mm = 0.01 m)
    mm_to_m = 1.0e-3
    _, swapped, _, sw_a, sw_b = _build_two_slab_contact(
        tmp_path,
        t_left=300.0,
        t_right=400.0,
        slab_length=10.0 * mm_to_m,
        height=100.0 * mm_to_m,
        thickness=100.0 * mm_to_m,
        name="slab_swapped.tfea.h5",
    )
    sw_ab = measure(swapped, {"quantity": "contact_heat", "source": "joint", "side": sw_a})
    sw_ba = measure(swapped, {"quantity": "contact_heat", "source": "joint", "side": sw_b})
    sw_peak = measure(swapped, {"quantity": "max_temperature"})
    assert sw_ab["direction"] == [sw_a, sw_b]
    assert sw_ab["value_si"] == pytest.approx(-expected_q, rel=1e-6)
    assert sw_ba["direction"] == [sw_b, sw_a]
    assert sw_ba["value_si"] == pytest.approx(expected_q, rel=1e-6)
    assert sw_peak["value_si"] == pytest.approx(400.0)
    assert sw_peak["location"]["coordinates_si"][0] == pytest.approx(0.02, abs=1e-9)
