"""Dependency classification, stage signatures and grouped edit previews (F20, F21).

Moves change classification out of the GUI layer so headless scripts and desktop
sessions share the exact invalidation policy and effective-input signatures while
preserving the complete serialized ``model_hash`` for provenance.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from ..core.errors import ModelError
from .compare import model_changes
from .identity import ensure_ids
from .model import Model
from .selections import ALL_SELECTION
from .serialize import from_json, to_json
from .validate import Issue, validate_model

Stage = Literal["none", "results", "mesh", "geometry"]
EarliestWork = Literal[
    "none", "evaluate", "compile", "split_and_compile", "mesh", "geometry"
]


@dataclass(frozen=True)
class ChangeImpact:
    """Detailed invalidation plan between two model states.

    Attributes
    ----------
    stage : {"none", "results", "mesh", "geometry"}
        Coarse invalidation level matching :func:`classify_change`.
    earliest_work : {"none", "evaluate", "compile", "split_and_compile", "mesh", "geometry"}
        Earliest pipeline stage that must run again.
    rebuild_geometry, remesh, resplit_contacts, recompile, resolve : bool
        Which solver/build stages cannot be reused.
    reevaluate_outputs : bool
        Whether stored requests/criteria should be reevaluated.
    refresh_presentation : bool
        Whether display labels, units or saved displays changed.
    reasons : tuple of str
        Human-readable summary of what drove the classification.
    """

    stage: Stage
    earliest_work: EarliestWork
    rebuild_geometry: bool = False
    remesh: bool = False
    resplit_contacts: bool = False
    recompile: bool = False
    resolve: bool = False
    reevaluate_outputs: bool = False
    refresh_presentation: bool = False
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class EditPreview:
    """Non-destructive preview of a grouped model edit (F20, T08)."""

    description: str
    base_revision: int
    before_json: str
    after_json: str
    changed: bool
    impact: ChangeImpact
    changes: tuple[str, ...]
    issues: tuple[Issue, ...]


def _as_json(model_or_data: Model | dict[str, Any]) -> dict[str, Any]:
    return to_json(model_or_data) if isinstance(model_or_data, Model) else model_or_data


def _digest(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dict_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            keys.add(k)
            keys |= _dict_keys(v)
    elif isinstance(value, list):
        for v in value:
            keys |= _dict_keys(v)
    return keys


def _mesh_selection_names(mesh_settings: Any) -> set[str]:
    names: set[str] = set()
    if not isinstance(mesh_settings, dict):
        return names
    surfaces = mesh_settings.get("structured_surfaces")
    if isinstance(surfaces, list):
        names |= {s for s in surfaces if isinstance(s, str)}
    for refinement in mesh_settings.get("refinements") or []:
        if isinstance(refinement, dict) and isinstance(refinement.get("selection"), str):
            names.add(refinement["selection"])
    return names


def _used_mesh_selections(data: dict[str, Any]) -> set[str]:
    ms = data.get("mesh_settings")
    sels = data.get("selections", {})
    if not isinstance(sels, dict):
        return set()
    return (_dict_keys(ms) | _mesh_selection_names(ms)) & set(sels)


def _strip_uids_list(records: Any, *extra: str) -> Any:
    if not isinstance(records, list):
        return records
    skip = {"uid", *extra}
    return [
        {k: v for k, v in item.items() if k not in skip} if isinstance(item, dict) else item
        for item in records
    ]


def _comparable(data: dict[str, Any]) -> dict[str, Any]:
    """Model JSON stripped of cached tags, internal uids and display/post-only fields.

    Preserves ``model["name"]`` for compatibility with existing document invalidation
    semantics while keeping part label edits, display units, saved result displays,
    measurement requests and criteria non-invalidating.
    """
    out = dict(data)
    for key in ("display_units", "result_items", "requests", "criteria", "reviews", "template"):
        out.pop(key, None)
    out["parts"] = _strip_uids_list(out.get("parts"), "name", "linked")
    out["regions"] = _strip_uids_list(out.get("regions"), "name")
    for key in ("bcs", "contacts", "streams", "attributes", "expectations"):
        if key in out:
            out[key] = _strip_uids_list(out[key])
    for key in ("parameters", "configurations"):
        if isinstance(out.get(key), dict):
            out[key] = {
                k: {ik: iv for ik, iv in v.items() if ik != "uid"} if isinstance(v, dict) else v
                for k, v in out[key].items()
            }
    selections = {
        name: {k: v for k, v in sel.items() if k not in ("tags", "uid")}
        for name, sel in data.get("selections", {}).items()
        if name != ALL_SELECTION
    }
    out["selections"] = selections
    return out


def _resolve_part_selections(data: dict[str, Any], ref: Any) -> set[str]:
    """Return domain selection names owned by part(s) matching ``ref`` (uid or name)."""
    refs = ref if isinstance(ref, list) else [ref]
    ref_strs = {str(r) for r in refs if r is not None}
    out: set[str] = set()
    for part in data.get("parts") or ():
        if not isinstance(part, dict):
            continue
        if part.get("uid") in ref_strs or part.get("name") in ref_strs:
            for s in part.get("selections") or ():
                if isinstance(s, str):
                    out.add(s)
    return out


#: Recipe keys whose bare strings name other selections (see ``recipes._recipe_dependencies``).
_SELECTION_KEYS = ("ref", "selection", "adjacent", "union", "intersection", "difference",
                   "include", "exclude")


def _walk_recipe_refs(
    node: Any,
    data: dict[str, Any],
    sel_refs: set[str],
    param_refs: set[str],
    attr_refs: set[str],
    part_flag: list[bool],
) -> None:
    """Recursively collect selection, parameter, part, and attribute references from a recipe."""
    if isinstance(node, str):
        if node.startswith("$") and len(node) > 1:
            param_refs.add(node[1:])
        return
    if isinstance(node, list):
        for item in node:
            _walk_recipe_refs(item, data, sel_refs, param_refs, attr_refs, part_flag)
        return
    if not isinstance(node, dict):
        return

    for key, val in node.items():
        if key in _SELECTION_KEYS:
            # a bare string names a selection here; "$name" stays a parameter
            for item in (val if isinstance(val, list) else [val]):
                if isinstance(item, str) and item and not item.startswith("$"):
                    sel_refs.add(item)
                else:
                    _walk_recipe_refs(item, data, sel_refs, param_refs, attr_refs, part_flag)
        elif key in ("owner", "owners", "adjacent_owner"):
            part_flag[0] = True
            sel_refs.update(_resolve_part_selections(data, val))
        elif key == "attribute":
            if isinstance(val, str) and val:
                attr_refs.add(val)
            elif isinstance(val, dict):  # {attribute name: wanted value}
                attr_refs.update(k for k in val if isinstance(k, str))
                if isinstance(val.get("name"), str):
                    attr_refs.add(val["name"])
            _walk_recipe_refs(val, data, sel_refs, param_refs, attr_refs, part_flag)
        else:
            _walk_recipe_refs(val, data, sel_refs, param_refs, attr_refs, part_flag)


def _transitive_mesh_dependencies(
    data: dict[str, Any],
) -> tuple[set[str], set[str], bool, set[str]]:
    """Follow mesh-control selection dependencies transitively (cycle-safe, CR-02).

    Returns ``(selections, parameters, depends_on_parts, attributes)``.
    """
    seeds = _used_mesh_selections(data)
    sels = data.get("selections") if isinstance(data.get("selections"), dict) else {}
    uid_to_name = {
        str(sel.get("uid")): sname
        for sname, sel in sels.items()
        if isinstance(sel, dict) and sel.get("uid")
    }
    attrs = data.get("attributes") if isinstance(data.get("attributes"), list) else []

    visited: set[str] = set()
    queue: list[str] = list(seeds)
    param_refs: set[str] = set()
    attr_refs: set[str] = set()
    processed_attrs: set[str] = set()
    part_flag = [False]

    while queue:
        raw_name = queue.pop()
        sname = uid_to_name.get(raw_name, raw_name)
        if sname in visited:
            continue
        visited.add(sname)
        sel = sels.get(sname)
        if not isinstance(sel, dict):
            continue
        recipe = sel.get("recipe")
        if not recipe:
            continue
        new_sels: set[str] = set()
        new_attrs: set[str] = set()
        _walk_recipe_refs(recipe, data, new_sels, param_refs, new_attrs, part_flag)
        attr_refs.update(new_attrs)
        for dep in new_sels:
            if dep not in visited:
                queue.append(dep)
        for aname in list(attr_refs - processed_attrs):
            processed_attrs.add(aname)
            for attr in attrs:
                if not isinstance(attr, dict) or attr.get("name") != aname:
                    continue
                if isinstance(attr.get("selection"), str) and attr["selection"]:
                    if attr["selection"] not in visited:
                        queue.append(attr["selection"])
                if attr.get("owner") is not None:
                    part_flag[0] = True
                    for ps in _resolve_part_selections(data, attr["owner"]):
                        if ps not in visited:
                            queue.append(ps)

    return visited, param_refs, part_flag[0], attr_refs


def _parameter_targets(data: dict[str, Any], names: set[str]) -> set[str]:
    """Target groups affected by parameter names (directly or through derived params)."""
    if not names:
        return set()
    params = data.get("parameters", {})
    affected = set(names)
    # Propagate conservatively through derived expressions mentioning affected names.
    if isinstance(params, dict):
        changed = True
        while changed:
            changed = False
            for pname, spec in params.items():
                if pname in affected or not isinstance(spec, dict):
                    continue
                expr = spec.get("expression")
                if isinstance(expr, str) and any(token in expr for token in affected):
                    affected.add(pname)
                    changed = True
    groups: set[str] = set()
    for binding in data.get("bindings", []) or []:
        if not isinstance(binding, dict):
            continue
        if binding.get("parameter") in affected:
            target = str(binding.get("target", ""))
            group = target.split("/", 1)[0]
            if group:
                groups.add(group)
    mesh_sels, mesh_params, _, _ = _transitive_mesh_dependencies(data)
    if affected & mesh_params:
        groups.add("mesh")
    sels = data.get("selections", {})
    if isinstance(sels, dict):
        for sname, sel in sels.items():
            if not isinstance(sel, dict):
                continue
            recipe_text = json.dumps(sel.get("recipe", {}))
            if any(f"${p}" in recipe_text for p in affected):
                groups.add("mesh" if sname in mesh_sels else "results")
    return groups


def classify_change(before: dict[str, Any], after: dict[str, Any]) -> Stage:
    """Return what a change between two model JSONs invalidates.

    Parameters
    ----------
    before, after : dict
        Model JSON data.

    Returns
    -------
    {"none", "results", "mesh", "geometry"}
        ``"geometry"`` invalidates geometry, mesh and results; ``"mesh"`` mesh and
        results; ``"results"`` only results; ``"none"`` nothing.
    """
    a, b = _comparable(before), _comparable(after)
    if a == b:
        return "none"
    if a.get("geometry") != b.get("geometry"):
        return "geometry"

    # Parameter/binding changes: inspect bound targets and transitive recipe dependencies.
    pa, pb = a.get("parameters", {}), b.get("parameters", {})
    ba, bb = a.get("bindings", []), b.get("bindings", [])
    if pa != pb or ba != bb:
        changed_params: set[str] = set()
        if isinstance(pa, dict) and isinstance(pb, dict):
            for k in set(pa) | set(pb):
                if pa.get(k) != pb.get(k):
                    changed_params.add(k)
        for binding in (ba or []) + (bb or []):
            diff = binding not in (ba or []) or binding not in (bb or [])
            if isinstance(binding, dict) and diff and isinstance(binding.get("parameter"), str):
                changed_params.add(binding["parameter"])
        groups = _parameter_targets(before, changed_params) | _parameter_targets(
            after, changed_params
        )
        if "geometry" in groups:
            return "geometry"
        if groups & {"mesh", "mesh_settings"}:
            return "mesh"

    if a.get("mesh_settings") != b.get("mesh_settings") or a.get("analysis") != b.get("analysis"):
        return "mesh"

    # CR-02: Follow transitive selection, part, and attribute dependencies in both states.
    sels_a, _, parts_a, attrs_a = _transitive_mesh_dependencies(before)
    sels_b, _, parts_b, attrs_b = _transitive_mesh_dependencies(after)
    used = sels_a | sels_b
    sa, sb = a["selections"], b["selections"]
    if any(sa.get(n) != sb.get(n) for n in used & (set(sa) | set(sb))):
        return "mesh"

    if a.get("parts") != b.get("parts") and (parts_a or parts_b):
        return "mesh"
    if a.get("attributes") != b.get("attributes") and (attrs_a or attrs_b):
        return "mesh"
    if a.get("parts") != b.get("parts") or a.get("attributes") != b.get("attributes"):
        for name in used:
            if (sa.get(name) or {}).get("recipe") or (sb.get(name) or {}).get("recipe"):
                return "mesh"

    return "results"


def _contact_topology_key(data: dict[str, Any]) -> list[tuple[str, tuple[str, ...]]]:
    contacts = data.get("contacts") or []
    return [
        (str(c.get("selection", "")), tuple(c.get("sides") or ()))
        for c in contacts
        if isinstance(c, dict)
    ]


def classify_impact(
    before: Model | dict[str, Any], after: Model | dict[str, Any]
) -> ChangeImpact:
    """Classify the exact earliest required work for an edit between two models."""
    b, a = _as_json(before), _as_json(after)
    stage = classify_change(b, a)
    reasons: list[str] = []

    outputs_changed = (
        b.get("requests") != a.get("requests") or b.get("criteria") != a.get("criteria")
    )
    presentation_changed = (
        b.get("display_units") != a.get("display_units")
        or b.get("result_items") != a.get("result_items")
        or [p.get("name") for p in b.get("parts", []) if isinstance(p, dict)]
        != [p.get("name") for p in a.get("parts", []) if isinstance(p, dict)]
        or [r.get("name") for r in b.get("regions", []) if isinstance(r, dict)]
        != [r.get("name") for r in a.get("regions", []) if isinstance(r, dict)]
    )

    if stage == "none":
        if outputs_changed:
            reasons.append("output requests or criteria changed; reevaluate stored evidence")
            return ChangeImpact(
                stage="none",
                earliest_work="evaluate",
                reevaluate_outputs=True,
                refresh_presentation=presentation_changed,
                reasons=tuple(reasons),
            )
        if presentation_changed:
            reasons.append("presentation labels or display units changed")
            return ChangeImpact(
                stage="none",
                earliest_work="none",
                refresh_presentation=True,
                reasons=tuple(reasons),
            )
        return ChangeImpact(stage="none", earliest_work="none")

    if stage == "geometry":
        reasons.append("geometry or geometry-bound parameter changed")
        return ChangeImpact(
            stage="geometry",
            earliest_work="geometry",
            rebuild_geometry=True,
            remesh=True,
            resplit_contacts=bool(a.get("contacts")),
            recompile=True,
            resolve=True,
            reevaluate_outputs=True,
            refresh_presentation=True,
            reasons=tuple(reasons),
        )

    if stage == "mesh":
        reasons.append("mesh settings, analysis type or mesh-referenced selection changed")
        return ChangeImpact(
            stage="mesh",
            earliest_work="mesh",
            remesh=True,
            resplit_contacts=bool(a.get("contacts")),
            recompile=True,
            resolve=True,
            reevaluate_outputs=True,
            refresh_presentation=True,
            reasons=tuple(reasons),
        )

    # stage == "results": distinguish contact topology change vs conductance/physics only.
    if _contact_topology_key(b) != _contact_topology_key(a):
        reasons.append("contact topology changed; resplit base mesh and recompile")
        return ChangeImpact(
            stage="results",
            earliest_work="split_and_compile",
            resplit_contacts=True,
            recompile=True,
            resolve=True,
            reevaluate_outputs=True,
            refresh_presentation=True,
            reasons=tuple(reasons),
        )

    reasons.append("physics, load, conductance or solver settings changed; base mesh reusable")
    return ChangeImpact(
        stage="results",
        earliest_work="compile",
        recompile=True,
        resolve=True,
        reevaluate_outputs=True,
        refresh_presentation=True,
        reasons=tuple(reasons),
    )


def stage_signatures(model: Model | dict[str, Any]) -> dict[str, str]:
    """Return canonical provenance hash and per-stage effective-input signatures.

    ``model_hash`` hashes the complete serialized model (provenance). The remaining keys
    hash only the effective inputs of each pipeline stage so unchanged stages can be reused.
    """
    data = _as_json(model)
    comp = _comparable(data)
    mesh_sels = _transitive_mesh_dependencies(data)[0]
    sels = comp.get("selections", {})

    geom_payload = {
        "geometry": comp.get("geometry", []),
    }
    mesh_payload = {
        "geometry": geom_payload,
        "analysis": comp.get("analysis"),
        "mesh_settings": comp.get("mesh_settings"),
        "mesh_selections": {k: sels[k] for k in sorted(mesh_sels) if k in sels},
    }
    split_payload = {
        "mesh": mesh_payload,
        "contact_topology": _contact_topology_key(data),
    }
    compile_payload = {
        "split": split_payload,
        "model": comp,
    }
    outputs_payload = {
        "requests": data.get("requests", []),
        "criteria": data.get("criteria", []),
    }
    presentation_payload = {
        "name": data.get("name"),
        "display_units": data.get("display_units"),
        "result_items": data.get("result_items", []),
        "part_labels": [
            (p.get("uid"), p.get("name"))
            for p in data.get("parts", [])
            if isinstance(p, dict)
        ],
    }
    return {
        "model_hash": _digest(data),
        "geometry": _digest(geom_payload),
        "mesh": _digest(mesh_payload),
        "contact_split": _digest(split_payload),
        "compile": _digest(compile_payload),
        "outputs": _digest(outputs_payload),
        "presentation": _digest(presentation_payload),
    }


def preview_edit(
    model: Model,
    mutate: Callable[[Model], None],
    *,
    base_revision: int = 0,
    description: str = "",
) -> EditPreview:
    """Preview a grouped edit on a working copy without mutating ``model``."""
    before_data = to_json(model)
    before_str = json.dumps(before_data, sort_keys=True)
    working = from_json(json.loads(before_str))
    mutate(working)
    ensure_ids(working)
    after_data = to_json(working)
    after_str = json.dumps(after_data, sort_keys=True)
    changed = after_str != before_str
    impact = classify_impact(before_data, after_data)
    changes = tuple(model_changes(before_data, after_data, working.display_units))
    issues = tuple(validate_model(working))
    return EditPreview(
        description=description,
        base_revision=base_revision,
        before_json=before_str,
        after_json=after_str,
        changed=changed,
        impact=impact,
        changes=changes,
        issues=issues,
    )


def commit_preview(model: Model, preview: EditPreview, *, current_revision: int = 0) -> int:
    """Commit a previously created :class:`EditPreview` after verifying its revision.

    Raises
    ------
    ModelError
        If ``current_revision`` no longer matches ``preview.base_revision``.
    """
    if current_revision != preview.base_revision:
        raise ModelError(
            f"stale edit preview: expected revision {preview.base_revision}, "
            f"but the model is at revision {current_revision}"
        )
    if not preview.changed:
        return current_revision
    updated = from_json(json.loads(preview.after_json))
    model.__dict__.update(vars(updated))
    return current_revision + 1
