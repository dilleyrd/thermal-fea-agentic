"""Native mesh, job and result operations of an open editor study (3B).

:class:`NativeOperations` extends the study service. The browser's buttons and the scoped
assistant tools call the same methods, so there is one implementation and one authority check:

==============================  =============  =======================================
Operation                       Who            Effect
==============================  =============  =======================================
generate an inspection mesh     owner, or an   one bounded mesh in memory; nothing on
                                assistant the  disk, no approval, revision or job
                                owner allowed
prepare a run                   owner, or an   a described job; nothing is started
                                assistant the
                                owner allowed
**Run rN**, cancel              owner only     one authorized local worker
read field, probe, edge heat    owner, or an   a fresh verified readback; no write
                                assistant with
                                selected runs
==============================  =============  =======================================

The browser never sends a path, model, mesh, setting or verification claim: identities are
resolved here from the study handle. No lock is held while a worker computes, and a daemon
thread applies completion, the time limit and overdue cancellations without browser polling.
"""

from __future__ import annotations

import copy
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..core.errors import MeshError, ModelError
from . import plate_definition as pdef
from . import run_identity
from . import workbench_mesh as wmesh
from . import workbench_results as wres
from . import workbench_solve as wsolve
from .authority import AuthorityError
from .record import now

if TYPE_CHECKING:
    from .workbench_study import OpenStudy

log = logging.getLogger(__name__)

_RUN_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")
_TAGS = "of the mesh just generated"
#: Inspection operations kept per open study (memory only, oldest dropped).
MAX_MESH_LOG = 40
OWNER = {"kind": "owner"}


class StudyRouteError(Exception):
    """A refused study request (HTTP status, error code, safe message, details)."""

    def __init__(self, status: int, code: str, message: str, **details: Any) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details

    def payload(self) -> dict[str, Any]:
        return {"error_code": self.code, "error": str(self), **self.details}


