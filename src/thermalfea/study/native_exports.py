"""Files made from a run: tables, VTU, images, charts, the HTML report and animations.

Each function writes one file into ``folder`` and returns
``{path, name, media_type, bytes, sha256, trace}``. Stored data are written in SI (K);
images use the display units of ``units`` (default: those of the results).
"""

from __future__ import annotations

import contextlib
import csv
import hashlib
import json
import logging
import math
import re
import shutil
import subprocess
import tempfile
import zipfile
from collections.abc import Iterator, Mapping, Sequence
from importlib import metadata
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
from matplotlib.animation import FFMpegWriter
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from PIL import Image

from ..core.errors import ModelError
from ..core.units import UnitSettings
from ..post import export, plots
from ..post.report import write_report
from ..post.results import Results

log = logging.getLogger(__name__)

#: The desktop draws every contour with this map and offers no other.
COLORMAPS = ("viridis",)
MAX_FRAMES = 600
MAX_PIXELS = 40_000_000
MAX_LEVELS = 256
MAX_SERIES = 50
MAX_POINTS = 200_000
_MEDIA = {
    ".csv": "text/csv",
    ".vtu": "application/vnd.vtk",
    ".zip": "application/zip",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".html": "text/html",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
}
_FFMPEG_MISSING = (
    "MP4 needs ffmpeg, which was not found on the PATH of the server; install ffmpeg or "
    "export a GIF instead"
)


def ffmpeg_status() -> dict[str, Any]:
    """``{"available", "version", "message"}`` for MP4 export."""
    found = shutil.which("ffmpeg")
    if found is None:
        return {"available": False, "version": None, "message": _FFMPEG_MISSING}
    try:
        text = subprocess.run(
            [found, "-version"], capture_output=True, text=True, timeout=10, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        message = f"ffmpeg is installed but does not run ({type(exc).__name__}); use GIF"
        return {"available": False, "version": None, "message": message}
    words = text.split()
    return {
        "available": True,
        "version": words[2] if len(words) > 2 else None,
        "message": "MP4 export is available",
    }


# ------------------------------------------------------------------------------- records


def _version() -> str:
    try:
        return metadata.version("thermalfea")
    except metadata.PackageNotFoundError:
        return "unknown"


def _trace(results: Results | None, run_id: str | None, **extra: Any) -> dict[str, Any]:
    trace = {
        "run_id": run_id,
        "results_run_id": None,
        "model_hash": None,
        "step": None,
        "time_s": None,
        "quantity": None,
        "units": None,
        "app_version": _version(),
    }
    if results is not None:
        trace["results_run_id"] = results.run_id
        trace["model_hash"] = results.meta["model_hash"]
        if extra.get("step") is not None:
            extra["time_s"] = float(results.times[extra["step"]])
    trace.update(extra)
    return trace


def _target(folder: str | Path, stem: str, suffix: str) -> Path:
    """A new file in ``folder`` with a safe name; existing files are not replaced."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_")[:80] or "export"
    path = folder / f"{stem}{suffix}"
    number = 2
    while path.exists():
        path = folder / f"{stem}-{number}{suffix}"
        number += 1
    return path


def _record(path: Path, trace: dict[str, Any]) -> dict[str, Any]:
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "path": str(path),
        "name": path.name,
        "media_type": _MEDIA[path.suffix],
        "bytes": path.stat().st_size,
        "sha256": digest,
        "trace": trace,
    }


def write_trace_sidecar(record: Mapping[str, Any]) -> Path:
    """Write ``<file>.trace.json`` beside an export and return its path."""
    path = Path(record["path"])
    sidecar = path.with_name(path.name + ".trace.json")
    body = {"file": record["name"], "sha256": record["sha256"], **record["trace"]}
    sidecar.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return sidecar


def _stem(results: Results, what: str) -> str:
    model = results.model
    return f"{model.name if model is not None else 'results'}-{what}"


def _steps(results: Results, steps: Sequence[int] | None) -> list[int]:
    n = results.n_steps
    picked = list(range(n)) if steps is None else [int(s) for s in steps]
    if not picked or not all(-n <= s < n for s in picked):
        raise ModelError(f"choose steps between 0 and {n - 1}")
    return [s % n for s in picked]


# ------------------------------------------------------------------------------- tables


def nodal_csv(
    results: Results,
    folder: str | Path,
    *,
    steps: Sequence[int] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Nodal ``T`` [K] and flux [W/m^2] of the chosen steps as one CSV."""
    picked = _steps(results, steps)
    path = _target(folder, _stem(results, "nodes"), ".csv")
    export.nodal_csv(results, path, picked)
    trace = _trace(results, run_id, step=picked[-1], steps=picked, quantity="T, qx, qy",
                   units={"T": "K", "q": "W/m^2", "x": "m", "time": "s"})
    return _record(path, trace)


def vtu(
    results: Results,
    folder: str | Path,
    *,
    steps: Sequence[int] | None = None,
    name: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """A ``.vtu`` file for one step, or a ``.zip`` of VTU files and a ``.pvd`` for several.

    ``name`` is the base name of the files; characters a file name cannot hold become ``_``.
    """
    picked = _steps(results, steps)
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name or "")).strip("_")[:80]
    path = _target(folder, base or _stem(results, "vtu"),
                   ".vtu" if len(picked) == 1 else ".zip")
    with tempfile.TemporaryDirectory() as scratch:
        pvd = export.vtu(results, scratch, base or "results", picked)
        files = sorted(pvd.parent.glob("*.vtu"))
        if len(picked) == 1:
            shutil.copyfile(files[0], path)
        else:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                for file in [*files, pvd]:
                    archive.write(file, file.name)
    trace = _trace(results, run_id, step=picked[-1], steps=picked, quantity="T, q",
                   units={"T": "K", "q": "W/m^2", "x": "m", "time": "s"})
    return _record(path, trace)


