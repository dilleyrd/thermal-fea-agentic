"""Headless result views (3C) checked on small solved models against hand values."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.units import UnitSettings
from thermalfea.model.bcs import Contact, Convection, FixedTemperature, Stream
from thermalfea.model.settings import SolutionSettings
from thermalfea.study import native_results as nr

TOL = 1e-9
L, H, HC, HOT, COLD = 0.1, 0.1, 500.0, 400.0, 300.0


def _at(axis: int, value: float):
    return lambda c: abs(c.center[axis] - value) < TOL


def slab(tmp_path, *, name="slab", hot=HOT, order=1, shape="tri", transient=False,
         contact=True):
    """Two L x H copper plates side by side, contact between them, fixed end temperatures."""
    model = api.new_model(name=name)
    geo = api.Geometry(model)
    geo.rectangle(0.0, 0.0, L, H, id="left_plate")
    geo.rectangle(L, 0.0, L, H, id="right_plate")
    model.mesh_settings.global_size = 0.025
    model.mesh_settings.order = order
    model.mesh_settings.element_shape = shape
    built = api.build(model)
    api.select_surfaces(model, built, "a", where=lambda s: s.center[0] < L)
    api.select_surfaces(model, built, "b", where=lambda s: s.center[0] > L)
    api.select_curves(model, built, "left", where=_at(0, 0.0))
    api.select_curves(model, built, "joint", where=_at(0, L))
    api.select_curves(model, built, "right", where=_at(0, 2 * L))
    api.assign_region(model, "a", "Copper (pure)")
    api.assign_region(model, "b", "Copper (pure)")
    if contact:
        model.contacts.append(Contact("gap", "joint", conductance=HC))
    model.bcs.append(FixedTemperature("hot", "left", T=hot))
    model.bcs.append(FixedTemperature("cold", "right", T=COLD))
    if transient:
        model.solution = SolutionSettings(
            kind="transient", end_time=40.0, initial_dt=10.0, auto_timestep=False
        )
    return api.solve(model, api.mesh(model, built), built=built, path=tmp_path / f"{name}.h5")


def exact(res, hot=HOT):
    """Series resistance: heat flux, heat rate and the two interface temperatures."""
    k = res.model.materials["Copper (pure)"].k()
    q = (hot - COLD) / (2 * L / k + 1 / HC)
    return q, q * H * 1.0, hot - q * L / k, COLD + q * L / k


@pytest.fixture(scope="module")
def steady(tmp_path_factory):
    return slab(tmp_path_factory.mktemp("s"))


def test_info_and_json(steady):
    out = nr.info(steady)
    json.dumps(out, allow_nan=False)
    assert out["kind"] == "steady" and out["n_steps"] == 1 and not out["axisymmetric"]
    assert out["cell_families"] == {"T3": out["n_elements"]}
    assert {p["name"] for p in out["parts"]} == {"a", "b"}
    assert [c["name"] for c in out["contacts"]] == ["gap"]


def test_field_keeps_both_contact_temperatures(steady):
    _, _, Ta, Tb = exact(steady)
    out = nr.field(steady)
    json.dumps(out, allow_nan=False)
    assert out["values_at"] == "node" and out["min"] == pytest.approx(COLD)
    nodes, values = np.array(out["nodes"]), np.array(out["values"])
    at_joint = values[np.abs(nodes[:, 0] - L) < TOL]
    assert at_joint.min() == pytest.approx(Tb) and at_joint.max() == pytest.approx(Ta)
    assert len(out["triangle_part"]) == len(out["triangles"])
    q, *_ = exact(steady)
    for averaging in ("nodal", "element"):
        flux = nr.field(steady, "flux_x", averaging=averaging)
        assert flux["values_at"] == "corner"
        assert len(flux["values"]) == 3 * len(flux["triangles"])
        np.testing.assert_allclose(flux["values"], q, rtol=1e-6)
    one = nr.field(steady, parts=["b"])
    assert [p["name"] for p in one["parts"]] == ["b"] and one["max"] == pytest.approx(Tb)


def test_display_units(steady):
    units = UnitSettings(temperature="degC", length="mm", power="kW")
    assert nr.field(steady, units=units)["min"] == pytest.approx(COLD - 273.15)
    _, Q, *_ = exact(steady)
    flows = {f["name"]: f for f in nr.heat_flows(steady, units=units)["flows"]}
    assert flows["hot"]["value_W"] == pytest.approx(Q)
    assert flows["hot"]["value"] == pytest.approx(Q / 1000)
    assert flows["cold"]["value_W"] == pytest.approx(-Q)


def test_probe_sides_and_refusal(steady):
    q, _, Ta, Tb = exact(steady)
    out = nr.probe(steady, None, L, 0.05, ["temperature", "flux_x"])
    values = {s["part_name"]: s["values"] for s in out["sides"]}
    assert out["interface"] and set(values) == {"a", "b"}
    assert values["a"]["temperature"]["value"] == pytest.approx(Ta)
    assert values["b"]["temperature"]["value"] == pytest.approx(Tb)
    assert values["b"]["flux_x"]["value"] == pytest.approx(q)
    mid = nr.probe(steady, None, L / 2, 0.05)
    assert not mid["interface"]
    assert mid["sides"][0]["values"]["temperature"]["value"] == pytest.approx((HOT + Ta) / 2)
    with pytest.raises(ModelError, match="outside"):
        nr.probe(steady, None, 1.0, 1.0)
    node = nr.nodal_probe(steady, None, 0)
    assert node["sides"][0]["values"]["flux_x"]["value"] == pytest.approx(q)


def test_contacts_energy_and_vectors(steady):
    q, Q, Ta, Tb = exact(steady)
    gap = nr.contacts(steady)["contacts"][0]
    assert abs(gap["heat"]["value"]) == pytest.approx(Q)
    means = {s["part_name"]: s["mean"]["value"] for s in gap["sides"]}
    assert means == pytest.approx({"a": Ta, "b": Tb})
    assert "positive from" in gap["convention"]
    terms = nr.energy(steady)["terms"]
    assert terms["heat_in"]["value"] == pytest.approx(Q)
    assert terms["imbalance"]["value"] == pytest.approx(0.0, abs=1e-6)
    arrows = nr.vectors(steady, max_arrows=10)
    assert arrows["simplified"] and len(arrows["q"]) <= 10 < arrows["total"]
    np.testing.assert_allclose(arrows["magnitude"], q, rtol=1e-6)


def test_paths(steady):
    q, _, Ta, _ = exact(steady)
    k = steady.model.materials["Copper (pure)"].k()
    out = nr.path(steady, None, {"points": [[0, 0.05], [0.3, 0.05]], "samples": 31})
    values = out["series"][0]["values"]
    assert values[5] == pytest.approx(HOT - q * 0.05 / k)
    assert values[-1] is None and out["gaps"] == [[21, 30]]
    assert out["s_m"][-1] == pytest.approx(0.3)
    assert [p["index"] for p in out["interface_points"]] == [10]
    spec = {"kind": "boundaries", "selection": "joint", "axis": "y"}
    with pytest.raises(ModelError, match="side"):
        nr.path(steady, None, spec)
    along = nr.path(steady, None, {**spec, "side": "a"})
    assert along["s_m"][-1] == pytest.approx(H) and along["x"][-1] == pytest.approx(H)
    np.testing.assert_allclose(along["series"][0]["values"], Ta)


def test_compare(steady, tmp_path):
    other = slab(tmp_path, name="hotter", hot=420.0)
    _, Q, *_ = exact(steady)
    _, Q2, *_ = exact(other, 420.0)
    out = nr.compare(steady, other, probes=[(0.0, 0.05), (1.0, 1.0)], loads=["hot", "nope"],
                     units=UnitSettings(temperature="degC"))
    assert out["compatible"]
    assert out["probes"][0]["delta"] == pytest.approx(20.0)
    assert out["probes"][1]["delta"] is None and "outside" in out["probes"][1]["reason"]
    assert out["loads"][0]["delta"] == pytest.approx(Q2 - Q)
    assert out["loads"][1]["delta"] is None
    assert out["max"]["delta"] == pytest.approx(20.0)


def test_transient_history_and_time_basis(steady, tmp_path):
    res = slab(tmp_path, name="transient", transient=True)
    energy = nr.history(res, {"type": "energy"})
    assert energy["times_s"][-1] == pytest.approx(40.0) and len(energy["times_s"]) > 2
    # the initial state has no balance: it is reported as null, never NaN
    columns = {s["name"]: np.array(s["values"], dtype=float) for s in energy["series"]}
    np.testing.assert_allclose(
        columns["imbalance"][1:], (columns["net"] - columns["stored_rate"])[1:], atol=1e-6
    )
    point = nr.history(res, {"type": "point", "x_m": 0.0, "y_m": 0.05})
    assert point["series"][0]["values"][-1] == pytest.approx(HOT)
    assert nr.history(res, {"type": "contact"})["series"][0]["values"]
    assert nr.history(res, {"type": "heat_flow"})["series"]
    assert len(nr.path(res, [0, -1], {"points": [[0, 0.05], [0.2, 0.05]]})["series"]) == 2
    out = nr.compare(steady, res, loads=["hot"])
    assert not out["compatible"] and out["loads"][0]["delta"] is None
    assert "time bases" in out["reason"]


@pytest.mark.parametrize(
    ("order", "shape", "family"), [(2, "tri", "T6"), (1, "quad", "Q4"), (2, "quad", "Q8")]
)
def test_element_families(tmp_path, order, shape, family):
    res = slab(tmp_path, name=family, order=order, shape=shape, contact=False)
    mesh = nr.mesh_arrays(res.mesh)
    json.dumps(mesh, allow_nan=False)
    assert family in mesh["counts"]
    corners = 3 if family.startswith("T") else 4
    first = mesh["family"].index(family)
    assert len(mesh["outlines"][first]) == corners * order + 1
    assert mesh["worst"]["min_angle_deg"]["value"] > 0
    assert len(mesh["triangle_element"]) == len(mesh["triangles"])
    out = nr.field(res)
    nodes, values = np.array(out["nodes"]), np.array(out["values"])
    np.testing.assert_allclose(values, HOT - (HOT - COLD) * nodes[:, 0] / (2 * L), rtol=1e-8)
    probe = nr.probe(res, None, 0.033, 0.041)
    assert probe["sides"][0]["values"]["temperature"]["value"] == pytest.approx(
        HOT - (HOT - COLD) * 0.033 / (2 * L)
    )


def test_axisymmetric_annulus(tmp_path):
    a, b, h = 0.02, 0.05, 0.03
    model = api.new_model("axisymmetric", name="annulus")
    api.Geometry(model).rectangle(a, 0.0, b - a, h)
    model.mesh_settings.global_size = 0.002
    model.mesh_settings.order = 2
    built = api.build(model)
    api.select_curves(model, built, "inner", where=_at(0, a))
    api.select_curves(model, built, "outer", where=_at(0, b))
    api.assign_region(model, "all", "Copper (pure)")
    model.bcs.append(FixedTemperature("in", "inner", T=HOT))
    model.bcs.append(Convection("out", "outer", h=100.0, T_inf=COLD))
    res = api.solve(model, api.mesh(model, built), built=built, path=tmp_path / "a.h5")
    k = model.materials["Copper (pure)"].k()
    R = math.log(b / a) / (2 * math.pi * k * h) + 1 / (100.0 * 2 * math.pi * b * h)
    Q = (HOT - COLD) / R
    film = nr.films(res)["films"][0]
    assert film["h"]["value"] == 100.0 and film["heat"]["value"] == pytest.approx(-Q, rel=1e-5)
    wall = COLD + Q / (100.0 * 2 * math.pi * b * h)
    assert film["wall_temperature"]["value"] == pytest.approx(wall, rel=1e-6)
    r = 0.031
    got = nr.probe(res, None, r, 0.011)["sides"][0]["values"]["temperature"]["value"]
    assert got == pytest.approx(HOT - Q * math.log(r / a) / (2 * math.pi * k * h), rel=1e-6)
    assert nr.info(res)["axisymmetric"]
    assert nr.path(res, None, {"points": [[a, 0.01], [b, 0.01]], "axis": "x"})["axis_label"] == "r"


def test_stream(tmp_path):
    model = api.new_model(name="cooled")
    api.Geometry(model).rectangle(0.0, 0.0, 1.0, 0.05)
    model.mesh_settings.global_size = 0.025
    built = api.build(model)
    api.select_curves(model, built, "top", where=_at(1, 0.05))
    api.select_curves(model, built, "bottom", where=_at(1, 0.0))
    api.assign_region(model, "all", "Copper (pure)")
    model.bcs.append(FixedTemperature("hot", "top", T=350.0))
    model.streams.append(Stream(
        name="coolant", fluid="Water", mode="in_plane", walls=["bottom"], flow_area=1e-4,
        wetted_perimeter=0.04, cross_section="circular", T_inlet=300.0, mass_flow=0.25,
        path=[(0.0, 0.0), (1.0, 0.0)],
    ))
    res = api.solve(model, api.mesh(model, built), built=built, path=tmp_path / "c.h5")
    row = nr.streams(res)["streams"][0]
    assert row["mass_flow"]["value"] == pytest.approx(0.25)
    assert row["T_out"]["value"] > row["T_in"]["value"] == pytest.approx(300.0)
    q_hot = float(res.heat_flow("hot")[-1])
    assert row["heat"]["value"] == pytest.approx(q_hot, rel=1e-6)
    curves = nr.stream_curves(res, "coolant")
    assert curves["fluid"]["T"][0] == pytest.approx(300.0)
    assert curves["fluid"]["T"][-1] == pytest.approx(row["T_out"]["value"])
    assert nr.films(res)["films"][0]["type"] == "Stream"
    assert nr.history(res, {"type": "stream", "name": "coolant"})["series"]
    assert nr.network(res)["branches"] == []
    json.dumps([nr.info(res), nr.heat_flows(res), nr.energy(res)], allow_nan=False)
