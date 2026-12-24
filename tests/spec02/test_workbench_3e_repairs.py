"""3E: the three carried defects, at the shared calculation that caused each one (offline)."""

from __future__ import annotations

import copy
import math
from typing import Any

import pytest
import test_workbench_3d_correction as c3d
from test_workbench_3d_correction import _open, _private_appdata, imported, tab  # noqa: F401

from thermalfea import api
from thermalfea.model import geometry_ops as ops
from thermalfea.model.compare import model_changes
from thermalfea.model.invalidation import classify_change, stage_signatures
from thermalfea.model.model import Model
from thermalfea.model.selections import Selection
from thermalfea.model.serialize import to_json

LOW = {"status": "exterior", "y": [0, 0], "unit": "mm"}

# ------------------------------------------------------------------------- the second review


def _second_review(t: Any) -> dict[str, Any]:
    _open(t, "adjoining")
    t.save()
    t.edit({"op": "edit_selection", "selection": "Bottom of A",
            "target": {"part": "Right part", **LOW}})
    return t.call("model/review")["preview"]


WANTED = ["Selection Bottom of A redefined",
          "Selection Union of both: rule unchanged, members changed"]


def test_the_second_review_of_an_imported_model_names_only_what_changed(tab):  # noqa: F811
    pv = _second_review(tab)
    assert pv["changes"] == WANTED
    assert pv["touched"] == ["selection:Bottom of A", "selection:Union of both"]
    rows = {r["selection"]: r for r in pv["selections"]}
    assert set(rows) == {"Bottom of A", "Union of both"}
    assert rows["Bottom of A"]["before"] != rows["Bottom of A"]["after"]
    assert rows["Union of both"]["before"] == rows["Union of both"]["after"]


def test_the_journal_and_the_saved_model_hold_the_reviewed_change(tab):  # noqa: F811
    pv = _second_review(tab)
    done = tab.call("apply", {
        "proposal_id": pv["proposal_id"], "candidate_hash": pv["candidate_hash"],
        "expected_revision": pv["base_revision"], "operation_id": "apply-second-review"})
    ost = next(iter(tab.svc._open.values()))
    record = ost.study.record
    entry = record.data["journal"][-1]
    assert record.data["proposals"][entry["proposal_id"]]["changes"] == WANTED
    assert entry["proposal_id"] == pv["proposal_id"]
    assert done["revision"] == 2 and entry["after_physical"] == \
        pv["candidate_physical"]
    saved = to_json(ost.study.session.snapshot()[0])["selections"]
    assert saved["Union of both"]["recipe"] == {"union": ["Bottom of A", "Bottom of B"]}
    assert saved["Bottom of A"]["recipe"]["tolerance"] == 1e-6


def test_a_model_without_cached_members_is_the_same_model():
    model = imported("adjoining")
    empty = to_json(model)
    api.build(model)
    full = to_json(model)
    assert empty != full
    assert model_changes(empty, full) == model_changes(full, empty) == []


@pytest.mark.parametrize("path, value", [
    (("Bottom of A", "tolerance"), 1e-4), (("Bottom of A", "owner"), "Right part")])
def test_a_tolerance_or_owner_change_is_still_a_redefinition(path, value):
    before = to_json(imported("adjoining"))
    after = copy.deepcopy(before)
    recipe = after["selections"][path[0]]["recipe"]["intersection"]
    recipe[1 if path[1] == "tolerance" else 0][path[1]] = value
    assert model_changes(before, after) == ["Selection Bottom of A redefined"]


def test_picked_members_without_a_rule_are_the_definition():
    model = imported("adjoining")
    api.build(model)
    before = to_json(model)
    for data in (before,):
        data["selections"]["Bottom of B"].pop("recipe")
    after = copy.deepcopy(before)
    after["selections"]["Bottom of B"]["fingerprints"] = []
    assert model_changes(before, after) == ["Selection Bottom of B redefined"]


# ------------------------------------------------------------------------- mesh dependencies


def _refined(rule: dict[str, Any], **more: dict[str, Any]) -> dict[str, Any]:
    data = to_json(imported("adjoining"))
    data["selections"]["Control"] = {"dim": 1, "recipe": rule}
    for name, recipe in more.items():
        data["selections"][name] = {"dim": 1, "recipe": recipe}
    data["mesh_settings"]["refinements"] = [{
        "selection": "Control", "size_min": 1e-3, "size_max": 2e-3, "dist_min": 0.0,
        "dist_max": 0.01}]
    return data


def _edit(data: dict[str, Any], name: str) -> dict[str, Any]:
    after = copy.deepcopy(data)
    after["selections"][name]["recipe"] = {"y": [0.04, 0.04]}
    return after


A = "Bottom of A"


@pytest.mark.parametrize("rule, more", [
    ({"ref": A}, {}), ({"adjacent": A}, {}), ({"status": "exterior", "adjacent": A}, {}),
    ({"union": [A, "Bottom of B"]}, {}), ({"intersection": [A, {"y": [0, 0]}]}, {}),
    ({"difference": ["Bottom of B", A]}, {}), ({"y": [0, 0], "include": [A]}, {}),
    ({"y": [0, 0], "exclude": [A]}, {}),
    ({"union": [{"intersection": [{"adjacent": A}, {"y": [0, 0]}]}]}, {}),
    ({"union": ["Middle"]}, {"Middle": {"adjacent": A}}),
])
def test_a_selection_that_a_mesh_control_uses_makes_the_mesh_stale(rule, more):
    data = _refined(rule, **more)
    assert classify_change(data, _edit(data, A)) == "mesh"
    assert classify_change(data, _edit(data, "Turned axes")) == "results"  # not used
    was = stage_signatures(data)["mesh"]
    assert stage_signatures(_edit(data, A))["mesh"] != was
    assert stage_signatures(_edit(data, "Turned axes"))["mesh"] == was


