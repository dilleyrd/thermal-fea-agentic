"""Typed planar-plate study definition for the 3A writable Workbench (one rectangle).

One definition, two input methods: the browser's direct controls and the assistant's
``propose_plate`` tool both produce the same ``thermalfea-plate-definition/1`` object, and this
module is the only place that validates it, converts it to SI through ``core.units`` (via
:func:`thermalfea.study.build.si`) and composes the native model with the existing builders
(``create_from_dimensions``, ``selector_recipe``, ``add_curve_selection``, ``make_bc``).

Nothing is guessed: depth, conductivity, every edge condition and the mesh size must be
entered. A draft may be incomplete; :func:`validate_definition` then returns targeted,
field-localized issues and no normalized definition.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from ..core.errors import ModelError
from ..core.units import UnitSettings, from_si, units_of
from ..model import bcs as native_bcs
from ..model.identity import ensure_ids
from ..model.model import Model
from ..model.serialize import from_json, to_json
from . import build

SCHEMA = "thermalfea-plate-definition/1"
EDGES: tuple[str, ...] = ("left", "right", "bottom", "top")
EDGE_LABEL = {"left": "Left", "right": "Right", "bottom": "Bottom", "top": "Top"}
KINDS: tuple[str, ...] = ("fixed_temperature", "adiabatic")
PART_NAME = "Plate"
MODEL_NAME = "Plate model"
#: Finite execution guard: estimated linear triangles for the requested target size.
MAX_ESTIMATED_ELEMENTS = 200_000

_LENGTHS = {
    "width": "width",
    "height": "height",
    "depth": "out-of-plane depth",
    "mesh_size": "mesh target size",
}
_TOP_KEYS = {"schema", "width", "height", "depth", "material", "edges", "mesh_size"}
DISPLAY = {"length": "mm", "temperature": "K", "conductivity": "W/(m K)"}


def selection_name(edge: str) -> str:
    return f"{EDGE_LABEL[edge]} edge"


def condition_name(edge: str) -> str:
    return f"{EDGE_LABEL[edge]} condition"


def _issue(field: str, code: str, message: str, severity: str = "error") -> dict[str, Any]:
    return {"field": field, "code": code, "severity": severity, "message": message}


def _quantity(raw: Any, field: str, quantity: str, label: str,
              issues: list[dict[str, Any]], *, positive: bool = True) -> float | None:
    """SI value of ``{"value", "unit"}`` or ``None`` with one localized issue."""
    if raw is None:
        issues.append(_issue(field, "missing", f"Enter the {label} with its unit."))
        return None
    if not isinstance(raw, dict) or set(raw) - {"value", "unit"}:
        issues.append(_issue(field, "malformed", f"The {label} must be a value with a unit."))
        return None
    value, unit = raw.get("value"), raw.get("unit")
    if value is None or value == "":
        issues.append(_issue(field, "missing", f"Enter the {label}."))
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        issues.append(_issue(field, "not_finite", f"The {label} must be a finite number."))
        return None
    if unit not in units_of(quantity):
        issues.append(_issue(field, "unit", f"'{unit}' is not a {quantity} unit for the {label}; "
                             f"use one of {', '.join(units_of(quantity))}."))
        return None
    si = build.si({"value": value, "unit": unit}, quantity, label)
    if positive and not si > 0:
        issues.append(_issue(field, "not_positive", f"The {label} must be positive."))
        return None
    return si


def validate_definition(raw: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Validate one plate definition; return ``(normalized_or_None, issues)``.

    ``normalized`` holds SI values (m, K, W/(m·K)) plus the entered values and units, and is
    returned only when no issue has severity ``error``.
    """
    issues: list[dict[str, Any]] = []
    if not isinstance(raw, dict):
        return None, [_issue("definition", "malformed", "The definition must be an object.")]
    for key in sorted(set(raw) - _TOP_KEYS):
        issues.append(_issue(key, "unknown_field", f"'{key}' is not a plate input."))
    if raw.get("schema", SCHEMA) != SCHEMA:
        issues.append(_issue("schema", "unsupported", f"Use schema {SCHEMA}."))
    si = {key: _quantity(raw.get(key), key, "length", label, issues)
          for key, label in _LENGTHS.items()}
    mat = raw.get("material")
    mat_name: str | None = None
    k_si: float | None = None
    if not isinstance(mat, dict):
        issues.append(_issue("material", "missing", "Enter the material name and conductivity."))
    else:
        for key in sorted(set(mat) - {"name", "k"}):
            issues.append(_issue(f"material.{key}", "unknown_field",
                                 f"'{key}' is not a material input in this study."))
        if mat.get("name") in (None, ""):
            issues.append(_issue("material.name", "missing", "Enter the material name."))
        else:
            try:
                mat_name = build.check_name(mat.get("name"), "material name")
            except ModelError as exc:
                issues.append(_issue("material.name", "name", str(exc)))
        k_si = _quantity(mat.get("k"), "material.k", "conductivity", "thermal conductivity k",
                         issues)
    edges: dict[str, dict[str, Any]] = {}
    raw_edges = raw.get("edges")
    if not isinstance(raw_edges, list):
        issues.append(_issue("edges", "missing", "Give a condition for each of the four edges."))
        raw_edges = []
    for i, item in enumerate(raw_edges):
        where = f"edges[{i}]"
        if not isinstance(item, dict):
            issues.append(_issue(where, "malformed", "Each edge entry must be an object."))
            continue
        edge = item.get("edge")
        if edge not in EDGES:
            issues.append(_issue(f"{where}.edge", "unknown_edge",
                                 f"{edge!r} is not an edge of the rectangle; use left, right, "
                                 "bottom or top."))
            continue
        where = f"edges.{edge}"
        if edge in edges:
            issues.append(_issue(where, "conflicting_edge",
                                 f"The {EDGE_LABEL[edge]} edge has more than one condition."))
            continue
        for key in sorted(set(item) - {"edge", "kind", "temperature"}):
            issues.append(_issue(f"{where}.{key}", "unknown_field",
                                 f"'{key}' is not an edge input."))
        kind = item.get("kind")
        if kind not in KINDS:
            issues.append(_issue(f"{where}.kind", "unknown_kind",
                                 "Choose fixed temperature or insulated (adiabatic)."))
            edges[edge] = {"kind": None}
            continue
        entry: dict[str, Any] = {"kind": kind}
        if kind == "fixed_temperature":
            entry["T_K"] = _quantity(item.get("temperature"), f"{where}.temperature",
                                     "temperature", f"{EDGE_LABEL[edge]} edge temperature",
                                     issues)
        elif item.get("temperature") is not None:
            issues.append(_issue(f"{where}.temperature", "not_applicable",
                                 "An insulated edge takes no temperature."))
        edges[edge] = entry
    for edge in EDGES:
        if edge not in edges:
            issues.append(_issue(f"edges.{edge}", "unresolved_edge",
                                 f"Choose fixed temperature or insulated for the "
                                 f"{EDGE_LABEL[edge]} edge."))
    if edges and not any(e.get("kind") == "fixed_temperature" for e in edges.values()) and len(
            edges) == len(EDGES):
        issues.append(_issue("edges", "no_temperature_reference",
                             "Steady conduction needs at least one fixed-temperature edge."))
    w, h, size = si["width"], si["height"], si["mesh_size"]
    if w and h and size:
        if size > min(w, h):
            issues.append(_issue("mesh_size", "too_coarse",
                                 "The mesh target size must not exceed the smaller plate "
                                 "dimension."))
        est = 2.0 * (w / size) * (h / size)
        if est > MAX_ESTIMATED_ELEMENTS:
            issues.append(_issue("mesh_size", "too_fine",
                                 f"About {est:,.0f} elements would exceed the limit of "
                                 f"{MAX_ESTIMATED_ELEMENTS:,}; use a larger target size."))
    if any(i["severity"] == "error" for i in issues):
        return None, issues
    norm = {
        "schema": SCHEMA,
        "width_m": w, "height_m": h, "depth_m": si["depth"], "mesh_size_m": size,
        "material": {"name": mat_name, "k_W_mK": k_si},
        "edges": {e: dict(edges[e]) for e in EDGES},
        "entered": entered_view(raw),
    }
    return norm, issues


