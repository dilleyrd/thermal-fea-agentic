"""Engineering studies: records, sessions, typed operations, jobs, checks and replay.

Part of the base installation. It imports neither Qt nor any language-model client and makes
no network request. The optional :mod:`thermalfea.agent` package adds reasoning providers and
the MCP transport on top of :mod:`thermalfea.study.tools`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .jobs import JobQueue
from .record import StudyRecord
from .session import HeadlessStore, ModelStore, StudySession
from .tools import ToolContext, call


@dataclass
class Study:
    """A study opened for work: record, session, job queue and tool context."""

    record: StudyRecord
    session: StudySession
    jobs: JobQueue
    context: ToolContext

    def call(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        return call(self.context, tool, args)

    def close(self) -> None:
        self.jobs.shutdown()


def open_study(
    path: str | Path,
    *,
    create: bool = False,
    title: str = "Untitled study",
    store: ModelStore | None = None,
    actor: str = "agent",
    client: str = "headless",
    max_parallel: int = 2,
) -> Study:
    """Open (or create) a study folder with a headless store unless one is given."""
    p = Path(path)
    record = StudyRecord.create(p, title) if create else StudyRecord.open(p)
    if store is None:
        from ..model.serialize import from_json

        sha = record.data["baseline"]["model_hash"]
        revs = [r["revision"] for r in record.data["revisions"] if r.get("variant") is None]
        store = HeadlessStore(from_json(record.get_model(sha)) if sha else None,
                              revision=max(revs, default=0))
    session = StudySession(record, store, actor=actor)
    jobs = JobQueue(record, max_parallel=max_parallel)
    jobs.reconnect()
    return Study(record, session, jobs, ToolContext(session, jobs, client=client))


__all__ = ["HeadlessStore", "JobQueue", "Study", "StudyRecord", "StudySession", "ToolContext",
           "call", "open_study"]
