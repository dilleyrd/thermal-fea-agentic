"""Engineering measurements and criteria evaluated on one stored run."""

from __future__ import annotations

import json
import math
import operator
from copy import deepcopy
from numbers import Integral, Real
from typing import Any, TypeVar

import h5py
import numpy as np
from numpy import ndarray

from ..core.errors import ModelError
from ..core.mesh import FacetBlock, Mesh
from ..core.registry import element
from ..core.units import UnitSettings, from_si, to_si, units_of
from ..model.bcs import BoundaryCondition, Contact, Stream
from ..model.model import Model
from ..model.selections import Selection
from ..model.serialize import from_json
from ..physics.batches import element_thickness
from ..physics.evaluate import interpolate
from ..physics.kernel import facet_geometry, gfactor
from .results import Results

_TEMPERATURE = {
    "min_temperature": ("nodal", "minimum"),
    "max_temperature": ("nodal", "maximum"),
    "mean_temperature": ("area_weighted", "area_weighted_mean"),
}
_COMPARISONS = {
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
    "==": operator.eq, "!=": operator.ne,
}
_ENERGY_SIGN = {
    "heat_in": "positive into the solid",
    "heat_out": "positive out of the solid",
    "net": "positive into the solid",
    "stored_rate": "positive for increasing stored energy",
    "imbalance": "net heat in minus the rate of stored energy increase",
    "relative_imbalance": "signed imbalance divided by heat throughput",
}
_REFERENCE_TYPES = ("analytical", "published", "measured", "calibrated", "regression")
_REGRESSION_WARNING = (
    "a regression against an earlier solve cannot establish agreement with physical measurements"
)
#: nodes this close to the extreme share it [K]: far below any solver tolerance, above round-off
_TIE_K = 1e-9
_OPTIONAL_META_KEYS = ("run_id", "case_id", "status", "associations", "run_manifest")
_Source = TypeVar("_Source", BoundaryCondition, Contact, Stream)


def _meta(results: Results, extra_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = dict(results.meta)
    missing = [key for key in _OPTIONAL_META_KEYS if key not in meta]
    if missing:
        with h5py.File(results.path, "r") as handle:
            attrs = handle["meta"].attrs
            for key in missing:
                if key in attrs:
                    raw = attrs[key]
                    meta[key] = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    if extra_meta:
        for key in _OPTIONAL_META_KEYS:
            if key not in meta and key in extra_meta:
                meta[key] = extra_meta[key]
    return meta


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value):
        raise ModelError(f"{label} must be a finite number")
    return float(value)


def _unit(quantity: str, requested: Any) -> tuple[str, str, UnitSettings]:
    offered = ("1",) if quantity == "dimensionless" else units_of(quantity)
    unit = offered[0] if requested is None else requested
    if unit not in offered:
        raise ModelError(f"unit {unit!r} is incompatible with {quantity.replace('_', ' ')}")
    settings = UnitSettings() if quantity == "dimensionless" else UnitSettings(**{quantity: unit})
    return unit, offered[0], settings


def _convert(value: float, quantity: str, settings: UnitSettings, *, inverse: bool) -> float:
    if quantity == "dimensionless":
        return value
    convert = to_si if inverse else from_si
    return _number(convert(value, quantity, settings), "converted value")


def _run(meta: dict[str, Any], expected: Any) -> str | None:
    actual = meta.get("run_id")
    if expected is not None and (
        not isinstance(expected, str) or not expected or actual != expected
    ):
        raise ModelError(f"requested run {expected!r} does not match stored run {actual!r}")
    return actual or None


def _step(
    results: Results, meta: dict[str, Any], request: dict, *, criterion: bool
) -> tuple[int, float]:
    times = results.times
    step, time = request.get("step"), request.get("time")
    if times.size == 0:
        raise ModelError("the run has no stored steps")
    if step is not None and time is not None:
        raise ModelError("give either a stored step or a time in seconds")
    if time is not None:
        t = _number(time, "time")
        matches = np.flatnonzero(times == t)
        if matches.size == 0:
            matches = np.flatnonzero(np.isclose(times, t, rtol=4 * np.finfo(float).eps, atol=0))
        if matches.size != 1:
            raise ModelError(f"time {t:g} s does not identify a unique stored step")
        step = int(matches[0])
    if step is None:
        if criterion and meta["settings"]["kind"] == "transient":
            raise ModelError("a transient criterion needs an explicit stored step or time")
        step = -1
    if (
        isinstance(step, bool)
        or not isinstance(step, Integral)
        or not -times.size <= step < times.size
    ):
        raise ModelError(f"step {step!r} is out of range for {times.size} stored step(s)")
    index = int(step % times.size)
    if not results.converged[index]:
        raise ModelError(f"stored step {index} did not converge")
    return index, _number(times[index], "stored time")


