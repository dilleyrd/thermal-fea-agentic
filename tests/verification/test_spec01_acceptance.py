"""Specification 01 end-to-end verification & acceptance tests (T01, T05, T06, T07, T08, §8)."""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api, cli
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.core.units import UnitSettings
from thermalfea.model.bcs import Contact, FixedTemperature
from thermalfea.model.invalidation import classify_impact, stage_signatures
from thermalfea.model.model import Model

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(rel_path: str, name: str) -> Any:
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_t05_and_t01_oil_cooler_associative_study_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """T05 (§8 cooler parametric study) + T01 CLI info/solve on materialized case."""
    study = _load_module("examples/oil_cooler/associative_study.py", "oil_cooler_assoc_study")
    rows = study.run_batch_study(tmp_path / "study", n_axial=50)
    by_case = {r["case"]: r for r in rows}

    assert set(by_case) == {"nominal", "od_14mm", "high_flow", "split_wall", "impossible_od"}

    # Impossible OD fails in isolation without aborting valid cases.
    bad = by_case["impossible_od"]
    assert bad["status"] == "failed"
    assert bad["error"]
    assert (Path(bad["case_dir"]) / "failure.json").is_file()

    # Check all 4 valid cases against independent NTU reference and §8 tolerances.
    for name in ("nominal", "od_14mm", "high_flow", "split_wall"):
        row = by_case[name]
        assert row["status"] == "complete", f"{name} failed: {row['error']}"
        assert abs(row["T_oil_out_K"] - row["ntu_T_oil_out_K"]) <= 0.01
        assert abs(row["T_water_out_K"] - row["ntu_T_water_out_K"]) <= 0.01
        assert abs(row["Q_oil_release_W"] - row["ntu_Q_W"]) / row["ntu_Q_W"] <= 5e-4
        assert abs(row["Q_water_gain_W"] - row["ntu_Q_W"]) / row["ntu_Q_W"] <= 5e-4
        rel_bal = abs(row["Q_oil_release_W"] - row["Q_water_gain_W"]) / row["Q_water_gain_W"]
        assert rel_bal <= 1e-8
        # Geometry wall areas agree with pi * D * L within 1e-6 relative.
        eff = json.loads((Path(row["case_dir"]) / "effective_inputs.json").read_text("utf-8"))
        p = eff["parameters_si"]
        assert abs(row["area_inner_geom_m2"] - math.pi * p["D_i"] * p["L"]) / (
            math.pi * p["D_i"] * p["L"]
        ) <= 1e-6
        assert abs(row["area_outer_geom_m2"] - math.pi * p["D_o"] * p["L"]) / (
            math.pi * p["D_o"] * p["L"]
        ) <= 1e-6
        assert Path(row["model_file"]).is_file()
        assert Path(row["results_file"]).is_file()

    # 14 mm OD recomputes derived hydraulic/annulus parameters accurately.
    eff14 = json.loads(
        (Path(by_case["od_14mm"]["case_dir"]) / "effective_inputs.json").read_text("utf-8")
    )["parameters_si"]
    h_oil, h_water = study.nominal_film_coefficients()
    ntu14 = study.independent_ntu(
        d_o=0.014,
        wall_t=study.WALL_NOMINAL,
        d_shell=study.D_SHELL_NOMINAL,
        length=study.LENGTH_NOMINAL,
        m_oil=study.M_OIL_NOMINAL,
        m_water=study.M_WATER_NOMINAL,
        h_oil=h_oil,
        h_water=h_water,
    )
    for k_param, k_ref in [
        ("D_i", "D_i"),
        ("A_oil", "A_oil"),
        ("A_ann", "A_ann"),
        ("D_h_ann", "D_h_ann"),
        ("ratio_ann", "diameter_ratio"),
    ]:
        assert math.isclose(eff14[k_param], ntu14[k_ref], rel_tol=1e-9)

    # Split-wall case resolves 2 wall entities and reproduces nominal within §8 bounds.
    nom = by_case["nominal"]
    spl = by_case["split_wall"]
    assert spl["water_wall_members"] == 2
    assert abs(spl["T_oil_out_K"] - nom["T_oil_out_K"]) <= 0.01
    assert abs(spl["T_water_out_K"] - nom["T_water_out_K"]) <= 0.01
    assert abs(spl["Q_water_gain_W"] - nom["Q_water_gain_W"]) / nom["Q_water_gain_W"] <= 5e-4

    # Remesh nominal with finer axial mesh and confirm wall mean T remains consistent.
    remesh_model = api.load(nom["model_file"])
    remesh_model.mesh_settings.curve_divisions["oil_wall"] = 80
    remesh_model.mesh_settings.curve_divisions["water_wall"] = 80
    remesh_built = api.build(remesh_model)
    remesh_mesh = api.mesh(remesh_model, remesh_built)
    remesh_res = api.solve(
        remesh_model, remesh_mesh, built=remesh_built, path=tmp_path / "remesh.h5"
    )
    m_fine = api.measure(remesh_res, remesh_model.requests[4], run_id=remesh_res.run_id)
    assert abs(m_fine["value_si"] - nom["T_outer_wall_mean_K"]) <= 0.05

    # Study CSV and JSON summaries exist.
    assert (tmp_path / "study" / "study_results.csv").is_file()
    assert (tmp_path / "study" / "study_results.json").is_file()

    # T01: Existing CLI commands (`thermalfea info` and `thermalfea solve`) operate cleanly
    # on a materialized schema-2 case.
    capsys.readouterr()
    assert cli.main(["info", nom["model_file"]]) == 0
    info_out = capsys.readouterr().out
    assert "Geometry:" in info_out and "Mesh:" in info_out

    cli_h5 = tmp_path / "cli_solve.h5"
    assert cli.main(["solve", nom["model_file"], "-o", str(cli_h5)]) == 0
    solve_out = capsys.readouterr().out
    assert "Results:" in solve_out and cli_h5.is_file()


