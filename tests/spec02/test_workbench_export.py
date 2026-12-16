"""Deterministic tests for ThermalFEA Workbench Increment 1 snapshot export and HTTP server."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.functions import Constant, Expression
from thermalfea.model.bcs import Adiabatic
from thermalfea.model.selections import Fingerprint, Selection
from thermalfea.model.serialize import to_json
from thermalfea.study import checks, cli, jobs, open_study, record, workbench
from thermalfea.study.record import physical_digest
from thermalfea.study.samples import SAMPLES, build_sample, build_two_slab_wall
from thermalfea.study.workbench import (
    SCHEMA_VERSION,
    build_workbench_snapshot,
    create_workbench_server,
    export_model_file_snapshot,
    export_sample_snapshot,
    export_study_snapshot,
)


def _obj(snap: dict[str, Any], *, name: str, group: str | None = None) -> dict[str, Any]:
    matches = [
        o
        for o in snap["objects"]
        if o["name"] == name and (group is None or o["group"] == group)
    ]
    assert len(matches) == 1, f"expected 1 object named {name!r} (group={group!r}), got {matches}"
    return matches[0]


def _field(obj: dict[str, Any], label: str) -> dict[str, Any]:
    matches = [f for f in obj["inspector"] if f["label"] == label]
    assert len(matches) == 1, f"expected 1 field {label!r} on {obj['name']!r}, got {matches}"
    return matches[0]


def test_reference_wall_snapshot_real_backend_data() -> None:
    snap = export_sample_snapshot("wall")

    meta = snap["meta"]
    assert meta["schema_version"] == SCHEMA_VERSION == "workbench-snapshot/1"
    assert meta["read_only"] is True
    assert meta["analysis"] == "planar"
    assert meta["depth_m"] == pytest.approx(0.1)
    assert meta["counts"]["uncovered_exteriors"] == 0

    geo = snap["geometry"]
    assert isinstance(geo["build_id"], str) and geo["build_id"]
    surfaces = geo["surfaces"]
    assert len(surfaces) == 2
    assert {s["part_name"] for s in surfaces} == {"HotSlab", "ColdSlab"}
    for surf in surfaces:
        assert surf["area_m2"] == pytest.approx(0.001)
        assert surf["loops"]
        for loop in surf["loops"]:
            assert len(loop) >= 4

    curves = geo["curves"]
    assert len(curves) == 7
    shared_curves = [c for c in curves if c["kind"] == "shared"]
    assert len(shared_curves) == 1
    assert shared_curves[0]["physical_area_m2"] == pytest.approx(0.01)

    for obj_name in (
        "HotSlab",
        "ColdSlab",
        "Joint",
        "Hot face",
        "Cold face",
        "Insulated edge 1",
        "Insulated edge 2",
    ):
        obj = _obj(snap, name=obj_name)
        assert obj["id_kind"] == "persistent_uid"
        assert obj["id"]
        assert obj["status"] == "resolved"

    joint = _obj(snap, name="Joint", group="Interfaces")
    assert _field(joint, "Physical area")["value"] == pytest.approx(0.01)
    assert _field(joint, "Conductance h")["value"] == pytest.approx(1000.0)
    assert _field(joint, "Joint resistance 1/(hA)")["value"] == pytest.approx(0.1)
    assert _field(joint, "Connected parts")["value"] == "HotSlab ↔ ColdSlab"
    markers = joint["geometry_ref"]["side_markers"]
    assert len(markers) == 2
    assert {m["part"] for m in markers} == {"HotSlab", "ColdSlab"}

    for ins_name in ("Insulated edge 1", "Insulated edge 2"):
        ins = _obj(snap, name=ins_name, group="Loads & conditions")
        assert ins["kind"] == "Explicit adiabatic"
        assert ins["status"] == "resolved"
    assert not [o for o in snap["objects"] if o["group"] == "Uncovered exteriors"]

    study = snap["study"]
    assert study["present"] is True
    assert study["workflow"]["active_stage"] == "review"
    open_props = [p for p in study["proposals"] if p["status"] == "proposed"]
    assert len(open_props) == 1
    assert any(t.get("object_id") == joint["id"] for t in open_props[0]["targets"])

    emap = snap["entity_map"]
    assert emap["build_id"] == geo["build_id"]
    hot_slab = _obj(snap, name="HotSlab", group="Parts")
    cold_slab = _obj(snap, name="ColdSlab", group="Parts")
    hot_surf_tags = [s["tag"] for s in surfaces if s["part_name"] == "HotSlab"]
    cold_surf_tags = [s["tag"] for s in surfaces if s["part_name"] == "ColdSlab"]
    assert hot_slab["id"] in emap["surfaces"][str(hot_surf_tags[0])]
    assert cold_slab["id"] in emap["surfaces"][str(cold_surf_tags[0])]
    assert joint["id"] in emap["curves"][str(shared_curves[0]["tag"])]

    mesh_obj = _obj(snap, name="Mesh", group="Setup")
    assert mesh_obj["status"] == "unavailable"
    mesh_status = _field(mesh_obj, "Mesh status")
    assert mesh_status["unavailable"] is True
    assert mesh_status["reason"]

    results_obj = _obj(snap, name="FEM results", group="Results")
    assert results_obj["status"] == "unavailable"
    for label in ("Current solved runs", "Field visualization"):
        fld = _field(results_obj, label)
        assert fld["unavailable"] is True
        assert fld["reason"]


def test_asymmetric_wall_variation_and_explicit_vs_uncovered_distinction() -> None:
    snap = export_sample_snapshot("wall_asymmetric")

    assert snap["meta"]["depth_m"] == pytest.approx(0.05)
    assert snap["meta"]["counts"]["uncovered_exteriors"] == 2
    assert snap["meta"]["counts"]["uncovered_edge_groups"] == 1

    hot_slab = _obj(snap, name="HotSlab", group="Parts")
    cold_slab = _obj(snap, name="ColdSlab", group="Parts")
    assert _field(hot_slab, "Dimensions (x × y)")["value"] == "15 × 80 mm"
    assert _field(hot_slab, "Depth")["value"] == pytest.approx(50.0)
    assert _field(hot_slab, "Material")["value"] == "Carbon steel (45 W/(m·K))"
    assert _field(cold_slab, "Dimensions (x × y)")["value"] == "25 × 80 mm"
    assert _field(cold_slab, "Depth")["value"] == pytest.approx(50.0)
    assert _field(cold_slab, "Material")["value"] == "Ceramic tile (2.5 W/(m·K))"

    joint = _obj(snap, name="Joint", group="Interfaces")
    assert _field(joint, "Physical area")["value"] == pytest.approx(0.004)
    assert _field(joint, "Conductance h")["value"] == pytest.approx(600.0)
    assert _field(joint, "Joint resistance 1/(hA)")["value"] == pytest.approx(
        1.0 / (600.0 * 0.004)
    )

    explicit_adiabatic = [
        o
        for o in snap["objects"]
        if o["group"] == "Loads & conditions" and o["kind"] == "Explicit adiabatic"
    ]
    assert len(explicit_adiabatic) == 1
    assert explicit_adiabatic[0]["name"] == "Insulated edge 1"
    assert explicit_adiabatic[0]["status"] == "resolved"

    uncovered = [o for o in snap["objects"] if o["group"] == "Uncovered exteriors"]
    assert len(uncovered) == 2
    owners = set()
    for item in uncovered:
        assert item["status"] == "implicit_zero_flux"
        assert item["kind"] == "Uncovered exterior (implicit zero-flux)"
        assert item["kind"] != "Explicit adiabatic"
        owners.add(_field(item, "Owner part")["value"])
    assert owners == {"HotSlab", "ColdSlab"}


def test_stale_selection_and_unavailable_expression_properties_reported_honestly(
    tmp_path: Path,
) -> None:
    st = open_study(tmp_path / "stale.tfstudy", create=True, title="Stale test")
    try:
        build_two_slab_wall(st, confirm=False)
        model, _rev = st.session.snapshot()
    finally:
        st.close()

    mat_name = next(iter(model.materials))
    model.materials[mat_name].k = Expression("10 + 0.01*T")

    target_bc = next(bc for bc in model.bcs if bc.name == "Hot face")
    old_sel = model.selections[target_bc.selection]
    model.selections[target_bc.selection] = Selection(
        old_sel.name,
        1,
        tags=[9999],
        fingerprints=[Fingerprint(1, (99.0, 99.0, 0.0), 1.0, (99.0, 99.0, 0.0, 99.0, 99.0, 0.0))],
        uid=old_sel.uid,
        recipe={},
    )

    snap = build_workbench_snapshot(model)

    bc_obj = _obj(snap, name="Hot face", group="Loads & conditions")
    assert bc_obj["status"] == "stale"
    area_fld = _field(bc_obj, "Physical area")
    assert area_fld["unavailable"] is True
    assert area_fld["value"] is None

    sel_obj = _obj(snap, name=old_sel.name, group="Named regions")
    assert sel_obj["status"] == "stale"
    assert _field(sel_obj, "Physical area")["unavailable"] is True

    mat_obj = _obj(snap, name=mat_name, group="Materials")
    k_fld = _field(mat_obj, "Thermal conductivity k")
    assert k_fld["unavailable"] is True
    assert k_fld["value"] is None
    assert k_fld["reason"]


def test_model_file_changes_reflected_automatically_over_localhost_http(
    tmp_path: Path,
) -> None:
    st = open_study(tmp_path / "http.tfstudy", create=True, title="HTTP test")
    try:
        build_two_slab_wall(st, confirm=False)
        model, _rev = st.session.snapshot()
    finally:
        st.close()

    tfea_path = tmp_path / "wall.tfea"
    api.save(model, tfea_path)

    server = create_workbench_server(
        lambda _s: export_model_file_snapshot(tfea_path),
        host="127.0.0.1",
        port=0,
        available_samples=[{"key": "wall", "label": "Wall", "description": "Reference wall"}],
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        base = f"http://{host}:{port}"

        with urllib.request.urlopen(f"{base}/api/snapshot") as resp:
            assert resp.status == 200
            snap1 = json.loads(resp.read().decode("utf-8"))

        joint1 = _obj(snap1, name="Joint", group="Interfaces")
        assert _field(joint1, "Conductance h")["value"] == pytest.approx(1000.0)
        mat1 = _obj(snap1, name="Slab k10", group="Materials")
        assert _field(mat1, "Thermal conductivity k")["value"] == pytest.approx(10.0)
        hot1 = _obj(snap1, name="HotSlab", group="Parts")
        assert "10 W/(m·K)" in _field(hot1, "Material")["value"]

        # Mutate the .tfea file on disk without restarting the server
        updated = api.load(tfea_path)
        updated.contacts[0].conductance = Constant(2500.0)
        updated.materials["Slab k10"].k = Constant(25.0)
        api.save(updated, tfea_path)

        with urllib.request.urlopen(f"{base}/api/snapshot") as resp:
            assert resp.status == 200
            snap2 = json.loads(resp.read().decode("utf-8"))

        joint2 = _obj(snap2, name="Joint", group="Interfaces")
        assert _field(joint2, "Conductance h")["value"] == pytest.approx(2500.0)
        assert _field(joint2, "Joint resistance 1/(hA)")["value"] == pytest.approx(0.04)
        mat2 = _obj(snap2, name="Slab k10", group="Materials")
        assert _field(mat2, "Thermal conductivity k")["value"] == pytest.approx(25.0)
        hot2 = _obj(snap2, name="HotSlab", group="Parts")
        assert "25 W/(m·K)" in _field(hot2, "Material")["value"]

        with urllib.request.urlopen(f"{base}/api/samples") as resp:
            assert resp.status == 200
            samples_data = json.loads(resp.read().decode("utf-8"))
        assert samples_data["samples"][0]["key"] == "wall"

        for bad_path in ("/../pyproject.toml", "/../../pyproject.toml"):
            with pytest.raises(urllib.error.HTTPError) as exc_info:
                urllib.request.urlopen(f"{base}{bad_path}")
            assert exc_info.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def test_cli_export_workbench_writes_valid_snapshot_json(tmp_path: Path) -> None:
    study_path = tmp_path / "cli_wall.tfstudy"
    st = open_study(study_path, create=True, title="CLI Wall")
    try:
        build_sample(st, "wall")
    finally:
        st.close()

    out_json = tmp_path / "study_snap.json"
    out_json2 = tmp_path / "sample_asym.json"

    rc1 = cli.main([str(study_path), "export-workbench", "--out", str(out_json)])
    rc2 = workbench.main(["--sample", "wall_asymmetric", "--out", str(out_json2)])

    assert rc1 == 0
    assert rc2 == 0

    data1 = json.loads(out_json.read_text(encoding="utf-8"))
    data2 = json.loads(out_json2.read_text(encoding="utf-8"))
    assert data1["meta"]["schema_version"] == "workbench-snapshot/1"
    assert data2["meta"]["schema_version"] == "workbench-snapshot/1"
    assert data1["study"]["present"] is True
    assert data2["meta"]["counts"]["uncovered_exteriors"] == 2


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_wb01_read_only_study_export_and_http_leave_study_untouched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    study_path = tmp_path / "ro.tfstudy"
    st = open_study(study_path, create=True, title="Read-only study")
    try:
        build_sample(st, "wall")
        model, rev = st.session.snapshot()
        phys = physical_digest(to_json(model))
    finally:
        st.close()

    study_json_path = study_path / "study.json"
    study_data = json.loads(study_json_path.read_text(encoding="utf-8"))
    study_data["runs"] = {
        "run-queued-1": {
            "run_id": "run-queued-1",
            "label": "Queued solver job",
            "variant": None,
            "revision": rev,
            "basis_physical": phys,
            "state": "queued",
            "submitted": 100.0,
        },
        "run-running-dead": {
            "run_id": "run-running-dead",
            "label": "Dead PID running job",
            "variant": None,
            "revision": rev,
            "basis_physical": phys,
            "state": "running",
            "pid": 99999999,
            "submitted": 101.0,
        },
    }
    study_json_path.write_text(json.dumps(study_data, indent=2), encoding="utf-8")

    corrupt_study = tmp_path / "corrupt.tfstudy"
    corrupt_study.mkdir()
    (corrupt_study / "study.json").write_text("{corrupt json", encoding="utf-8")

    before_ro = _tree_hashes(study_path)
    before_corrupt = _tree_hashes(corrupt_study)
    assert "writer.lock" not in before_ro

    calls: list[str] = []

    def _spy(name: str):
        def _blocked(*_args: Any, **_kwargs: Any) -> Any:
            calls.append(name)
            raise AssertionError(f"forbidden mutating/worker call: {name}")

        return _blocked

    import thermalfea.study as study_pkg

    monkeypatch.setattr(study_pkg, "open_study", _spy("open_study"))
    monkeypatch.setattr(workbench, "open_study", _spy("workbench.open_study"))
    monkeypatch.setattr(jobs.JobQueue, "reconnect", _spy("JobQueue.reconnect"))
    monkeypatch.setattr(jobs.JobQueue, "submit", _spy("JobQueue.submit"))
    monkeypatch.setattr(jobs.JobQueue, "cancel", _spy("JobQueue.cancel"))
    monkeypatch.setattr(record.StudyRecord, "acquire_writer", _spy("StudyRecord.acquire_writer"))

    # (a) CLI export
    out_json = tmp_path / "ro_export.json"
    assert cli.main([str(study_path), "export-workbench", "--out", str(out_json)]) == 0
    cli_snap = json.loads(out_json.read_text(encoding="utf-8"))
    assert cli_snap["study"]["present"] is True
    assert len(cli_snap["study"]["current_runs"]) == 2
    assert cli_snap["study"]["workflow"]["active_stage"] == "solve"

    # (b) Direct export_study_snapshot
    direct_snap = export_study_snapshot(study_path)
    assert direct_snap["study"]["workflow"]["owner"] == "Solver active"

    # (c) HTTP GET /api/snapshot twice (initial load + refresh)
    server = create_workbench_server(
        lambda _s: export_study_snapshot(study_path),
        host="127.0.0.1",
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        base = f"http://{host}:{port}"
        for _ in range(2):
            with urllib.request.urlopen(f"{base}/api/snapshot") as resp:
                assert resp.status == 200
                http_snap = json.loads(resp.read().decode("utf-8"))
                assert http_snap["study"]["workflow"]["active_stage"] == "solve"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    # (d) Failed read on corrupt study.json leaves folder untouched
    with pytest.raises(ModelError):
        export_study_snapshot(corrupt_study)

    assert _tree_hashes(study_path) == before_ro
    assert _tree_hashes(corrupt_study) == before_corrupt
    assert not (study_path / "writer.lock").exists()
    assert not (corrupt_study / "writer.lock").exists()
    assert calls == []


def test_wb02_workflow_and_evidence_honesty(tmp_path: Path) -> None:
    st = open_study(tmp_path / "wb02.tfstudy", create=True, title="WB-02 Honesty")
    try:
        build_two_slab_wall(st, confirm=True, propose_conductance_W_m2K=None)
        model, _rev = st.session.snapshot()
        built = st.session.built(model)
        base_study = copy.deepcopy(st.record.data)
    finally:
        st.close()

    model_json = to_json(model)
    phys = physical_digest(model_json)

    def _base_study(revision: int = 2) -> dict[str, Any]:
        sd = copy.deepcopy(base_study)
        sd["status"] = "confirmed"
        sd["proposals"] = {}
        sd["decisions"] = {}
        sd["runs"] = {}
        sd["verdicts"] = []
        sd["dispositions"] = []
        return sd

    # a. Pending proposal older than 25 events stays visible
    sd_a = _base_study(revision=2)
    sd_a["proposals"]["prop-open-old"] = {
        "id": "prop-open-old",
        "tool": "propose_contact_change",
        "title": "Old pending proposal",
        "status": "proposed",
        "variant": None,
        "base_revision": 2,
        "created": 1.0,
        "targets": [],
    }
    for i in range(30):
        pid = f"prop-hist-{i:02d}"
        sd_a["proposals"][pid] = {
            "id": pid,
            "tool": "propose_contact_change",
            "title": f"Historical proposal {i}",
            "status": "applied" if i % 2 == 0 else "declined",
            "variant": None,
            "base_revision": 2,
            "created": 10.0 + i,
            "targets": [],
        }
    snap_a = build_workbench_snapshot(
        model, built, study_data=sd_a, model_json=model_json, revision=2
    )
    assert "prop-open-old" in [p["id"] for p in snap_a["study"]["proposals"]]
    assert "prop-open-old" in [p["id"] for p in snap_a["study"]["open_proposals"]]
    assert snap_a["study"]["workflow"]["active_stage"] == "review"

    # b. Timeout and interruption on confirmed study
    for bad_state, expected_phrase in (
        ("timeout", "timed out"),
        ("interrupted", "interrupted"),
    ):
        sd_b = _base_study(revision=2)
        sd_b["runs"][f"run-{bad_state}"] = {
            "run_id": f"run-{bad_state}",
            "label": f"Run {bad_state}",
            "variant": None,
            "revision": 2,
            "basis_physical": phys,
            "state": bad_state,
            "error": f"Job {expected_phrase}.",
            "completed": 50.0,
        }
        snap_b = build_workbench_snapshot(
            model, built, study_data=sd_b, model_json=model_json, revision=2
        )
        wf_b = snap_b["study"]["workflow"]
        assert wf_b["active_stage"] == "solve"
        assert wf_b["tone"] == "red"
        assert expected_phrase in wf_b["headline"].lower()
        assert expected_phrase in wf_b["owner"].lower()
        assert "ready" not in wf_b["owner"].lower()
        assert "ready" not in wf_b["headline"].lower()

    # c. Old verdict with newer run is NOT mistaken for verification
    sd_c = _base_study(revision=2)
    sd_c["runs"] = {
        "run-old": {
            "run_id": "run-old",
            "label": "Old run",
            "variant": None,
            "revision": 1,
            "basis_physical": "stale-digest",
            "state": "complete",
            "completed": 10.0,
        },
        "run-new": {
            "run_id": "run-new",
            "label": "Current run",
            "variant": None,
            "revision": 2,
            "basis_physical": phys,
            "state": "complete",
            "completed": 20.0,
        },
    }
    old_rows = [{"requirement": "Energy balance", "status": "passed"}]
    sd_c["verdicts"] = [
        {
            "id": "ver-old",
            "run_id": "run-old",
            "overall": checks.overall_recommendation(old_rows),
            "rows": old_rows,
        }
    ]
    snap_c = build_workbench_snapshot(
        model, built, study_data=sd_c, model_json=model_json, revision=2
    )
    assert snap_c["study"]["verdicts"] == []
    assert [v["verdict_id"] for v in snap_c["study"]["historical_verdicts"]] == ["ver-old"]
    wf_c = snap_c["study"]["workflow"]
    assert wf_c["active_stage"] == "evaluate"
    assert "not yet verified" in wf_c["headline"].lower()
    assert "run verification" in wf_c["next_action"].lower()

    # d. Successful retry supersedes earlier failure
    sd_d = _base_study(revision=2)
    sd_d["runs"] = {
        "run-fail": {
            "run_id": "run-fail",
            "label": "First attempt",
            "variant": None,
            "revision": 2,
            "basis_physical": phys,
            "state": "failed",
            "error": "Transient solver failure",
            "completed": 10.0,
        },
        "run-ok": {
            "run_id": "run-ok",
            "label": "Retry attempt",
            "variant": None,
            "revision": 2,
            "basis_physical": phys,
            "state": "complete",
            "completed": 20.0,
        },
    }
    snap_d = build_workbench_snapshot(
        model, built, study_data=sd_d, model_json=model_json, revision=2
    )
    wf_d = snap_d["study"]["workflow"]
    assert wf_d["active_stage"] == "evaluate"
    assert wf_d["tone"] != "red"
    assert "blocked" not in wf_d["owner"].lower()

    # e. Revision drift marks open proposal stale
    sd_e = _base_study(revision=3)
    sd_e["proposals"]["prop-r2"] = {
        "id": "prop-r2",
        "tool": "propose_contact_change",
        "title": "Outdated r2 change",
        "status": "proposed",
        "variant": None,
        "base_revision": 2,
        "created": 5.0,
        "targets": [],
    }
    snap_e = build_workbench_snapshot(
        model, built, study_data=sd_e, model_json=model_json, revision=3
    )
    assert snap_e["study"]["open_proposals"] == []
    assert len(snap_e["study"]["stale_proposals"]) == 1
    stale_prop = next(p for p in snap_e["study"]["proposals"] if p["id"] == "prop-r2")
    assert stale_prop["status"] == "stale"
    assert stale_prop["applicable"] is False
    assert snap_e["study"]["workflow"]["active_stage"] == "review"
    assert snap_e["study"]["workflow"]["tone"] == "red"

    # f. Standalone model has no implied study history
    snap_f = build_workbench_snapshot(model, built, study=None, study_data=None)
    assert snap_f["study"]["present"] is False
    assert snap_f["study"]["status"] == "standalone"
    stage_notes = {s["id"]: s["note"] for s in snap_f["study"]["workflow"]["stages"]}
    assert stage_notes["review"] == "No study"
    assert stage_notes["solve"] == "No study"
    assert stage_notes["evaluate"] == "No study"


def test_wb03_suppressed_bc_yields_to_uncovered_or_active_replacement(tmp_path: Path) -> None:
    st = open_study(tmp_path / "wb03.tfstudy", create=True, title="WB-03 Suppressed BC")
    try:
        build_sample(st, "wall")
        model, _rev = st.session.snapshot()
    finally:
        st.close()

    ins2_bc = next(bc for bc in model.bcs if bc.name == "Insulated edge 2")
    ins2_bc.active = False

    snap1 = build_workbench_snapshot(model)
    ins2_obj = _obj(snap1, name="Insulated edge 2", group="Loads & conditions")
    assert ins2_obj["status"] == "suppressed"

    uncovered = [o for o in snap1["objects"] if o["group"] == "Uncovered exteriors"]
    assert len(uncovered) == 2
    assert snap1["meta"]["counts"]["uncovered_edge_groups"] == 1
    assert snap1["meta"]["counts"]["uncovered_exteriors"] == 2

    top_tags: list[int] = []
    for item in uncovered:
        assert item["status"] == "implicit_zero_flux"
        tag = item["geometry_ref"]["tags"][0]
        top_tags.append(tag)
        owner = _field(item, "Owner part")["value"]
        assert item["name"] == f"Top · {owner} (c{tag})"
        curve_ids = snap1["entity_map"]["curves"][str(tag)]
        assert curve_ids[0] == item["id"]
        assert ins2_obj["id"] in curve_ids[1:]

    # Active replacement Adiabatic BC on the top edge while keeping Insulated edge 2 suppressed
    model.bcs.append(Adiabatic("Top replacement", ins2_bc.selection, active=True))
    snap2 = build_workbench_snapshot(model)

    assert snap2["meta"]["counts"]["uncovered_exteriors"] == 0
    assert not [o for o in snap2["objects"] if o["group"] == "Uncovered exteriors"]
    ins2_obj2 = _obj(snap2, name="Insulated edge 2", group="Loads & conditions")
    rep_obj = _obj(snap2, name="Top replacement", group="Loads & conditions")
    assert ins2_obj2["status"] == "suppressed"
    assert rep_obj["status"] == "resolved"
    for tag in top_tags:
        curve_ids = snap2["entity_map"]["curves"][str(tag)]
        assert curve_ids[0] == rep_obj["id"]
        assert ins2_obj2["id"] in curve_ids[1:]


def test_wb04_starting_sample_and_source_isolation(tmp_path: Path) -> None:
    samples_meta = [
        {"key": k, "label": SAMPLES[k]["label"], "description": SAMPLES[k]["description"]}
        for k in ("wall", "wall_asymmetric")
    ]
    sample_server = create_workbench_server(
        lambda sample_q: export_sample_snapshot(
            sample_q if sample_q in SAMPLES else "wall_asymmetric"
        ),
        host="127.0.0.1",
        port=0,
        available_samples=samples_meta,
        default_sample="wall_asymmetric",
    )
    t1 = threading.Thread(target=sample_server.serve_forever, daemon=True)
    t1.start()
    try:
        host, port = sample_server.server_address[:2]
        base = f"http://{host}:{port}"

        with urllib.request.urlopen(f"{base}/api/samples") as resp:
            assert resp.status == 200
            samples_info = json.loads(resp.read().decode("utf-8"))
        assert samples_info["default_sample"] == "wall_asymmetric"

        with urllib.request.urlopen(f"{base}/api/snapshot") as resp:
            assert resp.status == 200
            snap_default = json.loads(resp.read().decode("utf-8"))
        assert snap_default["meta"]["source"]["sample_key"] == "wall_asymmetric"

        with urllib.request.urlopen(f"{base}/api/snapshot?sample=wall") as resp:
            assert resp.status == 200
            snap_wall = json.loads(resp.read().decode("utf-8"))
        assert snap_wall["meta"]["source"]["sample_key"] == "wall"

        with urllib.request.urlopen(f"{base}/api/snapshot?sample=wall_asymmetric") as resp:
            assert resp.status == 200
            snap_back = json.loads(resp.read().decode("utf-8"))
        assert snap_back["meta"]["source"]["sample_key"] == "wall_asymmetric"
    finally:
        sample_server.shutdown()
        sample_server.server_close()
        t1.join(timeout=2.0)

    # Standalone .tfea server ignores ?sample=wall and preserves exact .tfea source
    st = open_study(tmp_path / "wb04.tfstudy", create=True, title="WB-04 Model")
    try:
        build_two_slab_wall(st, name="Isolated model", confirm=False)
        model, _rev = st.session.snapshot()
    finally:
        st.close()

    tfea_path = tmp_path / "isolated.tfea"
    api.save(model, tfea_path)

    file_server = create_workbench_server(
        lambda _s: export_model_file_snapshot(tfea_path),
        host="127.0.0.1",
        port=0,
        available_samples=[],
        default_sample=None,
    )
    t2 = threading.Thread(target=file_server.serve_forever, daemon=True)
    t2.start()
    try:
        host, port = file_server.server_address[:2]
        base = f"http://{host}:{port}"

        with urllib.request.urlopen(f"{base}/api/samples") as resp:
            assert resp.status == 200
            file_samples = json.loads(resp.read().decode("utf-8"))
        assert file_samples["samples"] == []
        assert file_samples["default_sample"] is None

        with urllib.request.urlopen(f"{base}/api/snapshot?sample=wall") as resp:
            assert resp.status == 200
            snap_file = json.loads(resp.read().decode("utf-8"))
        assert snap_file["meta"]["source"]["kind"] == "tfea"
        assert snap_file["meta"]["model_name"] == "Isolated model"
        assert snap_file["study"]["present"] is False
    finally:
        file_server.shutdown()
        file_server.server_close()
        t2.join(timeout=2.0)


def test_ux08_and_ux09_calculated_resistance_and_objectives(tmp_path: Path) -> None:
    snap_wall = export_sample_snapshot("wall")
    obj_wall = snap_wall["study"]["objective"]
    assert isinstance(obj_wall, dict) and str(obj_wall.get("question") or "").strip()
    target_wall = snap_wall["study"]["open_proposals"][0]["targets"][0]
    assert target_wall["current_R_K_W"] == pytest.approx(0.1)
    assert target_wall["proposed_R_K_W"] == pytest.approx(0.05)
    assert isinstance(target_wall["resistance_basis"], str) and target_wall["resistance_basis"]
    assert "analytical or finite-element" in target_wall["resistance_basis"]
    assert "require a finite-element solve" not in target_wall["resistance_basis"].lower()

    snap_asym = export_sample_snapshot("wall_asymmetric")
    obj_asym = snap_asym["study"]["objective"]
    assert isinstance(obj_asym, dict) and str(obj_asym.get("question") or "").strip()
    target_asym = snap_asym["study"]["open_proposals"][0]["targets"][0]
    assert target_asym["current_R_K_W"] == pytest.approx(1.0 / (600.0 * 0.004), abs=1e-5)
    assert target_asym["proposed_R_K_W"] == pytest.approx(1.0 / (1200.0 * 0.004), abs=1e-5)
    assert isinstance(target_asym["resistance_basis"], str) and target_asym["resistance_basis"]
    assert "analytical or finite-element" in target_asym["resistance_basis"]
    assert "require a finite-element solve" not in target_asym["resistance_basis"].lower()

    # Study without set_objective preserves objective=None (never fabricated)
    no_obj_study = tmp_path / "no_objective.tfstudy"
    st = open_study(no_obj_study, create=True, title="No objective study")
    try:
        build_two_slab_wall(st, confirm=True, objective_question=None)
    finally:
        st.close()

    snap_no_obj = export_study_snapshot(no_obj_study)
    assert snap_no_obj["study"]["present"] is True
    assert snap_no_obj["study"]["objective"] is None


def _wb05_confirmed_wall(tmp_path: Path) -> tuple[Any, Any, str, str]:
    st = open_study(tmp_path / "wb05.tfstudy", create=True, title="WB-05 Study")
    try:
        build_two_slab_wall(st, confirm=True)
        model, _rev = st.session.snapshot()
        built = st.session.built(model)
    finally:
        st.close()
    model_json = to_json(model)
    phys = physical_digest(model_json)
    return model, built, model_json, phys


def test_wb05_verdict_statuses_from_real_overall_recommendation(tmp_path: Path) -> None:
    model, built, model_json, phys = _wb05_confirmed_wall(tmp_path)

    def _snap_with_overall(overall: Any, rows: list[dict[str, Any]]) -> dict[str, Any]:
        sd: dict[str, Any] = {
            "title": "WB-05 Study",
            "status": "confirmed",
            "baseline_revision": 2,
            "variants": {},
            "proposals": {},
            "decisions": {},
            "runs": {
                "run-base": {
                    "run_id": "run-base",
                    "label": "Baseline run",
                    "variant": None,
                    "revision": 2,
                    "basis_physical": phys,
                    "state": "complete",
                    "completed": 10.0,
                },
            },
            "verdicts": [
                {
                    "id": "ver-1",
                    "run_id": "run-base",
                    "overall": overall,
                    "rows": rows,
                },
            ],
            "dispositions": [],
            "budgets": {"active": None, "history": []},
            "objective": {"current": None, "history": []},
            "plan": {"steps": []},
        }
        return build_workbench_snapshot(
            model, built, study_data=sd, model_json=model_json, revision=2
        )

    # 1. supported_within_evaluated_domain -> only unqualified successful automated evaluation
    rows_ok = [{"requirement": "T_max", "status": "passed"}]
    ov_ok = checks.overall_recommendation(rows_ok)
    assert ov_ok["status"] == "supported_within_evaluated_domain"
    wf_ok = _snap_with_overall(ov_ok, rows_ok)["study"]["workflow"]
    stages_ok = {s["id"]: s for s in wf_ok["stages"]}
    assert wf_ok["active_stage"] == "evaluate"
    assert wf_ok["tone"] == "teal"
    assert stages_ok["evaluate"]["state"] == "current"
    assert stages_ok["evaluate"]["note"] == "Supported"
    assert "supported" in wf_ok["headline"].lower()
    assert "acceptance" in wf_ok["headline"].lower()

    # 2. criterion_exceeded -> red, exceeded (never "passed")
    rows_fail = [{"requirement": "T_max", "status": "failed"}]
    ov_fail = checks.overall_recommendation(rows_fail)
    assert ov_fail["status"] == "criterion_exceeded"
    wf_fail = _snap_with_overall(ov_fail, rows_fail)["study"]["workflow"]
    stages_fail = {s["id"]: s for s in wf_fail["stages"]}
    assert wf_fail["active_stage"] == "evaluate"
    assert wf_fail["tone"] == "red"
    assert stages_fail["evaluate"]["state"] == "current"
    assert stages_fail["evaluate"]["note"] == "Exceeded"
    assert "exceeded" in wf_fail["headline"].lower()
    assert "passed" not in wf_fail["summary"].lower()

    # 3. insufficient_evidence (empty rows AND failed verification finding) -> amber
    for rows_ins, findings_ins in (
        ([], ()),
        (
            rows_ok,
            ({"category": "conservation", "test": "energy_balance", "status": "failed"},),
        ),
    ):
        ov_ins = checks.overall_recommendation(rows_ins, findings=findings_ins)
        assert ov_ins["status"] == "insufficient_evidence"
        wf_ins = _snap_with_overall(ov_ins, rows_ins)["study"]["workflow"]
        stages_ins = {s["id"]: s for s in wf_ins["stages"]}
        assert wf_ins["active_stage"] == "evaluate"
        assert wf_ins["tone"] == "amber"
        assert stages_ins["evaluate"]["state"] == "current"
        assert stages_ins["evaluate"]["note"] == "Insufficient"
        assert "insufficient" in wf_ins["headline"].lower()
        assert "passed" not in wf_ins["summary"].lower()

    # 4. nominal_only -> amber, margin unresolved (never unqualified pass)
    rows_nom = [{"requirement": "T_max", "status": "margin_unresolved"}]
    ov_nom = checks.overall_recommendation(rows_nom)
    assert ov_nom["status"] == "nominal_only"
    wf_nom = _snap_with_overall(ov_nom, rows_nom)["study"]["workflow"]
    stages_nom = {s["id"]: s for s in wf_nom["stages"]}
    assert wf_nom["active_stage"] == "evaluate"
    assert wf_nom["tone"] == "amber"
    assert stages_nom["evaluate"]["state"] == "current"
    assert stages_nom["evaluate"]["note"] == "Nominal only"
    assert "nominal" in wf_nom["headline"].lower()
    assert "unresolved" in wf_nom["summary"].lower()
    assert "passed" not in wf_nom["summary"].lower()

    # 5. Unknown / missing / non-canonical statuses handled conservatively
    for unknown_ov in ({"status": "unexpected_future_state"}, {"status": "passed"}, {}, None):
        wf_unk = _snap_with_overall(unknown_ov, rows_ok)["study"]["workflow"]
        stages_unk = {s["id"]: s for s in wf_unk["stages"]}
        assert wf_unk["active_stage"] == "evaluate"
        assert wf_unk["tone"] == "amber"
        assert stages_unk["evaluate"]["state"] == "current"
        assert stages_unk["evaluate"]["note"] == "Unverified"
        assert "unrecognized" in wf_unk["headline"].lower()
        assert "not recognized" in wf_unk["summary"].lower()
        assert "unverified" in wf_unk["summary"].lower()
        assert "automated checks passed" not in wf_unk["summary"].lower()


def test_wb05_analyst_dispositions_remain_distinct_from_verdicts(tmp_path: Path) -> None:
    model, built, model_json, phys = _wb05_confirmed_wall(tmp_path)
    rows_ok = [{"requirement": "T_max", "status": "passed"}]
    ov_ok = checks.overall_recommendation(rows_ok)
    rows_fail = [{"requirement": "T_max", "status": "failed"}]
    ov_fail = checks.overall_recommendation(rows_fail)

    def _snap(overall: dict[str, Any], rows: list[dict[str, Any]], decision: str) -> dict[str, Any]:
        sd: dict[str, Any] = {
            "title": "WB-05 Dispositions",
            "status": "confirmed",
            "baseline_revision": 2,
            "variants": {},
            "proposals": {},
            "decisions": {},
            "runs": {
                "run-base": {
                    "run_id": "run-base",
                    "label": "Baseline run",
                    "variant": None,
                    "revision": 2,
                    "basis_physical": phys,
                    "state": "complete",
                    "completed": 10.0,
                },
            },
            "verdicts": [
                {"id": "ver-1", "run_id": "run-base", "overall": overall, "rows": rows},
            ],
            "dispositions": [
                {
                    "id": "disp-1",
                    "verdict_id": "ver-1",
                    "decision": decision,
                    "rationale": "Analyst review note",
                },
            ],
            "budgets": {"active": None, "history": []},
            "objective": {"current": None, "history": []},
            "plan": {"steps": []},
        }
        return build_workbench_snapshot(
            model, built, study_data=sd, model_json=model_json, revision=2
        )

    # accepted + supported_within_evaluated_domain -> complete, teal
    wf_acc = _snap(ov_ok, rows_ok, "accepted")["study"]["workflow"]
    st_acc = {s["id"]: s for s in wf_acc["stages"]}
    assert wf_acc["tone"] == "teal"
    assert st_acc["evaluate"]["state"] == "complete"
    assert st_acc["evaluate"]["note"] == "Accepted"
    assert "supported within evaluated domain" in wf_acc["summary"].lower()

    # accepted + criterion_exceeded -> amber warning preserving automated verdict distinction
    wf_acc_fail = _snap(ov_fail, rows_fail, "accepted")["study"]["workflow"]
    assert wf_acc_fail["tone"] == "amber"
    assert "criterion exceeded" in wf_acc_fail["summary"].lower()

    # accepted_with_deviation -> complete, amber
    wf_dev = _snap(ov_ok, rows_ok, "accepted_with_deviation")["study"]["workflow"]
    st_dev = {s["id"]: s for s in wf_dev["stages"]}
    assert wf_dev["tone"] == "amber"
    assert st_dev["evaluate"]["state"] == "complete"
    assert st_dev["evaluate"]["note"] == "With deviation"

    # rejected -> NOT complete, red, never implies acceptance
    wf_rej = _snap(ov_ok, rows_ok, "rejected")["study"]["workflow"]
    st_rej = {s["id"]: s for s in wf_rej["stages"]}
    assert wf_rej["tone"] == "red"
    assert st_rej["evaluate"]["state"] == "current"
    assert st_rej["evaluate"]["note"] == "Rejected"
    assert "rejected" in wf_rej["headline"].lower()
    assert "accepted" not in wf_rej["headline"].lower()
    assert "supported within evaluated domain" in wf_rej["summary"].lower()

    # needs_more_work -> NOT complete, amber, never implies acceptance
    wf_nmw = _snap(ov_ok, rows_ok, "needs_more_work")["study"]["workflow"]
    st_nmw = {s["id"]: s for s in wf_nmw["stages"]}
    assert wf_nmw["tone"] == "amber"
    assert st_nmw["evaluate"]["state"] == "current"
    assert st_nmw["evaluate"]["note"] == "More work"
    assert "more work" in wf_nmw["headline"].lower()
    assert "accepted" not in wf_nmw["headline"].lower()

    # unknown disposition -> conservative, NOT complete, amber
    wf_unk = _snap(ov_ok, rows_ok, "deferred_unknown")["study"]["workflow"]
    st_unk = {s["id"]: s for s in wf_unk["stages"]}
    assert wf_unk["tone"] == "amber"
    assert st_unk["evaluate"]["state"] == "current"
    assert st_unk["evaluate"]["note"] == "Unverified"


def test_wb05_variant_run_does_not_mark_unsolved_baseline_solved_or_verified(
    tmp_path: Path,
) -> None:
    model, built, model_json, phys = _wb05_confirmed_wall(tmp_path)
    var_json = model_json  # Same physical digest is valid for a cloned variant in this fixture
    var_phys = physical_digest(var_json)
    rows_ok = [{"requirement": "T_max", "status": "passed"}]
    ov_ok = checks.overall_recommendation(rows_ok)

    sd: dict[str, Any] = {
        "title": "WB-05 Variant Isolation",
        "status": "confirmed",
        "baseline_revision": 2,
        "variants": {
            "alt": {
                "name": "alt",
                "revision": 2,
                "physical": var_phys,
            },
        },
        "proposals": {},
        "decisions": {},
        "runs": {
            "run-var": {
                "run_id": "run-var",
                "label": "Variant alt solve",
                "variant": "alt",
                "revision": 2,
                "basis_physical": var_phys,
                "state": "complete",
                "completed": 10.0,
            },
        },
        "verdicts": [
            {"id": "ver-var", "run_id": "run-var", "overall": ov_ok, "rows": rows_ok},
        ],
        "dispositions": [
            {"id": "disp-var", "verdict_id": "ver-var", "decision": "accepted"},
        ],
        "budgets": {"active": None, "history": []},
        "objective": {"current": None, "history": []},
        "plan": {"steps": []},
    }
    snap = build_workbench_snapshot(model, built, study_data=sd, model_json=model_json, revision=2)
    assert any(
        r["run_id"] == "run-var" and r["variant"] == "alt"
        for r in snap["study"]["current_runs"]
    )
    wf = snap["study"]["workflow"]
    stages = {s["id"]: s for s in wf["stages"]}

    assert wf["active_stage"] == "solve"
    assert wf["headline"] == "Confirmed baseline · unsolved"
    assert "variant" in wf["summary"].lower()
    assert "do not verify the baseline" in wf["summary"].lower()
    assert stages["solve"]["state"] == "current"
    assert stages["solve"]["note"] == "Pending"
    assert stages["evaluate"]["state"] == "upcoming"
    assert stages["evaluate"]["note"] == "Pending"

    fem_obj = _obj(snap, name="FEM results", group="Results")
    assert fem_obj["status"] == "unavailable"
    assert fem_obj["subtitle"] == "1 variant"
    assert _field(fem_obj, "Current solved runs")["unavailable"] is True
    assert "unsolved" in _field(fem_obj, "Current solved runs")["reason"].lower()


def test_2a_numeric_metadata_steady_material_note_and_inspect_attention() -> None:
    snap_wall = export_sample_snapshot("wall")
    assert snap_wall["meta"]["schema_version"] == SCHEMA_VERSION
    assert snap_wall["meta"]["source"]["kind"] == "sample"
    assert snap_wall["meta"]["source"]["sample_key"] == "wall"

    hot = _obj(snap_wall, name="HotSlab", group="Parts")
    assert hot["meta"]["width_m"] == pytest.approx(0.01)
    assert hot["meta"]["height_m"] == pytest.approx(0.1)
    assert hot["meta"]["depth_m"] == pytest.approx(0.1)
    assert hot["meta"]["k_W_mK"] == pytest.approx(10.0)

    joint = _obj(snap_wall, name="Joint", group="Interfaces")
    assert joint["meta"]["conductance_W_m2K"] == pytest.approx(1000.0)
    assert joint["meta"]["area_m2"] == pytest.approx(0.01)
    assert joint["meta"]["resistance_K_W"] == pytest.approx(0.1)

    hot_bc = _obj(snap_wall, name="Hot face", group="Loads & conditions")
    assert hot_bc["meta"]["temperature_K"] == pytest.approx(400.0)
    assert hot_bc["meta"]["side"] == "Left"
    assert hot_bc["meta"]["area_m2"] == pytest.approx(0.01)

    mat = _obj(snap_wall, name="Slab k10", group="Materials")
    assert mat["meta"]["steady_unused_rho_cp"] is True
    steady_note = _field(mat, "Steady conduction note")
    assert "unused in steady conduction" in steady_note["value"].lower()

    wall_stages = {s["id"]: s for s in snap_wall["study"]["workflow"]["stages"]}
    assert wall_stages["inspect"]["attention"] is False

    # Asymmetric wall: valid model (0 errors) still flags Inspect attention for uncovered top edge
    snap_asym = export_sample_snapshot("wall_asymmetric")
    assert snap_asym["meta"]["source"]["kind"] == "sample"
    assert snap_asym["meta"]["source"]["sample_key"] == "wall_asymmetric"
    asym_stages = {s["id"]: s for s in snap_asym["study"]["workflow"]["stages"]}
    assert asym_stages["inspect"]["attention"] is True
    assert asym_stages["inspect"]["note"] == "Uncovered edge"
    assert snap_asym["meta"]["counts"]["uncovered_edge_groups"] == 1
    assert snap_asym["meta"]["counts"]["uncovered_exteriors"] == 2

    steel = _obj(snap_asym, name="HotSlab", group="Parts")
    ceramic = _obj(snap_asym, name="ColdSlab", group="Parts")
    assert steel["meta"]["width_m"] == pytest.approx(0.015)
    assert steel["meta"]["k_W_mK"] == pytest.approx(45.0)
    assert ceramic["meta"]["width_m"] == pytest.approx(0.025)
    assert ceramic["meta"]["k_W_mK"] == pytest.approx(2.5)


def test_2a_imported_file_cannot_acquire_sample_source_by_name(tmp_path: Path) -> None:
    study_path = tmp_path / "Two slabs.tfstudy"
    st = open_study(study_path, create=True, title="Reference wall")
    try:
        build_two_slab_wall(st, name="Reference wall", confirm=True)
        model, _rev = st.session.snapshot()
    finally:
        st.close()

    snap_study = export_study_snapshot(study_path)
    assert snap_study["meta"]["source"]["kind"] == "tfstudy"
    assert "sample_key" not in snap_study["meta"]["source"]

    tfea_path = tmp_path / "wall.tfea"
    api.save(model, tfea_path)
    snap_tfea = export_model_file_snapshot(tfea_path)
    assert snap_tfea["meta"]["source"]["kind"] == "tfea"
    assert "sample_key" not in snap_tfea["meta"]["source"]