# ------------------------------------------------------------------------------- contours


@contextlib.contextmanager
def _shown_in(results: Results, units: UnitSettings | None) -> Iterator[None]:
    previous = results._display_units
    if units is not None:
        results.display_units = units
    try:
        yield
    finally:
        results.display_units = previous


def _check_size(size_in: Sequence[float] | None, dpi: float) -> None:
    if not 50 <= dpi <= 600:
        raise ModelError("dpi must be between 50 and 600")
    if size_in is None:
        return
    if len(size_in) != 2 or not all(1.0 <= s <= 40.0 for s in size_in):
        raise ModelError("image size must be two lengths between 1 and 40 inches")
    if size_in[0] * size_in[1] * dpi * dpi > MAX_PIXELS:
        raise ModelError("the image would be too large; reduce its size or dpi")


def _color_options(
    results: Results,
    quantity: str,
    vmin: float | None,
    vmax: float | None,
    levels: int,
    banded: bool,
    mesh_overlay: bool,
    cmap: str,
) -> dict[str, Any]:
    """Native contour options; the manual range arrives in SI."""
    if quantity not in plots.contour_fields(results):
        raise ModelError(f"choose a quantity from {', '.join(plots.contour_fields(results))}")
    if cmap not in COLORMAPS:
        raise ModelError(f"choose a color map from {', '.join(COLORMAPS)}")
    if not 1 <= levels <= MAX_LEVELS:
        raise ModelError(f"levels must be between 1 and {MAX_LEVELS}")
    shown = {}
    for key, value in (("vmin", vmin), ("vmax", vmax)):
        if value is not None:
            if not math.isfinite(value):
                raise ModelError(f"{key} must be a finite number")
            value = float(
                plots.field_display_values(quantity, float(value), results.display_units)[0]
            )
        shown[key] = value
    if vmin is not None and vmax is not None and not vmax > vmin:
        raise ModelError("the color range needs vmax above vmin")
    return {"levels": int(levels), "smooth": not banded, "show_mesh": mesh_overlay, **shown}


