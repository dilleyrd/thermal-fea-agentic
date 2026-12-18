"""Disposable non-wall examples for Workbench 2C.1 read-only inspection.

Writes two sources into a folder you choose (never into the repository):

* ``heat-spreader.tfea``: a planar three-body heat-spreader assembly built with the public
  ``thermalfea.api`` and model classes, like the other ``examples/`` scripts.
* ``heat-spreader.tfstudy``: a study built through the study tool registry (the same
  operations the desktop assistant uses), with a confirmed baseline and one applied load
  change, so the Workbench shows the revision actually loaded.

Usage::

    python examples/workbench_2c1/make_inspection_examples.py OUTPUT_FOLDER

Model (planar, depth 20 mm, lengths in mm, x to the right, y up)::

                         Fin top convection (h = 60, 298.15 K)
                              +------------------------+ y = 30
                              |                        |
       Die power (q = 40 kW/m2)|       Fin block        | Fin side convection
             +----------+     |    (Aluminium 6061)    |  (SUPPRESSED, x = 56)
             |Power die |     |                        |
             | (Silicon |     |                        |
     y = 12  |  die,k(T)|     |                        |
     y = 8 +-+==========+-----+------------------------+---+
           |      Die attach (h = 25,000)    shared (no contact)|
     Base  |                Spreader base (Aluminium 6061)      |  right side
     left  |                                                    |  uncovered
     insul.+----------------------------------------------------+ y = 0
          x=0  6        22    32                        56   60
                       Cold plate (fixed 313.15 K, bottom)

Expected facts come from these construction constants (see ``EXPECTED``), never from
the Workbench inspection tools. Uncovered exterior segments: base top 0-6, 22-32 and
56-60, base right side, die left and right sides, fin left side, and the fin right side
(its only condition is suppressed).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from thermalfea import api
from thermalfea.core.functions import Constant, Table
from thermalfea.materials.material import Material
from thermalfea.model.bcs import Adiabatic, Contact, Convection, FixedTemperature, HeatFlux
from thermalfea.model.identity import create_part

MM = 1e-3
DEPTH_M = 20 * MM
BASE = (0.0, 0.0, 60.0, 8.0)  # x0, y0, x1, y1 [mm]
DIE = (6.0, 8.0, 22.0, 12.0)
FIN = (32.0, 8.0, 56.0, 30.0)
K_AL = 167.0  # W/(m K)
K_SI_TABLE = ([300.0, 400.0], [148.0, 98.0])  # T [K] -> k [W/(m K)]
H_ATTACH = 25_000.0  # W/(m^2 K)
Q_DIE = 40_000.0  # W/m^2
H_FIN = 60.0
T_AMB = 298.15
T_PLATE = 313.15

#: Independent expected facts, derived only from the constants above.
EXPECTED: dict[str, Any] = {
    "analysis": "planar",
    "solution_kind": "steady",
    "depth_m": DEPTH_M,
    "parts": {
        "Spreader base": {"material": "Aluminium 6061", "k": K_AL,
                          "section_area_m2": 60 * 8 * MM * MM},
        "Power die": {"material": "Silicon die", "k": None,  # table, no constant
                      "section_area_m2": 16 * 4 * MM * MM},
        "Fin block": {"material": "Aluminium 6061", "k": K_AL,
                      "section_area_m2": 24 * 22 * MM * MM},
    },
    "materials": {"Aluminium 6061": {"representation": "constant", "k": K_AL,
                                     "users": ["Fin block", "Spreader base"]},
                  "Silicon die": {"representation": "table_T", "k": None,
                                  "users": ["Power die"]}},
    "contacts": {"Die attach": {"between": ["Power die", "Spreader base"], "h": H_ATTACH,
                                "length_m": 16 * MM, "area_m2": 16 * MM * DEPTH_M}},
    # Shared boundaries between parts and whether an explicit contact covers them.
    "shared": {("Power die", "Spreader base"): "Die attach",
               ("Fin block", "Spreader base"): None},
    "conditions": {
        "Cold plate": {"kind": "FixedTemperature", "active": True, "owners": ["Spreader base"],
                       "value_K": T_PLATE},
        "Base left insulation": {"kind": "Adiabatic", "active": True,
                                 "owners": ["Spreader base"]},
        "Die power": {"kind": "HeatFlux", "active": True, "owners": ["Power die"],
                      "value_W_m2": Q_DIE},
        "Fin top convection": {"kind": "Convection", "active": True, "owners": ["Fin block"],
                               "h": H_FIN, "T_inf": T_AMB},
        "Fin side convection": {"kind": "Convection", "active": False,
                                "owners": ["Fin block"], "h": H_FIN, "T_inf": T_AMB},
    },
    # Uncovered exterior segments by owner and length [m].
    "uncovered": sorted([
        ("Spreader base", 6 * MM), ("Spreader base", 10 * MM), ("Spreader base", 4 * MM),
        ("Spreader base", 8 * MM),
        ("Power die", 4 * MM), ("Power die", 4 * MM),
        ("Fin block", 22 * MM), ("Fin block", 22 * MM),
    ]),
}


def _near(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6  # OpenCASCADE bounding boxes carry a small tolerance


def build_heat_spreader_model() -> Any:
    """Build the planar three-body assembly with the public API (returns the Model)."""
    model = api.new_model("planar", name="Heat spreader assembly")
    geo = api.Geometry(model)
    for x0, y0, x1, y1 in (BASE, DIE, FIN):
        geo.rectangle(x0 * MM, y0 * MM, (x1 - x0) * MM, (y1 - y0) * MM)
    built = api.build(model)

    def inside(box: tuple[float, float, float, float]) -> Any:
        return lambda fp: (box[0] * MM < fp.center[0] < box[2] * MM
                           and box[1] * MM < fp.center[1] < box[3] * MM)

    api.select_surfaces(model, built, "base body", where=inside(BASE))
    api.select_surfaces(model, built, "die body", where=inside(DIE))
    api.select_surfaces(model, built, "fin body", where=inside(FIN))

    def horiz(y: float, x0: float, x1: float) -> Any:
        return lambda fp: (_near(fp.bbox[1], y * MM) and _near(fp.bbox[4], y * MM)
                           and fp.bbox[0] >= x0 * MM - 1e-6 and fp.bbox[3] <= x1 * MM + 1e-6)

    def vert(x: float, y0: float, y1: float) -> Any:
        return lambda fp: (_near(fp.bbox[0], x * MM) and _near(fp.bbox[3], x * MM)
                           and fp.bbox[1] >= y0 * MM - 1e-6 and fp.bbox[4] <= y1 * MM + 1e-6)

    api.select_curves(model, built, "base bottom", where=horiz(0, 0, 60))
    api.select_curves(model, built, "base left", where=vert(0, 0, 8))
    api.select_curves(model, built, "die top", where=horiz(12, 6, 22))
    api.select_curves(model, built, "die attach seam", where=horiz(8, 6, 22))
    api.select_curves(model, built, "fin top", where=horiz(30, 32, 56))
    api.select_curves(model, built, "fin right", where=vert(56, 8, 30))

    model.materials["Aluminium 6061"] = Material("Aluminium 6061", k=Constant(K_AL),
                                                 rho=Constant(2700.0), cp=Constant(896.0))
    model.materials["Silicon die"] = Material(
        "Silicon die", k=Table(list(K_SI_TABLE[0]), list(K_SI_TABLE[1]), "T"),
        rho=Constant(2330.0), cp=Constant(705.0))
    api.assign_region(model, "base body", "Aluminium 6061", thickness=DEPTH_M)
    api.assign_region(model, "fin body", "Aluminium 6061", thickness=DEPTH_M)
    api.assign_region(model, "die body", "Silicon die", thickness=DEPTH_M)
    base = create_part(model, "Spreader base", ["base body"])
    die = create_part(model, "Power die", ["die body"])
    create_part(model, "Fin block", ["fin body"])

    model.contacts.append(Contact("Die attach", "die attach seam", Constant(H_ATTACH),
                                  sides=[die.uid, base.uid]))
    model.bcs += [
        FixedTemperature("Cold plate", "base bottom", T=Constant(T_PLATE)),
        Adiabatic("Base left insulation", "base left"),
        HeatFlux("Die power", "die top", q=Constant(Q_DIE)),
        Convection("Fin top convection", "fin top", h=Constant(H_FIN), T_inf=Constant(T_AMB)),
        Convection("Fin side convection", "fin right", h=Constant(H_FIN),
                   T_inf=Constant(T_AMB), active=False),
    ]
    model.mesh_settings.global_size = 2 * MM
    return model


def build_heat_spreader_study(path: Path) -> Path:
    """Create a ``.tfstudy`` with the same three bodies through the study tool registry."""
    from thermalfea.study import analyst, open_study

    st = open_study(path, create=True, title="Heat spreader assembly study")
    try:
        def c(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            res = st.call(tool, args)
            if res.get("status") == "error":
                raise RuntimeError(f"{tool} failed: {res.get('message')}")
            return res

        al = {"name": "Aluminium 6061", "k": {"value": K_AL, "unit": "W/(m K)"}}
        si = {"name": "Silicon die", "k": {"value": 148.0, "unit": "W/(m K)"}}

        def rect(name: str, box: tuple[float, float, float, float],
                 mat: dict[str, Any]) -> dict[str, Any]:
            return {"name": name, "x": box[0], "y": box[1], "width": box[2] - box[0],
                    "height": box[3] - box[1], "material": mat}

        c("create_model_from_dimensions", {
            "operation_id": "hs-create", "name": "Heat spreader assembly",
            "analysis": "planar", "length_unit": "mm",
            "depth": {"value": DEPTH_M / MM, "unit": "mm"},
            "parts": [rect("Spreader base", BASE, al), rect("Power die", DIE, si),
                      rect("Fin block", FIN, al)],
        })
        c("propose_boundary_condition", {
            "operation_id": "hs-plate", "name": "Cold plate", "kind": "fixed_temperature",
            "target": {"part": "Spreader base", "y": [0.0, 0.0], "unit": "mm"},
            "value": {"value": T_PLATE, "unit": "K"}, "source": "supplied"})
        c("propose_boundary_condition", {
            "operation_id": "hs-left", "name": "Base left insulation", "kind": "adiabatic",
            "target": {"part": "Spreader base", "x": [0.0, 0.0], "unit": "mm"},
            "source": "supplied"})
        c("propose_boundary_condition", {
            "operation_id": "hs-power", "name": "Die power", "kind": "heat_flux",
            "target": {"part": "Power die", "y": [12.0, 12.0], "unit": "mm"},
            "value": {"value": 30_000.0, "unit": "W/m^2"}, "source": "supplied"})
        c("propose_boundary_condition", {
            "operation_id": "hs-fin", "name": "Fin top convection", "kind": "convection",
            "target": {"part": "Fin block", "y": [30.0, 30.0], "unit": "mm"},
            "value": {"value": H_FIN, "unit": "W/(m^2 K)"},
            "ambient": {"value": T_AMB, "unit": "K"}, "source": "supplied"})
        c("propose_contact", {
            "operation_id": "hs-attach", "name": "Die attach",
            "between": ["Power die", "Spreader base"],
            "conductance": {"value": H_ATTACH, "unit": "W/(m^2 K)"}, "source": "supplied"})
        analyst.confirm_model(st.session, channel="analyst_api")
        # A later change approved by the analyst, so the loaded revision is not the first.
        res = c("propose_load_change", {"operation_id": "hs-power-2", "load": "Die power",
                                        "value": {"value": Q_DIE, "unit": "W/m^2"},
                                        "source": "supplied"})
        if res.get("status") == "proposed":
            analyst.approve(st.session, res["proposal"]["id"], channel="analyst_api",
                            note="Example: corrected die heat flux")
    finally:
        st.close()
    return path


def write_examples(out_dir: Path) -> dict[str, Path]:
    """Write both disposable sources into ``out_dir`` and return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tfea = out_dir / "heat-spreader.tfea"
    api.save(build_heat_spreader_model(), tfea)
    study = build_heat_spreader_study(out_dir / "heat-spreader.tfstudy")
    return {"model": tfea, "study": study}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: make_inspection_examples.py OUTPUT_FOLDER")
    paths = write_examples(Path(sys.argv[1]).resolve())
    for kind, p in paths.items():
        sys.stdout.write(f"{kind}: {p}\n")
