"""Independent analytical references (M1, M3, M4).

These use supplied or effective *inputs* only, never solution values, so they can check a
solve independently. All quantities are SI (temperatures in K).

* :func:`series_slabs` · two planar slabs in series with an optional finite joint conductance
  (1-D conduction, insulated edges, uniform properties).
* :func:`counterflow_entu` · constant-film counterflow double-pipe exchanger by
  effectiveness-NTU (Incropera Table 11.3) with cylindrical film and wall resistances; heat
  capacities at each stream's inlet temperature as the solver takes them. It assumes negligible
  axial wall conduction, which the FE model retains.
"""

from __future__ import annotations

import math
from typing import Any

from ..core.errors import ModelError
from ..materials import library


def _positive(value: float, name: str) -> float:
    if not (isinstance(value, (int, float)) and math.isfinite(value) and value > 0):
        raise ModelError(f"{name} must be a positive finite number")
    return float(value)


def series_slabs(
    *,
    thickness_1: float,
    k_1: float,
    thickness_2: float,
    k_2: float,
    area: float,
    t_hot: float,
    t_cold: float,
    h_joint: float | None,
) -> dict[str, Any]:
    """Heat flow and joint temperature jump of two slabs in series.

    ``q = (T_hot - T_cold) / (L1/(k1 A) + 1/(h A) + L2/(k2 A))``; ``h_joint=None`` means a
    perfectly conducting (continuous) joint. ``q`` is positive from the hot to the cold face.
    """
    l1, l2 = _positive(thickness_1, "thickness_1"), _positive(thickness_2, "thickness_2")
    k1, k2 = _positive(k_1, "k_1"), _positive(k_2, "k_2")
    a = _positive(area, "area")
    r1, r2 = l1 / (k1 * a), l2 / (k2 * a)
    rc = 0.0 if h_joint is None else 1.0 / (_positive(h_joint, "h_joint") * a)
    q = (float(t_hot) - float(t_cold)) / (r1 + rc + r2)
    t_face_1 = float(t_hot) - q * r1
    jump = q * rc
    return {
        "method": "series thermal resistance, 1-D conduction",
        "formula": "q = (T_hot - T_cold) / (L1/(k1 A) + 1/(h A) + L2/(k2 A)); jump = q/(h A)",
        "inputs": {"L1_m": l1, "k1_W_mK": k1, "L2_m": l2, "k2_W_mK": k2, "A_m2": a,
                   "T_hot_K": float(t_hot), "T_cold_K": float(t_cold),
                   "h_joint_W_m2K": h_joint},
        "resistances_K_per_W": {"slab_1": r1, "joint": rc, "slab_2": r2},
        "heat_flow_W": q,
        "jump_K": jump,
        "interface_hot_side_K": t_face_1,
        "interface_cold_side_K": t_face_1 - jump,
        "assumptions": [
            "steady 1-D conduction through both slabs",
            "the other edges are insulated",
            "uniform conductivity in each slab",
            "the joint is either perfectly conducting or has a uniform finite conductance",
        ],
    }


def counterflow_entu(
    *,
    d_o: float,
    wall: float,
    length: float,
    m_hot: float,
    m_cold: float,
    h_hot: float,
    h_cold: float,
    t_hot_in: float,
    t_cold_in: float,
    k_wall: float,
    hot_fluid: str,
    cold_fluid: str,
) -> dict[str, Any]:
    """Counterflow double-pipe exchanger, hot fluid in the tube, by effectiveness-NTU.

    ``1/UA = 1/(h_i pi D_i L) + ln(D_o/D_i)/(2 pi k L) + 1/(h_o pi D_o L)``; ``C = m cp`` at
    each inlet; ``eps = (1 - E)/(1 - Cr E)``, ``E = exp(-NTU (1 - Cr))``, and
    ``eps = NTU/(1 + NTU)`` in the equal-capacity limit ``Cr -> 1``.
    """
    d_o = _positive(d_o, "d_o")
    wall = _positive(wall, "wall")
    if 2 * wall >= d_o:
        raise ModelError("the wall is thicker than the tube radius")
    d_i = d_o - 2.0 * wall
    length = _positive(length, "length")
    m_hot, m_cold = _positive(m_hot, "m_hot"), _positive(m_cold, "m_cold")
    h_hot, h_cold = _positive(h_hot, "h_hot"), _positive(h_cold, "h_cold")
    k = _positive(k_wall, "k_wall")
    cp_hot = float(library.fluid(hot_fluid).props(float(t_hot_in)).cp)
    cp_cold = float(library.fluid(cold_fluid).props(float(t_cold_in)).cp)
    r_hot = 1.0 / (h_hot * math.pi * d_i * length)
    r_wall = math.log(d_o / d_i) / (2.0 * math.pi * k * length)
    r_cold = 1.0 / (h_cold * math.pi * d_o * length)
    ua = 1.0 / (r_hot + r_wall + r_cold)
    c_hot, c_cold = m_hot * cp_hot, m_cold * cp_cold
    c_min, c_max = min(c_hot, c_cold), max(c_hot, c_cold)
    cr, ntu = c_min / c_max, ua / c_min
    if abs(1.0 - cr) < 1e-9:
        eps = ntu / (1.0 + ntu)
        branch = "equal-capacity limit"
    else:
        e = math.exp(-ntu * (1.0 - cr))
        eps = (1.0 - e) / (1.0 - cr * e)
        branch = "general"
    q = eps * c_min * (float(t_hot_in) - float(t_cold_in))
    return {
        "method": "counterflow effectiveness-NTU, constant films (Incropera Table 11.3)",
        "inputs": {
            "D_o_m": d_o, "wall_m": wall, "D_i_m": d_i, "L_m": length, "m_hot_kg_s": m_hot,
            "m_cold_kg_s": m_cold, "h_hot_W_m2K": h_hot, "h_cold_W_m2K": h_cold,
            "T_hot_in_K": float(t_hot_in), "T_cold_in_K": float(t_cold_in),
            "k_wall_W_mK": k, "cp_hot_J_kgK": cp_hot, "cp_cold_J_kgK": cp_cold,
            "hot_fluid": hot_fluid, "cold_fluid": cold_fluid,
        },
        "resistances_K_per_W": {"hot_film": r_hot, "wall": r_wall, "cold_film": r_cold},
        "UA_W_K": ua,
        "C_hot_W_K": c_hot,
        "C_cold_W_K": c_cold,
        "Cr": cr,
        "NTU": ntu,
        "effectiveness": eps,
        "branch": branch,
        "duty_W": q,
        "T_hot_out_K": float(t_hot_in) - q / c_hot,
        "T_cold_out_K": float(t_cold_in) + q / c_cold,
        "assumptions": [
            "constant film coefficients along the tube",
            "heat capacities at each stream's inlet temperature",
            "negligible axial wall conduction (the FE model retains it)",
            "no heat loss to the shell",
        ],
    }


def stream_reynolds(*, m_dot: float, fluid: str, temperature: float, area: float,
                    perimeter: float) -> dict[str, Any]:
    """Hydraulic diameter and Reynolds number of a duct flow (for applicability checks)."""
    props = library.fluid(fluid).props(float(temperature))
    d_h = 4.0 * _positive(area, "area") / _positive(perimeter, "perimeter")
    mu = float(props.mu)
    re = 4.0 * _positive(m_dot, "m_dot") / (mu * float(perimeter))
    return {"D_h_m": d_h, "Re": re, "Pr": float(props.cp) * mu / float(props.k),
            "regime": "laminar" if re < 2300.0 else "not laminar"}
