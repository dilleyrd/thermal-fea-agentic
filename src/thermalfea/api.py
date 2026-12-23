"""Public scripting facade (Data §11). Everything the GUI does is available from here."""

from __future__ import annotations

import json
import logging
import os
import secrets
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal

from matplotlib.figure import Figure

from .convection import calculator
from .convection.calculator import HtcResult
from .core.errors import ModelError
from .core.mesh import Mesh
from .geometry import builder
from .geometry.builder import BuiltGeometry
from .geometry.topology import inspect_geometry as inspect_geometry
from .materials import library
from .materials.material import Fluid
from .meshing import mesher
from .model import geometry_ops as ops
from .model.audit import (
    check_readback as check_readback,
)
from .model.audit import (
    coverage_audit as coverage_audit,
)
from .model.audit import (
    evaluate_readback as evaluate_readback,
)
from .model.audit import (
    interface_inventory as interface_inventory,
)
from .model.audit import (
    readback_assignments as readback_assignments,
)
from .model.audit import (
    record_review as record_review,
)
from .model.audit import (
    review_fingerprint as review_fingerprint,
)
from .model.cases import (
    apply_parameters as apply_parameters,
)
from .model.cases import (
    clone_configuration as clone_configuration,
)
from .model.cases import (
    compare_configurations as compare_configurations,
)
from .model.cases import (
    define_configuration as define_configuration,
)
from .model.cases import (
    effective_configuration as effective_configuration,
)
from .model.cases import (
    evaluate_parameters as evaluate_parameters,
)
from .model.cases import (
    instantiate_template as instantiate_template,
)
from .model.cases import (
    load_template as load_template,
)
from .model.cases import (
    materialize_configuration as materialize_configuration,
)
from .model.cases import (
    save_template as save_template,
)
from .model.identity import (
    assign_region_to_part as assign_region_to_part,
)
from .model.identity import (
    create_part as create_part,
)
from .model.identity import (
    delete_part as delete_part,
)
from .model.identity import (
    duplicate as duplicate,
)
from .model.identity import (
    duplicate_part as duplicate_part,
)
from .model.identity import (
    ensure_ids,
)
from .model.identity import (
    part_users as part_users,
)
from .model.identity import (
    rename_part as rename_part,
)
from .model.identity import (
    reorder_parts as reorder_parts,
)
from .model.identity import (
    set_part_selections as set_part_selections,
)
from .model.invalidation import (
    ChangeImpact as ChangeImpact,
)
from .model.invalidation import (
    EditPreview as EditPreview,
)
from .model.invalidation import (
    classify_change as classify_change,
)
from .model.invalidation import (
    classify_impact as classify_impact,
)
from .model.invalidation import (
    commit_preview as commit_preview,
)
from .model.invalidation import (
    preview_edit as preview_edit,
)
from .model.invalidation import (
    stage_signatures as stage_signatures,
)
from .model.model import Model, RegionAssignment
from .model.model import Part as Part
from .model.recipes import (
    CaseResolution as CaseResolution,
)
from .model.recipes import (
    ResolvedAttribute as ResolvedAttribute,
)
from .model.recipes import (
    preview_selection as preview_selection,
)
from .model.recipes import (
    resolve_case as resolve_case,
)
from .model.recipes import (
    set_attribute as set_attribute,
)
from .model.selections import Fingerprint, Selection, refresh
from .model.serialize import from_json, to_json
from .model.validate import raise_if_errors, validate, validate_model
from .post import export, plots
from .post.measurements import (
    evaluate_criteria as evaluate_criteria,
)
from .post.measurements import (
    measure as measure,
)
from .post.measurements import (
    record_verdict as record_verdict,
)
from .post.results import Results
from .post.summary import text_summary
from .solver.compile import compile as compile_problem
from .solver.results_writer import archive_results as archive_results
from .solver.run import StepInfo, run_steady, run_transient

log = logging.getLogger(__name__)

