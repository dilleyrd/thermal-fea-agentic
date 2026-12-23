"""Named plots of the Workbench to result items of a model file and back."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from thermalfea.model.result_items import ContourItem, HistoryItem, PathItem, VectorItem
from thermalfea.study.native_plots import (
    DEFAULTS,
    FIELDS,
    items_from_plots,
    plots_from_items,
)

ITEMS = [
    ContourItem("plain"),
    ContourItem("manual", field="qmag", time=40.0, range_mode="manual", vmin=1234.5,
                vmax=1.0 / 3.0 * 1e5, banded=False, levels=256, show_mesh=True, markers=False,
                visible=False),
    ContourItem("all", field="gradx", range_mode="auto_all"),
    VectorItem("arrows", time=20.0, density=7, show_mesh=True, visible=False),
    HistoryItem("nodes", points=[(0.05, 0.0), (0.0, 0.0025)]),
    HistoryItem("flux at a point", points=[(0.01, 0.002)], field="qx", visible=False),
    PathItem("two", points=[(0.0, 0.02), (0.1, 0.02)], samples=57, snap=True, reverse=True,
             axis="x", field="qy", times=[20.0, 120.0]),
    PathItem("poly", kind="points", points=[(0, 0), (0.1, 0), (0.1, 0.04)], visible=False),
    PathItem("edge", kind="boundaries", selection="bottom", axis="y"),
]


def test_every_item_type_makes_a_round_trip_without_loss():
    plots = plots_from_items(ITEMS)
    assert [p["kind"] for p in plots] == ["contour"] * 4 + ["histories"] * 2 + ["paths"] * 3
    items, losses = items_from_plots(json.loads(json.dumps(plots)))
    assert items == ITEMS
    assert losses == []


def test_a_plot_holds_exactly_the_saved_settings():
    for plot in plots_from_items(ITEMS):
        settings = plot["settings"]
        assert settings.keys() == DEFAULTS.keys()
        for key, value in DEFAULTS.items():
            if isinstance(value, dict):
                assert settings[key].keys() == value.keys()


def _plot(kind="contour", **settings):
    return {"name": "p", "kind": kind, "settings": settings}


def test_workbench_units_become_si():
    (path,), _ = items_from_plots([_plot(
        "paths", lenUnit="mm", timeUnit="min", path={"points": "0, 20\n100, 20", "times": "1, 2"})])
    assert path.points == [(0.0, 0.02), (0.1, 0.02)]
    assert path.times == [60.0, 120.0]
    (history,), losses = items_from_plots([_plot(
        "histories", lenUnit="in", history={"type": "point", "x": "1", "y": "2",
                                            "quantity": "flux_y"})])
    assert history.points == [(0.0254, 0.0508)] and history.field == "qy"
    assert any("nearest node" in text for text in losses)


def test_the_shown_time_is_kept_and_a_step_without_time_is_reported():
    (item,), losses = items_from_plots([_plot(step=2, time_s=40.0)])
    assert item.time == 40.0 and losses == []
    (item,), losses = items_from_plots([_plot(step=2)])
    assert item.time is None and "step 2" in losses[0]
    (path,), _ = items_from_plots([_plot("paths", step=2, time_s=40.0)])
    assert path.times == [40.0]


def test_a_contour_with_arrows_becomes_two_items():
    items, losses = items_from_plots([_plot(contour={"vectors": True, "density": 9, "scale": 2})])
    assert [type(i) for i in items] == [ContourItem, VectorItem]
    assert items[1].name == "p arrows" and items[1].density == 9
    assert any("arrow scale" in t for t in losses) and any("arrow item" in t for t in losses)


@pytest.mark.parametrize(("settings", "word"), [
    ({"run_ids": ["run-1"]}, "run it was made from"),
    ({"run_ids": ["run-1", "run-2"]}, "second run"),
    ({"probe": {"kept": [{"name": "P1"}]}}, "P1"),
    ({"contour": {"colormap": "gray"}}, "colormap"),
    ({"contour": {"hidden": ["part:1"]}}, "hidden parts"),
    ({"contour": {"symbols": True}}, "condition symbols"),
    ({"contour": {"smooth": False}}, "smooth interpolation"),
    ({"contour": {"quantity": "flux_x", "averaging": "element"}}, "per-element"),
    ({"contour": {"range": "manual", "min": "12"}}, "typed minimum 12"),
    ({"contour": {"quantity": "entropy"}}, "entropy"),
    ({"contour": {"later": 1}}, "contour.later"),
    ({"extra": 1}, "'extra'"),
])
def test_every_contour_setting_that_cannot_be_held_is_named(settings, word):
    items, losses = items_from_plots([_plot(**settings)])
    assert len(items) == 1
    assert any(word in text for text in losses), losses


@pytest.mark.parametrize(("kind", "settings", "word"), [
    ("paths", {"path": {"side": "part:2"}}, "side"),
    ("paths", {"path": {"points": "a, b"}}, "typed points"),
    ("paths", {"path": {"times": "1, x"}}, "not a number"),
    ("paths", {"contour": {"levels": 3}}, "behind it"),
    ("histories", {"history": {"csvFlows": ["hot"]}}, "CSV"),
    ("histories", {"visible": False}, "hidden state"),
])
def test_path_and_history_losses_are_named(kind, settings, word):
    _, losses = items_from_plots([_plot(kind, **settings)])
    assert any(word in text for text in losses), losses


@pytest.mark.parametrize("plot", [
    _plot("probes"), _plot("mesh"), _plot("compare"),
    _plot("histories", history={"type": "heat_flow"}),
    _plot("histories", history={"type": "node", "nodes": "1, 2"}),
    _plot(contour={"levels": "many"}),
])
def test_a_plot_without_an_item_is_reported(plot):
    items, losses = items_from_plots([plot])
    assert items == [] and losses


def test_names_are_made_unique():
    items, losses = items_from_plots([_plot(), _plot("paths")])
    assert [i.name for i in items] == ["p", "p (2)"]
    assert any("p (2)" in text for text in losses)


def test_the_defaults_are_those_of_the_page():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    module = (Path(__file__).parents[2] / "web" / "workbench" / "wb_eval.js").as_uri()
    code = (f"import({module!r}).then(m => process.stdout.write(JSON.stringify("
            "[m.defaultState({length: 'm', time: 's'}), m.NATIVE])))")
    out = subprocess.run([node, "-e", code], capture_output=True, text=True, check=True).stdout
    state, native = json.loads(out)
    assert native == FIELDS
    for key in ("contour", "probe", "path", "history", "flow", "mesh", "compare"):
        assert DEFAULTS[key] == state[key], key
