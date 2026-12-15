"""Specification 02 §1 entry contract, demonstrated through the public ``thermalfea.api`` only.

Each test is one row of the entry-contract table. The Spec 01 T01-T12 and CR-01-CR-07
regressions are run separately (see docs/qualification/entry-checks.md).
"""

from __future__ import annotations

import importlib.util
import math
import sys
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant
from thermalfea.materials.material import Material
from thermalfea.model import bcs

REPO = Path(__file__).resolve().parents[2]


def _example(rel: str, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _two_slabs(contact: bool) -> tuple[Any, Any, Any, Any]:
    mat = Material("SlabMat", k=Constant(10.0), rho=Constant(1000.0), cp=Constant(500.0))
    model = api.new_model(name="entry-slabs")
    model.materials[mat.name] = mat
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, 0.01, 0.1, id="hot_rect")
    geo.rectangle(0.01, 0.0, 0.01, 0.1, id="cold_rect")
    model.mesh_settings.global_size = 0.005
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
    hot = api.create_part(model, "HotSlab", ["hot_dom"])
    cold = api.create_part(model, "ColdSlab", ["cold_dom"])
    api.assign_region(model, "hot_dom", material=mat.name, thickness=0.1)
    api.assign_region(model, "cold_dom", material=mat.name, thickness=0.1)
    model.bcs += [
        bcs.FixedTemperature("T_hot", "hot_outer", T=Constant(400.0)),
        bcs.FixedTemperature("T_cold", "cold_outer", T=Constant(300.0)),
        bcs.Adiabatic("insulated", "insul"),
    ]
    if contact:
        model.contacts.append(
            bcs.Contact("joint", "mid", Constant(1000.0), sides=[hot.uid, cold.uid])
        )
    return model, built, hot, cold


def test_f01_f10_wall_by_role_resolves_after_split_with_physical_area() -> None:
    study = _example("examples/oil_cooler/associative_study.py", "entry_cooler")
    for split, members in ((False, 1), (True, 2)):
        model = study.build_cooler_template_model(split_axial=split)
        built = api.build(model)
        res = api.resolve_case(model, built, apply=True)
        assert res.ok
        tube = next(p for p in model.parts if p.name == "Copper Tube")
        # identified by engineering role (owner + exterior + radius), not by tag
        assert model.selections["water_wall"].recipe["owner"] == tube.uid
        tags = res.selections["water_wall"]["tags"]
        assert len(tags) == members  # highlight handles
        preview = api.preview_selection(model, built, "water_wall")
        assert preview["owner_names"] == ["Copper Tube"]
        assert preview["physical_area"]["unit"] == "m^2"
        expected = math.pi * 0.0127 * 2.0
        assert math.isclose(preview["physical_area"]["value"], expected, rel_tol=1e-9)
        assert all(check["passed"] for check in preview["checks"])


def test_f11_f15_shared_interface_vs_contact_and_uncovered_exterior() -> None:
    m_contact, b_contact, _, _ = _two_slabs(contact=True)
    m_shared, b_shared, _, _ = _two_slabs(contact=False)
    inv_c = api.interface_inventory(m_contact, b_contact)["interfaces"]
    inv_s = api.interface_inventory(m_shared, b_shared)["interfaces"]
    assert [i["treatment"] for i in inv_c] == ["contact"]
    assert [i["treatment"] for i in inv_s] == ["continuity"]
    assert inv_c[0]["sides"][0]["area"] == pytest.approx(0.01, rel=1e-12)
    assert any(i.get("contacts") for i in inv_c)
    assert not any(i.get("contacts") for i in inv_s)
    # remove the insulation: the audit locates the uncovered exterior with stable subjects
    m_shared.bcs = [bc for bc in m_shared.bcs if bc.name != "insulated"]
    audit = api.coverage_audit(m_shared, b_shared)
    assert audit["uncovered_exteriors"]
    assert audit["global"]["implicit_zero_flux_area_m2"] == pytest.approx(2 * 0.02 * 0.1)


