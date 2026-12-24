"""Offline numerical check of a browser-saved 3A plate study (explicit, repeatable).

Two commands, both local and offline (no provider, no browser)::

    python -m thermalfea.study.workbench_verify solve --root FOLDER --key STUDY_KEY \
        --revision 1 --authorize
    python -m thermalfea.study.workbench_verify read --root FOLDER --key STUDY_KEY

``solve`` reads back the persisted definition of exactly one saved revision, takes the study's
writer lock (the browser editor must have released it with **Close study**), records the
analyst confirmation and an explicit authorization for that revision (channel ``cli``),
rechecks revision and physical basis at submission, and runs one job through the normal
``JobQueue`` -> ``study.worker`` path. A run with verified results for the same revision is
never repeated; a run recorded complete whose stored results fail verification is reported
(``evidence_invalid``) and neither repaired nor replaced by a new job. ``read`` never takes
the writer lock, never meshes or solves: it reopens each completed run's ``case.tfea`` and
HDF5 results and reports mesh counts, the interpolated temperature at the plate centre, both
fixed-temperature reactions and the stored energy balance. A revision is reported solved only
when a current run's shared evidence check (:func:`run_identity.check_evidence`) and every
readback check pass.

``--root`` defaults to the Workbench's own studies folder (``THERMALFEA_STUDIES_ROOT`` when
set, else the user config folder), so the command shown in the Solve stage needs no path.

The plate is never rebuilt from constants here: the solved case is the saved revision.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from ..core.errors import ModelError
from ..model.serialize import from_json, to_json
from . import open_study, run_identity, workbench_solve
from . import plate_definition as pdef
from .jobs import results_path
from .record import SUFFIX, StudyRecord, WriterLock, now, physical_digest
from .revision_label import rev_name


def find_study(root: Path | None, key: str | None, study: Path | None) -> Path:
    """The study folder from ``--study`` or from ``--root`` and a study key."""
    if study is not None:
        return study
    if not key:
        raise ModelError("give --study FOLDER, or --key STUDY_KEY (with --root FOLDER when "
                         "the study is not in the Workbench's default folder)")
    if root is None:
        from .workbench_study import default_studies_root  # imports this module (3B)

        root = default_studies_root()
    for p in sorted(Path(root).glob(f"*{SUFFIX}")):
        try:
            data = StudyRecord.open(p).data
        except (ModelError, OSError, ValueError):
            continue
        if data.get("study_id") == key:
            return p
    raise ModelError(f"no study with key {key} under {root}")


def _revision_entry(data: dict[str, Any], revision: int) -> dict[str, Any]:
    for r in data["revisions"]:
        if r.get("variant") is None and r["revision"] == revision:
            return r
    raise ModelError(f"the study has no saved {rev_name(revision)}")


def _blocking(data: dict[str, Any], revision: int, model_json: dict[str, Any]) -> list[str]:
    """Open entries and validation errors that prevent a solve of a saved revision."""
    from .. import api
    from .native_view import open_entry_text
    from .workbench_native import revision_unresolved

    model = from_json(model_json)
    try:
        found = [i.message for i in api.validate(model, api.build(model))
                 if i.severity == "error"]
    except ModelError as exc:
        found = [str(exc)]
    return [open_entry_text(model, key, entry) for key, entry in
            revision_unresolved(data, revision).items()] + found


def solve(path: Path, revision: int, *, authorize: bool, wait_s: float = 600.0
          ) -> dict[str, Any]:
    """Explicitly solve one saved revision once (see module docstring)."""
    from .workbench_study import ORIGIN

    data = StudyRecord.open(path).data
    if (data.get("workbench") or {}).get("origin") != ORIGIN:
        raise ModelError("this command only solves studies created by the browser editor")
    entry = _revision_entry(data, revision)
    model_json = StudyRecord.open(path).get_model(entry["model_hash"])
    definition, _problems = pdef.definition_from_model(from_json(model_json))
    blocked = _blocking(data, revision, model_json)
    if blocked:
        raise ModelError(f"{rev_name(revision)} cannot be solved yet: " + "; ".join(blocked))
    basis = physical_digest(model_json)
    plan = {"study_key": data["study_id"], "revision": revision,
            "model_hash": entry["model_hash"], "basis_physical": basis,
            "definition": definition}
    if not authorize:
        return {"status": "not_authorized", "plan": plan,
                "message": "add --authorize to run this one local job"}
    holder = f"verify-{int(now() * 1000)}"
    # 3A.1: claim the writer BEFORE opening the study for writing, so a losing contender
    # never reconnects jobs or writes recovery state; then recheck the authoritative record.
    lock = WriterLock.try_acquire(path, holder)
    if lock is None:
        raise ModelError("another ThermalFEA process holds this study's writer lock (for "
                         "example the browser editor); click Close study there, then run "
                         "this command again. Nothing was changed.")
    try:
        st = open_study(path, actor="analyst", client="cli")
        try:
            data = st.record.data
            entry = _revision_entry(data, revision)
            prior = workbench_solve.recorded_outcome(st.record, revision)
            if prior is not None:
                text = {
                    "already_solved": "this revision was already solved (verified stored "
                                      "results); use the read command",
                    "in_progress": "a job for this revision is already queued or running",
                    "evidence_invalid": (
                        f"run {prior['run_id']} is recorded complete for {rev_name(revision)}, "
                        "but its "
                        "stored results failed verification ("
                        + "; ".join(prior.get("problems") or []) + "). It is not treated as a "
                        "solution. No job was started and nothing was repaired; inspect it with "
                        "the read command.")}[prior["status"]]
                return {"plan": plan, **prior, "message": text}
            # revision, saved model and basis are rechecked under the writer, at submission
            op_id = f"verify-r{revision}-{basis[:16]}"
            run = workbench_solve.submit_saved(
                st, revision=revision, model_hash=entry["model_hash"], basis=basis,
                channel="cli", event=workbench_solve.CLI_EVENT, operation_id=op_id,
                label=f"3A verification {rev_name(revision)}", purpose="3A offline numerical check")
            run = st.jobs.wait(run["run_id"], timeout=wait_s)
            return {"status": run["state"], "plan": plan, "run_id": run["run_id"],
                    "operation_id": op_id, "case_hash": run.get("case_hash"),
                    "mesh": run.get("mesh"), "error": run.get("error")}
        finally:
            st.close()
    finally:
        lock.release()


def read_run(record: StudyRecord, run: dict[str, Any]) -> dict[str, Any]:
    """Read one stored run without solving: identities, mesh, field, probe, reactions."""
    from .. import api
    from ..post.path import value_at

    out: dict[str, Any] = {"run_id": run["run_id"], "revision": run.get("revision"),
                           "state": run.get("state"), "checks": {}}
    path = results_path(record, run)
    if run.get("state") != "complete" or path is None:
        out["checks"]["complete"] = False
        return out
    res = api.Results(path)
    case = api.load(record.run_dir(run["run_id"]) / "case.tfea")
    rev_entry = next((r for r in record.data["revisions"]
                      if r.get("variant") is None and r["revision"] == run.get("revision")), {})
    mesh = res.mesh
    temps = res.temperature()
    n_nodes = int(mesh.nodes.shape[0])
    n_elems = int(sum(len(getattr(b, "conn", ())) for b in mesh.blocks))
    out["identity"] = {
        "study_run_id": run["run_id"], "job_results_run_id": run.get("results_run_id"),
        "file_run_id": res.run_id, "file_status": res.status,
        "converged_last_step": bool(res.converged[-1]), "steps": int(res.n_steps),
        "case_hash": run.get("case_hash"), "revision_model_hash": rev_entry.get("model_hash"),
        "basis_physical": run.get("basis_physical"),
        "file_model_hash": res.meta.get("model_hash"),
    }
    out["checks"] = {
        "complete": res.status == "complete",
        "converged": bool(res.converged[-1]),
        "job_matches_file_run_id": bool(run.get("results_run_id")) and bool(res.run_id) and (
            run.get("results_run_id") == res.run_id),
        "case_is_saved_revision": bool(run.get("case_hash")) and (
            run.get("case_hash") == rev_entry.get("model_hash")),
        "basis_matches_case": bool(run.get("basis_physical")) and (
            run.get("basis_physical") == physical_digest(to_json(case))),
        "mesh_nonempty": n_nodes > 0 and n_elems > 0,
        "field_aligned": int(temps.shape[0]) == n_nodes,
    }
    out["mesh"] = {"nodes": n_nodes, "elements": n_elems,
                   "job_reported": run.get("mesh")}
    out["field"] = {"T_min_K": float(temps.min()), "T_max_K": float(temps.max())}
    plate = pdef.definition_from_model(case)[0] is not None
    g = next((x for x in to_json(case)["geometry"] if x.get("type") == "rectangle"), None)
    out["probe"] = None
    if plate and g is not None:
        probe = (g["x"] + g["width"] / 2.0, g["y"] + g["height"] / 2.0)
        out["probe"] = {"point_m": list(probe), "T_K": value_at(res, -1, probe, "T"),
                        "method": "shape-function interpolation (post.path.value_at)"}
    reactions = []
    named = set(res.heat_flow_names)
    for bc in case.bcs:
        if bc.name not in named:
            continue
        m = api.measure(res, {"quantity": "boundary_heat", "source": bc.name},
                        run_id=res.run_id)
        reactions.append({"source": bc.name, "source_uid": bc.uid, "W": m["value_si"],
                          "method": m.get("method"), "aggregation": m.get("aggregation"),
                          "sign": m.get("sign")})
    out["reactions"] = reactions
    need = run_identity.required_terms(to_json(case))
    out["checks"]["reactions_present"] = set(need["heat"]) <= named
    eb = res.energy_balance()
    out["energy_balance"] = {k: float(v[-1]) for k, v in eb.items()}
    if not plate or g is None:
        out["case"] = {"name": case.name, "analysis": f"{case.solution.kind} {case.analysis}",
                       "mesh_target_m": case.mesh_settings.global_size}
        return out
    mat = next(iter(case.materials.values()))
    out["case"] = {"k_W_mK": float(mat.k.value), "depth_m": float(case.regions[0].thickness),
                   "width_m": g["width"], "height_m": g["height"],
                   "mesh_target_m": case.mesh_settings.global_size}
    return out


def read_one(record: StudyRecord, src: dict[str, Any]) -> dict[str, Any]:
    """Readback of one run with its binding, lifecycle and evidence verdict.

    Shared by the ``read`` command and the Workbench's Evaluate stage (3A.2).
    """
    try:
        r = read_run(record, src)
    except Exception as exc:  # noqa: BLE001 - report unreadable evidence, never repair
        r = {"run_id": src.get("run_id"), "revision": src.get("revision"),
             "state": src.get("state"),
             "checks": {"complete": False, "results_readable": False},
             "error": f"stored results could not be read ({type(exc).__name__})"}
    cls = run_identity.classify_run(record.data, src, record=record)
    r["binding"] = cls["binding"]
    r["current"] = cls["current"]
    r["lifecycle"] = cls["lifecycle"]
    r["evidence"] = cls["evidence"]
    r["evidence_problems"] = cls["evidence_problems"]
    r["identity_reasons"] = cls["reasons"]
    r["checks"]["revision_bound"] = cls["binding"] in (run_identity.CURRENT,
                                                       run_identity.HISTORICAL)
    # 3A.1 C4: verified only when the shared evidence check AND every readback check
    # pass; a failed or unreadable result never contributes to solved status
    r["verified"] = (cls["evidence"] == run_identity.VERIFIED and "identity" in r
                     and bool(r["checks"]) and all(r["checks"].values()))
    r["solves_current"] = cls["binding"] == run_identity.CURRENT and r["verified"]
    return r


def read(path: Path) -> dict[str, Any]:
    """Read every run of the study (read-only: no writer lock, no mesh, no solve)."""
    record = StudyRecord.open(path)
    before = len(record.data["runs"])
    runs = [read_one(record, src) for src in run_identity.ordered_runs(record.data)]
    after = len(StudyRecord.open(path).data["runs"])
    saved = run_identity.current_revision(record.data)
    return {"study_key": record.data["study_id"], "saved_revision": saved,
            "saved_revision_solved": any(r["solves_current"] for r in runs),
            "revisions": [{"revision": n, "model_hash": e.get("model_hash"),
                           "current": n == saved,
                           "runs": [r["run_id"] for r in runs if r["revision"] == n],
                           "verified_runs": [r["run_id"] for r in runs
                                             if r["revision"] == n and r["verified"]]}
                          for n, e in sorted(run_identity.baseline_revisions(
                              record.data).items())],
            "other_runs": [r["run_id"] for r in runs if r["binding"] in (
                run_identity.UNBOUND, run_identity.CONFLICT, run_identity.VARIANT)],
            "runs": runs, "jobs_before": before, "jobs_after": after}


def _run_label(r: dict[str, Any]) -> str:
    """Binding, lifecycle and evidence, kept distinct (3A.1 C4)."""
    ev = {"verified": "verified results", "invalid": "results FAILED verification",
          "unavailable": "results unavailable", "pending": "verification pending",
          "not_applicable": "no results claimed"}.get(r.get("evidence"), "evidence unknown")
    return f"{r.get('binding')} / {r.get('lifecycle') or r.get('state')} / {ev}"


def _fmt(report: dict[str, Any]) -> str:
    saved = report["saved_revision"]
    cur = [r for r in report["runs"] if r.get("binding") == "current"
           and r.get("lifecycle") == "complete"]
    if report.get("saved_revision_solved"):
        state = "solved: verified results"
    elif any(r.get("evidence") in ("invalid", "unavailable") for r in cur):
        state = "NOT solved: a run is recorded complete but its results failed verification"
    else:
        state = "unsolved"
    lines = [f"Study {report['study_key']}  saved {rev_name(saved)} ({state})  "
             f"jobs {report['jobs_after']} (no job started by this command)"]
    by_id = {r["run_id"]: r for r in report["runs"]}
    for rv in report.get("revisions", []):
        lines.append(f"  {rev_name(rv['revision'])} "
                     f"{'current' if rv['current'] else 'historical'}: "
                     + ("; ".join(f"{rid} ({_run_label(by_id[rid])})" for rid in rv["runs"])
                        or "no run"))
    for rid in report.get("other_runs", []):
        r = by_id[rid]
        lines.append(f"  {rid} (not bound to a saved baseline revision: {_run_label(r)})")
    for r in report["runs"]:
        if "identity" not in r:
            lines.append(f"  {r['run_id']} {rev_name(r['revision'])}: {_run_label(r)}"
                         + (f" - {'; '.join(r['evidence_problems'])}"
                            if r.get("evidence_problems") else "")
                         + (f" ({r['error']})" if r.get("error") else ""))
            continue
        tag = _run_label(r)
        what = (f"k={r['case']['k_W_mK']:g} W/(m K)" if "k_W_mK" in r["case"]
                else r["case"]["analysis"])
        lines.append(f"  {r['run_id']}  {rev_name(r['revision'])} ({tag})  {what}  "
                     f"mesh {r['mesh']['nodes']} nodes / {r['mesh']['elements']} elements")
        if r["probe"]:
            x_mm, y_mm = (c * 1000 for c in r["probe"]["point_m"])
            lines.append(f"    T at centre {r['probe']['T_K']:.4f} K "
                         f"({x_mm:g}, {y_mm:g} mm, interpolated)")
        else:
            lines.append(f"    T from {r['field']['T_min_K']:.4f} to "
                         f"{r['field']['T_max_K']:.4f} K at the last stored step")
        for x in r["reactions"]:
            lines.append(f"    {x['source']:<16} {x['W']:+.4f} W  (positive into the solid)")
        eb = r["energy_balance"]
        lines.append(f"    energy balance: in {eb.get('heat_in', 0):.4f} W, out "
                     f"{eb.get('heat_out', 0):.4f} W, imbalance {eb.get('imbalance', 0):.3e} W")
        bad = [k for k, v in r["checks"].items() if not v]
        lines.append("    identity checks: " + ("all passed" if not bad else
                                                  "FAILED " + ", ".join(bad)))
        if r.get("evidence_problems"):
            lines.append("    evidence: " + "; ".join(r["evidence_problems"]))
        fid, jid = r["identity"]["file_run_id"], r["identity"]["job_results_run_id"]
        lines.append(f"    file run id {fid} matches job results run id" if fid and fid == jid
                     else f"    file run id {fid} DIFFERS from job results run id {jid}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m thermalfea.study.workbench_verify",
                                     description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("solve", "read"):
        p = sub.add_parser(name)
        p.add_argument("--root", type=Path, help="the Workbench's studies folder (default: its own "
                       "default folder, or THERMALFEA_STUDIES_ROOT)")
        p.add_argument("--key", help="study key shown in the editor (study-...)")
        p.add_argument("--study", type=Path, help="a study folder (instead of --root/--key)")
        p.add_argument("--json", action="store_true", help="print JSON")
        if name == "solve":
            p.add_argument("--revision", type=int, required=True)
            p.add_argument("--authorize", action="store_true",
                           help="explicitly authorize one local job for this revision")
            p.add_argument("--wait", type=float, default=600.0)
    args = parser.parse_args(argv)
    try:
        path = find_study(args.root, args.key, args.study)
        if args.cmd == "solve":
            t0 = time.perf_counter()
            out = solve(path, args.revision, authorize=args.authorize, wait_s=args.wait)
            out["elapsed_s"] = round(time.perf_counter() - t0, 2)
            if out.get("status") == "complete":
                out["readback"] = read(path)
        else:
            out = read(path)
    except ModelError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 2
    if args.json:
        sys.stdout.write(json.dumps(out, indent=1, default=str) + "\n")
    elif args.cmd == "read":
        sys.stdout.write(_fmt(out) + "\n")
    else:
        sys.stdout.write(json.dumps({k: v for k, v in out.items() if k != "readback"},
                                    indent=1, default=str) + "\n")
        if "readback" in out:
            sys.stdout.write(_fmt(out["readback"]) + "\n")
    return 0 if out.get("status", "complete") in ("complete", "already_solved",
                                                   "not_authorized", "in_progress") else 1


if __name__ == "__main__":
    sys.exit(main())
