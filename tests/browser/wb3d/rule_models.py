"""Model files whose selection rules can only be imported, not entered in the Workbench.

Usage: python rule_models.py FOLDER   writes one .tfea per entry of ``MODELS``.
``MEMBERS`` states by hand which boundaries each rule must match, as boxes in mm.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from thermalfea.core.functions import Constant
from thermalfea.core.units import UnitSettings
from thermalfea.materials.material import Material
from thermalfea.model import geometry_ops as ops
from thermalfea.model.identity import ensure_ids
from thermalfea.model.model import Model, RegionAssignment
from thermalfea.model.selections import Selection
from thermalfea.model.serialize import to_json

TOL = 1e-6


def _model(analysis: str, rectangles: dict[str, tuple[float, float, float, float]]) -> Model:
    m = Model(display_units=UnitSettings(length="mm"))
    m.analysis = analysis
    m.materials = {"Steel": Material("Steel", k=Constant(50.0), rho=Constant(8000.0),
                                     cp=Constant(500.0))}  # fmt: skip
    for name, box in rectangles.items():
        op = f"{name.lower().replace(' ', '_')}_plate"
        m.geometry.append(ops.Rectangle(op, *box))
        m.selections[f"{name} body"] = Selection(f"{name} body", 2, recipe={"op": op})
        m.regions.append(RegionAssignment(f"{name} body", "Steel", thickness=0.01, name=name))
    ensure_ids(m)
    return m


def _rules(m: Model, rules: dict[str, tuple[int, dict[str, Any]]]) -> Model:
    for name, (dim, recipe) in rules.items():
        m.selections[name] = Selection(name, dim, recipe=recipe)
    ensure_ids(m)
    return m


def annulus() -> Model:
    """Section of a ring: R from 10 to 20 mm, Z from 20 to 60 mm."""
    return _rules(_model("axisymmetric", {"Ring": (0.01, 0.02, 0.01, 0.04)}), {
        "Inner wall": (1, {"status": "exterior", "radius": [0.01, 0.01], "tolerance": TOL}),
        "Ends by center": (1, {"radius": [0.015, 0.015], "extent_mode": "center",
                               "tolerance": TOL}),
    })  # fmt: skip


def planar() -> Model:
    """A plate whose corner (6, 8) mm is 10 mm from the origin."""
    return _rules(_model("planar", {"Plate": (0.006, 0.008, 0.024, 0.024)}), {
        "Near corner": (0, {"radius": [0.01, 0.01], "tolerance": TOL}),
        "Lower left edges": (1, {"radius": [None, 0.024], "extent_mode": "center",
                                 "tolerance": TOL}),
    })  # fmt: skip


def adjoining() -> Model:
    """Two 50 x 40 mm parts side by side with one bottom elevation."""
    m = _model("planar", {"Left part": (0, 0, 0.05, 0.04), "Right part": (0.05, 0, 0.05, 0.04)})
    a, b = (r.part_id for r in m.regions)
    low = {"y": [0, 0], "tolerance": TOL}
    return _rules(m, {
        "Bottom of A": (1, {"intersection": [{"status": "exterior", "owner": a}, low]}),
        "Bottom of B": (1, {"intersection": [{"status": "exterior", "owner": b}, low]}),
        "Union of both": (1, {"union": ["Bottom of A", "Bottom of B"]}),
        "Bottom by feature": (1, {"union": [
            {"op": "left_part_plate", **low},
            {"intersection": [{"contributor": "right_part_plate"},
                              {"y": [0, 0], "tolerance": 1e-4}]}]}),
        "Turned axes": (1, {"owner": a, "x": [0, 0], "frame": {"origin": [0.05, 0], "angle": 0.0},
                            "tolerance": TOL}),
    })  # fmt: skip


def owner_set() -> Model:
    """The same parts and a rule that names both owners in the plural form alone."""
    m = adjoining()
    return _rules(m, {"Bottom of both": (1, {
        "status": "exterior", "owners": [r.part_id for r in m.regions], "y": [0, 0],
        "tolerance": TOL})})  # fmt: skip


#: Boxes [x0, y0, x1, y1] in mm that the rules must match, written from the drawing.
LEFT, RIGHT = [0, 0, 50, 0], [50, 0, 100, 0]
MEMBERS = {
    "annulus": {"Inner wall": [[10, 20, 10, 60]],
                "Ends by center": [[10, 20, 20, 20], [10, 60, 20, 60]]},
    "planar": {"Near corner": [[6, 8, 6, 8]],
               "Lower left edges": [[6, 8, 6, 32], [6, 8, 30, 8]]},
    "adjoining": {"Bottom of A": [LEFT], "Bottom of B": [RIGHT],
                  "Union of both": [LEFT, RIGHT], "Bottom by feature": [LEFT, RIGHT],
                  "Turned axes": [[50, 0, 50, 40]]},
    "owner_set": {"Bottom of both": [LEFT, RIGHT], "Bottom of A": [LEFT], "Bottom of B": [RIGHT]},
}  # fmt: skip
MODELS = {"annulus": annulus, "planar": planar, "adjoining": adjoining,
          "owner_set": owner_set}  # fmt: skip


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    for stem, make in MODELS.items():
        text = json.dumps(to_json(make()), indent=2, sort_keys=True)
        (folder / f"{stem}.tfea").write_text(text + "\n", encoding="utf-8")
    (folder / "members.json").write_text(json.dumps(MEMBERS), encoding="utf-8")