def test_f16_f19_independent_cooler_case_resolves_derived_quantities(tmp_path: Path) -> None:
    study = _example("examples/oil_cooler/associative_study.py", "entry_cooler2")
    template = tmp_path / "cooler.tfea-template"
    api.save_template(study.build_cooler_template_model(), template, version="1.0.0")
    case = api.instantiate_template(template, {"D_o": 14.0}, name="OD 14 mm")
    nominal = api.instantiate_template(template, name="nominal")
    p14 = api.evaluate_parameters(case)
    p0 = api.evaluate_parameters(nominal)
    assert p0["D_h_ann"] == pytest.approx(0.0073, rel=1e-9)
    assert p14["D_h_ann"] == pytest.approx(0.0060, rel=1e-9)
    assert p14["area_outer"] == pytest.approx(0.08796459, rel=1e-7)
    assert p0["area_outer"] == pytest.approx(0.07979645, rel=1e-7)
    # independent instance: the nominal case is untouched and has distinct identities
    assert case.parts[0].uid != nominal.parts[0].uid


def test_f25_f26_wrong_equal_area_heater_detected_and_criteria_independent(
    tmp_path: Path,
) -> None:
    m5 = _example("tests/unit/test_m5_audit_and_readback.py", "entry_m5")
    bad, b_bad, _ = m5._t11_symmetric_rectangle(heater_on_right=True)
    bad.strict = True
    with pytest.raises(ModelError, match="readback"):
        api.solve(bad, api.mesh(bad, b_bad), built=b_bad, path=tmp_path / "bad.h5")

    model, built, _, _ = _two_slabs(contact=True)
    model.requests = [
        {"name": "q", "quantity": "contact_heat", "source": "joint"},
        {"name": "tmax", "quantity": "max_temperature", "selection": "all"},
    ]
    criteria = [
        {"name": "q_ref", "request": "q", "operator": "==", "limit": 1000.0 / 3.0,
         "tolerance": 1e-6, "unit": "W", "reference_type": "analytical"},
        {"name": "tmax_cap", "request": "tmax", "operator": "<=", "limit": 390.0, "unit": "K"},
    ]
    res = api.solve(model, api.mesh(model, built), built=built, path=tmp_path / "ok.h5")
    out = api.evaluate_criteria(res, model.requests, criteria, run_id=res.run_id)
    by = {c["name"]: c for c in out["required"]}
    assert by["q_ref"]["status"] == "passed"
    assert by["tmax_cap"]["status"] == "failed"  # 400 K boundary exceeds the 390 K cap
    assert out["status"] == "failed"


def test_f20_f24_preview_cancel_stale_variant_own_mesh_and_reopen(tmp_path: Path) -> None:
    model, built, _, _ = _two_slabs(contact=True)
    base = tmp_path / "base.tfea"
    api.save(model, base)
    rev = 4
    preview = api.preview_edit(
        model, lambda m: setattr(m.contacts[0], "conductance", Constant(100.0)),
        base_revision=rev, description="joint 100",
    )
    assert preview.changed and preview.impact is not None
    # cancel: nothing applied
    assert model.contacts[0].conductance(0.0) == pytest.approx(1000.0)
    # a manual edit makes the preview stale
    with pytest.raises(ModelError, match="stale"):
        api.commit_preview(model, preview, current_revision=rev + 1)
    # solve a variant on its own mesh and query it there
    variant = api.load(base)
    variant.contacts[0].conductance = Constant(100.0)
    vb = api.build(variant)
    vres = api.solve(variant, api.mesh(variant, vb), built=vb, path=tmp_path / "var.h5")
    q = api.measure(vres, {"quantity": "contact_heat", "source": "joint"}, run_id=vres.run_id)
    r_area = 0.01 / 10.0 + 1.0 / 100.0 + 0.01 / 10.0  # series resistance x area [K m^2/W]
    assert q["value_si"] == pytest.approx(0.01 * 100.0 / r_area, rel=1e-6)
    # reopen the baseline, unchanged
    reopened = api.load(base)
    assert reopened.contacts[0].conductance(0.0) == pytest.approx(1000.0)
