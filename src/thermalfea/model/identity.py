"""Document-local identity and part edits shared by the desktop and scripts."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid4, uuid5

from ..core.errors import ModelError

if TYPE_CHECKING:
    from .model import Model, Part


def stable_id(group: str, key: str) -> str:
    """Repeatable bootstrap for legacy records without persisted identifiers."""
    return uuid5(NAMESPACE_URL, f"thermalfea/{group}/{key}").hex


def _next_unique_id(group: str, key: str, index: int, seen: set[str]) -> str:
    candidate = stable_id(group, key)
    if candidate not in seen:
        return candidate
    suffix = index
    while True:
        candidate = stable_id(group, f"{key}/{suffix}")
        if candidate not in seen:
            return candidate
        suffix += 1


def ensure_ids(model: Model) -> None:
    """Normalize script-created objects. Preserve existing IDs across edits."""
    from .model import Part, part_name

    seen = {p.uid for p in model.parts}
    if len(seen) != len(model.parts) or "" in seen:
        raise ModelError("missing or duplicate part identity")
    for group in ("selections", "regions", "bcs", "contacts", "streams"):
        items = getattr(model, group)
        entries = list(items.items()) if isinstance(items, dict) else list(enumerate(items))
        for i, (entry_key, obj) in enumerate(entries):
            aliased = group == "selections" and entry_key != obj.name and obj.uid in seen
            if not obj.uid or aliased:
                key = obj.selection if group == "regions" else (
                    str(entry_key) if group == "selections" else obj.name
                )
                obj.uid = _next_unique_id(group, key, i, seen)
            if obj.uid in seen:
                raise ModelError(f"duplicate {group} identity {obj.uid}")
            seen.add(obj.uid)
    for group in (
        "parameters",
        "attributes",
        "requests",
        "criteria",
        "configurations",
        "expectations",
        "reviews",
    ):
        items = getattr(model, group)
        for key, record in (items.items() if isinstance(items, dict) else enumerate(items)):
            if not isinstance(record, dict):
                raise ModelError(f"invalid {group} record {key}")
            uid = record.get("uid")
            if not uid:
                idx = int(key) if isinstance(key, int) else 0
                uid = _next_unique_id(group, str(record.get("name", key)), idx, seen)
                record["uid"] = uid
            if not isinstance(uid, str) or not uid or uid in seen:
                raise ModelError(f"missing or duplicate {group} identity {uid}")
            seen.add(uid)
    by_id = {p.uid: p for p in model.parts}
    for region in model.regions:
        if not region.part_id:
            region.part_id = stable_id("part", region.uid)
            if region.part_id not in by_id:
                part = Part(part_name(region), [region.selection], region.part_id, linked=True)
                by_id[part.uid] = part
                model.parts.append(part)
        part = by_id.get(region.part_id)
        if part and part.linked:
            part.name = part_name(region)
            part.selections = [region.selection]
    occupied = {r.part_id for r in model.regions}
    model.parts[:] = [p for p in model.parts if not p.linked or p.uid in occupied]


def part_by_id(model: Model, uid: str) -> Part:
    for part in model.parts:
        if part.uid == uid:
            return part
    raise ModelError(f"unknown part {uid!r}")


def create_part(model: Model, name: str, selections: list[str] | None = None) -> Part:
    """Group selected domains. Matching whole region assignments follow the new owner."""
    from .model import Part

    if not name.strip():
        raise ModelError("a part needs a name")
    members = list(dict.fromkeys(selections or []))
    for key in members:
        if key not in model.selections or model.selections[key].dim != 2:
            raise ModelError(f"expected a domain selection, got {key!r}")
    ensure_ids(model)
    part = Part(name.strip(), members)
    model.parts.append(part)
    for region in model.regions:
        if region.selection in members and part_by_id(model, region.part_id).linked:
            region.part_id = part.uid
    ensure_ids(model)
    return part


def rename_part(model: Model, uid: str, name: str) -> None:
    part = part_by_id(model, uid)
    if not name.strip():
        raise ModelError("a part needs a name")
    part.name = name.strip()
    part.linked = False


def set_part_selections(model: Model, uid: str, selections: list[str]) -> Part:
    """Replace the domain selections owned by a part without changing its identity."""
    part = part_by_id(model, uid)
    members = list(dict.fromkeys(selections))
    for key in members:
        if key not in model.selections or model.selections[key].dim != 2:
            raise ModelError(f"expected a domain selection, got {key!r}")
    part.selections = members
    part.linked = False
    ensure_ids(model)
    return part


def assign_region_to_part(model: Model, region_key: str, part_uid: str) -> None:
    """Bind an existing analysis region (by uid or selection name) to a part."""
    ensure_ids(model)
    part = part_by_id(model, part_uid)
    matches = [r for r in model.regions if region_key in (r.uid, r.selection)]
    if not matches:
        raise ModelError(f"unknown region {region_key!r}")
    if len(matches) > 1:
        raise ModelError(f"ambiguous region {region_key!r}; use its uid")
    region = matches[0]
    region.part_id = part.uid
    if region.selection not in part.selections:
        part.selections.append(region.selection)
    part.linked = False
    ensure_ids(model)


def reorder_parts(model: Model, order: list[str]) -> None:
    """Reorder ``model.parts`` by durable part ID without changing any references."""
    ensure_ids(model)
    existing = {p.uid: p for p in model.parts}
    if len(order) != len(existing) or set(order) != set(existing):
        raise ModelError("part order must list every existing part uid exactly once")
    model.parts[:] = [existing[uid] for uid in order]


def part_users(model: Model, uid: str) -> list[str]:
    """Report assignments and indirect uses before reassignment."""
    from .serialize import to_json

    part_by_id(model, uid)
    data = to_json(model)
    users = []

    def contains(value: object) -> bool:
        if isinstance(value, dict):
            return any(contains(x) for x in value.values())
        if isinstance(value, list):
            return any(contains(x) for x in value)
        if isinstance(value, str):
            return value == uid or uid in value.split("/")
        return False

    for group, records in data.items():
        if group == "parts" or not isinstance(records, (list, dict)):
            continue
        for key, obj in (records.items() if isinstance(records, dict) else enumerate(records)):
            if contains(obj):
                users.append(f"{group}/{key}")
    return users


def _remap(value, mapping: dict[str, str]):
    if isinstance(value, list):
        return [_remap(item, mapping) for item in value]
    if isinstance(value, dict):
        return {mapping.get(k,k): _remap(v, mapping) for k,v in value.items()}
    if isinstance(value, str):
        return "/".join(mapping.get(token, token) for token in value.split("/"))
    return value


def delete_part(model: Model, uid: str, reassign: str | None = None) -> None:
    """Refuse removal with users unless an explicit replacement is supplied."""
    from .serialize import from_json, to_json

    part = part_by_id(model, uid)
    uses = part_users(model, uid)
    if uses and not reassign:
        raise ModelError(f"{part.name} is used by {', '.join(uses)}. Reassign or cancel.")
    if reassign:
        if reassign == uid:
            raise ModelError("replacement must be another part")
        part_by_id(model, reassign)
    data = to_json(model)
    data["parts"] = [p for p in data["parts"] if p["uid"] != uid]
    if reassign:
        replacement = next(p for p in data["parts"] if p["uid"] == reassign)
        replacement["linked"] = False
        replacement["selections"] = list(dict.fromkeys(replacement["selections"]+part.selections))
        data = _remap(data, {uid:reassign})
    model.__dict__.update(vars(from_json(data)))


def duplicate(model: Model) -> Model:
    """Independent editable copy with new identities and remapped internal references."""
    from .serialize import from_json, to_json

    data = to_json(model)
    mapping = {}

    def collect(value):
        if isinstance(value, dict):
            if value.get("uid"):
                mapping[value["uid"]] = uuid4().hex
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(data)
    return from_json(_remap(data, mapping))


def duplicate_part(model: Model, uid: str, name: str) -> Part:
    """Copy a part and its assignments as a draft for retargeting."""
    original = part_by_id(model, uid)
    result = create_part(model, name)
    result.selections = original.selections.copy()
    for region in list(model.regions):
        if region.part_id == uid:
            clone = copy.deepcopy(region)
            clone.uid, clone.part_id = uuid4().hex, result.uid
            model.regions.append(clone)
    for item in list(model.attributes):
        if item.get("owner") == uid:
            model.attributes.append(dict(item, owner=result.uid, uid=uuid4().hex))
    return result
