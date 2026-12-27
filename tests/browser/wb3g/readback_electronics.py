"""Recompute the numbers of an electronics study from its stored files, without ThermalFEA.

    python readback_electronics.py <study folder> <design-cases.json> <output.json>

It reads each results file with h5py and NumPy only: node coordinates, element connectivity,
temperatures and the solved model. Parts are found by where the element centers lie, the two
sides of the contact by which part an element edge belongs to. Nothing of ``thermalfea`` is
imported and no reference value of the exercise is written here. The case file supplies the
names and the values under test; every "recomputed" value comes from the arrays.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import h5py
import numpy as np

# the model card: x0, x1, y0, y1 [m] of each part, depth [m]
BOXES = {"Metal base": (0, .080, 0, .006), "Ceramic substrate": (0, .080, .006, .007),
         "Component A": (.014, .026, .007, .009), "Component B": (.054, .066, .007, .009)}
DEPTH = 0.020
POWERS = {"Component A": 18.0, "Component B": 9.0}
FLUID_K = 298.15


def arrays(path: Path) -> dict[str, Any]:
    found: dict[str, Any] = {}

    def visit(name: str, node: Any) -> None:
        if isinstance(node, h5py.Dataset):
            found[name] = node[()]

    with h5py.File(path, "r") as f:
        f.visititems(visit)
        found["attrs"] = {k: str(v)[:80] for k, v in f["meta"].attrs.items()}
    return found


def pick(data: dict[str, Any], *ends: str) -> np.ndarray:
    hit = [k for k in data if k != "attrs" and k.endswith(ends)]
    if not hit:
        raise SystemExit(f"no dataset ending in {ends}: {sorted(data)}")
    return np.asarray(data[sorted(hit)[0]])


def edge_means(xy: np.ndarray, tri: np.ndarray, T: np.ndarray, own: np.ndarray, y: float
               ) -> tuple[float, float, float]:
    """``(length, mean T, integral of T over the length)`` of the edges of ``own`` at height y."""
    total = weighted = 0.0
    for a, b in ((0, 1), (1, 2), (2, 0)):
        i, j = tri[own][:, a], tri[own][:, b]
        on = (np.abs(xy[i, 1] - y) < 1e-9) & (np.abs(xy[j, 1] - y) < 1e-9)
        length = np.hypot(*(xy[i[on]] - xy[j[on]]).T)
        total += length.sum()
        weighted += (length * (T[i[on]] + T[j[on]]) / 2).sum()
    return total, weighted / total, weighted


def nodal_heat(xy: np.ndarray, tri: np.ndarray, T: np.ndarray, own: np.ndarray, k: float,
             source: float) -> np.ndarray:
    """Nodal heat that the conduction matrix of a part leaves for its neighbors [W]."""
    p = xy[tri[own]]
    x, y = p[..., 0], p[..., 1]
    b = np.stack([y[:, 1] - y[:, 2], y[:, 2] - y[:, 0], y[:, 0] - y[:, 1]], 1)
    c = np.stack([x[:, 2] - x[:, 1], x[:, 0] - x[:, 2], x[:, 1] - x[:, 0]], 1)
    area = np.abs(b[:, 0] * c[:, 1] - b[:, 1] * c[:, 0]) / 2
    t = T[tri[own]]
    ke = k * DEPTH / (4 * area[:, None, None]) * (b[:, :, None] * b[:, None] + c[:, :, None]
                                                  * c[:, None])
    r = np.zeros(len(xy))
    np.add.at(r, tri[own], -np.einsum("eij,ej->ei", ke, t))
    if source:
        q = source / (area.sum() * DEPTH)
        np.add.at(r, tri[own], np.repeat((q * area * DEPTH / 3)[:, None], 3, axis=1))
    return r


def inspect(path: Path, h: float, hc: float) -> dict[str, Any]:
    data = arrays(path)
    xy, T = pick(data, "nodes", "coords"), pick(data, "temperature", "/T")
    xy = xy[:, :2]
    T = np.asarray(T, float).reshape(-1, len(xy))[-1] if T.size != len(xy) else T.ravel()
    tri = pick(data, "T3/conn", "conn", "connectivity").astype(int)
    cx, cy = xy[tri].mean(axis=1).T
    own = {n: (cx > b[0]) & (cx < b[1]) & (cy > b[2]) & (cy < b[3]) for n, b in BOXES.items()}
    assert sum(o.sum() for o in own.values()) == len(tri), "an element lies in no part"
    out: dict[str, Any] = {"elements": len(tri), "nodes": len(xy), "parts": {}}
    sizes = {}
    for name, mine in own.items():
        ids = np.unique(tri[mine])
        peak = T[ids].max()
        ties = ids[np.abs(T[ids] - peak) <= 1e-9]
        out["parts"][name] = {"peak_K": float(peak), "min_K": float(T[ids].min()),
                              "at_m": [float(v) for v in xy[ties[0]]], "equal_nodes": len(ties)}
        p = xy[tri[mine]]
        sides = np.hypot(*(p - np.roll(p, 1, axis=1)).transpose(2, 0, 1))
        sizes[name] = {"median_side_mm": float(np.median(sides) * 1e3),
                       "largest_side_mm": float(sides.max() * 1e3), "elements": int(mine.sum())}
    out["mesh"] = sizes
    out["rows_through_ceramic"] = 1e-3 / (sizes["Ceramic substrate"]["median_side_mm"] / 1e3)
    k = {"Metal base": 180.0, "Ceramic substrate": 25.0, "Component A": 100.0,
         "Component B": 100.0}
    length, wall, _ = edge_means(xy, tri, T, own["Metal base"], 0.0)
    _l, base, _ = edge_means(xy, tri, T, own["Metal base"], 0.006)
    joint, ceramic, _ = edge_means(xy, tri, T, own["Ceramic substrate"], 0.006)
    out["cooled_face"] = {"area_m2": length * DEPTH, "mean_K": wall,
                          "heat_W": h * length * DEPTH * (wall - FLUID_K)}
    out["contact"] = {"area_m2": joint * DEPTH, "ceramic_mean_K": ceramic, "base_mean_K": base,
                      "mean_jump_K": ceramic - base,
                      "heat_W": hc * joint * DEPTH * (ceramic - base)}
    # nodal balance of the conduction matrix assembled here: interior nodes must close
    r = sum(nodal_heat(xy, tri, T, own[n], k[n], POWERS.get(n, 0.0)) for n in own)
    boundary = (np.abs(xy[:, 1]) < 1e-9) | (np.abs(xy[:, 1] - 0.006) < 1e-9)
    out["heat_in_W"] = sum(POWERS.values())
    out["largest_interior_residual_W"] = float(np.abs(r[~boundary]).max())
    out["heat_out_of_solid_by_conduction_W"] = float(
        r[np.abs(xy[:, 1]) < 1e-9].sum())
    out["energy_error_W"] = out["heat_in_W"] - out["cooled_face"]["heat_W"]
    # heat that enters the ceramic under each component by the matrix, per component
    out["component_heat_W"] = {n: float(nodal_heat(
        xy, tri, T, own[n], k[n], POWERS[n])[np.unique(tri[own[n]])][
            np.abs(xy[np.unique(tri[own[n]]), 1] - 0.007) < 1e-9].sum()) for n in POWERS}
    return out


def main() -> None:
    study, cases, target = map(Path, sys.argv[1:4])
    doc = json.loads(cases.read_text(encoding="utf-8"))
    report, worst = [], {}
    for case in doc["cases"]:
        value = {i["name"]: float(i["text"].split("=")[1].split()[0]) for i in case["inputs"]
                 if "=" in i["text"]}
        film, joint = (case["checks"][k][0]["name"] for k in ("films", "contacts"))
        own = inspect(study / "runs" / case["run_id"] / "case.tfea.h5", value[film], value[joint])
        limits = {i["part"]: i["limit"] + 273.15 for i in doc["limits"]["items"]}
        shown = {p["part"]: p for p in case["verdict"]["parts"]}
        checks = case["checks"]
        diffs = {}
        for part, limit in limits.items():
            mine = own["parts"][part]
            mine["margin_K"] = limit - mine["peak_K"]
            mine["verdict"] = "passed" if mine["margin_K"] >= 0 else "failed"
            assert mine["verdict"] == shown[part]["status"], (case["name"], part)
            diffs[f"peak {part}"] = shown[part]["peak_K"] - mine["peak_K"]
            diffs[f"margin {part}"] = shown[part]["margin_K"] - mine["margin_K"]
        diffs["mean cooled wall"] = checks["films"][0]["wall_mean_K"] - own["cooled_face"][
            "mean_K"]
        diffs["mean contact jump"] = abs(checks["contacts"][0]["mean_jump_K"]) - own["contact"][
            "mean_jump_K"]
        diffs["heat in W"] = checks["heat_in_W"] - own["heat_in_W"]
        for name, d in diffs.items():
            worst[name] = max(worst.get(name, 0.0), abs(d))
        report.append({"case": case["name"], "revision": case["revision"],
                       "run_id": case["run_id"], "recomputed": own, "shown_minus_own": diffs})
    # float32 storage of temperatures would show here as about 1e-5 K
    result = {"note": "Recomputed from stored arrays without ThermalFEA code.",
              "largest_difference": worst, "cases": report}
    target.write_text(json.dumps(result, indent=1), encoding="utf-8")
    ok = all(v < 1e-4 for v in worst.values()) and all(
        abs(c["recomputed"]["energy_error_W"]) < 1e-5
        and abs(c["recomputed"]["contact"]["heat_W"] - 27) < 1e-5 for c in report)
    sys.stdout.write(json.dumps({"ok": ok, "largest_difference": worst}, indent=1) + "\n")
    for c in report:
        o = c["recomputed"]
        sys.stdout.write(
            f"{c['case']:30} A {o['parts']['Component A']['peak_K'] - 273.15:.3f} "
            f"({o['parts']['Component A']['margin_K']:+.3f}) "
            f"B {o['parts']['Component B']['peak_K'] - 273.15:.3f} "
            f"({o['parts']['Component B']['margin_K']:+.3f}) wall "
            f"{o['cooled_face']['mean_K'] - 273.15:.3f} jump {o['contact']['mean_jump_K']:.4f} "
            f"out {o['cooled_face']['heat_W']:.6f} W, {o['elements']} elements, ceramic rows "
            f"{o['rows_through_ceramic']:.1f}\n")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
