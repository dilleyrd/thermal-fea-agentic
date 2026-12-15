"""Validation of a model before solving (Data §8).

``validate(model, built, mesh)`` returns a list of :class:`Issue` records. Errors block
the solve; warnings do not. Each issue names the object it concerns so the GUI can select
it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import numpy as np

from ..core.errors import ModelError
from ..core.forms import form_for
from ..core.functions import Constant, Function, Table
from ..core.mesh import Mesh
from ..materials import library
from ..materials.material import Material
from .bcs import (
    Convection,
    CorrelationConvection,
    FixedTemperature,
    HeatFlow,
    HeatPower,
    RadiationAmbient,
    Stream,
    diameter_ratio_problem,
    inclination_problem,
    power_law_problem,
)
from .model import Model
from .selections import StaleSelectionError, resolve
from .vocabulary import entity_word

if TYPE_CHECKING:  # the builder imports gmsh; this module must not (Plan §3)
    from ..geometry.builder import BuiltGeometry

log = logging.getLogger(__name__)

#: The user power law h = C |dT|^n needs no fluid properties.
NO_FLUID = "power_law"
INCLINED = "inclined_natural"
AXIS_TOL = 1e-9  # axisymmetric: nodes may lie this fraction of L left of the axis
SURFACE_DIM, CURVE_DIM, POINT_DIM = 2, 1, 0
_INTERFACE_SIDES = 2


@dataclass(frozen=True)
class Issue:
    """One finding of the validation.

    Attributes
    ----------
    severity : {"error", "warning"}
        Errors block the solve.
    code : str
        Stable identifier of the check, e.g. ``"stale-selection"``.
    message : str
        Explanation for the user.
    kind : str
        Kind of the object concerned: ``"model"``, ``"selection"``, ``"region"``,
        ``"material"``, ``"bc"``, ``"stream"``, ``"contact"``, ``"mesh"``, ``"solution"``.
    name : str
        Name of that object (empty for the model as a whole).
    """

    severity: Literal["error", "warning"]
    code: str
    message: str
    kind: str = "model"
    name: str = ""
    stage: str = "model"
    subject_ids: tuple[str, ...] = ()
    observed: Any = None
    expected: Any = None
    unit: str | None = None
    guidance: str = ""
    pending: bool = False


def errors(issues: Iterable[Issue]) -> list[Issue]:
    """Return the issues that block the solve."""
    return [i for i in issues if i.severity == "error"]


def raise_if_errors(issues: Iterable[Issue]) -> None:
    """Raise :class:`ModelError` listing every error, if there is any."""
    found = errors(issues)
    if found:
        text = "\n".join(f"- {i.message}" for i in found)
        raise ModelError(f"the model has {len(found)} error(s):\n{text}")


# ---------------------------------------------------------------------------- helpers


#: Where a located value is evaluated: points [m] as an (n, 2) array, ``None`` if unknown.
Locator = Callable[["Iterable[str] | None"], "np.ndarray | None"]


def _sample_times(model: Model, fn: Function, over_run: bool) -> list[float]:
    """Times at which a function is evaluated (Q28.5, Q29).

    A function without time dependence is sampled at t = 0. A steady model uses the steady
    time. A transient model uses the function's breakpoints inside [0, end_time] plus the
    start and the end; an expression of t exposes no breakpoints, so it is sampled at t = 0
    and at end_time only.
    """
    from ..solver.steady import STEADY_TIME  # lazy: keep the model layer light

    if not fn.depends_on_time or not over_run:
        return [0.0]
    if model.solution.kind != "transient":
        return [STEADY_TIME]
    end = float(model.solution.end_time)
    if not end > 0.0:
        return [0.0]
    inside = [float(b) for b in fn.breakpoints() if 0.0 <= b <= end]
    return sorted({0.0, end, *inside})


def _sample(
    fn: Function | None,
    points: np.ndarray | None = None,
    times: Iterable[float] = (0.0,),
) -> list[float] | None:
    """Smallest and largest value of a function over the sample points and times.

    Returns ``None`` (unknown) if the function depends on temperature, or if it depends on
    position and no points are available. Otherwise one value if the extremes coincide,
    else ``[min, max]``.
    """
    if fn is None or fn.depends_on_T:
        return None
    x: np.ndarray | float = 0.0
    y: np.ndarray | float = 0.0
    if fn.depends_on_position:
        if points is None or len(points) == 0:
            return None
        x, y = points[:, 0], points[:, 1]
    values = np.concatenate([np.asarray(fn(t=t, x=x, y=y), dtype=float).ravel() for t in times])
    lo, hi = float(np.min(values)), float(np.max(values))
    return [lo] if lo == hi else [lo, hi]


def _values(fn: Function, lo: float, hi: float) -> list[float]:
    """Values of a property sampled over the temperature range [lo, hi]."""
    if isinstance(fn, Table) and fn.variable == "T":
        inside = [y for x, y in zip(fn.xs, fn.ys, strict=True) if lo <= x <= hi]
        return [*inside, float(fn(T=lo)), float(fn(T=hi))]
    return [float(v) for v in np.asarray(fn(T=np.linspace(lo, hi, 11))).ravel()]


def _extremes(fn: Function, lo: float, hi: float) -> tuple[float, float]:
    """Smallest and largest value of a property over the temperature range [lo, hi].

    ``(nan, nan)`` when some sampled value is not finite (``min`` alone would ignore a NaN
    depending on its position).
    """
    values = _values(fn, lo, hi)
    if not all(np.isfinite(values)):
        return float("nan"), float("nan")
    return min(values), max(values)


def _fluid_known(name: object) -> bool:
    """True when the library knows the fluid, whatever the case of its name."""
    try:
        library.fluid(name)  # type: ignore[arg-type]
    except (ModelError, AttributeError):
        return False
    return True


def _selection_dims(bc: object) -> tuple[int, ...]:
    """Geometry dimensions the selection of a load may have, from its registered form."""
    try:
        spec = form_for(type(bc))
    except ModelError:
        return (POINT_DIM, CURVE_DIM, SURFACE_DIM)
    for field in spec.fields:
        if field.name == "selection" and field.selection_dims:
            return tuple(field.selection_dims)
    return (POINT_DIM, CURVE_DIM, SURFACE_DIM)


def _known_temperatures(
    model: Model, locate: Locator | None = None
) -> list[tuple[float, str, str]]:
    """Temperatures the model states explicitly: (value [K], kind, name).

    ``locate(selection names)`` gives the points a load applies to (``None`` names: the
    whole domain). A varying value contributes its smallest and its largest value.
    """
    where: Locator = locate or (lambda _names: None)
    found: list[tuple[float, str, str]] = []

    def add(fn: Function | None, names: Iterable[str] | None, kind: str, name: str,
            over_run: bool = True) -> None:
        if fn is None or fn.depends_on_T:
            return
        values = _sample(fn, where(names), _sample_times(model, fn, over_run))
        found.extend((v, kind, name) for v in values or [])

    for bc in model.bcs:
        if not bc.active:
            continue
        for attr in ("T", "T_inf"):
            if hasattr(bc, attr):
                add(getattr(bc, attr), [bc.selection], "bc", bc.name)
    for stream in model.streams:
        add(stream.T_inlet, list(stream.walls), "stream", stream.name)
    for enclosure in model.enclosures:
        add(enclosure.T_ambient, [s.selection for s in enclosure.surfaces], "enclosure",
            enclosure.name)
    ic = model.initial_condition
    if model.solution.kind == "transient":
        if ic.kind in ("uniform", "expression"):
            add(ic.value, None, "model", "initial condition", over_run=False)
        for region, value in (ic.per_region or {}).items():
            found.append((float(value), "model", f"initial condition of {region}"))
    return found


class _Checker:
    def __init__(
        self,
        model: Model,
        built: BuiltGeometry | None,
        mesh: Mesh | None,
        *,
        revision: int | None = None,
    ) -> None:
        self.model, self.built, self.mesh = model, built, mesh
        self.revision = revision
        self.issues: list[Issue] = []
        self.tags: dict[str, list[int]] = {}

    def error(
        self,
        code: str,
        message: str,
        kind: str = "model",
        name: str = "",
        **extra: Any,
    ) -> None:
        self.issues.append(Issue("error", code, message, kind, name, **extra))

    def warning(
        self,
        code: str,
        message: str,
        kind: str = "model",
        name: str = "",
        **extra: Any,
    ) -> None:
        self.issues.append(Issue("warning", code, message, kind, name, **extra))

    # --------------------------------------------------------------------- selections

    def selections(self) -> None:
        """No stale selection; resolve recipes/expectations and remember current tags."""
        if self.built is None:
            return
        model = self.model
        has_recipes = bool(model.attributes) or any(
            sel.recipe or sel.expectations for sel in model.selections.values()
        )
        if has_recipes:
            from .recipes import resolve_case

            try:
                resolution = resolve_case(model, self.built, self.mesh, apply=False)
            except ModelError as exc:
                self.error("selection-cycle", str(exc), "selection", "")
                return
            for name, rec in resolution.selections.items():
                if rec["state"] == "resolved":
                    self.tags[name] = list(rec["tags"])
            for issue in resolution.issues:
                sev = issue.get("severity", "error")
                code = str(issue.get("code", "selection-error"))
                msg = str(issue.get("message", ""))
                kind = str(issue.get("kind", "selection"))
                name = str(issue.get("name", ""))
                if sev == "warning":
                    self.warning(code, msg, kind, name)
                else:
                    self.error(code, msg, kind, name)
            return
        for name, selection in model.selections.items():
            try:
                self.tags[name] = resolve(selection, self.built)
            except StaleSelectionError as exc:
                self.error("stale-selection", str(exc), "selection", name)

    def _use(self, name: str, dims: tuple[int, ...], kind: str, owner: str) -> list[int] | None:
        """Tags of a selection used by ``owner``, reporting unknown or wrong ones."""
        who = "part" if kind == "region" else kind  # the word the user reads (C9)
        selection = self.model.selections.get(name)
        if selection is None:
            self.error("unknown-selection", f"{who} {owner!r} refers to unknown selection "
                       f"{name!r}", kind, owner)
            return None
        if selection.dim not in dims:
            wanted = " or ".join(entity_word(d, self.model, plural=True) for d in dims)
            self.error("wrong-selection", f"{who} {owner!r} needs a selection of {wanted}, "
                       f"but {name!r} is not", kind, owner)
            return None
        tags = self.tags.get(name)  # None when stale (already reported) or not built
        if tags is not None and not tags:
            self.error("empty-selection", f"{who} {owner!r} uses selection {name!r}, which "
                       "contains no geometry", kind, owner)
        return tags

    # -------------------------------------------------------------------------- parts

    def parts(self) -> None:
        """Check flat part ownership, containment, overlap and empty drafts (F01)."""
        model = self.model
        if not model.parts:
            return
        by_id = {p.uid: p for p in model.parts}
        domain_owners: dict[int, list[tuple[str, bool]]] = {}
        selection_owners: dict[str, list[str]] = {}
        part_tags: dict[str, set[int]] = {}
        for part in model.parts:
            if part.linked:
                owned_tags = set()
                for sel_name in part.selections:
                    tags = self.tags.get(sel_name)
                    if tags is not None:
                        owned_tags.update(tags)
                part_tags[part.uid] = owned_tags
                for tag in sorted(owned_tags):
                    domain_owners.setdefault(tag, []).append((part.name, True))
                continue
            if not part.selections:
                self.warning(
                    "draft-part",
                    f"part {part.name!r} has no assigned domains (incomplete draft)",
                    "part",
                    part.name,
                )
                part_tags[part.uid] = set()
                continue
            owned_tags = set()
            for sel_name in part.selections:
                selection_owners.setdefault(sel_name, []).append(part.name)
                tags = self._use(sel_name, (SURFACE_DIM,), "part", part.name)
                if tags is not None:
                    owned_tags.update(tags)
            part_tags[part.uid] = owned_tags
            for tag in sorted(owned_tags):
                domain_owners.setdefault(tag, []).append((part.name, False))
        if self.built is not None:
            for tag, entries in domain_owners.items():
                if len(entries) > 1 and any(not linked for _, linked in entries):
                    names = [name for name, _ in entries]
                    self.error(
                        "part-overlap",
                        f"domain {tag} is owned by more than one part: "
                        f"{', '.join(map(repr, names))}",
                        "part",
                        names[-1],
                    )
        else:
            for sel_name, names in selection_owners.items():
                if len(names) > 1:
                    self.error(
                        "part-overlap",
                        f"domain selection {sel_name!r} is owned by more than one part: "
                        f"{', '.join(map(repr, names))}",
                        "part",
                        names[-1],
                    )
        for region in model.regions:
            if not region.part_id:
                continue
            owner = by_id.get(region.part_id)
            if owner is None:
                self.error(
                    "unknown-part",
                    f"region {region.selection!r} refers to unknown part {region.part_id!r}",
                    "region",
                    region.selection,
                )
                continue
            if self.built is not None:
                rtags = set(self.tags.get(region.selection, ()))
                if rtags and not rtags <= part_tags.get(owner.uid, set()):
                    self.error(
                        "region-outside-part",
                        f"region {region.selection!r} includes domains not owned by part "
                        f"{owner.name!r}",
                        "region",
                        region.selection,
                    )
            elif region.selection not in owner.selections:
                self.error(
                    "region-outside-part",
                    f"region {region.selection!r} is not listed in part {owner.name!r}",
                    "region",
                    region.selection,
                )

    # ------------------------------------------------------------------------ regions

    def regions(self) -> None:
        """Every surface has exactly one part assignment; materials and fluids exist."""
        model = self.model
        owners: dict[int, list[str]] = (
            {tag: [] for tag in self.built.surfaces} if self.built is not None else {}
        )
        for region in model.regions:
            tags = self._use(region.selection, (SURFACE_DIM,), "region", region.selection)
            for tag in tags or []:
                owners.setdefault(tag, []).append(region.selection)
            if region.material not in model.materials:
                self.error("missing-material", f"part {region.selection!r} uses material "
                           f"{region.material!r}, which is not in the model",
                           "region", region.selection)
            if model.analysis == "planar" and not region.thickness > 0.0:
                self.error("bad-thickness", f"part {region.selection!r} has a non-positive "
                           "thickness", "region", region.selection)
        for tag, names in owners.items():
            assert self.built is not None
            centre = self.built.surfaces[tag].center
            where = f"the area {tag} (centre {centre[0]:.4g}, {centre[1]:.4g})"
            if not names:
                self.error("no-region", f"{where} has no part assignment (no material)",
                           "region", "")
            elif len(names) > 1:
                self.error("multiple-regions", f"{where} is assigned by more than one part: "
                           f"{', '.join(map(repr, names))}", "region", names[-1])

        for bc in model.bcs:
            needs_fluid = isinstance(bc, CorrelationConvection) and bc.correlation != NO_FLUID
            # an empty fluid is reported as "empty-fluid" (bc_values), not as unknown here
            if needs_fluid and bc.active and bc.fluid and not _fluid_known(bc.fluid):
                self.error("missing-fluid", f"boundary condition {bc.name!r} uses unknown "
                           f"fluid {bc.fluid!r}", "bc", bc.name)
        for stream in model.streams:
            if not _fluid_known(stream.fluid):
                self.error("missing-fluid", f"stream {stream.name!r} uses unknown fluid "
                           f"{stream.fluid!r}", "stream", stream.name)
            message = diameter_ratio_problem(stream)
            if message:
                self.error("stream-diameter-ratio", f"stream {stream.name!r}: {message}",
                           "stream", stream.name)

    # ------------------------------------------------------------ boundary conditions

    def boundary_conditions(self) -> None:
        """Selections of the BCs; no curve carries two fixed temperatures; unique names."""
        fixed_on: dict[int, list[str]] = {}
        names = [bc.name for bc in self.model.bcs]
        for name in sorted({n for n in names if names.count(n) > 1}):
            self.error("duplicate-name", f"more than one boundary condition is called "
                       f"{name!r}", "bc", name)
        for bc in self.model.bcs:
            if not bc.active:
                continue
            is_fixed = isinstance(bc, FixedTemperature)
            tags = self._use(bc.selection, _selection_dims(bc), "boundary condition", bc.name)
            selection = self.model.selections.get(bc.selection)
            if is_fixed and tags and selection is not None and selection.dim == CURVE_DIM:
                for tag in tags:
                    fixed_on.setdefault(tag, []).append(bc.name)
        for tag, names in fixed_on.items():
            if len(names) > 1:
                self.error("double-fixed-temperature", f"boundary {tag} carries more than one "
                           f"fixed temperature: {', '.join(map(repr, names))}", "bc", names[-1])

    def bc_values(self) -> None:
        """Values of the loads: total loads, correlation inputs, velocity."""
        model = self.model
        for bc in model.bcs:
            if not bc.active:
                continue
            if isinstance(bc, HeatFlow) and self.built is not None and model.axisymmetric:
                btags = self.tags.get(bc.selection, [])
                if btags and self.built.topology.boundaries:
                    by_tag = {e.tag: e for e in self.built.topology.boundaries}
                    total_area = sum(
                        by_tag[t].measure * 2.0 * float(np.pi) * by_tag[t].center[0]
                        for t in btags
                        if t in by_tag
                    )
                    if total_area <= 1e-15:
                        vals = _sample(bc.P, None, _sample_times(model, bc.P, True))
                        if vals is None or any(abs(v) > 0.0 for v in vals):
                            self.error(
                                "zero-area-total-load",
                                f"boundary condition {bc.name!r}: nonzero total heat flow "
                                "cannot be distributed over a zero-area axis boundary",
                                "bc",
                                bc.name,
                            )
            if isinstance(bc, (HeatPower, HeatFlow)) and bc.P.depends_on_position:
                what, instead = (
                    ("power", "Heat Generation") if isinstance(bc, HeatPower)
                    else ("heat flow", "Heat Flux")
                )
                self.error("position-dependent-total", f"boundary condition {bc.name!r}: a "
                           f"total {what} is spread uniformly, so it may depend on time only; "
                           f"use {instead} for a value that varies with position", "bc", bc.name)
            if isinstance(bc, (CorrelationConvection, RadiationAmbient)):
                self._unset_values(bc)
            if not isinstance(bc, CorrelationConvection):
                continue
            if bc.correlation == INCLINED and "theta_deg" in bc.params:
                message = inclination_problem(bc.params["theta_deg"])
                if message:
                    self.error("bad-inclination", f"boundary condition {bc.name!r}: {message}",
                               "bc", bc.name)
            if bc.correlation == NO_FLUID and "C" in bc.params and "n" in bc.params:
                message = power_law_problem(bc.params["C"], bc.params["n"])
                if message:
                    self.error("bad-power-law", f"boundary condition {bc.name!r}: {message}",
                               "bc", bc.name)
            if bc.velocity is not None:
                values = _sample(bc.velocity, self.points_of([bc.selection]),
                                 _sample_times(model, bc.velocity, True))
                if values is not None and not values[0] >= 0.0:
                    self.error("negative-velocity", f"boundary condition {bc.name!r}: the "
                               f"velocity must not be negative; got {values[0]:g} m/s",
                               "bc", bc.name)

    def _unset_values(self, bc: CorrelationConvection | RadiationAmbient) -> None:
        """Blank or zero inputs a new load can be left with (Q26.4(d), Q27.2).

        Errors for an empty correlation or fluid (the fluid is not needed by the user power
        law); warnings for an ambient temperature or an emissivity that is the constant 0.
        """
        who = f"boundary condition {bc.name!r}"
        if isinstance(bc, CorrelationConvection):
            if not bc.correlation:
                self.error("empty-correlation", f"{who} has no correlation; choose one",
                           "bc", bc.name)
            if bc.correlation != NO_FLUID and not bc.fluid:
                self.error("empty-fluid", f"{who} has no fluid; choose one", "bc", bc.name)
        if isinstance(bc.T_inf, Constant) and bc.T_inf.value == 0.0:
            self.warning("zero-ambient", f"{who} has an ambient temperature of 0 K; was it "
                         "left unset?", "bc", bc.name)
        if isinstance(bc, RadiationAmbient) and (
            isinstance(bc.emissivity, Constant) and bc.emissivity.value == 0.0
        ):
            self.warning("zero-emissivity", f"{who} has an emissivity of 0, so it radiates "
                         "nothing; was it left unset?", "bc", bc.name)

    def temperature_reference(self) -> None:
        """A steady analysis needs something that fixes the temperature level."""
        model = self.model
        if model.solution.kind != "steady":
            return
        reference = (FixedTemperature, Convection, CorrelationConvection, RadiationAmbient)
        # an in-plane stream fixes its inlet; a through-plane stream is convection to its bulk
        has = any(bc.active and isinstance(bc, reference) for bc in model.bcs) or bool(
            model.streams
        )
        if not has:
            self.error("no-temperature-reference", "a steady analysis needs at least one "
                       "temperature reference (a fixed temperature, convection, radiation or "
                       "a stream); without one the temperature level is undetermined")

    def points_of(self, names: Iterable[str] | None) -> np.ndarray | None:
        """Points [m] of the selections (``None``: the whole domain), or ``None`` if unknown.

        Mesh nodes of the curves (or of the whole mesh) when the mesh is given, else the
        sampled curve polylines or the geometric points themselves. Only points that lie
        on the entities are used: a surface, or the whole domain without a mesh, has no
        such points here and is unknown (Q28.5), because the corners of a bounding box can
        lie outside the shape and give a temperature that does not occur.
        """
        built, mesh = self.built, self.mesh
        if names is None:
            return np.asarray(mesh.nodes)[:, :2] if mesh is not None else None
        chunks: list[np.ndarray] = []
        for name in names:
            selection = self.model.selections.get(name)
            tags = self.tags.get(name)
            if selection is None or not tags:
                return None
            if mesh is not None and selection.dim == CURVE_DIM:
                for block in mesh.facets_on(tags):
                    chunks.append(np.asarray(mesh.nodes)[np.unique(block.conn), :2])
                continue
            assert built is not None  # tags exist only for a built model
            for tag in tags:
                if selection.dim == CURVE_DIM and tag in built.curve_polylines:
                    chunks.append(np.asarray(built.curve_polylines[tag])[:, :2])
                    continue
                fp = built.entities(selection.dim).get(tag)
                if selection.dim != POINT_DIM or fp is None:
                    return None  # no points on the entity itself: unknown
                chunks.append(np.asarray(fp.center[:2], dtype=float).reshape(1, 2))
        return np.vstack(chunks) if chunks else None

    def absolute_temperatures(self) -> list[tuple[float, str, str]]:
        """With radiation, every temperature must be absolute (> 0 K)."""
        model = self.model
        known = _known_temperatures(model, self.points_of)
        radiation = any(bc.active and isinstance(bc, RadiationAmbient) for bc in model.bcs) or bool(
            model.enclosures
        )
        if radiation:
            for value, kind, name in known:
                if value <= 0.0:
                    self.error("non-absolute-temperature", f"{name!r} has a temperature of "
                               f"{value:g} K. Radiation needs absolute temperatures; was a "
                               "value in degrees Celsius entered as kelvin?", kind, name)
        return known

    # ---------------------------------------------------------------------- materials

    def materials(self, known: list[tuple[float, str, str]]) -> None:
        """Transient: rho and cp positive, end time positive; tables cover the range."""
        model = self.model
        used = {r.material for r in model.regions if r.material in model.materials}
        temps = [v for v, _, _ in known if v > 0.0]
        lo, hi = (min(temps), max(temps)) if temps else (None, None)
        transient = model.solution.kind == "transient"
        if transient and not model.solution.end_time > 0.0:
            self.error("bad-end-time", "a transient analysis needs an end time greater than 0",
                       "solution", "")
        for name in sorted(used):
            material = model.materials[name]
            a, b = (lo, hi) if lo is not None else (300.0, 300.0)
            props = (("conductivity", material.k), ("second conductivity", material.k2),
                     ("density", material.rho), ("specific heat", material.cp))
            finite = True
            for label, fn in props:
                if fn is None:
                    continue
                if fn.depends_on_time or fn.depends_on_position:
                    self.error("material-not-temperature-only", f"material {name!r}: the "
                               f"{label} may depend on temperature only (it uses t, x or y)",
                               "material", name)
                if not all(np.isfinite(_values(fn, a, b))):
                    finite = False
                    self.error("non-finite-property", f"material {name!r} has a {label} that "
                               "is not finite (NaN or infinite) at some temperature",
                               "material", name)
            if not finite:
                continue
            if _extremes(material.k, a, b)[0] <= 0.0 or (
                material.k2 is not None and _extremes(material.k2, a, b)[0] <= 0.0
            ):
                self.error("bad-conductivity", f"material {name!r} has a conductivity that "
                           "is not positive", "material", name)
            if transient:
                for label, fn in (("density", material.rho), ("specific heat", material.cp)):
                    if _extremes(fn, a, b)[0] <= 0.0:
                        self.error("bad-capacity", f"material {name!r} has a {label} that is "
                                   "not positive; a transient analysis needs rho and cp > 0",
                                   "material", name)
            if lo is not None:
                self._table_range(material, lo, hi)

    def _table_range(self, material: Material, lo: float, hi: float) -> None:
        props = {"k": material.k, "k2": material.k2, "rho": material.rho, "cp": material.cp}
        for label, fn in props.items():
            if isinstance(fn, Table) and fn.variable == "T" and (
                fn.xs[0] > lo or fn.xs[-1] < hi
            ):
                outside = "held" if fn.extrapolate == "hold" else "extrapolated"
                self.warning("table-range", f"the {label} table of material "
                             f"{material.name!r} covers {fn.xs[0]:g} to {fn.xs[-1]:g} K, but "
                             f"the model's temperatures span {lo:g} to {hi:g} K; values "
                             f"outside the table are {outside}", "material", material.name)

    # ------------------------------------------------------------------- time stepping

    def time_stepping(self) -> None:
        """Step sizes and tolerances are positive (NaN is not).

        The time-step settings are read by the transient solver only, so they are checked
        for a transient analysis only; the nonlinear tolerances are used by both kinds.
        """
        s = self.model.solution
        if s.kind == "transient":
            if not s.dt_min > 0.0:
                self.error("bad-time-step", f"the smallest time step (dt_min) must be greater "
                           f"than 0; got {s.dt_min:g}", "solution", "")
            if s.initial_dt is not None and not s.initial_dt > 0.0:
                self.error("bad-time-step", f"the first time step (initial_dt) must be greater "
                           f"than 0; got {s.initial_dt:g}", "solution", "")
            if s.dt_max is not None:
                if not s.dt_max > 0.0:
                    self.error("bad-time-step", f"the largest time step (dt_max) must be greater "
                               f"than 0; got {s.dt_max:g}", "solution", "")
                elif s.dt_max < s.dt_min:
                    self.error("bad-time-step", f"the largest time step (dt_max = {s.dt_max:g} "
                               f"s) is below the smallest (dt_min = {s.dt_min:g} s)",
                               "solution", "")
            if not s.time_tol > 0.0:
                self.error("bad-time-step", f"the time-step tolerance (time_tol) must be greater "
                           f"than 0; got {s.time_tol:g}", "solution", "")
            if s.max_dT_per_step is not None and not s.max_dT_per_step > 0.0:
                self.error("bad-time-step", f"the largest temperature change per step "
                           f"(max_dT_per_step) must be greater than 0; got "
                           f"{s.max_dT_per_step:g}", "solution", "")
        for name in ("rtol", "ttol"):
            value = getattr(s, name)
            if not value > 0.0:
                self.error("bad-tolerance", f"the nonlinear tolerance {name} must be greater "
                           f"than 0; got {value:g}", "solution", "")

    # ----------------------------------------------------------------- mesh, contacts

    def axis(self) -> None:
        """Axisymmetric: no node left of the axis."""
        if self.mesh is None or not self.model.axisymmetric:
            return
        if self.built is not None:
            diagonal = self.built.diagonal
        else:
            nodes = np.asarray(self.mesh.nodes)[:, :2]
            diagonal = float(np.linalg.norm(nodes.max(axis=0) - nodes.min(axis=0)))
        limit = -AXIS_TOL * diagonal
        n = int(np.count_nonzero(self.mesh.nodes[:, 0] < limit))
        if n:
            self.error("negative-radius", f"{n} node(s) have a negative radius (x < 0). In an "
                       "axisymmetric model x is the radius; move the geometry to x >= 0",
                       "mesh", "")

    def contacts(self, known: list[tuple[float, str, str]]) -> None:
        """A contact boundary lies between two parts; its conductance is positive."""
        names = [c.name for c in self.model.contacts]
        for name in sorted({n for n in names if names.count(n) > 1}):
            self.error("duplicate-name", f"more than one contact is called {name!r}",
                       "contact", name)
        temps = [v for v, _, _ in known if v > 0.0]
        lo, hi = (min(temps), max(temps)) if temps else (300.0, 300.0)
        covered_curves: dict[int, list[str]] = {}
        for contact in self.model.contacts:
            tags = self._use(contact.selection, (CURVE_DIM,), "contact", contact.name)
            fn = contact.conductance
            if fn.depends_on_T:
                values: list[float] | None = _values(fn, lo, hi)
            else:
                values = _sample(fn, self.points_of([contact.selection]),
                                 _sample_times(self.model, fn, True))
            if values is not None and not (all(np.isfinite(values)) and min(values) > 0.0):
                self.error("bad-conductance", f"contact {contact.name!r} has a conductance "
                           "that is not positive and finite", "contact", contact.name)
            if self.built is None:
                continue
            for tag in tags or []:
                covered_curves.setdefault(int(tag), []).append(contact.name)
                n = len(self.built.curve_surfaces.get(tag, []))
                if n != _INTERFACE_SIDES:
                    self.error("contact-not-interface", f"contact {contact.name!r}: boundary "
                               f"{tag} borders {n} part(s); a contact must lie between "
                               "exactly two", "contact", contact.name)
        for tag, cnames in sorted(covered_curves.items()):
            if len(cnames) > 1:
                self.error(
                    "duplicate-contact",
                    f"boundary {tag} is covered by multiple contacts: "
                    f"{', '.join(map(repr, cnames))}",
                    "contact",
                    cnames[-1],
                    stage="interface",
                    subject_ids=(f"curve:{tag}",),
                )

    def audit_checks(self) -> None:
        """Engineering audit: Owner Decisions 1-3, contact sides, components & strict mode."""
        from .audit import coverage_audit, mesh_coverage_audit

        has_topology = self.built is not None and bool(
            self.built.topology.domains or self.built.topology.boundaries
        )
        if has_topology:
            audit = coverage_audit(self.model, self.built, self.mesh, revision=self.revision)
        elif self.mesh is not None and self.mesh.facets:
            if self.model.strict and any(
                sel.recipe or sel.expectations for sel in self.model.selections.values()
            ):
                self.error(
                    "strict-requires-build",
                    "strict mode with selection recipes or expectations requires built geometry; "
                    "pass built=api.build(model) to api.validate() or api.solve()",
                    "model",
                    self.model.name,
                    stage="audit",
                    guidance="Call api.build(model) and pass built=built to validate/solve.",
                )
            audit = mesh_coverage_audit(self.model, self.mesh, revision=self.revision)
        else:
            if self.model.strict:
                self.error(
                    "strict-requires-build",
                    "strict mode requires built geometry to audit exterior boundaries and "
                    "interfaces; pass built=api.build(model) to api.validate() or api.solve()",
                    "model",
                    self.model.name,
                    stage="audit",
                    guidance="Call api.build(model) and pass built=built to validate/solve.",
                )
            return
        interfaces = audit["interfaces"]

        # 1. Interface checks: unequal thickness (Decision 1), contact side pairs, strict continuity
        for iface in interfaces["interfaces"]:
            curve = iface["curve"]
            sides = iface["sides"]
            if iface["treatment"] == "contact" and iface["contacts"]:
                c_meta = iface["contacts"][0]
                cname = c_meta["name"]
                declared = c_meta["sides"]
                actual_parts = [s["part_id"] for s in sides if s["part_id"]]
                if declared:
                    if len(declared) != 2 or set(declared) != set(actual_parts):
                        self.error(
                            "contact-wrong-sides",
                            f"contact {cname!r} on curve {curve} declares sides {declared}, "
                            f"but adjacent parts are {actual_parts}",
                            "contact",
                            cname,
                            stage="interface",
                            subject_ids=(f"curve:{curve}",),
                            observed=actual_parts,
                            expected=declared,
                        )
                if iface["unequal_thickness"]:
                    areas = [s["area"] for s in sides]
                    thicks = [s["thickness"] for s in sides]
                    lower_dom = min(s["domain"] for s in sides)
                    lower_side = next(s for s in sides if s["domain"] == lower_dom)
                    msg = (
                        f"contact {cname!r} on curve {curve} joins unequal planar thicknesses "
                        f"{thicks} m (side areas {areas} m^2); lower surface tag {lower_dom} "
                        f"(area {lower_side['area']} m^2) governs the contact integral and is "
                        "construction-order dependent"
                    )
                    if c_meta["legacy"] and not self.model.strict:
                        self.warning(
                            "legacy-unequal-thickness-contact",
                            msg,
                            "contact",
                            cname,
                            stage="interface",
                            subject_ids=(f"curve:{curve}",),
                            observed=areas,
                            unit="m^2",
                            guidance="Match planar thicknesses or redefine the interface.",
                        )
                    else:
                        self.error(
                            "unequal-thickness-contact",
                            msg,
                            "contact",
                            cname,
                            stage="interface",
                            subject_ids=(f"curve:{curve}",),
                            observed=areas,
                            unit="m^2",
                            guidance="Assign equal planar thicknesses on both sides of contact.",
                        )
            elif iface["treatment"] == "continuity":
                if iface["unequal_thickness"]:
                    areas = [s["area"] for s in sides]
                    self.warning(
                        "unequal-thickness-continuity",
                        f"shared boundary {curve} joins unequal planar thicknesses "
                        f"(side areas {areas} m^2); continuous weak form preserved",
                        "interface",
                        iface["subject"],
                        stage="interface",
                        subject_ids=(f"curve:{curve}",),
                        observed=areas,
                        unit="m^2",
                    )
                if (
                    self.model.strict
                    and iface["classification"] == "cross_part"
                    and not iface["reviewed"]
                ):
                    self.error(
                        "unreviewed-continuity",
                        f"strict mode: cross-part interface {iface['subject']} (curve {curve}) "
                        "uses implicit thermal continuity without a recorded review or contact",
                        "interface",
                        iface["subject"],
                        stage="interface",
                        subject_ids=(f"curve:{curve}",),
                        guidance="Define a Contact or record a scoped review exception.",
                    )

        # 2. Owner Decision 2: unexpected merges after fragmentation
        for merge in interfaces["unexpected_merges"]:
            msg = (
                f"unexpected merge during fragmentation: pre-fragment domains "
                f"{merge['before_tags']} from {merge['contributors']} collapsed into domain "
                f"{merge['tags']}"
            )
            if self.model.strict:
                self.error(
                    "unexpected-merge",
                    msg,
                    "geometry",
                    str(merge["tags"]),
                    stage="geometry",
                    observed=merge["contributors"],
                    guidance="Separate coincident geometry inputs or remove duplicate operations.",
                )
            else:
                self.warning(
                    "unexpected-merge",
                    msg,
                    "geometry",
                    str(merge["tags"]),
                    stage="geometry",
                    observed=merge["contributors"],
                )

        # 3. Owner Decision 3: conflicting FixedTemperature at shared vertices/DOFs
        for conflict in audit["conflicting_temperatures"]:
            dims = conflict.get("contributor_dims") or []
            if not self.model.strict and 0 in dims:
                continue  # ordinary mode allows a pinned point at the end of a fixed curve
            loc = (
                f"node {conflict['dof']}"
                if conflict["location_kind"] == "node"
                else f"vertex {conflict['vertex']}"
            )
            msg = (
                f"conflicting fixed temperatures at {loc} (t={conflict['time']:g} s): "
                f"{conflict['contributors']} prescribe {conflict['values_K']} K; "
                f"{conflict['winner']!r} takes precedence"
            )
            emit = self.error if self.model.strict else self.warning
            emit(
                "conflicting-fixed-temperature",
                msg,
                "bc",
                conflict["winner"],
                stage="mesh" if self.mesh is not None else "geometry",
                observed=conflict["values_K"],
                unit="K",
                guidance="Align boundary temperatures at the shared corner or split the boundary.",
            )

        # 4. F14 connected components: isolated steady component lacking temperature reference
        if self.model.solution.kind == "steady" and len(audit["components"]) > 1:
            for comp in audit["unanchored_components"]:
                self.error(
                    "unanchored-component",
                    f"isolated thermal component {comp['component']} (domains {comp['domains']}, "
                    f"parts {comp['parts']}) has no temperature reference in steady analysis",
                    "model",
                    f"component-{comp['component']}",
                    stage="audit",
                    observed=comp["domains"],
                    guidance="Add a temperature, convection, radiation or stream condition.",
                )

        # 5. F15 strict mode: block unclassified positive-area exteriors
        if self.model.strict:
            for ext in audit["uncovered_exteriors"]:
                if ext["reviewed"]:
                    continue
                area = ext["area"]
                if area is None or area > 0.0:
                    self.error(
                        "uncovered-exterior",
                        f"strict mode: positive-area exterior curve {ext['curve']} "
                        f"(part {ext['part_name']!r}, area {area} m^2) has implicit zero flux "
                        "without explicit insulation or review",
                        "boundary",
                        f"curve:{ext['curve']}",
                        stage="audit",
                        subject_ids=(f"curve:{ext['curve']}",),
                        observed=area,
                        unit="m^2",
                        guidance="Assign an explicit load, Adiabatic insulation, or review.",
                    )

    # ------------------------------------------------------------- streams and network

    def streams(self) -> None:
        """Streams: walls, geometry, multipliers, path, temperature-only inputs, mass flow."""
        model = self.model
        names = [s.name for s in model.streams]
        for name in sorted({n for n in names if names.count(n) > 1}):
            self.error("duplicate-name", f"more than one stream is called {name!r}",
                       "stream", name)
        on_network = {b.stream for b in model.network.branches if b.stream} if (
            model.network is not None
        ) else set()
        for stream in model.streams:
            who = f"stream {stream.name!r}"

            def bad(code: str, message: str, stream: Stream = stream, who: str = who) -> None:
                self.error(code, f"{who}: {message}", "stream", stream.name)

            for wall in stream.walls:
                self._use(wall, (CURVE_DIM,), "stream", stream.name)
            if not (np.isfinite(stream.flow_area) and stream.flow_area > 0.0
                    and np.isfinite(stream.wetted_perimeter) and stream.wetted_perimeter > 0.0):
                bad("bad-stream-geometry", "the flow area and the wetted perimeter must be "
                    "positive and finite")
            if not (np.isfinite(stream.h_multiplier) and stream.h_multiplier > 0.0):
                bad("bad-stream-multiplier", "h_multiplier must be positive")
            if not (np.isfinite(stream.roughness) and stream.roughness >= 0.0):
                bad("bad-stream-roughness", "the roughness must not be negative")
            if stream.n_cells is not None and not stream.n_cells >= 1:
                bad("bad-stream-cells", "n_cells must be at least 1 (or empty for one cell "
                    "per wall edge)")
            if stream.mode == "in_plane" and (not stream.path or len(stream.path) < 2):
                bad("bad-stream-path", "an in-plane stream needs a path of at least two points")
            if stream.T_inlet.depends_on_T:
                bad("stream-temperature-dependence", "the inlet temperature cannot depend on T")
            if stream.h_override is not None and stream.h_override.depends_on_T:
                bad("stream-temperature-dependence", "h_override may depend on time only")
            flow = stream.mass_flow
            if flow is not None and flow.depends_on_T:
                bad("stream-temperature-dependence", "the mass flow may depend on time only")
            elif flow is not None:
                values = _sample(flow, None, _sample_times(model, flow, True))
                if values is not None and not values[0] > 0.0:
                    bad("bad-mass-flow", f"the mass flow must be positive; got {values[0]:g} "
                        "kg/s (reverse the path for flow in the other direction)")
            elif stream.name not in on_network and not (
                stream.mode == "through_plane" and stream.h_override is not None
            ):
                bad("stream-no-mass-flow", "it has no mass flow: give one, or attach the "
                    "stream to a network branch")

    def network(self) -> None:
        """The flow network: the structural checks of the hydraulic solve."""
        net = self.model.network
        if net is None or not net.branches:
            return
        from ..flow.network import network_problems  # lazy: keeps the model layer light

        for ident, message in network_problems(net.nodes, net.branches, self.model.streams):
            self.error("bad-network", message, "network", ident)

    def initial_condition(self) -> None:
        """A transient analysis has a complete initial condition."""
        model = self.model
        if model.solution.kind != "transient":
            return
        ic = model.initial_condition
        who = "initial condition"

        def bad(message: str) -> None:
            self.error("bad-initial-condition", f"the {who}: {message}", "model", who)

        if ic.kind in ("uniform", "expression"):
            if ic.value is None:
                bad(f"'{ic.kind}' needs a value")
            elif ic.value.depends_on_T:
                bad("an initial temperature cannot depend on T")
        elif ic.kind == "per_region":
            if not ic.per_region:
                bad("'per_region' needs a temperature per part")
            else:
                regions = {r.selection for r in model.regions}
                for key, value in ic.per_region.items():
                    if key not in regions:
                        bad(f"'{key}' is not a part of the model")
                    if not np.isfinite(float(value)):
                        bad(f"the temperature of part '{key}' is not finite")
        elif not ic.results_path:
            bad("'from_results' needs a results file")


def not_implemented(model: Model) -> list[tuple[str, str, str]]:
    """Parts of a model that this version cannot solve: ``(kind, name, message)``.

    The model classes and the file format already hold surface-to-surface radiation
    enclosures (tasks M9) and phase change (task M10.2), but no solver term exists for
    them yet. Solving such a model would silently leave them out, so it is refused.
    """
    found: list[tuple[str, str, str]] = []
    for enclosure in model.enclosures:
        found.append((
            "enclosure", enclosure.name,
            f"enclosure {enclosure.name!r}: surface-to-surface radiation is not available "
            "in this version; remove the enclosure (radiation to ambient is available as a "
            "boundary condition)",
        ))
    used = {assignment.material for assignment in model.regions}
    for name in sorted(used):
        material = model.materials.get(name)
        if material is not None and material.phase_change is not None:
            found.append((
                "material", name,
                f"material {name!r} has a phase change, which is not available in this "
                "version; remove the phase change from the material",
            ))
    return found


def _run(check: _Checker) -> list[Issue]:
    """Run the checks in order; the ones that need a built geometry skip themselves."""
    for kind, name, message in not_implemented(check.model):
        check.error("not-implemented", message, kind, name)
    check.selections()
    check.parts()
    check.regions()
    check.boundary_conditions()
    check.bc_values()
    check.temperature_reference()
    known = check.absolute_temperatures()
    check.materials(known)
    check.time_stepping()
    check.streams()
    check.network()
    check.initial_condition()
    check.axis()
    check.contacts(known)
    check.audit_checks()
    for issue in check.issues:
        log.debug("validation %s [%s]: %s", issue.severity, issue.code, issue.message)
    return check.issues


def validate(
    model: Model,
    built: BuiltGeometry,
    mesh: Mesh | None = None,
    *,
    revision: int | None = None,
) -> list[Issue]:
    """Check a model before solving.

    Parameters
    ----------
    model : Model
    built : BuiltGeometry
        The current build of the model.
    mesh : Mesh, optional
        The mesh; checks that need it are skipped when it is ``None``.
    revision : int, optional
        Current document/edit revision for matching revision-scoped reviews.

    Returns
    -------
    list of Issue
        Errors (which block the solve) and warnings, in the order of the checks.
    """
    return _run(_Checker(model, built, mesh, revision=revision))


def validate_model(
    model: Model, mesh: Mesh | None = None, *, revision: int | None = None
) -> list[Issue]:
    """Checks that need only the model (and the mesh, if given): Data §8.

    When ``mesh`` is supplied, the mesh-backed engineering audit still checks unequal
    planar contact thicknesses, contact side pairs, and strict exterior/continuity
    coverage without touching the geometry kernel.
    """
    return _run(_Checker(model, None, mesh, revision=revision))