def entered_view(raw: dict[str, Any]) -> dict[str, Any]:
    """The entered values and units in canonical order (what the engineer typed)."""
    out: dict[str, Any] = {"schema": SCHEMA}
    for key in ("width", "height", "depth"):
        out[key] = copy.deepcopy(raw.get(key))
    mat = raw.get("material") if isinstance(raw.get("material"), dict) else {}
    out["material"] = {"name": mat.get("name"), "k": copy.deepcopy(mat.get("k"))}
    by_edge = {e.get("edge"): e for e in raw.get("edges") or [] if isinstance(e, dict)}
    out["edges"] = [
        {"edge": e, "kind": by_edge[e].get("kind"),
         **({"temperature": copy.deepcopy(by_edge[e].get("temperature"))}
            if by_edge[e].get("kind") == "fixed_temperature" else {})}
        for e in EDGES if e in by_edge
    ]
    out["mesh_size"] = copy.deepcopy(raw.get("mesh_size"))
    return out


def edge_ranges(norm: dict[str, Any]) -> dict[str, dict[str, list[float]]]:
    """Coordinate selectors [m] of the four edges of the rectangle at the origin."""
    w, h = norm["width_m"], norm["height_m"]
    return {"left": {"x": [0.0, 0.0]}, "right": {"x": [w, w]},
            "bottom": {"y": [0.0, 0.0]}, "top": {"y": [h, h]}}


