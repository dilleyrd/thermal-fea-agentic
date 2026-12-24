"""What the assistant was sent and what it answered, kept beside the study (3F).

One line of JSON per event in ``assistant-log.jsonl`` of the study folder, only ever added to.
The original reply text and the original argument text of every tool call are written before
ThermalFEA parses, checks, converts or refuses them, so a refused proposal can still be read
field by field after the study is reopened. What ThermalFEA made of the call follows in an
entry of its own.

The file is a private record of this computer. It is not part of a portable study or of any
default export. It never holds a credential: secret-like text is removed and the entry says so.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .record import now
from .workbench_trace import redact_text

log = logging.getLogger(__name__)

SCHEMA = "thermalfea-assistant-log/1"
FILE = "assistant-log.jsonl"
#: characters of one original text that are kept; a longer one says how long it was
MAX_TEXT = 400_000

#: how an argument text reached ThermalFEA
EXACT = "exact"  # the text the model wrote
RESERIALIZED = "reserialized"  # the provider sent an object; its original text is unknown
MISSING = "missing"  # the call had no arguments
FORMS = {EXACT: "The text exactly as the model wrote it.",
         RESERIALIZED: "The provider delivered parsed values, not text. This is their JSON; "
                       "spacing and number spelling of the original are unknown.",
         MISSING: "The call arrived without arguments."}


def original(text: str | None, *, form: str = EXACT, api_key: str | None = None) -> dict[str, Any]:
    """One original text with its size and fingerprint, and what was removed from it."""
    if text is None:
        return {"form": MISSING, "text": None, "bytes": None, "sha256": None,
                "redacted": False, "truncated": False}
    raw = text.encode("utf-8", errors="replace")
    safe = redact_text(text, api_key=api_key)
    return {"form": form, "text": safe[:MAX_TEXT], "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(), "redacted": safe != text,
            "truncated": len(safe) > MAX_TEXT}


# ------------------------------------------------------------------- conversions as they happen
_CONVERSIONS: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "thermalfea_conversions", default=None)


@contextmanager
def conversions() -> Iterator[list[dict[str, Any]]]:
    """Collect every entered value that ThermalFEA converts to SI inside the block."""
    rows: list[dict[str, Any]] = []
    token = _CONVERSIONS.set(rows)
    try:
        yield rows
    finally:
        _CONVERSIONS.reset(token)


def note_conversion(where: str, value: float, unit: str, quantity: str, si: float) -> None:
    """Called where a value is converted, so that the record holds what was really done."""
    rows = _CONVERSIONS.get()
    row = {"what": where, "given": {"value": value, "unit": unit}, "si": si, "quantity": quantity}
    if rows is not None and len(rows) < 400 and row not in rows:
        rows.append(row)


# ------------------------------------------------------------------------------------- the file
class AssistantLog:
    """The log of one study. Its own lock only: writing never waits for the study."""

    def __init__(self, folder: Path) -> None:
        self.path = Path(folder) / FILE
        self._lock = threading.Lock()
        self._repaired = False

    def append(self, entry: dict[str, Any]) -> bool:
        """Add one entry; ``False`` when it could not be written (reported, never raised)."""
        try:
            line = json.dumps({"schema": SCHEMA, "time": now(), **entry}, ensure_ascii=False,
                              allow_nan=False, default=str)
            with self._lock:
                with open(self.path, "ab+") as f:
                    if not self._repaired and f.seek(0, os.SEEK_END):
                        f.seek(-1, os.SEEK_END)
                        if f.read(1) != b"\n":  # an earlier write was cut off
                            f.write(b"\n")
                    self._repaired = True
                    f.write(line.encode("utf-8") + b"\n")
            return True
        except (OSError, ValueError) as exc:
            log.warning("the assistant log could not be written (%s)", type(exc).__name__)
            return False


def read(folder: Path) -> tuple[list[dict[str, Any]], int]:
    """``(entries in written order, unreadable lines)``; a study without a log has none.

    Each entry gets ``n``, its line number, which other records use to refer to it.
    """
    try:
        raw = (Path(folder) / FILE).read_bytes()
    except OSError:
        return [], 0
    out, bad = [], 0
    for n, line in enumerate(raw.split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if isinstance(item, dict) and str(item.get("schema", "")).startswith(
                "thermalfea-assistant-log/"):
            out.append({"n": n, **item})
        else:
            bad += 1
    return out, bad
