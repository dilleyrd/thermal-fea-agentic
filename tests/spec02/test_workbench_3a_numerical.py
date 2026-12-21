"""3A §4 / A5: real solves of the browser-saved study, then read back without solving.

The study is created, reviewed and saved through the writable-study service exactly as the
browser does (same routes), then solved by the explicit verification command through the
normal JobQueue -> worker path. Expected values are the spec's independent analytical
predictions (steady 1D conduction, insulated long edges): T(50, 20 mm) = 350 K and
Q = k A dT / L with A = 0.040 x 0.010 m^2, so +/-20 W at k = 50 and +/-10 W at k = 25.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_3a_study import PLATE, call, do_apply, make_service, ok

from thermalfea.study import workbench_verify as wv
from thermalfea.study.jobs import JobQueue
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


def _corrupt_current_evidence(path: Path, tmp_path: Path, r1_id: str, r2_id: str) -> None:
    """Unreadable, empty, substituted and unconverged results for the CURRENT run (r2)."""
    import shutil

    import h5py

    from thermalfea.study.workbench import export_study_snapshot

    def corrupt(kind: str, f: Path, other: Path) -> None:
        if kind == "unreadable":
            f.write_bytes(b"\x89HDF not a results file")
        elif kind == "empty":
            f.write_bytes(b"")
        elif kind == "wrong_run":
            shutil.copy2(other, f)  # r1's valid file in r2's place
        elif kind == "damaged_chunk":
            # second review: one byte inside the compressed T chunk; the header stays valid
            with h5py.File(f, "r") as h:
                info = h["steps/fields/T"].id.get_chunk_info_by_coord((0, 0))
            raw = bytearray(f.read_bytes())
            raw[int(info.byte_offset) + int(info.size) // 2] ^= 0xFF
            f.write_bytes(bytes(raw))
            with h5py.File(f, "r") as h:  # metadata still passes...
                assert str(h["meta"].attrs["status"]) == "complete"
                assert bool(h["steps/converged"][-1])
                with pytest.raises(OSError):  # ...but the field cannot be decoded
                    h["steps/fields/T"][-1]
        else:
            with h5py.File(f, "r+") as h:
                conv = h["steps/converged"][()]
                conv[-1] = False
                h["steps/converged"][...] = conv

    expected = {"unreadable": "could not be read", "empty": "could not be read",
                "wrong_run": "belongs to a different run",
                "unconverged": "did not converge",
                "damaged_chunk": "could not be decoded"}
    for kind, problem in expected.items():
        p = tmp_path / f"copy-{kind}.tfstudy"
        shutil.copytree(path, p, ignore=shutil.ignore_patterns("writer.lock"))
        target = p / "runs" / r2_id / "case.tfea.h5"
        corrupt(kind, target, p / "runs" / r1_id / "case.tfea.h5")
        bad_bytes = target.read_bytes()
        runs_dirs = sorted(x.name for x in (p / "runs").iterdir())
        report = wv.read(p)
        by_id = {r["run_id"]: r for r in report["runs"]}
        bad, good = by_id[r2_id], by_id[r1_id]
        assert report["saved_revision_solved"] is False, kind
        assert bad["binding"] == "current" and bad["lifecycle"] == "complete", kind
        assert bad["evidence"] == "invalid" and bad["verified"] is False, kind
        assert bad["solves_current"] is False and problem in "; ".join(
            bad["evidence_problems"]), kind
        assert good["binding"] == "historical" and good["verified"] is True, kind
        text = wv._fmt(report)
        assert "NOT solved" in text and "FAILED verification" in text, kind
        assert " = " not in text, kind
        if kind == "wrong_run":
            assert "DIFFERS from job results run id" in text
            assert bad["checks"]["job_matches_file_run_id"] is False
        # repeat authorization: a clear diagnostic, no job, no repair
        out = wv.solve(p, 2, authorize=True, wait_s=1)
        assert out["status"] == "evidence_invalid" and out["run_id"] == r2_id, kind
        assert "No job was started and nothing was repaired" in out["message"]
        assert wv.main(["solve", "--study", str(p), "--revision", "2", "--authorize"]) == 1
        assert len(StudyRecord.open(p).data["runs"]) == 2
        assert sorted(x.name for x in (p / "runs").iterdir()) == runs_dirs
        assert target.read_bytes() == bad_bytes
        if kind == "damaged_chunk":
            # the required data is decoded once per result/case identity, then cached
            from thermalfea.study import run_identity

            calls = []
            real = run_identity._read_required
            run_identity._read_required = (
                lambda *a, _c=calls, _r=real: _c.append(1) or _r(*a))
            try:
                run_identity._CACHE.clear()
                rec = StudyRecord.open(p)
                for _ in range(3):
                    run_identity.classify_run(rec.data, rec.data["runs"][r2_id], record=rec)
                good = run_identity.classify_run(rec.data, rec.data["runs"][r1_id], record=rec)
            finally:
                run_identity._read_required = real
            assert good["evidence"] == "verified" and len(calls) == 2  # r2 once, r1 once
        # the editor and the read-only projection agree: recorded complete, not solved
        svc = make_service(p.parent)
        try:
            view = svc._open_path(p, take_over=False)[1]
            assert view["study"]["model_state"] == "evidence_invalid", kind
            r2v = next(r for r in view["runs"] if r["run_id"] == r2_id)
            assert (r2v["binding"], r2v["evidence"], r2v["solves_current"]) == (
                "current", "invalid", False)
            assert view["revisions"][1]["runs"] == [] and "failed verification" in view[
                "next_step"]
            ok(call(svc, "close", {"study_handle": view["study"]["handle"],
                                   "lease": view["lease"]}))
        finally:
            svc.shutdown()
        snap = export_study_snapshot(p)
        r2s = next(r for r in snap["study"]["runs"] if r["run_id"] == r2_id)
        assert r2s["current"] is True and r2s["evidence"] == "invalid" and not r2s["verified"]
        assert "result evidence failed" in snap["study"]["workflow"]["headline"]


def test_a5_two_real_jobs_and_readback_without_solving(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 3A.1 R3: capture the DURABLE run record (study.json on disk) at dispatch time
    seen_at_dispatch: list[dict[str, Any]] = []
    orig_dispatch = JobQueue._dispatch

    def spy(self: JobQueue) -> None:
        on_disk = json.loads((self.record.root / "study.json").read_text("utf-8"))
        seen_at_dispatch.extend(copy.deepcopy(r) for r in on_disk["runs"].values()
                                if r["state"] == "queued")
        orig_dispatch(self)

    monkeypatch.setattr(JobQueue, "_dispatch", spy)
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
    assert report["saved_revision_solved"] is True and by_rev[2]["verified"] is True
    assert " = " not in text and "matches job results run id" in text
    # 3A.1 correction (C4): invalid evidence on disposable copies never certifies r2
    _corrupt_current_evidence(path, tmp_path, by_rev[1]["run_id"], by_rev[2]["run_id"])
    data = StudyRecord.open(path).data
    assert data["status"] == "confirmed"
    auths = [h for h in data["history"] if h["kind"] == "workbench_verify_authorized"]
    assert [a["revision"] for a in auths] == [1, 2] and all(a["channel"] == "cli" for a in auths)
    # the first durable record of each job already named its revision before dispatch
    assert [(r["run_id"], r["revision"]) for r in seen_at_dispatch] == [
        (r1["run_id"], 1), (r2["run_id"], 2)]
    # 3A.1: restore k = 50 at r3. Physics equal r1's, but r3 was never authorized or solved.
    view = ok(call(svc, "reopen", {"study_key": key}))
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    restored = copy.deepcopy(view["saved"]["definition"])
    restored["material"]["k"] = {"value": 50, "unit": "W/(m K)"}
    pv = ok(call(svc, "preview", {**auth, "definition": restored}))["preview"]
    assert [i["run_id"] for i in pv["invalidates"]] == [r2["run_id"]]
    r3v = ok(do_apply(svc, auth, pv, "op-a5-r3-apply", rev=2))
    assert r3v["study"]["saved_revision"] == 3
    assert r3v["study"]["physical"] == data["runs"][r1["run_id"]]["basis_physical"]
    assert r3v["study"]["model_state"] == "analyst_confirmed"  # not "solved"
    assert {r["run_id"]: r["binding"] for r in r3v["runs"]} == {
        r1["run_id"]: "historical", r2["run_id"]: "historical"}
    ok(call(svc, "close", auth))
    reopened = ok(call(svc, "reopen", {"study_key": key}))
    assert reopened["study"]["model_state"] == "analyst_confirmed"
    assert [r["revision"] for r in reopened["revisions"]] == [1, 2, 3]
    assert reopened["revisions"][2]["runs"] == []
    ok(call(svc, "close", {"study_handle": reopened["study"]["handle"],
                           "lease": reopened["lease"]}))
    r3_read = wv.read(path)
    assert r3_read["saved_revision"] == 3 and r3_read["saved_revision_solved"] is False
    assert {r["revision"]: r["binding"] for r in r3_read["runs"]} == {1: "historical",
                                                                      2: "historical"}
    assert r3_read["jobs_before"] == r3_read["jobs_after"] == 2
    # repeat authorization of a completed revision returns its run; no new job
    assert wv.solve(path, 1, authorize=True)["run_id"] == r1["run_id"]
    assert wv.solve(path, 2, authorize=True)["run_id"] == r2["run_id"]
    assert wv.solve(path, 3, authorize=False)["status"] == "not_authorized"
    assert len(StudyRecord.open(path).data["runs"]) == 2