def test_t06_and_t07_pump_closure_seat_study_and_coverage(tmp_path: Path) -> None:
    """T06 & T07 (§8 pump closure): associative seat/seal recipes, reduced-seat & strict audit."""
    closure = _load_module("examples/pump_closure/closure_model.py", "pump_closure_accept_mod")
    params = closure.load_params()

    # Independent legacy baseline steady models (coarser mesh_factor=2.0 for fast test runtime).
    m_nom_leg, b_nom_leg = closure.build_model(
        params, kind="steady", seat_factor=1.0, mesh_factor=2.0
    )
    mesh_nom_leg = api.mesh(m_nom_leg, b_nom_leg)
    heats_nom_leg = closure.ContactHeats(m_nom_leg, b_nom_leg, mesh_nom_leg)
    res_nom_leg = api.solve(
        m_nom_leg, mesh_nom_leg, built=b_nom_leg, path=tmp_path / "legacy_nom.h5"
    )
    q_nom_leg = heats_nom_leg.from_results(res_nom_leg, 0)["main_seat"]

    m_red_leg, b_red_leg = closure.build_model(
        params, kind="steady", seat_factor=0.1, mesh_factor=2.0
    )
    mesh_red_leg = api.mesh(m_red_leg, b_red_leg)
    heats_red_leg = closure.ContactHeats(m_red_leg, b_red_leg, mesh_red_leg)
    res_red_leg = api.solve(
        m_red_leg, mesh_red_leg, built=b_red_leg, path=tmp_path / "legacy_red.h5"
    )
    q_red_leg = heats_red_leg.from_results(res_red_leg, 0)["main_seat"]

    # Associative closure model: parts + seat/seal recipes + named sides + configurations.
    m_assoc, b_assoc = closure.build_model(params, kind="steady", seat_factor=1.0, mesh_factor=2.0)
    parts: dict[str, str] = {}
    for body in closure.BODIES:
        part = api.create_part(m_assoc, body, [body])
        parts[body] = part.uid

    g = params["geometry"]
    cas0_r = g["casing_vertices"][0][0] * closure.MM
    cas9_r = g["casing_vertices"][9][0] * closure.MM
    seal_r = g["seal_land_r_out"] * closure.MM

    api.define_selection_recipe(
        m_assoc,
        "seal_land",
        1,
        {
            "status": "shared",
            "owner": parts["casing"],
            "adjacent_owner": parts["flange_inner"],
            "y": [0.0, 0.0],
            "radius": [cas0_r, seal_r],
            "tolerance": 1e-5,
        },
        expectations={"nonempty": True, "owners": [parts["casing"], parts["flange_inner"]]},
    )
    api.define_selection_recipe(
        m_assoc,
        "main_seat",
        1,
        {
            "status": "shared",
            "owner": parts["casing"],
            "adjacent_owner": parts["flange_inner"],
            "y": [0.0, 0.0],
            "radius": [seal_r, cas9_r],
            "tolerance": 1e-5,
        },
        expectations={"nonempty": True, "owners": [parts["casing"], parts["flange_inner"]]},
    )
    for c in m_assoc.contacts:
        src, dst = closure.CONTACT_SIDES[c.name]
        c.sides = [parts[src], parts[dst]]

    m_assoc.parameters = {
        "seat_factor": {"unit": "1", "default": 1.0, "min": 0.01, "max": 10.0},
        "h_seat_nom": {"unit": "W/(m^2 K)", "default": float(params["contacts"]["main_seat"])},
        "h_seat": {"unit": "W/(m^2 K)", "expression": "h_seat_nom * seat_factor"},
    }
    m_assoc.bindings = [{"target": "contacts/main_seat/conductance", "parameter": "h_seat"}]
    api.define_configuration(m_assoc, "nominal", parameters={"seat_factor": 1.0})
    api.define_configuration(m_assoc, "reduced_seat", parameters={"seat_factor": 0.1})

    # Verify associative nominal & reduced_seat match independent legacy cases closely.
    for cfg_name, q_ref in (("nominal", q_nom_leg), ("reduced_seat", q_red_leg)):
        case, _manifest = api.materialize_configuration(m_assoc, cfg_name)
        built = api.build(case)
        res_case = api.resolve_case(case, built, apply=True)
        assert res_case.ok
        # Confirm seal_land and main_seat are disjoint and owned by casing & flange_inner.
        assert set(res_case.selections["seal_land"]["tags"]).isdisjoint(
            set(res_case.selections["main_seat"]["tags"])
        )
        mesh = api.mesh(case, built)
        results = api.solve(case, mesh, built=built, path=tmp_path / f"assoc_{cfg_name}.h5")
        q_meas = api.measure(
            results,
            {"name": "seat_q", "quantity": "contact_heat", "source": "main_seat"},
            run_id=results.run_id,
        )["value_si"]
        assert abs(q_meas - q_ref) / max(1.0, abs(q_ref)) <= 1e-6
        assert float(results.energy_balance()["relative_imbalance"][0]) <= 1e-8

    assert q_red_leg < q_nom_leg

    # T07 on pump closure: remove explicit exterior Adiabatic ("stud and nut sides"),
    # verify ordinary coverage audit flags uncovered area, strict mode blocks, and restoring passes.
    m_uncov, _manifest = api.materialize_configuration(m_assoc, "nominal")
    saved_bc = next(bc for bc in m_uncov.bcs if bc.name == "stud and nut sides")
    m_uncov.bcs = [bc for bc in m_uncov.bcs if bc.name != "stud and nut sides"]
    b_uncov = api.build(m_uncov)

    cov = api.coverage_audit(m_uncov, b_uncov)
    assert cov["global"]["implicit_zero_flux_area_m2"] > 0.0
    assert cov["uncovered_exteriors"]

    m_uncov.strict = True
    strict_issues = api.validate(m_uncov, b_uncov)
    assert any(i.code == "uncovered-exterior" and i.severity == "error" for i in strict_issues)
    with pytest.raises(ModelError):
        mesh_u = api.mesh(m_uncov, b_uncov)
        api.solve(m_uncov, mesh_u, built=b_uncov, path=tmp_path / "blocked.h5")

    # Restore explicit Adiabatic condition -> strict mode passes cleanly!
    m_uncov.bcs.append(saved_bc)
    assert not any(i.code == "uncovered-exterior" for i in api.validate(m_uncov, b_uncov))


