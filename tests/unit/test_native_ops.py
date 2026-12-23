"""3C typed operations: each operation has an accepted and a refused case (offline)."""

from __future__ import annotations

import builtins
import math
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.model import geometry_ops
from thermalfea.model.model import Model
from thermalfea.model.serialize import to_json
from thermalfea.study import native_ops, native_view
from thermalfea.study.native_draft import NativeDraft


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def mm(v: float) -> dict[str, Any]:
    return {"value": v, "unit": "mm"}


def K(v: float) -> dict[str, Any]:
    return {"value": v, "unit": "K"}


def q(v: float, unit: str) -> dict[str, Any]:
    return {"value": v, "unit": unit}


def rect(name: str, x: float, y: float = 0, w: float = 50, h: float = 40) -> dict[str, Any]:
    return {"op": "add_geometry", "kind": "rectangle", "id": name,
            "fields": {"x": mm(x), "y": mm(y), "width": mm(w), "height": mm(h)}}


def side(part: str, x: float) -> dict[str, Any]:
    return {"part": part, "status": "exterior", "x": [x, x], "unit": "mm"}


HOT = side("Left part", 0)
COLD = side("Right part", 100)

BASE: list[dict[str, Any]] = [
    rect("left", 0), rect("right", 50),
    {"op": "add_material", "name": "Solid", "fields": {"k": q(50, "W/(m K)")}},
    {"op": "add_part", "name": "Left part", "target": {"geometry": ["left"]},
     "material": "Solid", "thickness": mm(10)},
    {"op": "add_part", "name": "Right part", "target": {"geometry": ["right"]},
     "material": "Solid", "thickness": mm(10)},
    {"op": "add_load", "kind": "fixed_temperature", "name": "Hot side", "target": HOT,
     "fields": {"T": K(400)}},
    {"op": "set_mesh", "fields": {"global_size": mm(10)}},
]
CONTACT = {"op": "add_contact", "name": "Joint",
           "target": {"between": ["Left part", "Right part"]},
           "conductance": q(1000, "W/(m^2 K)")}
STREAM = {"op": "add_stream", "name": "Coolant", "fields": {
    "fluid": "water", "walls": [{**COLD, "name": "Wet"}], "flow_area": q(100, "mm^2"),
    "wetted_perimeter": mm(40), "T_inlet": q(20, "degC")}}
NODES = [{"op": "set_node", "id": "a", "pressure": q(2, "bar")},
         {"op": "set_node", "id": "b", "pressure": q(1, "bar")}]
BRANCH = {"op": "set_branch", "id": "duct", "node_from": "a", "node_to": "b",
          "length": mm(250), "stream": "Coolant"}


