"""Uploads, examples, compatibility files and portable studies."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import h5py
import pytest

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.model.geometry_ops import ImportFile
from thermalfea.model.serialize import to_json
from thermalfea.study import native_files as nf
from thermalfea.study.record import StudyRecord

ORIGINAL = Path(__file__).resolve().parents[3] / "thermal-fea" / "src"


def _example_bytes(ident: str = "V-01") -> bytes:
    row = next(r for r in nf.examples() if r["id"] == ident)
    return (nf._EXAMPLES / row["file"]).read_bytes()


def _write_geometry(path: Path) -> None:
    """A 20 x 10 (file units) rectangle written by gmsh or ezdxf."""
    if path.suffix == ".dxf":
        ezdxf = pytest.importorskip("ezdxf")
        doc = ezdxf.new()
        doc.header["$INSUNITS"] = 4
        doc.modelspace().add_lwpolyline([(0, 0), (20, 0), (20, 10), (0, 10)], close=True)
        doc.modelspace().add_text("note")
        doc.saveas(path)
        return
    session = nf.GmshSession.get()
    with session.fresh_model(session.next_model_name("write")) as gm:
        gm.model.occ.addRectangle(0, 0, 0, 20, 10)
        gm.model.occ.synchronize()
        gm.write(str(path))


def test_every_example_loads():
    rows = nf.examples()
    wanted = [f"V-{i:02d}" for i in [*range(1, 22), 27, 28, 29, 32, 35]]
    assert [r["id"] for r in rows] == wanted
    for row in rows:
        assert set(row) == {"id", "title", "description", "file"}
        assert nf.load_example(row["id"]).geometry
    with pytest.raises(ModelError):
        nf.load_example("V-99")


@pytest.mark.parametrize("suffix", [".step", ".brep", ".dxf"])
def test_geometry_round_trip(tmp_path, suffix):
    source = tmp_path / f"part{suffix}"
    _write_geometry(source)
    record = nf.inspect_upload(source.name, source.read_bytes(), tmp_path / "assets")
    assert record["kind"] == "geometry"
    assert record["summary"]["counts"] == {"surfaces": 1, "curves": 4, "points": 4}
    stored = nf.asset_path(tmp_path / "assets", record["asset_id"])
    preview = nf.geometry_preview(stored, suffix[1:], 0.001)
    assert preview["ok"] and preview["plane_ok"]
    assert preview["bbox_m"] == pytest.approx([0, 0, 0.02, 0.01], abs=2e-6)
    if suffix == ".dxf":
        assert preview["declared_unit"] == "mm"
        assert any("TEXT" in w for w in preview["warnings"])


def test_preview_extent_follows_a_spline_not_its_control_points(tmp_path):
    path = tmp_path / "arch.step"
    session = nf.GmshSession.get()
    with session.fresh_model(session.next_model_name("write")) as gm:
        occ = gm.model.occ
        a, b, c = (occ.addPoint(x, y, 0) for x, y in ((0, 0), (10, 8), (20, 0)))
        loop = occ.addCurveLoop([occ.addSpline([a, b, c]), occ.addLine(c, a)])
        occ.addPlaneSurface([loop])
        occ.synchronize()
        gm.write(str(path))
    # the curve passes through (10, 8), its highest point by symmetry
    assert nf.geometry_preview(path, "step", 0.001)["bbox_m"] == pytest.approx(
        [0, 0, 0.02, 0.008], abs=1e-7)


def test_upload_refusals(tmp_path):
    for name, data in [
        ("a.exe", b"MZ"),
        ("a.tfea", b"not json"),
        ("a.tfea", b"{}"),
        ("a.step", b"hello"),
        ("a.tfea.h5", b"\x89HDF\r\n\x1a\nbroken"),
        ("a.zip", b"PK\x03\x04broken"),
    ]:
        with pytest.raises(ModelError):
            nf.inspect_upload(name, data, tmp_path)
    assert not list(tmp_path.iterdir())
    with pytest.raises(ModelError):
        nf.asset_path(tmp_path, "../secret")


def test_h5_with_external_link_is_refused(tmp_path):
    path = tmp_path / "x.h5"
    with h5py.File(path, "w") as f:
        f["elsewhere"] = h5py.ExternalLink("C:/other.h5", "/data")
    with pytest.raises(ModelError, match="links"):
        nf.inspect_upload("x.tfea.h5", path.read_bytes(), tmp_path / "assets")


def test_read_model_never_follows_paths_and_relinks(tmp_path):
    model = nf.load_example("V-01")
    secret = tmp_path / "part.step"
    _write_geometry(secret)
    model.geometry = [ImportFile("imp", str(secret), "step", 0.001)]
    data = json.dumps(to_json(model)).encode()
    read, source = nf.read_model(data, "C:\\x\\m.tfea")
    assert source["name"] == "m.tfea" and source["schema_version"] == 2
    assert read.geometry[0].path == "unresolved:part.step"
    assert nf.dependencies(read)[0]["resolved"] is False
    linked = nf.relink(read, "imp", secret)
    assert nf.dependencies(linked)[0]["resolved"] is True
    assert read.geometry[0].path.startswith("unresolved:")
    with pytest.raises(ModelError):
        nf.relink(read, "nope", secret)
    downloaded, notes = nf.compatible_model_bytes(linked)
    assert str(tmp_path.name).encode() not in downloaded
    assert any("part.step" in n for n in notes)


def test_schema1_copy_and_refusals():
    model = nf.load_example("V-35")
    data, dropped = nf.schema1_model_bytes(model)
    out = json.loads(data)
    assert out["schema_version"] == 1 and "parts" not in out
    assert "uid" not in out["regions"][0] and "legacy" not in out["contacts"][0]
    assert "internal object identities" in dropped
    again, _source = nf.read_model(data)
    assert again.bcs == model.bcs
    _bytes, notes = nf.compatible_model_bytes(model)
    assert "schema version 2" in notes[0]
    model.attributes = [{"name": "a"}]
    with pytest.raises(ModelError, match="attributes"):
        nf.schema1_model_bytes(model)
    model.attributes = []
    model.mesh_settings.part_sizes = {"body": 0.001}
    if "part_sizes" in to_json(model)["mesh_settings"]:
        with pytest.raises(ModelError, match="part_sizes"):
            nf.schema1_model_bytes(model)


@pytest.mark.skipif(not ORIGINAL.is_dir(), reason="original application not present")
def test_original_reader_opens_schema1_copies(tmp_path):
    for row in nf.examples():
        data, _dropped = nf.schema1_model_bytes(nf.load_example(row["id"]))
        (tmp_path / row["file"]).write_bytes(data)
    script = (
        "import sys, pathlib, thermalfea, thermalfea.api as api\n"
        "assert pathlib.Path(thermalfea.__file__).is_relative_to(sys.argv[1])\n"
        "[api.load(p) for p in pathlib.Path(sys.argv[2]).glob('*.tfea')]\n"
    )
    done = subprocess.run(
        [sys.executable, "-B", "-c", script, str(ORIGINAL), str(tmp_path)],
        env={**os.environ, "PYTHONPATH": str(ORIGINAL), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


def _study(tmp_path: Path) -> Path:
    record = StudyRecord.create(tmp_path / "s", "My study")
    model = nf.load_example("V-01")
    step = record.root / "assets" / "part.step"
    step.parent.mkdir()
    _write_geometry(step)
    imported = nf.load_example("V-01")
    imported.geometry = [ImportFile("imp", str(step), "step", 0.001)]
    run = record.run_dir("run-1")
    run.mkdir()
    api.save(model, run / "case.tfea")
    built = api.build(model)
    api.solve(model, api.mesh(model, built), built=built, path=run / "results.tfea.h5")
    (run / "job.json").write_text(json.dumps({"p": str(tmp_path)}), "utf-8")
    (record.root / "writer.lock").write_text("x", "utf-8")
    with record.update() as data:
        data["envelopes"] = [{"envelope_id": "e", "solves": 5}]
        data["runs"]["run-1"] = {"run_id": "run-1", "results": "results.tfea.h5",
                                 "note": f"at {run / 'case.tfea'}", "lease_token": "abc"}
    record.put_model(to_json(imported))
    return record.root


def test_portable_round_trip(tmp_path):
    study = _study(tmp_path)
    out = tmp_path / "study.zip"
    manifest = nf.export_portable(study, out, include_results=True)
    names = set(zipfile.ZipFile(out).namelist())
    assert "writer.lock" not in names and "runs/run-1/job.json" not in names
    assert "runs/run-1/results.tfea.h5" in names
    assert any(n.startswith("assets/") for n in names) and not manifest["missing_assets"]
    needle = tmp_path.name.encode()
    with zipfile.ZipFile(out) as archive:
        for name in names:
            assert needle not in archive.read(name), name
        text = archive.read("study.json").decode()
    assert "lease_token" not in text and '"envelopes": []' in text
    assert nf.inspect_upload("study.zip", out.read_bytes(), tmp_path / "up")["kind"] == "study"
    result = nf.import_portable(out.read_bytes(), tmp_path / "in.tfstudy")
    record = StudyRecord.open(result["path"])
    assert record.data["envelopes"] == []
    models = [record.get_model(p.stem) for p in (record.root / "models").glob("*.tfea")]
    assert Path(models[0]["geometry"][0]["path"]).is_file()
    assert api.Results(record.run_dir("run-1") / "results.tfea.h5").n_steps == 1
    with pytest.raises(ModelError, match="already exists"):
        nf.import_portable(out.read_bytes(), tmp_path / "in.tfstudy")
    lean = nf.export_portable(study, tmp_path / "lean.zip", include_results=False)
    assert not any(n.endswith(".h5") for n in lean["entries"])


def _zip(entries: list[tuple[str, bytes]], *, manifest=None, link: str | None = None) -> bytes:
    import hashlib

    study = b'{"schema": "thermalfea-study/1"}'
    entries = [("study.json", study), *entries]
    if manifest is None:
        manifest = {"schema": nf.PORTABLE_SCHEMA,
                    "entries": {n: hashlib.sha256(d).hexdigest() for n, d in entries}}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            if name == link:
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, data)
        archive.writestr("manifest.json", json.dumps(manifest))
    return buffer.getvalue()


@pytest.mark.parametrize(
    "data",
    [
        _zip([("../evil.txt", b"x")]),
        _zip([("/etc/passwd", b"x")]),
        _zip([("assets/../../evil", b"x")]),
        _zip([("C:/evil", b"x")]),
        _zip([("assets\\evil", b"x")]),
        _zip([("assets/nul.txt", b"x")]),
        _zip([("assets/a", b"x"), ("assets/A", b"y")]),
        _zip([("assets/a", b"x")], link="assets/a"),
        _zip([("assets/bomb", bytes(20 * nf.MIB))]),
        _zip([("assets/a", b"x")], manifest={"schema": nf.PORTABLE_SCHEMA, "entries": {}}),
        _zip([], manifest={"schema": nf.PORTABLE_SCHEMA, "entries": {"study.json": "0" * 64}}),
    ],
)
def test_malicious_archives_are_refused(tmp_path, data):
    with pytest.raises(ModelError):
        nf.import_portable(data, tmp_path / "in")
    assert not list(tmp_path.iterdir())


def test_unsafe_run_names_are_refused(tmp_path):
    import hashlib

    study = json.dumps(
        {"schema": "thermalfea-study/1", "runs": {"r": {"results": "../../x.h5"}}}
    ).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("study.json", study)
        archive.writestr("manifest.json", json.dumps({
            "schema": nf.PORTABLE_SCHEMA,
            "entries": {"study.json": hashlib.sha256(study).hexdigest()},
        }))
    with pytest.raises(ModelError, match="unsafe"):
        nf.import_portable(buffer.getvalue(), tmp_path / "in")
    assert not list(tmp_path.iterdir())
