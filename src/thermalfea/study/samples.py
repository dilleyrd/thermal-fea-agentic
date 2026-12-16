"""Reusable engineering sample builders for studies and the Workbench viewer.

These functions use only the public study tool registry (never test helpers) and
construct real ThermalFEA models backed by OpenCASCADE/Gmsh geometry.
"""

from __future__ import annotations

from typing import Any

from . import Study, analyst


def build_two_slab_wall(
    study: Study,
    *,
    prefix: str = "wall",
    name: str = "Two slabs",
    hot_width_mm: float = 10.0,
    cold_width_mm: float = 10.0,
    height_mm: float = 100.0,
    depth_mm: float = 100.0,
    hot_material: dict[str, Any] | None = None,
    cold_material: dict[str, Any] | None = None,
    hot_temperature_K: float = 400.0,
    cold_temperature_K: float = 300.0,
    conductance_W_m2K: float | None = 1000.0,
    adiabatic_edges: tuple[str, ...] = ("bottom", "top"),
    confirm: bool = True,
    propose_conductance_W_m2K: float | None = 2000.0,
    objective_question: str | None = None,
) -> dict[str, Any]:
    """Build a planar two-slab composite wall through real study operations.

    Parameters
    ----------
    study : Study
        Target study session.
    prefix : str
        Prefix for idempotent operation IDs.
    name : str
        Model display name.
    hot_width_mm, cold_width_mm : float
        Slab thicknesses along x [mm].
    height_mm, depth_mm : float
        Face height along y [mm] and planar out-of-plane depth [mm].
    hot_material, cold_material : dict, optional
        Material specs ``{"name": ..., "k": {"value": ..., "unit": "W/(m K)"}}``.
    hot_temperature_K, cold_temperature_K : float
        Fixed exterior face temperatures [K].
    conductance_W_m2K : float or None
        Thermal contact conductance at the shared seam [W/(m^2 K)].
    adiabatic_edges : tuple of {"bottom", "top"}
        Exterior horizontal edges that receive explicit ``adiabatic`` boundary conditions.
        Omitted edges remain uncovered (implicit zero-flux in the solver).
    confirm : bool
        If True, confirm the baseline model as an analyst action.
    propose_conductance_W_m2K : float or None
        If given (with ``confirm=True`` and ``conductance_W_m2K`` set), opens a real
        unapplied contact-conductance proposal for read-only review.
    """
    default_mat = {"name": "Slab k10", "k": {"value": 10.0, "unit": "W/(m K)"}}
    mat_hot = dict(hot_material or default_mat)
    mat_cold = dict(cold_material or default_mat)
    total_w = float(hot_width_mm) + float(cold_width_mm)
    c = study.call
    out: dict[str, Any] = {}
    out["create"] = c("create_model_from_dimensions", {
        "operation_id": f"{prefix}-create",
        "name": name,
        "analysis": "planar",
        "length_unit": "mm",
        "depth": {"value": float(depth_mm), "unit": "mm"},
        "parts": [
            {
                "name": "HotSlab",
                "x": 0.0,
                "y": 0.0,
                "width": float(hot_width_mm),
                "height": float(height_mm),
                "material": mat_hot,
            },
            {
                "name": "ColdSlab",
                "x": float(hot_width_mm),
                "y": 0.0,
                "width": float(cold_width_mm),
                "height": float(height_mm),
                "material": mat_cold,
            },
        ],
    })
    out["hot"] = c("propose_boundary_condition", {
        "operation_id": f"{prefix}-hot",
        "name": "Hot face",
        "kind": "fixed_temperature",
        "target": {"part": "HotSlab", "x": [0.0, 0.0], "unit": "mm"},
        "value": {"value": float(hot_temperature_K), "unit": "K"},
        "source": "supplied",
    })
    out["cold"] = c("propose_boundary_condition", {
        "operation_id": f"{prefix}-cold",
        "name": "Cold face",
        "kind": "fixed_temperature",
        "target": {"part": "ColdSlab", "x": [total_w, total_w], "unit": "mm"},
        "value": {"value": float(cold_temperature_K), "unit": "K"},
        "source": "supplied",
    })
    edge_y = {"bottom": (0.0, "Insulated edge 1"), "top": (float(height_mm), "Insulated edge 2")}
    for i, edge in enumerate(adiabatic_edges):
        y_val, bc_name = edge_y[edge]
        out[f"ins{i}"] = c("propose_boundary_condition", {
            "operation_id": f"{prefix}-ins{i}",
            "name": bc_name,
            "kind": "adiabatic",
            "target": {"status": "exterior", "y": [y_val, y_val], "unit": "mm"},
            "source": "supplied",
        })
    if conductance_W_m2K is not None:
        out["joint"] = c("propose_contact", {
            "operation_id": f"{prefix}-joint",
            "name": "Joint",
            "between": ["HotSlab", "ColdSlab"],
            "conductance": {"value": float(conductance_W_m2K), "unit": "W/(m^2 K)"},
            "source": "supplied",
        })
    if confirm:
        analyst.confirm_model(study.session, channel="analyst_api")
        if objective_question:
            out["objective"] = c("set_objective", {"question": objective_question})
        if propose_conductance_W_m2K is not None and conductance_W_m2K is not None:
            out["proposal"] = c("propose_contact_change", {
                "operation_id": f"{prefix}-prop-joint",
                "contact": "Joint",
                "conductance": {"value": float(propose_conductance_W_m2K), "unit": "W/(m^2 K)"},
            })
    return out


