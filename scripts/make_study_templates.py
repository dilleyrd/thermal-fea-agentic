"""Regenerate the packaged study templates in ``src/thermalfea/study/templates/``.

Templates are built by the accepted example builders (no physics is re-derived here):

* ``oil_cooler``  · ``examples/oil_cooler/associative_study.build_cooler_template_model`` with
  the nominal constant films of ``nominal_film_coefficients()`` (correlation values at the
  inlet temperatures, then held constant). The example's demonstration criteria are removed:
  requirements belong to each study's objective.
* ``pump_closure`` · ``examples/pump_closure/closure_model.build_model(kind="steady",
  mesh_factor=2.0)`` with parts per body, named contact sides and the seat/seal-land recipes
  of the Spec 01 T06 acceptance test.
* ``pump_closure_unlabeled`` · the same model with every joint label replaced by neutral
  names in a shuffled order (Spec 02 E03): main seat and seal land join the same two parts.

Run: ``.venv\\Scripts\\python.exe scripts\\make_study_templates.py``
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "thermalfea" / "study" / "templates"
sys.path.insert(0, str(ROOT / "src"))

from thermalfea import api  # noqa: E402


def _load(rel: str, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def cooler(split: bool = False) -> None:
    study = _load("examples/oil_cooler/associative_study.py", f"tpl_cooler_{split}")
    model = study.build_cooler_template_model(split_axial=split)
    model.name = "Reference oil cooler" + (" (wall split at the axial midpoint)" if split else "")
    model.criteria = []
    h_oil, h_water = study.nominal_film_coefficients()
    api.save_template(
        model, OUT / f"oil_cooler{'_split' if split else ''}.tfea-template",
        name="oil_cooler" + ("_split" if split else ""), version="1.0.0",
        description=(
            "Axisymmetric 2 m copper double-pipe counterflow oil cooler; oil in the tube "
            "(350 K inlet), water in the annulus (290 K inlet). Constant film coefficients "
            f"h_oil = {h_oil:.6g} and h_water = {h_water:.6g} W/(m^2 K) (laminar fully "
            "developed correlations at the inlet temperatures, held constant). Quasi-steady "
            "1-D streams: no fluid transport delay or storage."
            + (" The copper wall is built as two axial halves joined at L/2 (equivalent "
               "geometry; every wall recipe resolves to both halves)." if split else "")
        ),
    )


def closure(unlabeled: bool) -> None:
    mod = _load("examples/pump_closure/closure_model.py", f"tpl_closure_{unlabeled}")
    params = mod.load_params()
    model, built = mod.build_model(params, kind="steady", mesh_factor=2.0)
    parts = {body: api.create_part(model, body, [body]).uid for body in mod.BODIES}
    g = params["geometry"]
    r0 = g["casing_vertices"][0][0] * mod.MM
    r9 = g["casing_vertices"][9][0] * mod.MM
    rs = g["seal_land_r_out"] * mod.MM
    for name, (lo, hi) in (("seal_land", (r0, rs)), ("main_seat", (rs, r9))):
        api.define_selection_recipe(
            model, name, 1,
            {"status": "shared", "owner": parts["casing"],
             "adjacent_owner": parts["flange_inner"], "y": [0.0, 0.0], "radius": [lo, hi],
             "tolerance": 1e-5},
            expectations={"nonempty": True,
                          "owners": [parts["casing"], parts["flange_inner"]]},
        )
    for c in model.contacts:
        src, dst = mod.CONTACT_SIDES[c.name]
        c.sides = [parts[src], parts[dst]]
    model.name = "Pump closure (steady hot case)"
    name = "pump_closure"
    if unlabeled:
        import hashlib

        order = sorted((c.name for c in model.contacts),
                       key=lambda n: hashlib.sha256(n.encode()).hexdigest())
        mapping = {old: f"joint_{i + 1}" for i, old in enumerate(order)}
        for c in model.contacts:
            old = c.selection
            new = mapping[c.name]
            model.selections[new] = model.selections.pop(old)
            model.selections[new].name = new
            c.name, c.selection = new, new
        model.contacts.sort(key=lambda c: c.name)
        model.name = "Pump closure (unlabeled joints)"
        name = "pump_closure_unlabeled"
    api.resolve_case(model, built, apply=True)
    api.save_template(
        model, OUT / f"{name}.tfea-template", name=name, version="1.0.0",
        description=(
            "Axisymmetric canned-motor pump main closure, steady hot case (examples/"
            "pump_closure, coarse mesh factor 2). Nine bodies, convection films H, M, Cw, J, "
            "A, adiabatic truncation planes and stud/nut sides, and finite contacts."
            + (" Joint labels are neutral (E03 fixture)." if unlabeled else "")
        ),
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    cooler()
    cooler(split=True)
    closure(False)
    closure(True)
    print("templates written to", OUT)
