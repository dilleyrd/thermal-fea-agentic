"""3D: the words, types and states the Workbench shows for a native model (offline)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from thermalfea import api
from thermalfea.core import registry
from thermalfea.core.functions import Constant, Expression, Table
from thermalfea.core.units import UnitSettings
from thermalfea.materials.material import Material
from thermalfea.model import bcs
from thermalfea.model import geometry_ops as ops
from thermalfea.model.identity import ensure_ids
from thermalfea.model.model import Model, Part, RegionAssignment
from thermalfea.model.selections import Selection
from thermalfea.model.serialize import to_json
from thermalfea.study import native_view as view
from thermalfea.study import native_words as words
from thermalfea.study import workbench_compare

UNITS = UnitSettings(length="mm")
WEB = Path(__file__).parents[2] / "web" / "workbench"


@pytest.fixture(autouse=True)
def _private_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))


def plate(width: float = 0.1) -> Model:
    """A 40 mm high plate with two temperatures; every target is a stored rule."""
    m = Model(display_units=UNITS)
    m.geometry = [ops.Rectangle("rect_1", 0, 0, width, 0.04)]
    m.selections = {}
    for name, dim, recipe in (
        ("Plate body", 2, {"dim": 2, "contributor": "rect_1"}),
        ("Left edge", 1, {"dim": 1, "status": "exterior", "x": [0, 0], "tolerance": 1e-6}),
        ("Right edge", 1, {"dim": 1, "status": "exterior", "x": [0.1, 0.1], "tolerance": 1e-6}),
        ("Bottom edge", 1, {"dim": 1, "status": "exterior", "y": [0, 0], "tolerance": 1e-6}),
    ):
        m.selections[name] = Selection(name, dim, [], [], recipe=recipe)
    m.materials = {"Steel": Material("Steel", k=Constant(50.0), rho=Constant(8000.0),
                                       cp=Constant(500.0))}
    m.regions = [RegionAssignment("Plate body", "Steel", thickness=0.01)]
    m.parts = [Part("Plate body", ["Plate body"])]
    m.bcs = [bcs.FixedTemperature("Left condition", "Left edge", Constant(400.0)),
             bcs.FixedTemperature("Right condition", "Right edge", Constant(300.0)),
             bcs.Adiabatic("Bottom condition", "Bottom edge")]  # fmt: skip
    return m


def nodes(model, built=None):
    def walk(entries):
        for e in entries:
            yield e
            yield from walk(e["children"])
    return {n["label"]: n for n in walk(view.tree(model, built=built)["groups"]) if n["address"]}


def test_type_and_value_come_from_the_object_not_from_its_name():
    m = plate()
    m.bcs[0].name = "Insulated mesh rule"  # a misleading name changes nothing
    tree = nodes(m)
    assert tree["Insulated mesh rule"]["type"] == "fixed_temperature"
    assert tree["Insulated mesh rule"]["value"] == "400 K"
    assert tree["Bottom condition"]["type"] == "adiabatic"
    assert tree["Bottom condition"]["value"] == "Insulated"
    assert tree["Steel"]["value"] == "50 W/(m·K)"
    assert tree["rect_1"]["type"] == "rectangle" and tree["rect_1"]["value"] == "100 × 40 mm"
    # the readable alias is shown beside the stored identifier, which stays
    assert tree["rect_1"]["alias"] == "Rectangle 1" and tree["rect_1"]["label"] == "rect_1"
    assert m.geometry[0].id == "rect_1"


def test_every_type_the_server_names_has_an_entry_and_an_icon_in_the_page():
    symbols = (WEB / "wb_symbols.js").read_text(encoding="utf-8")
    sprite = (WEB / "study.html").read_text(encoding="utf-8")
    table = symbols.split("export const TYPES = {")[1].split("\n};")[0]
    for tag in registry.bc_tags():
        assert f"{tag}: " in table, tag
    for name in set(re.findall(r'(?:icon: |geometry\(|condition\()"([a-z]+)"', table)):
        assert f'id="tfea-{name}"' in sprite, name


def test_a_target_that_no_longer_resolves_keeps_its_value_and_is_not_applied():
    m = plate(width=0.075)
    built = api.build(m)
    node = nodes(m, built)["Right condition"]
    assert node["value"] == "Missing target" and node["stored"] == "300 K"
    assert node["target"]["ok"] is False and node["state"] == "error"
    drawn = view.drawing(m, built)
    symbol = [s for s in drawn["symbols"] if s["name"] == "Right condition"]
    assert not any(s["tags"] for s in symbol)  # nothing is drawn as if it were applied
    assert nodes(m)["Right condition"]["target"]["ok"] is None  # before a build: not known
    assert m.bcs[1].T.value == 300.0 and m.bcs[1].selection == "Right edge"


def test_the_plain_rule_states_the_stored_rule():
    m = plate()
    m.parts = []  # the one part comes from the assignment; two of one name are ambiguous
    m.regions[0].name = "Plate body"
    m.selections["Bottom edge"].recipe["owner"] = "Plate body"
    assert api.build(m).selection_resolution["Bottom edge"]["state"] == "resolved"
    said = view.properties(m, "selection:Bottom edge")["selection"]
    assert said["type"] == "Boundary (curve)" and said["mode"] == "rule" and said["complete"]
    assert said["defined_by"] == "Geometric rule on Plate body"
    assert said["rule"] == "Exterior boundary at Y = 0 mm"
    assert said["tolerance"] == {"text": "0.001 mm", "si": 1e-6}


@pytest.mark.parametrize("rule, text, complete", [
    ({"dim": 1, "x": [0.01, 0.02]}, "Boundary X from 10 to 20 mm", True),
    ({"dim": 1, "y": [None, 0.02]}, "Boundary Y ≤ 20 mm", True),
    ({"union": [{"dim": 1, "x": [0, 0]}, "Left edge"]},
     "[Boundary at X = 0 mm] or [The members of “Left edge”]", True),
    ({"dim": 1, "x": ["=a", "=a"]}, "Boundary X by a parameter", False),
    ({"dim": 1, "curvature": 3}, "Boundary", False),
    ({"dim": 1, "status": "exterior", "exclude": [{"tag": 3}]},
     "Exterior boundary without 1 separately named member(s)", False),
])  # fmt: skip
def test_a_rule_that_words_cannot_cover_is_said_to_be_incomplete(rule, text, complete):
    assert words.rule_words(plate(), rule, 1, UNITS) == (text, complete)


@pytest.mark.parametrize("report, state, text", [
    (None, "unevaluated", "Not evaluated yet"),
    ({"state": "resolved", "tags": [4, 7]}, "resolved", "2 boundaries"),
    ({"state": "empty", "tags": []}, "none", "No boundary matches"),
    ({"state": "ambiguous", "tags": [], "issues": [{"message": "two"}]}, "ambiguous",
     "Ambiguous"),
    ({"state": "missing", "tags": []}, "missing", "no longer exist"),
    ({"state": "error", "tags": [], "issues": [{"message": "x", "code": "y"}]}, "error",
     "cannot be evaluated"),
])  # fmt: skip
def test_the_states_of_a_selection_stay_distinct(report, state, text):
    got = words.resolution(report, 1)
    assert got["state"] == state and text in got["text"]


def test_an_empty_stored_list_beside_a_resolved_rule():
    m = plate()
    built = api.build(m)
    m.selections["Left edge"].tags = []
    assert words.resolutions(m, built)["Left edge"]["text"] == "1 boundary"
    assert nodes(m, built)["Left edge"]["value"] == "1 boundary"


@pytest.mark.parametrize("bc, value, sign", [
    (bcs.HeatFlux("a", "Left edge", Constant(5000.0)), "+5000 W/m²", 1),
    (bcs.HeatFlux("a", "Left edge", Constant(-2000.0)), "−2000 W/m²", -1),
    (bcs.HeatFlow("a", "Left edge", Constant(2.0)), "+2 W total", 1),
    (bcs.HeatFlux("a", "Left edge", Constant(0.0)), "0 W/m²", None),
    (bcs.HeatFlux("a", "Left edge", Table([0.0, 1.0], [1.0, 2.0], "t")), "Time table", None),
    (bcs.HeatFlux("a", "Left edge", Expression("100*x")), "Expression", None),
    (bcs.Convection("a", "Left edge", h=Constant(25.0), T_inf=Constant(290.0)),
     "h = 25 W/(m²·K)", None),
])  # fmt: skip
def test_signs_units_and_time_context_of_a_condition(bc, value, sign):
    m = plate()
    m.bcs = [bc]
    assert words.load_value(bc, UNITS) == value
    symbol = next(s for s in view.drawing(m, api.build(m))["symbols"])
    assert (symbol["value"], symbol["sign"]) == (value, sign)


def test_values_follow_the_display_units():
    units = UnitSettings(temperature="degC", length="mm")
    assert words.load_value(plate().bcs[0], units) == "126.85 °C"


def test_the_initial_state_keeps_the_kelvin_sign():
    assert nodes(plate())["Initial state"]["value"] == "Uniform 293.15 K"


def test_runs_are_listed_oldest_first_whatever_their_identifiers(monkeypatch):
    """Evaluate shows the last listed run after a solve; identifiers are random."""
    runs = {"run-1a": {"revision": 3, "ended": 30.0}, "run-9f": {"revision": 1, "ended": 10.0},
            "run-c5": {"revision": 2, "ended": 25.0}, "run-d2": {"revision": 2, "ended": 20.0}}
    record = SimpleNamespace(data={"runs": runs, "study_id": "x"})
    monkeypatch.setattr(workbench_compare.StudyRecord, "open", lambda path: record)
    monkeypatch.setattr(workbench_compare.run_identity, "current_revision", lambda data: 3)
    monkeypatch.setattr(workbench_compare, "run_entry", lambda rec, run: {
        "run_id": next(k for k, v in runs.items() if v is run), "revision": run["revision"],
        "finished": run["ended"], "eligible": False, "reasons": []})
    listed = [r["run_id"] for r in workbench_compare.results(Path("x"))["runs"]]
    assert listed == ["run-9f", "run-d2", "run-c5", "run-1a"]


def test_touched_names_physical_changes_only():
    before = plate()
    ensure_ids(before)
    after = copy.deepcopy(before)
    assert view.touched(before, after) == []
    after.bcs[0].T = Constant(410.0)
    after.geometry[0].width = 0.08
    got = view.touched(before, after)
    assert view.address("load", after.bcs[0]) in got
    assert view.address("geometry", after.geometry[0]) in got
    assert view.address("load", after.bcs[1]) not in got


def test_a_selection_in_use_names_its_user():
    actions = view.properties(plate(), "selection:Bottom edge")["actions"]
    reason = next(a["reason"] for a in actions if a["action"] == "remove")
    assert "Bottom condition" in reason


def test_the_projection_is_plain_json_and_changes_no_model():
    m = plate()
    built = api.build(m)
    before = json.dumps(to_json(m), sort_keys=True, default=str)
    json.dumps([view.tree(m, built=built), view.drawing(m, built),
                view.properties(m, "selection:Left edge")], allow_nan=False)  # fmt: skip
    assert json.dumps(to_json(m), sort_keys=True, default=str) == before
