"""Workbench reference tools: libraries, correlations, calculator and units."""

from __future__ import annotations

import json

import pytest

from thermalfea.convection.correlations import CORRELATIONS
from thermalfea.core.errors import ModelError
from thermalfea.core.units import PRESETS, QUANTITIES, UnitSettings
from thermalfea.materials import library
from thermalfea.materials.material import Material
from thermalfea.model.bcs import Convection, CorrelationConvection
from thermalfea.study import native_tools as tools


@pytest.fixture(autouse=True)
def _private_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))


def _spec(**extra):
    return {
        "correlation": "vplate_natural",
        "fluid": "Air",
        "T_surface": {"value": 80, "unit": "degC"},
        "T_inf": "20 degC",
        "inputs": {"length": {"value": 300, "unit": "mm"}},
        **extra,
    }


def test_libraries_are_complete_and_finite(tmp_path):
    materials = tools.materials_library(UnitSettings.preset("US customary"))
    names = {m["name"] for m in materials["materials"]}
    assert names == set(library.solids())
    assert all(m["reference"] for m in materials["materials"])
    fluids = tools.fluids_library()
    air = next(f for f in fluids["fluids"] if f["name"] == "Air")
    curve = air["properties"]["k"]["curve"]
    assert curve["T_K"][0] == air["range_K"][0] and len(curve["value"]) == len(curve["T_K"])
    json.dumps([materials, fluids], allow_nan=False)


def test_user_material_with_table_has_a_curve(tmp_path):
    k = {"type": "table", "variable": "T", "xs": [300, 500], "ys": [10, 20]}
    mine = Material.from_json({"name": "Mine", "k": k, "rho": 1.0, "cp": 2.0})
    path = tmp_path / "lib.json"
    library.save_user_library({"Mine": mine}, {}, path)
    entry = tools.materials_library(user_path=path)["materials"][-1]
    assert entry["library"] == "user" and entry["range_K"] == [300.0, 500.0]
    assert entry["properties"]["k"]["curve"]["si"] == [10.0, 20.0]


def test_correlations_cover_the_registry():
    listed = tools.correlations()["correlations"]
    assert [c["id"] for c in listed] == list(CORRELATIONS)
    for entry in listed:
        assert entry["geometry_sketch"] and entry["inputs"] and entry["formula"]
    json.dumps(listed, allow_nan=False)


def test_htc_and_as_load_build_native_loads():
    spec = _spec()
    result = tools.htc(spec)
    assert result["h_W_per_m2K"] > 0 and result["T_film_K"] == pytest.approx(323.15)
    load = tools.as_load(spec, result, selection="hot")
    fields = load["fields"]
    assert load["type"] == "correlation_convection"
    assert fields["char_length"] == {"value": 0.3, "unit": "m"}
    CorrelationConvection(
        "c", "hot", fields["correlation"], fields["fluid"], fields["T_inf"]["value"],
        char_length=fields["char_length"]["value"], params=fields["params"],
    )
    fixed = tools.as_load(spec, result, load_type="convection")
    Convection("c", "hot", fixed["fields"]["h"]["value"], fixed["fields"]["T_inf"]["value"])
    assert fixed["warnings"]


def test_htc_angle_in_radians_and_extra_params():
    spec = _spec(correlation="inclined_natural")
    spec["inputs"]["theta_deg"] = {"value": 0.5, "unit": "rad"}
    result = tools.htc(spec)
    assert result["inputs_si"]["theta_deg"] == pytest.approx(28.6479, rel=1e-4)
    assert "theta_deg" in tools.as_load(spec, result)["fields"]["params"]


def test_duct_becomes_a_fixed_coefficient_only():
    spec = _spec(correlation="duct_internal", fluid="Water")
    spec["inputs"] = {"mass_flow": "0.1 kg/s", "area": "100 mm^2",
                      "wetted_perimeter": "40 mm"}  # fmt: skip
    result = tools.htc(spec)
    assert tools.as_load(spec, result)["type"] == "convection"
    with pytest.raises(ModelError, match="stream"):
        tools.as_load(spec, result, load_type="correlation_convection")


@pytest.mark.parametrize(
    "change, message",
    [
        ({"T_surface": 300}, "unit"),
        ({"correlation": "nope"}, "unknown correlation"),
        ({"inputs": {"length": {"value": 1, "unit": "kg"}}}, "unit"),
        ({"inputs": {}}, "length"),
        ({"T_inf": None}, "T_inf"),
    ],
)
def test_htc_refuses_bad_input(change, message):
    with pytest.raises(ModelError, match=message):
        tools.htc(_spec(**change))


def test_units_info_and_convert():
    info = tools.units_info(UnitSettings.preset("SI (mm)"))
    assert info["preset"] == "SI (mm)" and info["custom_overrides"] == {}
    custom = tools.units_info(UnitSettings(length="mm"))
    assert custom["preset"] is None and custom["custom_overrides"] == {"length": "mm"}
    assert set(info["presets"]) == set(PRESETS)
    assert [q["quantity"] for q in info["quantities"]] == list(QUANTITIES)
    assert tools.convert(100, "temperature", "°C", "K")["value"] == pytest.approx(373.15)
    delta = tools.convert(9, "temperature", "degF", "K", difference=True)
    assert delta["value"] == pytest.approx(5.0)
    with pytest.raises(ModelError):
        tools.convert(1, "length", "s", "m")
