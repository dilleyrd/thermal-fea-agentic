"""Deterministic tests for ThermalFEA Workbench Increment 1 snapshot export and HTTP server."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.core.functions import Constant, Expression
from thermalfea.model.selections import Fingerprint, Selection
from thermalfea.study import cli, open_study, workbench
from thermalfea.study.samples import build_sample, build_two_slab_wall
from thermalfea.study.workbench import (
    SCHEMA_VERSION,
    build_workbench_snapshot,
    create_workbench_server,
    export_model_file_snapshot,
    export_sample_snapshot,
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
    assert _field(joint, "Interface resistance 1/(hA)")["value"] == pytest.approx(0.1)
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
    for label in ("Solved runs", "Field visualization"):
        fld = _field(results_obj, label)
        assert fld["unavailable"] is True
        assert fld["reason"]


def test_asymmetric_wall_variation_and_explicit_vs_uncovered_distinction() -> None:
    snap = export_sample_snapshot("wall_asymmetric")

    assert snap["meta"]["depth_m"] == pytest.approx(0.05)
    assert snap["meta"]["counts"]["uncovered_exteriors"] == 2

    hot_slab = _obj(snap, name="HotSlab", group="Parts")
    cold_slab = _obj(snap, name="ColdSlab", group="Parts")
    assert _field(hot_slab, "Dimensions (x × y)")["value"] == "15 × 80 mm"
    assert _field(hot_slab, "Material")["value"] == "Carbon steel (45 W/(m·K))"
    assert _field(cold_slab, "Dimensions (x × y)")["value"] == "25 × 80 mm"
    assert _field(cold_slab, "Material")["value"] == "Ceramic tile (2.5 W/(m·K))"

    joint = _obj(snap, name="Joint", group="Interfaces")
    assert _field(joint, "Physical area")["value"] == pytest.approx(0.004)
    assert _field(joint, "Conductance h")["value"] == pytest.approx(600.0)
    assert _field(joint, "Interface resistance 1/(hA)")["value"] == pytest.approx(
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
        assert _field(joint2, "Interface resistance 1/(hA)")["value"] == pytest.approx(0.04)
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