def _selection(model: Model | None, identifier: Any) -> Selection:
    matches = [] if model is None else [
        selection for name, selection in model.selections.items()
        if identifier and identifier in (name, selection.uid)
    ]
    if len(matches) != 1:
        raise ModelError(f"selection {identifier!r} does not identify a unique stored selection")
    return matches[0]


def _source(items: list[_Source], identifier: Any, kind: str) -> tuple[str, _Source | None]:
    if not isinstance(identifier, str) or not identifier:
        raise ModelError(f"a {kind} source name or uid is required")
    matches = [item for item in items if identifier in (item.name, item.uid)]
    if len(matches) > 1:
        raise ModelError(f"{kind} source {identifier!r} is ambiguous")
    return (matches[0].name, matches[0]) if matches else (identifier, None)


def _scope(model: Model | None, expected: str | None, requested: Any) -> Selection | None:
    actual = _selection(model, expected) if expected is not None else None
    if requested is not None:
        chosen = _selection(model, requested)
        if actual is None or (actual.dim, set(actual.tags)) != (chosen.dim, set(chosen.tags)):
            raise ModelError("subset heat integration is unavailable for a stored whole-load rate")
        return chosen
    return actual


def _segment_context(
    results: Results, meta: dict[str, Any], step: int
) -> tuple[str | None, Model | None, Any, bool, str | None]:
    """Return ``(model_hash, model, raw_associations, is_historical, warning)`` for ``step``.

    When ``step`` belongs to an earlier restart segment recorded in ``run_manifest["history"]``,
    resolves that segment's own model hash, model snapshot, and associations without
    substituting the later file-level model (CR-06).
    """
    raw_manifest = meta.get("run_manifest")
    if isinstance(raw_manifest, str) and raw_manifest:
        try:
            manifest = json.loads(raw_manifest)
        except ValueError:
            manifest = {}
    elif isinstance(raw_manifest, dict):
        manifest = raw_manifest
    else:
        manifest = {}

    history = manifest.get("history") if isinstance(manifest, dict) else None
    if isinstance(history, list):
        for seg in history:
            if not isinstance(seg, dict):
                continue
            rng = seg.get("step_range")
            if isinstance(rng, list) and len(rng) == 2 and int(rng[0]) <= step < int(rng[1]):
                seg_hash = seg.get("model_hash") or None
                seg_model_text = seg.get("model") or ""
                seg_model: Model | None = None
                warning: str | None = None
                if seg_model_text:
                    try:
                        seg_model = from_json(json.loads(seg_model_text))
                    except (ValueError, KeyError, ModelError):
                        seg_model = None
                        warning = (
                            "historical restart segment model snapshot could not be parsed; "
                            "later model was not substituted"
                        )
                else:
                    warning = (
                        "historical restart segment has no stored model snapshot; "
                        "later model was not substituted"
                    )
                raw_assoc = seg.get("associations")
                if not raw_assoc:
                    raw_assoc = None
                    if warning is None:
                        warning = (
                            "historical restart segment has no stored associations; "
                            "later associations were not substituted"
                        )
                return seg_hash, seg_model, raw_assoc, True, warning

    return meta.get("model_hash"), results.model, meta.get("associations"), False, None


def _owner_regions(results: Results, model: Model | None = None) -> dict[str, set[int]]:
    model = results.model if model is None else model
    if model is None or not model.parts:
        return {}
    by_selection = {}
    for region_id, region in results.problem.regions.items():
        by_selection.setdefault(region.name, set()).add(region_id)
    owners = {}
    for part in model.parts:
        selections = set(part.selections)
        names = {
            name for name, selection in model.selections.items()
            if name in selections or selection.uid and selection.uid in selections
        }
        names.update(region.selection for region in model.regions if region.part_id == part.uid)
        owners[part.uid] = set().union(*(by_selection.get(name, set()) for name in names))
    return owners


