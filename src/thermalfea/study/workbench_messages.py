"""Messages of one open study: native log records of its requests and of its runs (3C, C02.4).

The desktop shows the package log in a message pane. Here a bounded in-memory handler keeps the
records that a study's own requests cause, and each run's stored ``worker.log`` is read back. The
study service's own diagnostics stay in the server log, and folder names are removed from texts.
"""

from __future__ import annotations

import logging
import re
import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..core.log import ROOT_LOGGER_NAME

MAX_RECORDS = 500
_LEVELS = {"DEBUG": "info", "INFO": "info", "WARNING": "warning", "ERROR": "error",
           "CRITICAL": "error"}
_LINE = re.compile(r"^\S+ \S+ (DEBUG|INFO|WARNING|ERROR|CRITICAL) (thermalfea[\w.]*): (.*)$")
_FOLDER = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|(?<![\w/:])/)(?:[^\s'\"<>|:]+[\\/])+")
_HIDDEN = f"{ROOT_LOGGER_NAME}.study"


def clean(text: str) -> str:
    """The message without the folders of any absolute path."""
    return _FOLDER.sub("", text)[:600]


class MessageLog(logging.Handler):
    """Keeps the latest package log records per study (thread-bound attribution)."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self._context = threading.local()
        self._records: deque[tuple[str, dict[str, Any]]] = deque(maxlen=MAX_RECORDS * 4)
        self._seq = 0

    @contextmanager
    def of(self, study: str | None) -> Iterator[None]:
        """Attribute records logged on this thread to ``study``."""
        before = getattr(self._context, "study", None)
        self._context.study = study
        try:
            yield
        finally:
            self._context.study = before

    def emit(self, record: logging.LogRecord) -> None:
        study = getattr(self._context, "study", None)
        if study is None or record.name.startswith(_HIDDEN):
            return
        try:
            text = clean(record.getMessage())
        except Exception:  # noqa: BLE001 - a message that cannot be formatted is not shown
            return
        self._seq += 1
        self._records.append((study, {
            "seq": self._seq, "level": _LEVELS.get(record.levelname, "info"),
            "source": record.name, "text": text}))

    def records(self, study: str, after: int = 0) -> list[dict[str, Any]]:
        """This study's records newer than ``after``, oldest first."""
        with self.lock:  # type: ignore[union-attr] - created by logging.Handler
            return [dict(r) for s, r in self._records if s == study and r["seq"] > after][
                -MAX_RECORDS:]


def run_messages(folder: Path, revision: int | None) -> list[dict[str, Any]]:
    """The native records of one run's worker log (empty when there is none)."""
    try:
        lines = (folder / "worker.log").read_text("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-5000:]:
        hit = _LINE.match(line)
        if hit and not hit.group(2).startswith(_HIDDEN):
            out.append({"level": _LEVELS[hit.group(1)], "source": hit.group(2),
                        "text": clean(hit.group(3)), "run_id": folder.name,
                        "revision": revision})
    return out[-MAX_RECORDS:]


_shared: MessageLog | None = None


def message_log() -> MessageLog:
    """The one handler of this process, attached (again when it was removed) to the package."""
    global _shared
    if _shared is None:
        _shared = MessageLog()
    logger = logging.getLogger(ROOT_LOGGER_NAME)
    if _shared not in logger.handlers:
        logger.addHandler(_shared)
        if logger.level == logging.NOTSET or logger.level > logging.INFO:
            logger.setLevel(logging.INFO)
    return _shared
