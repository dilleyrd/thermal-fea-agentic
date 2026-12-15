"""S02-10: deterministic traceable plots from stored results (A17)."""

from __future__ import annotations

import csv
import subprocess
import sys

import pytest
from spec02_helpers import two_slab_text

from thermalfea import api
from thermalfea.core.errors import ModelError
from thermalfea.study import plots

REQ = {"quantity": "max_temperature"}


@pytest.fixture
def results(study):
    two_slab_text(study)
    assert study.call("propose_analysis_settings", {
        "operation_id": "a", "kind": "transient", "end_time": {"value": 20, "unit": "s"},
        "initial_temperature": {"value": 300, "unit": "K"},
        "source": "supplied"})["status"] == "applied"
    run_id = study.call("run_case", {"operation_id": "r", "label": "t", "wait_s": 120})["run"][
        "run_id"]
    return api.Results(study.record.run_dir(run_id) / "case.tfea.h5")


def test_history_one_point_per_step_and_units(results):
    kelvin = plots.history(results, REQ)
    celsius = plots.history(results, REQ, unit="degC")
    assert results.n_steps > 2
    assert len(kelvin) == len(celsius) == results.n_steps
    times = [p["time"] for p in kelvin]
    assert all(b > a for a, b in zip(times, times[1:], strict=False))
    assert all(p["x"] == p["time"] and p["run_id"] == results.run_id for p in kelvin)
    assert [p["step"] for p in kelvin] == list(range(results.n_steps))
    for k, c in zip(kelvin, celsius, strict=True):
        assert c["y"] == pytest.approx(k["y"] - 273.15, abs=1e-9)


def test_plot_series_files_rows_and_determinism(results, tmp_path):
    pts = plots.history(results, REQ, unit="degC")
    series = [{"label": "max T", "points": pts}]
    kw = {"name": "tmax", "title": "Max T", "x_label": "time [s]", "y_label": "T [degC]"}
    out = plots.plot_series(tmp_path / "a", series, limit=120.0, **kw)
    assert out["n_points"] == len(pts) == len(out["rows"])
    assert (tmp_path / "a" / "tmax.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    with open(out["csv"], newline="", encoding="utf-8") as fh:
        read = list(csv.DictReader(fh))
    assert list(read[0]) == ["series", "x", "y", "run_id", "step", "time"]
    assert len(read) == len(out["rows"])
    for got, row in zip(read, out["rows"], strict=True):
        assert got["series"] == row["series"]
        assert float(got["x"]) == row["x"] and float(got["y"]) == row["y"]
        assert got["run_id"] == row["run_id"] == results.run_id
        assert int(got["step"]) == row["step"]
        assert float(got["time"]) == row["time"]
    again = plots.plot_series(tmp_path / "b", series, limit=120.0, **kw)
    assert (tmp_path / "a" / "tmax.csv").read_text() == (tmp_path / "b" / "tmax.csv").read_text()
    assert (tmp_path / "a" / "tmax.png").read_bytes() == (tmp_path / "b" / "tmax.png").read_bytes()
    assert again["rows"] == out["rows"]


def test_blank_cells_when_absent(tmp_path):
    out = plots.plot_series(
        tmp_path, [{"label": "s", "points": [{"x": 0.0, "y": 1.0, "run_id": "r1"},
                                              {"x": 1.0, "y": 2.0, "run_id": "r1"}]}],
        name="p", title="t", x_label="x", y_label="y")
    with open(out["csv"], newline="", encoding="utf-8") as fh:
        read = list(csv.DictReader(fh))
    assert read[0]["step"] == "" and read[0]["time"] == "" and read[0]["run_id"] == "r1"


def test_invalid_series_raise_model_error(tmp_path):
    kw = {"name": "p", "title": "t", "x_label": "x", "y_label": "y"}
    with pytest.raises(ModelError):
        plots.plot_series(tmp_path, [], **kw)
    with pytest.raises(ModelError):
        plots.plot_series(tmp_path, [{"label": "s", "points": []}], **kw)
    with pytest.raises(ModelError, match="run-77"):
        bad = {"x": 0.0, "y": float("nan"), "run_id": "run-77"}
        plots.plot_series(tmp_path, [{"label": "s", "points": [bad]}], **kw)


def test_module_does_not_import_pyplot():
    code = ("import sys, thermalfea.study.plots; "
            "sys.exit(1 if 'matplotlib.pyplot' in sys.modules else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_plot_quantity_tool_replots_in_other_units_without_solving(study):
    from spec02_helpers import two_slab_text

    from thermalfea.study import authority

    two_slab_text(study)
    study.call("propose_analysis_settings", {
        "operation_id": "a", "kind": "transient", "end_time": {"value": 20, "unit": "s"},
        "initial_temperature": {"value": 300, "unit": "K"}, "source": "supplied"})
    rid = study.call("run_case", {"operation_id": "r", "label": "t", "wait_s": 120})["run"][
        "run_id"]
    used = authority.budget_state(study.record)["used"]["solve_attempts"]
    q = {"quantity": "contact_heat", "source": "Joint", "side": "HotSlab"}
    a = study.call("plot_quantity", {"run_ids": [rid], "quantity": q, "x": "time",
                                     "unit": "W"})
    b = study.call("plot_quantity", {"run_ids": [rid], "quantity": q, "x": "time",
                                     "unit": "kW"})
    assert a["solves"] == b["solves"] == 0
    assert authority.budget_state(study.record)["used"]["solve_attempts"] == used
    ya = [r["y"] for r in a["plot"]["rows"]]
    yb = [r["y"] for r in b["plot"]["rows"]]
    assert yb == pytest.approx([v / 1000.0 for v in ya], rel=1e-12)
    assert all(r["run_id"] == rid for r in a["plot"]["rows"])
    bad = study.call("plot_quantity", {"run_ids": [rid], "x": "time", "unit": "K",
                                       "quantity": {"quantity": "contact_heat",
                                                    "source": "Joint"}})
    assert bad["status"] == "error" and "not a power unit" in bad["message"]