def _parent_regions(mesh: Mesh) -> ndarray:
    n_ids = 1 + max((int(block.elem_ids.max()) for block in mesh.blocks if block.elem_ids.size),
                    default=-1)
    parent = np.full(n_ids, -1, dtype=int)
    for block in mesh.blocks:
        parent[block.elem_ids] = block.region
    return parent


def _facet_key(coordinate_ids: ndarray, conn: ndarray) -> tuple[int, ...]:
    return tuple(sorted(coordinate_ids[conn].tolist()))


def _owner_facets(mesh: Mesh, facets: list[FacetBlock], region_ids: set[int]) -> list[FacetBlock]:
    """Recover the owner's connectivity, including its copy of opened contact facets."""
    _, coordinate_ids = np.unique(mesh.nodes, axis=0, return_inverse=True)
    coordinate_ids = coordinate_ids.reshape(-1)
    owner = []
    for fb in facets:
        keys = {_facet_key(coordinate_ids, conn): int(tag) for conn, tag in
                zip(fb.conn, fb.entity, strict=True)}
        nodes = np.unique(coordinate_ids[fb.conn])
        matched = {}
        for block in mesh.blocks:
            kind = element(block.etype)
            if kind.facet_type != fb.etype:
                continue
            eligible = np.isin(block.region, list(region_ids))
            conn = block.conn[eligible][:, kind.facets]
            conn = conn.reshape(-1, fb.conn.shape[1])
            parents = np.repeat(block.elem_ids[eligible], kind.facets.shape[0])
            possible = np.isin(coordinate_ids[conn], nodes).all(axis=1)
            for side, parent in zip(conn[possible], parents[possible], strict=True):
                key = _facet_key(coordinate_ids, side)
                if key in keys:
                    if key in matched:
                        raise ModelError(
                            "the selected wall has ambiguous facets on the requested side"
                        )
                    matched[key] = (side, keys[key], parent)
        if len(matched) != len(fb.conn):
            raise ModelError(
                "the selected wall has no complete facet support on the requested side"
            )
        if not matched:
            owner.append(
                FacetBlock(
                    fb.etype,
                    np.empty((0, fb.conn.shape[1]), dtype=fb.conn.dtype),
                    np.empty(0, dtype=fb.entity.dtype),
                    np.empty(0, dtype=fb.parent_elem.dtype),
                )
            )
            continue
        c, tags, parents = zip(*matched.values(), strict=True)
        owner.append(FacetBlock(fb.etype, np.asarray(c), np.asarray(tags), np.asarray(parents)))
    return owner


def _owners_for_regions(owners: dict[str, set[int]], ids: Any) -> list[str]:
    wanted = {int(region) for region in ids}
    return sorted(uid for uid, regions in owners.items() if regions & wanted)


