"""3A writable local study: definition, preview, review, Apply and save, recovery (A1-A4).

Disposable studies under a temporary folder only; offline; no solver (Â§4 is in the
numerical test). Expected engineering values come from the plate exercise in the spec.
"""

from __future__ import annotations

import copy
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

from thermalfea.study import plate_definition as pdef
from thermalfea.study import record as recmod
from thermalfea.study.record import StudyRecord
from thermalfea.study.workbench import build_workbench_snapshot
from thermalfea.study.workbench_study import WritableStudyService

PLATE: dict[str, Any] = {
    "width": {"value": 100, "unit": "mm"}, "height": {"value": 40, "unit": "mm"},
    "depth": {"value": 10, "unit": "mm"},
    "material": {"name": "Plate material", "k": {"value": 50, "unit": "W/(m K)"}},
    "edges": [
        {"edge": "left", "kind": "fixed_temperature", "temperature": {"value": 400, "unit": "K"}},
        {"edge": "right", "kind": "fixed_temperature",
         "temperature": {"value": 300, "unit": "K"}},
        {"edge": "top", "kind": "adiabatic"}, {"edge": "bottom", "kind": "adiabatic"},
    ],
    "mesh_size": {"value": 5, "unit": "mm"},
}


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def make_service(root: Path) -> WritableStudyService:
    return WritableStudyService(
        root, build_lock=threading.Lock(),
        snapshot_builder=lambda m, b, src: build_workbench_snapshot(m, b, source=src))


def call(svc: WritableStudyService, name: str, body: dict[str, Any]
         ) -> tuple[int, dict[str, Any]]:
    return svc.routes()[f"/api/study/{name}"](body)


def do_apply(svc: WritableStudyService, auth: dict[str, str], pv: dict[str, Any], op: str,
             rev: int = 0, digest: str | None = None) -> tuple[int, dict[str, Any]]:
    return call(svc, "apply", {**auth, "proposal_id": pv["proposal_id"], "expected_revision": rev,
                               "candidate_hash": digest or pv["candidate_hash"],
                               "operation_id": op})


def plate(**changes: Any) -> dict[str, Any]:
    d = copy.deepcopy(PLATE)
    for key, value in changes.items():
        if key == "k":
            d["material"]["k"]["value"] = value
        else:
            d[key] = value
    return d


HOLD_SCRIPT = (
    "import os, sys, time\n"
    "from thermalfea.study.record import WriterLock\n"
    "lock = WriterLock.try_acquire(sys.argv[1], 'verify-test')\n"
    "print(('held ' if lock else 'busy ') + str(os.getpid()), flush=True)\n"
    "time.sleep(120)\n")


