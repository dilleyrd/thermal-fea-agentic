"""3A §4 / A5: real solves of the browser-saved study, then read back without solving.

The study is created, reviewed and saved through the writable-study service exactly as the
browser does (same routes), then solved by the explicit verification command through the
normal JobQueue -> worker path. Expected values are the spec's independent analytical
predictions (steady 1D conduction, insulated long edges): T(50, 20 mm) = 350 K and
Q = k A dT / L with A = 0.040 x 0.010 m^2, so +/-20 W at k = 50 and +/-10 W at k = 25.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a_study import PLATE, call, do_apply, make_service, ok

from thermalfea.study import workbench_verify as wv
from thermalfea.study.record import StudyRecord


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def _check(run: dict[str, Any], k: float) -> None:
    q = k * 0.040 * 0.010 * (400.0 - 300.0) / 0.100
    assert all(run["checks"].values()), run["checks"]
    assert run["case"]["k_W_mK"] == k and run["case"]["depth_m"] == pytest.approx(0.010)
    assert run["mesh"]["nodes"] > 0 and run["mesh"]["elements"] > 0
    assert run["mesh"]["nodes"] == run["mesh"]["job_reported"]["nodes"]
    assert run["probe"]["point_m"] == pytest.approx([0.05, 0.02])
    assert abs(run["probe"]["T_K"] - 350.0) < 0.1
    rx = {r["source"]: r["W"] for r in run["reactions"]}
    assert set(rx) == {"Left condition", "Right condition"}
    assert abs(rx["Left condition"] - q) <= 0.01 * q  # positive into the solid
    assert abs(rx["Right condition"] + q) <= 0.01 * q
    assert abs(rx["Left condition"] + rx["Right condition"]) < 0.01 * max(map(abs, rx.values()))
    assert abs(run["energy_balance"]["imbalance"]) < 0.01 * q
    assert all(r["method"] == "stored_reaction" and r["aggregation"] == "whole_load"
               for r in run["reactions"])


def test_a5_two_real_jobs_and_readback_without_solving(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view = ok(call(svc, "create", {"title": "Plate exercise"}))
    key = view["study"]["study_key"]
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    ok(do_apply(svc, auth, pv, "op-a5-r1-apply"))
    path = wv.find_study(svc.root, key, None)
    # the editor still holds the writer: the solve is refused until Close study
    with pytest.raises(wv.ModelError, match="Close study"):
        wv.solve(path, 1, authorize=True)
    assert wv.solve(path, 1, authorize=False)["status"] == "not_authorized"
    read_while_open = wv.read(path)  # read-only: works while the editor holds the writer
    assert read_while_open["runs"] == []
    ok(call(svc, "close", auth))
    r1 = wv.solve(path, 1, authorize=True)
    assert r1["status"] == "complete", r1
    assert wv.solve(path, 1, authorize=True)["status"] == "already_solved"  # no second job
    # browser: reopen, change only k, review and save r2
    view = ok(call(svc, "reopen", {"study_key": key}))
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    assert view["study"]["model_state"] == "solved"
    edited = copy.deepcopy(view["saved"]["definition"])
    edited["material"]["k"] = {"value": 25, "unit": "W/(m K)"}
    pv = ok(call(svc, "preview", {**auth, "definition": edited}))["preview"]
    assert [i["run_id"] for i in pv["invalidates"]] == [r1["run_id"]]  # r1 becomes historical
    after = ok(do_apply(svc, auth, pv, "op-a5-r2-apply", rev=1))
    # r2 is unsolved until its own job; the model was confirmed by the r1 verification
    assert after["study"]["model_state"] == "analyst_confirmed"
    assert [(r["run_id"], r["current"]) for r in after["runs"]] == [(r1["run_id"], False)]
    ok(call(svc, "close", auth))
    again = wv.solve(path, 1, authorize=True, wait_s=1)  # r1 keeps its original run
    assert again["status"] == "already_solved" and again["run_id"] == r1["run_id"]
    r2 = wv.solve(path, 2, authorize=True)
    assert r2["status"] == "complete", r2
    # "restart": a fresh read from disk; no mesh, solve or job
    jobs_before = len(StudyRecord.open(path).data["runs"])
    report = wv.read(path)
    assert jobs_before == 2 and report["jobs_before"] == report["jobs_after"] == 2
    by_rev = {r["revision"]: r for r in report["runs"]}
    _check(by_rev[1], 50.0)
    _check(by_rev[2], 25.0)
    assert by_rev[1]["current"] is False and by_rev[2]["current"] is True
    ids = {r["identity"]["study_run_id"] for r in report["runs"]}
    file_ids = {r["identity"]["file_run_id"] for r in report["runs"]}
    assert len(ids) == len(file_ids) == 2 and not ids & file_ids  # distinct identifier spaces
    assert by_rev[1]["mesh"]["nodes"] == by_rev[2]["mesh"]["nodes"]  # same geometry and size
    text = wv._fmt(report)
    assert "historical" in text and "current" in text
    data = StudyRecord.open(path).data
    assert data["status"] == "confirmed"
    auths = [h for h in data["history"] if h["kind"] == "workbench_verify_authorized"]
    assert [a["revision"] for a in auths] == [1, 2] and all(a["channel"] == "cli" for a in auths)