def _temperature(
    results: Results,
    key: str,
    request: dict,
    step: int,
    evidence: dict,
    *,
    model: Model | None,
) -> float:
    mesh = results.mesh
    selected, side = request.get("selection"), request.get("side")
    selection = _selection(model, selected) if selected is not None else None
    if request.get("source") is not None:
        raise ModelError("nodal and wall temperatures use a selection rather than a source")
    mean = key == "mean_temperature"
    if mean and (selection is None or selection.dim != mesh.dim - 1):
        raise ModelError("an area-weighted temperature needs a wall selection")
    owners = _owner_regions(results, model)
    if side is not None and side not in owners:
        raise ModelError(f"unknown stored part side {side!r}")
    regions = owners.get(side, set())
    _set_selection(evidence, selection)
    if selection is not None and selection.dim == mesh.dim - 1:
        on_contact = any(
            set(selection.tags) & set(_selection(model, contact.selection).tags)
            for contact in model.contacts
        )
        if on_contact and side is None:
            raise ModelError("a temperature on an opened contact requires an explicit part side")
        facets = mesh.facets_on(selection.tags)
        if not facets or {int(tag) for fb in facets for tag in fb.entity} != set(selection.tags):
            raise ModelError(f"selection {selection.name!r} lacks stored facet support")
        if side is not None:
            facets = _owner_facets(mesh, facets, regions)
        parent = _parent_regions(mesh)
        _set_owners(
            evidence,
            _owners_for_regions(
                owners, np.concatenate([parent[fb.parent_elem] for fb in facets])
            ),
        )
        if mean:
            temperature = results.temperature(step)
            thickness = element_thickness(results.problem)
            area, total = 0.0, 0.0
            for fb in facets:
                geom = facet_geometry(fb, mesh.nodes)
                g = gfactor(geom.xgp, mesh.axisymmetric, thickness[fb.parent_elem, None], mesh.dim)
                weight = g * geom.dS
                area += float(weight.sum())
                total += float((interpolate(geom.N, temperature[fb.conn]) * weight).sum())
            if area <= 0.0:
                raise ModelError(f"selection {selection.name!r} has no positive physical wall area")
            evidence["area_si"] = area
            evidence["basis"] = "fe_mesh_facets"
            return total / area
        nodes = np.unique(np.concatenate([fb.conn.ravel() for fb in facets]))
    else:
        nodes = (
            np.arange(mesh.n_nodes)
            if selection is None
            else mesh.node_sets.get(selection.name, np.empty(0, dtype=int))
        )
        if side is not None:
            incident = (
                np.concatenate(
                    [
                        block.conn[np.isin(block.region, list(regions))].ravel()
                        for block in mesh.blocks
                    ]
                )
                if mesh.blocks
                else np.empty(0, dtype=int)
            )
            nodes = np.intersect1d(nodes, incident)
    values = results.temperature(step)[nodes]
    if not values.size or not np.isfinite(values).all():
        raise ModelError("the selected mesh nodes have no complete temperature evidence")
    position = np.argmin(values) if key == "min_temperature" else np.argmax(values)
    node = int(nodes[position])
    evidence["location"] = {"node": node, "coordinates_si": mesh.nodes[node].tolist(), "unit": "m"}
    evidence["equal_nodes"] = int(np.count_nonzero(np.abs(values - values[position]) <= _TIE_K))
    if not evidence["owners"]:
        ids = (
            np.concatenate(
                [block.region[(block.conn == node).any(axis=1)] for block in mesh.blocks]
            )
            if mesh.blocks
            else np.empty(0, dtype=int)
        )
        _set_owners(evidence, [side] if side is not None else _owners_for_regions(owners, ids))
    return float(values[position])


def _set_selection(evidence: dict, selection: Selection | None) -> None:
    if selection is not None:
        evidence.update(selection=selection.name, selection_uid=selection.uid or None)


def _set_owners(evidence: dict, owners: list[str]) -> None:
    evidence.update(owners=owners, owner=owners[0] if len(owners) == 1 else None)


def _boundary(
    results: Results,
    request: dict,
    step: int,
    evidence: dict,
    *,
    model: Model | None,
) -> float:
    name, bc = _source(model.bcs if model else [], request.get("source"), "boundary condition")
    if model is not None and (bc is None or not bc.active):
        raise ModelError(f"no active boundary condition {name!r} in the stored model")
    selection = _scope(model, bc.selection if bc else None, request.get("selection"))
    evidence.update(source=name, source_uid=bc.uid or None if bc else None)
    _set_selection(evidence, selection)
    side = request.get("side")
    owners = _owner_regions(results, model)
    if side is not None and side not in owners:
        raise ModelError(f"unknown stored part side {side!r}")
    ids: set[int] = set()
    if selection is not None and owners:
        mesh = results.mesh
        if selection.dim == mesh.dim:
            ids = set(selection.tags)
        elif selection.dim == mesh.dim - 1:
            parent = _parent_regions(mesh)
            ids = {
                int(parent[e]) for fb in mesh.facets_on(selection.tags) for e in fb.parent_elem
            }
    scoped = _owners_for_regions(owners, ids)
    if side is not None and (not ids or scoped != [side] or not ids <= owners[side]):
        raise ModelError(f"the stored whole boundary rate does not bind to part side {side!r}")
    _set_owners(evidence, scoped)
    return float(results.heat_flow(name)[step])


