"""M5 verification: interface inventory, directed contact (T06), audit (T07) & readback (T11)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.materials.material import Material
from thermalfea.model import bcs
from thermalfea.model.audit import (
    check_readback,
    coverage_audit,
    interface_inventory,
    readback_assignments,
    record_review,
)
from thermalfea.model.validate import validate
from thermalfea.physics.batches import facet_batches
from thermalfea.physics.surface_loads import HeatFlowTerm
from thermalfea.solver.compile import compile as compile_problem


def _two_slab_contact_model(
    *,
    hot_first: bool = True,
    with_contact: bool = True,
    h_c: float = 1000.0,
    t_hot: float = 0.1,
    t_cold: float = 0.1,
    legacy: bool = False,
    mesh_size: float = 0.005,
    strict: bool = False,
):
    """§8 two-slab benchmark: two 10 mm slabs, k=10 W/(m K), H=0.1 m, T=400/300 K."""
    mat = Material("SlabMat", k=Constant(10.0), rho=Constant(1000.0), cp=Constant(500.0))
    model = api.new_model(name="two-slabs-t06")
    model.strict = strict
    model.materials[mat.name] = mat
    geo = api.Geometry(model)
    if hot_first:
        geo.rectangle(0.0, 0.0, 0.01, 0.1, id="hot_rect")
        geo.rectangle(0.01, 0.0, 0.01, 0.1, id="cold_rect")
    else:
        geo.rectangle(0.01, 0.0, 0.01, 0.1, id="cold_rect")
        geo.rectangle(0.0, 0.0, 0.01, 0.1, id="hot_rect")
    model.mesh_settings.global_size = mesh_size
    built = api.build(model)

    api.select_surfaces(model, built, "hot_dom", where=lambda s: s.center[0] < 0.01)
    api.select_surfaces(model, built, "cold_dom", where=lambda s: s.center[0] > 0.01)
    api.select_curves(model, built, "hot_outer", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "cold_outer", where=lambda c: abs(c.center[0] - 0.02) < 1e-9)
    api.select_curves(model, built, "mid", where=lambda c: abs(c.center[0] - 0.01) < 1e-9)
    api.select_curves(
        model, built, "insul",
        where=lambda c: abs(c.center[1]) < 1e-9 or abs(c.center[1] - 0.1) < 1e-9,
    )

    p_hot = api.create_part(model, "HotSlab", ["hot_dom"])
    p_cold = api.create_part(model, "ColdSlab", ["cold_dom"])
    api.assign_region(model, "hot_dom", material=mat.name, thickness=t_hot)
    api.assign_region(model, "cold_dom", material=mat.name, thickness=t_cold)

    model.bcs += [
        bcs.FixedTemperature("T_hot", "hot_outer", T=Constant(400.0)),
        bcs.FixedTemperature("T_cold", "cold_outer", T=Constant(300.0)),
        bcs.Adiabatic("top_bot_insul", "insul"),
    ]
    if with_contact:
        model.contacts.append(
            bcs.Contact(
                "joint", "mid", Constant(h_c), sides=[p_hot.uid, p_cold.uid], legacy=legacy
            )
        )
    return model, built, p_hot, p_cold


# ------------------------------------------------------------------ T06 & Owner Decision 1


@pytest.mark.parametrize("hot_first", [True, False])
@pytest.mark.parametrize("mesh_size", [0.005, 0.0025])
def test_t06_analytical_slabs_directed_contact_and_independent_balances(
    hot_first: bool, mesh_size: float, tmp_path: Path
) -> None:
    """T06/§8: 333.333333 W directed hot->cold regardless of construction order & refinement."""
    model, built, p_hot, p_cold = _two_slab_contact_model(
        hot_first=hot_first, mesh_size=mesh_size, strict=True
    )
    mesh = api.mesh(model, built)
    res = api.solve(model, mesh, built=built, path=tmp_path / f"slab_{hot_first}_{mesh_size}.h5")

    expected_q = 100.0 / 0.3
    expected_dt = expected_q * 0.1
    q_dir = float(res.term_result("directed_heat:joint")[-1])
    q_hot_outer = float(res.heat_flow("T_hot")[-1])
    q_cold_outer = float(res.heat_flow("T_cold")[-1])

    # Directed transfer is always +333.333333 W from HotSlab to ColdSlab!
    assert q_dir == pytest.approx(expected_q, rel=1e-6)
    # Independent side balances (not merely -q_dir):
    assert q_hot_outer == pytest.approx(expected_q, rel=1e-6)
    assert q_cold_outer == pytest.approx(-expected_q, rel=1e-6)
    assert abs(q_hot_outer - q_dir) / expected_q < 1e-8
    assert abs(q_cold_outer + q_dir) / expected_q < 1e-8
    assert abs(float(res.energy_balance()["relative_imbalance"][-1])) < 1e-8

    # Verify temperature jump at x = 0.01 m across opened nodes.
    t_field = res.temperature(-1)
    on_mid = np.isclose(res.mesh.nodes[:, 0], 0.01, atol=1e-9)
    t_mid = t_field[on_mid]
    jump = float(t_mid.max() - t_mid.min())
    assert jump == pytest.approx(expected_dt, rel=1e-6)


def test_t06_continuity_and_contact_negative_cases(tmp_path: Path) -> None:
    """T06: removing contact yields 500 W & 0 K jump; invalid contacts are rejected."""
    model, built, p_hot, p_cold = _two_slab_contact_model(with_contact=False, strict=False)
    mesh = api.mesh(model, built)
    res = api.solve(model, mesh, built=built, path=tmp_path / "cont.h5")
    assert float(res.heat_flow("T_hot")[-1]) == pytest.approx(500.0, rel=1e-6)
    assert float(res.heat_flow("T_cold")[-1]) == pytest.approx(-500.0, rel=1e-6)
    on_mid = np.isclose(res.mesh.nodes[:, 0], 0.01, atol=1e-9)
    assert float(np.ptp(res.temperature(-1)[on_mid])) < 1e-6

    # Strict mode blocks unreviewed cross-part continuity until reviewed.
    model.strict = True
    issues = validate(model, built, mesh)
    assert any(i.code == "unreviewed-continuity" for i in issues)
    inv = interface_inventory(model, built)
    record_review(
        model, "unreviewed-continuity", inv["cross_part"][0]["subject"],
        "Welded joint modeled as continuous", build_id=built.build_id,
    )
    assert not [i for i in validate(model, built, mesh) if i.severity == "error"]

    # Negative contact cases: h_c <= 0, exterior curve, duplicate contact, wrong sides.
    m_neg, b_neg, ph, pc = _two_slab_contact_model(with_contact=True, h_c=0.0)
    assert any(i.code == "bad-conductance" for i in validate(m_neg, b_neg))

    m_ext, b_ext, ph, pc = _two_slab_contact_model(with_contact=False)
    m_ext.contacts.append(bcs.Contact("ext_c", "hot_outer", Constant(1000.0)))
    assert any(i.code == "contact-not-interface" for i in validate(m_ext, b_ext))

    m_dup, b_dup, ph, pc = _two_slab_contact_model(with_contact=True)
    m_dup.contacts.append(bcs.Contact("joint2", "mid", Constant(500.0), sides=[ph.uid, pc.uid]))
    assert any(i.code == "duplicate-contact" for i in validate(m_dup, b_dup))

    m_side, b_side, ph, pc = _two_slab_contact_model(with_contact=True)
    m_side.contacts[0].sides = [ph.uid, "wrong-part-uid"]
    assert any(i.code == "contact-wrong-sides" for i in validate(m_side, b_side))


def test_owner_decision_1_unequal_thickness_contact_and_continuity(tmp_path: Path) -> None:
    """Decision 1: new/strict unequal contact blocked; migrated legacy warns & reproduces."""
    # New contact with unequal thickness -> blocked!
    m_new, b_new, _, _ = _two_slab_contact_model(t_hot=0.1, t_cold=0.2, legacy=False, strict=False)
    assert any(
        i.code == "unequal-thickness-contact" and i.severity == "error"
        for i in validate(m_new, b_new)
    )

    # Strict mode blocks even legacy unequal contact!
    m_strict, b_strict, _, _ = _two_slab_contact_model(
        t_hot=0.1, t_cold=0.2, legacy=True, strict=True
    )
    assert any(
        i.code == "unequal-thickness-contact" and i.severity == "error"
        for i in validate(m_strict, b_strict)
    )

    # Migrated legacy contact in ordinary mode -> prominent warning & reproduces 400 W / 500 W.
    for hot_first, expected_q in ((True, 400.0), (False, 500.0)):
        m_leg, b_leg, _, _ = _two_slab_contact_model(
            hot_first=hot_first, t_hot=0.1, t_cold=0.2, legacy=True, strict=False
        )
        issues = validate(m_leg, b_leg)
        assert not [i for i in issues if i.severity == "error"]
        assert any(
            i.code == "legacy-unequal-thickness-contact" and i.severity == "warning"
            for i in issues
        )
        mesh = api.mesh(m_leg, b_leg)
        res = api.solve(m_leg, mesh, built=b_leg, path=tmp_path / f"leg_{hot_first}.h5")
        assert float(res.heat_flow("T_hot")[-1]) == pytest.approx(expected_q, rel=1e-5)

    # Continuity with unequal thickness -> warning only.
    m_cont, b_cont, _, _ = _two_slab_contact_model(
        with_contact=False, t_hot=0.1, t_cold=0.2, strict=False
    )
    assert any(
        i.code == "unequal-thickness-continuity" and i.severity == "warning"
        for i in validate(m_cont, b_cont)
    )


# -------------------------------------------------------------- T07 coverage, conflicts & isolation


def test_t07_coverage_strict_additive_conflicts_and_isolated_component() -> None:
    """T07: implicit zero flux vs strict, union area, Decision 3 conflicts & isolation."""
    model, built, p_hot, p_cold = _two_slab_contact_model(with_contact=True, strict=False)
    # Remove explicit Adiabatic insulation from top/bottom edges.
    model.bcs = [bc for bc in model.bcs if not isinstance(bc, bcs.Adiabatic)]
    audit = coverage_audit(model, built)
    assert len(audit["uncovered_exteriors"]) == 4  # 2 top + 2 bottom edges
    assert audit["global"]["implicit_zero_flux_area_m2"] == pytest.approx(0.004, rel=1e-12)
    # Ordinary mode allows implicit zero flux.
    assert not [i for i in validate(model, built) if i.severity == "error"]

    # Strict mode blocks uncovered positive-area exteriors with curve & area evidence.
    model.strict = True
    strict_issues = validate(model, built)
    uncovered_errs = [i for i in strict_issues if i.code == "uncovered-exterior"]
    assert len(uncovered_errs) == 4
    assert all(
        i.unit == "m^2" and i.observed == pytest.approx(0.001, rel=1e-12)
        for i in uncovered_errs
    )

    # Restore explicit insulation -> strict mode passes cleanly!
    model.bcs.append(bcs.Adiabatic("top_bot_insul", "insul"))
    assert not [i for i in validate(model, built) if i.severity == "error"]

    # Additive overlap: add HeatFlux + Convection on hot_outer -> counted ONCE in union area!
    model.bcs.append(bcs.HeatFlux("extra_flux", "hot_outer", q=Constant(100.0)))
    audit_add = coverage_audit(model, built)
    assert len(audit_add["additive_overlaps"]) == 1
    assert audit_add["global"]["loaded_area_m2"] == pytest.approx(0.02, rel=1e-12)

    # Owner Decision 3: conflicting FixedTemperature on intersecting curve at shared corner.
    model.bcs.append(bcs.FixedTemperature("conflict_T", "insul", T=Constant(350.0)))
    mesh = api.mesh(model, built)
    model.strict = False
    ord_issues = validate(model, built, mesh)
    assert any(
        i.code == "conflicting-fixed-temperature" and i.severity == "warning"
        for i in ord_issues
    )
    model.strict = True
    str_issues = validate(model, built, mesh)
    assert any(
        i.code == "conflicting-fixed-temperature" and i.severity == "error"
        for i in str_issues
    )

    # Isolated second steady component without temperature reference -> unanchored-component error!
    iso = api.new_model(name="isolated")
    geo = api.Geometry(iso)
    geo.rectangle(0.0, 0.0, 0.1, 0.1, id="anchored_box")
    geo.rectangle(0.5, 0.0, 0.1, 0.1, id="floating_box")
    b_iso = api.build(iso)
    api.select_surfaces(iso, b_iso, "s1", where=lambda s: s.center[0] < 0.2)
    api.select_surfaces(iso, b_iso, "s2", where=lambda s: s.center[0] > 0.3)
    api.select_curves(iso, b_iso, "west", where=lambda c: abs(c.center[0]) < 1e-9)
    api.assign_region(iso, "s1", material="Copper (pure)", thickness=0.01)
    api.assign_region(iso, "s2", material="Copper (pure)", thickness=0.01)
    iso.bcs.append(bcs.FixedTemperature("ref", "west", T=Constant(300.0)))
    iso_issues = validate(iso, b_iso)
    assert any(i.code == "unanchored-component" and i.severity == "error" for i in iso_issues)


# -------------------------------------------------------------- T11 compiled assignment readback


def _t11_symmetric_rectangle(*, heater_on_right: bool = False):
    model = api.new_model(name="t11-symmetric")
    api.Geometry(model).rectangle(0.0, 0.0, 0.1, 0.1, id="rect")
    model.mesh_settings.global_size = 0.025
    built = api.build(model)
    part = api.create_part(model, "Block", ["all"])
    api.assign_region(model, "all", material="Copper (pure)", thickness=0.01)
    api.select_curves(model, built, "bottom", where=lambda c: abs(c.center[1]) < 1e-9)
    api.select_curves(model, built, "top", where=lambda c: abs(c.center[1] - 0.1) < 1e-9)
    api.select_curves(model, built, "left", where=lambda c: abs(c.center[0]) < 1e-9)
    api.select_curves(model, built, "right", where=lambda c: abs(c.center[0] - 0.1) < 1e-9)

    heater_sel = "right" if heater_on_right else "left"
    other_sel = "left" if heater_on_right else "right"
    model.bcs += [
        bcs.FixedTemperature("sink", "bottom", T=Constant(300.0)),
        bcs.Adiabatic("top_insul", "top"),
        bcs.Adiabatic("other_insul", other_sel),
        bcs.HeatFlow("heater", heater_sel, P=Constant(50.0)),
    ]
    # Independent readback expectation: heater MUST be on Block at x = 0.0 m with 50 W!
    model.expectations.append({
        "kind": "load",
        "target": "heater",
        "owner": part.uid,
        "min_x": 0.0,
        "max_x": 0.0,
        "area": 0.001,
        "power_W": 50.0,
        "required": True,
    })
    return model, built, part


def test_t11_readback_catches_misbound_side_and_corrupted_facet_mapping(tmp_path: Path) -> None:
    """T11/F25: catch wrong selection AND corrupted compiled facets despite symmetry."""
    # 1. Valid left heater passes readback & solves.
    m_good, b_good, _ = _t11_symmetric_rectangle(heater_on_right=False)
    m_good.strict = True
    mesh_good = api.mesh(m_good, b_good)
    res_good = api.solve(m_good, mesh_good, built=b_good, path=tmp_path / "good.h5")
    peak_good = float(res_good.temperature(-1).max())

    # 2. Fault 1: heater bound to right side (x=0.1).
    # Diagnostic solve (without expectations) has identical peak & energy closure by symmetry!
    m_bad, b_bad, _ = _t11_symmetric_rectangle(heater_on_right=True)
    mesh_bad = api.mesh(m_bad, b_bad)
    saved_exp = list(m_bad.expectations)
    m_bad.expectations.clear()
    res_bad_diag = api.solve(m_bad, mesh_bad, built=b_bad, path=tmp_path / "bad_diag.h5")
    assert float(res_bad_diag.temperature(-1).max()) == pytest.approx(peak_good, rel=1e-5)
    assert abs(float(res_bad_diag.energy_balance()["relative_imbalance"][-1])) < 1e-8

    # With strict expectation enabled, api.solve MUST block before execution!
    m_bad.expectations = saved_exp
    m_bad.strict = True
    with pytest.raises(ModelError, match="readback"):
        api.solve(m_bad, mesh_bad, built=b_bad, path=tmp_path / "bad_strict.h5")

    # 3. Fault 2: correct geometric selection ("left"), then corrupt compiled facet mapping!
    problem = compile_problem(m_good, b_good, mesh_good)
    heater_term = next(t for t in problem.terms if isinstance(t, HeatFlowTerm))
    # Swap the compiled facet batches behind the scenes to the right edge tags!
    right_tags = m_good.selections["right"].tags
    heater_term._batches = facet_batches(problem, right_tags)
    # Selection STILL says "left" at x=0, but compiled readback inspects actual facet coordinates!
    rb = readback_assignments(problem)
    findings = check_readback(rb, m_good.expectations, strict=True)
    assert any(
        f["code"] == "readback-location-mismatch" and f["severity"] == "error"
        for f in findings
    )
