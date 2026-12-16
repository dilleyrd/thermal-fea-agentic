"""Read-only Workbench snapshot exporter and localhost viewer server (Increment 1).

Exports a versioned JSON snapshot (``workbench-snapshot/1``) from a real ThermalFEA
:class:`~thermalfea.model.model.Model` (and optional :class:`~thermalfea.study.Study`),
keeping engineering data, build-scoped geometry handles, study state and browser
presentation cleanly separated with zero third-party web dependencies.

Future concurrency note
-----------------------
Increment 1 runs ``api.build()`` synchronously inside one snapshot builder or single-user
localhost server. Process-wide :class:`~thermalfea.geometry.gmsh_session.GmshSession`
ownership and multi-request concurrency remain an open architectural item for later live
server increments.
"""

from __future__ import annotations

import argparse
import http.server
import json
import logging
import math
import mimetypes
import socketserver
import sys
import tempfile
import threading
import urllib.parse
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import api
from ..core.functions import Constant
from ..geometry.builder import BuiltGeometry
from ..geometry.loops import surface_loops
from ..model.identity import ensure_ids
from ..model.model import Model
from . import Study, authority, inspect, open_study
from .record import now
from .samples import SAMPLES, build_sample

log = logging.getLogger(__name__)

SCHEMA_VERSION = "workbench-snapshot/1"
_PART_PALETTE = ("#e97a51", "#368cc3", "#4ca68a", "#8d74c7", "#d98f2b", "#4e8fa6")
_BC_COLORS = {
    "FixedTemperature": "#c4452b",
    "HeatFlux": "#d96b27",
    "HeatFlow": "#d96b27",
    "Convection": "#2c7fb8",
    "Adiabatic": "#5e7a8a",
    "Radiation": "#a64d79",
}