def _contact(
    results: Results,
    raw_assoc: Any,
    request: dict,
    step: int,
    evidence: dict,
    *,
    model: Model | None,
) -> float:
    name, contact = _source(model.contacts if model else [], request.get("source"), "contact")
    if model is not None and contact is None:
        raise ModelError(f"no contact {name!r} in the stored model")
    evidence.update(source=name, source_uid=contact.uid or None if contact else None)
    _set_selection(
        evidence, _scope(model, contact.selection if contact else None, request.get("selection"))
    )
    if raw_assoc is None:
        associations: dict[str, Any] = {}
    elif isinstance(raw_assoc, str):
        try:
            associations = json.loads(raw_assoc)
        except ValueError as exc:
            raise ModelError("the stored contact associations are invalid") from exc
    elif isinstance(raw_assoc, dict):
        associations = raw_assoc
    else:
        raise ModelError("the stored contact associations are invalid")
    if not isinstance(associations, dict):
        raise ModelError("the stored contact associations are invalid")
    association = associations.get("contacts", {}).get(name)
    if not isinstance(association, dict):
        raise ModelError(f"no stored direction evidence for contact {name!r}")
    sides = association.get("sides")
    if (
        not isinstance(sides, list)
        or len(sides) != 2
        or any(not isinstance(uid, str) or not uid for uid in sides)
        or sides[0] == sides[1]
    ):
        raise ModelError(f"contact {name!r} has no valid stored owner sides")
    side = request.get("side")
    if side is not None and side not in sides:
        raise ModelError(f"part side {side!r} does not belong to contact {name!r}")
    name_directed = f"directed_heat:{name}"
    if name_directed in results.term_result_names:
        value = float(results.term_result(name_directed)[step])
    else:
        sign = association.get("sign")
        if sign not in (-1, 1) or isinstance(sign, bool):
            raise ModelError(f"no stored sign evidence for contact {name!r}")
        value = sign * float(results.term_result(f"contact_heat:{name}")[step])
    source, destination = sides if side != sides[1] else sides[::-1]
    evidence.update(
        direction=[source, destination],
        sign="positive from source side to destination side",
    )
    _set_owners(evidence, list(sides))
    evidence["owner"] = source
    return value if source == sides[0] else -value


def _measure(
    results: Results,
    request: dict,
    *,
    run_id: str | None,
    criterion: bool,
    extra_meta: dict[str, Any] | None = None,
) -> dict:
    meta = _meta(results, extra_meta)
    actual_run = _run(meta, run_id)
    _run(meta, request.get("run_id"))
    step, time = _step(results, meta, request, criterion=criterion)
    seg_hash, seg_model, seg_assoc, is_hist, prov_warn = _segment_context(results, meta, step)
    key = request["quantity"] if "quantity" in request else request.get("kind")
    evidence = {
        "status": "available",
        "run_id": actual_run,
        "case_id": meta.get("case_id"),
        "run_status": meta.get("status"),
        "model_hash": seg_hash,
        "segment": "historical" if is_hist else "current",
        "request": request.get("uid") or request.get("name"),
        "quantity": key,
        "step": step,
        "time": time,
        "time_unit": "s",
        "side": request.get("side"),
        "sign": None,
        "location": None,
        "selection": None,
        "selection_uid": None,
        "source": None,
        "source_uid": None,
        "owner": None,
        "owners": [],
    }
    if prov_warn is not None:
        evidence["provenance_warning"] = prov_warn
    quantity = "power"
    if key in _TEMPERATURE:
        method, aggregation = _TEMPERATURE[key]
        quantity = "temperature"
        value = _temperature(results, key, request, step, evidence, model=seg_model)
    elif key == "boundary_heat":
        method, aggregation = "stored_reaction", "whole_load"
        value = _boundary(results, request, step, evidence, model=seg_model)
        evidence["sign"] = "positive into the solid"
    elif key == "contact_heat":
        method, aggregation = "stored_contact_heat", "whole_contact"
        value = _contact(results, seg_assoc, request, step, evidence, model=seg_model)
    elif key in ("outlet_temperature", "duty", "energy_balance"):
        if request.get("selection") is not None or request.get("side") is not None:
            raise ModelError(f"{key} has no supported selection subset or part side")
        if key == "energy_balance":
            method, aggregation = "stored_energy_balance", "whole_model"
            name = request.get("source") or "imbalance"
            columns = results.energy_balance()
            if name not in columns or name not in _ENERGY_SIGN:
                raise ModelError(f"no stored energy-balance column {name!r}")
            if name == "relative_imbalance":
                quantity = "dimensionless"
            evidence.update(source=name, sign=_ENERGY_SIGN[name])
            value = columns[name][step]
        else:
            method = "stored_stream"
            name, stream = _source(
                seg_model.streams if seg_model else [], request.get("source"), "stream"
            )
            if seg_model is not None and stream is None:
                raise ModelError(f"no stream {name!r} in the stored model")
            evidence.update(source=name, source_uid=stream.uid or None if stream else None)
            data = results.stream(name)
            if key == "outlet_temperature":
                quantity, aggregation, column = "temperature", "outlet", "T_out"
            else:
                aggregation, column = "whole_stream", "heat"
                evidence["sign"] = "positive for heat picked up from the walls"
            if column not in data:
                raise ModelError(f"stream {name!r} has no stored {column} evidence")
            value = data[column][step]
    else:
        raise ModelError(f"unknown measurement quantity {key!r}")
    allowed_methods = (method, "physical_area_weighted") if method == "area_weighted" else (method,)
    requested_method = method if request.get("method") is None else request["method"]
    if requested_method not in allowed_methods:
        raise ModelError(f"method {requested_method!r} is unsupported for {key}; use {method!r}")
    requested_aggregation = (
        aggregation if request.get("aggregation") is None else request["aggregation"]
    )
    if requested_aggregation != aggregation:
        raise ModelError(f"aggregation {requested_aggregation!r} is unsupported for {key}")
    value_si = _number(value, f"stored {key} evidence at step {step}")
    unit, si_unit, settings = _unit(quantity, request.get("unit"))
    evidence.update(
        method=requested_method,
        aggregation=aggregation,
        unit_quantity=quantity,
        unit=unit,
        si_unit=si_unit,
        value_si=value_si,
        value=_convert(value_si, quantity, settings, inverse=False),
    )
    return evidence


