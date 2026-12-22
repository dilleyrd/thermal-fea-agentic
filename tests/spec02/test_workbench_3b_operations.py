"""3B native operations: inspection mesh, authorized jobs, field, probe and boundary heat.

Real Gmsh meshes and real local workers in disposable studies; offline. Faults use the
worker's own test fixtures or a copied results file.
"""

from __future__ import annotations

import math
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a2 import _damage
from test_workbench_3a_study import call, do_apply, make_service, ok, opened, plate

from thermalfea.study import jobs as jobs_mod
from thermalfea.study import workbench_mesh as wmesh
from thermalfea.study import workbench_verify as wv
from thermalfea.study.jobs import JobQueue


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


Auth = dict[str, str]


def save(svc: Any, auth: Auth, rev: int, **changes: Any) -> dict[str, Any]:
    pv = ok(call(svc, "preview", {**auth, "definition": plate(**changes)}))["preview"]
    return ok(do_apply(svc, auth, pv, f"op-save-r{rev}", rev=rev - 1))


def saved(tmp_path: Path, **changes: Any) -> tuple[Any, Auth, Path]:
    svc = make_service(tmp_path / "studies")
    _view, auth = opened(svc)
    save(svc, auth, 1, **changes)
    return svc, auth, svc._open[auth["study_handle"]].path


def tree(path: Path) -> dict[str, bytes]:
    return {str(p.relative_to(path)): p.read_bytes() for p in path.rglob("*")
            if p.is_file() and p.name != "writer.lock"}


def refused(res: tuple[int, dict[str, Any]], code: str) -> dict[str, Any]:
    assert res[0] >= 400 and res[1]["error_code"] == code, res
    return res[1]


def run(svc: Any, auth: Auth) -> tuple[dict[str, Any], dict[str, Any]]:
    plan = ok(call(svc, "run/prepare", auth))["run_plan"]
    out = ok(call(svc, "run/submit", {**auth, "plan_id": plan["plan_id"],
                                      "plan_digest": plan["plan_digest"]}))
    return plan, out


def settle(svc: Any, auth: Auth, limit: float = 60.0) -> dict[str, Any]:
    """Wait for the study's own supervisor (this only reads the recorded state)."""
    end = time.monotonic() + limit
    while time.monotonic() < end:
        js = ok(call(svc, "run/status", auth))["jobs"]
        if js["active"] is None:
            return js["job"]
        time.sleep(0.1)
    raise AssertionError(js)


def wait_phase(svc: Any, auth: Auth, phase: str) -> dict[str, Any]:
    end = time.monotonic() + 30
    while time.monotonic() < end:
        job = ok(call(svc, "run/status", auth))["jobs"]["job"]
        if job["phase"] == phase:
            return job
        time.sleep(0.05)
    raise AssertionError(job)


