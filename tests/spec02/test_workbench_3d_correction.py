"""3D correction: a rule is described with its real radius and its full scope (offline)."""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3c_native import Tab, two_parts

from thermalfea import api
from thermalfea.core.units import UnitSettings
from thermalfea.model.invalidation import classify_change
from thermalfea.model.model import Model
from thermalfea.model.selections import Selection
from thermalfea.model.serialize import to_json
from thermalfea.study import native_files as nf
from thermalfea.study import native_words as words

sys.path.insert(0, str(Path(__file__).parents[1] / "browser" / "wb3d"))
import rule_models  # noqa: E402

UNITS = UnitSettings(length="mm")
HEX = re.compile(r"[0-9a-f]{12}")


@pytest.fixture(autouse=True)
def _private_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture()
def tab(tmp_path: Path) -> Any:
    t = Tab(tmp_path / "studies")
    yield t
    t.svc.shutdown()


def imported(stem: str) -> Model:
    """The model as the Workbench reads its file."""
    return nf.read_model(json.dumps(to_json(rule_models.MODELS[stem]())).encode(), stem)[0]


def boxes(built: Any, name: str, dim: int) -> list[list[float]]:
    facts = {e.tag: e for e in built.topology.entities(dim)}
    return sorted([round(1000 * facts[t].bounds[i], 6) + 0.0 for i in (0, 1, 3, 4)]
                  for t in built.selection_resolution[name]["tags"])  # fmt: skip


def say(model: Model, name: str, units: UnitSettings = UNITS) -> dict[str, Any]:
    return words.selection_words(model, name, units)


@pytest.mark.parametrize("stem", list(rule_models.MODELS))
def test_every_fixture_rule_matches_the_boundaries_written_by_hand(stem):
    model = imported(stem)
    built = api.build(model)
    for name, want in rule_models.MEMBERS[stem].items():
        assert boxes(built, name, model.selections[name].dim) == sorted(want), name


# ------------------------------------------------------------------------------ D1: radius


def test_radius_is_the_distance_from_the_axis_in_an_axisymmetric_model():
    model = imported("annulus")
    before = json.dumps(to_json(model), sort_keys=True)
    wall, ends = say(model, "Inner wall"), say(model, "Ends by center")
    assert (wall["rule"], wall["complete"]) == ("Exterior boundary at R = 10 mm", True)
    assert (ends["rule"], ends["complete"]) == ("Boundary with its center at R = 15 mm", True)
    assert say(model, "Inner wall", UnitSettings(length="m"))["rule"] == (
        "Exterior boundary at R = 0.01 m")
    assert json.dumps(to_json(model), sort_keys=True) == before


def test_radius_is_the_distance_from_the_origin_in_a_planar_model():
    model = imported("planar")
    assert say(model, "Near corner")["rule"] == "Points at distance from the origin = 10 mm"
    assert say(model, "Lower left edges")["rule"] == (
        "Boundary with its center distance from the origin ≤ 24 mm")
    text, complete = words.rule_words(
        model, {"radius": [0.01, 0.01], "frame": {"origin": [0.01, 0]}}, 0, UNITS)
    assert "distance from the local origin" in text and not complete


# ------------------------------------------------------------------------------- D2: scope


def test_rules_scoped_to_one_of_two_adjoining_parts_read_differently():
    model = imported("adjoining")
    a, b = say(model, "Bottom of A"), say(model, "Bottom of B")
    assert a["rule"] == (
        "[Exterior boundary of part Left part] and also [Boundary at Y = 0 mm]")
    assert b["rule"] == (
        "[Exterior boundary of part Right part] and also [Boundary at Y = 0 mm]")
    assert a["complete"] and b["complete"]
    assert a["defined_by"] == "Combination of geometric rules"
    assert a["tolerance"] == {"text": "0.001 mm", "si": 1e-6}
    assert say(model, "Union of both")["defined_by"] == "Combination of other selections"


def test_nested_features_and_their_own_tolerances_are_kept():
    said = say(imported("adjoining"), "Bottom by feature")
    assert said["rule"] == (
        "[Boundary of feature left_part_plate at Y = 0 mm (matching tolerance: 0.001 mm)] or "
        "[[Boundary of feature right_part_plate] and also "
        "[Boundary at Y = 0 mm (matching tolerance: 0.1 mm)]]")
    assert said["complete"] and said["tolerance"] is None  # no single tolerance holds for all


def test_a_rule_that_is_not_told_in_full_is_marked_partial():
    model = imported("adjoining")
    said = say(model, "Turned axes")
    assert not said["complete"] and "moved or turned" in said["rule"]
    assert said["defined_by"] == "Geometric rule on Left part"


def _uids(model: Model) -> tuple[str, str]:
    return tuple(p.uid for p in model.parts)


