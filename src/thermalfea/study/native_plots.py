"""Named plots of the browser Workbench and the result items of a model file.

The Workbench keeps a named plot as ``{"name", "kind", "settings"}``, where ``settings`` is
what ``web/workbench/wb_eval.js`` saves. A model file keeps
:mod:`thermalfea.model.result_items`. :func:`plots_from_items` and :func:`items_from_plots`
convert between the two. Item values are SI (lengths in m, times in s, limits in K, W/m^2 or
K/m); a plot made from an item uses those units as well.

A contour plot whose ``contour.fill`` is false draws heat-flux arrows alone and is a
:class:`~thermalfea.model.result_items.VectorItem`. ``time_s`` is the time of the shown step
(``None``: the last one). ``history.points`` are the positions [m] of the chosen nodes.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping
from typing import Any

from ..model.result_items import ContourItem, HistoryItem, PathItem, ResultItem, VectorItem

#: Workbench quantity id -> field key of the result items (``NATIVE`` in wb_eval.js).
FIELDS = {
    "temperature": "T", "flux_magnitude": "qmag", "flux_x": "qx", "flux_y": "qy",
    "gradient_magnitude": "gradmag", "gradient_x": "gradx", "gradient_y": "grady",
}
_QUANTITY = {v: k for k, v in FIELDS.items()}
_LENGTH = {"m": 1.0, "mm": 0.001, "in": 0.0254}
_TIME = {"s": 1.0, "min": 60.0, "h": 3600.0}
_RANGE = {"step": "auto_step", "all": "auto_all", "manual": "manual"}

#: The settings of an untouched plot (``defaultState`` in wb_eval.js).
DEFAULTS: dict[str, Any] = {
    "run_ids": [], "view": 0, "visible": True, "step": None, "time_s": None, "stepB": "",
    "lenUnit": "m", "timeUnit": "s",
    "contour": {
        "quantity": "temperature", "averaging": "nodal", "range": "step", "min": "", "max": "",
        "minSI": None, "maxSI": None, "rangeUnit": "", "density": 30, "levels": 12,
        "banded": True, "smooth": True, "extrema": True, "mesh": False, "colormap": "viridis",
        "hidden": [], "vectors": False, "fill": True, "scale": 1, "symbols": False,
        "common": True,
    },
    "probe": {"x": "", "y": "", "node": "", "name": "", "kept": []},
    "path": {
        "kind": "two_points", "points": "", "selection": "", "side": "", "samples": 100,
        "snap": False, "reverse": False, "axis": "distance", "quantity": "temperature",
        "times": "", "drawn": False,
    },
    "history": {
        "type": "node", "nodes": "", "points": [], "markers": True, "csvFlows": [], "x": "",
        "y": "", "quantity": "temperature", "selection": "", "stat": "mean", "names": [],
        "columns": [], "stream": "", "drawn": False,
    },
    "flow": {"stream": ""},
    "mesh": {"measure": "min_angle_deg", "count": 1},
    "compare": {"loads": []},
}

#: Contour settings that no item holds, in the words of the Contour tab.
_UNHELD = {
    "colormap": "the colormap", "hidden": "the hidden parts", "symbols": "the condition symbols",
    "smooth": "smooth interpolation off", "scale": "the arrow scale",
}


# ------------------------------------------------------------------------------ to plots


def _plot(name: str, kind: str, visible: bool) -> dict[str, Any]:
    settings = copy.deepcopy(DEFAULTS)
    settings["visible"] = visible
    return {"name": name, "kind": kind, "settings": settings}


def _number(value: float) -> str:
    """Shortest text that reads back as the same float."""
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


def plots_from_items(items: Iterable[ResultItem]) -> list[dict[str, Any]]:
    """Named plots showing the result items of a model.

    Parameters
    ----------
    items : iterable of ResultItem
        ``Model.result_items``; lengths [m], times [s], color limits in SI.

    Returns
    -------
    list of dict
        ``{"name", "kind", "settings"}``. The plots name no run.
    """
    plots = []
    for item in items:
        if isinstance(item, ContourItem):
            plot = _plot(item.name, "contour", item.visible)
            quantity = _QUANTITY.get(item.field, "temperature")
            unit = ("K" if quantity == "temperature"
                    else "W/m^2" if quantity.startswith("flux") else "K/m")
            plot["settings"]["time_s"] = item.time
            contour = plot["settings"]["contour"]
            contour.update(
                quantity=quantity, range={v: k for k, v in _RANGE.items()}[item.range_mode],
                banded=item.banded, levels=item.levels, mesh=item.show_mesh,
                extrema=item.markers,
            )
            for key, value in (("min", item.vmin), ("max", item.vmax)):
                if value is not None:
                    contour.update({key: _number(value), f"{key}SI": value, "rangeUnit": unit})
        elif isinstance(item, VectorItem):
            plot = _plot(item.name, "contour", item.visible)
            plot["settings"]["time_s"] = item.time
            plot["settings"]["contour"].update(
                vectors=True, fill=False, extrema=False, density=item.density,
                mesh=item.show_mesh,
            )
        elif isinstance(item, HistoryItem):
            plot = _plot(item.name, "histories", True)
            history = plot["settings"]["history"]
            history.update(
                type="node" if item.field == "T" else "point",
                quantity=_QUANTITY.get(item.field, "temperature"),
                points=[[float(x), float(y)] for x, y in item.points],
                markers=item.visible, drawn=bool(item.points),
            )
        elif isinstance(item, PathItem):
            plot = _plot(item.name, "paths", item.visible)
            plot["settings"]["path"].update(
                kind=item.kind,
                points="\n".join(f"{_number(x)}, {_number(y)}" for x, y in item.points),
                selection=item.selection, samples=item.samples, snap=item.snap,
                reverse=item.reverse, axis=item.axis,
                quantity=_QUANTITY.get(item.field, "temperature"),
                times=", ".join(_number(t) for t in item.times or []),
                drawn=bool(item.selection if item.kind == "boundaries" else len(item.points) > 1),
            )
        else:
            continue
        plots.append(plot)
    return plots


# ------------------------------------------------------------------------------ to items


def _merged(settings: Mapping[str, Any]) -> dict[str, Any]:
    """The saved settings over the defaults (older plots lack newer keys)."""
    out = copy.deepcopy(DEFAULTS)
    for key, value in settings.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key].update(value)
        else:
            out[key] = value
    return out


def _finite(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _xy(lines: Iterable[Any], factor: float) -> list[tuple[float, float]] | None:
    """Pairs in meters from ``"x, y"`` texts or ``[x, y]`` pairs; None if any is not one."""
    out = []
    for line in lines:
        parts = line.replace(",", " ").split() if isinstance(line, str) else line
        values = [_finite(v) for v in parts]
        if len(values) != 2 or None in values:
            return None
        out.append((values[0] * factor, values[1] * factor))
    return out


def _general_losses(s: Mapping[str, Any]) -> list[str]:
    lost = []
    runs = s["run_ids"]
    if runs:
        lost.append("the run it was made from")
    if len(runs) > 1:
        lost.append("the comparison with a second run")
    if s["probe"]["kept"]:
        names = ", ".join(str(p.get("name", "?")) for p in s["probe"]["kept"])
        lost.append(f"the named probes ({names})")
    unknown = [k for k in s if k not in DEFAULTS]
    for group, known in DEFAULTS.items():
        if isinstance(known, dict) and isinstance(s[group], Mapping):
            unknown += [f"{group}.{k}" for k in s[group] if k not in known]
    lost += [f"the unknown setting '{k}'" for k in unknown]
    return lost


def _time(s: Mapping[str, Any], lost: list[str]) -> float | None:
    time = _finite(s["time_s"])
    if time is None and s["step"] is not None:
        lost.append(f"the shown step {s['step']} (no time was saved; the last step is used)")
    return time


def _contour_items(name: str, s: Mapping[str, Any], lost: list[str]) -> list[ResultItem]:
    c, base = s["contour"], DEFAULTS["contour"]
    visible, time = bool(s["visible"]), _time(s, lost)
    arrows = bool(c["vectors"])
    fill = bool(c["fill"]) or not arrows
    lost += [text for key, text in _UNHELD.items()
             if c[key] != base[key] and (key != "scale" or arrows)]
    items: list[ResultItem] = []
    if fill:
        quantity = c["quantity"] if c["quantity"] in FIELDS else "temperature"
        if quantity != c["quantity"]:
            lost.append(f"the quantity '{c['quantity']}' (temperature is used)")
        if quantity != "temperature" and c["averaging"] != "nodal":
            lost.append("per-element values")
        mode = _RANGE.get(c["range"], "auto_step")
        limits = {"vmin": None, "vmax": None}
        if mode == "manual":
            for key, short, word in (("vmin", "min", "minimum"), ("vmax", "max", "maximum")):
                limits[key] = _finite(c[f"{short}SI"])
                if limits[key] is None and c[short] != "":
                    lost.append(f"the typed {word} {c[short]} (it was not converted to SI)")
        items.append(ContourItem(
            name, field=FIELDS[quantity], time=time, range_mode=mode, banded=bool(c["banded"]),
            levels=int(c["levels"]), show_mesh=bool(c["mesh"]), markers=bool(c["extrema"]),
            visible=visible, **limits,
        ))
    if arrows:
        items.append(VectorItem(
            f"{name} arrows" if fill else name, time=time, density=int(c["density"]),
            show_mesh=bool(c["mesh"]), visible=visible,
        ))
    if len(items) == 2:
        lost.append("one plot: it is saved as a contour item and an arrow item")
    return items


def _background(s: Mapping[str, Any]) -> list[str]:
    c, base = s["contour"], DEFAULTS["contour"]
    changed = any(c[k] != base[k] for k in base if k not in ("min", "max", "rangeUnit"))
    return ["the Contour settings of the drawing behind it"] if changed else []


def _path_items(name: str, s: Mapping[str, Any], lost: list[str]) -> list[ResultItem]:
    p = s["path"]
    length = _LENGTH.get(s["lenUnit"], 1.0)
    points = _xy([t for t in str(p["points"]).replace(";", "\n").splitlines() if t.strip()], length)
    if points is None:
        lost.append("the typed points (they are not pairs of numbers)")
        points = []
    words = [w.strip() for w in str(p["times"]).split(",") if w.strip()]
    times: list[float] | None = None
    if words:
        values = [_finite(w) for w in words]
        times = [v * _TIME.get(s["timeUnit"], 1.0) for v in values if v is not None]
        if len(times) != len(values):
            lost.append("a time that is not a number")
    else:
        time = _time(s, lost)
        times = None if time is None else [time]
    if p["side"]:
        lost.append("the chosen side of an interface (the first part is used)")
    quantity = p["quantity"] if p["quantity"] in FIELDS else "temperature"
    if quantity != p["quantity"]:
        lost.append(f"the quantity '{p['quantity']}' (temperature is used)")
    lost += _background(s)
    return [PathItem(
        name, kind=p["kind"], points=points, selection=str(p["selection"]),
        samples=int(p["samples"]), snap=bool(p["snap"]), reverse=bool(p["reverse"]),
        field=FIELDS[quantity], times=times, axis=p["axis"], visible=bool(s["visible"]),
    )]


def _history_items(name: str, s: Mapping[str, Any], lost: list[str]) -> list[ResultItem]:
    h = s["history"]
    if h["type"] not in ("node", "point"):
        lost.append(f"the whole plot (a '{h['type']}' history has no item in a model file)")
        return []
    quantity = "temperature"
    if h["type"] == "point" and h["quantity"] in FIELDS:
        quantity = h["quantity"]
    points = _xy(h["points"], 1.0) or []
    if h["type"] == "point" and h["x"] != "" and h["y"] != "":
        points = _xy([[h["x"], h["y"]]], _LENGTH.get(s["lenUnit"], 1.0)) or []
        lost.append("the value at the exact point (the item takes the nearest node)")
    if not points:
        if h["nodes"] or h["x"] != "":
            lost.append("the whole plot (the positions of its nodes were not saved)")
            return []
    if h["csvFlows"]:
        lost.append("the heat flows chosen for the CSV file")
    if not s["visible"]:
        lost.append("the hidden state of the plot")
    lost += _background(s)
    return [HistoryItem(name, points=points, field=FIELDS[quantity], visible=bool(h["markers"]))]


_BUILDERS = {"contour": _contour_items, "paths": _path_items, "histories": _history_items}


def items_from_plots(
    plots: Iterable[Mapping[str, Any]],
) -> tuple[list[ResultItem], list[str]]:
    """Result items for a model file, and what they cannot hold.

    Parameters
    ----------
    plots : iterable of dict
        Named plots ``{"name", "kind", "settings"}``.

    Returns
    -------
    items : list of ResultItem
        Lengths [m], times [s], color limits in SI. Names are made unique.
    losses : list of str
        One sentence for each setting or plot that the items do not hold.
    """
    items: list[ResultItem] = []
    losses: list[str] = []
    used: set[str] = set()
    for plot in plots:
        name, kind = str(plot.get("name", "")), plot.get("kind")
        build = _BUILDERS.get(kind)
        if build is None:
            losses.append(f"Plot '{name}': a '{kind}' plot has no item in a model file; "
                          "it is not saved.")
            continue
        lost: list[str] = []
        try:
            s = _merged(plot.get("settings") or {})
            lost += _general_losses(s)
            made = build(name, s, lost)
        except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
            losses.append(f"Plot '{name}': its settings cannot be read; it is not saved.")
            continue
        for item in made:
            unique, n = item.name, 2
            while unique in used:
                unique, n = f"{item.name} ({n})", n + 1
            if unique != item.name:
                lost.append(f"the name '{item.name}' (already used; saved as '{unique}')")
                item.name = unique
            used.add(unique)
        items += made
        losses += [f"Plot '{name}': not saved: {text}." for text in lost]
    return items, losses


__all__ = ["DEFAULTS", "FIELDS", "items_from_plots", "plots_from_items"]