#: the plate template's starting values (every one is shown and editable before saving)
PLATE_TEMPLATE: dict[str, Any] = {
    "width": {"value": 100, "unit": "mm"}, "height": {"value": 40, "unit": "mm"},
    "depth": {"value": 10, "unit": "mm"},
    "material": {"name": "Plate material", "k": {"value": 50, "unit": "W/(m K)"}},
    "edges": [
        {"edge": "left", "kind": "fixed_temperature", "temperature": {"value": 400, "unit": "K"}},
        {"edge": "right", "kind": "fixed_temperature",
         "temperature": {"value": 300, "unit": "K"}},
        {"edge": "top", "kind": "adiabatic"}, {"edge": "bottom", "kind": "adiabatic"}],
    "mesh_size": {"value": 5, "unit": "mm"},
}


def build_plate_model(norm: dict[str, Any]) -> tuple[Model, list[dict[str, Any]]]:
    """Compose the complete native model for a normalized definition (no Gmsh)."""
    model, assumptions = build.create_from_dimensions({
        "analysis": "planar", "name": MODEL_NAME, "length_unit": "m",
        "depth": {"value": norm["depth_m"], "unit": "m"},
        "mesh_size": {"value": norm["mesh_size_m"], "unit": "m"},
        "parts": [{"name": PART_NAME, "x": 0.0, "y": 0.0, "width": norm["width_m"],
                   "height": norm["height_m"],
                   "material": {"name": norm["material"]["name"],
                                "k": {"value": norm["material"]["k_W_mK"], "unit": "W/(m K)"}},
                   "material_source": "supplied"}],
    })
    for edge, rng in edge_ranges(norm).items():
        recipe = build.selector_recipe(model, {"part": PART_NAME, "status": "exterior",
                                               "unit": "m", **rng})
        build.add_curve_selection(model, selection_name(edge), recipe)
        spec = norm["edges"][edge]
        value = {"value": spec["T_K"], "unit": "K"} if spec["kind"] == "fixed_temperature" \
            else None
        model.bcs.append(build.make_bc(condition_name(edge), spec["kind"],
                                       selection_name(edge), value))
    model.display_units = UnitSettings(length=DISPLAY["length"])
    assumptions.append({"subject": "internal heat generation", "value": "none",
                        "source": "study scope", "consequential": False})
    assumptions.append({"subject": "other heat exchange", "value": "none besides the four edge "
                        "conditions", "source": "study scope", "consequential": False})
    assumptions.append({"subject": "initial temperature", "value": "293.15 K placeholder",
                        "source": "native default",
                        "consequential": False,
                        "note": "steady conduction does not use the initial temperature"})
    ensure_ids(model)
    return model, assumptions


