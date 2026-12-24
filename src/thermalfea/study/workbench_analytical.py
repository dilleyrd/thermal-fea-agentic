"""Snapshot-derived 1D steady conduction calculations and read-only Workbench tools (2B).

All calculations operate strictly on validated SI numeric fields extracted from an
existing ``workbench-snapshot/1`` dictionary. No Gmsh calls, no writable studies,
and no external network traffic occur here.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from typing import Any

from .record import digest
from .revision_label import rev_name
from .workbench_tools import ToolCatalog, ToolResult, ToolSpec

MIN_CONDUCTANCE_W_M2K = 1e-3
MAX_CONDUCTANCE_W_M2K = 1e6
ELIGIBLE_SAMPLE_KEYS = frozenset({"wall", "wall_asymmetric"})
ALLOWED_TOOLS = frozenset({"inspect_wall", "compare_joint"})
TOOL_CATALOG_SCHEMA_VERSION = "workbench-tools/1"

#: OpenAI / OpenRouter Chat Completions tool definitions (strict allowlist, B4).
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "inspect_wall",
            "description": (
                "Inspect authoritative read-only engineering properties of the current two-slab "
                "wall snapshot. Omit object_id for the full wall summary, or pass an exact "
                "object_id from the snapshot to inspect one part, interface, or boundary."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "object_id": {
                        "type": "string",
                        "description": (
                            "Optional exact object ID from the current wall snapshot. "
                            "Omit for a full wall summary."
                        ),
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_joint",
            "description": (
                "Compute a read-only 1D steady conduction analytical estimate for the current "
                "wall. Pass a finite trial contact conductance h_W_m2K in W/(m^2*K) (0.001 to "
                "1,000,000) to compare against the unchanged source baseline, or omit h_W_m2K "
                "to return the baseline 1D steady estimate only. Does not modify the model."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "h_W_m2K": {
                        "type": "number",
                        "description": (
                            "Optional hypothetical joint conductance in W/(m^2*K), between "
                            "0.001 and 1,000,000. Omit to compute the source baseline only."
                        ),
                    },
                    "joint_id": {
                        "type": "string",
                        "description": "Optional exact object ID of the wall joint interface.",
                    },
                    "basis_note": {
                        "type": "string",
                        "description": (
                            "Optional short note (<=240 chars) stating how this joint trial "
                            "relates to the engineer's question (for example, when using an "
                            "equivalent resistance trial on unchanged wall geometry). Display "
                            "metadata only; does not alter the numerical calculation."
                        ),
                    },
                },
                "additionalProperties": False,
            },
        },
    },
]


def build_tool_catalog_snapshot() -> dict[str, Any]:
    """Return a deterministic, sanitized public tool catalog for Inspector and Export (2C.0)."""
    schemas_copy = copy.deepcopy(TOOL_SCHEMAS)
    catalog_hash = digest(schemas_copy)
    tools_meta: list[dict[str, Any]] = []
    for item in schemas_copy:
        fn = item["function"]
        name = str(fn["name"])
        defaults: dict[str, Any] = (
            {"object_id": None}
            if name == "inspect_wall"
            else {"h_W_m2K": None, "joint_id": None, "basis_note": None}
        )
        tools_meta.append({
            "name": name,
            "schema_id": f"{TOOL_CATALOG_SCHEMA_VERSION}:{name}",
            "schema_version": TOOL_CATALOG_SCHEMA_VERSION,
            "description": str(fn["description"]),
            "definition": item,
            "defaults": defaults,
            "authority_class": "read_only",
            "units": "SI (m, K, W)",
            "restrictions": [
                "Read-only against cached built-in sample wall snapshot",
                "Cannot modify geometry, materials, boundaries, approvals, or solver runs",
            ],
            "sha256": digest(item),
        })
    return {
        "catalog_id": f"cat-{catalog_hash[:12]}",
        "schema_version": TOOL_CATALOG_SCHEMA_VERSION,
        "sha256": catalog_hash,
        "hash_algorithm": "sha256-canonical-json/1",
        "authority_class": "read_only",
        "units": "SI (m, K, W)",
        "allowed_tools": sorted(ALLOWED_TOOLS),
        "restrictions": [
            "Built-in wall samples only (wall, wall_asymmetric)",
            "No model edits, approvals, or finite-element solver dispatch",
        ],
        "tools": tools_meta,
    }


def _is_finite_num(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _is_pos_finite(value: Any) -> bool:
    return _is_finite_num(value) and float(value) > 0.0


def _fmt_num(val: float) -> str:
    if abs(val) < 1e-12:
        return "0"
    rounded = float(f"{val:.6g}")
    if abs(rounded) >= 1000.0 and rounded.is_integer():
        return f"{int(rounded):,}"
    return f"{rounded:g}"


def is_live_eligible_snapshot(snapshot: dict[str, Any] | None) -> bool:
    """Return True only for built-in sample walls (never imported files)."""
    if not isinstance(snapshot, dict):
        return False
    src = (snapshot.get("meta") or {}).get("source")
    if not isinstance(src, dict) or src.get("kind") != "sample":
        return False
    return str(src.get("sample_key") or "") in ELIGIBLE_SAMPLE_KEYS


def extract_wall_model(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    """Extract validated SI 1D steady conduction inputs from a workbench snapshot (B5).

    Uses physical flow area ``A = height * depth`` (never visible section area or
    stretched drawing scale). Returns ``None`` if any required input is missing,
    non-constant, stale, or unsupported.
    """
    if not isinstance(snapshot, dict):
        return None
    meta = snapshot.get("meta") or {}
    if meta.get("analysis") != "planar" or meta.get("solution_kind") != "steady":
        return None

    objects = snapshot.get("objects")
    if not isinstance(objects, list):
        return None

    parts = [o for o in objects if o.get("group") == "Parts" and o.get("status") == "resolved"]
    if len(parts) != 2:
        return None

    for part in parts:
        pm = part.get("meta") or {}
        bbox = pm.get("bbox_m")
        if (
            not _is_pos_finite(pm.get("width_m"))
            or not _is_pos_finite(pm.get("height_m"))
            or not _is_pos_finite(pm.get("depth_m"))
            or not _is_pos_finite(pm.get("k_W_mK"))
            or not isinstance(bbox, list)
            or len(bbox) != 4
            or not all(_is_finite_num(v) for v in bbox)
        ):
            return None

    parts_sorted = sorted(parts, key=lambda p: float(p["meta"]["bbox_m"][0]))
    left_part, right_part = parts_sorted[0], parts_sorted[1]
    lb = [float(v) for v in left_part["meta"]["bbox_m"]]
    rb = [float(v) for v in right_part["meta"]["bbox_m"]]
    if (
        abs(lb[1] - rb[1]) > 1e-5
        or abs(lb[3] - rb[3]) > 1e-5
        or abs(lb[2] - rb[0]) > 1e-4
        or abs(float(left_part["meta"]["depth_m"]) - float(right_part["meta"]["depth_m"])) > 1e-6
    ):
        return None

    contacts = [
        o for o in objects if o.get("group") == "Interfaces" and o.get("status") == "resolved"
    ]
    if len(contacts) != 1:
        return None
    contact = contacts[0]
    cm = contact.get("meta") or {}
    if not _is_pos_finite(cm.get("conductance_W_m2K")) or not _is_pos_finite(cm.get("area_m2")):
        return None

    height_m = float(left_part["meta"]["height_m"])
    depth_m = float(left_part["meta"]["depth_m"])
    expected_area = height_m * depth_m
    contact_area = float(cm["area_m2"])
    if (
        not _is_pos_finite(expected_area)
        or abs(contact_area - expected_area) / expected_area > 0.01
    ):
        return None

    active_bcs = [
        o
        for o in objects
        if o.get("group") == "Loads & conditions"
        and o.get("status") == "resolved"
        and (o.get("meta") or {}).get("active") is not False
    ]
    fixed_bcs = [
        bc for bc in active_bcs if (bc.get("meta") or {}).get("bc_kind") == "FixedTemperature"
    ]
    if len(fixed_bcs) != 2:
        return None

    for bc in active_bcs:
        kind = (bc.get("meta") or {}).get("bc_kind")
        if kind not in ("FixedTemperature", "Adiabatic"):
            return None

    def _matches_side(bc: dict[str, Any], side: str, part_name: str) -> bool:
        bm = bc.get("meta") or {}
        owners = bm.get("owners") or []
        return bm.get("side") == side or part_name in owners

    left_bc = next(
        (bc for bc in fixed_bcs if _matches_side(bc, "Left", str(left_part["name"]))),
        None,
    )
    right_bc = next(
        (bc for bc in fixed_bcs if _matches_side(bc, "Right", str(right_part["name"]))),
        None,
    )
    if left_bc is None or right_bc is None or left_bc["id"] == right_bc["id"]:
        return None

    t_left = (left_bc.get("meta") or {}).get("temperature_K")
    t_right = (right_bc.get("meta") or {}).get("temperature_K")
    if not _is_finite_num(t_left) or not _is_finite_num(t_right):
        return None
    t_left_f = float(t_left)
    t_right_f = float(t_right)
    if abs(t_left_f - t_right_f) < 1e-9:
        return None

    uncovered_objs = [o for o in objects if o.get("group") == "Uncovered exteriors"]
    adiabatic_bcs = [
        bc for bc in active_bcs if (bc.get("meta") or {}).get("bc_kind") == "Adiabatic"
    ]
    counts = meta.get("counts") or {}
    uncov_groups = int(counts.get("uncovered_edge_groups") or (1 if uncovered_objs else 0))

    left_w = float(left_part["meta"]["width_m"])
    right_w = float(right_part["meta"]["width_m"])
    left_is_hot = t_left_f > t_right_f
    rev = (snapshot.get("study") or {}).get("revision")

    return {
        "model_name": str(meta.get("model_name") or "Wall"),
        "sample_key": str((meta.get("source") or {}).get("sample_key") or ""),
        "source_label": str(
            (meta.get("source") or {}).get("label") or meta.get("model_name") or ""
        ),
        "source_revision": int(rev) if isinstance(rev, int) and not isinstance(rev, bool) else None,
        "leftPart": {
            "id": str(left_part["id"]),
            "name": str(left_part["name"]),
            "width_m": left_w,
            "height_m": height_m,
            "depth_m": depth_m,
            "section_area_m2": float(
                left_part["meta"].get("section_area_m2") or (left_w * height_m)
            ),
            "material": str(left_part["meta"].get("material") or ""),
            "k_W_mK": float(left_part["meta"]["k_W_mK"]),
        },
        "rightPart": {
            "id": str(right_part["id"]),
            "name": str(right_part["name"]),
            "width_m": right_w,
            "height_m": height_m,
            "depth_m": depth_m,
            "section_area_m2": float(
                right_part["meta"].get("section_area_m2") or (right_w * height_m)
            ),
            "material": str(right_part["meta"].get("material") or ""),
            "k_W_mK": float(right_part["meta"]["k_W_mK"]),
        },
        "contact": {
            "id": str(contact["id"]),
            "name": str(contact["name"]),
            "conductance_W_m2K": float(cm["conductance_W_m2K"]),
            "area_m2": contact_area,
            "between": list(cm.get("between") or [left_part["name"], right_part["name"]]),
        },
        "leftBc": {
            "id": str(left_bc["id"]),
            "name": str(left_bc["name"]),
            "side": "Left",
            "temperature_K": t_left_f,
        },
        "rightBc": {
            "id": str(right_bc["id"]),
            "name": str(right_bc["name"]),
            "side": "Right",
            "temperature_K": t_right_f,
        },
        "adiabaticEdges": [
            {
                "id": str(bc["id"]),
                "name": str(bc["name"]),
                "side": str((bc.get("meta") or {}).get("side") or "Horizontal"),
            }
            for bc in adiabatic_bcs
        ],
        "uncoveredObjs": [
            {
                "id": str(o["id"]),
                "name": str(o["name"]),
                "side": str((o.get("meta") or {}).get("side") or "Exterior"),
                "owner": str((o.get("meta") or {}).get("owner") or ""),
            }
            for o in uncovered_objs
        ],
        "uncoveredEdgeGroups": uncov_groups,
        "area_m2": contact_area,
        "height_m": height_m,
        "depth_m": depth_m,
        "totalWidth_m": left_w + right_w,
        "T_left_K": t_left_f,
        "T_right_K": t_right_f,
        "T_hot_K": t_left_f if left_is_hot else t_right_f,
        "T_cold_K": t_right_f if left_is_hot else t_left_f,
        "leftIsHot": left_is_hot,
        "baseline_h_W_m2K": float(cm["conductance_W_m2K"]),
    }


def compute_1d_conduction(wall: dict[str, Any] | None, h_W_m2K: Any) -> dict[str, Any] | None:
    """Compute exact SI 1D steady series conduction for a validated two-slab wall (B5).

    Formulas (SI: m, K, W):
      A = height * depth
      R_i = L_i / (k_i * A)
      R_joint = 1 / (h * A)
      R_total = R_left + R_joint + R_right
      Q_signed = (T_left - T_right) / R_total
      Q_W = abs(Q_signed)
      dT_joint_K = Q_W * R_joint
      T_left_joint_K = T_left - Q_signed * R_left
      T_right_joint_K = T_right + Q_signed * R_right
    """
    if not isinstance(wall, dict) or not _is_pos_finite(h_W_m2K):
        return None
    h = float(h_W_m2K)
    if h < MIN_CONDUCTANCE_W_M2K or h > MAX_CONDUCTANCE_W_M2K:
        return None

    area = float(wall["area_m2"])
    left = wall["leftPart"]
    right = wall["rightPart"]
    if not (
        _is_pos_finite(area)
        and _is_pos_finite(left["k_W_mK"])
        and _is_pos_finite(right["k_W_mK"])
    ):
        return None

    r_left = float(left["width_m"]) / (float(left["k_W_mK"]) * area)
    r_right = float(right["width_m"]) / (float(right["k_W_mK"]) * area)
    r_joint = 1.0 / (h * area)
    r_total = r_left + r_joint + r_right
    if not _is_pos_finite(r_total):
        return None

    t_left = float(wall["T_left_K"])
    t_right = float(wall["T_right_K"])
    q_signed = (t_left - t_right) / r_total
    q_w = abs(q_signed)
    dt_joint = q_w * r_joint
    t_left_joint = t_left - q_signed * r_left
    t_right_joint = t_right + q_signed * r_right

    if not all(
        _is_finite_num(v)
        for v in (r_left, r_right, r_joint, r_total, q_w, dt_joint, t_left_joint, t_right_joint)
    ):
        return None

    return {
        "h_W_m2K": h,
        "area_m2": area,
        "R_left_K_W": r_left,
        "R_right_K_W": r_right,
        "R_joint_K_W": r_joint,
        "R_total_K_W": r_total,
        "Q_W": q_w,
        "dT_joint_K": dt_joint,
        "T_left_joint_K": t_left_joint,
        "T_right_joint_K": t_right_joint,
        "profile_x_m": [
            0.0,
            float(left["width_m"]),
            float(left["width_m"]),
            float(wall["totalWidth_m"]),
        ],
        "profile_T_K": [t_left, t_left_joint, t_right_joint, t_right],
    }


def _boundary_assumption_text(wall: dict[str, Any]) -> str:
    uncov = wall["uncoveredObjs"]
    if not uncov:
        return "Both horizontal edges have explicitly assigned adiabatic conditions (q = 0 W/m²)."
    n_seg = len(uncov)
    n_edges = int(wall["uncoveredEdgeGroups"] or 1)
    edge_phrase = f"{n_edges} unassigned physical edge ({n_seg} segment{'' if n_seg == 1 else 's'})"
    return (
        f"Current 1D steady conduction formulation assumes zero heat flux along the "
        f"{edge_phrase} (implicit q = 0; no condition was assigned there, distinct from "
        f"explicitly assigned insulation)."
    )


MAX_BASIS_NOTE_CHARS = 240


def _geometry_case_summary(wall: dict[str, Any]) -> str:
    lw = wall["leftPart"]["width_m"] * 1000.0
    rw = wall["rightPart"]["width_m"] * 1000.0
    if abs(lw - rw) < 1e-6:
        return f"Both slabs {_fmt_num(lw)} mm"
    lname = wall["leftPart"]["name"]
    rname = wall["rightPart"]["name"]
    return f"{lname} {_fmt_num(lw)} mm + {rname} {_fmt_num(rw)} mm"


def build_evidence_record(
    wall: dict[str, Any],
    *,
    calc_id: str,
    primary: dict[str, Any],
    baseline: dict[str, Any] | None = None,
    assistant_basis_note: str | None = None,
) -> dict[str, Any]:
    """Build an immutable WB-09/WB-10 compatible SI calculation evidence dict."""
    rev = wall.get("source_revision")
    rev_tag = rev_name(rev) if rev is not None else "baseline"
    kind = "comparison" if baseline is not None else "baseline"
    geom_desc = _geometry_case_summary(wall)
    if kind == "comparison" and baseline is not None:
        label = (
            f"ThermalFEA · Joint trial only · h = {_fmt_num(primary['h_W_m2K'])} W/(m²·K) · "
            f"{geom_desc} ({rev_tag}: baseline {_fmt_num(baseline['h_W_m2K'])})"
        )
        executed_case = (
            f"ThermalFEA · Joint trial only · h = {_fmt_num(primary['h_W_m2K'])} W/(m²·K) · "
            f"{geom_desc}"
        )
        pct_q = ((primary["Q_W"] - baseline["Q_W"]) / baseline["Q_W"]) * 100.0
    else:
        label = (
            f"ThermalFEA · Baseline only · h = {_fmt_num(primary['h_W_m2K'])} W/(m²·K) · "
            f"{geom_desc} ({rev_tag})"
        )
        executed_case = (
            f"ThermalFEA · Baseline only · h = {_fmt_num(primary['h_W_m2K'])} W/(m²·K) · "
            f"{geom_desc}"
        )
        pct_q = 0.0

    has_unassigned = bool(wall["uncoveredObjs"])
    return {
        "id": calc_id,
        "kind": kind,
        "label": label,
        "executedCase": executed_case,
        "assistantBasisNote": assistant_basis_note,
        "sourceRevision": rev,
        "targetId": wall["contact"]["id"],
        "targetName": wall["contact"]["name"],
        "pctHeatRate": pct_q,
        "inputs": {
            "leftPart": {
                "name": wall["leftPart"]["name"],
                "width_m": wall["leftPart"]["width_m"],
                "k_W_mK": wall["leftPart"]["k_W_mK"],
            },
            "rightPart": {
                "name": wall["rightPart"]["name"],
                "width_m": wall["rightPart"]["width_m"],
                "k_W_mK": wall["rightPart"]["k_W_mK"],
            },
            "contactName": wall["contact"]["name"],
            "area_m2": wall["area_m2"],
            "height_m": wall["height_m"],
            "depth_m": wall["depth_m"],
            "T_left_K": wall["T_left_K"],
            "T_right_K": wall["T_right_K"],
            "T_hot_K": wall["T_hot_K"],
            "T_cold_K": wall["T_cold_K"],
            "uncoveredCount": len(wall["uncoveredObjs"]),
            "uncoveredEdgeGroups": int(wall["uncoveredEdgeGroups"]),
        },
        "assumptions": {
            "hasUnassignedEdge": has_unassigned,
            "topEdgeAssumed": has_unassigned,
            "boundaryBasis": _boundary_assumption_text(wall),
        },
        "primary": primary,
        "baseline": baseline,
    }


def summarize_attached_object(
    snapshot: dict[str, Any],
    object_id: str,
) -> dict[str, Any] | None:
    """Return minimal authorized engineering properties for one explicitly attached object."""
    if not isinstance(object_id, str) or not object_id.strip():
        return None
    obj = next((o for o in snapshot.get("objects") or [] if o.get("id") == object_id), None)
    if obj is None:
        return None

    meta = obj.get("meta") or {}
    out: dict[str, Any] = {
        "id": str(obj["id"]),
        "name": str(obj["name"]),
        "kind": str(obj.get("kind") or ""),
        "group": str(obj.get("group") or ""),
        "status": str(obj.get("status") or ""),
    }
    group = out["group"]
    if group == "Parts":
        out["properties_SI"] = {
            "width_m": meta.get("width_m"),
            "height_m": meta.get("height_m"),
            "depth_m": meta.get("depth_m"),
            "section_area_m2": meta.get("section_area_m2"),
            "material": meta.get("material"),
            "k_W_mK": meta.get("k_W_mK"),
        }
    elif group == "Interfaces":
        out["properties_SI"] = {
            "between": meta.get("between"),
            "area_m2": meta.get("area_m2"),
            "conductance_W_m2K": meta.get("conductance_W_m2K"),
            "resistance_K_W": meta.get("resistance_K_W"),
        }
    elif group == "Loads & conditions":
        out["properties_SI"] = {
            "bc_kind": meta.get("bc_kind"),
            "active": meta.get("active"),
            "side": meta.get("side"),
            "owners": meta.get("owners"),
            "area_m2": meta.get("area_m2"),
            "temperature_K": meta.get("temperature_K"),
        }
    elif group == "Uncovered exteriors":
        out["properties_SI"] = {
            "treatment": "implicit_zero_flux (no active BC assigned; not explicit adiabatic)",
            "side": meta.get("side"),
            "owner": meta.get("owner"),
        }
    elif group == "Materials":
        out["properties_SI"] = {
            "k_W_mK": meta.get("k_W_mK"),
            "steady_unused_rho_cp": bool(meta.get("steady_unused_rho_cp")),
        }
    return out


def _inspect_wall_tool(
    snapshot: dict[str, Any],
    wall: dict[str, Any],
    arguments: dict[str, Any],
) -> tuple[bool, dict[str, Any], str]:
    allowed_keys = {"object_id"}
    extra = set(arguments) - allowed_keys
    if extra:
        return (
            False,
            {"error": f"Unknown argument(s) for inspect_wall: {sorted(extra)}"},
            "rejected",
        )

    obj_id = arguments.get("object_id")
    if obj_id is not None:
        if not isinstance(obj_id, str) or not obj_id.strip():
            return (
                False,
                {"error": "object_id must be a non-empty string when provided."},
                "rejected",
            )
        item = summarize_attached_object(snapshot, obj_id.strip())
        if item is None:
            return (
                False,
                {"error": f"No object with id {obj_id!r} exists in this snapshot."},
                "rejected",
            )
        return (
            True,
            {"scope": "object", "units": "SI (m, K, W)", "object": item},
            f"Inspected {item['name']}",
        )

    payload = {
        "scope": "wall_summary",
        "units": "SI (m, K, W)",
        "model_name": wall["model_name"],
        "sample_key": wall["sample_key"],
        "source_revision": wall["source_revision"],
        "analysis": "planar",
        "solution_kind": "steady",
        "flow_area_m2": wall["area_m2"],
        "height_m": wall["height_m"],
        "depth_m": wall["depth_m"],
        "total_width_m": wall["totalWidth_m"],
        "parts": [wall["leftPart"], wall["rightPart"]],
        "joint": {
            "id": wall["contact"]["id"],
            "name": wall["contact"]["name"],
            "between": wall["contact"]["between"],
            "area_m2": wall["contact"]["area_m2"],
            "conductance_W_m2K": wall["contact"]["conductance_W_m2K"],
            "resistance_K_W": 1.0
            / (wall["contact"]["conductance_W_m2K"] * wall["contact"]["area_m2"]),
        },
        "fixed_temperatures": [wall["leftBc"], wall["rightBc"]],
        "explicit_adiabatic_edges": wall["adiabaticEdges"],
        "uncovered_exteriors": {
            "edge_groups": wall["uncoveredEdgeGroups"],
            "segment_count": len(wall["uncoveredObjs"]),
            "segments": wall["uncoveredObjs"],
            "note": _boundary_assumption_text(wall),
        },
        "read_only": True,
    }
    return True, payload, f"Inspected {wall['model_name']} summary"


def _clean_basis_note(raw: Any) -> str | None:
    """Extract optional bounded display metadata; fall back to None if malformed (B5)."""
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split()).strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_BASIS_NOTE_CHARS:
        return cleaned[: MAX_BASIS_NOTE_CHARS - 1].rstrip() + "…"
    return cleaned


def _compare_joint_tool(
    wall: dict[str, Any],
    arguments: dict[str, Any],
    calc_id_factory: Callable[[], str],
) -> tuple[bool, dict[str, Any], dict[str, Any] | None, str]:
    # Strip optional display-only basis_note before strict numerical dispatch (B5).
    raw_basis_note = arguments.get("basis_note")
    basis_note = _clean_basis_note(raw_basis_note)
    numeric_args = {k: v for k, v in arguments.items() if k != "basis_note"}
    allowed_keys = {"h_W_m2K", "joint_id"}
    extra = set(numeric_args) - allowed_keys
    if extra:
        return (
            False,
            {"error": f"Unknown argument(s) for compare_joint: {sorted(extra)}"},
            None,
            "rejected",
        )

    joint_id = numeric_args.get("joint_id")
    if joint_id is not None:
        if not isinstance(joint_id, str) or joint_id.strip() != wall["contact"]["id"]:
            return (
                False,
                {
                    "error": (
                        f"Invalid joint_id {joint_id!r}; current joint id is "
                        f"{wall['contact']['id']!r}."
                    )
                },
                None,
                "rejected",
            )

    base_calc = compute_1d_conduction(wall, wall["baseline_h_W_m2K"])
    if base_calc is None:
        return (
            False,
            {"error": "Baseline 1D steady conduction calculation is unavailable."},
            None,
            "error",
        )

    if "h_W_m2K" not in numeric_args:
        calc_id = calc_id_factory()
        ev = build_evidence_record(
            wall,
            calc_id=calc_id,
            primary=base_calc,
            baseline=None,
            assistant_basis_note=basis_note,
        )
        result = {
            "calculation_id": calc_id,
            "mode": "baseline_only",
            "executed_case": ev["executedCase"],
            "model_basis": "1D steady series conduction (no FEM solve; source model unchanged)",
            "units": "SI (m, K, W)",
            "source_revision": wall["source_revision"],
            "baseline": base_calc,
            "boundary_assumption": ev["assumptions"]["boundaryBasis"],
        }
        return True, result, ev, f"Baseline 1D estimate ({base_calc['Q_W']:.2f} W)"

    raw_h = numeric_args["h_W_m2K"]
    if raw_h is None or isinstance(raw_h, bool) or not _is_finite_num(raw_h):
        return (
            False,
            {"error": "h_W_m2K must be a finite number in W/(m^2*K) (no booleans or nulls)."},
            None,
            "rejected",
        )
    h_val = float(raw_h)
    if h_val < MIN_CONDUCTANCE_W_M2K or h_val > MAX_CONDUCTANCE_W_M2K:
        return (
            False,
            {
                "error": (
                    f"h_W_m2K must be between {MIN_CONDUCTANCE_W_M2K} and "
                    f"{int(MAX_CONDUCTANCE_W_M2K):,} W/(m^2*K); got {h_val}."
                )
            },
            None,
            "rejected",
        )

    trial_calc = compute_1d_conduction(wall, h_val)
    if trial_calc is None:
        return (
            False,
            {"error": f"Trial conductance {h_val} W/(m^2*K) could not be evaluated cleanly."},
            None,
            "rejected",
        )

    calc_id = calc_id_factory()
    base_h = wall["baseline_h_W_m2K"]
    is_same_as_base = abs(h_val - base_h) <= max(1e-9, base_h * 1e-9)
    ev = build_evidence_record(
        wall,
        calc_id=calc_id,
        primary=trial_calc,
        baseline=None if is_same_as_base else base_calc,
        assistant_basis_note=basis_note,
    )
    pct_q = ((trial_calc["Q_W"] - base_calc["Q_W"]) / base_calc["Q_W"]) * 100.0
    result = {
        "calculation_id": calc_id,
        "mode": "baseline_only" if is_same_as_base else "hypothetical_comparison",
        "executed_case": ev["executedCase"],
        "model_basis": "1D steady series conduction (no FEM solve; source model unchanged)",
        "units": "SI (m, K, W)",
        "source_revision": wall["source_revision"],
        "joint": wall["contact"]["name"],
        "baseline": base_calc,
        "hypothetical": trial_calc,
        "heat_rate_change_pct": pct_q,
        "boundary_assumption": ev["assumptions"]["boundaryBasis"],
    }
    summary = (
        f"Baseline 1D estimate ({base_calc['Q_W']:.2f} W)"
        if is_same_as_base
        else f"Compared h = {_fmt_num(h_val)} W/(m²·K) ({trial_calc['Q_W']:.2f} W, {pct_q:+.1f}%)"
    )
    return True, result, ev, summary


def run_read_only_tool(
    snapshot: dict[str, Any],
    wall: dict[str, Any],
    tool_name: str,
    arguments: Any,
    *,
    calc_id_factory: Callable[[], str],
) -> tuple[bool, dict[str, Any], dict[str, Any] | None, str]:
    """Dispatch one allowlisted read-only tool against a cached wall snapshot (B4).

    Returns ``(ok, tool_result_payload, calculation_evidence_or_none, short_summary)``.
    """
    if tool_name not in ALLOWED_TOOLS:
        return (
            False,
            {"error": f"Tool {tool_name!r} is not allowed in read-only Workbench mode."},
            None,
            f"Blocked unknown tool {tool_name}",
        )
    if not isinstance(arguments, dict):
        return (
            False,
            {"error": f"Arguments for {tool_name} must be a JSON object."},
            None,
            "Invalid tool arguments",
        )

    if tool_name == "inspect_wall":
        ok, payload, summary = _inspect_wall_tool(snapshot, wall, arguments)
        return ok, payload, None, summary

    return _compare_joint_tool(wall, arguments, calc_id_factory)


# ---------------------------------------------------------------------------
# Registry entries for the two historical wall tools (2C.1). The catalog snapshot is the
# unchanged ``build_tool_catalog_snapshot()`` so the historical catalog identity holds.
# ---------------------------------------------------------------------------


def _wall_executor(name: str) -> Callable[[Any, Any, Callable[[], str]], ToolResult]:
    def _run(ctx: Any, arguments: Any, calc_id_factory: Callable[[], str]) -> ToolResult:
        ok, payload, ev, summary = run_read_only_tool(
            ctx.snapshot, ctx.wall, name, arguments, calc_id_factory=calc_id_factory
        )
        return ToolResult(ok=ok, payload=payload, summary=summary, evidence=ev)

    return _run


def _inspect_wall_target(args: Any) -> str:
    return str(args.get("object_id") or "wall summary")


def _compare_joint_target(args: Any) -> str:
    h_arg = args.get("h_W_m2K")
    return f"h = {h_arg} W/(m²·K)" if h_arg is not None else "source baseline"


def wall_tool_catalog() -> ToolCatalog:
    """Frozen two-tool catalog for the built-in sample walls (historical identity)."""
    by_name = {item["function"]["name"]: item for item in TOOL_SCHEMAS}
    specs = [
        ToolSpec(
            name="inspect_wall",
            definition=copy.deepcopy(by_name["inspect_wall"]),
            version=TOOL_CATALOG_SCHEMA_VERSION,
            execute=_wall_executor("inspect_wall"),
            target_desc=_inspect_wall_target,
            defaults={"object_id": None},
        ),
        ToolSpec(
            name="compare_joint",
            definition=copy.deepcopy(by_name["compare_joint"]),
            version=TOOL_CATALOG_SCHEMA_VERSION,
            execute=_wall_executor("compare_joint"),
            target_desc=_compare_joint_target,
            defaults={"h_W_m2K": None, "joint_id": None, "basis_note": None},
        ),
    ]
    return ToolCatalog(specs=tuple(specs), snapshot=build_tool_catalog_snapshot())