#: Name of the selection holding every surface; :func:`build` keeps it up to date.
ALL_SURFACES = "all"
_SURFACE_DIM = 2


def new_model(
    analysis: Literal["planar", "axisymmetric"] = "planar", name: str = "Untitled"
) -> Model:
    """Create an empty model.

    Parameters
    ----------
    analysis : {"planar", "axisymmetric"}
        Axisymmetric models use x as the radius and y as the axis.
    name : str
        Model name.
    """
    return Model(name=name, analysis=analysis)


def save(model: Model, path: str | Path) -> None:
    """Write a model to a ``.tfea`` file (JSON, sorted keys, 2-space indent, SI units).

    Parameters
    ----------
    model : Model
    path : str or Path
        File to write.
    """
    ensure_ids(model)
    text = json.dumps(to_json(model), sort_keys=True, indent=2, allow_nan=False)
    target = Path(path)
    # not tempfile: its owner-only file mode would replace the normal one (umask) on POSIX
    temporary = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        temporary.write_text(text + "\n", encoding="utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def load(path: str | Path) -> Model:
    """Read a model from a ``.tfea`` file, migrating older schema versions.

    Parameters
    ----------
    path : str or Path
        File to read.

    Raises
    ------
    ModelError
        If the file cannot be read or understood.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelError(f"cannot read model file {path}: {exc}") from None
    return from_json(data)


# -------------------------------------------------------------------------- selections


def _select(
    model: Model,
    built: BuiltGeometry,
    dim: int,
    name: str,
    where: Callable[[Fingerprint], bool] | None,
    tags: Sequence[int] | None,
) -> Selection:
    entities = built.entities(dim)
    if (where is None) == (tags is None):
        raise ModelError(f"selection {name!r}: give exactly one of where= and tags=")
    if tags is not None:
        chosen = list(dict.fromkeys(int(t) for t in tags))  # repeats keep their first place
        missing = [t for t in chosen if t not in entities]
        if missing:
            raise ModelError(f"selection {name!r}: no entity with tag(s) {missing}")
    else:
        chosen = [tag for tag, fp in entities.items() if where(fp)]
    if not chosen:
        raise ModelError(f"selection {name!r} matches nothing")
    selection = Selection(name, dim, chosen, [entities[t] for t in chosen])
    if name in model.selections:
        selection.uid = model.selections[name].uid
    model.selections[name] = selection
    ensure_ids(model)
    return selection


def select_points(
    model: Model,
    built: BuiltGeometry,
    name: str,
    where: Callable[[Fingerprint], bool] | None = None,
    tags: Sequence[int] | None = None,
) -> Selection:
    """Create (or replace) a named selection of geometry points.

    Parameters
    ----------
    model : Model
        The selection is stored in ``model.selections[name]``.
    built : BuiltGeometry
        The current build of the model.
    name : str
        Selection name.
    where : callable, optional
        Predicate on each point's :class:`Fingerprint` (``center`` in metres).
    tags : sequence of int, optional
        Explicit tags. Give exactly one of ``where`` and ``tags``.

    Returns
    -------
    Selection
    """
    return _select(model, built, 0, name, where, tags)


def select_curves(
    model: Model,
    built: BuiltGeometry,
    name: str,
    where: Callable[[Fingerprint], bool] | None = None,
    tags: Sequence[int] | None = None,
) -> Selection:
    """Create (or replace) a named selection of curves; see :func:`select_points`."""
    return _select(model, built, 1, name, where, tags)


def select_surfaces(
    model: Model,
    built: BuiltGeometry,
    name: str,
    where: Callable[[Fingerprint], bool] | None = None,
    tags: Sequence[int] | None = None,
) -> Selection:
    """Create (or replace) a named selection of surfaces; see :func:`select_points`."""
    return _select(model, built, 2, name, where, tags)


# ---------------------------------------------------------------------------- geometry


class Geometry:
    """Thin helpers that append geometry operations to a model (Data §4).

    Every method appends one operation and returns its id, which later operations use to
    refer to its result. Coordinates and lengths are in metres, angles in radians.

    Parameters
    ----------
    model : Model
        The model whose ``geometry`` list is extended.
    """

    def __init__(self, model: Model) -> None:
        self.model = model

    def _add(self, cls: type, id: str | None, *args: object) -> str:
        used = {op.id for op in self.model.geometry}
        if id is None:
            stem = cls.__name__.lower()
            n = 1
            while f"{stem}{n}" in used:
                n += 1
            id = f"{stem}{n}"
        elif id in used:
            raise ModelError(f"geometry operation id {id!r} is already used")
        self.model.geometry.append(cls(id, *args))
        return id

    def point(self, x: float, y: float, id: str | None = None) -> str:
        """Add a point."""
        return self._add(ops.Point, id, float(x), float(y))

    def line(self, p1: str, p2: str, id: str | None = None) -> str:
        """Add a straight line between two points (ids)."""
        return self._add(ops.Line, id, p1, p2)

    def arc(self, p_start: str, p_center: str, p_end: str, id: str | None = None) -> str:
        """Add a circular arc from ``p_start`` to ``p_end`` about ``p_center`` (ids)."""
        return self._add(ops.Arc, id, p_start, p_center, p_end)

    def spline(self, points: Sequence[str], id: str | None = None) -> str:
        """Add a spline through points (ids)."""
        return self._add(ops.Spline, id, list(points))

    def rectangle(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        corner_radius: float = 0.0,
        id: str | None = None,
    ) -> str:
        """Add a rectangular surface with lower-left corner ``(x, y)``."""
        return self._add(
            ops.Rectangle, id, float(x), float(y), float(width), float(height),
            float(corner_radius),
        )

    def circle(self, xc: float, yc: float, radius: float, id: str | None = None) -> str:
        """Add a disc."""
        return self._add(ops.Circle, id, float(xc), float(yc), float(radius))

    def polygon(self, vertices: Sequence[tuple[float, float]], id: str | None = None) -> str:
        """Add a polygonal surface."""
        return self._add(ops.Polygon, id, list(vertices))

    def surface(
        self,
        curves: Sequence[str],
        holes: Sequence[Sequence[str]] = (),
        id: str | None = None,
    ) -> str:
        """Add a surface bounded by a closed loop of curves (ids), with optional holes."""
        return self._add(ops.SurfaceFromCurves, id, list(curves), [list(h) for h in holes])

    def union(self, objects: Sequence[str], tools: Sequence[str], id: str | None = None) -> str:
        """Fuse ``objects`` and ``tools``."""
        return self._add(ops.Boolean, id, "union", list(objects), list(tools))

    def cut(self, objects: Sequence[str], tools: Sequence[str], id: str | None = None) -> str:
        """Remove ``tools`` from ``objects``."""
        return self._add(ops.Boolean, id, "cut", list(objects), list(tools))

    def intersect(
        self, objects: Sequence[str], tools: Sequence[str], id: str | None = None
    ) -> str:
        """Keep the common part of ``objects`` and ``tools``."""
        return self._add(ops.Boolean, id, "intersect", list(objects), list(tools))

    def translate(
        self,
        targets: Sequence[str],
        dx: float,
        dy: float,
        copy: bool = False,
        id: str | None = None,
    ) -> str:
        """Move (or copy) ``targets`` by ``(dx, dy)``."""
        params = {"dx": float(dx), "dy": float(dy)}
        return self._add(ops.Transform, id, "translate", list(targets), params, copy)

    def rotate(
        self,
        targets: Sequence[str],
        angle: float,
        cx: float = 0.0,
        cy: float = 0.0,
        copy: bool = False,
        id: str | None = None,
    ) -> str:
        """Rotate (or copy) ``targets`` by ``angle`` [rad] about ``(cx, cy)``."""
        params = {"angle": float(angle), "cx": float(cx), "cy": float(cy)}
        return self._add(ops.Transform, id, "rotate", list(targets), params, copy)

    def mirror(
        self,
        targets: Sequence[str],
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        copy: bool = False,
        id: str | None = None,
    ) -> str:
        """Mirror (or copy) ``targets`` about the line through two points."""
        params = {"x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1)}
        return self._add(ops.Transform, id, "mirror", list(targets), params, copy)

    def scale(
        self,
        targets: Sequence[str],
        factor: float,
        cx: float = 0.0,
        cy: float = 0.0,
        copy: bool = False,
        id: str | None = None,
    ) -> str:
        """Scale (or copy) ``targets`` by ``factor`` about ``(cx, cy)``."""
        params = {"factor": float(factor), "cx": float(cx), "cy": float(cy)}
        return self._add(ops.Transform, id, "scale", list(targets), params, copy)

    def import_file(
        self,
        path: str | Path,
        format: str | None = None,
        scale: float = 1.0,
        id: str | None = None,
    ) -> str:
        """Import a STEP or BREP file; the format defaults to the file extension."""
        if format is None:
            suffix = Path(path).suffix.lower().lstrip(".")
            format = {"stp": "step", "step": "step", "brep": "brep", "dxf": "dxf"}.get(suffix)
            if format is None:
                raise ModelError(f"cannot tell the format of {path}; pass format=")
        return self._add(ops.ImportFile, id, str(path), format, float(scale))

    def delete(self, targets: Sequence[str], id: str | None = None) -> str:
        """Remove the results of earlier operations."""
        return self._add(ops.Delete, id, list(targets))


def build(model: Model) -> BuiltGeometry:
    """Build the model's geometry in gmsh and refresh its selections.

    The selection named ``"all"`` is (re)created to hold every surface. Every other
    selection is resolved against the new geometry (Data §5); stale ones are logged as
    warnings and reported later by validation.

    Parameters
    ----------
    model : Model

    Returns
    -------
    BuiltGeometry
    """
    built = builder.build(model)
    if built.surfaces:
        tags = sorted(built.surfaces)
        model.selections[ALL_SURFACES] = Selection(
            ALL_SURFACES, _SURFACE_DIM, tags, [built.surfaces[t] for t in tags]
        )
    else:
        model.selections.pop(ALL_SURFACES, None)
    ensure_ids(model)
    if (
        model.attributes
        or any(sel.recipe or sel.expectations for sel in model.selections.values())
    ):
        try:
            resolution = resolve_case(model, built, apply=True)
            for issue in resolution.issues:
                log.warning("%s", issue["message"])
        except ModelError as exc:
            log.warning("%s", exc)
    else:
        for message in refresh(model.selections, built).values():
            log.warning("%s", message)
    return built


def define_selection_recipe(
    model: Model,
    name: str,
    dim: int,
    recipe: dict[str, Any],
    *,
    expectations: dict[str, Any] | None = None,
) -> Selection:
    """Create or update a declarative selection recipe with optional expectations (F07–F09)."""
    existing = model.selections.get(name)
    sel = Selection(
        name=name,
        dim=dim,
        tags=list(existing.tags) if existing else [],
        fingerprints=list(existing.fingerprints) if existing else [],
        uid=existing.uid if existing else "",
        recipe=dict(recipe),
        expectations=dict(expectations or {}),
    )
    model.selections[name] = sel
    ensure_ids(model)
    return sel


def mesh(model: Model, built: BuiltGeometry) -> Mesh:
    """Mesh a built geometry with the model's mesh settings.

    Parameters
    ----------
    model : Model
    built : BuiltGeometry
        The result of the latest :func:`build` of this model.

    Returns
    -------
    Mesh
    """
    return mesher.generate(model, built)


def assign_region(
    model: Model,
    selection: str,
    material: str,
    thickness: float = 1.0,
    material_angle: float = 0.0,
) -> RegionAssignment:
    """Assign a material to the surfaces of a selection.

    If ``material`` is not yet in the model it is copied from the built-in library. An
    existing assignment of the same selection is replaced.

    Parameters
    ----------
    model : Model
    selection : str
        Name of a surface selection (``"all"`` exists after :func:`build`).
    material : str
        Name of a model material or of a library solid.
    thickness : float
        Thickness [m]; planar models only.
    material_angle : float
        Material axis angle [rad], counter-clockwise from x; orthotropic materials only.

    Returns
    -------
    RegionAssignment
    """
    sel = model.selections.get(selection)
    if sel is None:
        raise ModelError(f"unknown selection {selection!r}; build the model and select first")
    if sel.dim != _SURFACE_DIM:
        raise ModelError(f"selection {selection!r} does not contain surfaces")
    if not thickness > 0.0:
        raise ModelError("region thickness must be positive")
    if material not in model.materials:
        found = library.solid(material)  # raises ModelError when unknown
        model.materials.setdefault(found.name, found)
        material = found.name
    region = RegionAssignment(selection, material, float(thickness), float(material_angle))
    previous = next((r for r in model.regions if r.selection == selection), None)
    if previous:
        region.uid, region.part_id, region.name = previous.uid, previous.part_id, previous.name
    else:
        owners = [p for p in model.parts if selection in p.selections and not p.linked]
        if len(owners) == 1:
            region.part_id = owners[0].uid
    model.regions = [r for r in model.regions if r.selection != selection] + [region]
    ensure_ids(model)
    return region


# ------------------------------------------------------------------------------- solve


#: Device names Windows refuses as file names, with or without an extension.
_WINDOWS_RESERVED = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{n}" for n in range(1, 10)]
    + [f"LPT{n}" for n in range(1, 10)]
)


def _safe_file_stem(name: str) -> str:
    """A file-name stem made from a model name that Windows accepts.

    Characters other than letters, digits, ``-``, ``_`` and space (dots included) become
    ``_``; trailing dots and spaces are dropped; an empty result becomes ``model``; and a
    reserved device name (``CON``, ``nul``, ``COM1``, ...) gets ``_`` appended, in any case.
    """
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).rstrip(". ")
    stem = stem or "model"
    if stem.strip().upper() in _WINDOWS_RESERVED:
        stem += "_"
    return stem


def results_path(model_path: str | Path) -> Path:
    """Path of the results file stored beside a model file: ``<model>.tfea.h5``."""
    model_path = Path(model_path)
    return model_path.with_name(model_path.name + ".h5")


def solve(
    model: Model,
    mesh: Mesh,
    progress: Callable[[StepInfo], bool] | None = None,
    *,
    built: BuiltGeometry | None = None,
    path: str | Path | None = None,
    restart: bool = False,
    archive_previous: bool = False,
) -> Results:
    """Solve a model on a mesh and return its results.

    Parameters
    ----------
    model : Model
    mesh : Mesh
        The mesh from :func:`mesh`.
    progress : callable, optional
        ``progress(info: StepInfo) -> bool``, called after each step; returning ``False``
        cancels the solve cleanly (the results stored so far remain valid).
    built : BuiltGeometry, keyword-only, optional
        The build the mesh was made from. When given, the model is validated first and
        its selections are resolved against it. Without it the selections' stored tags
        are used, which are current after :func:`build`, and only the checks that need no
        built geometry run (``validate_model``).
    path : str or Path, keyword-only, optional
        Results file to write. By default a file named after the model in the system's
        temporary folder; use :func:`results_path` to store it beside a model file.
    restart : bool, keyword-only
        Continue the transient run stored in ``path`` from its last stored step to the
        (later) end time of the model, adding the new steps to that file. The mesh must
        be the one the run was started on.

    Returns
    -------
    Results

    Raises
    ------
    ModelError
        If validation finds errors, or the run in ``path`` cannot be continued.
    ConvergenceError, SolverError
        If the solution fails.
    """
    ensure_ids(model)
    issues = validate(model, built, mesh) if built is not None else validate_model(model, mesh)
    for issue in issues:
        if issue.severity == "warning":
            log.warning("%s %s: %s", issue.kind, issue.name, issue.message)
    raise_if_errors(issues)
    problem = compile_problem(model, built, mesh)
    problem.cache["validation_issues"] = [
        {
            "severity": i.severity, "code": i.code,
            "kind": i.kind, "name": i.name, "message": i.message,
        }
        for i in issues
    ]
    rb = readback_assignments(problem)
    problem.cache["readback"] = rb
    if model.expectations:
        rb_report = evaluate_readback(rb, model.expectations, strict=model.strict)
        rb_findings = rb_report["findings"]
        problem.cache["readback_report"] = rb_report
        problem.cache["readback_findings"] = rb_findings
        rb_errors = [f for f in rb_findings if f.get("severity") == "error"]
        if rb_errors:
            text = "\n".join(f"- {f['message']}" for f in rb_errors)
            raise ModelError(f"compiled assignment readback failed:\n{text}")
    if restart:
        if path is None:
            raise ModelError("restart needs the path of the results file to continue")
        if model.solution.kind != "transient":
            raise ModelError("only a transient analysis can be continued")
        run_transient(problem, path, progress, restart=True)
        return Results(path)
    if path is None:
        folder = Path(tempfile.mkdtemp(prefix="thermalfea-"))
        path = folder / f"{_safe_file_stem(model.name)}.tfea.h5"
    elif archive_previous:
        archive_results(path)
    if model.solution.kind == "steady":
        run_steady(problem, path, progress)
    else:
        run_transient(problem, path, progress)
    return Results(path)


def plot_contour(
    results: Results,
    step: int = -1,
    field: str = "T",
    path: str | Path | None = None,
    **options: object,
) -> Figure:
    """Contour plot of a field; see :func:`thermalfea.post.plots.contour` for the options.

    Parameters
    ----------
    results : Results
    step : int
        Stored step; negative counts from the end.
    field : str
        ``T``, ``qx``, ``qy``, ``qmag``, ``gradx``, ``grady`` or ``gradmag``.
    path : str or Path, optional
        Save the figure here.
    **options
        ``levels``, ``vmin``, ``vmax``, ``smooth``, ``show_mesh``, ``ax``.

    Returns
    -------
    matplotlib.figure.Figure
    """
    return plots.contour(results, step, field, path=path, **options)  # type: ignore[arg-type]


def plot_vectors(
    results: Results,
    step: int = -1,
    path: str | Path | None = None,
    **options: object,
) -> Figure:
    """Heat-flux arrow plot; see :func:`thermalfea.post.plots.vectors` for the options.

    Parameters
    ----------
    results : Results
    step : int
        Stored step; negative counts from the end.
    path : str or Path, optional
        Save the figure here.
    **options
        ``density``, ``scale``, ``ax``.

    Returns
    -------
    matplotlib.figure.Figure
    """
    return plots.vectors(results, step, path=path, **options)  # type: ignore[arg-type]


def plot_path(
    results: Results,
    polyline: Sequence[tuple[float, float]],
    step: int = -1,
    field: str = "T",
    path: str | Path | None = None,
    **options: object,
) -> Figure:
    """A field along a polyline; see :func:`thermalfea.post.plots.path`.

    Parameters
    ----------
    results : Results
    polyline : sequence of (x, y)
        Path vertices [m].
    step : int
        Stored step; negative counts from the end.
    field : str
        ``T``, ``qx``, ``qy``, ``qmag``, ``gradx``, ``grady`` or ``gradmag``.
    path : str or Path, optional
        Save the figure here.
    **options
        ``n`` (sample points), ``ax``.

    Returns
    -------
    matplotlib.figure.Figure
    """
    return plots.path(  # type: ignore[arg-type]
        results, polyline, step=step, field=field, path=path, **options
    )


def plot_history(
    results: Results,
    points: Sequence[tuple[float, float]] | None = None,
    nodes: Sequence[int] | None = None,
    path: str | Path | None = None,
    **options: object,
) -> Figure:
    """Temperature history at some nodes; see :func:`thermalfea.post.plots.history`.

    Parameters
    ----------
    results : Results
    points : sequence of (x, y), optional
        Positions [m], each plotted at its nearest node.
    nodes : sequence of int, optional
        Node indices. Give exactly one of ``points`` and ``nodes``.
    path : str or Path, optional
        Save the figure here.
    **options
        ``ax``.

    Returns
    -------
    matplotlib.figure.Figure
    """
    return plots.history(  # type: ignore[arg-type]
        results, points=points, nodes=nodes, path=path, **options
    )


def summary(results: Results, step: int = -1) -> str:
    """Text summary of one stored step; see :func:`thermalfea.post.summary.text_summary`.

    Parameters
    ----------
    results : Results
    step : int
        Stored step; negative counts from the end (default the last).

    Returns
    -------
    str

    Raises
    ------
    ModelError
        If the step is out of range.
    """
    return text_summary(results, step)


def export_csv(
    results: Results, path: str | Path, steps: Sequence[int] | None = None
) -> Path:
    """Write nodal temperature and heat flux (SI) to CSV; see :func:`post.export.nodal_csv`.

    Parameters
    ----------
    results : Results
    path : str or Path
        File to write.
    steps : sequence of int, optional
        Stored steps; default all.

    Returns
    -------
    Path
    """
    return export.nodal_csv(results, path, steps)


def export_vtu(
    results: Results,
    folder: str | Path,
    name: str = "results",
    steps: Sequence[int] | None = None,
) -> Path:
    """Write VTU files and a ``.pvd`` index; see :func:`post.export.vtu`.

    Parameters
    ----------
    results : Results
    folder : str or Path
        Folder to write into (created if missing).
    name : str
        Base name of the files.
    steps : sequence of int, optional
        Stored steps; default all.

    Returns
    -------
    Path
        The ``.pvd`` file.
    """
    return export.vtu(results, folder, name, steps)


def export_animation(
    results: Results, path: str | Path, field: str = "T", **options: object
) -> Path:
    """Animate a contour plot to GIF or MP4; see :func:`post.export.animation`.

    Parameters
    ----------
    results : Results
    path : str or Path
        ``.gif`` or ``.mp4`` file to write.
    field : str
        Contour field.
    **options
        ``steps``, ``fps``, ``dpi`` and the contour options.

    Returns
    -------
    Path
    """
    return export.animation(results, path, field=field, **options)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------- convection


def htc(
    correlation: str,
    fluid: str | Fluid | None,
    T_surface: float,
    T_inf: float,
    **inputs: Any,
) -> HtcResult:
    """Heat-transfer coefficient of one correlation at single values; see
    :func:`thermalfea.convection.calculator.htc`.

    Parameters
    ----------
    correlation : str
        Correlation ID, one of ``thermalfea.convection.correlations.CORRELATIONS``.
    fluid : str or Fluid or None
        Library fluid name or a Fluid object; not needed for ``power_law``.
    T_surface, T_inf : float
        Wall and fluid temperatures [K], both above 0.
    **inputs
        ``length`` [m] (A_s/P for the horizontal plates), ``velocity`` [m/s],
        ``theta_deg`` [deg], ``S`` [m] (plate spacing, vertical channels),
        ``W``, ``H``, ``x_r`` [m] (``slot_jet``), ``D``, ``H``, ``r_r`` [m] (``round_jet``);
        the jets take no ``length``; ``face_direction``
        (``"up"``/``"down"``), ``x`` [m] (``plate_forced_local``), ``C`` and ``n``
        (``power_law``), ``multiplier`` (default 1.0), and for ``duct_internal``:
        ``mass_flow`` [kg/s], ``area`` [m^2], ``wetted_perimeter`` [m], ``cross_section``,
        ``diameter_ratio`` (annulus sections), ``wall``, ``option``.

    Returns
    -------
    HtcResult

    Raises
    ------
    ModelError
    """
    return calculator.htc(correlation, fluid, T_surface, T_inf, **inputs)
