"""3C mesh plan and inspection: the plan is truthful and the realized mesh obeys it."""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from thermalfea import api
from thermalfea.model.model import Model
from thermalfea.model.serialize import to_json
from thermalfea.study import native_mesh, workbench_mesh
from thermalfea.study.native_draft import NativeDraft


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def mm(v: float) -> dict[str, Any]:
    return {"value": v, "unit": "mm"}


def rect(name: str, x: float) -> dict[str, Any]:
    return {"op": "add_geometry", "kind": "rectangle", "id": name,
            "fields": {"x": mm(x), "y": mm(0), "width": mm(50), "height": mm(40)}}


def side(part: str, **where: Any) -> dict[str, Any]:
    return {"part": part, "status": "exterior", "unit": "mm", **where}


def two_parts(*more: dict[str, Any], size: float = 5) -> Model:
    """Two 50 x 40 mm rectangles sharing the edge x = 50 mm."""
    ops = [rect("left", 0), rect("right", 50),
           {"op": "add_material", "name": "Solid",
            "fields": {"k": {"value": 50, "unit": "W/(m K)"}}},
           {"op": "add_part", "name": "Left part", "target": {"geometry": ["left"]},
            "material": "Solid", "thickness": mm(10)},
           {"op": "add_part", "name": "Right part", "target": {"geometry": ["right"]},
            "material": "Solid", "thickness": mm(10)},
           {"op": "set_mesh", "fields": {"global_size": mm(size)}}, *more]
    draft = NativeDraft(to_json(Model()), 0)
    draft.apply(ops, label="t", build=api.build)
    return draft.model()


def meshed(model: Model) -> tuple[Any, Any, dict[str, Any]]:
    built = api.build(model)
    mesh = api.mesh(model, built)
    return built, mesh, native_mesh.inspect(mesh, model, built)


def plan_of(model: Model) -> dict[str, Any]:
    return native_mesh.plan(model, api.build(model))


def rule(part_or_target: Any, table: str, **kw: Any) -> dict[str, Any]:
    return {"op": "set_mesh_rule", "rule": table, "target": part_or_target, **kw}


def statuses(plan: dict[str, Any]) -> dict[str, str]:
    return {r["kind"] + " " + r["label"]: r["status"] for r in plan["rules"]}


def corners(mesh: Any) -> list[tuple[str, np.ndarray]]:
    """(etype, xy of the corner nodes) of every cell, from the connectivity alone."""
    out = []
    for b in mesh.blocks:
        n = {3: 3, 6: 3, 4: 4, 8: 4}[b.conn.shape[1]]
        out += [(b.etype, mesh.nodes[row[:n], :2]) for row in b.conn]
    return out


def family_of_connectivity(mesh: Any) -> dict[str, int]:
    name = {3: "T3", 6: "T6", 4: "Q4", 8: "Q8"}
    return dict(Counter(name[b.conn.shape[1]] for b in mesh.blocks for _row in b.conn))