def apply(draft: NativeDraft, *operations: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return draft.apply(list(operations), label="t", build=api.build, **kw)


def made(*operations: dict[str, Any], base: bool = True, **kw: Any) -> NativeDraft:
    draft = NativeDraft(to_json(Model()), 0)
    apply(draft, *((BASE if base else []) + list(operations)), **kw)
    return draft


def refused(draft: NativeDraft, fragment: str, *operations: dict[str, Any], **kw: Any) -> None:
    """The batch is refused with a message and the draft is exactly what it was."""
    before = (draft.current, draft.version, len(draft.undo_steps))
    with pytest.raises(native_ops.OperationError) as err:
        apply(draft, *operations, **kw)
    assert fragment.lower() in str(err.value).lower(), str(err.value)
    assert (draft.current, draft.version, len(draft.undo_steps)) == before


def named(items: Any, name: str) -> Any:
    return next(i for i in items if i.name == name)


def part(model: Model, name: str) -> Any:
    return named(model.regions, name)


# --------------------------------------------------------------- one row per operation
# (setup, accepted operation, check of the model, refused operation, message fragment)
TABLE: dict[str, tuple] = {
    "add_geometry": (
        [], rect("third", 200),
        lambda m: math.isclose(m.geometry[-1].x, 0.2) and math.isclose(m.geometry[-1].width, .05),
        {"op": "add_geometry", "kind": "rectangle", "fields": {"x": mm(0), "y": mm(0)}},
        "width"),
    "transform_geometry": (
        [], {"op": "transform_geometry", "kind": "translate", "targets": ["left"], "copy": True,
             "params": {"dx": mm(0), "dy": q(2, "in")}, "id": "moved"},
        # 2 in = 50.8 mm
        lambda m: m.geometry[-1].copy and math.isclose(m.geometry[-1].params["dy"], 0.0508),
        {"op": "transform_geometry", "kind": "translate", "targets": ["left"],
         "params": {"dx": mm(1)}}, "enter dy"),
    "cut_hole": (
        [], {"op": "cut_hole", "object": "left", "x": mm(20), "y": mm(20), "radius": mm(5)},
        lambda m: math.isclose(m.geometry[-2].radius, .005) and m.geometry[-1].kind == "cut",
        {"op": "cut_hole", "object": "nothing", "x": mm(1), "y": mm(1), "radius": mm(1)},
        "no geometry feature"),
    "import_geometry": (
        [], {"op": "import_geometry", "asset": "cad", "scale": 0.001},
        lambda m: m.geometry[-1].format == "step" and m.geometry[-1].scale == 0.001,
        {"op": "import_geometry", "asset": "res", "scale": 1}, "not a geometry file"),
    "edit_geometry": (
        [], {"op": "edit_geometry", "feature": "left", "fields": {"height": q(1, "in")}},
        lambda m: math.isclose(m.geometry[0].height, 0.0254),
        {"op": "edit_geometry", "feature": "left", "fields": {"width": 12}}, "unit"),
    "remove_geometry": (
        [rect("spare", 300)], {"op": "remove_geometry", "feature": "spare"},
        lambda m: [o.id for o in m.geometry] == ["left", "right"],
        {"op": "remove_geometry", "feature": "absent"}, "no geometry feature"),
    "add_selection": (
        [], {"op": "add_selection", "name": "Rim", "target": HOT},
        lambda m: m.selections["Rim"].dim == 1 and len(m.selections["Rim"].tags) == 1,
        {"op": "add_selection", "name": "Far", "target": side("Left part", 999)},
        "nothing in the geometry"),
    "edit_selection": (
        [{"op": "add_selection", "name": "Rim", "target": HOT}],
        {"op": "edit_selection", "selection": "Rim", "target": COLD},
        lambda m: m.selections["Rim"].recipe["x"] == [0.1, 0.1],
        {"op": "edit_selection", "selection": "Rim", "mode": "add", "target": COLD},
        "picked entities"),
    "add_part": (
        [rect("third", 200)],
        {"op": "add_part", "name": "Third", "target": {"geometry": ["third"]},
         "material": "Solid", "thickness": q(0.5, "in")},
        lambda m: math.isclose(part(m, "Third").thickness, 0.0127),
        {"op": "add_part", "name": "Left part", "target": {"geometry": ["third"]}}, "name"),
    "edit_part": (
        [], {"op": "edit_part", "part": "Left part", "fields": {"thickness": mm(4)}},
        lambda m: math.isclose(part(m, "Left part").thickness, 0.004),
        {"op": "edit_part", "part": "Left part", "fields": {"material": "unobtainium"}},
        "neither a material"),
    "add_material": (
        [], {"op": "add_material", "name": "Other", "fields": {
            "k": q(0.05, "W/(mm K)"), "rho": q(1, "lbm/ft^3"),
            "cp": q(1, "BTU/(lbm degF)")}},
        # 0.05 W/(mm K) = 50 W/(m K); 1 lbm/ft3 = 16.018463 kg/m3; 1 BTU/(lbm degF) = 4186.8
        lambda m: (math.isclose(m.materials["Other"].k.value, 50)
                   and math.isclose(m.materials["Other"].rho.value, 16.018463, rel_tol=1e-6)
                   and math.isclose(m.materials["Other"].cp.value, 4186.8, rel_tol=1e-9)),
        {"op": "add_material", "name": "Solid"}, "already used"),
    "edit_material": (
        [], {"op": "edit_material", "material": "Solid",
             "fields": {"k": q(1, "BTU/(h ft degF)")}},
        # 1 BTU/(h ft degF) = 1.730735 W/(m K)
        lambda m: math.isclose(m.materials["Solid"].k.value, 1.730735, rel_tol=1e-6),
        {"op": "edit_material", "material": "Solid", "restore": True}, "library"),
    "add_load": (
        [], {"op": "add_load", "kind": "heat_flow", "name": "Load", "target": COLD,
             "fields": {"P": q(1000, "BTU/h")}},
        # 1000 BTU/h = 293.0711 W
        lambda m: math.isclose(named(m.bcs, "Load").P.value, 293.0711, rel_tol=1e-6),
        {"op": "add_load", "kind": "heat_flow", "name": "Hot side", "target": COLD},
        "already used"),
    "edit_load": (
        [], {"op": "edit_load", "load": "Hot side", "fields": {"T": q(212, "degF")},
             "active": False},
        lambda m: (math.isclose(named(m.bcs, "Hot side").T.value, 373.15)
                   and not named(m.bcs, "Hot side").active),
        {"op": "edit_load", "load": "Hot side", "fields": {"T": 500}},
        None),  # bare number: unresolved in a direct edit, refused in a strict batch
    "edit_loads": (
        [], {"op": "edit_loads", "loads": ["Hot side"], "active": False},
        lambda m: not any(b.active for b in m.bcs),
        {"op": "edit_loads", "loads": ["Hot side"], "group": "Nothing", "active": False},
        "no load group"),
    "add_contact": (
        [], {"op": "add_contact", "target": {"between": ["Left part", "Right part"]},
             "conductance": q(1, "BTU/(h ft^2 degF)")},
        # 1 BTU/(h ft2 degF) = 5.678263 W/(m2 K)
        lambda m: math.isclose(m.contacts[0].conductance.value, 5.678263, rel_tol=1e-6),
        {"op": "add_contact", "target": {"part": "Left part", "dim": 2}}, "boundaries"),
    "edit_contact": (
        [CONTACT], {"op": "edit_contact", "contact": "Joint", "name": "Paste",
                    "conductance": q(2, "W/(mm^2 K)")},
        lambda m: (m.contacts[0].name == "Paste"
                   and math.isclose(m.contacts[0].conductance.value, 2e6)),
        {"op": "edit_contact", "contact": "none such"}, "no contact"),
    "add_stream": (
        [], STREAM,
        lambda m: (math.isclose(m.streams[0].flow_area, 1e-4)
                   and math.isclose(m.streams[0].T_inlet.value, 293.15)
                   and m.streams[0].walls == ["Wet"]),
        {"op": "add_stream", "name": "S", "fields": {"nonsense": 1}}, "nonsense"),
    "edit_stream": (
        [STREAM], {"op": "edit_stream", "stream": "Coolant", "name": "Water loop",
                   "fields": {"mass_flow": q(3600, "lbm/h")}},
        # 3600 lbm/h = 1 lbm/s = 0.45359237 kg/s
        lambda m: (m.streams[0].name == "Water loop"
                   and math.isclose(m.streams[0].mass_flow.value, 0.45359237)),
        {"op": "edit_stream", "stream": "Coolant", "fields": {"flow_area": mm(1)}},
        None),
    "set_node": (
        [], {"op": "set_node", "id": "a", "pressure": q(10, "psi")},
        # 10 psi = 68947.57 Pa
        lambda m: math.isclose(m.network.nodes[0].pressure, 68947.57, rel_tol=1e-6),
        {"op": "set_node", "id": "a", "pressure": 5}, "unit"),
    "set_branch": (
        [STREAM, *NODES], BRANCH,
        lambda m: (m.network.branches[0].stream == "Coolant"
                   and math.isclose(m.network.branches[0].length, 0.25)),
        {"op": "set_branch", "id": "bad", "node_from": "a", "node_to": "zz"},
        "no network node"),
    "set_mesh": (
        [], {"op": "set_mesh", "fields": {"global_size": q(0.25, "in"), "order": 2}},
        lambda m: (math.isclose(m.mesh_settings.global_size, 0.00635)
                   and m.mesh_settings.order == 2),
        {"op": "set_mesh", "fields": {"part_sizes": {}}}, "set_mesh_rule"),
    "set_mesh_rule": (
        [], {"op": "set_mesh_rule", "rule": "part_sizes", "target": "Left part", "size": mm(2)},
        lambda m: list(m.mesh_settings.part_sizes.values()) == [0.002],
        {"op": "set_mesh_rule", "rule": "curve_divisions", "target": HOT, "count": 0},
        "at least 1"),
    "set_refinement": (
        [], {"op": "set_refinement", "target": HOT, "size_min": mm(1), "size_max": mm(5),
             "dist_min": mm(2), "dist_max": mm(9)},
        lambda m: math.isclose(m.mesh_settings.refinements[0].dist_max, 0.009),
        {"op": "set_refinement", "target": HOT, "size_min": mm(5), "size_max": mm(1),
         "dist_min": mm(2), "dist_max": mm(9)}, "near size"),
    "set_analysis": (
        [], {"op": "set_analysis", "type": "axisymmetric", "name": "Disk",
             "fields": {"kind": "transient", "end_time": q(2, "min")}},
        lambda m: (m.analysis == "axisymmetric" and m.name == "Disk"
                   and m.solution.end_time == 120.0),
        {"op": "set_analysis", "type": "3d"}, "planar or axisymmetric"),
    "set_initial": (
        [], {"op": "set_initial", "kind": "per_region",
             "per_region": {"Left part": q(27, "degC")}},
        lambda m: math.isclose(next(iter(m.initial_condition.per_region.values())), 300.15),
        {"op": "set_initial", "kind": "per_region",
         "per_region": {"Left part": q(-500, "degC")}}, "absolute zero"),
    "set_units": (
        [], {"op": "set_units", "units": {"length": "in", "temperature": "degF"}},
        lambda m: (m.display_units.length, m.display_units.temperature) == ("in", "degF")
        and m.geometry[1].x == 0.05,
        {"op": "set_units", "units": {"length": "furlong"}}, "not a unit"),
    "rename_object": (
        [], {"op": "rename_object", "object": "material:Solid", "name": "Alloy"},
        lambda m: list(m.materials) == ["Alloy"] and {r.material for r in m.regions} == {"Alloy"},
        {"op": "rename_object", "object": "mesh:settings", "name": "x"}, "cannot be renamed"),
    "copy_object": (
        [{"op": "add_load", "kind": "heat_flow", "name": "Later", "target": COLD}],
        {"op": "copy_object", "object": "load:Hot side"},
        lambda m: [b.name for b in m.bcs] == ["Hot side", "Hot side copy", "Later"]
        and not m.bcs[1].active and m.bcs[1].uid != m.bcs[0].uid,
        {"op": "copy_object", "object": "part:Left part"}, "cannot be copied"),
    "remove_object": (
        [CONTACT], {"op": "remove_object", "object": "contact:Joint"},
        lambda m: not m.contacts,
        {"op": "remove_object", "object": "material:Solid"}, "used by Left part, Right part"),
}


def test_the_table_covers_the_whole_catalog() -> None:
    assert set(TABLE) == {o["op"] for o in native_ops.catalog()}
    for entry in native_ops.catalog():
        assert entry["schema"]["additionalProperties"] is False
        assert set(entry["schema"]["required"]) <= set(entry["schema"]["properties"])


def _asset(asset_id: str) -> dict[str, Any]:
    return {"cad": {"path": str(_CAD_FILE[0]), "name": "part.step", "format": "step"},
            "res": {"path": "nowhere/r.h5", "name": "r.h5", "format": "results"}}[asset_id]


_CAD_FILE: list[Path] = []


@pytest.fixture(autouse=True)
def _cad_file(tmp_path: Path) -> None:
    path = tmp_path / "part.step"
    path.write_bytes(b"ISO-10303-21;")  # existence is all the operation checks
    _CAD_FILE[:] = [path]


@pytest.fixture()
def no_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail on any Python-level file write (gmsh is in memory)."""
    real = builtins.open

    def guarded(file: Any, mode: str = "r", *a: Any, **k: Any) -> Any:
        if any(c in mode for c in "wax+"):
            raise AssertionError(f"an operation wrote {file}")
        return real(file, mode, *a, **k)

    def forbidden(self: Path, *a: Any, **k: Any) -> None:
        raise AssertionError(f"an operation wrote {self}")

    monkeypatch.setattr(builtins, "open", guarded)
    monkeypatch.setattr(Path, "write_text", forbidden)
    monkeypatch.setattr(Path, "write_bytes", forbidden)


@pytest.mark.parametrize("name", sorted(TABLE))
def test_accepted(name: str, no_writes: None) -> None:
    setup, good, check, _bad, _why = TABLE[name]
    draft = made(*setup)
    out = apply(draft, good, asset=_asset)
    assert out["changed"] and out["results"][0]["op"] == name
    assert check(draft.model()), to_json(draft.model())


@pytest.mark.parametrize("name", sorted(TABLE))
def test_refused_and_atomic(name: str, no_writes: None) -> None:
    setup, _good, _check, bad, why = TABLE[name]
    draft = made(*setup)
    if why is None:  # a unit mistake in a strict (assistant) batch
        refused(draft, "unit", bad, strict=True, asset=_asset)
        return
    # a good operation ahead of the bad one must be rolled back with it
    refused(draft, why, rect("first", 500), bad, asset=_asset)


@pytest.mark.parametrize("operation,fragment", [
    ({"op": "nonsense"}, "no operation"),
    ({"op": "set_mesh"}, "missing fields"),
    ({"op": "set_mesh", "fields": {}, "extra": 1}, "does not take extra"),
])
def test_malformed_operations(operation: dict[str, Any], fragment: str) -> None:
    refused(made(), fragment, operation)


def test_empty_and_oversized_batches() -> None:
    draft = made()
    refused(draft, "no operation")
    refused(draft, "at most 200", *[{"op": "set_mesh", "fields": {}}] * 201)


# ------------------------------------------------------------------- units and values
@pytest.mark.parametrize("given,kelvin", [
    (q(100, "degC"), 373.15), (q(212, "degF"), 373.15), (q(-40, "degF"), 233.15),
    ("25 degC", 298.15), (q(300, "K"), 300.0),
])
def test_temperatures_are_absolute(given: Any, kelvin: float) -> None:
    d = made({"op": "edit_load", "load": "Hot side", "fields": {"T": given}})
    assert d.model().bcs[0].T.value == pytest.approx(kelvin, abs=1e-9)


@pytest.mark.parametrize("unit,si", [
    # 1 BTU/(h ft2) = 3.154591; 1 BTU/(h ft3) = 10.34971
    ("BTU/(h ft^2)", 3.154591), ("W/mm^2", 1e6),
])
def test_flux_units(unit: str, si: float) -> None:
    d = made({"op": "add_load", "kind": "heat_flux", "name": "F", "target": COLD,
              "fields": {"q": q(1, unit)}})
    assert d.model().bcs[1].q.value == pytest.approx(si, rel=1e-6)


@pytest.mark.parametrize("unit,si", [("BTU/(h ft^3)", 10.34971), ("W/mm^3", 1e9)])
def test_generation_units(unit: str, si: float) -> None:
    d = made({"op": "add_load", "kind": "heat_generation", "name": "G",
              "target": {"part": "Left part"}, "fields": {"Q": q(1, unit)}})
    assert d.model().bcs[1].Q.value == pytest.approx(si, rel=1e-6)


@pytest.mark.parametrize("unit,difference", [("degC", 10.0), ("degF", 10 / 1.8), ("K", 10.0)])
def test_temperature_differences_have_no_offset(unit: str, difference: float) -> None:
    from thermalfea.study import native_values as nv

    assert nv.number(q(10, unit), "temperature_difference", "dT") == pytest.approx(difference)


def test_dimensionless_values_refuse_a_unit_and_bare_dimensional_values_are_refused() -> None:
    d = made({"op": "add_load", "kind": "radiation_ambient", "name": "Rad", "target": COLD,
              "fields": {"emissivity": 0.8, "T_inf": K(300)}})
    assert d.model().bcs[1].emissivity.value == 0.8
    for field, raw, why in (("emissivity", q(0.5, "mm"), "no unit"), ("T_inf", 300, "unit"),
                            ("T_inf", "300", "unit"), ("T_inf", q(5, "mm"), "not a unit")):
        refused(d, why, {"op": "edit_load", "load": "Rad", "fields": {field: raw}}, strict=True)
    refused(d, "at most", {"op": "edit_load", "load": "Rad", "fields": {"emissivity": 1.5}},
            strict=True)


@pytest.mark.parametrize("unit,at_212", [
    ("K", 212.0), ("degC", 485.15), ("degF", 373.15),
])
def test_expression_result_units(unit: str, at_212: float) -> None:
    d = made({"op": "edit_load", "load": "Hot side",
              "fields": {"T": {"expression": "200 + 12*t", "unit": unit}}})
    f = d.model().bcs[0].T
    assert float(f(t=1.0, x=0.0, y=0.0)) == pytest.approx(at_212, abs=1e-9)


def test_table_axes_and_values_are_converted() -> None:
    table = {"variable": "T", "x": [0, 100], "x_unit": "degC", "y": [0.01, 0.02],
             "unit": "W/(mm K)"}
    d = made({"op": "edit_material", "material": "Solid", "fields": {"k": {"table": table}}})
    k = d.model().materials["Solid"].k
    assert list(k.xs) == pytest.approx([273.15, 373.15])
    assert list(k.ys) == pytest.approx([10.0, 20.0])
    refused(d, "unit", {"op": "edit_material", "material": "Solid", "fields": {
        "k": {"table": {**table, "x_unit": None}}}}, strict=True)


@pytest.mark.parametrize("text", [
    "__import__('os')", "__import__('os').system('echo x')", "open('x','w')",
    "().__class__.__bases__", "eval('1')", "[c for c in (1,)]", "lambda: 1",
])
def test_expressions_never_evaluate_python(text: str, no_writes: None) -> None:
    refused(made(), "", {"op": "edit_load", "load": "Hot side",
                         "fields": {"T": {"expression": text, "unit": "K"}}}, strict=True)


@pytest.mark.parametrize("empty", [None, "", {"value": ""}])
def test_clearing_a_required_field_keeps_it_unresolved_without_a_value(empty: Any) -> None:
    d = made()
    apply(d, {"op": "edit_load", "load": "Hot side", "fields": {"T": empty}})
    assert d.model().bcs[0].T.value == 400.0  # the last readable value, nothing new
    [(key, entry)] = d.unresolved.items()
    assert key == f"load:{d.model().bcs[0].uid}/T" and entry["text"] == empty
    apply(d, {"op": "edit_load", "load": "Hot side", "fields": {"T": K(401)}})
    assert d.unresolved == {}
    refused(d, "value", {"op": "edit_load", "load": "Hot side", "fields": {"T": empty}},
            strict=True)


def test_new_objects_without_values_are_listed_as_unresolved() -> None:
    d = made({"op": "add_load", "kind": "convection", "name": "Air", "target": COLD},
             {"op": "add_material", "name": "Blank"},
             {"op": "add_stream", "name": "S", "fields": {}})
    fields = {tuple(k.rsplit("/", 1))[1] for k in d.unresolved}
    assert {"h", "T_inf", "k", "fluid", "walls", "flow_area", "wetted_perimeter",
            "T_inlet"} <= fields
    refused(made(), "h", {"op": "add_load", "kind": "convection", "target": COLD}, strict=True)


# ------------------------------------------------------------------------------- loads
EXTRA = {
    "fixed_temperature": {"T": K(300)}, "heat_flux": {"q": q(5, "W/m^2")},
    "heat_flow": {"P": q(5, "W")}, "heat_generation": {"Q": q(5, "W/m^3")},
    "heat_power": {"P": q(5, "W")}, "convection": {"h": q(5, "W/(m^2 K)"), "T_inf": K(300)},
    "correlation_convection": {"correlation": "forced_flat_plate", "fluid": "air",
                               "T_inf": K(300), "velocity": q(2, "m/s")},
    "radiation_ambient": {"emissivity": 0.5, "T_inf": K(300)}, "symmetry": {}, "adiabatic": {},
}
# the entity kinds each load kind is physically defined on
DIMS = {k: (1,) for k in EXTRA}
DIMS.update(fixed_temperature=(0, 1), heat_generation=(2,), heat_power=(2,))
TARGETS = {0: {"dim": 0, "x": [100, 100], "y": [0, 0], "unit": "mm"}, 1: {**COLD, "dim": 1},
           2: {"part": "Right part", "dim": 2}}


def test_load_kind_list_is_complete() -> None:
    assert set(EXTRA) == set(native_ops.LOAD_KINDS)


@pytest.mark.parametrize("kind,dim", [(k, d) for k in EXTRA for d in DIMS[k]])
def test_load_on_an_allowed_target(kind: str, dim: int) -> None:
    d = made({"op": "add_load", "kind": kind, "name": "L", "target": TARGETS[dim],
              "fields": EXTRA[kind]}, strict=True)
    model = d.model()
    bc = model.bcs[1]
    assert model.selections[bc.selection].dim == dim and model.selections[bc.selection].tags
    assert d.unresolved == {}


@pytest.mark.parametrize("kind,dim", [(k, d) for k in EXTRA for d in (0, 1, 2)
                                      if d not in DIMS[k]])
def test_load_on_a_wrong_target_is_refused(kind: str, dim: int) -> None:
    refused(made(), "choose", {"op": "add_load", "kind": kind, "name": "L",
                               "target": TARGETS[dim], "fields": EXTRA[kind]})


# ------------------------------------------------------------------- groups and renames
@pytest.mark.parametrize("kind,params,expect", [
    ("translate", {"dx": mm(0), "dy": mm(100)}, (0.0, 0.1, 0.05, 0.14)),
    # 90 degrees about the origin: (x, y) -> (-y, x)
    ("rotate", {"angle": q(90, "deg"), "cx": mm(0), "cy": mm(0)}, (-0.04, 0.0, 0.0, 0.05)),
    # mirror about the y axis
    ("mirror", {"x0": mm(0), "y0": mm(0), "x1": mm(0), "y1": mm(10)}, (-0.05, 0.0, 0.0, 0.04)),
    ("scale", {"factor": 2, "cx": mm(0), "cy": mm(0)}, (0.0, 0.0, 0.1, 0.08)),
])
def test_transform_with_copy(kind: str, params: dict[str, Any], expect: tuple) -> None:
    d = made(rect("base", 0), {"op": "transform_geometry", "kind": kind, "targets": ["base"],
                               "params": params, "copy": True, "id": "new"}, base=False)
    with_copy = api.build(d.model())
    areas = sorted(float(f.measure) for f in with_copy.surfaces.values())
    factor = 4 if kind == "scale" else 1
    if kind != "scale":  # a scaled copy overlaps its source
        assert areas == pytest.approx([0.002, 0.002 * factor])
    box = d.model()
    box.geometry.append(geometry_ops.Delete("drop", ["base"]))
    built = api.build(box)
    assert sum(float(f.measure) for f in built.surfaces.values()) == pytest.approx(0.002 * factor)
    assert native_view.drawing(box, built)["bbox_m"] == pytest.approx(list(expect), abs=1e-9)


@pytest.mark.parametrize("kind,area", [
    # 50x40 rectangles overlapping by 20x40: union 80x40, cut 30x40, common 20x40 [mm2]
    ("union", 3200e-6), ("cut", 1200e-6), ("intersect", 800e-6),
])
def test_boolean_operations(kind: str, area: float) -> None:
    d = made(rect("a", 0), rect("b", 30), {"op": "add_geometry", "kind": "boolean", "fields": {
        "kind": kind, "objects": ["a"], "tools": ["b"]}}, base=False)
    built = api.build(d.model())
    assert sum(float(f.measure) for f in built.surfaces.values()) == pytest.approx(area)


def test_cut_hole_removes_the_disk_and_dependencies_block_removal() -> None:
    d = made({"op": "cut_hole", "object": "left", "x": mm(20), "y": mm(20), "radius": mm(5)})
    built = api.build(d.model())
    total = sum(float(f.measure) for f in built.surfaces.values())
    assert total == pytest.approx(2 * 0.002 - math.pi * 0.005**2)
    refused(d, "cut1", {"op": "remove_geometry", "feature": "hole1"})
    apply(d, {"op": "remove_geometry", "feature": "hole1", "cascade": True})
    assert [o.id for o in d.model().geometry] == ["left", "right"]


def test_renames_follow_every_use() -> None:
    d = made(STREAM, *NODES, BRANCH, CONTACT,
             {"op": "set_mesh_rule", "rule": "curve_sizes", "target": "Wet", "size": mm(3)})
    apply(d, {"op": "rename_object", "object": "selection:Wet", "name": "Cooled"},
          {"op": "rename_object", "object": "node:a", "name": "inlet"},
          {"op": "rename_object", "object": "stream:Coolant", "name": "Oil"},
          {"op": "rename_object", "object": "branch:duct", "name": "pipe"},
          {"op": "rename_object", "object": "geometry:left", "name": "block"},
          {"op": "rename_object", "object": "part:Left part", "name": "Block part"},
          {"op": "rename_object", "object": "load:Hot side", "name": "Heater"},
          {"op": "rename_object", "object": "contact:Joint", "name": "Paste"})
    m = d.model()
    assert m.streams[0].walls == ["Cooled"] and list(m.mesh_settings.curve_sizes) == ["Cooled"]
    b = m.network.branches[0]
    assert (b.id, b.node_from, b.stream) == ("pipe", "inlet", "Oil")
    assert [r.name for r in m.regions] == ["Block part", "Right part"]
    assert (m.bcs[0].name, m.contacts[0].name) == ("Heater", "Paste")
    built = api.build(m)  # rules that named the old feature and part still resolve
    assert all(s.tags for s in m.selections.values()), m.selections
    assert len(built.surfaces) == 2


@pytest.mark.parametrize("target,fragment", [
    ("selection:Wet", "Coolant"), ("node:a", "duct"), ("stream:Coolant", "duct"),
    ("material:Solid", "Left part"), ("part:Left part", "selection rule"),
    ("geometry:left", ""),
])
def test_removing_a_used_object_names_the_users(target: str, fragment: str) -> None:
    d = made(STREAM, *NODES, BRANCH)
    if target.startswith("geometry:"):
        d = made(rect("base", 0), {"op": "transform_geometry", "kind": "translate", "id": "moved",
                                   "targets": ["base"], "copy": True,
                                   "params": {"dx": mm(100), "dy": mm(0)}}, base=False)
        refused(d, "moved", {"op": "remove_object", "object": "geometry:base"})
        return
    refused(d, fragment, {"op": "remove_object", "object": target})


def test_removing_the_network_leaves_none() -> None:
    d = made(*NODES, {"op": "set_branch", "id": "duct", "node_from": "a", "node_to": "b"})
    apply(d, *[{"op": "remove_object", "object": o}
               for o in ("branch:duct", "node:a", "node:b")])
    assert d.model().network is None


def test_import_of_a_real_dxf_in_millimeters(tmp_path: Path) -> None:
    ezdxf = pytest.importorskip("ezdxf")
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (10, 0), (10, 20), (0, 20)], close=True)
    path = tmp_path / "r.dxf"
    doc.saveas(path)
    d = NativeDraft(to_json(Model()), 0)
    apply(d, {"op": "import_geometry", "asset": "a", "scale": 0.001},
          asset=lambda _i: {"path": str(path), "name": "r.dxf", "format": "dxf"})
    built = api.build(d.model())
    # 10 mm x 20 mm = 2e-4 m2
    assert sum(float(f.measure) for f in built.surfaces.values()) == pytest.approx(2e-4)
