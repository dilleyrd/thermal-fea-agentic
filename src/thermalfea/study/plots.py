"""Deterministic, traceable plots of engineering quantities from stored results.

Nothing here solves: every value comes from :func:`thermalfea.api.measure` on stored
steps, and every plotted point carries its run id (requirement A17). Output is a PNG
plus a CSV of exactly the plotted rows. Only the Matplotlib object API is used
(never pyplot), with a fixed figure size and dpi and no timestamps in the content.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from thermalfea.core.errors import ModelError

_FIG_SIZE = (7.0, 4.5)
_DPI = 120
_COLUMNS = ("series", "x", "y", "run_id", "step", "time")


def history(results, request: dict, *, unit: str | None = None) -> list[dict]:
    """One point per stored step of a run, measured from the stored results."""
    from thermalfea import api

    run_id = results.run_id
    points = []
    for i in range(results.n_steps):
        req = {**request, "step": i}
        if unit is not None:
            req["unit"] = unit
        m = api.measure(results, req, run_id=run_id)
        time = float(m["time"])
        points.append(
            {"x": time, "y": float(m["value"]), "step": i, "time": time, "run_id": run_id}
        )
    return points


def _cell(value: Any) -> str:
    return "" if value is None else repr(value) if isinstance(value, float) else str(value)


def plot_series(
    out_dir: Path,
    series: list[dict],
    *,
    name: str,
    title: str,
    x_label: str,
    y_label: str,
    limit: float | None = None,
) -> dict:
    """Write ``<name>.png`` and ``<name>.csv`` for the series and return their description."""
    rows: list[dict] = []
    for s in series:
        label = str(s.get("label", ""))
        points = s.get("points") or []
        if not points:
            raise ModelError(f"series {label!r} has no points to plot")
        bad = []
        for p in points:
            try:
                finite = math.isfinite(float(p["x"])) and math.isfinite(float(p["y"]))
            except (KeyError, TypeError, ValueError):
                finite = False
            if not finite:
                bad.append(p.get("run_id") if isinstance(p, dict) else None)
            else:
                rows.append(
                    {
                        "series": label,
                        "x": float(p["x"]),
                        "y": float(p["y"]),
                        "run_id": p.get("run_id"),
                        "step": p.get("step"),
                        "time": p.get("time"),
                    }
                )
        if bad:
            runs = sorted({str(b) for b in bad})
            raise ModelError(
                f"series {label!r} has non-finite values (run_id: {', '.join(runs)})"
            )
    if not rows:
        raise ModelError("no series to plot")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    png = out_dir / f"{name}.png"
    csv_path = out_dir / f"{name}.csv"

    fig = Figure(figsize=_FIG_SIZE, dpi=_DPI)
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(1, 1, 1)
    for s in series:
        label = str(s.get("label", ""))
        pts = [r for r in rows if r["series"] == label]
        ax.plot([r["x"] for r in pts], [r["y"] for r in pts], marker="o", markersize=3, label=label)
    if limit is not None:
        ax.axhline(float(limit), color="red", linestyle="--", label=f"limit {limit:g}")
    ax.set_title(title)
    ax.set_xlabel(x_label)
    ax.set_ylabel(y_label)
    ax.grid(True, alpha=0.3)
    ax.legend()
    # no metadata with software/date strings, so the bytes depend only on the data
    fig.savefig(png, format="png", dpi=_DPI, metadata={"Software": None})

    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(_COLUMNS)
        for r in rows:
            writer.writerow([_cell(r[c]) for c in _COLUMNS])

    return {"png": str(png), "csv": str(csv_path), "rows": rows, "n_points": len(rows)}
