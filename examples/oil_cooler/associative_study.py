"""Associative oil-cooler parametric template and batch study (Specification 01 · F19, T05, §8).

Instantiates a versioned analysis template of the axisymmetric double-pipe oil cooler,
varies tube diameter and oil flow independently, exercises a deliberately split-wall
variant, and includes an impossible-diameter case whose failure is isolated so all
valid cases complete.

Run from the repository root::

    .venv\\Scripts\\python.exe examples\\oil_cooler\\associative_study.py --out out\\cooler_study
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from thermalfea import api
from thermalfea.core.errors import ThermalFEAError
from thermalfea.core.functions import Constant
from thermalfea.materials import library
from thermalfea.model.bcs import Adiabatic, Stream
from thermalfea.model.model import Model

# Nominal inputs matching examples/oil_cooler/oil_cooler.py and Spec 01 §8.
D_O_NOMINAL = 0.500 * 0.0254  # 0.0127 m (12.70 mm)
WALL_NOMINAL = 0.049 * 0.0254  # 0.0012446 m (1.2446 mm)
D_SHELL_NOMINAL = 0.020  # m
LENGTH_NOMINAL = 2.0  # m
M_OIL_NOMINAL = 0.002  # kg/s
M_WATER_NOMINAL = 0.003  # kg/s
T_OIL_IN = 350.0  # K
T_WATER_IN = 290.0  # K
COPPER = "Copper (pure)"
OIL = "Engine Oil (Unused)"
WATER = "Water"
NU_CIRCULAR = 3.66
NU_ANNULUS_INNER = ((0.05, 17.46), (0.10, 11.56), (0.25, 7.37), (0.50, 5.74), (1.00, 4.86))


def nominal_film_coefficients() -> tuple[float, float]:
    """Constant film coefficients at nominal geometry and inlet properties [W/(m^2 K)]."""
    d_i = D_O_NOMINAL - 2.0 * WALL_NOMINAL
    oil = library.fluid(OIL).props(T_OIL_IN)
    water = library.fluid(WATER).props(T_WATER_IN)
    xs, ys = zip(*NU_ANNULUS_INNER, strict=True)
    nu_w = float(np.interp(D_O_NOMINAL / D_SHELL_NOMINAL, xs, ys))
    h_oil = NU_CIRCULAR * float(oil.k) / d_i
    h_water = nu_w * float(water.k) / (D_SHELL_NOMINAL - D_O_NOMINAL)
    return h_oil, h_water


def independent_ntu(
    *,
    d_o: float,
    wall_t: float,
    d_shell: float,
    length: float,
    m_oil: float,
    m_water: float,
    h_oil: float,
    h_water: float,
) -> dict[str, float]:
    """Independent counterflow effectiveness-NTU and hydraulic calculations (Spec 01 §8)."""
    d_i = d_o - 2.0 * wall_t
    if d_i <= 0.0 or d_o >= d_shell:
        raise ValueError(
            f"invalid cooler geometry: D_i={d_i:g} m, D_o={d_o:g} m, D_s={d_shell:g} m"
        )
    a_oil = math.pi * d_i**2 / 4.0
    p_oil = math.pi * d_i
    d_h_oil = 4.0 * a_oil / p_oil
    a_ann = math.pi * (d_shell**2 - d_o**2) / 4.0
    # Full annulus wetted perimeter for hydraulics; heated tube circumference for exchange.
    p_ann_wetted = math.pi * (d_shell + d_o)
    d_h_ann = 4.0 * a_ann / p_ann_wetted
    ratio = d_o / d_shell
    area_inner = math.pi * d_i * length
    area_outer = math.pi * d_o * length

    k_cu = float(library.solid(COPPER).k.value)
    resistance = (
        1.0 / (h_oil * area_inner)
        + math.log(d_o / d_i) / (2.0 * math.pi * k_cu * length)
        + 1.0 / (h_water * area_outer)
    )
    ua = 1.0 / resistance
    c_oil = m_oil * float(library.fluid(OIL).props(T_OIL_IN).cp)
    c_water = m_water * float(library.fluid(WATER).props(T_WATER_IN).cp)
    c_min, c_max = min(c_oil, c_water), max(c_oil, c_water)
    cr, ntu = c_min / c_max, ua / c_min
    if abs(1.0 - cr) < 1e-9:
        eps = ntu / (1.0 + ntu)
    else:
        e_term = math.exp(-ntu * (1.0 - cr))
        eps = (1.0 - e_term) / (1.0 - cr * e_term)
    duty = eps * c_min * (T_OIL_IN - T_WATER_IN)
    return {
        "D_i": d_i,
        "A_oil": a_oil,
        "P_oil": p_oil,
        "D_h_oil": d_h_oil,
        "A_ann": a_ann,
        "P_ann_wetted": p_ann_wetted,
        "D_h_ann": d_h_ann,
        "diameter_ratio": ratio,
        "area_inner": area_inner,
        "area_outer": area_outer,
        "UA": ua,
        "Q": duty,
        "T_oil_out": T_OIL_IN - duty / c_oil,
        "T_water_out": T_WATER_IN + duty / c_water,
    }


def build_cooler_template_model(
    *,
    h_override: tuple[float, float] | None = None,
    n_axial: int = 50,
    split_axial: bool = False,
) -> Model:
    """Create the parameterized, recipe-driven oil cooler model ready to save as a template."""
    h_oil, h_water = h_override if h_override is not None else nominal_film_coefficients()
    model = api.new_model("axisymmetric", name="Associative Oil Cooler")
    model.strict = True

    r_in0 = D_O_NOMINAL / 2.0 - WALL_NOMINAL
    r_out0 = D_O_NOMINAL / 2.0
    geo = api.Geometry(model)
    if split_axial:
        # Deliberately segmented with reversed construction order (top before bottom).
        geo.rectangle(r_in0, LENGTH_NOMINAL / 2.0, WALL_NOMINAL, LENGTH_NOMINAL / 2.0, id="top_seg")
        geo.rectangle(r_in0, 0.0, WALL_NOMINAL, LENGTH_NOMINAL / 2.0, id="bot_seg")
        div_per_curve = max(1, n_axial // 2)
    else:
        geo.rectangle(r_in0, 0.0, WALL_NOMINAL, LENGTH_NOMINAL, id="tube_sec")
        div_per_curve = n_axial

    built = api.build(model)
    tube = api.create_part(model, "Copper Tube", ["all"])
    api.assign_region(model, "all", material=COPPER)
    api.set_attribute(model, "component", "tube", owner=tube.uid, kind="text", source="template")

    # Declarative selection recipes using parameter references ($r_in, $r_out, $L, $area_*).
    api.define_selection_recipe(
        model,
        "oil_wall",
        1,
        {"owner": tube.uid, "status": "exterior", "radius": ["$r_in", "$r_in"], "tolerance": 1e-6},
        expectations={
            "nonempty": True,
            "owners": [tube.uid],
            "connected": True,
            "span": {"axis": "z", "range": [0.0, "$L"]},
            "area": "$area_inner",
            "tolerance": 1e-6,
        },
    )
    api.define_selection_recipe(
        model,
        "water_wall",
        1,
        {
            "owner": tube.uid,
            "status": "exterior",
            "radius": ["$r_out", "$r_out"],
            "tolerance": 1e-6,
        },
        expectations={
            "nonempty": True,
            "owners": [tube.uid],
            "connected": True,
            "span": {"axis": "z", "range": [0.0, "$L"]},
            "area": "$area_outer",
            "tolerance": 1e-6,
        },
    )
    api.define_selection_recipe(
        model,
        "tube_ends",
        1,
        {
            "union": [
                {"owner": tube.uid, "status": "exterior", "y": [0.0, 0.0], "tolerance": 1e-6},
                {"owner": tube.uid, "status": "exterior", "y": ["$L", "$L"], "tolerance": 1e-6},
            ]
        },
        expectations={"nonempty": True, "owners": [tube.uid], "count": 2},
    )
    model.bcs.append(Adiabatic("insulated_ends", "tube_ends"))
    model.streams += [
        Stream(
            name="Oil",
            fluid=OIL,
            mode="in_plane",
            walls=["oil_wall"],
            flow_area=math.pi * (D_O_NOMINAL - 2 * WALL_NOMINAL) ** 2 / 4.0,
            wetted_perimeter=math.pi * (D_O_NOMINAL - 2 * WALL_NOMINAL),
            cross_section="circular",
            T_inlet=Constant(T_OIL_IN),
            mass_flow=Constant(M_OIL_NOMINAL),
            path=[(r_in0, 0.0), (r_in0, LENGTH_NOMINAL)],
            h_override=Constant(h_oil),
        ),
        Stream(
            name="Water",
            fluid=WATER,
            mode="in_plane",
            walls=["water_wall"],
            flow_area=math.pi * (D_SHELL_NOMINAL**2 - D_O_NOMINAL**2) / 4.0,
            wetted_perimeter=math.pi * (D_SHELL_NOMINAL + D_O_NOMINAL),
            cross_section="annulus_inner",
            diameter_ratio=D_O_NOMINAL / D_SHELL_NOMINAL,
            T_inlet=Constant(T_WATER_IN),
            mass_flow=Constant(M_WATER_NOMINAL),
            path=[(r_out0, LENGTH_NOMINAL), (r_out0, 0.0)],
            h_override=Constant(h_water),
        ),
    ]

    model.mesh_settings.global_size = LENGTH_NOMINAL / n_axial
    model.mesh_settings.element_shape = "quad"
    model.mesh_settings.curve_divisions = {
        "oil_wall": div_per_curve,
        "water_wall": div_per_curve,
        "tube_ends": 4,
    }
    model.mesh_settings.structured_surfaces = ["all"]

    # Dimensioned parameters & derived hydraulic/thermal relations (F16).
    model.parameters = {
        "D_o": {"unit": "mm", "default": D_O_NOMINAL * 1000.0, "min": 4.0, "max": 25.0},
        "wall_t": {"unit": "mm", "default": WALL_NOMINAL * 1000.0, "min": 0.2, "max": 5.0},
        "D_shell": {"unit": "mm", "default": D_SHELL_NOMINAL * 1000.0, "min": 10.0, "max": 50.0},
        "L": {"unit": "m", "default": LENGTH_NOMINAL, "min": 0.1, "max": 10.0},
        "m_oil": {"unit": "kg/s", "default": M_OIL_NOMINAL, "min": 1e-4, "max": 0.5},
        "m_water": {"unit": "kg/s", "default": M_WATER_NOMINAL, "min": 1e-4, "max": 0.5},
        "D_i": {"unit": "m", "expression": "D_o - 2 * wall_t", "min": 1e-4},
        "r_in": {"unit": "m", "expression": "D_i / 2"},
        "r_out": {"unit": "m", "expression": "D_o / 2"},
        "L_half": {"unit": "m", "expression": "L / 2"},
        "A_oil": {"unit": "m^2", "expression": "pi * D_i**2 / 4", "min": 1e-9},
        "P_oil": {"unit": "m", "expression": "pi * D_i", "min": 1e-5},
        "A_ann": {"unit": "m^2", "expression": "pi * (D_shell**2 - D_o**2) / 4", "min": 1e-9},
        "P_ann": {"unit": "m", "expression": "pi * (D_shell + D_o)", "min": 1e-5},
        "D_h_ann": {"unit": "m", "expression": "4 * A_ann / P_ann", "min": 1e-5},
        "ratio_ann": {"unit": "1", "expression": "D_o / D_shell", "min": 0.05, "max": 0.999},
        "area_inner": {"unit": "m^2", "expression": "pi * D_i * L"},
        "area_outer": {"unit": "m^2", "expression": "pi * D_o * L"},
    }
    if split_axial:
        geom_bindings = [
            {"target": "geometry/bot_seg/x", "parameter": "r_in"},
            {"target": "geometry/bot_seg/width", "parameter": "wall_t"},
            {"target": "geometry/bot_seg/height", "parameter": "L_half"},
            {"target": "geometry/top_seg/x", "parameter": "r_in"},
            {"target": "geometry/top_seg/y", "parameter": "L_half"},
            {"target": "geometry/top_seg/width", "parameter": "wall_t"},
            {"target": "geometry/top_seg/height", "parameter": "L_half"},
        ]
    else:
        geom_bindings = [
            {"target": "geometry/tube_sec/x", "parameter": "r_in"},
            {"target": "geometry/tube_sec/width", "parameter": "wall_t"},
            {"target": "geometry/tube_sec/height", "parameter": "L"},
        ]
    model.bindings = [
        *geom_bindings,
        {"target": "streams/Oil/flow_area", "parameter": "A_oil"},
        {"target": "streams/Oil/wetted_perimeter", "parameter": "P_oil"},
        {"target": "streams/Oil/mass_flow", "parameter": "m_oil"},
        {"target": "streams/Oil/path/0/0", "parameter": "r_in"},
        {"target": "streams/Oil/path/1/0", "parameter": "r_in"},
        {"target": "streams/Oil/path/1/1", "parameter": "L"},
        {"target": "streams/Water/flow_area", "parameter": "A_ann"},
        {"target": "streams/Water/wetted_perimeter", "parameter": "P_ann"},
        {"target": "streams/Water/diameter_ratio", "parameter": "ratio_ann"},
        {"target": "streams/Water/mass_flow", "parameter": "m_water"},
        {"target": "streams/Water/path/0/0", "parameter": "r_out"},
        {"target": "streams/Water/path/0/1", "parameter": "L"},
        {"target": "streams/Water/path/1/0", "parameter": "r_out"},
    ]
    model.requests = [
        {"name": "oil_outlet", "quantity": "outlet_temperature", "source": "Oil"},
        {"name": "water_outlet", "quantity": "outlet_temperature", "source": "Water"},
        {"name": "oil_duty", "quantity": "duty", "source": "Oil"},
        {"name": "water_duty", "quantity": "duty", "source": "Water"},
        {
            "name": "outer_wall_mean_T",
            "quantity": "mean_temperature",
            "selection": "water_wall",
            "method": "physical_area_weighted",
        },
    ]
    model.criteria = [
        {
            "name": "max_oil_outlet",
            "request": "oil_outlet",
            "operator": "<=",
            "limit": 335.0,
            "unit": "K",
            "reference_type": "analytical",
        },
        {
            "name": "min_water_duty",
            "request": "water_duty",
            "operator": ">=",
            "limit": 100.0,
            "unit": "W",
            "reference_type": "analytical",
        },
    ]
    api.ensure_ids(model)
    # Verify template build on nominal geometry before saving.
    api.resolve_case(model, built, apply=True)
    return model


def run_batch_study(out_dir: str | Path, *, n_axial: int = 50) -> list[dict[str, Any]]:
    """Save the versioned template, run all §8/T05 cases in isolation, and write CSV/JSON rows."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    h_oil, h_water = nominal_film_coefficients()

    tpl_path = root / "oil_cooler_template.json"
    split_tpl_path = root / "oil_cooler_split_template.json"
    api.save_template(
        build_cooler_template_model(h_override=(h_oil, h_water), n_axial=n_axial),
        tpl_path,
        name="oil_cooler",
        version="1.0.0",
        required_inputs=["D_o", "m_oil"],
        description="Axisymmetric counterflow oil cooler template",
    )
    api.save_template(
        build_cooler_template_model(
            h_override=(h_oil, h_water), n_axial=n_axial, split_axial=True
        ),
        split_tpl_path,
        name="oil_cooler_split",
        version="1.0.0",
        required_inputs=["D_o", "m_oil"],
        description="Split-wall axisymmetric counterflow oil cooler template",
    )

    cases = [
        {"case": "nominal", "template": tpl_path, "inputs": {"D_o": 12.7, "m_oil": 0.002}},
        {"case": "od_14mm", "template": tpl_path, "inputs": {"D_o": 14.0, "m_oil": 0.002}},
        {"case": "high_flow", "template": tpl_path, "inputs": {"D_o": 12.7, "m_oil": 0.004}},
        {"case": "split_wall", "template": split_tpl_path, "inputs": {"D_o": 12.7, "m_oil": 0.002}},
        {"case": "impossible_od", "template": tpl_path, "inputs": {"D_o": 22.0, "m_oil": 0.002}},
    ]

    rows: list[dict[str, Any]] = []
    for spec in cases:
        case_name = str(spec["case"])
        case_dir = root / case_name
        case_dir.mkdir(parents=True, exist_ok=True)
        row: dict[str, Any] = {
            "case": case_name,
            "inputs": dict(spec["inputs"]),
            "status": "failed",
            "error": "",
            "case_dir": str(case_dir),
        }
        try:
            instance = api.instantiate_template(
                spec["template"], inputs=spec["inputs"], name=f"cooler-{case_name}"
            )
            params_si = api.evaluate_parameters(instance)
            effective_record = {
                "case": case_name,
                "template": instance.template,
                "inputs": spec["inputs"],
                "parameters_si": params_si,
            }
            (case_dir / "effective_inputs.json").write_text(
                json.dumps(effective_record, sort_keys=True, indent=2) + "\n", encoding="utf-8"
            )
            built = api.build(instance)
            resolution = api.resolve_case(instance, built, apply=True)
            if not resolution.ok:
                raise ThermalFEAError("; ".join(i["message"] for i in resolution.issues))
            mesh = api.mesh(instance, built)
            model_file = case_dir / "case.tfea"
            api.save(instance, model_file)
            results_file = case_dir / "case.tfea.h5"
            res = api.solve(instance, mesh, built=built, path=results_file)

            m_oil_out = api.measure(res, instance.requests[0], run_id=res.run_id)
            m_water_out = api.measure(res, instance.requests[1], run_id=res.run_id)
            m_oil_duty = api.measure(res, instance.requests[2], run_id=res.run_id)
            m_water_duty = api.measure(res, instance.requests[3], run_id=res.run_id)
            m_wall_mean = api.measure(res, instance.requests[4], run_id=res.run_id)
            verdict = api.evaluate_criteria(res, instance.requests, instance.criteria)

            ntu = independent_ntu(
                d_o=params_si["D_o"],
                wall_t=params_si["wall_t"],
                d_shell=params_si["D_shell"],
                length=params_si["L"],
                m_oil=params_si["m_oil"],
                m_water=params_si["m_water"],
                h_oil=h_oil,
                h_water=h_water,
            )
            row.update({
                "status": "complete",
                "run_id": res.run_id,
                "model_file": str(model_file),
                "results_file": str(results_file),
                "D_o_m": params_si["D_o"],
                "D_i_m": params_si["D_i"],
                "m_oil_kg_s": params_si["m_oil"],
                "area_inner_geom_m2": resolution.selections["oil_wall"]["physical_area"]["value"],
                "area_outer_geom_m2": resolution.selections["water_wall"]["physical_area"]["value"],
                "T_oil_out_K": m_oil_out["value_si"],
                "T_water_out_K": m_water_out["value_si"],
                "Q_oil_release_W": -m_oil_duty["value_si"],
                "Q_water_gain_W": m_water_duty["value_si"],
                "T_outer_wall_mean_K": m_wall_mean["value_si"],
                "ntu_T_oil_out_K": ntu["T_oil_out"],
                "ntu_T_water_out_K": ntu["T_water_out"],
                "ntu_Q_W": ntu["Q"],
                "criteria_status": verdict["status"],
                "water_wall_members": resolution.selections["water_wall"]["member_count"],
            })
        except (ThermalFEAError, ValueError) as exc:
            row["error"] = str(exc)
            (case_dir / "failure.json").write_text(
                json.dumps(row, sort_keys=True, indent=2) + "\n", encoding="utf-8"
            )
        rows.append(row)

    (root / "study_results.json").write_text(
        json.dumps(rows, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    fieldnames = [
        "case", "status", "error", "D_o_m", "D_i_m", "m_oil_kg_s",
        "area_inner_geom_m2", "area_outer_geom_m2",
        "T_oil_out_K", "T_water_out_K", "Q_oil_release_W", "Q_water_gain_W",
        "T_outer_wall_mean_K", "ntu_T_oil_out_K", "ntu_T_water_out_K", "ntu_Q_W",
        "criteria_status", "water_wall_members", "run_id",
    ]
    with (root / "study_results.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Run associative oil cooler batch study.")
    parser.add_argument("--out", default="out/cooler_study", help="Output directory")
    parser.add_argument("--n-axial", type=int, default=50, help="Axial divisions")
    args = parser.parse_args()
    rows = run_batch_study(args.out, n_axial=args.n_axial)
    ok = sum(1 for r in rows if r["status"] == "complete")
    failed = len(rows) - ok
    print(f"Associative study finished: {ok} complete, {failed} failed -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