def _figure(
    results: Results,
    step: int,
    quantity: str,
    size_in: Sequence[float] | None,
    extrema: bool,
    options: Mapping[str, Any],
) -> Figure:
    """The native contour of one step, optionally resized and without the min/max marks."""
    fig = plots.contour(results, step, quantity, **options)
    if size_in is not None:
        fig.set_size_inches(*size_in)
    if not extrema:
        ax = fig.axes[0]
        for artist in [*ax.lines, *ax.texts]:
            artist.remove()
    return fig


def _contour_trace(
    results: Results,
    run_id: str | None,
    step: int,
    quantity: str,
    **extra: Any,
) -> dict[str, Any]:
    unit = plots.field_display_values(quantity, 0.0, results.display_units)[1]
    return _trace(results, run_id, step=step, quantity=quantity,
                  units={quantity: unit, "length": results.display_units.length}, **extra)


def contour_image(
    results: Results,
    folder: str | Path,
    *,
    quantity: str = "T",
    step: int = -1,
    fmt: str = "png",
    vmin: float | None = None,
    vmax: float | None = None,
    levels: int = 12,
    banded: bool = True,
    extrema: bool = True,
    size_in: Sequence[float] | None = None,
    dpi: float = 200,
    mesh_overlay: bool = False,
    cmap: str = "viridis",
    units: UnitSettings | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """A contour plot as PNG or SVG.

    Parameters
    ----------
    results : Results
    folder : str or Path
    quantity : str
        Key of :data:`thermalfea.post.plots.FIELDS`.
    vmin, vmax : float, optional
        Color range in SI (K, W/m^2, K/m); default the range of the step.
    levels, banded : int, bool
        Number of color bands, or smooth shading when ``banded`` is false.
    size_in : (width, height), optional
        Inches; default the native size shaped to the model.
    dpi : float
        Resolution, 50 to 600.
    """
    if fmt not in ("png", "svg"):
        raise ModelError("images can be written as png or svg")
    _check_size(size_in, dpi)
    step = _steps(results, [step])[0]
    with _shown_in(results, units):
        options = _color_options(results, quantity, vmin, vmax, levels, banded,
                                 mesh_overlay, cmap)
        fig = _figure(results, step, quantity, size_in, extrema, options)
        trace = _contour_trace(results, run_id, step, quantity, vmin_si=vmin, vmax_si=vmax)
        path = _target(folder, _stem(results, f"{quantity}-step{step}"), f".{fmt}")
        fig.savefig(path, format=fmt, dpi=dpi)
    return _record(path, trace)


def vector_image(
    results: Results,
    folder: str | Path,
    *,
    step: int = -1,
    density: int = 30,
    scale: float | None = None,
    fmt: str = "png",
    size_in: Sequence[float] | None = None,
    dpi: float = 200,
    units: UnitSettings | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """The native heat-flux arrow plot as PNG or SVG.

    Parameters
    ----------
    density : int
        About this many arrows across the larger model dimension, 1 to 200.
    scale : float, optional
        Flux in display units per axis unit of arrow length; ``None`` chooses it.
    """
    if fmt not in ("png", "svg"):
        raise ModelError("images can be written as png or svg")
    if not 1 <= int(density) <= 200:
        raise ModelError("arrows across must be between 1 and 200")
    if scale is not None and not (math.isfinite(scale) and scale > 0):
        raise ModelError("the arrow scale must be a positive number")
    _check_size(size_in, dpi)
    step = _steps(results, [step])[0]
    with _shown_in(results, units):
        fig = plots.vectors(results, step, int(density), scale)
        if size_in is not None:
            fig.set_size_inches(*size_in)
        path = _target(folder, _stem(results, f"flux-vectors-step{step}"), f".{fmt}")
        fig.savefig(path, format=fmt, dpi=dpi)
        trace = _trace(results, run_id, step=step, quantity="q",
                       units={"q": results.display_units.heat_flux})
    return _record(path, trace)


def animation(
    results: Results,
    folder: str | Path,
    *,
    quantity: str = "T",
    fmt: str = "gif",
    steps: Sequence[int] | None = None,
    fps: float = 5,
    dpi: float = 100,
    size_in: Sequence[float] | None = None,
    vmin: float | None = None,
    vmax: float | None = None,
    levels: int = 12,
    banded: bool = True,
    extrema: bool = True,
    mesh_overlay: bool = False,
    cmap: str = "viridis",
    units: UnitSettings | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """A GIF or MP4 of one quantity over stored steps, with one color range for all frames.

    ``vmin`` / ``vmax`` are SI; by default the extrema of the chosen steps.
    """
    if fmt not in ("gif", "mp4"):
        raise ModelError("animations can be written as gif or mp4")
    if not 0.5 <= fps <= 60:
        raise ModelError("fps must be between 0.5 and 60")
    _check_size(size_in, dpi)
    picked = _steps(results, steps)
    if len(picked) > MAX_FRAMES:
        raise ModelError(f"choose at most {MAX_FRAMES} steps for an animation")
    ffmpeg = shutil.which("ffmpeg") if fmt == "mp4" else None
    if fmt == "mp4" and ffmpeg is None:
        raise ModelError(_FFMPEG_MISSING)
    with _shown_in(results, units):
        options = _color_options(results, quantity, vmin, vmax, levels, banded,
                                 mesh_overlay, cmap)
        if options["vmin"] is None or options["vmax"] is None:
            ranges = [plots.contour_data(results, s, quantity) for s in picked]
            if options["vmin"] is None:
                options["vmin"] = min(r.vmin for r in ranges)
            if options["vmax"] is None:
                options["vmax"] = max(r.vmax for r in ranges)
        trace = _contour_trace(results, run_id, picked[-1], quantity, steps=picked, fps=fps)
        path = _target(folder, _stem(results, f"{quantity}-animation"), f".{fmt}")
        if fmt == "gif":
            frames = []
            for step in picked:
                fig = _figure(results, step, quantity, size_in, extrema, options)
                fig.set_dpi(dpi)
                fig.canvas.draw()
                frames.append(Image.fromarray(np.array(fig.canvas.buffer_rgba())))
            frames[0].save(path, save_all=True, append_images=frames[1:],
                           duration=int(1000 / fps), loop=0)
        else:
            _write_mp4(path, ffmpeg, results, picked, quantity, fps, dpi, size_in,
                       extrema, options)
    return _record(path, trace)


def _write_mp4(
    path: Path,
    ffmpeg: str,
    results: Results,
    steps: Sequence[int],
    quantity: str,
    fps: float,
    dpi: float,
    size_in: Sequence[float] | None,
    extrema: bool,
    options: Mapping[str, Any],
) -> None:
    fig = Figure(figsize=tuple(size_in or (7.5, 5.5)), layout="constrained")
    FigureCanvasAgg(fig)
    fig.set_dpi(dpi)
    with matplotlib.rc_context({"animation.ffmpeg_path": ffmpeg}):
        writer = FFMpegWriter(fps=fps)
        writer.setup(fig, str(path), dpi)
        try:
            for step in steps:
                fig.clear()
                ax = fig.add_subplot(1, 1, 1)
                plots.contour(results, step, quantity, ax=ax, **options)
                if not extrema:
                    for artist in [*ax.lines, *ax.texts]:
                        artist.remove()
                writer.grab_frame()
        finally:
            writer.finish()


# ------------------------------------------------------------------------------- charts


def _series(series: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not 1 <= len(series) <= MAX_SERIES:
        raise ModelError(f"a chart needs between 1 and {MAX_SERIES} series")
    out = []
    for row in series:
        x = np.asarray(row["x"], dtype=float).reshape(-1)
        y = np.asarray(row["y"], dtype=float).reshape(-1)
        label = str(row.get("label", ""))
        if x.size != y.size or not 1 <= x.size <= MAX_POINTS:
            raise ModelError(f"series {label!r} needs equal, non-empty x and y")
        out.append({"label": label, "x": x, "y": y, "x_unit": str(row.get("x_unit", "")),
                    "y_unit": str(row.get("y_unit", ""))})
    return out


def _axis(name: str, units: Sequence[str]) -> str:
    distinct = sorted(set(u for u in units if u))
    return f"{name} [{', '.join(distinct)}]" if distinct else name


def _plain(text: str) -> str:
    """Stop a user's ``$`` from being read as mathematics by Matplotlib."""
    return text.replace("$", r"\$")


def chart_image(
    folder: str | Path,
    series: Sequence[Mapping[str, Any]],
    *,
    title: str = "",
    x_label: str = "x",
    y_label: str = "y",
    fmt: str = "png",
    size_in: Sequence[float] = (7.5, 5.5),
    dpi: float = 200,
    run_id: str | None = None,
    results: Results | None = None,
) -> dict[str, Any]:
    """A line chart of ``[{label, x, y, x_unit, y_unit}]`` as PNG or SVG."""
    if fmt not in ("png", "svg"):
        raise ModelError("images can be written as png or svg")
    _check_size(size_in, dpi)
    rows = _series(series)
    fig = Figure(figsize=tuple(size_in), layout="constrained")
    FigureCanvasAgg(fig)
    ax = fig.add_subplot(1, 1, 1)
    for row in rows:
        ax.plot(row["x"], row["y"], marker="o" if row["x"].size < 50 else None, ms=3.5,
                label=_plain(row["label"]))
    ax.set_xlabel(_plain(_axis(x_label, [r["x_unit"] for r in rows])))
    ax.set_ylabel(_plain(_axis(y_label, [r["y_unit"] for r in rows])))
    ax.set_title(_plain(title))
    ax.grid(True)
    ax.legend()
    path = _target(folder, title or "chart", f".{fmt}")
    fig.savefig(path, format=fmt, dpi=dpi)
    units = {r["label"]: [r["x_unit"], r["y_unit"]] for r in rows}
    return _record(path, _trace(results, run_id, quantity=title or y_label, units=units))


def _cell(text: str) -> str:
    """A text cell that a spreadsheet will not evaluate as a formula."""
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def chart_csv(
    folder: str | Path,
    series: Sequence[Mapping[str, Any]],
    *,
    name: str = "chart",
    run_id: str | None = None,
    results: Results | None = None,
) -> dict[str, Any]:
    """The charted series: one x column when all share it, else one row per point."""
    rows = _series(series)
    path = _target(folder, name, ".csv")
    first = rows[0]
    shared = all(
        r["x_unit"] == first["x_unit"] and np.array_equal(r["x"], first["x"]) for r in rows
    )
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        if shared:
            writer.writerow(
                [_cell(_axis("x", [first["x_unit"]]))]
                + [_cell(_axis(r["label"], [r["y_unit"]])) for r in rows]
            )
            for i, x in enumerate(first["x"]):
                writer.writerow([f"{x:.17g}"] + [f"{r['y'][i]:.17g}" for r in rows])
        else:
            writer.writerow(["series", "x", "y", "x_unit", "y_unit"])
            for r in rows:
                for x, y in zip(r["x"], r["y"], strict=True):
                    writer.writerow([_cell(r["label"]), f"{x:.17g}", f"{y:.17g}",
                                     _cell(r["x_unit"]), _cell(r["y_unit"])])
    units = {r["label"]: [r["x_unit"], r["y_unit"]] for r in rows}
    return _record(path, _trace(results, run_id, quantity=name, units=units))


# ------------------------------------------------------------------------------- report


def report_html(
    results: Results,
    folder: str | Path,
    *,
    step: int = -1,
    fields: Sequence[str] = ("T",),
    units: UnitSettings | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """The native self-contained HTML report (user text is HTML-escaped by the writer)."""
    step = _steps(results, [step])[0]
    with _shown_in(results, units):
        path = _target(folder, _stem(results, "report"), ".html")
        write_report(results, path, step, tuple(fields))
        trace = _trace(results, run_id, step=step, quantity=", ".join(fields),
                       units={f: plots.field_display_values(f, 0.0, results.display_units)[1]
                              for f in fields})
    return _record(path, trace)
