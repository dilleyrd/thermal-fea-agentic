"""Workbench read model of the native model: tree, properties, drawing, issues."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

import thermalfea
from thermalfea import api
from thermalfea.core import forms, registry
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Expression, Table
from thermalfea.core.units import UnitSettings
from thermalfea.materials.material import Material
from thermalfea.model import bcs
from thermalfea.model import geometry_ops as ops
from thermalfea.model.model import Model, RegionAssignment
from thermalfea.model.settings import Refinement
from thermalfea.study import native_view as view

EXAMPLES = sorted((Path(thermalfea.__file__).parent / "gui" / "examples").glob("*.tfea"))
GROUPS = ["geometry", "selections", "parts", "materials", "loads", "contacts", "flow",
          "mesh", "analysis"]  # fmt: skip
FORM_TYPES = sorted(
    {*forms._FORMS, *(registry.bc_info(t).cls for t in registry.bc_tags())},
    key=lambda c: c.__name__,
)


@pytest.fixture(autouse=True)
def _private_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))


def _nodes(entries):
    for entry in entries:
        yield entry
        yield from _nodes(entry["children"])


def _addresses(model):
    return [n["address"] for n in _nodes(view.tree(model)["groups"]) if n["address"]]


def _field(props, name):
    return next(f for f in props["fields"] if f["name"] == name)


def _rich_model() -> Model:
    """One object of every registered form type."""
    model = Model()
    model.geometry = [
        ops.Point("p1", 0, 0), ops.Point("p2", 1, 0), ops.Point("p3", 0, 1),
        ops.Line("l1", "p1", "p2"), ops.Arc("a1", "p2", "p1", "p3"),
        ops.Spline("s1", ["p1", "p2"]), ops.Rectangle("r1", 0, 0, 1, 1),
        ops.Circle("c1", 0, 0, 1), ops.Polygon("g1", [(0, 0), (1, 0), (0, 1)]),
        ops.SurfaceFromCurves("f1", ["l1", "a1"]),
        ops.Boolean("b1", "union", ["r1"], ["c1"]),
        ops.Transform("t1", "rotate", ["b1"], {"angle": 1.0, "cx": 0.0, "cy": 0.0}),
        ops.ImportFile("i1", "part.step", "step"), ops.Delete("d1", ["g1"]),
    ]  # fmt: skip
    model.materials = {"M": Material("M", Table([300, 400], [1, 2], "T"), 1.0, 1.0)}
    model.regions = [RegionAssignment("", "M")]
    params = {
        cls: {"name": cls.__name__, "selection": ""}
        for cls in (registry.bc_info(t).cls for t in registry.bc_tags())
    }
    for cls, given in params.items():
        model.bcs.append(forms.default_instance(cls, **given))
    model.contacts = [bcs.Contact("Contact 1", "", 100.0)]
    model.streams = [bcs.Stream(
        name="S", fluid="Water", mode="in_plane", walls=[], flow_area=1e-4,
        wetted_perimeter=0.04, cross_section="circular", T_inlet=300.0,
        path=[(0, 0), (1, 0)],
    )]  # fmt: skip
    model.network = bcs.FlowNetwork(
        [bcs.NetNode("n1", pressure=1e5), bcs.NetNode("n2", inflow=0.1)],
        [bcs.NetBranch("b", "n1", "n2", stream="S")],
    )
    model.mesh_settings.curve_sizes = {"edge": 0.01}
    model.mesh_settings.point_sizes = {"tip": 0.01}
    model.mesh_settings.curve_divisions = {"edge": 4}
    model.mesh_settings.structured_surfaces = ["all"]
    model.mesh_settings.refinements = [Refinement("edge", 0.01, 0.1, 0.0, 0.2)]
    return model


@pytest.mark.parametrize("cls", FORM_TYPES, ids=lambda c: c.__name__)
def test_every_dataclass_field_is_a_property(cls):
    model = _rich_model()
    candidates = []
    for where in _addresses(model):
        obj = view.find(model, where)
        if type(obj) is cls:
            candidates.append(where)
    assert candidates, f"no object of {cls.__name__} has an address"
    names = {f["name"] for f in view.properties(model, candidates[0])["fields"]}
    wanted = {f.name for f in dataclasses.fields(cls) if f.init and not f.name.startswith("_")}
    assert wanted <= names


def test_rich_model_every_address_is_json_ready():
    model = _rich_model()
    addresses = _addresses(model)
    kinds = {a.split(":")[0] for a in addresses}
    assert {"geometry", "part", "material", "load", "contact", "stream", "node", "branch",
            "mesh", "analysis", "initial", "model", "meshrule"} <= kinds  # fmt: skip
    for where in addresses:
        json.dumps(view.properties(model, where), allow_nan=False)
    json.dumps([view.tree(model), view.issues(model, None)], allow_nan=False)
    assert [g["key"] for g in view.tree(model)["groups"]] == GROUPS


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: p.stem)
def test_examples(path):
    model = api.load(path)
    built = api.build(model)
    found = view.issues(model, built)
    tree = view.tree(model, found=found["issues"])
    assert [g["key"] for g in tree["groups"]] == GROUPS
    for where in (n["address"] for n in _nodes(tree["groups"]) if n["address"]):
        json.dumps(view.properties(model, where), allow_nan=False)
        assert view.properties(model, where)["address"] == where
    drawing = view.drawing(model, built)
    assert drawing["surfaces"] and drawing["curves"] and drawing["points"]
    assert all(s["part"] for s in drawing["surfaces"])
    assert {s["object"] for s in drawing["symbols"]} == {
        view.address("load", b) for b in model.bcs
    } | {view.address("contact", c) for c in model.contacts} | {
        view.address("stream", s) for s in model.streams
    }
    for issue in found["issues"]:
        assert {"severity", "code", "message", "address", "remedy", "stage"} <= set(issue)
    facts = [view.entity_facts(model, built, d, t) for d in (0, 1, 2)
             for t in built.entities(d)]  # fmt: skip
    json.dumps([tree, drawing, found, view.coverage(model, built), facts], allow_nan=False)


def test_display_units_functions_and_visibility():
    model = _rich_model()
    units = UnitSettings.preset("SI (mm)", "degC")
    fixed = next(b for b in model.bcs if isinstance(b, bcs.FixedTemperature))
    fixed.T = Expression("300 + 5*t")
    view.tree(model)  # assigns identities to the script-made loads
    where = view.address("load", fixed)
    value = _field(view.properties(model, where, units), "T")
    assert value["value"] == {"mode": "expression", "expression": "300 + 5*t", "unit": "K"}
    k = _field(view.properties(model, "material:M", units), "k")
    assert k["value"]["x"] == pytest.approx([26.85, 126.85])
    assert k["si"]["x"] == [300.0, 400.0] and k["variables"] == ["T"]
    size = _field(view.properties(model, "mesh:settings", units), "global_size")
    assert size["value"] == pytest.approx(10.0) and size["si"] == pytest.approx(0.01)
    analysis = view.properties(model, "analysis:settings")
    assert not _field(analysis, "end_time")["visible"]
    model.solution.kind = "transient"
    assert _field(view.properties(model, "analysis:settings"), "end_time")["visible"]
    stream = view.properties(model, view.address("stream", model.streams[0]))
    assert not _field(stream, "diameter_ratio")["visible"] and _field(stream, "path")["visible"]


def test_unresolved_suppressed_and_disabled_actions():
    model = api.load(EXAMPLES[1])
    api.build(model)
    load = model.bcs[0]
    where = view.address("load", load)
    props = view.properties(model, where, unresolved=[f"{where}/T"])
    assert _field(props, "T")["value"] is None and _field(props, "T")["unresolved"]
    states = {n["address"]: n["state"]
              for n in _nodes(view.tree(model, [f"{where}/T"])["groups"])}  # fmt: skip
    assert states[where] == "unresolved"
    assert view.issues(model, None, [f"{where}/T"])["issues"][0]["address"] == where
    load.active = False
    tree = {n["address"]: n for n in _nodes(view.tree(model)["groups"])}
    assert tree[where]["state"] == "suppressed"
    selection = tree[view.address("selection", load.selection)]
    remove = next(a for a in selection["actions"] if a["action"] == "remove")
    assert not remove["enabled"] and remove["reason"]


def test_coverage_and_issue_addresses():
    model = api.load(EXAMPLES[0])
    model.bcs.pop()
    model.regions[0].material = "gone"
    built = api.build(model)
    covered = view.coverage(model, built)
    assert len(covered["natural"]) == 3 and not covered["surfaces_without_part"]
    issues = view.issues(model, built)["issues"]
    missing = next(i for i in issues if i["code"] == "missing-material")
    assert missing["address"] == view.address("part", model.regions[0])
    model.regions.clear()
    assert view.coverage(model, api.build(model))["surfaces_without_part"]


def test_unknown_address_is_refused():
    with pytest.raises(ModelError, match="no object"):
        view.find(Model(), "load:missing")
    with pytest.raises(ModelError, match="no entity"):
        view.entity_facts(Model(), api.build(Model()), 1, 99)