class NativeOperations:
    """Mixin for :class:`thermalfea.study.workbench_study.WritableStudyService`."""

    #: time limit of one browser-authorized job [s] (tests shorten it)
    run_wall_time_s: float = wsolve.RUN_WALL_TIME_S
    cancel_grace_s: float = 10.0
    supervise_period_s: float = 0.15
    #: test seams: called while an inspection mesh is generated / just before submission
    mesh_hook: Callable[[Any], None] | None = None
    submit_hook: Callable[[str], None] | None = None

    # ------------------------------------------------------------------ shared checks
    def _unsaved_reason(self, ost: OpenStudy) -> tuple[str, str] | None:
        """Why no operation may use the saved revision now (``None``: it is clean)."""
        if ost.needs_reconcile is not None or ost.study.session.needs_reload:
            return "reconcile_required", "Reconcile the study with the saved file first."
        if ost.study.session.revision() == 0:
            return "not_saved", "Save a revision first; the study is still blank."
        if ost.preview is not None:
            return "unsaved_changes", ("A review is open. Accept and save it, or discard it, "
                                       "first.")
        if ost.draft.get("source") != "saved":
            return "unsaved_changes", "The draft has unsaved changes. Save or discard them first."
        return None

    def _no_job(self, ost: OpenStudy, what: str) -> None:
        """Refuse a change of the study while a job of it is queued or running."""
        run = next((r for r in ost.study.record.data["runs"].values()
                    if r.get("state") in ("queued", "running")), None)
        if run is not None:
            raise StudyRouteError(
                409, "job_active",
                f"{what} is not available while the job for r{run.get('revision')} is running. "
                "Wait for it to finish or cancel it. Nothing was changed; saved revisions and "
                "earlier results stay readable.", run_id=run["run_id"])

    def _clear_native(self, ost: OpenStudy, reason: str) -> None:
        """Drop the inspection mesh and prepared run (any edit, save or transfer)."""
        ost.mesh_gen += 1
        if ost.mesh is not None:
            ost.mesh_dropped = {"revision": ost.mesh["revision"], "reason": reason, "time": now()}
        ost.mesh = None
        ost.run_plan = None

    # ------------------------------------------------------------------ inspection mesh
    def _mesh_event(self, op: dict[str, Any], event: str, **facts: Any) -> None:
        op["events"].append({"time": now(), "event": event, **facts})
        op["status"] = event

    def mesh_state(self, ost: OpenStudy) -> dict[str, Any]:
        """The current inspection mesh (compact) and recent operations. Study lock held."""
        why = self._unsaved_reason(ost)
        cur = ost.mesh
        solved = cur is not None and any(
            run_identity.classify_run(ost.study.record.data, r, record=ost.study.record)
            ["solves_current"] for r in ost.study.record.data["runs"].values())
        return {
            "ready": why is None, "reason": why[1] if why else None,
            "busy": copy.deepcopy(ost.mesh_op), "dropped": copy.deepcopy(ost.mesh_dropped),
            "limit_triangles": wmesh.MAX_DRAWN_TRIANGLES,
            "current": None if cur is None else {
                **{k: cur[k] for k in ("operation_id", "revision", "model_hash", "generated",
                                       "elapsed_s", "initiator")},
                "summary": copy.deepcopy(cur["summary"]), "revision_solved": solved},
            "operations": copy.deepcopy(ost.mesh_log[-12:]),
            "lifetime": "in memory only; dropped by an edit, a save, a transfer, Close or a "
                        "restart",
        }

    def generate_mesh(self, body: dict[str, Any], *, initiator: dict[str, Any] | None = None
                      ) -> tuple[int, dict[str, Any]]:
        """Mesh the saved revision for inspection, or reuse the current mesh of that model.

        Writes nothing: no approval, journal entry, revision, job or result. Settings come
        from the saved revision; the request cannot change them.
        """
        from .. import api

        who = initiator or OWNER
        with self._held(body) as ost:
            session = ost.study.session
            op: dict[str, Any] = {
                "operation_id": f"mesh-op-{secrets.token_hex(6)}", "initiator": who,
                "revision": session.revision(), "model_hash": None, "mesh_id": None,
                "reused_from": None, "elapsed_s": None, "status": "requested", "events": []}
            self._mesh_event(op, "requested")
            ost.mesh_log.append(op)
            del ost.mesh_log[:-MAX_MESH_LOG]

            def refuse(status: int, code: str, message: str) -> None:
                self._mesh_event(op, "refused", code=code, reason=message)
                raise StudyRouteError(status, code, message, operation_id=op["operation_id"])

            why = self._unsaved_reason(ost)
            if why is not None:
                refuse(409, why[0], why[1] + " No mesh was generated.")
            model, rev, definition = self._saved(ost)
            expected = body.get("expected_revision")
            if expected is not None and expected != rev:
                refuse(409, "stale_revision", f"The study is now at r{rev}, not r{expected}. "
                       "No mesh was generated.")
            norm, _issues = pdef.validate_definition(definition) if definition else (None, [])
            if norm is None:
                refuse(409, "not_a_plate", "The saved revision is not an editable plate.")
            op["model_hash"] = ost.study.record.data["baseline"]["model_hash"]
            if ost.mesh is not None and ost.mesh["model_hash"] == op["model_hash"]:
                op.update(reused_from=ost.mesh["operation_id"], elapsed_s=0.0,
                          mesh_id=ost.mesh["summary"]["mesh_id"])
                self._mesh_event(op, "reused", source=ost.mesh["operation_id"])
                return 200, self._mesh_reply(ost, op)
            limit = wmesh.inspection_limit_problem(norm)
            if limit is not None:
                refuse(413, "mesh_too_large", limit)
            if ost.mesh_op is not None:
                refuse(409, "mesh_busy", "An inspection mesh is already being generated for this "
                       "study. Wait for it; no second mesh was started.")
            ost.mesh_op = {"operation_id": op["operation_id"], "revision": rev, "since": now(),
                           "initiator": who}
            gen, lease = ost.mesh_gen, ost.lease
            self._mesh_event(op, "started")
        t0 = time.perf_counter()
        summary = arrays = None
        failure: tuple[str, str] | None = None
        try:
            if self.mesh_hook is not None:
                self.mesh_hook(ost)
            with self._build_lock, self._gmsh():
                native = api.mesh(model, api.build(model))
            summary, arrays = wmesh.project(native, norm, tag_source=_TAGS)
        except (ModelError, MeshError) as exc:
            failure = (type(exc).__name__, str(exc))
        except Exception as exc:  # noqa: BLE001 - native failure: report it, publish nothing
            log.exception("inspection mesh failed")
            failure = (type(exc).__name__, f"the mesh generator failed ({type(exc).__name__})")
        with ost.lock:
            ost.mesh_op = None
            op["elapsed_s"] = round(time.perf_counter() - t0, 4)
            if failure is not None:
                self._mesh_event(op, "failed", reason=failure[1], error_type=failure[0])
                raise StudyRouteError(
                    422, "mesh_failed", f"The mesh could not be generated: {failure[1]}. The "
                    "saved study was not changed.", operation_id=op["operation_id"])
            if self._open.get(ost.handle) is not ost:
                raise StudyRouteError(404, "study_not_open", "The study was closed while its "
                                      "inspection mesh was generated; the mesh was discarded.")
            if ost.mesh_gen != gen or ost.lease != lease or session.revision() != rev:
                reason = "the study changed while the mesh was generated"
                self._mesh_event(op, "refused", code="mesh_superseded", reason=reason)
                raise StudyRouteError(409, "mesh_superseded", "The study was edited, saved or "
                                      "transferred while this mesh was generated; the mesh was "
                                      "discarded.", operation_id=op["operation_id"])
            op["mesh_id"] = summary["mesh_id"]
            self._mesh_event(op, "completed")
            ost.mesh_dropped = None
            ost.mesh = {"operation_id": op["operation_id"], "initiator": who, "revision": rev,
                        "model_hash": op["model_hash"], "generated": now(),
                        "elapsed_s": op["elapsed_s"], "summary": summary, "arrays": arrays,
                        "edges": copy.deepcopy((ost.reopen_check or {}).get("edges") or [])}
            return 200, self._mesh_reply(ost, op)

    def _mesh_reply(self, ost: OpenStudy, op: dict[str, Any]) -> dict[str, Any]:
        return {"operation": copy.deepcopy(op), "inspection": self.mesh_state(ost)}

    def mesh_view(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Drawing arrays of the current inspection mesh (on demand only)."""
        with self._held(body) as ost:
            cur = ost.mesh
            if cur is None or body.get("operation_id") not in (None, cur["operation_id"]):
                raise StudyRouteError(409, "mesh_not_current",
                                      "That inspection mesh is no longer available. Generate it "
                                      "again for the saved revision.")
            return 200, {
                "source": {"kind": "inspection", **{k: cur[k] for k in (
                    "operation_id", "revision", "model_hash", "generated")}},
                "mesh": copy.deepcopy(cur["summary"]), "arrays": cur["arrays"],
                "case": {"definition": self._saved(ost)[2], "edges": copy.deepcopy(cur["edges"])}}

    # ------------------------------------------------------------------ jobs
    def job_state(self, ost: OpenStudy) -> dict[str, Any]:
        """The active or newest job, and the job to report for the saved revision."""
        rec, jobs = ost.study.record, ost.study.jobs
        runs = sorted(rec.data["runs"].values(), key=lambda r: r.get("submitted") or 0.0)
        active = next((r for r in runs if r.get("state") in ("queued", "running")), None)
        past = wsolve.attempts(rec.data, ost.study.session.revision())
        show = active or (past[-1] if past else None)
        return {"active": active["run_id"] if active else None,
                "job": wsolve.job_view(rec, jobs, show) if show else None,
                "attempts": [{"run_id": r["run_id"], "state": r["state"]} for r in past]}

    def _build_plan(self, ost: OpenStudy) -> dict[str, Any]:
        """The job for the saved revision with its preflight findings (nothing is written)."""
        from .. import api
        from .workbench_study import edge_report

        model, rev, definition = self._saved(ost)
        norm, issues = pdef.validate_definition(definition) if definition else (None, [])
        if norm is None:
            raise StudyRouteError(409, "not_a_plate",
                                  "The saved revision is not an editable plate and cannot be "
                                  "solved here.")
        with self._build_lock, self._gmsh():
            built = api.build(model)
            found = [(i.code, i.message) for i in api.validate(model, built)
                     if i.severity == "error"]
            edges, edge_issues = edge_report(model, built, norm)
        found += [(i["code"], i["message"]) for i in edge_issues]
        return wsolve.plan(
            ost.study.record, revision=rev, norm=norm, definition=norm["entered"], edges=edges,
            problems=[{"code": c, "message": m, "stage": "define"} for c, m in found],
            wall_time_s=self.run_wall_time_s)

    def _settled(self, ost: OpenStudy, prior: dict[str, Any]) -> dict[str, Any]:
        """Report the job or result that already exists for the saved revision."""
        rev = ost.study.session.revision()
        text = {
            "already_solved": f"r{rev} already has verified results. No job was started.",
            "in_progress": f"The job for r{rev} is already running. No second job was started.",
            "evidence_invalid": (
                f"Run {prior['run_id']} is recorded complete for r{rev}, but its stored results "
                "failed verification. It is neither repaired nor solved again; save a new "
                "revision to solve again."),
        }[prior["status"]]
        return {"status": prior["status"], "run_id": prior["run_id"], "message": text,
                "submitted": False, **self.job_reply(ost)}

    def job_reply(self, ost: OpenStudy) -> dict[str, Any]:
        return {"jobs": self.job_state(ost), "facts": self._solution_facts(ost, self._runs(ost)),
                "timeline": self._timeline(ost.study.record.data)}

    def run_prepare(self, body: dict[str, Any], *, initiator: dict[str, Any] | None = None
                    ) -> tuple[int, dict[str, Any]]:
        """Describe the one job the owner may authorize. Starts and writes nothing."""
        with self._held(body) as ost:
            why = self._unsaved_reason(ost)
            if why is not None:
                raise StudyRouteError(409, why[0], why[1] + " No run was prepared.")
            prior = wsolve.recorded_outcome(ost.study.record, ost.study.session.revision())
            if prior is not None:
                ost.run_plan = None
                return 200, self._settled(ost, prior)
            ost.run_plan = {**self._build_plan(ost), "plan_id": f"plan-{secrets.token_hex(8)}",
                            "prepared": now(), "prepared_by": initiator or OWNER}
            return 200, {"status": "prepared", "submitted": False,
                         "run_plan": self.public_plan(ost), **self.job_reply(ost)}

    @staticmethod
    def public_plan(ost: OpenStudy) -> dict[str, Any] | None:
        return copy.deepcopy(ost.run_plan)

    def run_submit(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """**Run rN**: the owner authorizes the displayed plan; starts at most one job.

        The plan is server-issued. Repeating the same decision (double click, lost response)
        returns the job it started; any other case, revision or tab is refused.
        """
        plan_id, shown = body.get("plan_id"), body.get("plan_digest")
        if not isinstance(plan_id, str) or not isinstance(shown, str):
            raise StudyRouteError(400, "plan_required",
                                  "Prepare the run first; nothing was started.")
        with self._held(body) as ost:
            record = ost.study.record
            done = next((h for h in record.data["history"] if h.get("kind") == wsolve.RUN_EVENT
                         and h.get("plan_id") == plan_id), None)
            run = done and next((r for r in record.data["runs"].values()
                                 if r.get("operation_id") == done["operation_id"]), None)
            if run:
                if done.get("plan_digest") != shown:
                    raise StudyRouteError(409, "plan_mismatch",
                                          "That authorization belongs to a different case. No "
                                          "job was started.")
                return 200, {"status": "submitted", "submitted": False, "replayed": True,
                             "run_id": run["run_id"], **self.job_reply(ost)}
            self._writable(ost)
            why = self._unsaved_reason(ost)
            if why is not None:
                raise StudyRouteError(409, why[0], why[1] + " No job was started.")
            prior = wsolve.recorded_outcome(record, ost.study.session.revision())
            if prior is not None:
                ost.run_plan = None
                return 200, self._settled(ost, prior)
            plan = ost.run_plan
            fresh = self._build_plan(ost) if plan and plan["plan_id"] == plan_id else None
            if fresh is None or not fresh["plan_digest"] == plan["plan_digest"] == shown:
                ost.run_plan = None
                raise StudyRouteError(409, "plan_stale",
                                      "The prepared run is no longer current. Prepare it again "
                                      "and check it before running. No job was started.",
                                      **self.job_reply(ost))
            if not fresh["ready"]:
                raise StudyRouteError(409, "plan_not_ready", " ".join(
                    p["message"] for p in fresh["problems"]) + " No job was started.")
            if self.submit_hook is not None:
                self.submit_hook("before_submit")
            try:
                run = wsolve.submit_saved(
                    ost.study, revision=plan["revision"], model_hash=plan["model_hash"],
                    basis=plan["basis_physical"], channel="workbench", event=wsolve.RUN_EVENT,
                    operation_id=plan["operation_id"], label=f"Workbench run r{plan['revision']}",
                    purpose="3B run authorized in the browser",
                    wall_time_s=plan["wall_time_s"], plan_id=plan_id, plan_digest=shown,
                    prepared_by=plan["prepared_by"])
            except AuthorityError as exc:
                raise StudyRouteError(409, exc.code, f"{exc}. No job was started.") from exc
            ost.run_plan = None
            self._start_supervisor(ost)
            return 200, {"status": "submitted", "submitted": True, "replayed": False,
                         "run_id": run["run_id"], **self.job_reply(ost)}

    def run_status(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Recorded job state (no lease: a superseded tab may watch, not control)."""
        ost = self._get(body, lease=False)
        with ost.lock:
            if self._open.get(ost.handle) is not ost:
                raise StudyRouteError(404, "study_not_open", "This study is not open.")
            return 200, {**self.job_reply(ost), "run_plan": self.public_plan(ost),
                         "lease_valid": self._owns(ost, body)}

    def run_cancel(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Owner's cancellation request; the recorded state decides any race."""
        run_id = body.get("run_id")
        with self._held(body) as ost:
            run = ost.study.record.data["runs"].get(run_id) if isinstance(run_id, str) else None
            if run is None:
                raise StudyRouteError(404, "unknown_run", "This study has no such job.")
            before = run.get("state")
            run = ost.study.jobs.request_cancel(run_id)
            if before in ("queued", "running"):
                self._start_supervisor(ost)
            return 200, {"requested": before in ("queued", "running"), "run_id": run_id,
                         **self.job_reply(ost)}

    def _start_supervisor(self, ost: OpenStudy) -> None:
        """Watch this study's active jobs until they settle. Study lock held."""
        if ost.supervisor is not None and ost.supervisor.is_alive():
            return

        def watch() -> None:
            while True:
                time.sleep(self.supervise_period_s)
                with ost.lock:
                    if self._open.get(ost.handle) is not ost:
                        return
                    try:
                        if not ost.study.jobs.supervise(grace_s=self.cancel_grace_s):
                            ost.supervisor = None
                            return
                    except Exception:  # noqa: BLE001 - e.g. a transient disk error: keep watching
                        log.exception("job supervision step failed")
                        time.sleep(0.5)

        ost.supervisor = threading.Thread(target=watch, name="study-jobs", daemon=True)
        ost.supervisor.start()

    def _attach_jobs(self, ost: OpenStudy) -> None:
        """After opening: settle jobs that never started and watch those still running."""
        ost.study.jobs.settle_unstarted("the server stopped before this job started")
        if ost.study.jobs.active():
            self._start_supervisor(ost)

    # ------------------------------------------------------------------ results
    def _read(self, body: dict[str, Any], fn: Callable[[OpenStudy, str], dict[str, Any]],
              ) -> tuple[int, dict[str, Any]]:
        """One verified read of a named run, with the study's verdict for the same reading."""
        ost = self._get(body, lease=False)
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not _RUN_ID.match(run_id):
            raise StudyRouteError(400, "invalid_run", "Choose a run from this study's list.")
        for _attempt in range(3):
            withdrawn: dict[str, list[str]] = {}
            try:
                out = {"eligible": True, **fn(ost, run_id)}
            except wres.RunUnusable as exc:
                withdrawn = {run_id: exc.reasons}
                out = {"eligible": False, "run_id": run_id, "reasons": exc.reasons}
            with ost.lock:
                if self._open.get(ost.handle) is not ost:
                    raise StudyRouteError(404, "study_not_open",
                                          "This study is not open. Reopen it from the study list.")
                facts = self._solution_facts(ost, self._runs(ost, withdrawn))
            seen = next((r["solution_available"] for r in facts["runs"]
                         if r["run_id"] == run_id), False)
            if seen == out["eligible"]:
                return 200, {**out, "facts": facts}
        raise StudyRouteError(409, "results_changing", "The stored results changed while they "
                              "were being read. Read again.")

    def field(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self._read(body, lambda ost, rid: wres.field(ost.path, rid))

    def probe(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        x, y = wres.point_si(body)
        return self._read(body, lambda ost, rid: wres.probe(ost.path, rid, x, y))

    def boundary(self, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        edge = body.get("edge")
        if edge not in pdef.EDGES:
            raise StudyRouteError(400, "invalid_edge",
                                  "Choose the left, right, bottom or top edge.")
        return self._read(body, lambda ost, rid: wres.boundary(ost.path, rid, edge))

    # ------------------------------------------------------------------ scoped assistant
    def scope_grants(self, ost: OpenStudy, body: dict[str, Any]) -> dict[str, Any] | None:
        """The owner's explicit choice of assistant capabilities (``None``: proposals only)."""
        raw = body.get("grants")
        if raw is None:
            return None
        runs = raw.get("results") if isinstance(raw, dict) else None
        if (not isinstance(raw, dict) or not set(raw) <= {"mesh", "prepare", "results"}
                or not all(isinstance(raw.get(k, False), bool) for k in ("mesh", "prepare"))
                or not (runs is None or isinstance(runs, list))):
            raise StudyRouteError(400, "invalid_grants", "Choose what the assistant may do.")
        runs = runs or []
        if len(runs) > 2 or len(set(map(str, runs))) != len(runs):
            raise StudyRouteError(400, "invalid_grants", "Choose one or two different runs.")
        usable = {r["run_id"]: r for r in self._runs(ost) if r["solution_available"]}
        if any(r not in usable for r in runs):
            raise StudyRouteError(409, "run_not_usable",
                                  "A selected run has no verified results in this study.")
        if raw.get("mesh") or raw.get("prepare"):
            why = self._unsaved_reason(ost)
            if why is not None:
                raise StudyRouteError(409, why[0], why[1])
        if not (raw.get("mesh") or raw.get("prepare") or runs):
            return None
        # B1: with two runs the owner's order is part of the permission, by name
        roles = ("baseline", "comparison") if len(runs) == 2 else (None,)
        return {"mesh": bool(raw.get("mesh")), "prepare": bool(raw.get("prepare")),
                "results": [{"run_id": r, "revision": usable[r]["revision"],
                             **({"role": role} if role else {})}
                            for r, role in zip(runs, roles, strict=False)]}

    def assistant_operation(self, scope_id: str, name: str, args: dict[str, Any],
                            initiator: dict[str, Any]) -> dict[str, Any]:
        """Run one scoped operation for the assistant (never submit, cancel, save or approve).

        The server supplies study, revision and lease from the scope; ``args`` can only pick
        among the runs the owner selected and a point or edge.
        """
        with self._lock:
            ost = next((o for o in self._open.values() if o.assistant_scope is not None
                        and o.assistant_scope["scope_id"] == scope_id), None)
        scope = ost.assistant_scope if ost is not None else None
        problem = self.scope_problem({"scope_id": scope_id})
        if ost is None or scope is None or problem is not None:
            raise StudyRouteError(409, "engineering_scope_expired",
                                  "The assistant's permission for this study has expired.")
        grants = scope.get("grants") or {}
        runs = {r["run_id"] for r in grants.get("results") or []}
        body = {"study_handle": ost.handle, "lease": scope["lease"],
                "expected_revision": scope["revision"]}

        def need(ok: Any, what: str) -> None:
            if not ok:
                raise StudyRouteError(403, "not_authorized",
                                      f"The owner did not allow the assistant to {what}.")

        if name == "generate_mesh":
            need(grants.get("mesh"), "generate the inspection mesh")
            _s, out = self.generate_mesh(body, initiator=initiator)
            op, cur = out["operation"], out["inspection"]["current"]
            return {"operation_id": op["operation_id"], "outcome": op["status"],
                    "reused_from": op["reused_from"], "revision": op["revision"],
                    "model_hash": op["model_hash"], "elapsed_s": op["elapsed_s"],
                    "mesh": wmesh.compact(cur["summary"]),
                    "note": "Inspection mesh in memory. It is not a solution and is not used by "
                            "a run."}
        if name in ("prepare_solve", "read_job_status"):
            need(grants.get("prepare"), "prepare a run or read job status")
            if name == "read_job_status":
                with ost.lock:
                    js = self.job_state(ost)
                job = js["job"]
                return {"revision": scope["revision"], "job": job and {k: job[k] for k in (
                    "run_id", "revision", "phase", "stage", "elapsed_s", "reason")},
                    "attempts": js["attempts"]}
            _s, out = self.run_prepare(body, initiator=initiator)
            if out["status"] != "prepared":
                return {k: out[k] for k in ("status", "run_id", "message")}
            p = out["run_plan"]
            return {"status": "prepared", "plan_id": p["plan_id"], "revision": p["revision"],
                    "settings": p["settings"], "ready": p["ready"], "problems": p["problems"],
                    "wall_time_s": p["wall_time_s"], "started": False,
                    "note": f"The owner decides with Run r{p['revision']}. No job was started."}
        rid = args.get("run_id")
        if name == "compare_runs":
            need(runs, "read results")
            ids = [r["run_id"] for r in grants["results"]]
            with ost.lock:
                live = {r["run_id"] for r in self._runs(ost) if r["solution_available"]}
            if not set(ids) <= live:
                raise StudyRouteError(409, "run_not_usable", "A selected run's stored results "
                                      "failed verification; no value was returned.")
            out = wres.compact_compare(ost.path, ids)
            if [out[r["role"]]["run_id"] for r in grants["results"] if "role" in r] != (
                    ids if len(ids) == 2 else []):
                raise StudyRouteError(409, "comparison_order", "The comparison did not follow "
                                      "the order the owner allowed; no value was returned.")
            return out
        need(rid in runs, f"read run {rid!r}" if isinstance(rid, str) else "read that run")
        req = {**body, "run_id": rid, **{k: args.get(k) for k in ("x", "y", "edge")}}
        if name == "probe_temperature":
            _s, out = self.probe(req)
        elif name == "measure_boundary":
            _s, out = self.boundary(req)
        elif name == "show_result_view":
            view = args.get("view")
            if view not in ("temperature", "mesh"):
                raise StudyRouteError(400, "invalid_view", "Choose temperature or mesh.")
            _s, out = self._read(req, lambda o, r: {"source": wres.source_of(o.path, r)})
            out["view"] = view
        else:
            raise StudyRouteError(403, "not_authorized", "That operation does not exist.")
        if not out["eligible"]:
            raise StudyRouteError(409, "run_not_usable", "The stored results failed verification: "
                                  + "; ".join(out["reasons"]) + ". No value was returned.")
        return {k: v for k, v in out.items() if k not in ("facts", "eligible")}