@pytest.mark.parametrize("rule, defined_by, text, complete", [
    ({"owner": "A", "op": "left_part_plate", "y": [0, 0]},
     "Geometric rule on Left part and on feature left_part_plate", "Boundary at Y = 0 mm", True),
    ({"owners": ["A", "B"], "y": [0, 0]}, "Geometric rule on Left part or Right part",
     "Boundary at Y = 0 mm", True),
    ({"owners": ["A", "gone0123456789ab"]},
     "Geometric rule on Left part or a part that is not in this model", "Boundary", False),
    ({"op": ["left_part_plate", "lost"]},
     "Geometric rule on feature left_part_plate or a feature that is not in this model",
     "Boundary", False),
    ({"status": "shared", "owners": ["A", "B"], "adjacent_owner": "B"}, "Geometric rule",
     "Boundary shared by two surfaces between part Left part or part Right part and part "
     "Right part", True),
    ({"difference": [{"owner": "A"}, {"owner": "A", "x": [0, 0]}, {"adjacent": "nobody"}]},
     "Combination of geometric rules",
     "[Boundary of part Left part] without [Boundary of part Left part at X = 0 mm] and "
     "[Boundary next to a selection that is not in this model]", False),
    ({"intersection": [{"owner": "A"}, {"y": [0, 0]}], "owner": "B"},
     "Combination of geometric rules",
     "[Boundary of part Left part] and also [Boundary at Y = 0 mm]", False),
    ({"difference": []}, "Combination of geometric rules", "A combination of too few rules",
     False),
])  # fmt: skip
def test_scope_in_words(rule, defined_by, text, complete):
    model = imported("adjoining")
    a, b = _uids(model)
    rule = json.loads(json.dumps(rule).replace('"A"', f'"{a}"').replace('"B"', f'"{b}"'))
    model.selections["T"] = Selection("T", 1, recipe=rule)
    said = say(model, "T")
    assert (said["defined_by"], said["rule"], said["complete"]) == (defined_by, text, complete)
    assert not HEX.search(said["defined_by"] + said["rule"])


def test_two_parts_with_one_name_are_not_told_apart_silently():
    model = imported("adjoining")
    for region, part in zip(model.regions, model.parts, strict=True):
        region.name = part.name = "Plate"
    said = say(model, "Bottom of A")
    assert "one of 2 parts named Plate" in said["rule"] and not said["complete"]


# ---------------------------------------------------------------------- D3: several owners


def _resolve(model: Model, rule: dict[str, Any]) -> tuple[list[int], dict[str, Any]]:
    model.selections["T"] = Selection("T", 1, recipe=rule)
    report = api.build(model).selection_resolution["T"]
    return sorted(report["tags"]), report


def test_an_owner_set_is_the_union_of_its_owners():
    model = imported("adjoining")
    a, b = _uids(model)
    low = {"status": "exterior", "y": [0, 0], "tolerance": 1e-6}
    one, other = (_resolve(model, {"owner": u, **low})[0] for u in (a, b))
    assert len(one) == len(other) == 1 and one != other
    assert _resolve(model, {"owners": [a, b], **low})[0] == sorted(one + other)
    assert _resolve(model, {"owners": [a], **low})[0] == one
    assert _resolve(model, {"owners": b, **low})[0] == other
    assert _resolve(model, {"owners": ["Left part", "Right part"], **low})[0] == (
        sorted(one + other))
    assert _resolve(model, {"owner": a, "owners": [b], **low})[0] == other  # as before


@pytest.mark.parametrize("owners, message", [
    (["Left part", "nobody"], "part owner 'nobody'"), ([], "non-empty list of parts"),
    (None, "non-empty list of parts"),
])  # fmt: skip
def test_a_bad_owner_set_matches_nothing_and_says_why(owners, message):
    tags, report = _resolve(imported("adjoining"), {"owners": owners, "y": [0, 0]})
    assert tags == [] and message in report["issues"][0]["message"]


def test_a_mesh_control_on_an_owner_set_follows_the_parts():
    def data(owner: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        model = imported("adjoining")
        model.selections["T"] = Selection("T", 1, recipe={**owner, "y": [0, 0]})
        model.selections["Left part body"].recipe = body
        model.mesh_settings.curve_sizes["T"] = 0.001
        return to_json(model)

    a = _uids(imported("adjoining"))[0]
    one, two = {"op": "left_part_plate"}, {"op": ["left_part_plate", "right_part_plate"]}
    assert classify_change(data({"owner": a}, one), data({"owner": a}, two)) == "mesh"
    assert classify_change(data({"owners": [a]}, one), data({"owners": [a]}, two)) == "mesh"


# --------------------------------------------------------------------- the owner's review


def _open(tab: Tab, stem: str) -> None:
    data = json.dumps(to_json(rule_models.MODELS[stem]())).encode()
    up = tab.call("files/upload", {"name": f"{stem}.tfea",
                                   "data_base64": base64.b64encode(data).decode()})
    tab.call("files/new-from", {"source": "asset", "id": up["asset"]["id"], "title": stem})


def test_the_review_shows_the_words_of_the_selection_pane(tab):
    _open(tab, "owner_set")
    rows = {r["selection"]: r for r in tab.call("model/review")["preview"]["selections"]}
    for name in ("Bottom of A", "Bottom of B", "Bottom of both"):
        pane = tab.call("model/object", {"address": f"selection:{name}"})["selection"]
        assert rows[name]["after"] == pane and rows[name]["before"] is None
    assert rows["Bottom of A"]["after"]["rule"] != rows["Bottom of B"]["after"]["rule"]
    assert rows["Bottom of A"]["matches"] == "1 boundary"
    assert rows["Bottom of both"]["matches"] == "2 boundaries"


def test_the_review_of_a_redefined_selection_shows_both_rules_and_grants_nothing(tab):
    tab.call("create", {"title": "Redefine"})
    low = {"status": "exterior", "y": [0, 0], "unit": "mm"}
    tab.edit(*two_parts(size=10), {"op": "add_selection", "name": "Bottom",
                                   "target": {"dim": 1, "part": "Left part", **low}})
    tab.save()
    tab.edit({"op": "edit_selection", "selection": "Bottom",
              "target": {"part": "Right part", **low}})
    before = tab.call("state")
    [row] = tab.call("model/review")["preview"]["selections"]
    assert row["before"]["defined_by"] == "Geometric rule on Left part"
    assert row["after"]["defined_by"] == "Geometric rule on Right part"
    assert row["before"]["rule"] == row["after"]["rule"] == "Exterior boundary at Y = 0 m"
    after = tab.call("state")
    assert after["study"]["saved_revision"] == before["study"]["saved_revision"] == 1
    assert after["runs"] == before["runs"] == []
