"""Regression tests closing Code Review findings CR-01, CR-02, CR-03, CR-04, CR-06, CR-07."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from thermalfea import api, cli
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.model.audit import (
    check_readback,
    evaluate_readback,
    interface_inventory,
    is_reviewed,
    readback_assignments,
    record_review,
)
from thermalfea.model.bcs import Adiabatic, Contact, FixedTemperature, HeatFlow
from thermalfea.model.invalidation import classify_change, classify_impact
from thermalfea.model.model import InitialCondition
from thermalfea.model.serialize import from_json, to_json
from thermalfea.model.settings import SolutionSettings
from thermalfea.model.validate import validate, validate_model
from thermalfea.post.results import Results
from thermalfea.solver.compile import compile as compile_problem


def _two_slab_setup(
    *,
    t_left: float = 0.1,
    t_right: float = 0.1,
    with_contact: bool = True,
    legacy_contact: bool = False,
    strict: bool = False,
    cover_top_bottom: bool = False,
    reverse_order: bool = False,
    n_div: int = 2,
):
    model = api.new_model("planar", name="cr_two_slabs")
    model.strict = strict
    geo = api.Geometry(model)
    if reverse_order:
        geo.rectangle(0.1, 0.0, 0.1, 0.1, id="right")
        geo.rectangle(0.0, 0.0, 0.1, 0.1, id="left")
    else:
        geo.rectangle(0.0, 0.0, 0.1, 0.1, id="left")
        geo.rectangle(0.1, 0.0, 0.1, 0.1, id="right")
    built = api.build(model)
    api.select_surfaces(model, built, "left", where=lambda s: s.center[0] < 0.1)
    api.select_surfaces(model, built, "right", where=lambda s: s.center[0] > 0.1)
    api.select_curves(model, built, "hot", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "cold", where=lambda c: abs(c.center[0] - 0.2) < 1e-9)
    api.select_curves(model, built, "joint", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    api.select_curves(
        model,
        built,
        "sides_tb",
        where=lambda c: abs(c.center[1]) < 1e-9 or abs(c.center[1] - 0.1) < 1e-9,
    )
    p_l = api.create_part(model, "Left", ["left"])
    p_r = api.create_part(model, "Right", ["right"])
    api.assign_region(model, "left", material="Copper (pure)", thickness=t_left)
    api.assign_region(model, "right", material="Copper (pure)", thickness=t_right)
    model.bcs += [
        FixedTemperature("hot", "hot", T=Constant(400.0)),
        FixedTemperature("cold", "cold", T=Constant(300.0)),
    ]
    if cover_top_bottom:
        model.bcs.append(Adiabatic("insulated_tb", "sides_tb"))
    if with_contact:
        model.contacts.append(
            Contact(
                "joint_c",
                "joint",
                conductance=Constant(1000.0),
                sides=[p_l.uid, p_r.uid],
                legacy=legacy_contact,
            )
        )
    model.mesh_settings.global_size = 0.1 / max(1, n_div)
    model.mesh_settings.element_shape = "quad"
    model.mesh_settings.curve_divisions = {"joint": n_div, "hot": n_div, "cold": n_div}
    mesh = api.mesh(model, built)
    return model, built, mesh, p_l, p_r


# ------------------------------------------------------------------ CR-01


def test_cr01_solve_validation_consistent_with_and_without_built(tmp_path: Path) -> None:
    """CR-01: unequal-thickness contact & strict exteriors enforced with or without built=."""
    # 1. New unequal-thickness contact blocked on BOTH built= and built=None paths.
    m_uneq, b_uneq, mesh_uneq, _, _ = _two_slab_setup(
        t_left=0.1, t_right=0.2, with_contact=True, legacy_contact=False, strict=False
    )
    with pytest.raises(ModelError, match="unequal planar thicknesses"):
        api.solve(deepcopy(m_uneq), mesh_uneq, built=b_uneq, path=tmp_path / "uneq_with.h5")
    with pytest.raises(ModelError, match="unequal planar thicknesses"):
        api.solve(deepcopy(m_uneq), mesh_uneq, path=tmp_path / "uneq_without.h5")

    # 2. Migrated legacy unequal-thickness contact warns in non-strict and blocks in strict
    #    on BOTH paths.
    m_leg = deepcopy(m_uneq)
    m_leg.contacts[0].legacy = True
    iss_with = validate(m_leg, b_uneq, mesh_uneq)
    iss_without = validate_model(m_leg, mesh_uneq)
    assert any(
        i.code == "legacy-unequal-thickness-contact" and i.severity == "warning" for i in iss_with
    )
    assert any(
        i.code == "legacy-unequal-thickness-contact" and i.severity == "warning"
        for i in iss_without
    )
    r_w = api.solve(deepcopy(m_leg), mesh_uneq, built=b_uneq, path=tmp_path / "leg_with.h5")
    r_wo = api.solve(deepcopy(m_leg), mesh_uneq, path=tmp_path / "leg_without.h5")
    assert r_w.heat_flow("hot")[-1] == pytest.approx(r_wo.heat_flow("hot")[-1], rel=1e-12)

    m_leg_strict = deepcopy(m_leg)
    m_leg_strict.strict = True
    with pytest.raises(ModelError, match="unequal planar thicknesses"):
        api.solve(deepcopy(m_leg_strict), mesh_uneq, path=tmp_path / "leg_strict_wo.h5")

    # 3. Strict mode unclassified exterior blocked on BOTH paths (and CLI!).
    m_strict, b_strict, mesh_strict, _, _ = _two_slab_setup(
        t_left=0.1, t_right=0.1, with_contact=True, strict=True, cover_top_bottom=False
    )
    assert any(i.code == "uncovered-exterior" for i in validate(m_strict, b_strict, mesh_strict))
    assert any(i.code == "uncovered-exterior" for i in validate_model(m_strict, mesh_strict))
    with pytest.raises(ModelError, match="implicit zero flux"):
        api.solve(deepcopy(m_strict), mesh_strict, built=b_strict, path=tmp_path / "s_with.h5")
    with pytest.raises(ModelError, match="implicit zero flux"):
        api.solve(deepcopy(m_strict), mesh_strict, path=tmp_path / "s_without.h5")

    strict_file = tmp_path / "strict_uncovered.tfea"
    api.save(m_strict, strict_file)
    assert cli.main(["solve", str(strict_file), "-o", str(tmp_path / "cli_fail.h5")]) == 1

    # 4. Strict mode with neither built nor mesh emits explicit actionable error.
    assert any(i.code == "strict-requires-build" for i in validate_model(m_strict, None))

    # 5. Valid fully classified strict control case solves cleanly on BOTH paths and CLI.
    m_ok, b_ok, mesh_ok, _, _ = _two_slab_setup(
        t_left=0.1, t_right=0.1, with_contact=True, strict=True, cover_top_bottom=True
    )
    r_ok_with = api.solve(deepcopy(m_ok), mesh_ok, built=b_ok, path=tmp_path / "ok_with.h5")
    r_ok_without = api.solve(deepcopy(m_ok), mesh_ok, path=tmp_path / "ok_without.h5")
    assert r_ok_with.heat_flow("hot")[-1] == pytest.approx(
        r_ok_without.heat_flow("hot")[-1], rel=1e-12
    )
    ok_file = tmp_path / "strict_ok.tfea"
    api.save(m_ok, ok_file)
    assert cli.main(["solve", str(ok_file), "-o", str(tmp_path / "cli_ok.h5")]) == 0


# ------------------------------------------------------------------ CR-02


def test_cr02_transitive_mesh_invalidation_and_cycle_safety() -> None:
    """CR-02: transitive ref, nested set ops, params, parts, attrs & cycle termination."""
    # Exact CR-02 reproducer.
    before = {
        "mesh_settings": {"refinements": [{"selection": "refine"}]},
        "selections": {
            "refine": {"recipe": {"ref": "base"}},
            "base": {"recipe": {"ref": "left"}},
            "left": {},
            "right": {},
            "unrelated": {},
        },
        "parameters": {"p_mesh": {"unit": "m", "default": 0.05}},
        "parts": [{"uid": "p1", "name": "Part1", "selections": ["left"]}],
        "attributes": [{"name": "hot_flag", "selection": "left", "value": True}],
    }
    after = deepcopy(before)
    after["selections"]["base"]["recipe"]["ref"] = "right"
    assert classify_change(before, after) == "mesh"

    # Nested set operations (union -> difference -> ref).
    nested = deepcopy(before)
    nested["selections"]["refine"]["recipe"] = {
        "union": [{"ref": "base"}, {"difference": [{"ref": "left"}, {"ref": "right"}]}]
    }
    nested_edit = deepcopy(nested)
    nested_edit["selections"]["right"] = {"dim": 1, "fingerprints": [{"center": [0.2, 0.05, 0.0]}]}
    assert classify_change(nested, nested_edit) == "mesh"

    # Parameter used inside a transitively referenced selection recipe.
    param_case = deepcopy(before)
    param_case["selections"]["base"]["recipe"] = {"x": [0.0, "$p_mesh"]}
    param_edit = deepcopy(param_case)
    param_edit["parameters"]["p_mesh"]["default"] = 0.08
    assert classify_change(param_case, param_edit) == "mesh"

    # Part owner predicate & part selection membership edit.
    part_case = deepcopy(before)
    part_case["selections"]["base"]["recipe"] = {"owner": "p1"}
    part_edit = deepcopy(part_case)
    part_edit["parts"][0]["selections"] = ["right"]
    assert classify_change(part_case, part_edit) == "mesh"

    # Attribute predicate & attribute target edit.
    attr_case = deepcopy(before)
    attr_case["selections"]["base"]["recipe"] = {"attribute": "hot_flag"}
    attr_edit = deepcopy(attr_case)
    attr_edit["attributes"][0]["selection"] = "right"
    assert classify_change(attr_case, attr_edit) == "mesh"

    # Unrelated output-only edit preserves mesh.
    out_only = deepcopy(before)
    out_only["requests"] = [{"name": "r1", "quantity": "max_temperature"}]
    assert classify_change(before, out_only) == "none"

    # Unrelated selection edit only invalidates results, NOT mesh.
    unrel_edit = deepcopy(before)
    unrel_edit["selections"]["unrelated"] = {"dim": 1, "fingerprints": [{"center": [0, 0, 0]}]}
    assert classify_change(before, unrel_edit) == "results"

    # Cyclic recipes and invalid missing references terminate cleanly without infinite recursion.
    cyc = deepcopy(before)
    cyc["selections"]["refine"]["recipe"] = {"ref": "base"}
    cyc["selections"]["base"]["recipe"] = {"union": [{"ref": "refine"}, {"ref": "missing_sel"}]}
    cyc_edit = deepcopy(cyc)
    cyc_edit["selections"]["base"]["recipe"] = {"union": [{"ref": "refine"}, {"ref": "other_miss"}]}
    assert classify_change(cyc, cyc_edit) == "mesh"


def test_cr02_real_model_refinement_and_impact() -> None:
    """CR-02 integration: editing upstream selection marks mesh stale and moves refinement."""
    m = api.new_model("planar", name="cr02_live")
    api.Geometry(m).rectangle(0.0, 0.0, 0.2, 0.1, id="plate")
    built = api.build(m)
    api.define_selection_recipe(m, "left_e", 1, {"status": "exterior", "x": [0.0, 0.0]})
    api.define_selection_recipe(m, "right_e", 1, {"status": "exterior", "x": [0.2, 0.2]})
    api.define_selection_recipe(m, "base_e", 1, {"ref": "left_e"})
    api.define_selection_recipe(m, "ref_e", 1, {"ref": "base_e"})
    m.mesh_settings.global_size = 0.05
    m.mesh_settings.curve_sizes = {"ref_e": 0.01}
    api.resolve_case(m, built, apply=True)
    mesh_left = api.mesh(m, built)

    m_after = deepcopy(m)
    m_after.selections["base_e"].recipe = {"ref": "right_e"}
    impact = classify_impact(m, m_after)
    assert impact.stage == "mesh"
    assert impact.remesh is True
    assert impact.rebuild_geometry is False

    # After remeshing, fine nodes move from x=0 to x=0.2.
    api.resolve_case(m_after, built, apply=True)
    mesh_right = api.mesh(m_after, built)
    n_left_before = int(np.sum(np.isclose(mesh_left.nodes[:, 0], 0.0, atol=1e-9)))
    n_right_before = int(np.sum(np.isclose(mesh_left.nodes[:, 0], 0.2, atol=1e-9)))
    n_left_after = int(np.sum(np.isclose(mesh_right.nodes[:, 0], 0.0, atol=1e-9)))
    n_right_after = int(np.sum(np.isclose(mesh_right.nodes[:, 0], 0.2, atol=1e-9)))
    assert n_left_before > n_right_before
    assert n_right_after > n_left_after


# ------------------------------------------------------------------ CR-03


def test_cr03_readback_validation_small_area_and_exclusive_owners() -> None:
    """CR-03: unknown keys rejected, small area mismatch caught, exclusive vs member owners."""
    observed = {
        "loads": [{
            "name": "heater",
            "integrated_power_W": 1.0,
            "area_m2": 1.4e-6,
            "owners": ["part-A", "part-B"],
        }],
        "contacts": [{"name": "joint", "area_m2": 1e-4, "split_dofs_distinct": True}],
    }

    # Exact CR-03 repro cases.
    f_pwr = check_readback(
        observed, [{"kind": "load", "target": "heater", "power_W": 100}], strict=True
    )
    assert [f["code"] for f in f_pwr] == ["readback-power-mismatch"]

    f_typo = check_readback(
        observed, [{"kind": "load", "target": "heater", "power_w": 100}], strict=True
    )
    assert [f["code"] for f in f_typo] == ["readback-invalid-expectation"]

    f_area = check_readback(
        observed, [{"kind": "load", "target": "heater", "area": 5e-7}], strict=True
    )
    assert [f["code"] for f in f_area] == ["readback-area-mismatch"]

    # Inapplicable key for kind rejected explicitly.
    f_inapp = check_readback(
        observed,
        [{"kind": "load", "target": "heater", "require_split_dofs": True}],
        strict=True,
    )
    assert [f["code"] for f in f_inapp] == ["readback-invalid-expectation"]

    # Exclusive owner check (default) fails when load spans intended + unintended part;
    # member mode explicitly allows subset membership.
    f_excl = check_readback(
        observed, [{"kind": "load", "target": "heater", "owner": "part-A"}], strict=True
    )
    assert [f["code"] for f in f_excl] == ["readback-owner-mismatch"]

    rep_mem = evaluate_readback(
        observed,
        [{"kind": "load", "target": "heater", "owner": "part-A", "owner_mode": "member"}],
        strict=True,
    )
    assert rep_mem["findings"] == []
    assert any(c["check"] == "owner" and c["status"] == "passed" for c in rep_mem["checks"])

    # Existence-only check still succeeds and records 'exists' passed.
    rep_exist = evaluate_readback(
        observed, [{"kind": "contact", "target": "joint"}], strict=True
    )
    assert rep_exist["findings"] == []
    assert rep_exist["checks"] == [
        {"kind": "contact", "target": "joint", "check": "exists", "status": "passed"}
    ]

    # Unavailable field distinguished from mismatch.
    rep_unavail = evaluate_readback(
        observed, [{"kind": "load", "target": "heater", "volume": 1e-4}], strict=True
    )
    assert [f["code"] for f in rep_unavail["findings"]] == ["readback-unavailable"]
    assert any(
        c["check"] == "volume" and c["status"] == "unavailable" for c in rep_unavail["checks"]
    )

    # Explicit override tolerance and near-zero area work as documented.
    f_override = check_readback(
        observed,
        [{"kind": "load", "target": "heater", "area": 5e-7, "area_abs_tol": 1e-5}],
        strict=True,
    )
    assert f_override == []

    # CR-03 follow-up: malformed tolerances (strings, inf, nan, bool, negative, None),
    # explicitly declared null physical expectations, and unbounded/reversed coordinate
    # ranges must all produce structured readback-invalid-expectation findings (never
    # silent pass or unhandled ValueError).
    malformed_cases = [
        {"kind": "load", "target": "heater", "power_W": None},
        {"kind": "load", "target": "heater", "area": None},
        {"kind": "load", "target": "heater", "owner": None},
        {"kind": "load", "target": "heater", "owners": None},
        {"kind": "load", "target": "heater", "owners": []},
        {"kind": "load", "target": "heater", "x": None},
        {"kind": "load", "target": "heater", "x": [None, None]},
        {"kind": "load", "target": "heater", "x": [0.2, 0.1]},
        {"kind": "load", "target": "heater", "min_x": None},
        {"kind": "load", "target": "heater", "basis": None},
        {"kind": "contact", "target": "joint", "require_split_dofs": None},
        {"kind": "contact", "target": "joint", "require_split_dofs": "false"},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": "inf"},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": "bad"},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": float("inf")},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": float("nan")},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": True},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": -1.0},
        {"kind": "load", "target": "heater", "power_W": 100, "power_abs_tol": None},
        {"kind": "load", "target": "heater", "area": 1e-6, "area_abs_tol": "inf"},
        {"kind": "load", "target": "heater", "x": [0.0, 0.1], "length_abs_tol": "bad"},
        {"kind": "load", "target": "heater", "volume": 1e-4, "volume_abs_tol": float("inf")},
        {"kind": "load", "target": "heater", "power_W": 100, "tolerance": None},
        {"kind": "load", "target": "heater", "power_W": 100, "rel_tol": None},
        {"kind": "load", "target": "heater", "power_W": 100, "required": "yes"},
    ]
    for bad_exp in malformed_cases:
        rep = evaluate_readback(observed, [bad_exp], strict=True)
        assert any(
            f["code"] == "readback-invalid-expectation" and f["severity"] == "error"
            for f in rep["findings"]
        ), f"expected invalid-expectation finding for {bad_exp!r}, got {rep!r}"
        assert any(c["status"] == "invalid" for c in rep["checks"]), (
            f"expected invalid check record for {bad_exp!r}, got {rep!r}"
        )
        assert not any(
            c["check"] == "power_W" and c["status"] == "passed" for c in rep["checks"]
        ), f"malformed expectation must never pass power_W: {bad_exp!r}"


# ------------------------------------------------------------------ CR-04


def test_cr04_review_scope_enforced_and_expires_after_engineering_edit() -> None:
    """CR-04: missing revision never matches revision-scoped review; edits expire approvals."""
    # Exact CR-04 reproducer.
    stub = SimpleNamespace(reviews=[{
        "code": "uncovered-exterior",
        "subject": "curve:1",
        "revision": 4,
        "build_id": "abc",
    }])
    assert is_reviewed(stub, "uncovered-exterior", "curve:1", build_id="abc", revision=5) is False
    assert is_reviewed(stub, "uncovered-exterior", "curve:1", build_id="abc") is False
    assert is_reviewed(stub, "uncovered-exterior", "curve:1", revision=4) is False
    assert is_reviewed(stub, "uncovered-exterior", "curve:1", build_id="abc", revision=4) is True

    # Real strict audit: record review, verify it does not invalidate itself, survives
    # save/reload and display-unit edit, then expires after an engineering edit on same build_id!
    model, built, mesh, _, _ = _two_slab_setup(
        t_left=0.1, t_right=0.1, with_contact=False, strict=True, cover_top_bottom=True
    )
    inv = interface_inventory(model, built)
    subj = inv["cross_part"][0]["subject"]
    assert any(i.code == "unreviewed-continuity" for i in validate(model, built, mesh))

    record_review(
        model, "unreviewed-continuity", subj, "Welded continuous joint", build_id=built.build_id
    )
    assert not any(i.code == "unreviewed-continuity" for i in validate(model, built, mesh))

    # Survives save/reopen and pure display-unit edit.
    reloaded = from_json(to_json(model))
    reloaded.display_units.temperature = "degC"
    assert not any(i.code == "unreviewed-continuity" for i in validate(reloaded, built, mesh))

    # Relevant engineering edit on the SAME build_id (changing slab thickness) expires approval!
    reloaded.regions[1].thickness = 0.15
    assert any(i.code == "unreviewed-continuity" for i in validate(reloaded, built, mesh))

    # Explicit unscoped wildcard review opt-in works as documented.
    m_unscoped = deepcopy(model)
    m_unscoped.reviews.clear()
    record_review(m_unscoped, "unreviewed-continuity", "*", "Global weld policy", unscoped=True)
    m_unscoped.regions[1].thickness = 0.15
    assert not any(i.code == "unreviewed-continuity" for i in validate(m_unscoped, built, mesh))

    # Explicit revision-scoped review enforced when validate(..., revision=...) is called.
    m_rev = deepcopy(model)
    m_rev.reviews.clear()
    record_review(
        m_rev,
        "unreviewed-continuity",
        subj,
        "Approved at rev 2",
        build_id=built.build_id,
        revision=2,
    )
    assert not any(
        i.code == "unreviewed-continuity" for i in validate(m_rev, built, mesh, revision=2)
    )
    assert any(i.code == "unreviewed-continuity" for i in validate(m_rev, built, mesh, revision=3))
    assert any(i.code == "unreviewed-continuity" for i in validate(m_rev, built, mesh))


# ------------------------------------------------------------------ CR-06


def test_cr06_restart_segment_provenance_across_multiple_restarts_and_zero_step(
    tmp_path: Path,
) -> None:
    """CR-06: historical steps cite segment A hash/model; restarts, negative idx, 0-step cancel."""
    m_a = api.new_model("planar", name="seg_A")
    api.Geometry(m_a).rectangle(0.0, 0.0, 0.1, 0.05, id="bar")
    b = api.build(m_a)
    api.select_curves(m_a, b, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(m_a, b, "east", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)
    api.assign_region(m_a, "all", material="Copper (pure)", thickness=0.01)
    m_a.initial_condition = InitialCondition("uniform", value=Constant(300.0))
    m_a.bcs = [
        HeatFlow("heater", "west", P=Constant(100.0)),
        FixedTemperature("sink", "east", T=Constant(300.0)),
    ]
    m_a.solution = SolutionSettings(
        kind="transient",
        end_time=100.0,
        initial_dt=50.0,
        auto_timestep=False,
        output="times",
        output_times=[50.0, 100.0],
    )
    mesh = api.mesh(m_a, b)
    h5_path = tmp_path / "restarted.h5"

    # Segment A (steps 0, 1, 2 at 0 s, 50 s, 100 s).
    res_a = api.solve(m_a, mesh, built=b, path=h5_path)
    assert len(res_a.times) == 3
    meas_a_50 = api.measure(res_a, {"quantity": "max_temperature", "time": 50.0})
    meas_a_100 = api.measure(res_a, {"quantity": "max_temperature", "time": 100.0})
    hash_a = meas_a_50["model_hash"]
    assert hash_a == meas_a_100["model_hash"]

    # Attempted restart that writes ZERO steps (reopen + set_status + close with no step
    # appended, plus invalid end_time <= last_time) must NOT overwrite segment A metadata!
    from thermalfea.solver.results_writer import ResultsWriter

    m_zero = deepcopy(m_a)
    m_zero.name = "seg_zero"
    m_zero.bcs[0] = HeatFlow("heater", "west", P=Constant(999.0))
    prob_zero = compile_problem(m_zero, b, mesh)
    with ResultsWriter(h5_path, prob_zero, append=True) as writer:
        writer.set_status("complete")
    with pytest.raises(ModelError):
        api.solve(m_zero, mesh, built=b, path=h5_path, restart=True)
    res_after_zero = Results(h5_path)
    assert len(res_after_zero.times) == 3
    last_meas = api.measure(res_after_zero, {"quantity": "max_temperature", "step": -1})
    assert last_meas["model_hash"] == hash_a

    # Segment B (steps 3, 4 at 150 s, 200 s).
    m_b = deepcopy(m_a)
    m_b.name = "seg_B"
    m_b.bcs[0] = HeatFlow("heater", "west", P=Constant(200.0))
    m_b.solution.end_time = 200.0
    m_b.solution.output_times = [150.0, 200.0]
    api.solve(m_b, mesh, built=b, path=h5_path, restart=True)

    # Segment C — second restart (step 5 at 250 s).
    m_c = deepcopy(m_b)
    m_c.name = "seg_C"
    m_c.bcs[0] = HeatFlow("heater", "west", P=Constant(300.0))
    m_c.solution.end_time = 250.0
    m_c.solution.output_times = [250.0]
    api.solve(m_c, mesh, built=b, path=h5_path, restart=True)

    reopened = Results(h5_path)
    assert len(reopened.times) == 6

    # Step 1 (50 s) & step 2 (last original step, 100 s) -> hash A, exact original values!
    m1 = api.measure(reopened, {"quantity": "max_temperature", "time": 50.0})
    m2 = api.measure(reopened, {"quantity": "max_temperature", "step": 2})
    assert m1["model_hash"] == hash_a
    assert m2["model_hash"] == hash_a
    assert m1["segment"] == "historical"
    assert m1["value_si"] == pytest.approx(meas_a_50["value_si"], rel=0.0, abs=0.0)
    assert m2["value_si"] == pytest.approx(meas_a_100["value_si"], rel=0.0, abs=0.0)

    # Step 3 (first appended step, 150 s) & step 4 (200 s via negative idx -2) -> hash B!
    m3 = api.measure(reopened, {"quantity": "max_temperature", "step": 3})
    m4 = api.measure(reopened, {"quantity": "max_temperature", "step": -2})
    hash_b = m3["model_hash"]
    assert hash_b != hash_a
    assert m4["model_hash"] == hash_b
    assert m3["segment"] == "historical"

    # Step 5 (second restart, negative index -1) -> hash C != hash B != hash A!
    m5 = api.measure(reopened, {"quantity": "max_temperature", "step": -1})
    assert m5["model_hash"] not in (hash_a, hash_b)
    assert m5["segment"] == "current"


# ------------------------------------------------------------------ CR-07


@pytest.mark.parametrize("n_div", [1, 4])
@pytest.mark.parametrize("reverse_order", [False, True])
def test_cr07_contact_physical_endpoint_bounds_not_gauss_points(
    n_div: int, reverse_order: bool
) -> None:
    """CR-07: straight contact [0, 0.1] m reports exact endpoints on coarse/fine/reversed meshes."""
    model, built, mesh, _, _ = _two_slab_setup(
        t_left=0.1,
        t_right=0.1,
        with_contact=True,
        reverse_order=reverse_order,
        n_div=n_div,
    )
    prob = compile_problem(model, built, mesh)
    rb = readback_assignments(prob)
    c = rb["contacts"][0]
    assert c["x_min"] == pytest.approx(0.1, abs=1e-12)
    assert c["x_max"] == pytest.approx(0.1, abs=1e-12)
    assert c["y_min"] == pytest.approx(0.0, abs=1e-12)
    assert c["y_max"] == pytest.approx(0.1, abs=1e-12)
    assert c["area_m2"] == pytest.approx(0.01, rel=1e-12)
    assert c["split_dofs_distinct"] is True
    # Quadrature bounds are retained separately and strictly interior to [0, 0.1].
    qb = c["quadrature_bounds"]
    assert qb["y_min"] > 0.0 and qb["y_max"] < 0.1

    # Exact endpoint expectation passes; shifted physical support fails!
    assert check_readback(
        rb,
        [{
            "kind": "contact",
            "target": "joint_c",
            "min_y": 0.0,
            "max_y": 0.1,
            "area": 0.01,
            "require_split_dofs": True,
        }],
        strict=True,
    ) == []
    bad = check_readback(
        rb,
        [{"kind": "contact", "target": "joint_c", "min_y": 0.02, "max_y": 0.1}],
        strict=True,
    )
    assert [f["code"] for f in bad] == ["readback-location-mismatch"]
