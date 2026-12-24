"""Study session: one authoritative model, revision-checked commits and an operation ledger.

The authoritative model lives in a :class:`ModelStore`. A desktop document
(``gui.study_tools.DocumentStore``) and a headless in-memory store implement the same
protocol, so every engineering operation is written once (§3).

Rules enforced here (A06, A11, A19, A32):

* every mutation is a *proposal* built on a snapshot at revision *r* with a content digest;
* applying commits only if the store is still at *r* **and** the authority policy is met
  (auto-allowed class, an analyst approval bound to this digest and revision, or an envelope);
  a conflict commits nothing and marks the proposal stale;
* every mutating call carries an operation id: repeating it with identical content returns the
  recorded outcome, repeating it with different content is refused (``operation_key_reuse``);
* manual edits made outside the session are journaled, invalidate open proposals and make
  dependent evidence historical without deleting it.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..core.errors import ModelError
from ..model.compare import model_changes
from ..model.identity import ensure_ids
from ..model.invalidation import classify_impact
from ..model.model import Model
from ..model.serialize import from_json, to_json
from ..model.validate import validate_model
from . import authority
from .authority import AuthorityError
from .record import StudyRecord, digest, new_id, now, physical_digest
from .revision_label import rev_name

log = logging.getLogger(__name__)

AUTO_CLASSES = ("inspect", "draft", "mechanical")


class ConflictError(ModelError):
    """The target revision changed; nothing was committed."""

    def __init__(self, message: str, *, expected: int, actual: int) -> None:
        super().__init__(message)
        self.code = "stale_revision"
        self.expected = expected
        self.actual = actual


class ModelStore(Protocol):
    """Where the authoritative model lives (desktop document or headless memory)."""

    def read(self) -> tuple[dict[str, Any], int]:
        """Model JSON (a private copy) and the current revision."""

    def commit(self, expected_revision: int, model_json: dict[str, Any], description: str) -> int:
        """Replace the model if still at ``expected_revision``; return the new revision."""


class HeadlessStore:
    """In-memory store with linear undo, used by headless clients and tests."""

    def __init__(self, model: Model | dict[str, Any] | None = None, *, revision: int = 0) -> None:
        data = to_json(model) if isinstance(model, Model) else (model or to_json(Model()))
        self._json = json.loads(json.dumps(data))
        self._revision = int(revision)
        self._undo: list[dict[str, Any]] = []
        self._lock = threading.RLock()
        self.listeners: list[Callable[[dict[str, Any], dict[str, Any], str, str], None]] = []

    def read(self) -> tuple[dict[str, Any], int]:
        with self._lock:
            return copy.deepcopy(self._json), self._revision

    def commit(self, expected_revision: int, model_json: dict[str, Any], description: str) -> int:
        with self._lock:
            if expected_revision != self._revision:
                raise ConflictError(
                    f"stale revision: expected {rev_name(expected_revision)}, model is at "
                    f"{rev_name(self._revision)}",
                    expected=expected_revision, actual=self._revision,
                )
            before = self._json
            self._undo.append(before)
            self._json = copy.deepcopy(model_json)
            self._revision += 1
            return self._revision

    def rollback(self, expected_revision: int, committed_revision: int) -> bool:
        """Undo the commit that produced ``committed_revision`` (a failed durable save).

        Returns ``False`` when the store has moved on, in which case the caller must reload
        the durable revision instead.
        """
        with self._lock:
            if self._revision != committed_revision or not self._undo:
                return False
            self._json = self._undo.pop()
            self._revision = int(expected_revision)
            return True

    def manual_edit(self, mutate: Callable[[Model], None], description: str) -> int:
        """An analyst edit made outside the session (headless stand-in for the GUI)."""
        with self._lock:
            before = copy.deepcopy(self._json)
            model = from_json(copy.deepcopy(before))
            mutate(model)
            ensure_ids(model)
            after = to_json(model)
            self._undo.append(before)
            self._json = after
            self._revision += 1
        for listener in list(self.listeners):
            listener(before, after, description, "manual")
        return self._revision

    def undo(self) -> int:
        with self._lock:
            if not self._undo:
                raise ModelError("nothing to undo")
            before = self._json
            self._json = self._undo.pop()
            self._revision += 1
            after = self._json
        for listener in list(self.listeners):
            listener(before, after, "Undo", "undo")
        return self._revision


@dataclass
class Outcome:
    """Structured result of a mutating operation (stored in the ledger)."""

    status: str
    data: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, **self.data}


class StudySession:
    """Operations on one study and its authoritative model.

    Parameters
    ----------
    record : StudyRecord
    store : ModelStore
    actor : str
        Who issues operations through this session (``agent``, ``analyst``, ``replay``).
    """

    def __init__(self, record: StudyRecord, store: ModelStore, *, actor: str = "agent") -> None:
        self.record = record
        self.store = store
        self.actor = actor
        self._lock = threading.RLock()
        self._built_key: str | None = None
        self._built: Any = None
        #: Set when a failed save could not be undone in the store (reload before editing).
        self.needs_reload = False
        self.on_change: list[Callable[[str], None]] = []
        if hasattr(store, "listeners"):
            store.listeners.append(self._external_change)
        if record.data["baseline"]["model_hash"] is None:
            data, _rev = store.read()
            sha = record.put_model(data)
            with record.update() as d:
                d["baseline"]["model_hash"] = sha
                d["baseline"]["physical"] = physical_digest(data)

    # ------------------------------------------------------------------ reads
    def snapshot(self, variant: str | None = None) -> tuple[Model, int]:
        """A private copy of the baseline model (or of a variant) and its revision."""
        if variant is None:
            data, rev = self.store.read()
            return from_json(data), rev
        var = self.variant(variant)
        return from_json(self.record.get_model(var["model_hash"])), int(var["revision"])

    def revision(self) -> int:
        return self.store.read()[1]

    def current_digest(self, variant: str | None = None) -> str:
        if variant is None:
            return physical_digest(self.store.read()[0])
        return self.variant(variant)["physical"]

    def variant(self, name: str) -> dict[str, Any]:
        var = self.record.data["variants"].get(name)
        if var is None:
            names = ", ".join(sorted(self.record.data["variants"])) or "none"
            raise ModelError(f"unknown variant {name!r}; variants: {names}")
        return var

    def built(self, model: Model) -> Any:
        """Build ``model`` (cached on its geometry and parameters) for inspection."""
        from .. import api

        data = to_json(model)
        key = digest({k: data.get(k) for k in ("geometry", "parameters", "bindings",
                                                "configurations", "analysis")})
        with self._lock:
            if key != self._built_key:
                self._built = api.build(model)
                self._built_key = key
            else:
                # selections may have changed: resolve them against the cached build
                api.resolve_case(model, self._built, apply=True) if (
                    model.attributes or any(s.recipe for s in model.selections.values())
                ) else None
            return self._built

    # ----------------------------------------------------------------- ledger
    def ledger(
        self,
        operation_id: str | None,
        tool: str,
        args: dict[str, Any],
        run: Callable[[], dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute a mutating operation at most once per operation id (A06)."""
        if not operation_id or not isinstance(operation_id, str):
            raise AuthorityError(
                "operation_id_required",
                "every mutating operation needs a unique operation_id (client-generated)",
            )
        payload = digest({"tool": tool, "args": {k: v for k, v in args.items()
                                                  if k != "operation_id"}})
        with self._lock:
            prior = self.record.data["operations"].get(operation_id)
            if prior is not None:
                if prior["payload"] != payload:
                    raise AuthorityError(
                        "operation_key_reuse",
                        f"operation id {operation_id!r} was already used for a different "
                        f"request ({prior['tool']}); use a new operation id",
                    )
                if prior.get("outcome") is not None:
                    return {**prior["outcome"], "replayed_from_ledger": True}
                raise AuthorityError(
                    "operation_in_progress",
                    f"operation {operation_id!r} has no recorded outcome; reconcile its status",
                )
            with self.record.update() as data:
                data["operations"][operation_id] = {
                    "tool": tool, "payload": payload, "time": now(), "actor": self.actor,
                    "outcome": None, "pid": os.getpid(), "marks": _marks(data),
                }
            try:
                outcome = run()
            except AuthorityError as exc:
                outcome = {"status": "refused", "code": exc.code, "message": str(exc),
                           "committed": False, **_jsonable(exc.details)}
            except ModelError as exc:
                outcome = {"status": "error", "code": getattr(exc, "code", "model_error"),
                           "message": str(exc), "committed": False}
            with self.record.update() as data:
                if outcome.get("committed") is False and outcome.get("status") in (
                        "refused", "error", "conflict", "blocked", "needs_decision"):
                    # nothing happened: a retry with the same key may succeed later (A06)
                    data["operations"].pop(operation_id, None)
                    data["history"].append({"time": now(), "kind": "operation_not_committed",
                                            "operation_id": operation_id, "tool": tool,
                                            "status": outcome.get("status")})
                else:
                    data["operations"][operation_id]["outcome"] = outcome
            return outcome

    def reconcile_interrupted(self) -> list[dict[str, Any]]:
        """Settle operations a crashed or killed process left without an outcome.

        Called by the process that now holds the writer lock. An operation that left any
        effect in the study (journal entry, proposal, decision, run, report, variant or
        envelope) is closed as committed, so a client retrying the same operation id gets
        the replay instead of a second effect; one that left none is cleared so the same id
        can be retried safely. Every settlement is written to the history.
        """
        from .record import _pid_alive

        settled: list[dict[str, Any]] = []
        with self._lock, self.record.update() as data:
            for op_id, op in list(data["operations"].items()):
                if op.get("outcome") is not None:
                    continue
                pid = int(op.get("pid") or -1)
                if pid == os.getpid() or _pid_alive(pid):
                    continue  # still being executed by a live process
                before, after = op.get("marks") or {}, _marks(data)
                grew = sorted(k for k in after if after[k] > int(before.get(k, after[k])))
                own_runs = [r["run_id"] for r in data["runs"].values()
                            if r.get("operation_id") == op_id]
                if grew or own_runs or not before:
                    op["outcome"] = {
                        "status": "interrupted_after_commit", "committed": True,
                        "effects": grew, "runs": own_runs,
                        "message": "this operation was interrupted after it changed the "
                                   "study; inspect the study state instead of repeating it"}
                    action = "closed_as_committed"
                else:
                    data["operations"].pop(op_id)
                    action = "cleared_no_effect"
                entry = {"operation_id": op_id, "tool": op["tool"], "action": action,
                         "effects": grew, "runs": own_runs}
                data["history"].append({"time": now(), "kind": "operation_reconciled",
                                        **entry})
                settled.append(entry)
        return settled

    # -------------------------------------------------------------- proposals
    def propose(
        self,
        *,
        tool: str,
        args: dict[str, Any],
        title: str,
        mutate: Callable[[Model], None],
        cls: str,
        reason: str,
        targets: list[dict[str, Any]] | None = None,
        assumptions: list[dict[str, Any]] | None = None,
        decisions: list[dict[str, Any]] | None = None,
        variant: str | None = None,
        scope: str = "model",
        resolved_base: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Preview ``mutate`` on a snapshot and record a proposal (nothing is committed).

        ``resolved_base`` is the same snapshot after a build, with the members of its selection
        rules. With it the recorded changes can name rules whose members changed.
        """
        if cls not in authority.CLASSES:
            raise ModelError(f"unknown authority class {cls!r}")
        model, rev = self.snapshot(variant)
        before = to_json(model)
        working = from_json(copy.deepcopy(before))
        mutate(working)
        ensure_ids(working)
        after = to_json(working)
        if self.record.data["status"] != "draft" and cls == "draft" and variant is None:
            cls, reason = "consequential", reason + "; the model is no longer a draft"
        impact = classify_impact(before, after)
        known = before
        if resolved_base is not None and physical_digest(resolved_base) == physical_digest(before):
            known = resolved_base
        changes = model_changes(known, after, working.display_units)
        issues = [
            {"severity": i.severity, "code": i.code, "kind": i.kind, "name": i.name,
             "message": i.message}
            for i in validate_model(working)
        ]
        after_hash = self.record.put_model(after)
        base_physical = physical_digest(before)
        prop = {
            "id": new_id("prop"),
            "tool": tool,
            "args": _jsonable(args),
            "title": title,
            "variant": variant,
            "scope": scope,
            "base_revision": rev,
            "base_physical": base_physical,
            "after_hash": after_hash,
            "after_physical": physical_digest(after),
            "changed": before != after,
            "changes": changes,
            "impact": {
                "stage": impact.stage, "earliest_work": impact.earliest_work,
                "rebuild_geometry": impact.rebuild_geometry, "remesh": impact.remesh,
                "reasons": list(impact.reasons),
            },
            "issues": issues,
            "targets": targets or [],
            "assumptions": assumptions or [],
            "decisions": decisions or [],
            "authority": {"class": cls, "reason": reason},
            "invalidates": self._dependent_evidence(variant),
            "status": "proposed",
            "created": now(),
            "created_by": self.actor,
        }
        prop["digest"] = digest({k: prop[k] for k in (
            "tool", "args", "variant", "base_revision", "base_physical", "after_physical")})
        with self.record.update() as data:
            # a single in-flight proposal per tool+target may be superseded (§5)
            for other in data["proposals"].values():
                if (other["status"] == "proposed" and other["tool"] == tool
                        and other["variant"] == variant
                        and other["args"].get("target") == prop["args"].get("target")
                        and other["args"].get("name") == prop["args"].get("name")):
                    other["status"] = "superseded"
                    other["superseded_by"] = prop["id"]
            data["proposals"][prop["id"]] = prop
            data["history"].append({"time": now(), "kind": "proposal", "id": prop["id"],
                                    "title": title, "actor": self.actor})
        return prop

    def _dependent_evidence(self, variant: str | None) -> list[dict[str, Any]]:
        current = self.current_digest(variant)
        out = []
        for run_id, run in self.record.data["runs"].items():
            if run.get("variant") == variant and run.get("basis_physical") == current:
                out.append({"run_id": run_id, "label": run.get("label", run_id)})
        return out

    def requirement(self, proposal: dict[str, Any]) -> dict[str, Any]:
        """What applying ``proposal`` needs now (for display and for :meth:`apply`)."""
        cls = proposal["authority"]["class"]
        if cls in AUTO_CLASSES:
            return {"allowed": True, "via": "policy", "class": cls}
        appr = authority.matching_approval(self.record, proposal)
        if appr is not None:
            return {"allowed": True, "via": "approval", "approval_id": appr["id"], "class": cls}
        if cls == "envelope":
            values = proposal["args"].get("envelope_values") or {}
            env = authority.envelope_covers(self.record, values) if values else None
            if env is not None:
                return {"allowed": True, "via": "envelope", "envelope_id": env["id"],
                        "class": cls}
        if cls == "acceptance":
            return {"allowed": False, "class": cls,
                    "needs": "engineering acceptance is reserved for the analyst"}
        return {"allowed": False, "class": cls, "needs": proposal["authority"]["reason"]}

    def apply(self, proposal_id: str, *, expected_revision: int | None = None) -> dict[str, Any]:
        """Commit an open proposal if the revision and authority checks pass."""
        with self._lock:
            prop = self.record.data["proposals"].get(proposal_id)
            if prop is None:
                raise ModelError(f"unknown proposal {proposal_id!r}")
            if prop["status"] != "proposed":
                raise AuthorityError("proposal_not_open",
                                     f"proposal {proposal_id} is {prop['status']}",
                                     proposal_status=prop["status"])
            if expected_revision is not None and expected_revision != prop["base_revision"]:
                raise ConflictError(
                    f"expected {rev_name(expected_revision)} does not match the proposal base "
                    f"{rev_name(prop['base_revision'])}",
                    expected=expected_revision, actual=prop["base_revision"],
                )
            variant = prop["variant"]
            current_rev = (self.revision() if variant is None
                           else int(self.variant(variant)["revision"]))
            if current_rev != prop["base_revision"] or (
                self.current_digest(variant) != prop["base_physical"]
            ):
                self._mark(prop, "stale", reason=f"model changed (now {rev_name(current_rev)})")
                raise ConflictError(
                    f"proposal {proposal_id} was made at {rev_name(prop['base_revision'])}; the "
                    "model "
                    f"is now at {rev_name(current_rev)}. Refresh the proposal before applying it.",
                    expected=prop["base_revision"], actual=current_rev,
                )
            need = self.requirement(prop)
            if not need["allowed"]:
                raise AuthorityError(
                    "decision_required",
                    f"{prop['title']}: {need['needs']}. The analyst must approve this "
                    "proposal in ThermalFEA; an agent cannot approve it.",
                    proposal_id=proposal_id, authority_class=need["class"],
                )
            after = self.record.get_model(prop["after_hash"])
            if variant is None:
                new_rev = self.store.commit(prop["base_revision"], after, prop["title"])
            else:
                new_rev = prop["base_revision"] + 1  # moved with its journal entry below
            entry = {
                "seq": len(self.record.data["journal"]) + 1,
                "kind": "operation",
                "tool": prop["tool"],
                "args": prop["args"],
                "proposal_id": proposal_id,
                "variant": variant,
                "actor": prop["created_by"],
                "authorized_by": need,
                "before_revision": prop["base_revision"],
                "after_revision": new_rev,
                "before_physical": prop["base_physical"],
                "after_physical": prop["after_physical"],
                "model_hash": prop["after_hash"],
                "time": now(),
            }
            try:
                self._record_applied(proposal_id, prop, need, entry, new_rev, variant)
            except BaseException:
                # The manifest is authoritative: undo the in-memory commit so memory and disk
                # agree on the prior revision (3A). A store that cannot roll back is flagged
                # so the owner reloads the durable revision before any further edit.
                if variant is None and not self._rollback_store(prop["base_revision"], new_rev):
                    self.needs_reload = True
                raise
            self._notify("applied")
            return {"status": "applied", "committed": True, "proposal_id": proposal_id,
                    "revision": new_rev, "variant": variant, "changes": prop["changes"],
                    "undo": {"revision": prop["base_revision"]}}

    def _rollback_store(self, expected_revision: int, committed_revision: int) -> bool:
        rollback = getattr(self.store, "rollback", None)
        if not callable(rollback):
            log.error("model store cannot roll back a failed save; reload the study")
            return False
        return bool(rollback(expected_revision, committed_revision))

    def _record_applied(self, proposal_id: str, prop: dict[str, Any], need: dict[str, Any],
                        entry: dict[str, Any], new_rev: int, variant: str | None) -> None:
        """Persist an applied proposal: journal, revision, approval use and baseline."""
        with self.record.update() as data:
            p = data["proposals"][proposal_id]
            p["status"] = "applied"
            p["applied_revision"] = new_rev
            if need.get("via") == "approval":
                for appr in data["approvals"]:
                    if appr["id"] == need["approval_id"]:
                        appr["used"] = True
            data["journal"].append(entry)
            data["revisions"].append({"revision": new_rev, "variant": variant,
                                      "model_hash": prop["after_hash"],
                                      "source": "operation", "proposal_id": proposal_id,
                                      "time": now()})
            data["history"].append({"time": now(), "kind": "applied", "id": proposal_id,
                                    "revision": new_rev})
            if variant is None:
                data["baseline"]["model_hash"] = prop["after_hash"]
                data["baseline"]["physical"] = prop["after_physical"]
            else:
                data["variants"][variant].update(
                    model_hash=prop["after_hash"], revision=new_rev,
                    physical=prop["after_physical"])
            for other in data["proposals"].values():
                if (other["status"] == "proposed" and other["variant"] == variant
                        and other["id"] != proposal_id):
                    other["status"] = "stale"
                    other["stale_reason"] = f"model changed by {proposal_id}"

    def reject(self, proposal_id: str, *, channel: str, reason: str = "") -> dict[str, Any]:
        """Decline a proposal (analyst action); it stays in history."""
        if channel not in authority.ANALYST_CHANNELS and channel != "agent_withdraw":
            raise AuthorityError("approval_channel_invalid", "only the analyst can decline")
        prop = self.record.data["proposals"].get(proposal_id)
        if prop is None:
            raise ModelError(f"unknown proposal {proposal_id!r}")
        if prop["status"] != "proposed":
            raise AuthorityError("proposal_not_open", f"proposal {proposal_id} is {prop['status']}")
        self._mark(prop, "rejected", reason=reason, channel=channel)
        self._notify("rejected")
        return {"status": "rejected", "proposal_id": proposal_id, "committed": False}

    def _mark(self, prop: dict[str, Any], status: str, **extra: Any) -> None:
        with self.record.update() as data:
            p = data["proposals"][prop["id"]]
            p["status"] = status
            p.update({f"{status}_{k}": v for k, v in extra.items()})
            data["history"].append({"time": now(), "kind": status, "id": prop["id"], **extra})

    # --------------------------------------------------------------- variants
    def create_variant(self, name: str, *, source: str | None = None,
                       description: str = "", content: dict[str, Any] | None = None
                       ) -> dict[str, Any]:
        """Copy the baseline (or another variant) into an isolated named variant.

        ``content`` (3C) keeps this model JSON instead, for example an owner's unsaved draft of
        the same baseline; its origin stays recorded.
        """
        if not name or not isinstance(name, str):
            raise ModelError("variant name must be a non-empty string")
        if name in self.record.data["variants"]:
            raise ModelError(f"variant {name!r} already exists")
        model, rev = self.snapshot(source)
        data = to_json(model) if content is None else copy.deepcopy(content)
        sha = self.record.put_model(data)
        var = {
            "name": name, "model_hash": sha, "revision": 0, "physical": physical_digest(data),
            "source": source or "baseline", "source_revision": rev,
            "source_physical": self.current_digest(source), "description": description,
            "created": now(), "created_by": self.actor,
        }
        with self.record.update() as d:
            d["variants"][name] = var
            d["journal"].append({"seq": len(d["journal"]) + 1, "kind": "variant",
                                 "name": name, "source": source, "actor": self.actor,
                                 "source_physical": var["source_physical"], "time": now()})
        self._notify("variant")
        return var

    # ---------------------------------------------------------- manual edits
    def _external_change(self, before: dict[str, Any], after: dict[str, Any],
                         description: str, kind: str) -> None:
        self.record_manual_edit(before, after, description, kind=kind)

    def record_manual_edit(self, before: dict[str, Any], after: dict[str, Any],
                           description: str, *, kind: str = "manual") -> None:
        """Journal an edit made outside the session and invalidate open proposals (A32)."""
        if physical_digest(before) == physical_digest(after):
            return
        sha = self.record.put_model(after)
        rev = self.revision()
        changes = model_changes(before, after)
        with self.record.update() as data:
            data["journal"].append({
                "seq": len(data["journal"]) + 1, "kind": kind, "description": description,
                "actor": "analyst", "before_physical": physical_digest(before),
                "after_physical": physical_digest(after), "model_hash": sha,
                "after_revision": rev, "changes": changes, "time": now(),
            })
            data["revisions"].append({"revision": rev, "variant": None, "model_hash": sha,
                                      "source": kind, "time": now()})
            data["baseline"]["model_hash"] = sha
            data["baseline"]["physical"] = physical_digest(after)
            for prop in data["proposals"].values():
                if prop["status"] == "proposed" and prop["variant"] is None:
                    prop["status"] = "stale"
                    prop["stale_reason"] = f"{kind} edit: {description}"
        self._notify(kind)

    def _notify(self, what: str) -> None:
        for callback in list(self.on_change):
            try:
                callback(what)
            except Exception:  # a listener must never break an operation
                log.exception("study change listener failed")

    # ------------------------------------------------------------------ status
    def confirm_model(self, *, channel: str) -> None:
        """Analyst confirms the draft model: later changes need decisions (§6)."""
        if channel not in authority.ANALYST_CHANNELS:
            raise AuthorityError("approval_channel_invalid", "only the analyst confirms a model")
        with self.record.update() as data:
            data["status"] = "confirmed"
            data["history"].append({"time": now(), "kind": "model_confirmed",
                                    "channel": channel, "revision": self.revision()})
        self._notify("confirmed")


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


_MARKED = ("journal", "proposals", "decisions", "runs", "reports", "variants", "envelopes")


def _marks(data: dict[str, Any]) -> dict[str, int]:
    """Sizes of the study's append-only collections (effects detection on recovery)."""
    return {k: len(data.get(k) or ()) for k in _MARKED}