def hold_writer_in_subprocess(path: Path) -> tuple[subprocess.Popen[str], int]:
    """Start an independent process that claims the study's writer lock and keeps it.

    Returns the process and the pid of the interpreter that holds the lock (on Windows a
    virtual-environment launcher may sit between them).
    """
    proc = subprocess.Popen([sys.executable, "-c", HOLD_SCRIPT, str(path)],
                            stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    word, pid = proc.stdout.readline().split()
    assert word == "held", word
    return proc, int(pid)


def stop_holder(proc: subprocess.Popen[str], pid: int) -> None:
    """Kill the holder (and the interpreter behind a launcher); the OS frees its lock."""
    import os
    import signal

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    proc.kill()
    proc.wait()


def ok(res: tuple[int, dict[str, Any]], code: int = 200) -> dict[str, Any]:
    status, body = res
    assert status == code, body
    return body


def disk(svc: WritableStudyService, view: dict[str, Any]) -> dict[str, Any]:
    path = next(p for p, d in svc._scan() if d["study_id"] == view["study"]["study_key"])
    return StudyRecord.open(path).data


def opened(svc: WritableStudyService) -> tuple[dict[str, Any], dict[str, str]]:
    view = ok(call(svc, "create", {"title": "Plate exercise"}))
    return view, {"study_handle": view["study"]["handle"], "lease": view["lease"]}


def test_definition_validation_is_localized_and_never_guesses() -> None:
    bad = plate(depth=None, mesh_size={"value": 0, "unit": "mm"})
    bad.pop("depth")
    bad["material"]["k"] = {"value": float("nan"), "unit": "W/(m K)"}
    bad["edges"][3] = {"edge": "front", "kind": "adiabatic"}
    norm, issues = pdef.validate_definition(bad)
    assert norm is None
    fields = {(i["field"], i["code"]) for i in issues}
    assert ("depth", "missing") in fields
    assert ("material.k", "not_finite") in fields
    assert ("mesh_size", "not_positive") in fields
    assert ("edges[3].edge", "unknown_edge") in fields
    assert ("edges.bottom", "unresolved_edge") in fields
    wrong_unit = plate(width={"value": 100, "unit": "K"})
    assert ("width", "unit") in {(i["field"], i["code"])
                                 for i in pdef.validate_definition(wrong_unit)[1]}
    no_ref = plate()
    for e in no_ref["edges"]:
        e.pop("temperature", None)
        e["kind"] = "adiabatic"
    assert "no_temperature_reference" in {i["code"] for i in pdef.validate_definition(no_ref)[1]}
    dup = plate()
    dup["edges"].append({"edge": "left", "kind": "adiabatic"})
    assert "conflicting_edge" in {i["code"] for i in pdef.validate_definition(dup)[1]}
    norm, issues = pdef.validate_definition(PLATE)
    assert issues == [] and norm is not None
    assert norm["depth_m"] == pytest.approx(0.010) and norm["material"]["k_W_mK"] == 50.0


def test_a1_a2_create_preview_width_change_and_invalid_input(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    assert view["study"]["saved_revision"] == 0 and view["study"]["model_state"] == "blank"
    assert view["saved"]["snapshot"] is None  # empty start: no wall example, no geometry
    rec = disk(svc, view)
    assert rec["workbench"]["origin"] == "workbench-writable/1"
    assert StudyRecord.open(next(svc.root.glob("*.tfstudy"))).writer()["holder"].startswith(
        "workbench-")
    # A2: omitted depth -> localized issue, nothing proposed or committed
    incomplete = plate()
    incomplete.pop("depth")
    out = ok(call(svc, "preview", {**auth, "definition": incomplete}))
    assert out["ok"] is False and out["preview"] is None
    assert {i["field"] for i in out["issues"]} == {"depth"}
    assert disk(svc, view)["proposals"] == {} and disk(svc, view)["journal"] == []
    # A1: a real geometry preview; width 120 mm moves the right edge
    wide = plate(width={"value": 120, "unit": "mm"})
    out = ok(call(svc, "preview", {**auth, "definition": wide}))
    right = next(e for e in out["preview"]["edges"] if e["edge"] == "right")
    assert right["ok"] and right["extent_m"]["x_m"] == pytest.approx([0.12, 0.12])
    first = out["preview"]["proposal_id"]
    out = ok(call(svc, "preview", {**auth, "definition": PLATE}))
    pv = out["preview"]
    assert not pv["blocking"] and pv["base_revision"] == 0
    edges = {e["edge"]: e for e in pv["edges"]}
    assert edges["right"]["extent_m"]["x_m"] == pytest.approx([0.1, 0.1])
    assert edges["left"]["length_m"] == pytest.approx(0.04)
    assert edges["left"]["physical_area_m2"] == pytest.approx(0.0004)
    assert all(e["members"] == 1 and e["owners"] == ["Plate"] for e in edges.values())
    assert pv["snapshot"]["meta"]["source"]["kind"] == "engineering_candidate"
    data = disk(svc, view)
    assert data["proposals"][first]["status"] == "superseded"
    assert data["baseline"]["model_hash"] == rec["baseline"]["model_hash"]  # review != save
    assert data["journal"] == [] and data["runs"] == {}


def test_a3_discard_apply_once_stale_preview_stale_tab_and_retry(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    out = ok(call(svc, "discard", {**auth, "proposal_id": pv["proposal_id"]}))
    assert out["study"]["saved_revision"] == 0 and out["preview"] is None
    assert disk(svc, view)["proposals"][pv["proposal_id"]]["status"] == "rejected"
    # discarded proposal can never be applied
    status, body = do_apply(svc, auth, pv, "op-discarded-1")
    assert status == 409 and body["error_code"] == "proposal_superseded"
    old = ok(call(svc, "preview", {**auth, "definition": plate(k=40)}))["preview"]
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    status, body = do_apply(svc, auth, old, "op-old-preview")
    assert status == 409 and body["proposal_status"] == "superseded"
    # altered payload: a different candidate hash is refused under the lock
    status, body = do_apply(svc, auth, pv, "op-altered", digest="0" * 20)
    assert status == 409 and body["error_code"] == "candidate_mismatch"
    # stale tab: another tab takes over; the first lease can no longer save
    taken = ok(call(svc, "reopen", {"study_key": view["study"]["study_key"], "take_over": True}))
    status, body = do_apply(svc, auth, pv, "op-stale")
    assert status == 409 and body["error_code"] == "lease_superseded"
    status, body = call(svc, "reopen", {"study_key": view["study"]["study_key"]})
    assert status == 409 and body["error_code"] == "study_open_elsewhere"
    # 3A.2: the previous tab's unsaved review does not transfer with editing
    assert taken["preview"] is None and taken["draft"]["definition"] is None
    auth = {**auth, "lease": taken["lease"]}
    status, body = do_apply(svc, auth, pv, "op-not-transferred")
    assert status == 409 and body["proposal_status"] == "superseded"
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    req = {**auth, "proposal_id": pv["proposal_id"], "expected_revision": 0,
           "candidate_hash": pv["candidate_hash"], "operation_id": "op-apply-r1"}
    first = ok(call(svc, "apply", req))
    assert first["revision"] == 1 and first["replayed"] is False
    again = ok(call(svc, "apply", req))  # lost response: the ledger replays the first outcome
    assert again["replayed"] is True and again["revision"] == 1
    data = disk(svc, view)
    assert len(data["journal"]) == 1 and data["journal"][0]["proposal_id"] == pv["proposal_id"]
    assert data["journal"][0]["authorized_by"]["via"] == "approval"
    appr = [a for a in data["approvals"] if a["proposal_id"] == pv["proposal_id"]]
    assert len(appr) == 1 and appr[0]["channel"] == "workbench" and appr[0]["used"]
    assert [r["revision"] for r in data["revisions"]] == [1]
    status, body = call(svc, "apply", {**req, "operation_id": "op-apply-again"})
    assert status == 409  # a second Apply of the same review commits nothing
    assert len(disk(svc, view)["journal"]) == 1


def test_a3_second_process_writer_cannot_open(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    ok(call(svc, "close", auth))
    path = next(svc.root.glob("*.tfstudy"))
    # 3A.1: a second process really holds the OS writer lock (a JSON file alone does not)
    holder, pid = hold_writer_in_subprocess(path)
    try:
        status, body = call(svc, "reopen", {"study_key": view["study"]["study_key"]})
        assert status == 409 and body["error_code"] == "study_locked"
        assert body["writer_pid"] == pid
    finally:
        stop_holder(holder, pid)
    # a dead holder's lock is released by the OS and can be claimed
    ok(call(svc, "reopen", {"study_key": view["study"]["study_key"]}))


def _inject_manifest_failure(monkeypatch: pytest.MonkeyPatch, *, persistent: bool) -> None:
    orig = recmod._atomic_write_text

    def boom(path: Path, text: str) -> None:
        if path.name == "study.json" and ('"applied"' in text or persistent):
            raise OSError("injected manifest replacement failure")
        orig(path, text)

    monkeypatch.setattr(recmod, "_atomic_write_text", boom)


def test_a4_failed_save_keeps_disk_and_session_on_prior_revision(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    before = disk(svc, view)
    ost = svc._open[auth["study_handle"]]
    store_before = ost.study.session.store
    _inject_manifest_failure(monkeypatch, persistent=False)
    status, body = do_apply(svc, auth, pv, "op-fail-1")
    monkeypatch.undo()
    assert status == 500 and body["error_code"] == "save_failed"
    assert body["persisted_revision"] == 0 and body["journal_count"] == 0
    # the in-memory store did mutate before the failed write; it was rolled back natively
    assert store_before.read()[1] == 0
    after = disk(svc, view)
    sess = svc._open[auth["study_handle"]].study.session
    assert sess.revision() == 0 and after["journal"] == [] and after["revisions"] == []
    assert after["baseline"]["model_hash"] == before["baseline"]["model_hash"]
    assert sess.record.data["baseline"]["model_hash"] == after["baseline"]["model_hash"]
    assert after["proposals"][pv["proposal_id"]]["status"] == "stale"
    appr = [a for a in after["approvals"] if a["proposal_id"] == pv["proposal_id"]]
    assert appr and all(a["used"] and a["invalidated"] == "save_failed" for a in appr)
    assert "op-fail-1" not in after["operations"]
    assert any(h["kind"] == "workbench_apply_failed" for h in after["history"])
    # no reusable stale approval: the failed review cannot be applied
    status, body = do_apply(svc, auth, pv, "op-fail-2")
    assert status == 409
    # a fresh review and retry succeed
    pv2 = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    done = ok(do_apply(svc, auth, pv2, "op-retry"))
    assert done["revision"] == 1 and len(disk(svc, view)["journal"]) == 1


def test_a4_persistent_failure_blocks_writes_until_reconcile(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    _inject_manifest_failure(monkeypatch, persistent=True)
    status, body = do_apply(svc, auth, pv, "op-persist-1")
    assert status == 500 and body["error_code"] == "save_failed"
    status, body = call(svc, "preview", {**auth, "definition": PLATE})
    assert status == 409 and body["error_code"] == "reconcile_required"
    monkeypatch.undo()
    out = ok(call(svc, "reconcile", auth))
    assert out["reconciled"] is True and out["committed"] is False
    assert out["study"]["saved_revision"] == 0 and out["study"]["needs_reconcile"] is None
    data = disk(svc, view)
    assert data["journal"] == [] and "op-persist-1" not in data["operations"]


def test_conductivity_only_revision_preserves_identity_and_reopens(tmp_path: Path) -> None:
    svc = make_service(tmp_path / "studies")
    view, auth = opened(svc)
    pv = ok(call(svc, "preview", {**auth, "definition": PLATE}))["preview"]
    ok(do_apply(svc, auth, pv, "op-r1-apply"))
    r1 = disk(svc, view)
    ok(call(svc, "close", auth))
    assert StudyRecord.open(next(svc.root.glob("*.tfstudy"))).writer() is None  # released
    listed = ok(call(svc, "list", {}))["studies"]
    assert listed[0]["saved_revision"] == 1
    view = ok(call(svc, "reopen", {"study_key": listed[0]["study_key"]}))
    auth = {"study_handle": view["study"]["handle"], "lease": view["lease"]}
    assert view["saved"]["check"]["ok"] is True and view["saved"]["revision"] == 1
    saved_def = view["saved"]["definition"]
    assert saved_def["mesh_size"] == {"value": 5.0, "unit": "mm"}
    assert {e["edge"]: e["kind"] for e in saved_def["edges"]} == {
        "left": "fixed_temperature", "right": "fixed_temperature", "bottom": "adiabatic",
        "top": "adiabatic"}
    assert view["study"]["model_state"] == "saved_draft"
    same = ok(call(svc, "preview", {**auth, "definition": saved_def}))
    assert same["ok"] is False and same["issues"][0]["code"] == "no_change"
    edited = copy.deepcopy(saved_def)
    edited["material"]["k"] = {"value": 25, "unit": "W/(m K)"}
    pv = ok(call(svc, "preview", {**auth, "definition": edited}))["preview"]
    assert pv["changes"] == [
        "Material Plate material: Conductivity (along axis) 50 W/(m K) \u2192 25 W/(m K)"]
    assert pv["origins"]["material.k"] == {"source": "owner"}
    assert pv["origins"]["width"] == {"source": "saved", "revision": 1}
    ok(do_apply(svc, auth, pv, "op-r2-apply", rev=1))
    r2 = disk(svc, view)
    m1 = StudyRecord.open(next(svc.root.glob("*.tfstudy"))).get_model(
        r1["baseline"]["model_hash"])
    m2 = StudyRecord.open(next(svc.root.glob("*.tfstudy"))).get_model(
        r2["baseline"]["model_hash"])
    assert [r["revision"] for r in r2["revisions"]] == [1, 2] and len(r2["journal"]) == 2
    for key in ("geometry", "selections", "regions", "bcs", "parts", "mesh_settings"):
        assert m1[key] == m2[key], key  # identity, assignments, selections, mesh kept
    assert m1["materials"]["Plate material"]["k"]["value"] == 50.0
    assert m2["materials"]["Plate material"]["k"]["value"] == 25.0
    assert r2["runs"] == {}  # no implicit solve on Apply or reopen


def test_a6_foreign_or_imported_study_is_never_writable(tmp_path: Path) -> None:
    """A .tfstudy not created by this editor (e.g. an import copied into the folder) is not
    listed or reopened for writing, and is left byte-identical."""
    from thermalfea.study import open_study

    root = tmp_path / "studies"
    root.mkdir()
    st = open_study(root / "imported.tfstudy", create=True, title="Imported")
    st.close()
    before = (root / "imported.tfstudy" / "study.json").read_bytes()
    svc = make_service(root)
    assert ok(call(svc, "list", {}))["studies"] == []
    key = StudyRecord.open(root / "imported.tfstudy").data["study_id"]
    status, body = call(svc, "reopen", {"study_key": key})
    assert status == 404 and body["error_code"] == "unknown_study"
    status, body = call(svc, "preview", {"study_handle": "guess", "lease": "x",
                                         "definition": PLATE})
    assert status == 404
    assert (root / "imported.tfstudy" / "study.json").read_bytes() == before
    assert not (root / "imported.tfstudy" / "writer.lock").exists()