def carry_identity(base_json: dict[str, Any], cand_json: dict[str, Any]) -> dict[str, Any]:
    """Give a rebuilt candidate the identities of the saved model, matched by name.

    Part, selection, region and condition UIDs (and every reference to them, such as a
    selection recipe's owner) are replaced, so a revision keeps part identity, assignments
    and selections; only engineering values differ.
    """
    mapping: dict[str, str] = {}

    def pair(items_b: Any, items_c: Any, key: str) -> None:
        b = {str(i.get(key)): i.get("uid") for i in items_b if i.get("uid")}
        for i in items_c:
            old = b.get(str(i.get(key)))
            if old and i.get("uid") and i["uid"] != old:
                mapping[i["uid"]] = old

    pair(base_json.get("parts", []), cand_json.get("parts", []), "name")
    pair(list((base_json.get("selections") or {}).values()),
         list((cand_json.get("selections") or {}).values()), "name")
    pair(base_json.get("regions", []), cand_json.get("regions", []), "selection")
    pair(base_json.get("bcs", []), cand_json.get("bcs", []), "name")

    def walk(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str) and v in mapping:
            return mapping[v]
        return v

    out = walk(copy.deepcopy(cand_json))
    ensure_ids(from_json(copy.deepcopy(out)))  # identities stay unique and complete
    return out


def definition_from_model(model: Model) -> tuple[dict[str, Any] | None, list[str]]:
    """Read the persisted plate definition back from a saved native model.

    Returns ``(definition_in_display_units, problems)``. A model that does not have exactly
    the 3A shape (one rectangle at the origin, one region and material, four named edge
    selections, each with one fixed-temperature or adiabatic condition) returns ``None``.
    """
    problems: list[str] = []
    rects = [g for g in to_json(model).get("geometry", []) if g.get("type") == "rectangle"]
    if len(model.geometry) != 1 or len(rects) != 1:
        return None, ["the model is not one rectangle"]
    g = rects[0]
    if abs(g["x"]) > 1e-12 or abs(g["y"]) > 1e-12:
        problems.append("the rectangle is not at the origin")
    if len(model.parts) != 1 or model.parts[0].name != PART_NAME:
        problems.append(f"the model does not have exactly one part named {PART_NAME}")
    if len(model.regions) != 1 or len(model.materials) != 1:
        return None, problems + ["the model does not have exactly one region and material"]
    region = model.regions[0]
    mat = model.materials[region.material]
    k = getattr(mat.k, "value", None)
    if k is None or type(mat.k).__name__ != "Constant":
        problems.append("the conductivity is not a constant")
    units = UnitSettings(length=DISPLAY["length"])

    def length(v: float) -> dict[str, Any]:
        return {"value": round(float(from_si(v, "length", units)), 9), "unit": "mm"}

    edges = []
    for edge in EDGES:
        sel = model.selections.get(selection_name(edge))
        bcs_on = [b for b in model.bcs if b.selection == selection_name(edge) and b.active]
        if sel is None or len(bcs_on) != 1:
            problems.append(f"the {EDGE_LABEL[edge]} edge has no single condition")
            continue
        bc = bcs_on[0]
        if isinstance(bc, native_bcs.FixedTemperature):
            edges.append({"edge": edge, "kind": "fixed_temperature",
                          "temperature": {"value": round(float(bc.T.value), 9), "unit": "K"}})
        elif isinstance(bc, native_bcs.Adiabatic):
            edges.append({"edge": edge, "kind": "adiabatic"})
        else:
            problems.append(f"the {EDGE_LABEL[edge]} edge has an unsupported condition")
    if len(model.bcs) != len(EDGES):
        problems.append("the model has conditions outside the four edges")
    if problems:
        return None, problems
    return {
        "schema": SCHEMA,
        "width": length(g["width"]), "height": length(g["height"]),
        "depth": length(region.thickness),
        "material": {"name": mat.name, "k": {"value": round(float(k), 9), "unit": "W/(m K)"}},
        "edges": edges,
        "mesh_size": length(model.mesh_settings.global_size),
    }, []
