"""Reference checks: independent inputs from the case model, compared with stored results.

The reference calculations (:mod:`thermalfea.study.references`) see only the *effective
inputs* read from the solved case file (dimensions, conductivities, conductance, boundary
values, flows, films). Solved values are read separately with the measurement service and
compared with the tolerances of the specification (E02, E05).
"""

from __future__ import annotations

from typing import Any

from ...core.errors import ModelError
from ...core.functions import Constant
from ...model import bcs
from ...model.bcs import Contact
from ...model.geometry_ops import Rectangle
from ...model.model import Model
from .. import checks, references

#: E02: heat flow and joint jump to 1e-6 relative (unrounded formulas).
SLAB_REL = 1e-6
#: E05: outlets within 0.01 K, duty within 0.05 %, stream duty magnitudes within 1e-8.
ENTU_DT_K = 0.01
ENTU_DUTY_REL = 5e-4
ENTU_BALANCE_REL = 1e-8


def _const(fn: Any, what: str) -> float:
    if not isinstance(fn, Constant):
        raise ModelError(f"{what} is not a constant; the reference needs a constant value")
    return float(fn.value)


def _rect(model: Model, part_name: str) -> Rectangle:
    part = next(p for p in model.parts if p.name == part_name)
    ops = {getattr(op, "id", None): op for op in model.geometry}
    for sel_name in part.selections:
        recipe = model.selections[sel_name].recipe or {}
        named = recipe.get("op")
        if isinstance(named, (list, tuple)):  # 3C selectors keep a list of feature ids
            named = named[0] if len(named) == 1 else None
        op = ops.get(named)
        if isinstance(op, Rectangle):
            return op
    raise ModelError(f"part {part_name} is not a single rectangle")


def _joint_contact(model: Model, a: str, b: str) -> Contact | None:
    """The contact of the only joint of two plain rectangles.

    A contact without declared sides (3C and desktop models) lies on that joint, because it is
    the only boundary the two parts share. A contact is never ignored: when its place cannot
    be told, the reference is refused.
    """
    if not model.contacts:
        return None
    if len(model.contacts) > 1:
        raise ModelError("series_slabs needs at most one contact between the two slabs")
    contact = model.contacts[0]
    if contact.sides and sorted(contact.sides) != sorted([a, b]):
        raise ModelError(f"contact {contact.name} does not join the two slabs")
    return contact


def slab_inputs(model: Model) -> dict[str, Any]:
    """Effective inputs of a two-slab case, each traced to a model field."""
    if model.axisymmetric:
        raise ModelError("series_slabs applies to planar slabs only")
    if len(model.parts) != 2:
        raise ModelError("series_slabs needs exactly two parts")
    if any(not isinstance(op, Rectangle) for op in model.geometry):
        # 3C: a hole or cut keeps the rectangle's name but is no longer a plain slab
        raise ModelError("series_slabs needs two plain rectangles without cuts")
    p1, p2 = model.parts
    r1, r2 = _rect(model, p1.name), _rect(model, p2.name)
    # the joint: a shared vertical (x) or horizontal (y) face
    if abs((r1.x + r1.width) - r2.x) < 1e-12 or abs((r2.x + r2.width) - r1.x) < 1e-12:
        axis, t1, t2 = "x", r1.width, r2.width
        overlap = min(r1.y + r1.height, r2.y + r2.height) - max(r1.y, r2.y)
    elif abs((r1.y + r1.height) - r2.y) < 1e-12 or abs((r2.y + r2.height) - r1.y) < 1e-12:
        axis, t1, t2 = "y", r1.height, r2.height
        overlap = min(r1.x + r1.width, r2.x + r2.width) - max(r1.x, r2.x)
    else:
        raise ModelError("the two slabs do not share a face")
    regions = {r.part_id: r for r in model.regions}
    depth = {regions[p.uid].thickness for p in (p1, p2)}
    if len(depth) != 1:
        raise ModelError("the slabs have unequal out-of-plane thickness")
    area = overlap * depth.pop()
    k = [_const(model.materials[regions[p.uid].material].k, f"conductivity of {p.name}")
         for p in (p1, p2)]
    fixed = {}
    for bc in model.bcs:
        if isinstance(bc, bcs.FixedTemperature) and bc.active:
            owner = (model.selections[bc.selection].recipe or {}).get("owner")
            fixed[owner] = (bc.name, _const(bc.T, f"temperature {bc.name}"))
    if p1.uid not in fixed or p2.uid not in fixed:
        raise ModelError("each slab needs one fixed-temperature face for this reference")
    (n1, t_1), (n2, t_2) = fixed[p1.uid], fixed[p2.uid]
    hot, cold = (p1, p2) if t_1 >= t_2 else (p2, p1)
    t_hot, t_cold = max(t_1, t_2), min(t_1, t_2)
    hot_bc = n1 if t_1 >= t_2 else n2
    contact = _joint_contact(model, p1.uid, p2.uid)
    h = None if contact is None else _const(contact.conductance, f"conductance {contact.name}")
    l_hot, l_cold = (t1, t2) if hot is p1 else (t2, t1)
    k_hot, k_cold = (k[0], k[1]) if hot is p1 else (k[1], k[0])
    return {
        "axis": axis, "hot": hot.name, "cold": cold.name, "hot_uid": hot.uid,
        "cold_uid": cold.uid, "hot_bc": hot_bc, "contact": None if contact is None else
        contact.name, "contact_selection": None if contact is None else contact.selection,
        "kwargs": {"thickness_1": l_hot, "k_1": k_hot, "thickness_2": l_cold, "k_2": k_cold,
                   "area": area, "t_hot": t_hot, "t_cold": t_cold, "h_joint": h},
        "traced_to": {
            "thicknesses": f"geometry rectangles of {hot.name} and {cold.name} along {axis}",
            "area": "overlap of the joint face x region thickness",
            "conductivity": "region materials", "temperatures": "fixed-temperature loads",
            "conductance": "contact" if contact else "no contact: continuity",
        },
    }


