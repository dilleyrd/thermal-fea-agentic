"""3E: faults that the first live study with a language model showed (offline replays)."""

from __future__ import annotations

from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask
from test_workbench_3b_assistant import session, solve
from test_workbench_3c_assistant import _isolate_env, lab, save, seq  # noqa: F401
from test_workbench_3e_connection import R1, R2, R3, R4

from thermalfea.core.errors import ModelError
from thermalfea.model.model import Model
from thermalfea.study.native_ops import OpContext, apply_operations, catalog
from thermalfea.study.workbench_compare import compare
from thermalfea.study.workbench_engineering import make_engineering_source, scoped_disclosure


def _runs(c: Any, auth: dict[str, str], *steps: list[dict[str, Any]]) -> list[str]:
    out = []
    for ops in steps:
        c.ok("/api/study/model/edit", {**auth, "draft_seq": seq(c), "label": "x",
                                       "operations": ops})
        save(c, auth)
        out.append(solve(c, auth))
    return out


def test_a_comparison_names_the_hole_and_the_mesh_change(lab):  # noqa: F811
    """The live run read "no input differences" between a plate with and without a hole."""
    c = lab
    _v, auth = new_study(c)
    r1, r2 = _runs(c, auth, R1, R2)
    handle, conv = session(c, auth, results=[r1, r2])
    res = ask(c, handle, conv, "q1", "Compare the two runs at (80, 20) mm.")
    got = res["operations"][0]["result"]
    hole = [x for x in got["input_differences"] if x.startswith("Added geometry step")]
    assert len(hole) == 2 and not [x for x in got["input_differences"] if "load" in x]
    direct = c.ok("/api/study/result/compare", {**auth, "run_ids": [r1, r2]})
    assert direct["input_differences"] == got["input_differences"]
    assert [direct["result"][k]["run_id"] for k in ("baseline", "comparison")] == [r1, r2]
    (r4,) = _runs(c, auth, [*R3, *R4])
    mesh = c.ok("/api/study/result/compare", {**auth, "run_ids": [r2, r4]})["input_differences"]
    assert any("smallest size 0.125 mm" in x for x in mesh), mesh  # the study's units
    assert mesh and all(x.startswith(("Mesh:", "Added selection Rim")) for x in mesh), mesh
    assert c.ok("/api/study/result/compare", {
        **auth, "run_ids": [r4, r4]})["input_differences"] == []


def test_unknown_differences_are_never_reported_as_none() -> None:
    run = {"eligible": True, "case": {}, "edges": [], "mesh": {}, "reactions": [],
           "heat": {"heat_W": {}, "targets": {}, "basis": {
               "kind": "steady", "time_s": 0.0, "axisymmetric": False}}}
    a, b = {**run, "run_id": "a"}, {**run, "run_id": "b"}
    assert "not determined" in compare(a, b)["attribution"]
    assert "No input differs" in compare(a, b, [])["attribution"]
    out = compare(a, b, ["Added geometry step hole"])
    assert out["input_differences"] == ["Added geometry step hole"]
    assert "changes the mesh" in out["attribution"]


def test_the_consent_names_the_model_differences_of_two_runs() -> None:
    runs = [{"run_id": f"run-{k}", "revision": k, "role": role}
            for k, role in ((1, "baseline"), (2, "comparison"))]
    one = scoped_disclosure({"grants": {"results": runs[:1]}}, [])
    two = scoped_disclosure({"grants": {"results": runs}}, [])
    assert not any("differences between" in x for x in one["sent"])
    assert any("differences between the two solved models" in x for x in two["sent"])
    assert "the model's names and dimensions" in one["not_sent"]
    assert "the rest of the model" in two["not_sent"]


def test_the_header_says_when_nothing_is_saved_and_the_tool_what_radius_means() -> None:
    """The live run asked to read an unsaved study, and took ``radius`` for the hole's radius."""
    for grants in (None, {"model": True}):
        first, later = (make_engineering_source(
            {"study_key": "study-1", "saved_revision": rev, "grants": grants}).header()
            for rev in (0, 1))
        assert "Study revision Rev0. No approved model exists yet." in first
        assert "Study revision Rev1 is the current approved model." in later
        assert "No approved" not in later
    assert "not its own radius" in str(catalog())


def test_a_wrong_mesh_field_is_named_with_the_right_ones() -> None:
    """The live run was sent to set_mesh_rule for a global size, and stopped."""
    text = next(str(x) for x in catalog() if x["op"] == "set_mesh")
    assert "global_size" in text
    size = {"value": 5, "unit": "mm"}

    def refusal(field: str) -> str:
        with pytest.raises(ModelError) as err:
            apply_operations(OpContext(Model(), build=lambda _m: None),
                             [{"op": "set_mesh", "fields": {field: size}}])
        return str(err.value)

    assert "no field element_size; it has global_size, order" in refusal("element_size")
    assert "set_mesh_rule" not in refusal("element_size")
    assert "set_mesh_rule" in refusal("part_sizes")