def signed_areas(mesh: Any) -> list[float]:
    out = []
    for _etype, xy in corners(mesh):
        x, y = xy[:, 0], xy[:, 1]
        out.append(0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
    return out


def check_mesh(mesh: Any, info: dict[str, Any], area: float = 2 * 0.002) -> None:
    areas = signed_areas(mesh)
    assert min(areas) > 0.0, "a cell is inverted or degenerate"
    assert sum(areas) == pytest.approx(area, rel=1e-9)
    assert info["families"] == family_of_connectivity(mesh)
    assert info["cells"] == sum(info["families"].values()) and info["nodes"] == len(mesh.nodes)


# ----------------------------------------------------------------------------- plan
def test_plan_global_only() -> None:
    plan = plan_of(two_parts())
    assert statuses(plan) == {"global Whole model": "effective"}
    assert [s["target_m"] for s in plan["surfaces"]] == [0.005, 0.005]
    assert plan["overridden"] == 0 and plan["too_large"] is None


def test_plan_part_targets_partly_and_overriding_the_global_size() -> None:
    one = plan_of(two_parts(rule("Left part", "part_sizes", size=mm(10))))
    assert statuses(one)["global Whole model"] == "partly"
    assert statuses(one)["part_sizes Left part"] == "effective"
    assert {s["part"]: s["target_m"] for s in one["surfaces"]} == {
        "Left part": 0.01, "Right part": 0.005}
    both = plan_of(two_parts(rule("Left part", "part_sizes", size=mm(10)),
                             rule("Right part", "part_sizes", size=mm(2))))
    assert statuses(both)["global Whole model"] == "overridden"
    # the shared edge takes the finer 2 mm, which the coarser part must say
    left = next(r for r in both["rules"] if r["label"] == "Left part")
    assert left["status"] == "effective" and "finer neighbour" in left["reason"]


def test_plan_local_rules_overridden_partly_and_effective() -> None:
    model = two_parts(
        rule("Left part", "part_sizes", size=mm(2)),
        # coarser than the 2 mm around it
        rule(side("Left part", x=[0, 0]), "curve_sizes", size=mm(4)),
        # finer than the 5 mm around it
        rule(side("Right part", x=[100, 100]), "curve_sizes", size=mm(1)),
        # two boundaries: 3 mm is coarser than the left 2 mm, finer than the right 5 mm
        {"op": "add_selection", "name": "Both tops", "target": {
            "dim": 1, "status": "exterior", "y": [40, 40], "unit": "mm"}},
        rule("Both tops", "curve_sizes", size=mm(3)))
    rows = [r for r in plan_of(model)["rules"] if r["kind"] == "curve_sizes"]
    assert {r["size_m"]: r["status"] for r in rows} == {
        0.004: "overridden", 0.001: "effective", 0.003: "partly"}
    assert all(r["reason"] for r in rows if r["status"] != "effective")
    assert plan_of(model)["overridden"] == 2


def test_plan_missing_rules() -> None:
    model = two_parts()
    model.mesh_settings.curve_sizes["gone"] = 0.001
    model.mesh_settings.curve_divisions["gone too"] = 3
    model.mesh_settings.structured_surfaces.append("lost")
    plan = plan_of(model)
    missing = {r["address"]: r["status"] for r in plan["rules"] if r["kind"] != "global"}
    assert missing == {"meshrule:curve_sizes:gone": "missing",
                       "meshrule:curve_divisions:gone too": "missing",
                       "meshrule:structured:lost": "missing"}


def test_plan_refuses_an_oversized_inspection() -> None:
    # 4000 mm2 / (sqrt(3)/4 * 0.02**2 mm2) = 23 million cells
    plan = plan_of(two_parts(size=0.02))
    assert plan["estimate"]["cells"] > 2e7 and "Nothing was generated" in plan["too_large"]


# -------------------------------------------------------------------------- realized
@pytest.mark.parametrize("left,right", [(10.0, 2.0), (2.0, 8.0)])
def test_part_targets_coarser_and_finer_than_global_are_realized(left: float,
                                                                 right: float) -> None:
    model = two_parts(rule("Left part", "part_sizes", size=mm(left)),
                      rule("Right part", "part_sizes", size=mm(right)))
    _built, mesh, info = meshed(model)
    check_mesh(mesh, info)
    # cells grade from the finer neighbour across the joint, so measure the far 12 mm
    for target, keep in ((left, lambda x: x < 0.012), (right, lambda x: x > 0.088)):
        far = [xy for _e, xy in corners(mesh) if keep(xy[:, 0].mean())]
        sides = np.concatenate(
            [np.linalg.norm(xy - np.roll(xy, -1, axis=0), axis=1) for xy in far])
        assert np.median(sides) == pytest.approx(target * 1e-3, rel=0.3)
        assert sides.max() < 1.7 * target * 1e-3
    # the far edge of each part is divided at its own target: 40 mm / target segments
    for x, target in ((0.0, left), (0.1, right)):
        ys = np.sort(mesh.nodes[np.isclose(mesh.nodes[:, 0], x), 1])
        assert np.diff(ys) == pytest.approx(target * 1e-3, rel=1e-6)
    by_part = {p["part"]: p["target_m"] for p in info["parts"]}
    assert by_part == {"Left part": left * 1e-3, "Right part": right * 1e-3}


@pytest.mark.parametrize("order,family", [(1, "T3"), (2, "T6")])
def test_triangles(order: int, family: str) -> None:
    model = two_parts({"op": "set_mesh", "fields": {"order": order}})
    _built, mesh, info = meshed(model)
    check_mesh(mesh, info)
    assert set(info["families"]) == {family}


def mapped(shape: str, order: int) -> Model:
    """Left part mapped with 5 x 4 cells, right part with 3 x 4."""
    ops = [{"op": "set_mesh", "fields": {"element_shape": shape, "order": order}},
           rule("Left part", "structured"), rule("Right part", "structured")]
    for name, x in (("lx", [0, 50]), ("rx", [50, 100])):
        for edge, y in (("b", 0), ("t", 40)):
            ops.append({"op": "add_selection", "name": name + edge, "target": {
                "dim": 1, "x": x, "y": [y, y], "unit": "mm"}})
    ops += [rule("lxb", "curve_divisions", count=5), rule("rxb", "curve_divisions", count=3),
            {"op": "add_selection", "name": "ends", "target": {
                "dim": 1, "status": "exterior", "x": [0, 0], "unit": "mm"}},
            rule("ends", "curve_divisions", count=4)]
    return two_parts(*ops)


@pytest.mark.parametrize("shape,order,family,cells", [
    # (5 + 3) * 4 = 32 quadrilaterals, or 64 triangles
    ("quad", 1, "Q4", 32), ("quad", 2, "Q8", 32), ("tri", 1, "T3", 64), ("tri", 2, "T6", 64),
])
def test_structured_surfaces(shape: str, order: int, family: str, cells: int) -> None:
    model = mapped(shape, order)
    _built, mesh, info = meshed(model)
    check_mesh(mesh, info)
    assert info["families"] == {family: cells}
    got = {b["selection"]: b["segments"] for b in info["controlled_boundaries"]}
    assert got == {"lxb": 5, "rxb": 3, "ends": 4}
    plan = plan_of(model)
    assert {s["source"] for s in plan["surfaces"]} == {"mapped mesh"}
    # the families the plan announces must be able to hold what is generated
    assert family in plan["settings"]["families"]


@pytest.mark.parametrize("order,absent", [(1, "Q4"), (2, "Q8")])
def test_plan_announces_no_quadrilaterals_for_mapped_triangles(order: int, absent: str) -> None:
    """Triangle shape with mapped parts generates triangles only; the plan must not say more."""
    model = mapped("tri", order)
    assert absent not in meshed(model)[2]["families"]
    assert absent not in plan_of(model)["settings"]["families"]


def test_mixed_families_are_counted_from_the_connectivity() -> None:
    """A mapped three-sided surface recombined to quads keeps triangles at one corner."""
    ops = [{"op": "add_geometry", "kind": "polygon", "id": "tri", "fields": {
        "vertices": {"points": [[0, 0], [40, 0], [0, 40]], "unit": "mm"}}},
        {"op": "add_material", "name": "Solid",
         "fields": {"k": {"value": 50, "unit": "W/(m K)"}}},
        {"op": "add_part", "name": "P", "target": {"geometry": ["tri"]}, "material": "Solid",
         "thickness": mm(10)},
        {"op": "set_mesh", "fields": {"global_size": mm(10), "element_shape": "quad"}},
        rule("P", "structured")]
    draft = NativeDraft(to_json(Model()), 0)
    draft.apply(ops, label="t", build=api.build)
    model = draft.model()
    _built, mesh, info = meshed(model)
    check_mesh(mesh, info, area=0.5 * 0.04 * 0.04)
    assert set(info["families"]) == {"Q4", "T3"}, info["families"]
    assert set(plan_of(model)["settings"]["families"]) >= set(info["families"])


def test_explicit_divisions_are_realized() -> None:
    model = two_parts(rule(side("Left part", x=[0, 0]), "curve_divisions", count=7))
    _built, mesh, info = meshed(model)
    check_mesh(mesh, info)
    [row] = info["controlled_boundaries"]
    assert row["segments"] == 7 and row["sides"]["min_m"] == pytest.approx(0.04 / 7)
    assert row["sides"]["max_m"] == pytest.approx(0.04 / 7)
    assert int(np.isclose(mesh.nodes[:, 0], 0.0).sum()) == 8  # 7 sides, 8 nodes


def test_content_id_follows_the_mesh_only() -> None:
    model = two_parts()
    first = meshed(model)[2]["mesh_id"]
    assert meshed(model)[2]["mesh_id"] == first  # repeatable
    model.name = "Other name"
    model.materials["Solid"].k.value = 7.0
    model.regions[0].thickness = 0.5
    _b, mesh, info = meshed(model)
    assert info["mesh_id"] == first == workbench_mesh.content_id(mesh)
    model.mesh_settings.global_size = 0.004
    second = meshed(model)[2]["mesh_id"]
    model.mesh_settings.order = 2
    third = meshed(model)[2]["mesh_id"]
    assert len({first, second, third}) == 3
    moved = meshed(two_parts())[1]
    moved.nodes[0, 0] += 1e-9
    assert native_mesh.content_id(moved) != first
    assert math.isfinite(moved.nodes[0, 0])
