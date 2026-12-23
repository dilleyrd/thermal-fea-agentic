"""3C correction: stored steps that must agree, the owner's solve limits, and load groups.

Real local workers in disposable studies; damage is written to those files only and taken back.
The offline fixture stands in for a model. No provider is contacted.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import Client, ask, stop
from test_workbench_3b_assistant import offline, session
from test_workbench_3c_assistant import adopt, save, seq
from test_workbench_3c_native import Tab, heat, kelvin, mm, two_parts

from thermalfea.core.errors import ModelError
from thermalfea.solver import run as solver_run
from thermalfea.solver.step_data import require_aligned
from thermalfea.study import analyst, authority
from thermalfea.study import workbench_verify as verify
from thermalfea.study.jobs import JobQueue

ENERGY = {"spec": {"type": "energy"}}
SOLID = {"rho": {"value": 8000, "unit": "kg/m³"}, "cp": {"value": 500, "unit": "J/(kg·K)"}}


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture()
def tab(tmp_path: Path) -> Any:
    t = Tab(tmp_path / "studies")
    t.call("create", {"title": "Correction"})
    yield t
    t.svc.shutdown()


@pytest.fixture()
def lab(tmp_path: Path) -> Any:
    server, c = offline(tmp_path)
    yield c
    stop(server)


def transient(end: float = 4.0) -> list[dict[str, Any]]:
    ops = [{**op, "fields": {**op["fields"], **SOLID}} if op["op"] == "add_material" else op
           for op in two_parts(contact=False, size=10)]
    return [*ops, {"op": "set_analysis", "fields": {
        "kind": "transient", "end_time": {"value": end, "unit": "s"}, "auto_timestep": False,
        "initial_dt": {"value": 1, "unit": "s"}}},
        {"op": "set_initial", "kind": "uniform", "value": kelvin(300)}]


def h5(tab: Tab, rid: str) -> Path:
    return next(tab.svc.root.glob(f"*/runs/{rid}/case.tfea.h5"))


def evidence(tab: Tab, rid: str) -> dict[str, Any]:
    return next(r for r in tab.call("state")["runs"] if r["run_id"] == rid)


def resize(name: str, by: int) -> Callable[[h5py.File], None]:
    def go(f: h5py.File) -> None:
        ds = f[name]
        last = ds[-1]
        ds.resize((ds.shape[0] + by, *ds.shape[1:]))
        if by > 0:
            ds[-1] = last
    return go


def drop_middle_time(f: h5py.File) -> None:
    last = f["steps/time"][-1]
    resize("steps/time", -1)(f)
    f["steps/time"][-1] = last


def put(name: str, at: Any, value: float) -> Callable[[h5py.File], None]:
    def go(f: h5py.File) -> None:
        f[name][at] = value
    return go


# ------------------------------------------------------------------- R1: stored steps agree
def test_every_uneven_history_of_a_transient_run_is_refused_everywhere(tab: Tab) -> None:
    tab.edit(*transient())
    tab.save()
    rid = tab.run()
    path = h5(tab, rid)
    good = path.read_bytes()
    with h5py.File(path, "r") as f:
        n = f["steps/time"].shape[0]
        assert f["steps/energy"].shape[0] == n == 5
    cases = [("steps/energy", resize("steps/energy", -1), f"steps/energy holds {n - 1} step(s)"),
             ("time", drop_middle_time, f"steps/time holds {n - 1} step(s)"),
             ("dt", resize("steps/dt", -1), "steps/dt holds"),
             ("iterations", resize("steps/iterations", -1), "steps/iterations holds"),
             ("converged", resize("steps/converged", -1), "steps/converged holds"),
             ("heat", resize("reactions/0", -1), "reactions/0 (Hot side) holds"),
             ("longer", resize("steps/energy", 1), f"steps/energy holds {n + 1} step(s)"),
             ("order", put("steps/time", 2, 0.5), "do not increase"),
             ("value", put("steps/energy", (3, 0), np.nan), "not finite at step 3")]
    for label, damage, text in cases:
        with h5py.File(path, "r+") as f:
            damage(f)
        run = evidence(tab, rid)
        assert run["evidence"] == "invalid", label
        assert text in str(run["evidence_problems"]), (label, run["evidence_problems"])
        assert tab.call("state")["study"]["model_state"] != "solved"
        out = tab.call("result/history", {"run_id": rid, **ENERGY})
        assert out["eligible"] is False, label
        out = tab.call("export/chart_csv", {"run_id": rid, "reading": "history", **ENERGY})
        assert "file" not in out, label
        assert verify.read(path.parents[2])["runs"][0]["verified"] is False, label
        out = tab.call("run/prepare")
        assert out["status"] == "evidence_invalid" and out["submitted"] is False, label
        path.write_bytes(good)
    assert evidence(tab, rid)["evidence"] == "verified"
    assert len(tab.call("state")["runs"]) == 1  # nothing was repaired, re-solved or rebound
    out = tab.call("result/history", {"run_id": rid, **ENERGY})["result"]
    assert {len(s["values"]) for s in out["series"]} == {len(out["times"])} == {n}


def cooled_wall() -> list[dict[str, Any]]:
    """The hot part with a water stream along its left side."""
    def side(x: float) -> dict[str, Any]:
        return {"part": "Left part", "status": "exterior", "x": [x, x], "unit": "mm"}

    base = [op for op in two_parts(contact=False, size=10)
            if op.get("name") not in ("Hot side", "Cold side")]
    return [*base, {"op": "add_selection", "name": "West", "target": side(0)},
            {"op": "add_load", "kind": "fixed_temperature", "name": "Hot side",
             "target": {"part": "Right part", "status": "exterior", "x": [100, 100],
                        "unit": "mm"}, "fields": {"T": kelvin(400)}},
            {"op": "add_stream", "name": "Coolant", "fields": {
                "fluid": "Water", "mode": "through_plane", "walls": ["West"],
                "flow_area": {"value": 100, "unit": "mm^2"}, "wetted_perimeter": mm(40),
                "T_inlet": kelvin(300), "mass_flow": {"value": 0.01, "unit": "kg/s"}}}]


def test_a_short_stream_history_is_refused_and_another_run_stays_verified(tab: Tab) -> None:
    tab.edit(*cooled_wall())
    tab.save()
    first = tab.run()
    tab.edit({"op": "edit_load", "load": "Hot side", "fields": {"T": kelvin(410)}})
    tab.save()
    second = tab.run()
    path = h5(tab, first)
    good = path.read_bytes()
    with h5py.File(path, "r") as f:
        stream = {k: v.shape for k, v in f["fluid/0"].items()}
        assert stream["heat"] == (1,)
        optional = [k for k in ("mass_flow", "Re", "dp") if k in stream]
    for label, damage, text in (
            ("short", resize("fluid/0/heat", -1), "fluid/0/heat (Coolant) holds 0 step(s), 1"),
            ("long", resize("fluid/0/heat", 1), "fluid/0/heat (Coolant) holds 2 step(s), 1"),
            ("outlet", resize("fluid/0/T_out", -1), "fluid/0/T_out (Coolant) holds 0"),
            ("value", put("fluid/0/T_out", 0, np.nan), "T_out of stream Coolant is not finite")):
        with h5py.File(path, "r+") as f:
            damage(f)
        assert text in str(evidence(tab, first)["evidence_problems"]), label
        assert evidence(tab, first)["evidence"] == "invalid", label
        assert evidence(tab, second)["evidence"] == "verified", label
        assert tab.call("state")["study"]["model_state"] == "solved", label
        spec = {"spec": {"type": "stream", "name": "Coolant", "columns": ["heat"]}}
        assert tab.call("result/history", {"run_id": first, **spec})["eligible"] is False
        assert tab.call("result/history", {"run_id": second, **spec})["eligible"] is True
        path.write_bytes(good)
    for name in optional:  # a value that does not apply is stored as NaN and stays accepted
        with h5py.File(path, "r+") as f:
            f[f"fluid/0/{name}"][0] = np.nan
        assert evidence(tab, first)["evidence"] == "verified", name
        path.write_bytes(good)
    assert evidence(tab, first)["evidence"] == "verified"


def test_a_continued_run_may_miss_early_values_of_a_later_load_only(tab: Tab) -> None:
    tab.edit(*transient(3))
    tab.save()
    first = tab.run()
    tab.edit({"op": "add_load", "kind": "heat_flux", "name": "Late flux",
              "target": {"part": "Left part", "status": "exterior", "y": [40, 40], "unit": "mm"},
              "fields": {"q": {"value": 1000, "unit": "W/m²"}}},
             {"op": "set_analysis", "fields": {"end_time": {"value": 6, "unit": "s"}}})
    tab.save()
    second = tab.run(continue_from=first)
    path = h5(tab, second)
    good = path.read_bytes()
    with h5py.File(path, "r") as f:
        names = {ds.attrs["name"]: key for key, ds in f["reactions"].items()}
        late = f[f"reactions/{names['Late flux']}"][()]
    assert np.isnan(late[1:4]).all() and np.isfinite(late[4:]).all()
    assert evidence(tab, second)["evidence"] == "verified"
    hot = f"reactions/{names['Hot side']}"
    for label, damage, text in (
            ("early", put(hot, 2, np.nan), "heat flow of Hot side is not finite at step 2"),
            ("late", put(f"reactions/{names['Late flux']}", 5, np.nan),
             "heat flow of Late flux is not finite at step 5"),
            ("short", resize(hot, -1), "holds 6 step(s), 7 expected")):
        with h5py.File(path, "r+") as f:
            damage(f)
        run = evidence(tab, second)
        assert run["evidence"] == "invalid" and text in str(run["evidence_problems"]), (
            label, run["evidence_problems"])
        path.write_bytes(good)
    assert evidence(tab, second)["evidence"] == "verified"


def test_uneven_files_cannot_start_another_run_or_be_opened(
        tab: Tab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tab.edit(*transient(2))
    tab.save()
    rid = tab.run()
    copy = tmp_path / "uneven.h5"
    copy.write_bytes(h5(tab, rid).read_bytes())
    require_aligned(copy)
    with h5py.File(copy, "r+") as f:
        resize("steps/energy", -1)(f)
    with pytest.raises(ModelError, match=r"steps/energy holds 2 step\(s\), 3 expected"):
        require_aligned(copy)
    monkeypatch.setattr(solver_run, "check_restart_compatible", lambda path, problem: None)
    with pytest.raises(ModelError, match="do not agree"):
        solver_run.read_restart_state(None, copy)  # type: ignore[arg-type]


# ---------------------------------------------------------------- R2: the owner's solve limits
def limits_of(tab: Tab) -> dict[str, Any]:
    return tab.call("state")["jobs"]["allowance"]


def seen(a: dict[str, Any]) -> dict[str, Any]:
    return {k: a[k]["limit"] for k in ("solve_attempts", "wall_time_s", "job_wall_time_s")}


def new_limits(tab: Tab, status: int = 200, shown: Any = None, **change: Any) -> dict[str, Any]:
    now = seen(limits_of(tab))
    return tab.call("run/limits", {"limits": {**now, **change}, "seen": shown or now}, status)


def settle(tab: Tab) -> dict[str, Any]:
    for _ in range(300):
        job = tab.call("run/status")["jobs"]
        if job["active"] is None and job["job"]["final"]:
            return job["job"]
        time.sleep(0.1)
    raise AssertionError("the job did not settle")


def submit(tab: Tab, plan: dict[str, Any], status: int = 200) -> dict[str, Any]:
    return tab.call("run/submit", {"plan_id": plan["plan_id"],
                                   "plan_digest": plan["plan_digest"]}, status)


def test_an_exhausted_study_runs_again_only_after_the_owner_sets_a_limit(
        tab: Tab, monkeypatch: pytest.MonkeyPatch) -> None:
    tab.edit(*two_parts(size=10))
    tab.save()
    assert seen(limits_of(tab)) == {"solve_attempts": 12, "wall_time_s": 1800.0,
                                    "job_wall_time_s": 600.0}
    plan = tab.call("run/prepare")["run_plan"]
    out = new_limits(tab, solve_attempts=1, job_wall_time_s=1)
    assert out["allowance"]["job_wall_time_s"]["limit"] == 1.0
    assert tab.call("state")["run_plan"] is None
    assert submit(tab, plan, 409)["error_code"]  # the plan described the earlier limits
    assert tab.call("state")["jobs"]["job"] is None
    orig = JobQueue.submit
    with monkeypatch.context() as m:
        m.setattr(JobQueue, "submit",
                  lambda self, j, **kw: orig(self, j, **{**kw, "fault": "hang"}))
        plan = tab.call("run/prepare")["run_plan"]
        assert plan["ready"] and plan["wall_time_s"] == 1.0
        submit(tab, plan)
        assert tab.call("run/limits", {"limits": seen(limits_of(tab)),
                                       "seen": seen(limits_of(tab))}, 409)
        job = settle(tab)
    assert job["phase"] == "timeout" and "1 s" in job["reason"]
    used = limits_of(tab)
    assert used["solve_attempts"]["left"] == 0 and used["wall_time_s"]["used"] >= 1.0
    plan = tab.call("run/prepare")["run_plan"]
    assert not plan["ready"] and plan["problems"][0]["code"] == "budget_exhausted"
    assert "all 1 solve attempts" in plan["problems"][0]["message"]
    assert submit(tab, plan, 409)["error_code"]
    assert len(tab.call("state")["runs"]) == 1
    stale = {**seen(used), "solve_attempts": 12}
    out = new_limits(tab, 409, shown=stale, solve_attempts=20)
    assert out["error_code"] == "limits_changed"
    assert limits_of(tab)["solve_attempts"]["limit"] == 1
    out = new_limits(tab, solve_attempts=3, job_wall_time_s=60)
    assert out["allowance"]["solve_attempts"] == {"limit": 3, "used": 1, "left": 2, "default": 12}
    assert out["allowance"]["wall_time_s"]["used"] == used["wall_time_s"]["used"]
    plan = tab.call("run/prepare")["run_plan"]
    assert plan["ready"] and plan["wall_time_s"] == 60.0 and plan["attempts_left"] == 2
    first, second = submit(tab, plan), submit(tab, plan)  # a repeated click is the same decision
    assert first["run_id"] == second["run_id"]
    assert settle(tab)["phase"] == "verified"
    assert len(tab.call("state")["runs"]) == 2
    rows = [t["limits"] for t in tab.call("state")["timeline"] if t["event"] == "limits_changed"]
    assert {"limit": "solve_attempts", "from": 1, "to": 3} in rows[-1] + rows[0]
    assert {"limit": "job_wall_time_s", "from": None, "to": 1.0} in rows[0] + rows[-1]


@pytest.mark.parametrize("bad", [0, -1, "ten", True, None, 1001, 2.5])
def test_only_finite_limits_in_range_are_accepted(tab: Tab, bad: Any) -> None:
    before = limits_of(tab)
    out = new_limits(tab, 400, solve_attempts=bad)
    assert out["error_code"] == "invalid_limits" and "Solve attempts" in out["error"]
    for value in (float("inf"), float("nan"), 0.5, 1e9):
        assert new_limits(tab, 400, wall_time_s=value)["error_code"] == "invalid_limits"
    assert tab.call("run/limits", {"limits": {"tool_calls": 999}, "seen": seen(before)}, 400)
    assert limits_of(tab) == before


def test_a_limit_never_lifts_a_stop(tab: Tab) -> None:
    tab.edit(*two_parts(size=10))
    tab.save()
    record = tab.svc._get(tab.auth, lease=True).study.record
    authority.stop(record, "the analyst stopped it", channel="desktop")
    out = new_limits(tab, solve_attempts=50)
    assert out["allowance"]["stopped"]["reason"] == "the analyst stopped it"
    plan = tab.call("run/prepare")["run_plan"]
    assert not plan["ready"] and "stopped" in plan["problems"][0]["message"]
    submit(tab, plan, 409)
    assert not tab.call("state")["runs"]
    analyst.resume(tab.svc._get(tab.auth, lease=True).study.session, channel="desktop")
    assert tab.call("run/prepare")["run_plan"]["ready"]


def test_the_queue_refuses_a_job_without_solve_time(tab: Tab) -> None:
    tab.edit(*two_parts(size=10))
    tab.save()
    study = tab.svc._get(tab.auth, lease=True).study
    analyst.set_limits(study.session, {"wall_time_s": 0}, channel="cli")
    with pytest.raises(authority.AuthorityError, match="no solve time left"):
        study.jobs.submit({}, label="x")
    assert limits_of(tab)["solve_attempts"]["used"] == 0  # refused before an attempt was used


def test_the_assistant_cannot_change_a_limit(lab: Client) -> None:
    from thermalfea.study.workbench_model_tools import MODEL_TOOL_NAMES

    assert not [n for n in MODEL_TOOL_NAMES if "limit" in n or "budget" in n]
    c = lab
    _v, a = new_study(c, "Limits")
    c.ok("/api/study/model/edit", {**a, "draft_seq": seq(c), "label": "x",
                                   "operations": two_parts(size=10)})
    save(c, a)
    _handle, conv = session(c, a, model=True, mesh=True, prepare=True)
    now = c.ok("/api/study/state", a)["jobs"]["allowance"]
    status, out = c.post("/api/study/run/limits", {
        "study_handle": a["study_handle"], "conversation_id": conv,
        "limits": {**seen(now), "solve_attempts": 99}, "seen": seen(now)})
    assert status in (401, 403, 409), out  # without the owner's editing lease
    assert c.ok("/api/study/state", a)["jobs"]["allowance"] == now


# ------------------------------------------------------------------------- R3: load groups
def loads(tab: Tab) -> dict[str, str]:
    model = tab.call("model")["model"]
    rows = next(g for g in model["tree"]["groups"] if g["key"] == "loads")["children"]
    return {r["label"]: r["address"] for r in rows}


FLUX = {"op": "add_load", "kind": "heat_flux", "name": "Top flux",
        "target": {"part": "Left part", "status": "exterior", "y": [40, 40], "unit": "mm"},
        "fields": {"q": {"value": 20000, "unit": "W/m²"}}}
FLUX2 = {**FLUX, "name": "Bottom flux", "target": {**FLUX["target"], "y": [0, 0]}}


def test_a_load_group_is_named_changed_and_dissolved_without_touching_the_model(
        tab: Tab) -> None:
    tab.edit(*two_parts(size=10), FLUX, FLUX2)
    tab.save()
    rid = tab.run()
    at = loads(tab)
    pair = [at["Top flux"], at["Bottom flux"]]

    def group(status: int = 200, **body: Any) -> dict[str, Any]:
        return tab.call("model/load-groups", body, status)

    model = group(action="create", name="Fluxes", loads=pair)["model"]
    assert [x["label"] for x in model["load_groups"][0]["loads"]] == ["Top flux", "Bottom flux"]
    assert not model["dirty"] and tab.call("state")["study"]["model_state"] == "solved"
    assert evidence(tab, rid)["evidence"] == "verified"
    group(409, action="create", name="Fluxes", loads=pair)
    group(422, action="create", name="Empty", loads=[])
    group(422, action="create", name="Ghost", loads=["load:nothing"])
    group(409, action="change", name="Other", loads=pair)
    group(400, action="solve", name="Fluxes")
    model = group(action="change", name="Fluxes", new_name="Heaters",
                  loads=[*pair, at["Hot side"]])["model"]
    assert [g["name"] for g in model["load_groups"]] == ["Heaters"]
    assert len(model["load_groups"][0]["loads"]) == 3
    assert group(action="delete", name="Heaters")["model"]["load_groups"] == []
    assert set(loads(tab)) == set(at)  # dissolving a group removes no load


def test_a_group_action_is_reviewed_solved_and_undone(tab: Tab) -> None:
    tab.edit(*two_parts(size=5), FLUX, FLUX2)
    tab.save()
    at = loads(tab)
    pair = [at["Top flux"], at["Bottom flux"]]
    tab.call("model/load-groups", {"action": "create", "name": "Fluxes", "loads": pair})
    on = heat(tab, tab.run())
    assert [on["Top flux"], on["Bottom flux"]] == pytest.approx([20000 * 0.05 * 0.01] * 2)
    off = {"op": "edit_loads", "group": "Fluxes", "loads": pair, "active": False}
    tab.edit({**off, "loads": pair[:1]}, status=422)  # not all its members
    tab.edit({**off, "group": "Nothing"}, status=422)
    tab.edit({**off, "remove": True}, status=422)
    tab.edit({**off, "loads": [pair[0], pair[0]]}, status=422)
    model = tab.edit(off)["model"]
    assert [x["active"] for x in model["load_groups"][0]["loads"]] == [False, False]
    changes = json.dumps(tab.call("model/review")["preview"]["changes"])
    assert "Top flux" in changes and "Bottom flux" in changes and "Hot side" not in changes
    tab.save()
    rest = heat(tab, tab.run())
    assert "Top flux" not in rest or rest["Top flux"] == 0
    assert rest["Hot side"] == pytest.approx(100 / 7.5, rel=1e-6)  # the plain two part wall
    model = tab.edit({"op": "edit_loads", "group": "Fluxes", "loads": pair, "remove": True}
                     )["model"]
    assert model["load_groups"] == [{"name": "Fluxes", "loads": []}]
    model = tab.call("model/undo")["model"]
    assert [x["address"] for x in model["load_groups"][0]["loads"]] == pair


def test_a_load_group_travels_with_copies_and_portable_studies(tab: Tab) -> None:
    tab.edit(*two_parts(size=10), FLUX, FLUX2)
    tab.save()
    at = loads(tab)
    tab.call("model/load-groups", {"action": "create", "name": "Fluxes",
                                   "loads": [at["Top flux"], at["Bottom flux"]]})
    note = tab.call("export/model")
    assert "Fluxes" in json.dumps(note.get("notes", note))
    zipped = tab.call("export/portable", {"include_results": False})["file"]
    up = tab.call("files/upload", {"name": "c.zip", "data_base64": zipped["data_base64"]})
    tab.call("files/new-from", {"source": "asset", "id": up["asset"]["id"], "title": "Copy"})
    rows = tab.call("model")["model"]["load_groups"]
    assert rows[0]["name"] == "Fluxes" and len(rows[0]["loads"]) == 2


def test_direct_and_assistant_group_change_give_the_same_model(lab: Client) -> None:
    c = lab
    out = []
    for title in ("Direct", "Assisted"):
        _v, a = new_study(c, title)
        c.ok("/api/study/model/edit", {**a, "draft_seq": seq(c), "label": "x",
                                       "operations": [*two_parts(), FLUX, FLUX2]})
        model = c.ok("/api/study/model", {**a, "which": "draft"})["model"]
        rows = next(g for g in model["tree"]["groups"] if g["key"] == "loads")["children"]
        pair = [r["address"] for r in rows if "flux" in r["label"]]
        c.ok("/api/study/model/load-groups", {**a, "action": "create", "name": "Fluxes",
                                              "loads": pair})
        ops = [{"op": "edit_loads", "group": "Fluxes", "loads": pair, "active": False}]
        if title == "Direct":
            c.ok("/api/study/model/edit", {**a, "draft_seq": seq(c), "label": "x",
                                           "operations": ops})
            pv = c.ok("/api/study/model/review", {**a, "draft_seq": seq(c)})["preview"]
        else:
            # without the model permission a group's members are not revealed
            handle, conv = session(c, a)
            bad = [{**ops[0], "loads": pair[:1]}]
            res = ask(c, handle, conv, "q0", "scripted operations: " + json.dumps(bad))
            assert not res.get("proposals") and "Bottom flux" not in json.dumps(res)
            handle, conv = session(c, a, model=True)
            res = ask(c, handle, conv, "q1", "scripted operations: " + json.dumps(ops))
            status, view = adopt(c, a, conv, res["proposals"][0]["proposal_id"])
            assert status == 200, view
            pv = view["preview"]
        out.append((pv["candidate_physical"], pv["changes"]))
    assert out[0][0] == out[1][0] and out[0][1] == out[1][1]