def _series(model: Model, results: Any) -> dict[str, Any]:
    from ... import api

    inp = slab_inputs(model)
    ref = references.series_slabs(**inp["kwargs"])
    rid = results.run_id
    if inp["contact"]:
        q = api.measure(results, {"quantity": "contact_heat", "source": inp["contact"],
                                  "side": inp["hot_uid"]}, run_id=rid)["value_si"]
        t_h = api.measure(results, {"quantity": "mean_temperature",
                                    "selection": inp["contact_selection"],
                                    "side": inp["hot_uid"]}, run_id=rid)["value_si"]
        t_c = api.measure(results, {"quantity": "mean_temperature",
                                    "selection": inp["contact_selection"],
                                    "side": inp["cold_uid"]}, run_id=rid)["value_si"]
        jump = t_h - t_c
    else:
        q = api.measure(results, {"quantity": "boundary_heat", "source": inp["hot_bc"]},
                        run_id=rid)["value_si"]
        jump = 0.0
    found = [
        checks.reference_finding("joint heat flow", q, ref["heat_flow_W"], unit="W",
                                 tol_rel=SLAB_REL, source={"run_id": rid}),
        checks.reference_finding("joint temperature jump", jump, ref["jump_K"], unit="K",
                                 tol_rel=SLAB_REL if ref["jump_K"] else None,
                                 tol_abs=None if ref["jump_K"] else 1e-9,
                                 source={"run_id": rid}),
    ]
    return {"method": "series_slabs", "reference": ref, "inputs_traced_to": inp["traced_to"],
            "solved": {"heat_flow_W": q, "jump_K": jump,
                       "direction": f"from {inp['hot']} to {inp['cold']}"},
            "findings": found,
            "status": "passed" if all(f["status"] == "passed" for f in found) else "failed"}


def cooler_inputs(model: Model) -> dict[str, Any]:
    if len(model.streams) != 2:
        raise ModelError("counterflow_entu needs exactly two streams")
    hot, cold = sorted(model.streams, key=lambda s: -_const(s.T_inlet, f"{s.name} inlet"))
    r_in = float(hot.path[0][0])
    r_out = float(cold.path[0][0])
    length = abs(float(hot.path[-1][1]) - float(hot.path[0][1]))
    mats = {r.material for r in model.regions}
    if len(mats) != 1:
        raise ModelError("the tube must be one material")
    k = _const(model.materials[mats.pop()].k, "tube conductivity")
    return {"hot": hot.name, "cold": cold.name, "kwargs": {
        "d_o": 2.0 * r_out, "wall": r_out - r_in, "length": length,
        "m_hot": _const(hot.mass_flow, f"{hot.name} mass flow"),
        "m_cold": _const(cold.mass_flow, f"{cold.name} mass flow"),
        "h_hot": _const(hot.h_override, f"{hot.name} film"),
        "h_cold": _const(cold.h_override, f"{cold.name} film"),
        "t_hot_in": _const(hot.T_inlet, f"{hot.name} inlet"),
        "t_cold_in": _const(cold.T_inlet, f"{cold.name} inlet"),
        "k_wall": k, "hot_fluid": hot.fluid, "cold_fluid": cold.fluid}}


def _entu(model: Model, results: Any) -> dict[str, Any]:
    from ... import api

    inp = cooler_inputs(model)
    ref = references.counterflow_entu(**inp["kwargs"])
    rid = results.run_id

    def m(q: str, s: str) -> float:
        return float(api.measure(results, {"quantity": q, "source": s}, run_id=rid)["value_si"])

    t_hot, t_cold = m("outlet_temperature", inp["hot"]), m("outlet_temperature", inp["cold"])
    q_hot, q_cold = abs(m("duty", inp["hot"])), abs(m("duty", inp["cold"]))
    src = {"run_id": rid}
    found = [
        checks.reference_finding(f"{inp['hot']} outlet", t_hot, ref["T_hot_out_K"], unit="K",
                                 tol_abs=ENTU_DT_K, source=src),
        checks.reference_finding(f"{inp['cold']} outlet", t_cold, ref["T_cold_out_K"],
                                 unit="K", tol_abs=ENTU_DT_K, source=src),
        checks.reference_finding(f"{inp['hot']} duty", q_hot, ref["duty_W"], unit="W",
                                 tol_rel=ENTU_DUTY_REL, source=src),
        checks.reference_finding(f"{inp['cold']} duty", q_cold, ref["duty_W"], unit="W",
                                 tol_rel=ENTU_DUTY_REL, source=src),
        checks.reference_finding("stream duty magnitudes agree", q_hot, q_cold, unit="W",
                                 tol_rel=ENTU_BALANCE_REL, source=src),
    ]
    return {"method": "counterflow_entu", "reference": ref,
            "solved": {"T_hot_out_K": t_hot, "T_cold_out_K": t_cold, "duty_hot_W": q_hot,
                       "duty_cold_W": q_cold},
            "findings": found,
            "status": "passed" if all(f["status"] == "passed" for f in found) else "failed",
            "note": "the reference neglects axial wall conduction; the FE model retains it"}


def check(method: str, model: Model, results: Any) -> dict[str, Any]:
    if method == "series_slabs":
        return _series(model, results)
    if method == "counterflow_entu":
        return _entu(model, results)
    raise ModelError(f"unknown reference method {method!r}")