SAMPLES: dict[str, dict[str, Any]] = {
    "wall": {
        "label": "Reference wall (10 + 10 mm · k = 10)",
        "description": (
            "Canonical two_slab_text reference: two 10 mm slabs, 100 × 100 mm face, "
            "k = 10 W/(m·K), 400/300 K, explicit adiabatic top and bottom edges, "
            "h = 1,000 W/(m²·K) with a pending review proposal to 2,000 W/(m²·K)."
        ),
        "kwargs": {
            "prefix": "wall",
            "name": "Two slabs",
            "hot_width_mm": 10.0,
            "cold_width_mm": 10.0,
            "height_mm": 100.0,
            "depth_mm": 100.0,
            "hot_material": {"name": "Slab k10", "k": {"value": 10.0, "unit": "W/(m K)"}},
            "cold_material": {"name": "Slab k10", "k": {"value": 10.0, "unit": "W/(m K)"}},
            "hot_temperature_K": 400.0,
            "cold_temperature_K": 300.0,
            "conductance_W_m2K": 1000.0,
            "adiabatic_edges": ("bottom", "top"),
            "confirm": True,
            "propose_conductance_W_m2K": 2000.0,
            "objective_question": (
                "How would doubling the joint conductance affect its thermal resistance?"
            ),
        },
    },
    "wall_asymmetric": {
        "label": "Asymmetric wall (15 + 25 mm · Steel / Ceramic)",
        "description": (
            "Data-driven variation: 15 mm Carbon steel (k = 45 W/(m·K)) + 25 mm Ceramic tile "
            "(k = 2.5 W/(m·K)), 80 mm height × 50 mm depth (A = 0.004 m²), 450/290 K, "
            "h = 600 W/(m²·K), bottom explicitly adiabatic and top uncovered across two segments."
        ),
        "kwargs": {
            "prefix": "asym",
            "name": "Asymmetric wall",
            "hot_width_mm": 15.0,
            "cold_width_mm": 25.0,
            "height_mm": 80.0,
            "depth_mm": 50.0,
            "hot_material": {"name": "Carbon steel", "k": {"value": 45.0, "unit": "W/(m K)"}},
            "cold_material": {"name": "Ceramic tile", "k": {"value": 2.5, "unit": "W/(m K)"}},
            "hot_temperature_K": 450.0,
            "cold_temperature_K": 290.0,
            "conductance_W_m2K": 600.0,
            "adiabatic_edges": ("bottom",),
            "confirm": True,
            "propose_conductance_W_m2K": 1200.0,
            "objective_question": (
                "Check the steel–ceramic joint and identify any exterior surfaces without "
                "an assigned condition."
            ),
        },
    },
}


def build_sample(study: Study, sample_key: str) -> dict[str, Any]:
    """Populate ``study`` with one of the registered Workbench sample models."""
    spec = SAMPLES.get(sample_key)
    if spec is None:
        names = ", ".join(sorted(SAMPLES))
        raise ValueError(f"unknown sample {sample_key!r}; expected one of: {names}")
    return build_two_slab_wall(study, **spec["kwargs"])