def _repo_web_dir() -> Path:
    """Locate ``web/workbench`` next to the repository root."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        cand = parent / "web" / "workbench"
        if cand.is_dir():
            return cand
    raise FileNotFoundError("web/workbench directory was not found")


def _const_float(value: Any) -> float | None:
    if isinstance(value, Constant):
        v = float(value.value)
        return v if math.isfinite(v) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    return None


def _field(
    label: str,
    value: Any,
    *,
    unit: str | None = None,
    kind: str = "text",
    si_K: float | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    if value is None:
        return {
            "label": label,
            "value": None,
            "unit": unit,
            "kind": kind,
            "unavailable": True,
            "reason": reason or "Unavailable",
        }
    out: dict[str, Any] = {
        "label": label,
        "value": value,
        "unit": unit,
        "kind": kind,
        "unavailable": False,
    }
    if si_K is not None:
        out["si_K"] = float(si_K)
    return out


def _selection_status(preview: dict[str, Any] | None) -> str:
    if preview is None:
        return "not_evaluated"
    state = str(preview.get("state") or "").lower()
    if state in ("resolved", "ok", "valid") and preview.get("tags"):
        return "resolved"
    if state == "empty" or (state in ("resolved", "ok", "valid") and not preview.get("tags")):
        return "empty"
    if state in ("stale", "invalid", "unresolved", "missing", "error"):
        return "stale"
    return "resolved" if preview.get("tags") else "not_evaluated"


def _safe_preview(model: Model, built: BuiltGeometry, selection_name: str) -> dict[str, Any] | None:
    if not selection_name or selection_name not in model.selections:
        return {"state": "stale", "dim": 1, "tags": [], "issues": ["missing selection"]}
    try:
        return api.preview_selection(model, built, selection_name)
    except Exception as exc:  # noqa: BLE001 (surface stale/broken selection honestly)
        log.debug("preview_selection failed for %s: %s", selection_name, exc)
        sel = model.selections[selection_name]
        return {"state": "stale", "dim": sel.dim, "tags": [], "issues": [str(exc)]}


def _study_state(
    model: Model,
    built: BuiltGeometry,
    study: Study | None,
    audit_issues: list[dict[str, Any]],
    contact_uid_by_name: dict[str, str],
) -> dict[str, Any]:
    """Build a Qt-free study and workflow projection from actual backend state."""
    if study is None:
        return {
            "present": False,
            "read_only": True,
            "title": model.name or "Standalone model",
            "status": "standalone",
            "revision": None,
            "objective": None,
            "plan": [],
            "proposals": [],
            "decisions": [],
            "runs": [],
            "verdicts": [],
            "budget": None,
            "audit_issues": audit_issues,
            "workflow": _derive_workflow(
                present=False,
                status="standalone",
                proposals=[],
                decisions=[],
                runs=[],
                verdicts=[],
            ),
        }

    data = study.record.data
    session = study.session
    current = {None: session.current_digest(None)}
    for vname in data.get("variants", {}):
        current[vname] = session.current_digest(vname)

    proposals_out = []
    for p in sorted(data["proposals"].values(), key=lambda x: x.get("created", 0.0))[-25:]:
        targets = []
        for t in p.get("targets") or []:
            tcopy = dict(t)
            cname = tcopy.get("contact")
            if cname and cname in contact_uid_by_name:
                tcopy["object_id"] = contact_uid_by_name[cname]
            targets.append(tcopy)
        proposals_out.append({
            "id": p.get("id"),
            "tool": p.get("tool"),
            "title": p.get("title"),
            "status": p.get("status"),
            "variant": p.get("variant"),
            "base_revision": p.get("base_revision"),
            "changes": p.get("changes"),
            "targets": targets,
            "assumptions": p.get("assumptions") or [],
            "invalidates": p.get("invalidates") or [],
            "authority": p.get("authority"),
            "stale_reason": p.get("stale_reason"),
            "needs": session.requirement(p),
        })

    runs_out = [
        {
            "run_id": r["run_id"],
            "label": r.get("label"),
            "variant": r.get("variant"),
            "state": r.get("state"),
            "progress": r.get("progress"),
            "current": r.get("basis_physical") == current.get(r.get("variant")),
            "error": r.get("error") or r.get("reason"),
        }
        for r in data.get("runs", {}).values()
    ]
    verdicts_out = [
        {
            "verdict_id": v["id"],
            "run_id": v["run_id"],
            "label": data.get("runs", {}).get(v["run_id"], {}).get("label"),
            "overall": v.get("overall"),
            "rows": v.get("rows") or [],
        }
        for v in data.get("verdicts", [])
    ]
    open_decisions = [d for d in data.get("decisions", {}).values() if d.get("status") == "open"]
    workflow = _derive_workflow(
        present=True,
        status=str(data.get("status") or "draft"),
        proposals=proposals_out,
        decisions=open_decisions,
        runs=runs_out,
        verdicts=verdicts_out,
    )
    return {
        "present": True,
        "read_only": True,
        "title": data.get("title") or model.name,
        "status": data.get("status"),
        "revision": session.revision(),
        "objective": (data.get("objective") or {}).get("current"),
        "plan": (data.get("plan") or {}).get("steps") or [],
        "proposals": proposals_out,
        "decisions": open_decisions,
        "runs": runs_out,
        "verdicts": verdicts_out,
        "budget": authority.budget_state(study.record),
        "audit_issues": audit_issues,
        "workflow": workflow,
    }


def _derive_workflow(
    *,
    present: bool,
    status: str,
    proposals: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    verdicts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Derive honest workflow stage and responsibility from actual study state."""
    open_props = [p for p in proposals if p.get("status") == "proposed"]
    stale_props = [p for p in proposals if p.get("status") == "stale"]
    active_runs = [r for r in runs if r.get("state") in ("queued", "running")]
    current_complete = [r for r in runs if r.get("state") == "complete" and r.get("current")]
    failed_runs = [r for r in runs if r.get("state") in ("failed", "error", "cancelled")]

    if not present:
        stage = "inspect"
        owner = "Engineer (read-only)"
        tone = "teal"
        headline = "Inspecting standalone model"
        summary = "Loaded real backend geometry and assignments. No study session is attached."
    elif active_runs:
        stage = "solve"
        owner = "Solver active"
        tone = "blue"
        headline = f"Solver running ({len(active_runs)} active job)"
        summary = "Solver execution is managed by the Python backend."
    elif open_props or decisions:
        stage = "review"
        owner = "Engineer review required (read-only here)"
        tone = "amber"
        headline = open_props[0]["title"] if open_props else "Open analyst decision"
        summary = (
            "Approval and application stay in the Python desktop/CLI backend during "
            "Increment 1."
        )
    elif current_complete and verdicts:
        stage = "evaluate"
        owner = "Engineer evaluation"
        tone = "teal"
        headline = "Current solved evidence available"
        summary = f"{len(current_complete)} current run(s) and {len(verdicts)} verdict(s) recorded."
    elif current_complete:
        stage = "evaluate"
        owner = "Engineer evaluation"
        tone = "teal"
        headline = "Current run complete (unverified)"
        summary = "Run finished on the current revision; formal verification is not yet recorded."
    elif stale_props:
        stage = "review"
        owner = "Blocked (stale proposal)"
        tone = "red"
        headline = "Proposal out of date"
        summary = "A newer model revision invalidated an earlier proposal."
    elif failed_runs:
        stage = "solve"
        owner = "Blocked (run failed)"
        tone = "red"
        headline = "No current solved result"
        summary = "Latest solve did not complete; do not rely on historical results."
    elif status == "confirmed":
        stage = "solve"
        owner = "Ready for analysis (read-only here)"
        tone = "teal"
        headline = "Confirmed baseline ready"
        summary = "Model is confirmed with no pending proposals. Solver dispatch is deferred."
    else:
        stage = "inspect"
        owner = "Engineer inspection (draft)"
        tone = "teal"
        headline = "Draft model inspection"
        summary = "Verify geometry, materials, interfaces and boundary conditions."

    order = ["define", "inspect", "review", "solve", "evaluate"]
    active_idx = order.index(stage)
    stages = []
    for idx, key in enumerate(order):
        if idx < active_idx:
            st = "complete"
            note = "Recorded"
        elif idx == active_idx:
            st = "current"
            note = owner
        else:
            st = "upcoming"
            note = "Deferred / pending"
        stages.append({"id": key, "label": key.title(), "state": st, "note": note})

    return {
        "active_stage": stage,
        "owner": owner,
        "tone": tone,
        "headline": headline,
        "summary": summary,
        "stages": stages,
    }


