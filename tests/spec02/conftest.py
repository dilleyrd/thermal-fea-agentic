"""Shared fixtures for the Specification 02 tests (real operations and real solves)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from thermalfea.study import Study, open_study

SLAB = {"name": "Slab k10", "k": {"value": 10, "unit": "W/(m K)"}}


def two_slab_text(study: Study, *, prefix: str = "u01", joint: bool = True) -> dict[str, Any]:
    """U01 from the supplied text: two 10 mm slabs, 100 x 100 mm face, k = 10, 400/300 K."""
    c = study.call
    out: dict[str, Any] = {}
    out["create"] = c("create_model_from_dimensions", {
        "operation_id": f"{prefix}-create", "name": "Two slabs", "analysis": "planar",
        "length_unit": "mm", "depth": {"value": 100, "unit": "mm"},
        "parts": [
            {"name": "HotSlab", "x": 0, "y": 0, "width": 10, "height": 100, "material": SLAB},
            {"name": "ColdSlab", "x": 10, "y": 0, "width": 10, "height": 100, "material": SLAB},
        ]})
    out["hot"] = c("propose_boundary_condition", {
        "operation_id": f"{prefix}-hot", "name": "Hot face", "kind": "fixed_temperature",
        "target": {"part": "HotSlab", "x": [0, 0], "unit": "mm"},
        "value": {"value": 400, "unit": "K"}, "source": "supplied"})
    out["cold"] = c("propose_boundary_condition", {
        "operation_id": f"{prefix}-cold", "name": "Cold face", "kind": "fixed_temperature",
        "target": {"part": "ColdSlab", "x": [20, 20], "unit": "mm"},
        "value": {"value": 300, "unit": "K"}, "source": "supplied"})
    for i, y in enumerate((0, 100)):
        out[f"ins{i}"] = c("propose_boundary_condition", {
            "operation_id": f"{prefix}-ins{i}", "name": f"Insulated edge {i + 1}",
            "kind": "adiabatic", "target": {"status": "exterior", "y": [y, y], "unit": "mm"},
            "source": "supplied"})
    if joint:
        out["joint"] = c("propose_contact", {
            "operation_id": f"{prefix}-joint", "name": "Joint",
            "between": ["HotSlab", "ColdSlab"],
            "conductance": {"value": 1000, "unit": "W/(m^2 K)"}, "source": "supplied"})
    return out


@pytest.fixture
def study(tmp_path: Path):
    st = open_study(tmp_path / "study", create=True, title="test study")
    yield st
    st.close()
