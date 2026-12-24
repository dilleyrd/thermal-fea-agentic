"""Graphical evaluation of one verified run: field, probe and boundary heat (3B).

Every answer re-verifies the selected run with the same rule and readback as the comparison
(:func:`thermalfea.study.workbench_verify.read_one`), then reads that run's own stored case,
mesh and final temperature. Nothing is meshed, solved, written or taken from another run.
A run that cannot be used raises :class:`RunUnusable` with the reasons; a mesh that merely
cannot be *drawn* is reported as a display problem and its measurements stay available.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from ..core.errors import MeshError, ModelError
from ..model.serialize import from_json
from . import plate_definition as pdef
from . import run_identity
from . import workbench_compare as compare
from . import workbench_mesh as wmesh
from . import workbench_verify as verify
from .build import si
from .comparison import PERCENT_LABEL
from .jobs import results_path
from .record import StudyRecord
from .revision_label import rev_name

_TAGS = "stored in the results file"


class RunUnusable(ModelError):
    """The selected run has no usable stored result (its reasons are the message)."""

    def __init__(self, run_id: str, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons) or "the stored results are not usable")
        self.run_id = run_id
        self.reasons = reasons


class _Run:
    """One run, verified now, with its own case and native results."""

    def __init__(self, record: StudyRecord, run_id: str) -> None:
        from .. import api

        run = (record.data.get("runs") or {}).get(run_id)
        if run is None:
            raise RunUnusable(run_id, ["this study has no run with that identifier"])
        self.entry = compare.run_entry(record, run)
        if not self.entry["eligible"]:
            raise RunUnusable(run_id, self.entry["reasons"])
        self.read = verify.read_one(record, run)
        if not self.read["verified"]:
            raise RunUnusable(run_id, [self.read.get("error") or (
                "the stored results failed verification: "
                + ", ".join(k for k, v in self.read["checks"].items() if not v))])
        path = results_path(record, run)
        assert path is not None  # verified above
        self.results = api.Results(path)
        if self.results.run_id != run.get("results_run_id"):
            raise RunUnusable(run_id, ["the results file changed while it was being read"])
        # the saved case is the revision's own model (the hash was verified above)
        definition, problems = pdef.definition_from_model(
            from_json(record.get_model(self.read["identity"]["revision_model_hash"])))
        norm, _issues = pdef.validate_definition(definition) if definition else (None, [])
        if norm is None:
            raise RunUnusable(run_id, problems or ["the saved case is not a plate"])
        self.definition, self.norm = definition, norm

    def source(self) -> dict[str, Any]:
        """Identity shared by every value read from this run."""
        i = self.read["identity"]
        return {"kind": "run", "run_id": self.entry["run_id"], "revision": self.entry["revision"],
                "binding": self.entry["binding"], "current": self.entry["current"],
                "job_results_run_id": i["job_results_run_id"], "file_run_id": i["file_run_id"],
                "case_hash": i["case_hash"], "evidence": run_identity.VERIFIED}

    def edges(self) -> list[dict[str, Any]]:
        n = self.norm
        w, h = n["width_m"], n["height_m"]
        ends = {"left": [[0.0, 0.0], [0.0, h]], "right": [[w, 0.0], [w, h]],
                "bottom": [[0.0, 0.0], [w, 0.0]], "top": [[0.0, h], [w, h]]}
        out = []
        for edge in pdef.EDGES:
            spec, length = n["edges"][edge], h if edge in ("left", "right") else w
            out.append({"edge": edge, "label": pdef.EDGE_LABEL[edge], "kind": spec["kind"],
                        "condition": pdef.condition_name(edge),
                        "temperature_K": spec.get("T_K"), "length_m": length,
                        "physical_area_m2": length * n["depth_m"], "points_m": [ends[edge]],
                        "ok": True})
        return out


def field(path: Path, run_id: str) -> dict[str, Any]:
    """The run's own mesh with its final nodal temperature [K], in one checked response."""
    r = _Run(StudyRecord.open(path), run_id)
    mesh = r.results.mesh
    temps = np.asarray(r.results.temperature(-1), dtype=float)
    out: dict[str, Any] = {
        "source": r.source(), "case": {"definition": r.definition, "edges": r.edges()},
        "temperature": {
            "unit": "K", "min_K": float(temps.min()), "max_K": float(temps.max()),
            "nodes": int(temps.shape[0]), "step": "final stored step",
            "method": "stored nodal values, linear inside each triangle"},
        "imbalance_W": r.read["energy_balance"].get("imbalance"),
        "mesh": None, "arrays": None, "display_problem": None}
    try:
        n_tri = r.read["mesh"]["elements"]
        if n_tri > wmesh.MAX_DRAWN_TRIANGLES:
            raise MeshError(f"this mesh has {n_tri:,} triangles; at most "
                            f"{wmesh.MAX_DRAWN_TRIANGLES:,} are drawn")
        summary, arrays = wmesh.project(mesh, r.norm, tag_source=_TAGS)
        out["mesh"] = summary
        out["arrays"] = {**arrays, "temperature_K": temps.tolist()}
    except MeshError as exc:  # a drawing problem never invalidates a verified solution
        out["display_problem"] = (f"The run mesh cannot be drawn: {exc}. The stored results "
                                  "stay verified and can still be measured.")
    return out


