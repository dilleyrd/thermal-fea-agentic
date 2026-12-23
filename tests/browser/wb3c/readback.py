"""Recompute heat rates of stored runs from their saved arrays, without the solver.

Usage: python readback.py PORTABLE.zip|STUDY.tfstudy [OUT.json]

Reads the last step of each results file with h5py. For planar steady runs of linear triangles
it assembles the conduction residual of every element (k, thickness, corner temperatures) and
sums it over the nodes of each fixed-temperature side: that is the heat entering there [W]. The
stored reactions, which the page shows, must agree. It also counts the triangles and the nodes on
each circle of the geometry: a circle is drawn as a polygon with that many corners. The
journal names the request, approval and revision behind each run.
"""

import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import h5py
import numpy as np


def constant(value: object) -> float | None:
    value = value.get("value") if isinstance(value, dict) else value
    return float(value) if isinstance(value, (int, float)) else None


def nodal_heat(h5: h5py.File) -> np.ndarray | None:
    """Heat entering each node through the boundary [W], or None when not applicable."""
    meta, xy = h5["meta"].attrs, h5["mesh/nodes"][()]
    if meta["analysis"] != "planar, steady":
        return None
    temp, out = h5["steps/fields/T"][-1], np.zeros(len(xy))
    regions = json.loads(meta["regions"])
    for block in h5["mesh/blocks"].values():
        if block.attrs["etype"] != "T3":
            return None
        conn, region = block["conn"][()], block["region"][()]
        for tag in np.unique(region):
            spec = regions[str(int(tag))]
            k, depth = constant(spec["material"]["k"]), constant(spec["thickness"])
            if k is None or depth is None or spec["material"].get("k2"):
                return None
            c = conn[region == tag]
            p, t = xy[c], temp[c]
            b = np.stack([p[:, (i + 1) % 3, 1] - p[:, (i + 2) % 3, 1] for i in range(3)], 1)
            g = np.stack([p[:, (i + 2) % 3, 0] - p[:, (i + 1) % 3, 0] for i in range(3)], 1)
            area = 0.5 * np.abs(b[:, 0] * g[:, 1] - b[:, 1] * g[:, 0])
            flux = (b * t).sum(1)[:, None] * b + (g * t).sum(1)[:, None] * g
            np.add.at(out, c, k * depth * flux / (4 * area[:, None]))
    return out


def circle_nodes(h5: h5py.File) -> dict[str, int]:
    """Mesh nodes that lie on each circle of the geometry."""
    xy = h5["mesh/nodes"][()][:, :2]
    model = json.loads(h5["meta"].attrs["model"])
    return {g["id"]: int(np.sum(np.abs(np.hypot(xy[:, 0] - g["xc"], xy[:, 1] - g["yc"])
                                       - g["radius"]) < 1e-6 * g["radius"]))
            for g in model.get("geometry", []) if g.get("type") == "circle"}


def read(folder: Path) -> dict:
    study = json.loads((folder / "study.json").read_text("utf-8"))
    journal = {j["after_revision"]: j for j in study["journal"]}
    rows = []
    for rid, run in study["runs"].items():
        path = folder / "runs" / rid / str(run.get("results"))
        if run["state"] != "complete" or not path.is_file():
            continue
        entry = journal.get(run["revision"], {})
        origin = entry.get("args", {}).get("origin", {})
        with h5py.File(path) as h5:
            sets = {s.attrs["name"]: s[()] for s in h5["mesh/node_sets"].values()}
            stored = {r.attrs["name"]: float(r[-1]) for r in h5["reactions"].values()}
            heat = nodal_heat(h5)
            loads = {b["name"]: b.get("selection") for b in json.loads(
                h5["meta"].attrs["model"])["bcs"]}
            own = {} if heat is None else {
                n: float(heat[sets[loads.get(n) if loads.get(n) in sets else n]].sum())
                for n in stored if n in sets or loads.get(n) in sets}
            cols = h5["steps/energy"].attrs["columns"]
            cols = cols if not isinstance(cols, str) else re.findall(r"'([^']+)'", cols)
            energy = dict(zip([c if isinstance(c, str) else c.decode() for c in cols],
                              map(float, h5["steps/energy"][-1]), strict=True))
            rows.append({
                "revision": run["revision"], "run_id": rid, "case_hash": run["case_hash"],
                "job_file_id_matches": h5["meta"].attrs["run_id"] == run["results_run_id"],
                "request": {k: origin.get(k) for k in ("input", "proposal_id", "request_id",
                                                       "owner_corrections")},
                "approved_proposal": entry.get("proposal_id"),
                "triangles": sum(len(b["conn"]) for b in h5["mesh/blocks"].values()
                                 if b.attrs["etype"] in ("T3", "T6")),
                "nodes_on_circles": circle_nodes(h5),
                "nodes": len(h5["mesh/nodes"]), "steps": len(h5["steps/time"]),
                "converged": bool(h5["steps/converged"][()].all()),
                "stored_heat_W": stored, "recomputed_heat_W": own,
                "largest_difference_W": max((abs(own[n] - stored[n]) for n in own),
                                            default=None),
                "energy_W": energy})
    return {"study": study["title"], "runs": sorted(rows, key=lambda r: (r["revision"] or 0))}


def main(source: str, out: str | None = None) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(source)
        if folder.suffix == ".zip":
            with zipfile.ZipFile(source) as z:
                z.extractall(tmp)
            folder = next(Path(tmp).rglob("study.json")).parent
        result = read(folder)
    text = json.dumps(result, indent=1)
    if out:
        Path(out).write_text(text, "utf-8")
    print(text)
    checked = [r for r in result["runs"] if r["recomputed_heat_W"]]
    return int(any(r["largest_difference_W"] > 1e-6 or not r["job_file_id_matches"]
                   for r in checked))


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
