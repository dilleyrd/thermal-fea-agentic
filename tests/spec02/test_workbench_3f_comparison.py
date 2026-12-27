"""3F: Evaluate, ``compare_runs`` and ``compare_results`` share one comparison rule (F17)."""

from __future__ import annotations

import copy
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask
from test_workbench_3a_study import plate
from test_workbench_3b_assistant import session
from test_workbench_3c_assistant import _isolate_env, lab  # noqa: F401
from test_workbench_3e_connection import R1, R2
from test_workbench_3e_live_findings import _runs

from thermalfea.study import comparison as rule
from thermalfea.study.workbench_results import compact_compare


# --------------------------------------------------------------------------- the rule itself
def _target(**more: Any) -> dict[str, Any]:
    t = {"name": "Hot", "uid": "u1", "kind": "FixedTemperature", "role": None, "located": True,
         "scale_m": 0.1, "dim": 1, "measure": 0.04, "center_m": [0.0, 0.02],
         "extent_m": {"x": [0.0, 0.0], "y": [0.0, 0.04]}, "length_m": 0.04, "area_m2": 4e-4,
         "owners": ["p1"], "owner_names": ["Left"], **more}
    (x0, x1), (y0, y1) = t["extent_m"]["x"], t["extent_m"]["y"]
    member = {"dim": 1, "center": t["center_m"], "box": [x0, y0, x1, y1], "depth_m": 0.01,
              "measure": t["measure"], "owners": t["owners"], "moment": None,
              "ends": [[x0, y0], [x1, y1]]}
    return {"members": [member], **t}


def _reading(*loads: tuple[dict[str, Any], float], **basis: Any) -> dict[str, Any]:
    return {"targets": {t["name"]: t for t, _w in loads},
            "heat_W": {t["name"]: w for t, w in loads},
            "basis": {"kind": "steady", "time_s": 0.0, "axisymmetric": False, **basis}}


def _one(a: Any, b: Any) -> dict[str, Any]:
    (row,) = rule.heat_rows(a, b)
    return row


def test_the_difference_is_signed_and_the_percentage_uses_the_baseline() -> None:
    a, b = _reading((_target(), 10.0)), _reading((_target(), 9.0))
    row, back = _one(a, b), _one(b, a)
    assert (row["difference"], row["percent"]) == (-1.0, pytest.approx(-10.0))
    assert (back["difference"], back["percent"]) == (1.0, pytest.approx(100 / 9))
    cold = _one(_reading((_target(), -10.0)), _reading((_target(), -9.0)))
    assert (cold["difference"], cold["percent"]) == (1.0, pytest.approx(-10.0))  # less heat


@pytest.mark.parametrize(("change", "code"), [
    ({"owners": ["p2"], "owner_names": ["Right"]}, "owner_changed"),
    ({"extent_m": {"x": [0.1, 0.1], "y": [0.0, 0.04]}, "center_m": [0.1, 0.02]}, "extent_changed"),
    ({"measure": 0.03}, "extent_changed"),
    ({"area_m2": 8e-4}, "area_changed"),
    ({"located": False}, "target_unknown")])
def test_another_place_keeps_both_readings_and_gives_no_difference(
        change: dict[str, Any], code: str) -> None:
    row = _one(_reading((_target(), 10.0)), _reading((_target(**change), 9.0)))
    assert (row["baseline"], row["comparison"]) == (10.0, 9.0)
    assert (row["difference"], row["percent"], row["reason_code"]) == (None, None, code)
    assert row["reason"] and row["percent_reason"] == row["reason"]


def test_a_name_is_not_an_identity() -> None:
    """The load was renamed, and another load took its old name."""
    left = _target(name="Edge", uid="u1")
    right = _target(name="Edge", uid="u2", owners=["p2"], center_m=[0.1, 0.02],
                    extent_m={"x": [0.1, 0.1], "y": [0.0, 0.04]})
    a = _reading((left, 10.0), ({**right, "name": "Other"}, -10.0))
    b = _reading((right, -9.0), ({**left, "name": "Inlet"}, 9.0))
    rows = {(r["baseline_name"], r["comparison_name"]): r["difference"]
            for r in rule.heat_rows(a, b)}
    assert rows == {("Edge", "Inlet"): -1.0, ("Other", "Edge"): 1.0}
    # the same name on another place, with no other clue: shown on one line, not subtracted
    row = _one(_reading((left, 10.0)), _reading((right, -9.0)))
    assert row["difference"] is None and row["reason_code"] == "owner_changed"
    # a load that was removed and made again at the same place is the same target
    assert _one(_reading((left, 10.0)), _reading(({**left, "uid": "u9"}, 9.0)))["difference"] == -1


