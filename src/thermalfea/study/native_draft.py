"""The working draft of an editor study: one native model with undo, redo and recovery (3C).

A draft starts as an exact copy of a saved revision. Typed operations
(:mod:`thermalfea.study.native_ops`) change it in whole steps, whoever asked for them. It is
stored in the study folder (``draft.json``) after every step, so unfinished work survives a
crash or restart; on reopening the owner chooses to continue it or discard it. A stored draft
is never an approval and never becomes a revision by itself.

Entries that could not be read as a value stay as text in ``unresolved`` (see
:class:`thermalfea.study.native_ops.OpContext`); they are carried beside the model, never
inside it.
"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.errors import ModelError
from ..model.identity import ensure_ids
from ..model.model import Model
from ..model.serialize import from_json, to_json
from . import native_ops as ops
from .record import _atomic_write_text, digest, now, physical_digest
from .revision_label import rev_name

log = logging.getLogger(__name__)

DRAFT_FILE = "draft.json"
SCHEMA = "thermalfea-draft/1"
#: Whole steps that can be undone (each keeps the model before it).
MAX_STEPS = 60


@dataclass
class Step:
    """One undoable change: what the model was before and after it."""

    label: str
    actor: str  # "owner" or "assistant"
    before: str  # digest in ``NativeDraft.states``
    after: str
    time: float
    operations: list[dict[str, Any]] = field(default_factory=list)
    source: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(vars(self))


class NativeDraft:
    """The editable copy of one saved revision.

    Parameters
    ----------
    model_json : dict
        The saved model (``to_json``), or a blank one at revision 0.
    revision : int
        The saved revision it copies.
    unresolved : dict
        Unresolved entries recorded with that revision.
    """

    def __init__(self, model_json: dict[str, Any], revision: int,
                 unresolved: dict[str, Any] | None = None) -> None:
        self.base_revision = revision
        self.base = self._stored(model_json, unresolved or {})
        self.states: dict[str, dict[str, Any]] = {}
        self.current = self._keep(self.base)
        self.base_key = self.current
        self.undo_steps: list[Step] = []
        self.redo_steps: list[Step] = []
        self.version = 0

    # ----------------------------------------------------------------- content
    @staticmethod
    def _stored(model_json: dict[str, Any], unresolved: dict[str, Any]) -> dict[str, Any]:
        return {"model": copy.deepcopy(model_json), "unresolved": copy.deepcopy(unresolved)}

    def _keep(self, state: dict[str, Any]) -> str:
        key = digest(state)
        self.states.setdefault(key, state)
        return key

    @property
    def model_json(self) -> dict[str, Any]:
        """The draft model as JSON (do not modify)."""
        return self.states[self.current]["model"]

    @property
    def unresolved(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self.states[self.current]["unresolved"])

    def model(self) -> Model:
        """A fresh native copy of the draft model."""
        return from_json(copy.deepcopy(self.model_json))

    @property
    def dirty(self) -> bool:
        """Whether anything differs from the saved revision (physics, names or open entries)."""
        return self.current != self.base_key

    @property
    def physics_changed(self) -> bool:
        return physical_digest(self.model_json) != physical_digest(self.base["model"])

    def labels(self) -> tuple[list[str], list[str]]:
        """Undo and redo labels, next one first."""
        return ([s.label for s in reversed(self.undo_steps)],
                [s.label for s in reversed(self.redo_steps)])

    def corrections(self) -> list[str]:
        """Labels of the owner's steps made after the newest assistant step."""
        last = max((i for i, s in enumerate(self.undo_steps) if s.actor == "assistant"),
                   default=None)
        return [] if last is None else [s.label for s in self.undo_steps[last + 1:]
                                        if s.actor == "owner"]

    # ----------------------------------------------------------------- changes
    def apply(self, operations: Any, *, label: str, actor: str = "owner",
              build: Callable[[Model], Any], asset: Callable[[str], dict[str, Any]] | None = None,
              strict: bool = False, source: dict[str, Any] | None = None,
              load_groups: dict[str, list[str]] | None = None) -> dict[str, Any]:
        """Apply a whole batch as one step; a refused batch changes nothing.

        Returns ``{"results", "notes", "changed"}``. Raises
        :class:`thermalfea.study.native_ops.OperationError`.
        """
        model = self.model()
        ctx = ops.OpContext(model, build, strict=strict, unresolved=self.unresolved, asset=asset,
                            load_groups=load_groups or {})
        results = ops.apply_operations(ctx, copy.deepcopy(operations))
        ensure_ids(model)
        changed = self.put(to_json(model), ctx.unresolved, label=label, actor=actor,
                           operations=operations, source=source)
        return {"results": results, "notes": ctx.notes, "changed": changed}

    def put(self, model_json: dict[str, Any], unresolved: dict[str, Any], *, label: str,
            actor: str = "owner", operations: Any = None,
            source: dict[str, Any] | None = None) -> bool:
        """Replace the content as one step (``False``: nothing changed, no step was made)."""
        key = self._keep(self._stored(model_json, unresolved))
        if key == self.current:
            return False
        self.undo_steps.append(Step(label=str(label)[:120] or "Edit", actor=actor,
                                    before=self.current, after=key, time=now(),
                                    operations=copy.deepcopy(operations or []),
                                    source=copy.deepcopy(source or {})))
        self.redo_steps.clear()
        self.current = key
        del self.undo_steps[:-MAX_STEPS]
        self._forget()
        self.version += 1
        return True

    def _forget(self) -> None:
        used = {self.current, self.base_key}
        for s in (*self.undo_steps, *self.redo_steps):
            used |= {s.before, s.after}
        self.states = {k: v for k, v in self.states.items() if k in used}

    def undo(self) -> Step:
        if not self.undo_steps:
            raise ModelError("there is nothing to undo in this draft")
        step = self.undo_steps.pop()
        self.redo_steps.append(step)
        self.current = step.before
        self.version += 1
        return step

    def redo(self) -> Step:
        if not self.redo_steps:
            raise ModelError("there is nothing to redo in this draft")
        step = self.redo_steps.pop()
        self.undo_steps.append(step)
        self.current = step.after
        self.version += 1
        return step

    # ----------------------------------------------------------------- storage
    def save(self, folder: Path) -> None:
        """Store the unfinished work, or remove the file when nothing is unfinished."""
        path = Path(folder) / DRAFT_FILE
        if not self.dirty and not self.undo_steps:
            path.unlink(missing_ok=True)
            return
        _atomic_write_text(path, json.dumps({
            "schema": SCHEMA, "saved_at": now(), "base_revision": self.base_revision,
            "base": self.base_key, "current": self.current, "states": self.states,
            "undo": [s.as_dict() for s in self.undo_steps],
            "redo": [s.as_dict() for s in self.redo_steps]}, sort_keys=True))

    @staticmethod
    def stored(folder: Path) -> dict[str, Any] | None:
        """Facts of a stored draft: ``saved_at``, ``base_revision``, ``steps`` or a problem."""
        path = Path(folder) / DRAFT_FILE
        if not path.is_file():
            return None
        try:
            data = _read(path)
        except (ModelError, OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("the stored draft cannot be read (%s)", type(exc).__name__)
            return {"saved_at": None, "base_revision": None, "steps": [], "readable": False}
        return {"saved_at": data["saved_at"], "base_revision": data["base_revision"],
                "steps": [s["label"] for s in data["undo"]], "readable": True}

    def recover(self, folder: Path) -> None:
        """Continue a stored draft on this saved revision.

        A draft of an older revision keeps its content but not its undo history, because its
        steps started from a model that is no longer the saved one.
        """
        data = _read(Path(folder) / DRAFT_FILE)
        if data["base"] == self.base_key and data["base_revision"] == self.base_revision:
            self.states.update(data["states"])
            self.undo_steps = [Step(**s) for s in data["undo"]]
            self.redo_steps = [Step(**s) for s in data["redo"]]
            self.current = data["current"]
            self.version += 1
            return
        state = data["states"][data["current"]]
        self.put(state["model"], state["unresolved"],
                 label=f"Continue the draft of {rev_name(data['base_revision'])}")

    @staticmethod
    def forget_stored(folder: Path) -> None:
        (Path(folder) / DRAFT_FILE).unlink(missing_ok=True)


def _read(path: Path) -> dict[str, Any]:
    try:
        return _checked(json.loads(path.read_text("utf-8")))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ModelError(f"the stored draft is damaged ({type(exc).__name__})") from exc


def _checked(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("schema") != SCHEMA:
        raise ModelError("the stored draft has an unknown format")
    for key, state in data["states"].items():
        if digest(state) != key:
            raise ModelError("the stored draft is damaged")
        from_json(copy.deepcopy(state["model"]))
    keys = {data["base"], data["current"], *(s[k] for s in (*data["undo"], *data["redo"])
                                             for k in ("before", "after"))}
    if not keys <= set(data["states"]):
        raise ModelError("the stored draft is incomplete")
    return data
