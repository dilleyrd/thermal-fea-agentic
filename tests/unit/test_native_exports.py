"""Files written from a run."""

from __future__ import annotations

import csv
import json
import shutil
import zipfile

import meshio
import numpy as np
import pytest
from PIL import Image

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.core.units import UnitSettings
from thermalfea.study import native_exports as ne
from thermalfea.study.native_files import load_example

EVIL = "<script>alert(1)</script>"


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    model = load_example("V-16")  # transient
    model.name = EVIL
    built = api.build(model)
    path = tmp_path_factory.mktemp("run") / "r.tfea.h5"
    return api.solve(model, api.mesh(model, built), built=built, path=path)


def _check(record, media):
    assert set(record) == {"path", "name", "media_type", "bytes", "sha256", "trace"}
    assert record["media_type"] == media and record["bytes"] > 0
    assert record["trace"]["app_version"]


def test_nodal_csv_matches_stored_values(results, tmp_path):
    record = ne.nodal_csv(results, tmp_path, steps=[-1], run_id="run-1")
    _check(record, "text/csv")
    with open(record["path"], newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert np.array_equal([float(r["T"]) for r in rows], results.temperature(-1))
    assert record["trace"]["run_id"] == "run-1"
    assert record["trace"]["model_hash"] == results.meta["model_hash"]
    assert record["trace"]["time_s"] == results.times[-1]
    sidecar = ne.write_trace_sidecar(record)
    assert json.loads(sidecar.read_text())["sha256"] == record["sha256"]


def test_vtu_reads_back(results, tmp_path):
    single = ne.vtu(results, tmp_path, steps=[0])
    mesh = meshio.read(single["path"])
    assert np.allclose(mesh.point_data["T"], results.temperature(0))
    several = ne.vtu(results, tmp_path, steps=[0, -1])
    names = zipfile.ZipFile(several["path"]).namelist()
    assert len(names) == 3 and "results.pvd" in names


@pytest.mark.parametrize(("fmt", "media"), [("png", "image/png"), ("svg", "image/svg+xml")])
def test_contour_image(results, tmp_path, fmt, media):
    record = ne.contour_image(
        results, tmp_path, fmt=fmt, step=-1, vmin=280.0, vmax=400.0, levels=5, extrema=False,
        size_in=(4, 3), dpi=100, mesh_overlay=True, units=UnitSettings(temperature="degC"),
    )
    _check(record, media)
    assert record["trace"]["units"]["T"] == "°C"
    assert results._display_units is None
    if fmt == "png":
        assert Image.open(record["path"]).size == (400, 300)


def test_bad_options(results, tmp_path):
    for options in ({"quantity": "zz"}, {"cmap": "jet"}, {"levels": 0}, {"dpi": 5000},
                    {"vmin": 2.0, "vmax": 1.0}, {"step": 10**6}, {"size_in": (100, 1)}):
        with pytest.raises(ModelError):
            ne.contour_image(results, tmp_path, **options)


def test_charts(tmp_path):
    shared = [{"label": "=a$", "x": [0, 1], "y": [2.5, 3], "x_unit": "s", "y_unit": "K"},
              {"label": "b", "x": [0, 1], "y": [1, 1 / 3], "x_unit": "s", "y_unit": "K"}]
    _check(ne.chart_image(tmp_path, shared, title="T vs t", fmt="svg"), "image/svg+xml")
    record = ne.chart_csv(tmp_path, shared)
    rows = list(csv.reader(open(record["path"], newline="", encoding="utf-8")))
    assert rows[0] == ["x [s]", "'=a$ [K]", "b [K]"] and float(rows[2][2]) == 1 / 3
    mixed = [shared[0], {"label": "c", "x": [5], "y": [6]}]
    record = ne.chart_csv(tmp_path, mixed)
    rows = list(csv.reader(open(record["path"], newline="", encoding="utf-8")))
    assert rows[-1] == ["c", "5", "6", "", ""]
    with pytest.raises(ModelError):
        ne.chart_csv(tmp_path, [{"label": "d", "x": [1], "y": []}])


def test_report_escapes_user_text(results, tmp_path):
    record = ne.report_html(results, tmp_path)
    _check(record, "text/html")
    text = open(record["path"], encoding="utf-8").read()
    assert EVIL not in text and "&lt;script&gt;" in text


def test_gif_frames(results, tmp_path):
    record = ne.animation(results, tmp_path, steps=[0, 1, -1], fps=4, dpi=60, size_in=(4, 3))
    _check(record, "image/gif")
    with Image.open(record["path"]) as image:
        assert image.size == (240, 180) and image.n_frames == 3


def test_mp4(results, tmp_path):
    status = ne.ffmpeg_status()
    if not status["available"]:
        with pytest.raises(ModelError, match="ffmpeg"):
            ne.animation(results, tmp_path, fmt="mp4")
        return
    record = ne.animation(results, tmp_path, fmt="mp4", steps=[0, -1], dpi=60)
    _check(record, "video/mp4")


def test_missing_ffmpeg_is_explained(results, tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert ne.ffmpeg_status()["available"] is False
    with pytest.raises(ModelError, match="GIF"):
        ne.animation(results, tmp_path, fmt="mp4")