def fault(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    orig = JobQueue.submit
    monkeypatch.setattr(JobQueue, "submit",
                        lambda self, m, **kw: orig(self, m, **{**kw, "fault": kind}))


# ------------------------------------------------------------------ M1 / M2 inspection mesh
def test_m1_m2_inspection_mesh_is_native_correct_and_writes_nothing(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    _v, auth = opened(svc)
    refused(call(svc, "mesh", auth), "not_saved")
    save(svc, auth, 1)
    path = svc._open[auth["study_handle"]].path
    before = tree(path)
    out = ok(call(svc, "mesh", {**auth, "expected_revision": 1}))
    m = out["inspection"]["current"]["summary"]
    assert out["operation"]["status"] == "completed" and "nodes_m" not in str(out)
    view = ok(call(svc, "mesh/view", auth))
    xy, tri = view["arrays"]["nodes_m"], view["arrays"]["triangles"]

    # arithmetic from plain coordinates only
    def area(t: list[int]) -> float:
        (x0, y0), (x1, y1), (x2, y2) = (xy[i] for i in t)
        return 0.5 * ((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0))

    def angle(t: list[int]) -> float:
        out = []
        for i in range(3):
            p, q, r = xy[t[i]], xy[t[(i + 1) % 3]], xy[t[(i + 2) % 3]]
            u, v = (q[0] - p[0], q[1] - p[1]), (r[0] - p[0], r[1] - p[1])
            out.append(math.degrees(math.acos((u[0] * v[0] + u[1] * v[1])
                                              / math.hypot(*u) / math.hypot(*v))))
        return min(out)

    assert min(map(area, tri)) > 0
    assert math.fsum(map(area, tri)) == pytest.approx(0.004, rel=1e-8)
    worst = min(range(len(tri)), key=lambda i: angle(tri[i]))
    assert angle(tri[worst]) == pytest.approx(m["min_angle_deg"], abs=1e-9)
    picked = view["arrays"]["element_ids"].index(m["lowest_angle_element"])
    assert angle(tri[picked]) == pytest.approx(m["min_angle_deg"], abs=1e-9)
    b = {x["edge"]: x for x in m["boundaries"]}
    for edge, length in (("left", .04), ("right", .04), ("bottom", .1), ("top", .1)):
        assert b[edge]["length_m"] == pytest.approx(length, rel=1e-8)
        assert b[edge]["heat_flow_area_m2"] == pytest.approx(length * 0.01, rel=1e-8)
        assert b[edge]["nodes"] == b[edge]["segments"] + 1
    count: dict[tuple[int, int], int] = {}
    for t in tri:
        for i in range(3):
            s = tuple(sorted((t[i], t[(i + 1) % 3])))
            count[s] = count.get(s, 0) + 1
    outer = sorted(s for s, n in count.items() if n == 1)
    assert outer == sorted(tuple(sorted(s)) for f in view["arrays"]["facets"].values() for s in f)
    # reuse keeps its own request; nothing was written
    again = ok(call(svc, "mesh", auth))["operation"]
    assert again["status"] == "reused" and again["reused_from"] == out["operation"]["operation_id"]
    assert again["operation_id"] != again["reused_from"]
    refused(call(svc, "mesh", {**auth, "expected_revision": 9}), "stale_revision")
    assert tree(path) == before
    # an open review drops the mesh and blocks a new one until it is settled
    pv = ok(call(svc, "preview", {**auth, "definition": plate(k=25)}))
    assert pv["inspection"]["current"] is None and pv["inspection"]["dropped"]["revision"] == 1
    refused(call(svc, "mesh", auth), "unsaved_changes")
    refused(call(svc, "mesh/view", auth), "mesh_not_current")
    refused(call(svc, "mesh", {**auth, "lease": "other"}), "lease_superseded")


def test_m7_busy_superseded_failed_and_oversized_meshes_publish_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, auth, _path = saved(tmp_path)
    started, go = threading.Event(), threading.Event()

    def hold(_ost: Any) -> None:
        started.set()
        assert go.wait(20)

    svc.mesh_hook = hold
    got: list[Any] = []

    def slow(change: Any, code: str) -> None:
        started.clear(), go.clear(), got.clear()
        t = threading.Thread(target=lambda: got.append(call(svc, "mesh", auth)))
        t.start()
        assert started.wait(20)
        change()
        go.set()
        t.join(30)
        refused(got[0], code)

    def busy_then_edit() -> None:
        refused(call(svc, "mesh", auth), "mesh_busy")
        ok(call(svc, "preview", {**auth, "definition": plate(k=25)}))

    slow(busy_then_edit, "mesh_superseded")
    st = ok(call(svc, "state", auth))["inspection"]
    assert st["current"] is None and st["busy"] is None
    pid = svc._open[auth["study_handle"]].preview["proposal_id"]
    ok(call(svc, "discard", {**auth, "proposal_id": pid}))
    key = svc._open[auth["study_handle"]].study_id

    def take() -> None:
        auth["lease"] = ok(call(svc, "reopen", {"study_key": key, "take_over": True}))["lease"]

    slow(take, "mesh_superseded")
    svc.mesh_hook = None
    from thermalfea import api
    from thermalfea.core.errors import MeshError

    real = api.mesh

    def broken(*_a: Any) -> Any:
        raise MeshError("gmsh gave up")

    monkeypatch.setattr(api, "mesh", broken)
    assert "gmsh gave up" in refused(call(svc, "mesh", auth), "mesh_failed")["error"]
    monkeypatch.setattr(api, "mesh", real)
    assert ok(call(svc, "mesh", auth))["operation"]["status"] == "completed"
    save(svc, auth, 2, mesh_size={"value": 0.3, "unit": "mm"})
    big = refused(call(svc, "mesh", auth), "mesh_too_large")
    assert "60,000" in big["error"] and "not changed" in big["error"]
    log = ok(call(svc, "state", auth))["inspection"]["operations"]
    assert {"refused", "failed", "completed"} <= {o["status"] for o in log}


def test_m7_closing_during_meshing_discards_the_mesh(tmp_path: Path) -> None:
    svc, auth, _path = saved(tmp_path)
    svc.mesh_hook = lambda _ost: ok(call(svc, "close", auth))
    refused(call(svc, "mesh", auth), "study_not_open")


# ------------------------------------------------------------------ S1 / M5 / P2 authorized jobs
def test_s1_m5_p2_two_authorized_runs_with_stored_measurements(tmp_path: Path) -> None:
    svc, auth, path = saved(tmp_path)
    ok(call(svc, "mesh", auth))
    before = tree(path)
    plan = ok(call(svc, "run/prepare", auth))["run_plan"]
    assert tree(path) == before  # preparing starts and writes nothing
    assert plan["ready"] and plan["settings"]["mesh_target_m"] == 0.005
    submit = {**auth, "plan_id": plan["plan_id"], "plan_digest": plan["plan_digest"]}
    refused(call(svc, "run/submit", {**submit, "plan_digest": "x"}), "plan_stale")
    plan = ok(call(svc, "run/prepare", auth))["run_plan"]
    submit = {**auth, "plan_id": plan["plan_id"], "plan_digest": plan["plan_digest"]}
    got: list[Any] = []
    clicks = [threading.Thread(target=lambda: got.append(call(svc, "run/submit", submit)))
              for _ in range(3)]
    [t.start() for t in clicks], [t.join() for t in clicks]
    ids = {ok(g)["run_id"] for g in got}
    assert len(ids) == 1 and sum(g[1]["submitted"] for g in got) == 1
    job = settle(svc, auth)
    assert job["phase"] == "verified" and job["channel"] == "workbench"
    replay = ok(call(svc, "run/submit", submit))
    assert replay["replayed"] and not replay["submitted"] and replay["run_id"] in ids
    refused(call(svc, "run/submit", {**submit, "plan_digest": "y"}), "plan_mismatch")
    assert ok(call(svc, "run/prepare", auth))["status"] == "already_solved"
    r1 = ids.pop()
    save(svc, auth, 2, k=25)
    view = ok(call(svc, "state", auth))
    assert view["study"]["model_state"] != "solved" and len(view["runs"]) == 1
    refused(call(svc, "run/submit", {**auth, "plan_id": "plan-x", "plan_digest": "z"}),
            "plan_stale")
    _plan, out = run(svc, auth)
    r2 = out["run_id"]
    assert settle(svc, auth)["phase"] == "verified"
    data = svc._open[auth["study_handle"]].study.record.data
    events = [h for h in data["history"] if h["kind"] == "workbench_run_authorized"]
    assert len(events) == len(data["runs"]) == 2 and len({h["plan_id"] for h in events}) == 2
    jobs = len(data["runs"])
    now = tree(path)
    for rid, heat in ((r1, 20.0), (r2, 10.0)):
        f = ok(call(svc, "field", {**auth, "run_id": rid}))
        assert f["source"]["job_results_run_id"] == f["source"]["file_run_id"]
        t = f["temperature"]
        assert (t["min_K"], t["max_K"]) == pytest.approx((300, 400))
        assert len(f["arrays"]["temperature_K"]) == f["mesh"]["nodes"]
        assert "stored in the results file" in f["mesh"]["association"]
        for x, want in ((25, 375), (50, 350), (75, 325)):
            p = ok(call(svc, "probe", {**auth, "run_id": rid, "x": {"value": x, "unit": "mm"},
                                       "y": {"value": 20, "unit": "mm"}}))
            assert p["T_K"] == pytest.approx(want, abs=1e-3)
        for edge, sign in (("left", 1), ("right", -1)):
            b = ok(call(svc, "boundary", {**auth, "run_id": rid, "edge": edge}))
            assert b["heat_W"] == pytest.approx(sign * heat, abs=1e-3)
            assert b["method"] == "stored_reaction" and abs(b["imbalance_W"]) < 1e-3
        top = ok(call(svc, "boundary", {**auth, "run_id": rid, "edge": "top"}))
        assert not top["measured"] and top["heat_W"] is None
    out = ok(call(svc, "probe", {**auth, "run_id": r1, "x": {"value": 101, "unit": "mm"},
                                 "y": {"value": 20, "unit": "mm"}}))
    assert not out["inside"] and out["T_K"] is None and "outside" in out["reason"]
    assert call(svc, "probe", {**auth, "run_id": r1, "x": {"value": True, "unit": "mm"},
                               "y": {"value": 2, "unit": "K"}})[0] == 400
    assert call(svc, "field", {**auth, "run_id": "../x"})[0] == 400
    # the independent command line agrees and still refuses to repeat the job
    native = {r["run_id"]: r for r in wv.read(path)["runs"]}
    assert native[r1]["verified"] and native[r2]["solves_current"]
    assert tree(path) == now and len(data["runs"]) == jobs
    # P3: a target-only r3 is unsolved; both historical fields stay readable after reopening
    save(svc, auth, 3, k=25, mesh_size={"value": 2.5, "unit": "mm"})
    fine = ok(call(svc, "mesh", auth))["inspection"]["current"]
    assert fine["summary"]["triangles"] > native[r2]["mesh"]["elements"]
    same = ok(call(svc, "preview", {**auth, "definition": plate(
        k=25, mesh_size={"value": 0.0025, "unit": "m"})}))
    assert same["ok"] is False and same["issues"][0]["code"] == "no_change"
    key = svc._open[auth["study_handle"]].study_id
    ok(call(svc, "close", auth))
    svc2 = make_service(svc.root)
    v = ok(call(svc2, "reopen", {"study_key": key}))
    auth2 = {"study_handle": v["study"]["handle"], "lease": v["lease"]}
    assert v["inspection"]["current"] is None and v["jobs"]["job"] is None
    assert [e["event"] for e in v["timeline"]].count("run_authorized") == 2
    assert ok(call(svc2, "field", {**auth2, "run_id": r1}))["source"]["binding"] == "historical"
    # M8 on a copy of the results: damage withdraws the run everywhere, restoring returns it
    file = path / "runs" / r1 / "case.tfea.h5"
    ok(call(svc2, "close", auth2))
    root = tmp_path / "copy"
    shutil.copytree(svc.root, root, ignore=shutil.ignore_patterns("writer.lock"))
    svc3 = make_service(root)
    v = ok(call(svc3, "reopen", {"study_key": key}))
    auth3 = {"study_handle": v["study"]["handle"], "lease": v["lease"]}
    file = next(root.glob(f"*/runs/{r1}/case.tfea.h5"))
    good = _damage(file)
    for name, extra in (("field", {}), ("boundary", {"edge": "left"})):
        bad = ok(call(svc3, name, {**auth3, "run_id": r1, **extra}))
        assert not bad["eligible"] and "arrays" not in bad and "heat_W" not in bad
        assert {r["run_id"]: r["solution_available"] for r in bad["facts"]["runs"]} == {
            r1: False, r2: True}
    assert ok(call(svc3, "field", {**auth3, "run_id": r2}))["eligible"]
    file.write_bytes(good)
    assert ok(call(svc3, "field", {**auth3, "run_id": r1}))["eligible"]
    svc3.shutdown()


# ------------------------------------------------------------------ S2 / S3 authority and faults
def test_s2_a_run_needs_the_current_plan_lease_and_saved_model(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, auth, _path = saved(tmp_path)
    plan = ok(call(svc, "run/prepare", auth))["run_plan"]
    body = {**auth, "plan_id": plan["plan_id"], "plan_digest": plan["plan_digest"]}
    refused(call(svc, "run/submit", auth), "plan_required")
    refused(call(svc, "run/submit", {**body, "lease": "stolen"}), "lease_superseded")
    pv = ok(call(svc, "preview", {**auth, "definition": plate(k=30)}))
    assert pv["run_plan"] is None
    refused(call(svc, "run/submit", body), "unsaved_changes")
    refused(call(svc, "run/prepare", auth), "unsaved_changes")
    ok(call(svc, "discard", {**auth, "proposal_id": pv["preview"]["proposal_id"]}))
    refused(call(svc, "run/submit", body), "plan_stale")
    # a submission that fails before the job exists is retried by the same decision
    plan = ok(call(svc, "run/prepare", auth))["run_plan"]
    body = {**auth, "plan_id": plan["plan_id"], "plan_digest": plan["plan_digest"]}
    real = JobQueue.submit

    def broken(*_a: Any, **_k: Any) -> Any:
        raise OSError("disk")

    monkeypatch.setattr(JobQueue, "submit", broken)
    with pytest.raises(OSError):
        call(svc, "run/submit", body)
    monkeypatch.setattr(JobQueue, "submit", real)
    assert ok(call(svc, "run/submit", body))["submitted"]
    data = svc._open[auth["study_handle"]].study.record.data
    assert sum(h["kind"] == "workbench_run_authorized" for h in data["history"]) == 1
    assert settle(svc, auth)["phase"] == "verified" and len(data["runs"]) == 1


def test_s3_running_job_blocks_changes_and_cancel_then_new_attempt(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, auth, _path = saved(tmp_path)
    fault(monkeypatch, "hang")
    _plan, out = run(svc, auth)
    rid = out["run_id"]
    assert wait_phase(svc, auth, "active")["run_id"] == rid
    for name, body in (("preview", {"definition": plate(k=1)}), ("discard", {}), ("close", {}),
                       ("reconcile", {})):
        refused(call(svc, name, {**auth, **body}), "job_active")
    assert ok(call(svc, "mesh", auth))["operation"]["status"] == "completed"  # inspection only
    assert ok(call(svc, "run/prepare", auth))["status"] == "in_progress"
    # another tab may take over: the worker continues, the old tab can only watch
    old = dict(auth)
    key = svc._open[auth["study_handle"]].study_id
    auth["lease"] = ok(call(svc, "reopen", {"study_key": key, "take_over": True}))["lease"]
    refused(call(svc, "run/cancel", {**old, "run_id": rid}), "lease_superseded")
    watch = ok(call(svc, "run/status", old))
    assert watch["jobs"]["active"] == rid and watch["lease_valid"] is False
    assert ok(call(svc, "run/cancel", {**auth, "run_id": rid}))["requested"]
    job = settle(svc, auth)
    assert job["phase"] == "cancelled"
    late = ok(call(svc, "run/cancel", {**auth, "run_id": rid}))
    assert late["requested"] is False and late["jobs"]["job"]["phase"] == "cancelled"
    monkeypatch.undo()
    plan, out = run(svc, auth)  # a new, explicit attempt
    assert plan["attempt"] == 2 and out["run_id"] != rid
    assert plan["previous_attempts"] == [{"run_id": rid, "state": "cancelled"}]
    assert settle(svc, auth)["phase"] == "verified"


def test_s3_failure_and_timeout_settle_without_a_polling_tab(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, auth, _path = saved(tmp_path)
    ost = svc._open[auth["study_handle"]]
    fault(monkeypatch, "solver_failure")
    run(svc, auth)
    assert settle(svc, auth)["phase"] == "failed"
    monkeypatch.undo()
    fault(monkeypatch, "hang")
    svc.run_wall_time_s = 1.0
    _p, out = run(svc, auth)
    end = time.monotonic() + 30
    while ost.supervisor is not None and time.monotonic() < end:  # no request is made meanwhile
        time.sleep(0.1)
    rec = ost.study.record.data["runs"][out["run_id"]]
    assert rec["state"] == "timeout" and "1 s" in rec["reason"]
    v = ok(call(svc, "state", auth))
    assert v["study"]["model_state"] != "solved" and len(v["jobs"]["attempts"]) == 2


def test_s3_restart_reattaches_and_shutdown_records_the_interruption(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, auth, path = saved(tmp_path)
    fault(monkeypatch, "hang")
    svc.run_wall_time_s = 8.0
    _p, out = run(svc, auth)
    rid = out["run_id"]
    wait_phase(svc, auth, "active")
    ost = svc._open.pop(auth["study_handle"])  # the server process is gone, the worker is not
    ost.writer.release()
    svc2 = make_service(svc.root)
    v = ok(call(svc2, "reopen", {"study_key": ost.study_id}))
    auth2 = {"study_handle": v["study"]["handle"], "lease": v["lease"]}
    job = v["jobs"]["job"]
    assert v["jobs"]["active"] == rid and job["elapsed_s"] > 0 and len(v["runs"]) == 1
    # the budget continues from the durable start; the reattached worker is really stopped
    done = settle(svc2, auth2)
    assert done["phase"] == "timeout"
    proc = ost.study.jobs._procs[rid]
    assert proc.wait(timeout=10) is not None
    # an orderly shutdown stops the worker and says so
    _p, out = run(svc2, auth2)
    wait_phase(svc2, auth2, "active")
    svc2.shutdown()
    data = wv.StudyRecord.open(path).data["runs"][out["run_id"]]
    assert data["state"] == "interrupted" and "server was stopped" in data["reason"]


def test_queued_orphans_are_settled_and_a_reused_pid_is_never_killed(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, auth, path = saved(tmp_path)
    monkeypatch.setattr(JobQueue, "_dispatch", lambda self: None)
    _p, out = run(svc, auth)
    ost = svc._open.pop(auth["study_handle"])
    ost.writer.release()
    monkeypatch.undo()
    svc2 = make_service(svc.root)
    v = ok(call(svc2, "reopen", {"study_key": ost.study_id}))
    assert v["jobs"]["job"]["phase"] == "interrupted" and v["jobs"]["active"] is None
    killed: list[int] = []
    monkeypatch.setattr(jobs_mod.os, "kill", lambda pid, sig: killed.append(pid))
    q = svc2._open[v["study"]["handle"]].study.jobs
    q.record.data["runs"][out["run_id"]].update(state="running", pid=os.getpid(), started=1.0)
    q._terminate(out["run_id"])
    assert killed == []
    assert path.is_dir()


# ------------------------------------------------------------------ projection failures
def test_projection_fails_visibly_instead_of_guessing(tmp_path: Path) -> None:
    from thermalfea import api
    from thermalfea.core.errors import MeshError
    from thermalfea.study import plate_definition as pdef

    norm, _ = pdef.validate_definition(plate())
    model, _ = pdef.build_plate_model(norm)
    mesh = api.mesh(model, api.build(model))
    with pytest.raises(MeshError, match="rectangle"):
        wmesh.project(mesh, {**norm, "width_m": 0.11}, tag_source="t")
    mesh.facets.clear() if isinstance(mesh.facets, list) else None
    with pytest.raises(MeshError, match="native boundary segments"):
        wmesh.project(mesh, norm, tag_source="t")
    small = {**norm, "mesh_size_m": 1e-4}
    assert "0.0" not in (wmesh.inspection_limit_problem(norm) or "")
    text = wmesh.inspection_limit_problem(small)
    assert text and "larger" in text