def build_workbench_snapshot(
    model: Model,
    built: BuiltGeometry | None = None,
    *,
    study: Study | None = None,
    source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export a versioned, JSON-serializable Workbench snapshot from real backend data.

    Parameters
    ----------
    model : Model
        Authoritative ThermalFEA model (SI units internally, temperatures in K).
    built : BuiltGeometry, optional
        Pre-built OpenCASCADE/Gmsh geometry; built automatically via :func:`api.build`
        if omitted.
    study : Study, optional
        Optional study session supplying real revisions, proposals, runs and budget.
    source : dict, optional
        Metadata describing where the model came from (sample key or file path).
    """
    ensure_ids(model)
    if built is None:
        built = api.build(model)

    facts = api.inspect_geometry(model, built)
    summary = inspect.model_summary(model)
    cov = api.coverage_audit(model, built)
    raw_issues = api.validate(model, built)
    audit_issues = [
        {
            "severity": i.severity,
            "code": i.code,
            "kind": i.kind,
            "name": i.name,
            "message": i.message,
        }
        for i in raw_issues
    ]

    loops_by_surf = surface_loops(built)
    domain_by_tag = {int(d["tag"]): d for d in facts.get("domains", [])}
    boundary_by_tag = {int(b["tag"]): b for b in facts.get("boundaries", [])}
    region_by_sel = {r.selection: r for r in model.regions}

    # Map surface tags -> part uid / name / material
    part_color: dict[str, str] = {}
    surf_owner: dict[int, dict[str, Any]] = {}
    for idx, part in enumerate(model.parts):
        part_color[part.uid] = _PART_PALETTE[idx % len(_PART_PALETTE)]
        for sel_name in part.selections:
            prev = _safe_preview(model, built, sel_name)
            reg = region_by_sel.get(sel_name)
            for tag in (prev or {}).get("tags", []):
                surf_owner[int(tag)] = {
                    "part_uid": part.uid,
                    "part_name": part.name,
                    "material": reg.material if reg else None,
                    "thickness_m": (
                        float(reg.thickness) if (reg and not model.axisymmetric) else None
                    ),
                }

    # Build geometry payload (SI meters, build-scoped tags)
    surfaces_geo = []
    for stag in sorted(built.surfaces):
        d = domain_by_tag.get(stag, {})
        fp = built.surfaces[stag]
        own = surf_owner.get(stag, {})
        surfaces_geo.append({
            "tag": int(stag),
            "loops": loops_by_surf.get(stag, []),
            "area_m2": float(fp.measure),
            "center_m": [float(fp.center[0]), float(fp.center[1])],
            "bbox_m": [float(fp.bbox[0]), float(fp.bbox[1]),
                       float(fp.bbox[3]), float(fp.bbox[4])],
            "part_uid": own.get("part_uid"),
            "part_name": own.get("part_name") or d.get("part_name"),
            "material": own.get("material"),
        })

    curves_geo = []
    for ctag in sorted(built.curves):
        b = boundary_by_tag.get(ctag, {})
        poly = built.curve_polylines.get(ctag)
        pts = (
            [[float(p[0]), float(p[1])] for p in poly[:, :2]]
            if poly is not None and len(poly) >= 2
            else []
        )
        sides = b.get("sides") or []
        owners = [s.get("part_name") or "unowned" for s in sides]
        area = float(sides[0]["area"]) if sides and sides[0].get("area") is not None else None
        shared = len(b.get("domains", [])) > 1
        curves_geo.append({
            "tag": int(ctag),
            "points": pts,
            "length_m": float(built.curves[ctag].measure),
            "physical_area_m2": area,
            "kind": "shared" if shared else "exterior",
            "owners": owners,
            "domain_tags": [int(dt) for dt in b.get("domains", [])],
        })

    objects: list[dict[str, Any]] = []
    surface_entity_map: dict[str, list[str]] = {}
    curve_entity_map: dict[str, list[str]] = {}
    contact_uid_by_name: dict[str, str] = {}

    def _register_entity(dim: int, tags: list[int], obj_id: str) -> None:
        target_map = surface_entity_map if dim == 2 else curve_entity_map
        for t in tags:
            bucket = target_map.setdefault(str(int(t)), [])
            if obj_id not in bucket:
                bucket.append(obj_id)

    # 1. Parts (persistent Part.uid)
    depths: set[float] = set()
    for part in model.parts:
        all_tags: list[int] = []
        statuses: list[str] = []
        regs = [region_by_sel[s] for s in part.selections if s in region_by_sel]
        mats = sorted({r.material for r in regs if r.material})
        part_depths = sorted({float(r.thickness) for r in regs}) if not model.axisymmetric else []
        depths.update(part_depths)
        for sel_name in part.selections:
            prev = _safe_preview(model, built, sel_name)
            statuses.append(_selection_status(prev))
            all_tags.extend(int(t) for t in (prev or {}).get("tags", []))
        all_tags = sorted(set(all_tags))
        part_status = (
            "stale" if "stale" in statuses else
            "resolved" if all_tags else
            "empty" if "empty" in statuses else "not_evaluated"
        )
        loop_pts = [
            pt
            for t in all_tags
            for loop in loops_by_surf.get(t, [])
            for pt in loop
        ]
        if loop_pts:
            x0 = min(pt[0] for pt in loop_pts)
            y0 = min(pt[1] for pt in loop_pts)
            x1 = max(pt[0] for pt in loop_pts)
            y1 = max(pt[1] for pt in loop_pts)
            dx_mm = round((x1 - x0) * 1000.0, 4)
            dy_mm = round((y1 - y0) * 1000.0, 4)
            dim_text = f"{dx_mm:g} × {dy_mm:g} mm"
            section_area = sum(float(built.surfaces[t].measure) for t in all_tags)
        else:
            dx_mm = 0.0
            dim_text = None
            section_area = None

        k_items = []
        for mname in mats:
            mat = model.materials.get(mname)
            kv = _const_float(mat.k) if mat else None
            k_items.append(
                f"{mname} ({kv:g} W/(m·K))" if kv is not None else f"{mname} (non-constant)"
            )

        fields = [
            _field("Dimensions (x × y)", dim_text, reason="Geometry not resolved"),
            _field(
                "Out-of-plane depth",
                round(part_depths[0] * 1000.0, 6) if len(part_depths) == 1 else None,
                unit="mm",
                kind="number",
                reason="Axisymmetric model" if model.axisymmetric else "Not uniformly assigned",
            ),
            _field(
                "Cross-section area",
                round(section_area, 9) if section_area is not None else None,
                unit="m²",
                kind="number",
                reason="Geometry not resolved",
            ),
            _field(
                "Material",
                ", ".join(k_items) if k_items else None,
                reason="No material assigned",
            ),
            _field("Selections", ", ".join(part.selections) if part.selections else None,
                   reason="No selections"),
        ]
        objects.append({
            "id": part.uid,
            "id_kind": "persistent_uid",
            "group": "Parts",
            "name": part.name,
            "kind": "Part",
            "subtitle": f"{dx_mm:g} mm" if loop_pts else part_status,
            "swatch_color": part_color[part.uid],
            "status": part_status,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 2,
                "tags": all_tags,
            },
            "inspector": fields,
        })
        _register_entity(2, all_tags, part.uid)

    # 2. Interfaces / Contacts (persistent Contact.uid)
    for contact in model.contacts:
        contact_uid_by_name[contact.name] = contact.uid
        prev = _safe_preview(model, built, contact.selection)
        cstatus = _selection_status(prev)
        tags = sorted(int(t) for t in (prev or {}).get("tags", []))
        entries = [boundary_by_tag[t] for t in tags if t in boundary_by_tag]
        markers = inspect.side_markers(facts, entries) if entries else []
        between = [inspect.part_name(model, s) for s in contact.sides]
        h_val = _const_float(contact.conductance)
        area_val = None
        if cstatus == "resolved":
            if prev and isinstance(prev.get("physical_area"), dict):
                area_val = prev["physical_area"].get("value")
            elif entries:
                s0 = entries[0].get("sides") or []
                if s0 and s0[0].get("area") is not None:
                    area_val = sum(
                        float(e["sides"][0]["area"]) for e in entries if e.get("sides")
                    )
        r_val = (
            1.0 / (h_val * area_val)
            if (h_val and area_val and h_val > 0 and area_val > 0)
            else None
        )
        fields = [
            _field(
                "Between",
                " ↔ ".join(between) if between else None,
                reason="Sides not declared",
            ),
            _field(
                "Physical area",
                round(float(area_val), 9) if area_val is not None else None,
                unit="m²",
                kind="number",
                reason="Area unavailable for unresolved interface",
            ),
            _field(
                "Conductance h",
                h_val,
                unit="W/(m²·K)",
                kind="number",
                reason="Non-constant conductance function",
            ),
            _field(
                "Interface resistance 1/(hA)",
                round(r_val, 6) if r_val is not None else None,
                unit="K/W",
                kind="number",
                reason="Requires positive constant conductance and resolved area",
            ),
            _field("Selection", contact.selection),
            _field("Resolution", cstatus),
        ]
        objects.append({
            "id": contact.uid,
            "id_kind": "persistent_uid",
            "group": "Interfaces",
            "name": contact.name,
            "kind": "Contact",
            "subtitle": f"{h_val:g} W/(m²·K)" if h_val is not None else "expression",
            "swatch_color": "#d29210",
            "status": cstatus,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 1,
                "tags": tags,
                "side_markers": markers,
            },
            "inspector": fields,
        })
        _register_entity(1, tags, contact.uid)

    # 3. Explicit Boundary Conditions (persistent BC.uid — including explicit Adiabatic!)
    bc_priority_ids: list[tuple[list[int], str]] = []
    for bc in model.bcs:
        kind_cls = type(bc).__name__
        prev = _safe_preview(model, built, bc.selection)
        bstatus = _selection_status(prev)
        tags = sorted(int(t) for t in (prev or {}).get("tags", []))
        area_val = (
            prev["physical_area"].get("value")
            if (bstatus == "resolved" and prev and isinstance(prev.get("physical_area"), dict))
            else None
        )
        owners = (prev or {}).get("owner_names") or []
        color = _BC_COLORS.get(kind_cls, "#617f8c")
        kind_label = {
            "FixedTemperature": "Fixed temperature",
            "HeatFlux": "Heat flux",
            "HeatFlow": "Heat flow",
            "Convection": "Convection",
            "Adiabatic": "Explicit adiabatic",
            "Radiation": "Radiation",
        }.get(kind_cls, kind_cls)

        fields = [
            _field("Assignment type", kind_label),
            _field("Active", "Yes" if bc.active else "Suppressed"),
            _field("Owners", ", ".join(owners) if owners else None, reason="Unresolved selection"),
            _field(
                "Physical area",
                round(float(area_val), 9) if area_val is not None else None,
                unit="m²",
                kind="number",
                reason="Area unavailable for unresolved boundary",
            ),
        ]
        subtitle = kind_label
        bc_meta: dict[str, Any] = {"bc_kind": kind_cls, "active": bool(bc.active)}

        if kind_cls == "FixedTemperature":
            t_val = _const_float(bc.T)
            if t_val is not None and t_val <= 320.0:
                color = "#135f95"
            fields.append(
                _field(
                    "Temperature",
                    t_val,
                    unit="K",
                    kind="temperature",
                    si_K=t_val,
                    reason="Non-constant temperature function",
                )
            )
            subtitle = f"{t_val:g} K" if t_val is not None else "T(x,y)"
            bc_meta["temperature_K"] = t_val
        elif kind_cls == "Adiabatic":
            fields.append(_field("Heat flux", 0.0, unit="W/m²", kind="number"))
            fields.append(
                _field(
                    "Thermal basis",
                    "Explicitly assigned adiabatic boundary condition (q = 0 W/m²)",
                )
            )
            subtitle = "explicit q = 0"
        elif kind_cls == "HeatFlux":
            q_val = _const_float(bc.q)
            fields.append(_field("Heat flux", q_val, unit="W/m²", kind="number",
                                 reason="Non-constant heat flux"))
            subtitle = f"{q_val:g} W/m²" if q_val is not None else "q(x,y)"
        elif kind_cls == "HeatFlow":
            p_val = _const_float(bc.P)
            fields.append(_field("Total heat flow", p_val, unit="W", kind="number",
                                 reason="Non-constant heat flow"))
            subtitle = f"{p_val:g} W" if p_val is not None else "P(t)"
        elif kind_cls == "Convection":
            h_val = _const_float(bc.h)
            tinf = _const_float(bc.T_inf)
            fields.append(_field("Film coefficient h", h_val, unit="W/(m²·K)", kind="number",
                                 reason="Non-constant film coefficient"))
            fields.append(_field("Ambient temperature", tinf, unit="K", kind="temperature",
                                 si_K=tinf, reason="Non-constant ambient temperature"))
            subtitle = f"{h_val:g} W/(m²·K)" if h_val is not None else "convection"

        fields.append(_field("Selection", bc.selection))
        fields.append(_field("Resolution", bstatus))
        objects.append({
            "id": bc.uid,
            "id_kind": "persistent_uid",
            "group": "Loads & conditions",
            "name": bc.name,
            "kind": kind_label,
            "subtitle": subtitle if bstatus == "resolved" else bstatus,
            "swatch_color": color,
            "status": bstatus,
            "meta": bc_meta,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 1,
                "tags": tags,
            },
            "inspector": fields,
        })
        bc_priority_ids.append((tags, bc.uid))

    for tags, uid in bc_priority_ids:
        _register_entity(1, tags, uid)

    # 4. Uncovered exteriors (implicit zero-flux — strictly separate from explicit Adiabatic!)
    for idx, uncov in enumerate(cov.get("uncovered_exteriors", []), start=1):
        ctag = int(uncov["curve"]) if "curve" in uncov else None
        if ctag is None and isinstance(uncov.get("subject"), str):
            # coverage_audit subjects look like "curve 4"
            parts_s = uncov["subject"].split()
            if len(parts_s) >= 2 and parts_s[-1].isdigit():
                ctag = int(parts_s[-1])
        uid = f"uncovered:exterior:{ctag if ctag is not None else idx}"
        area_val = uncov.get("area")
        owner_name = uncov.get("owner_name")
        if not owner_name and ctag is not None and ctag in boundary_by_tag:
            sides = boundary_by_tag[ctag].get("sides") or []
            if sides and sides[0].get("part_name"):
                owner_name = sides[0]["part_name"]
        owner_name = owner_name or "unowned"
        fields = [
            _field("Thermal treatment", "Implicit zero-flux (no BC assigned)"),
            _field("Warning", "Not an explicitly assigned adiabatic boundary condition"),
            _field("Owner part", owner_name),
            _field(
                "Physical area",
                round(float(area_val), 9) if isinstance(area_val, (int, float)) else None,
                unit="m²",
                kind="number",
                reason="Area unavailable",
            ),
            _field("Audit note", uncov.get("message") or "Uncovered exterior surface"),
        ]
        objects.append({
            "id": uid,
            "id_kind": "derived",
            "group": "Uncovered exteriors",
            "name": f"Uncovered exterior ({owner_name}, curve {ctag})" if ctag is not None
            else f"Uncovered exterior {idx}",
            "kind": "Uncovered exterior (implicit zero-flux)",
            "subtitle": "implicit q = 0",
            "swatch_color": "#d97706",
            "status": "implicit_zero_flux",
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": 1,
                "tags": [ctag] if ctag is not None else [],
            },
            "inspector": fields,
        })
        if ctag is not None:
            _register_entity(1, [ctag], uid)

    # 5. Named regions / Selections (persistent Selection.uid)
    for sel_name, sel in model.selections.items():
        if sel_name == "all":
            continue
        prev = _safe_preview(model, built, sel_name)
        sstatus = _selection_status(prev)
        tags = sorted(int(t) for t in (prev or {}).get("tags", []))
        uses = [str(u) for u in (prev or {}).get("uses", [])]
        area_val = (
            prev["physical_area"].get("value")
            if (sstatus == "resolved" and prev and isinstance(prev.get("physical_area"), dict))
            else None
        )
        fields = [
            _field("Dimension", "Surface (2D)" if sel.dim == 2 else "Boundary curve (1D)"),
            _field("Resolution status", sstatus),
            _field("Resolved members", len(tags) if sstatus == "resolved" else 0, kind="number"),
            _field(
                "Physical area",
                round(float(area_val), 9) if area_val is not None else None,
                unit="m²",
                kind="number",
                reason="Not applicable or unavailable",
            ),
            _field("Used by", ", ".join(uses) if uses else "Unused"),
            _field("Rule", "Associative recipe" if sel.recipe else "Stored entity tags"),
        ]
        objects.append({
            "id": sel.uid,
            "id_kind": "persistent_uid",
            "group": "Named regions",
            "name": sel.name,
            "kind": "Named selection",
            "subtitle": f"{len(tags)} {('surface' if sel.dim == 2 else 'curve')}"
                        f"{'' if len(tags) == 1 else 's'}"
                        if sstatus == "resolved" else sstatus,
            "swatch_color": "#617f8c",
            "status": sstatus,
            "geometry_ref": {
                "build_id": built.build_id,
                "dim": int(sel.dim),
                "tags": tags,
            },
            "inspector": fields,
        })

    # 6. Materials
    for mname, mat in sorted(model.materials.items()):
        kv = _const_float(mat.k)
        rhov = _const_float(mat.rho)
        cpv = _const_float(mat.cp)
        users = sorted({r.name or r.selection for r in model.regions if r.material == mname})
        objects.append({
            "id": f"material:{mname}",
            "id_kind": "derived",
            "group": "Materials",
            "name": mname,
            "kind": "Material",
            "subtitle": f"{kv:g} W/(m·K)" if kv is not None else "non-constant",
            "swatch_color": "#7a71ad",
            "status": "resolved",
            "geometry_ref": None,
            "inspector": [
                _field("Thermal conductivity k", kv, unit="W/(m·K)", kind="number",
                       reason="Temperature-dependent or expression"),
                _field("Density ρ", rhov, unit="kg/m³", kind="number",
                       reason="Non-constant or unspecified"),
                _field("Specific heat c_p", cpv, unit="J/(kg·K)", kind="number",
                       reason="Non-constant or unspecified"),
                _field("Assigned parts", ", ".join(users) if users else "Unused"),
            ],
        })

    # 7. Setup & Results (honest unavailable status when not generated/solved)
    depth_val = next(iter(depths)) if len(depths) == 1 else None
    objects.append({
        "id": "setup:analysis",
        "id_kind": "derived",
        "group": "Setup",
        "name": "Analysis settings",
        "kind": "Settings",
        "subtitle": f"{model.solution.kind}, {model.analysis}",
        "swatch_color": "#658392",
        "status": "resolved",
        "geometry_ref": None,
        "inspector": [
            _field("Basis", model.analysis),
            _field("Solution type", model.solution.kind),
            _field(
                "Planar depth",
                round(depth_val * 1000.0, 6) if depth_val is not None else None,
                unit="mm",
                kind="number",
                reason="Axisymmetric or varies by region",
            ),
            _field("Target mesh size", model.mesh_settings.global_size * 1000.0, unit="mm",
                   kind="number"),
            _field("Internal units", "SI (m, K, W)"),
        ],
    })
    objects.append({
        "id": "setup:mesh",
        "id_kind": "derived",
        "group": "Setup",
        "name": "Mesh",
        "kind": "Mesh",
        "subtitle": "Unavailable",
        "swatch_color": "#658392",
        "status": "unavailable",
        "geometry_ref": None,
        "inspector": [
            _field("Mesh status", None, reason="Mesh display is deferred in Increment 1"),
            _field("Global target size", model.mesh_settings.global_size * 1000.0, unit="mm",
                   kind="number"),
            _field("Element shape", model.mesh_settings.element_shape),
            _field("Element order", model.mesh_settings.order, kind="number"),
        ],
    })
    err_count = sum(1 for i in audit_issues if i["severity"] == "error")
    warn_count = sum(1 for i in audit_issues if i["severity"] == "warning")
    objects.append({
        "id": "setup:checks",
        "id_kind": "derived",
        "group": "Setup",
        "name": "Model audit",
        "kind": "Validation",
        "subtitle": f"{err_count} errors · {warn_count} warnings",
        "swatch_color": "#c4452b" if err_count else ("#d97706" if warn_count else "#008577"),
        "status": "resolved",
        "geometry_ref": None,
        "inspector": [
            _field("Validation errors", err_count, kind="number"),
            _field("Validation warnings", warn_count, kind="number"),
            _field(
                "Uncovered exteriors",
                len(cov.get("uncovered_exteriors", [])),
                kind="number",
            ),
            _field(
                "Implicit zero-flux area",
                round(float(cov["global"].get("implicit_zero_flux_area_m2", 0.0)), 9),
                unit="m²",
                kind="number",
            ),
        ],
    })

    study_payload = _study_state(model, built, study, audit_issues, contact_uid_by_name)
    runs = study_payload["runs"]
    objects.append({
        "id": "results:summary",
        "id_kind": "derived",
        "group": "Results",
        "name": "FEM results",
        "kind": "Results",
        "subtitle": f"{len(runs)} run(s)" if runs else "Unavailable",
        "swatch_color": "#008577" if runs else "#658392",
        "status": "resolved" if runs else "unavailable",
        "geometry_ref": None,
        "inspector": [
            _field(
                "Solved runs",
                len(runs) if runs else None,
                kind="number",
                reason="No FEM solve recorded; browser execution is deferred in Increment 1",
            ),
            _field(
                "Field visualization",
                None,
                reason="Temperature contour rendering from HDF5 results is deferred",
            ),
        ],
    })

    all_pts = [pt for c in curves_geo for pt in c["points"]]
    if all_pts:
        geo_bbox = [
            min(p[0] for p in all_pts),
            min(p[1] for p in all_pts),
            max(p[0] for p in all_pts),
            max(p[1] for p in all_pts),
        ]
    else:
        geo_bbox = [
            float(built.bbox[0]),
            float(built.bbox[1]),
            float(built.bbox[3]),
            float(built.bbox[4]),
        ]

    return {
        "meta": {
            "schema_version": SCHEMA_VERSION,
            "read_only": True,
            "exported_at": now(),
            "source": source or {"kind": "model", "label": model.name},
            "model_name": model.name,
            "analysis": model.analysis,
            "depth_m": depth_val,
            "solution_kind": model.solution.kind,
            "internal_units": "SI (m, K, W)",
            "display_temperature_unit": model.display_units.temperature,
            "counts": {
                "parts": len(model.parts),
                "contacts": len(model.contacts),
                "bcs": len(model.bcs),
                "uncovered_exteriors": len(cov.get("uncovered_exteriors", [])),
            },
        },
        "geometry": {
            "build_id": built.build_id,
            "serial": built.serial,
            "bbox_m": geo_bbox,
            "surfaces": surfaces_geo,
            "curves": curves_geo,
        },
        "objects": objects,
        "entity_map": {
            "build_id": built.build_id,
            "surfaces": surface_entity_map,
            "curves": curve_entity_map,
        },
        "study": study_payload,
        "summary": summary,
    }


def export_sample_snapshot(sample_key: str = "wall") -> dict[str, Any]:
    """Build a fresh real ThermalFEA sample in a temporary study and return its snapshot."""
    if sample_key not in SAMPLES:
        names = ", ".join(sorted(SAMPLES))
        raise ValueError(f"unknown sample {sample_key!r}; expected one of: {names}")
    with tempfile.TemporaryDirectory(prefix="thermalfea_wb_") as td:
        st = open_study(
            Path(td) / f"{sample_key}.tfstudy",
            create=True,
            title=SAMPLES[sample_key]["label"],
        )
        try:
            build_sample(st, sample_key)
            model, _rev = st.session.snapshot()
            built = st.session.built(model)
            return build_workbench_snapshot(
                model,
                built,
                study=st,
                source={
                    "kind": "sample",
                    "sample_key": sample_key,
                    "label": SAMPLES[sample_key]["label"],
                    "description": SAMPLES[sample_key]["description"],
                },
            )
        finally:
            st.close()


def export_model_file_snapshot(path: str | Path) -> dict[str, Any]:
    """Load a ``.tfea`` file, build real geometry via Gmsh, and export its snapshot."""
    p = Path(path).resolve()
    model = api.load(p)
    built = api.build(model)
    return build_workbench_snapshot(
        model,
        built,
        study=None,
        source={"kind": "tfea", "label": p.name, "path": str(p)},
    )


def export_study_snapshot(path: str | Path) -> dict[str, Any]:
    """Open an existing ``.tfstudy`` folder read-only and export its snapshot."""
    p = Path(path).resolve()
    st = open_study(p, create=False, actor="analyst", client="workbench_readonly")
    try:
        model, _rev = st.session.snapshot()
        built = st.session.built(model)
        return build_workbench_snapshot(
            model,
            built,
            study=st,
            source={"kind": "tfstudy", "label": p.name, "path": str(p)},
        )
    finally:
        st.close()


class _ReusableTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_workbench_server(
    snapshot_loader: Callable[[str | None], dict[str, Any]],
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    web_dir: Path | None = None,
    available_samples: list[dict[str, str]] | None = None,
) -> _ReusableTCPServer:
    """Create a localhost-only stdlib HTTP server serving ``web/workbench`` and ``/api/snapshot``.

    Parameters
    ----------
    snapshot_loader : callable
        Receives optional ``sample`` query parameter and returns a snapshot dict.
    host : str
        Bind address; defaults to ``127.0.0.1`` (loopback only).
    port : int
        TCP port (``0`` picks an ephemeral free port).
    web_dir : Path, optional
        Static asset directory; defaults to ``web/workbench``.
    available_samples : list of dict, optional
        Optional sample catalog exposed at ``GET /api/samples``.
    """
    static_root = (web_dir or _repo_web_dir()).resolve()
    samples_payload = available_samples or []
    build_lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            log.debug("workbench http: " + format, *args)

        def _send_bytes(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, indent=2, allow_nan=False).encode("utf-8")
            self._send_bytes(code, raw, "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            route = parsed.path
            if route == "/api/snapshot":
                qs = urllib.parse.parse_qs(parsed.query)
                sample_q = qs.get("sample", [None])[0]
                try:
                    with build_lock:
                        snap = snapshot_loader(sample_q)
                    self._send_json(200, snap)
                except Exception as exc:  # noqa: BLE001
                    log.exception("failed to build workbench snapshot")
                    self._send_json(500, {"error": str(exc)})
                return
            if route == "/api/samples":
                self._send_json(200, {"samples": samples_payload})
                return
            rel = "index.html" if route in ("", "/") else route.lstrip("/")
            target = (static_root / rel).resolve()
            if not str(target).startswith(str(static_root)) or not target.is_file():
                self._send_json(404, {"error": f"not found: {route}"})
                return
            ctype, _ = mimetypes.guess_type(str(target))
            if target.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif target.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif target.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            self._send_bytes(200, target.read_bytes(), ctype or "application/octet-stream")

    return _ReusableTCPServer((host, port), Handler)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: export a Workbench JSON snapshot and/or serve the read-only viewer."""
    parser = argparse.ArgumentParser(
        prog="python -m thermalfea.study.workbench",
        description="Export a ThermalFEA Workbench snapshot and/or serve the read-only viewer.",
    )
    src = parser.add_mutually_exclusive_group()
    src.add_argument(
        "--sample",
        choices=sorted(SAMPLES),
        default="wall",
        help="Built-in real ThermalFEA sample model (default: wall).",
    )
    src.add_argument("--model", help="Path to a .tfea model file.")
    src.add_argument("--study", help="Path to an existing .tfstudy folder.")
    parser.add_argument("--out", help="Write the exported JSON snapshot to this file path.")
    parser.add_argument("--serve", action="store_true", help="Serve the Workbench on 127.0.0.1.")
    parser.add_argument("--port", type=int, default=8765, help="Localhost port (default: 8765).")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open the browser.")
    args = parser.parse_args(argv)

    def _load(sample_override: str | None = None) -> dict[str, Any]:
        if args.model:
            return export_model_file_snapshot(args.model)
        if args.study:
            return export_study_snapshot(args.study)
        key = sample_override if sample_override in SAMPLES else args.sample
        return export_sample_snapshot(key)

    if args.out:
        snap = _load()
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snap, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        sys.stdout.write(f"Exported {SCHEMA_VERSION} snapshot to {out_path}\n")
        if not args.serve:
            return 0

    if args.serve or not args.out:
        sample_list = (
            [{"key": k, "label": v["label"], "description": v["description"]}
             for k, v in SAMPLES.items()]
            if not (args.model or args.study)
            else []
        )
        server = create_workbench_server(
            _load,
            host="127.0.0.1",
            port=args.port,
            available_samples=sample_list,
        )
        host, port = server.server_address[:2]
        url = f"http://{host}:{port}/"
        sys.stdout.write(f"ThermalFEA Workbench (read-only) serving at {url}\n")
        sys.stdout.write("Press Ctrl+C to stop.\n")
        sys.stdout.flush()
        if not args.no_open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