def test_absent_and_zero_are_not_the_same() -> None:
    a = _reading((_target(), 10.0))
    gone = _one(a, _reading())
    assert gone["comparison"] is None and gone["difference"] is None
    assert gone["reason_code"] == "absent_in_comparison"
    other = _target(name="Plug", uid="u3", center_m=[0.05, 0.0])
    a, b = (_reading((_target(), 10.0), (other, w)) for w in (0.0, 1.0))
    row = rule.heat_rows(a, b)[1]
    assert row["difference"] == 1.0 and row["percent"] is None
    assert "too small" in row["percent_reason"] and row["reason"] is None
    residue = _reading((_target(), 10.0), (other, 1e-12))
    assert rule.heat_rows(residue, b)[1]["percent"] is None


def test_other_times_and_other_time_bases_are_not_subtracted() -> None:
    def code(x: dict[str, Any], y: dict[str, Any]) -> str | None:
        return _one(_reading((_target(), 1.0), **x), _reading((_target(), 2.0), **y))["reason_code"]
    moving = {"kind": "transient"}
    assert code({**moving, "time_s": 5.0}, {**moving, "time_s": 5.0}) is None
    assert code({**moving, "time_s": 5.0}, {**moving, "time_s": 6.0}) == "different_times"
    assert code({}, moving) == "time_basis"
    assert code({}, {"axisymmetric": True}) == "different_symmetry"


# --------------------------------------------------------- real runs, through all three surfaces
def _direct(c: Any, auth: dict[str, str], ids: list[str]) -> list[dict[str, Any]]:
    return c.ok("/api/study/result/compare", {**auth, "run_ids": ids})["result"]["loads"]


def _heat(rows: list[dict[str, Any]]) -> dict[str, tuple[Any, ...]]:
    return {r["id"][2:]: (r["baseline"], r["comparison"], r["delta"], r.get("percent"))
            for r in rows if r["id"].startswith("Q:")}


def _path(c: Any) -> Any:
    return next(iter(c.server.study_service._open.values())).path


def test_the_drilled_joint_gives_the_same_difference_everywhere(lab):  # noqa: F811
    c = lab
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, R2)
    direct = _direct(c, auth, [r1, r2])
    # drilling renumbers the geometry curves and every node; the edges are still the same
    assert len(direct) == 2 and all(x["delta"] is not None for x in direct)
    want = {x["name"]: (x["baseline"], x["comparison"], x["delta"], x["percent"]) for x in direct}
    assert max(d for *_v, d, _p in want.values()) == pytest.approx(0.297, abs=0.02)
    assert _heat(compact_compare(_path(c), [r1, r2])["rows"]) == want  # compare_runs
    back = {x["name"]: x for x in _direct(c, auth, [r2, r1])}
    assert all(back[n]["delta"] == -v[2] for n, v in want.items())
    handle, conv = session(c, auth, results=[r1, r2])
    got = ask(c, handle, conv, "q1", "Compare the two runs at (80, 20) mm.")["operations"][0]
    assert got["tool"] == "compare_results"
    assert {x["name"]: (x["baseline"], x["comparison"], x["delta"], x["percent"])
            for x in got["result"]["result"]["loads"]} == want
    assert "100 × difference ÷ baseline" in got["result"]["result"]["percent_of"]


def test_a_plate_gives_the_same_difference_everywhere(lab):  # noqa: F811
    from test_workbench_3a1_assistant_scope import save as save_plate
    from test_workbench_3b_assistant import solve

    c = lab
    _v, auth = new_study(c)
    runs = []
    for i, k in enumerate((50, 25)):
        body = copy.deepcopy(plate())
        body["material"] = {"name": "Steel", "k": {"value": k, "unit": "W/(m K)"}}
        save_plate(c, auth, body, i, f"op-3f-plate-{i}")
        runs.append(solve(c, auth))
    want = {x["name"]: (x["baseline"], x["comparison"], x["delta"], x["percent"])
            for x in _direct(c, auth, runs)}
    assert _heat(compact_compare(_path(c), runs)["rows"]) == want
    assert [v[3] for v in want.values()] == [pytest.approx(-50.0)] * 2
