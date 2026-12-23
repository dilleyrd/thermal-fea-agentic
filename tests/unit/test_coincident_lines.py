"""Coincident lines of two parts keep their identity through a later boolean (3C drift audit)."""

from thermalfea import api
from thermalfea.model import geometry_ops as g
from thermalfea.model.model import Model


def quad(name: str, corners: list[tuple[float, float]]) -> list[g.GeometryOp]:
    ops: list[g.GeometryOp] = [g.Point(f"{name}p{i}", *xy) for i, xy in enumerate(corners)]
    ops += [g.Line(f"{name}l{i}", f"{name}p{i}", f"{name}p{(i + 1) % 4}") for i in range(4)]
    return [*ops, g.SurfaceFromCurves(f"{name}s", [f"{name}l{i}" for i in range(4)])]


def test_shared_edge_lines_survive_a_cut_elsewhere() -> None:
    ops = [*quad("a", [(0, 0), (1, 0), (1, 1), (0, 1)]),
           *quad("b", [(1, 0), (2, 0), (2, 1), (1, 1)]),
           g.Rectangle("h", 0.4, 0.4, 0.2, 0.2), g.Boolean("cut", "cut", ["as"], ["h"])]
    built = api.build(Model(name="lines", geometry=ops))
    # al1 and bl3 are the same edge x = 1, drawn once for each part
    assert len(built.op_entities["al1"]) == len(built.op_entities["bl3"]) == 1
    assert built.op_entities["al1"] == built.op_entities["bl3"]
    assert [len(built.entities(d)) for d in (0, 1, 2)] == [10, 11, 2]