def point_si(body: dict[str, Any]) -> tuple[float, float]:
    """Probe coordinates [m] from ``x`` and ``y`` values with length units."""
    return si(body.get("x"), "length", "x"), si(body.get("y"), "length", "y")


def probe(path: Path, run_id: str, x: float, y: float) -> dict[str, Any]:
    """Interpolated temperature at one physical point [m] of one verified run."""
    from ..post.path import value_at

    r = _Run(StudyRecord.open(path), run_id)
    value = float(value_at(r.results, -1, (x, y), "T"))
    out = {"source": r.source(), "x_m": x, "y_m": y, "inside": math.isfinite(value),
           "method": "shape functions of the triangle containing the point "
                     "(post.path.value_at); not the nearest node"}
    if not out["inside"]:
        w, h = r.norm["width_m"], r.norm["height_m"]
        return {**out, "T_K": None, "reason": (
            f"({x * 1000:g}, {y * 1000:g}) mm is outside the plate of "
            f"{rev_name(r.entry['revision'])} "
            f"(0 to {w * 1000:g} mm by 0 to {h * 1000:g} mm).")}
    return {**out, "T_K": value}


def boundary(path: Path, run_id: str, edge: str) -> dict[str, Any]:
    """Stored heat rate of one whole edge [W], positive into the solid."""
    from .. import api

    if edge not in pdef.EDGES:
        raise ModelError("Choose the left, right, bottom or top edge.")
    r = _Run(StudyRecord.open(path), run_id)
    e = next(x for x in r.edges() if x["edge"] == edge)
    out: dict[str, Any] = {
        "source": r.source(), "edge": edge, "label": e["label"], "condition": e["condition"],
        "kind": e["kind"], "temperature_K": e["temperature_K"], "length_m": e["length_m"],
        "heat_flow_area_m2": e["physical_area_m2"],
        "imbalance_W": r.read["energy_balance"].get("imbalance"),
        "imbalance_method": "stored energy balance of the whole model"}
    if e["kind"] != "fixed_temperature":
        return {**out, "measured": False, "heat_W": None, "method": None,
                "note": "This edge is insulated. Zero heat flow is the condition that was "
                        "applied, not a measurement."}
    m = api.measure(r.results, {"quantity": "boundary_heat", "source": e["condition"]},
                    run_id=r.results.run_id)
    return {**out, "measured": True, "heat_W": m["value_si"], "method": m.get("method"),
            "aggregation": m.get("aggregation"), "sign": m.get("sign"),
            "measured_source": m.get("source")}


def compact_compare(path: Path, run_ids: list[str]) -> dict[str, Any]:
    """The comparison rows of one or two selected runs, for an assistant (no arrays)."""
    base, comp = (run_ids[0], run_ids[1]) if len(run_ids) > 1 else (None, run_ids[0])
    res = compare.results(path, base, comp)
    for side in ("baseline", "comparison"):
        x = res[side]
        if x is not None and not x["eligible"]:
            raise RunUnusable(x["run_id"], x["reasons"])

    def run(x: dict[str, Any] | None) -> dict[str, Any] | None:
        if x is None:
            return None
        edges = {e["edge"]: ({"kind": e["kind"], "temperature_K": e["temperature_K"]}
                             if e["kind"] == "fixed_temperature" else {"kind": e["kind"]})
                 for e in x["edges"]}
        return {"run_id": x["run_id"], "revision": x["revision"], "binding": x["binding"],
                "job_results_run_id": x["identity"]["job_results_run_id"], "edges": edges}

    return {"baseline": run(res["baseline"]), "comparison": run(res["comparison"]),
            "rows": [{k: r[k] for k in ("id", "label", "unit", "baseline", "comparison", "delta")}
                     | ({"not_compared": r["withheld"]} if r["withheld"] else {})
                     | {k: r[k] for k in ("percent", "percent_reason", "reason_code",
                                          "baseline_source", "comparison_source")
                        if r.get(k) is not None}
                     for r in res["rows"]],
            "input_differences": res["input_differences"], "attribution": res["attribution"],
            "conventions": "SI; change is comparison minus baseline; percent is "
                           f"{PERCENT_LABEL}; heat is positive into the solid and "
                           "covers the whole named boundary"}


def source_of(path: Path, run_id: str) -> dict[str, Any]:
    """Identity of one verified run (used when only a view is requested)."""
    return _Run(StudyRecord.open(path), run_id).source()
