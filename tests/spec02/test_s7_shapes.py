"""S7: typed model creation from dimensions beyond rectangles (A05): polygon and circle parts."""

from __future__ import annotations

import math
from typing import Any

import pytest
from spec02_helpers import SLAB

from thermalfea import api

L_SHAPE = [[0, 0], [100, 0], [100, 40], [40, 40], [40, 100], [0, 100]]  # mm
L_AREA = (100 * 100 - 60 * 60) * 1e-6  # m^2


def _create(study, parts: list[dict[str, Any]], *, analysis: str = "planar",
            unit: bool = True, op: str = "mk") -> dict[str, Any]:
    args: dict[str, Any] = {"operation_id": op, "name": "Shapes", "analysis": analysis,
                            "parts": parts}
    if unit:
        args["length_unit"] = "mm"
    if analysis == "planar":
        args["depth"] = {"value": 100, "unit": "mm"}
    return study.call("create_model_from_dimensions", args)


def _domains(study) -> list[dict[str, Any]]:
    model, _ = study.session.snapshot()
    return api.inspect_geometry(model, study.session.built(model))["domains"]


def test_l_shaped_polygon_builds_with_one_member_and_correct_area(study):
    out = _create(study, [{"name": "Bracket", "shape": "polygon", "points": L_SHAPE,
                           "material": SLAB}])
    assert out["status"] == "applied", out
    sel = study.call("inspect_target", {"selection": "Bracket body"})
    assert sel["target"]["members"] == 1, sel
    domains = _domains(study)
    assert len(domains) == 1
    assert domains[0]["measure"] == pytest.approx(L_AREA, rel=1e-9)


def test_circle_area_is_pi_r_squared(study):
    out = _create(study, [{"name": "Rod", "shape": "circle", "cx": 5, "cy": -3, "radius": 20,
                           "material": SLAB}])
    assert out["status"] == "applied", out
    assert study.call("inspect_target", {"selection": "Rod body"})["target"]["members"] == 1
    assert _domains(study)[0]["measure"] == pytest.approx(math.pi * 0.02**2, rel=1e-6)


def test_rectangle_and_polygon_share_an_edge_as_continuity(study):
    out = _create(study, [
        {"name": "Plate", "x": -50, "y": 0, "width": 50, "height": 100, "material": SLAB},
        {"name": "Bracket", "shape": "polygon", "points": L_SHAPE, "material": SLAB},
    ])
    assert out["status"] == "applied", out
    audit = study.call("audit_model")
    shared = [i for i in audit["interfaces"] if i["treatment"] == "continuity"]
    assert shared, audit


def test_default_mesh_size_uses_polygon_extent_and_circle_diameter(study):
    out = _create(study, [
        {"name": "Bracket", "shape": "polygon", "points": [[0, 0], [80, 0], [80, 20], [0, 20]],
         "material": SLAB},
        {"name": "Rod", "shape": "circle", "cx": 200, "cy": 0, "radius": 30, "material": SLAB},
    ])
    assert out["status"] == "applied", out
    model, _ = study.session.snapshot()
    assert model.mesh_settings.global_size == pytest.approx(0.020 / 4.0, rel=1e-12)


BOW_TIE = [[0, 0], [10, 10], [10, 0], [0, 12]]  # nonzero net area, edges 1 and 3 cross


@pytest.mark.parametrize("part, analysis, unit, needle", [
    ({"shape": "polygon", "points": [[0, 0], [1, 1]]}, "planar", True, "at least 3"),
    ({"shape": "polygon", "points": BOW_TIE}, "planar", True, "intersect"),
    ({"shape": "polygon", "points": [[0, 0], [5, 5], [10, 10]]}, "planar", True, "zero area"),
    ({"shape": "polygon", "points": [[0, 0], [10, 0], [10, 10]]}, "planar", False, "length_unit"),
    ({"shape": "circle", "cx": 0, "cy": 0, "radius": 5}, "axisymmetric", True, "axisymmetric"),
    ({"shape": "triangle"}, "planar", True, "unknown shape"),
    ({"shape": "polygon", "points": [[-5, 0], [10, 0], [10, 10]]}, "axisymmetric", True,
     "nonnegative"),
    ({"shape": "circle", "cx": 0, "cy": 0, "radius": -5}, "planar", True, "positive"),
    ({"shape": "circle", "cx": 0, "cy": 0}, "planar", True, "radius"),
])
def test_invalid_shapes_are_refused_with_a_message_naming_the_part(
        study, part, analysis, unit, needle):
    out = _create(study, [{"name": "Bad", "material": SLAB, **part}], analysis=analysis,
                  unit=unit)
    assert out["status"] == "error", out
    text = str(out).lower()
    assert needle.lower() in text, out
    if unit:  # a missing length_unit is refused by the tool schema before any part is read
        assert "bad" in text, out