def measure(results: Results, request: dict, *, run_id: str | None = None) -> dict:
    """Return one JSON-compatible measurement and its stored evidence.

    Use a quantity, optional name and uid, a selection or source where applicable and
    a part uid for a side. ``step`` is a stored index, with negative indices counting from
    the end. Alternatively ``time`` selects a stored time in seconds. The last step is
    the default. ``unit`` uses the core unit identifiers and defaults to SI. ``method`` and
    ``aggregation`` can require the reported method and spatial aggregation. Energy
    balance takes a column name as its source and defaults to the signed imbalance [W].
    A nodal extreme names the lowest node number that has it; ``equal_nodes`` counts the nodes
    that share it, so a location with more than one is only representative.
    Contact heat is positive leaving the requested side, or the stored source side by
    default. A stored step in an incomplete run remains queryable if it converged.
    ``run_id`` and any request ``run_id`` must match the identity in the results file.

    Raises
    ------
    ModelError
        If the request is invalid or its specified evidence is unavailable.
    """
    return _measure(
        Results(results.path),
        request,
        run_id=run_id,
        criterion=False,
        extra_meta=results.meta,
    )


def _criterion(
    results: Results,
    requests: list[dict],
    criterion: dict,
    run_id: str | None,
    extra_meta: dict[str, Any] | None = None,
) -> dict:
    reference = criterion.get("request")
    comparison = criterion.get("operator")
    reference_type = criterion.get("reference_type")
    shared_dependencies = criterion.get("shared_dependencies")
    if isinstance(shared_dependencies, tuple):
        shared_dependencies = list(shared_dependencies)
    out: dict[str, Any] = {
        "uid": criterion.get("uid"),
        "name": criterion.get("name"),
        "version": criterion.get("version"),
        "request": reference,
        "operator": comparison,
        "basis": criterion.get("basis"),
        "reference_type": reference_type,
        "shared_dependencies": shared_dependencies,
        "validation_warning": _REGRESSION_WARNING if reference_type == "regression" else None,
        "required": bool(criterion.get("required", True)),
        "status": "unavailable",
        "evidence": None,
        "observed_si": None,
        "margin_si": None,
    }
    meta = _meta(results, extra_meta)
    try:
        _run(meta, run_id)
        _run(meta, criterion.get("run_id"))
        matching = [req for req in requests if reference and reference == req.get("uid")]
        if not matching:
            matching = [req for req in requests if reference and reference == req.get("name")]
        if len(matching) != 1:
            raise ModelError(
                f"request {reference!r} does not identify a unique measurement definition"
            )
        evidence = _measure(
            results, matching[0], run_id=run_id, criterion=True, extra_meta=extra_meta
        )
        observed = evidence["value_si"]
        out.update(evidence=evidence, observed_si=observed, si_unit=evidence["si_unit"])
    except ModelError as exc:
        out["reason"] = str(exc)
        return out

    try:
        if reference_type is not None and (
            not isinstance(reference_type, str) or reference_type not in _REFERENCE_TYPES
        ):
            raise ModelError(
                f"unsupported reference_type {reference_type!r}; "
                f"use one of {', '.join(_REFERENCE_TYPES)}"
            )
        if shared_dependencies is not None and not isinstance(shared_dependencies, bool):
            if not isinstance(shared_dependencies, list) or not all(
                isinstance(item, str) and item for item in shared_dependencies
            ):
                raise ModelError(
                    "shared_dependencies must be a bool or a list of non-empty strings"
                )
        if comparison not in _COMPARISONS:
            raise ModelError(f"unsupported criterion operator {comparison!r}")
        quantity = evidence["unit_quantity"]
        requested_unit = criterion.get("unit")
        unit, _, settings = _unit(
            quantity, evidence["unit"] if requested_unit is None else requested_unit
        )
        limit = _number(criterion.get("limit"), "criterion limit")
        limit_si = _convert(limit, quantity, settings, inverse=True)
        difference_quantity = "temperature_difference" if quantity == "temperature" else quantity
        if comparison in ("==", "!="):
            tolerance = _number(criterion.get("tolerance"), "absolute criterion tolerance")
            if tolerance < 0:
                raise ModelError("absolute criterion tolerance must be nonnegative")
            tolerance_si = _convert(tolerance, difference_quantity, settings, inverse=True)
            difference = abs(observed - limit_si)
            passed = (
                difference <= tolerance_si if comparison == "==" else difference > tolerance_si
            )
            margin_si = (
                tolerance_si - difference if comparison == "==" else difference - tolerance_si
            )
            out.update(tolerance=tolerance, tolerance_si=tolerance_si)
        else:
            if criterion.get("tolerance") is not None:
                raise ModelError(
                    "absolute tolerance applies only to equality and inequality criteria"
                )
            passed = _COMPARISONS[comparison](observed, limit_si)
            margin_si = limit_si - observed if comparison.startswith("<") else observed - limit_si
        out.update(
            status="passed" if passed else "failed",
            unit=unit,
            limit=limit,
            limit_si=limit_si,
            observed=_convert(observed, quantity, settings, inverse=False),
            margin_si=_number(margin_si, "criterion margin"),
            margin=_convert(margin_si, difference_quantity, settings, inverse=False),
        )
    except ModelError as exc:
        out.update(status="indeterminate", reason=str(exc))
    if out["status"] == "passed" and evidence["run_status"] not in (None, "complete"):
        out.update(status="indeterminate", reason=f"the run status is {evidence['run_status']!r}")
    return out