def test_a_reference_by_identity_is_followed():
    data = _refined({"union": ["0123456789abcdef"]})
    data["selections"][A]["uid"] = "0123456789abcdef"
    assert classify_change(data, _edit(data, A)) == "mesh"


def test_a_cycle_of_rules_ends_and_still_counts_as_used():
    data = _refined({"union": ["Loop"]}, Loop={"union": ["Control", A]})
    assert classify_change(data, _edit(data, A)) == "mesh"
    assert classify_change(data, _edit(data, "Turned axes")) == "results"


# ----------------------------------------------------------------------- radius of a curve


def _members(shapes: list[Any], rule: dict[str, Any], dim: int = 1) -> int:
    m = Model()
    m.geometry.extend(shapes)
    m.selections["Hit"] = Selection("Hit", dim, recipe=rule)
    return len(api.build(m).selection_resolution["Hit"]["tags"])


@pytest.mark.parametrize("r", [5e-6, 0.005, 5.0])
def test_a_circle_about_the_origin_lies_at_its_radius(r):
    circle = [ops.Circle("c", 0.0, 0.0, r)]
    tol = 1e-9 * r
    assert _members(circle, {"radius": [r, r]}) == 1
    assert _members(circle, {"radius": [r, r], "tolerance": tol}) == 1
    assert _members(circle, {"radius": [0.99 * r, 0.999 * r]}) == 0
    assert _members(circle, {"radius": [1.001 * r, None]}) == 0
    assert _members(circle, {"radius": [None, r]}, 2) == 1  # the disk inside it
    assert _members(circle, {"radius": [None, 0.99 * r]}, 2) == 0


def test_a_circle_beside_the_origin_has_its_true_extent():
    circle = [ops.Circle("c", 0.03, 0.04, 0.01)]  # its center is 50 mm away: 40 to 60 mm
    assert _members(circle, {"radius": [0.04, 0.06]}) == 1
    assert _members(circle, {"radius": [0.041, 0.06]}) == 0
    assert _members(circle, {"radius": [0.04, 0.059]}) == 0
    assert _members(circle, {"radius": [0.05, 0.05], "extent_mode": "center"}) == 1
    moved = {"radius": [0.01, 0.01], "frame": {"origin": [0.03, 0.04], "angle": 0.7}}
    assert _members(circle, moved) == 1


def test_a_line_that_crosses_a_radius_range_does_not_match():
    # y = 10 mm from x = -10 to 10 mm: 10 mm away in its middle, 14.14 mm at both ends
    box = [ops.Rectangle("b", -0.01, 0.01, 0.02, 0.02)]
    end = 0.01 * math.sqrt(2)
    assert _members(box, {"radius": [end, end], "tolerance": 1e-6}) == 0
    assert _members(box, {"radius": [0.01, end], "tolerance": 1e-6}) == 1


def test_an_arc_matches_its_own_radius_and_a_spline_never_matches_too_much():
    quarter = [ops.Point("o", 0.0, 0.0), ops.Point("a", 0.02, 0.0), ops.Point("b", 0.0, 0.02),
               ops.Arc("arc", "a", "o", "b"), ops.Line("l1", "o", "a"), ops.Line("l2", "b", "o"),
               ops.SurfaceFromCurves("s", ["l1", "arc", "l2"])]
    assert _members(quarter, {"radius": [0.02, 0.02], "tolerance": 1e-9}) == 1
    assert _members(quarter, {"radius": [None, 0.02], "tolerance": 1e-9}) == 3
    # a cut leaves arcs: the three quarters of the circle outside a corner square
    pacman = [ops.Circle("c", 0.0, 0.0, 0.02), ops.Rectangle("q", 0.0, 0.0, 0.03, 0.03),
              ops.Boolean("cut", "cut", ["c"], ["q"])]
    assert _members(pacman, {"radius": [0.02, 0.02], "tolerance": 1e-9}) == 1


def test_axisymmetric_radius_and_points_are_as_before():
    m = Model()
    m.analysis = "axisymmetric"
    m.geometry.append(ops.Rectangle("r", 0.01, 0.02, 0.01, 0.04))
    m.selections["In"] = Selection("In", 1, recipe={"radius": [0.01, 0.01]})
    m.selections["Dots"] = Selection("Dots", 0, recipe={"radius": [0.01, 0.01]})
    got = api.build(m).selection_resolution
    assert [len(got[k]["tags"]) for k in ("In", "Dots")] == [1, 2]
    c3d.test_every_fixture_rule_matches_the_boundaries_written_by_hand("planar")


def test_the_circle_rule_is_independent_of_the_entered_unit(tab):  # noqa: F811
    tab.call("create", {"title": "Ring"})
    size = {k: {"value": v, "unit": "mm"} for k, v in (("xc", 0), ("yc", 0), ("radius", 5))}
    tab.edit({"op": "add_geometry", "kind": "circle", "fields": size})
    for unit, r in (("mm", 5.0), ("m", 0.005), ("in", 5 / 25.4)):
        tab.edit({"op": "add_selection", "name": f"Rim {unit}",
                  "target": {"dim": 1, "radius": [r, r], "unit": unit}})
    ost = next(iter(tab.svc._open.values()))
    got = api.build(ost.native.model()).selection_resolution
    assert [len(got[f"Rim {u}"]["tags"]) for u in ("mm", "m", "in")] == [1, 1, 1]