def test_t08_invalidation_call_counts_for_every_change_row(tmp_path: Path) -> None:
    """T08: Instrument rebuild/remesh/re-split/compile/solve counts across every §4 row."""
    base = api.new_model("planar", name="Change Matrix")
    geo = api.Geometry(base)
    geo.rectangle(0.0, 0.0, 0.1, 0.1, id="left")
    geo.rectangle(0.1, 0.0, 0.1, 0.1, id="right")
    built0 = api.build(base)
    api.define_selection_recipe(base, "left_sel", 2, {"op": "left"})
    api.define_selection_recipe(base, "right_sel", 2, {"op": "right"})
    p_left = api.create_part(base, "Left", ["left_sel"])
    p_right = api.create_part(base, "Right", ["right_sel"])
    api.define_selection_recipe(base, "hot_edge", 1, {"status": "exterior", "x": [0.0, 0.0]})
    api.define_selection_recipe(base, "cold_edge", 1, {"status": "exterior", "x": [0.2, 0.2]})
    api.define_selection_recipe(base, "joint", 1, {"status": "shared", "x": [0.1, 0.1]})
    api.assign_region(base, "left_sel", material="Copper (pure)")
    api.assign_region(base, "right_sel", material="Copper (pure)")
    base.bcs.append(FixedTemperature("hot", "hot_edge", T=Constant(400.0)))
    base.bcs.append(FixedTemperature("cold", "cold_edge", T=Constant(300.0)))
    base.contacts.append(
        Contact("joint_c", "joint", conductance=5000.0, sides=[p_left.uid, p_right.uid])
    )
    base.requests = [
        {"name": "max_T", "quantity": "max_temperature", "selection": "all"},
    ]
    base.criteria = [
        {"name": "t_cap", "request": "max_T", "operator": "<=", "limit": 450.0, "unit": "K"}
    ]
    api.resolve_case(base, built0, apply=True)

    counts = {"build": 0, "mesh": 0, "split": 0, "compile": 0, "solve": 0, "post": 0}
    state = {
        "model": copy.deepcopy(base),
        "built": built0,
        "mesh": api.mesh(base, built0),
        "results": None,
    }
    state["results"] = api.solve(
        state["model"], state["mesh"], built=state["built"], path=tmp_path / "run0.h5"
    )
    run_idx = 0

    def apply_edit(edited: Model) -> dict[str, int]:
        nonlocal run_idx
        before = dict(counts)
        impact = classify_impact(state["model"], edited)
        sig_old = stage_signatures(state["model"])
        sig_new = stage_signatures(edited)
        if impact.rebuild_geometry:
            assert sig_new["geometry"] != sig_old["geometry"]
            state["built"] = api.build(edited)
            counts["build"] += 1
        if impact.remesh:
            state["mesh"] = api.mesh(edited, state["built"])
            counts["mesh"] += 1
        if impact.resplit_contacts:
            counts["split"] += 1
        if impact.recompile or impact.resolve:
            counts["compile"] += 1
        if impact.resolve:
            run_idx += 1
            state["results"] = api.solve(
                edited, state["mesh"], built=state["built"], path=tmp_path / f"run{run_idx}.h5"
            )
            counts["solve"] += 1
        if impact.reevaluate_outputs or impact.resolve:
            api.evaluate_criteria(state["results"], edited.requests, edited.criteria)
            counts["post"] += 1
        state["model"] = copy.deepcopy(edited)
        return {k: counts[k] - before[k] for k in counts}

    # 1. Rename a part -> 0 rebuilds, 0 meshes, 0 solves, 0 post recomputes.
    e1 = copy.deepcopy(state["model"])
    api.rename_part(e1, p_left.uid, "Hot Block")
    d1 = apply_edit(e1)
    assert d1 == {"build": 0, "mesh": 0, "split": 0, "compile": 0, "solve": 0, "post": 0}

    # 2. Switch display units K -> degC -> 0 solves.
    e2 = copy.deepcopy(state["model"])
    e2.display_units = UnitSettings(temperature="degC")
    d2 = apply_edit(e2)
    assert d2 == {"build": 0, "mesh": 0, "split": 0, "compile": 0, "solve": 0, "post": 0}

    # 3. Edit an output request or criterion limit -> 0 solves, 1 post recompute.
    e3 = copy.deepcopy(state["model"])
    e3.criteria[0]["limit"] = 420.0
    d3 = apply_edit(e3)
    assert d3 == {"build": 0, "mesh": 0, "split": 0, "compile": 0, "solve": 0, "post": 1}

    # 4. Edit contact conductance -> 0 builds, 0 meshes, 0 resplits, 1 compile, 1 solve.
    e4 = copy.deepcopy(state["model"])
    e4.contacts[0].conductance = Constant(1000.0)
    d4 = apply_edit(e4)
    assert d4 == {"build": 0, "mesh": 0, "split": 0, "compile": 1, "solve": 1, "post": 1}

    # 5a. Remove a contact -> 0 builds, 0 meshes, 1 resplit, 1 compile, 1 solve.
    e5a = copy.deepcopy(state["model"])
    saved_contact = e5a.contacts.pop(0)
    d5a = apply_edit(e5a)
    assert d5a == {"build": 0, "mesh": 0, "split": 1, "compile": 1, "solve": 1, "post": 1}

    # 5b. Add a contact -> 0 builds, 0 meshes, 1 resplit, 1 compile, 1 solve.
    e5b = copy.deepcopy(state["model"])
    e5b.contacts.append(saved_contact)
    d5b = apply_edit(e5b)
    assert d5b == {"build": 0, "mesh": 0, "split": 1, "compile": 1, "solve": 1, "post": 1}

    # 6. Edit a geometry dimension -> 1 build, 1 mesh, 1 resplit, 1 compile, 1 solve.
    e6 = copy.deepcopy(state["model"])
    e6.geometry[0].width = 0.12
    e6.geometry[1].x = 0.12
    e6.selections["joint"].recipe = {"status": "shared", "x": [0.12, 0.12]}
    e6.selections["cold_edge"].recipe = {"status": "exterior", "x": [0.22, 0.22]}
    d6 = apply_edit(e6)
    assert d6 == {"build": 1, "mesh": 1, "split": 1, "compile": 1, "solve": 1, "post": 1}