def evaluate_criteria(
    results: Results, requests: list[dict], criteria: list[dict], *, run_id: str | None = None
) -> dict:
    """Evaluate the criteria against the stored run and separate required and optional verdicts.

    A criterion supplies ``request`` (a request uid or unique name), ``operator``, ``limit``,
    optional ``unit`` (defaults to the request's output unit), ``required`` (defaults to true),
    reference ``basis``, optional ``version``, ``reference_type`` (``"analytical"``,
    ``"published"``, ``"measured"``, ``"calibrated"``, or ``"regression"``), and
    ``shared_dependencies``. For equality and inequality, ``tolerance`` is an absolute
    difference in the criterion's unit. An optional criterion ``run_id`` binds it to that run.
    Required criteria for a transient analysis must select a step or time in the request.
    The overall status is unevaluated for no required criteria and a known failure
    takes precedence over unavailable or indeterminate required criteria.
    """
    stored = Results(results.path)
    meta = _meta(stored, results.meta)
    required: list[dict] = []
    optional: list[dict] = []
    for criterion in criteria:
        verdict = _criterion(stored, requests, criterion, run_id, extra_meta=results.meta)
        (required if verdict["required"] else optional).append(verdict)
    statuses = {out["status"] for out in required}
    status = (
        "unevaluated"
        if not statuses
        else next(
            state
            for state in ("failed", "unavailable", "indeterminate", "passed")
            if state in statuses
        )
    )
    return {
        "status": status,
        "run_id": _run(meta, None),
        "required": required,
        "optional": optional,
    }


def record_verdict(history: list[dict], evaluation: dict) -> list[dict]:
    """Append a deep copy of ``evaluation`` to ``history`` without overwriting prior verdicts.

    Returns a new list so earlier criterion verdicts are preserved when criteria are revised
    and reevaluated against stored results.
    """
    if not isinstance(evaluation, dict):
        raise ModelError("criterion evaluation must be a dict")
    return [*(deepcopy(item) for item in history), deepcopy(evaluation)]
