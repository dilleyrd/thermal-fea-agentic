"""The synthetic electronics cooling study of 3G as native operations (no reference results)."""

from __future__ import annotations

from typing import Any

#: name, geometry id, x0, x1, y0, y1 [mm], k [W/(m·K)]
PARTS = [("Metal base", "base", 0, 80, 0, 6, 180),
         ("Ceramic substrate", "ceramic", 0, 80, 6, 7, 25),
         ("Component A", "comp_a", 14, 26, 7, 9, 100),
         ("Component B", "comp_b", 54, 66, 7, 9, 100)]
HTC = "W/(m²·K)"


def q(value: float, unit: str) -> dict[str, Any]:
    return {"value": value, "unit": unit}


def electronics(contact: float = 4000, cooling: float = 500, size: float = 2.0,
                fine: float = 1.0) -> list[dict[str, Any]]:
    """Operations that build the study from Rev0; the default mesh is coarse, for quick tests."""
    ops: list[dict[str, Any]] = [
        {"op": "add_geometry", "kind": "rectangle", "id": i, "fields": {
            "x": q(x0, "mm"), "y": q(y0, "mm"), "width": q(x1 - x0, "mm"),
            "height": q(y1 - y0, "mm")}} for _n, i, x0, x1, y0, y1, _k in PARTS]
    for name, i, *_box, k in PARTS:
        ops += [{"op": "add_material", "name": f"{name} material",
                 "fields": {"k": q(k, "W/(m·K)")}},
                {"op": "add_part", "name": name, "target": {"geometry": [i]},
                 "material": f"{name} material", "thickness": q(20, "mm")}]
    ops += [{"op": "add_load", "kind": "heat_power", "name": f"Power {c}",
             "target": {"part": f"Component {c}"}, "fields": {"P": q(p, "W")}}
            for c, p in (("A", 18), ("B", 9))]
    return [*ops,
            {"op": "add_load", "kind": "convection", "name": "Coolant", "target": {
                "part": "Metal base", "status": "exterior", "y": [0, 0], "unit": "mm"},
             "fields": {"h": q(cooling, HTC), "T_inf": q(25, "degC")}},
            {"op": "add_contact", "name": "Ceramic/base contact",
             "target": {"between": ["Metal base", "Ceramic substrate"]},
             "conductance": q(contact, HTC)},
            {"op": "set_mesh", "fields": {"global_size": q(size, "mm"), "order": 1}},
            {"op": "set_mesh_rule", "rule": "part_sizes",
             "target": {"geometry": ["ceramic", "comp_a", "comp_b"]}, "size": q(fine, "mm")}]


def contact(value: float) -> dict[str, Any]:
    return {"op": "edit_contact", "contact": "Ceramic/base contact",
            "conductance": q(value, HTC)}


def cooling(value: float) -> dict[str, Any]:
    return {"op": "edit_load", "load": "Coolant", "fields": {"h": q(value, HTC)}}
