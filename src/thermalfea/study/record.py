"""Persistent study record: one folder per study, independent of any conversation (A19, §8).

Layout of ``<name>.tfstudy/``::

    study.json          manifest (schema ``thermalfea-study/1``), written atomically
    models/<sha>.tfea   content-addressed model snapshots (model JSON, sorted keys)
    runs/<run_id>/      case.tfea, results.tfea.h5, job.json, status.json, worker.log
    reports/            generated assessments (Markdown, CSV, evidence manifest)

The manifest is the single authoritative record (§5.2): objective revisions, committed
operations (the replayable journal), every proposal and decision (including rejected and failed
attempts, kept outside the replay sequence), runs, evidence, verdicts, budgets and analyst
dispositions. No credentials or provider transcripts are stored here (A23); provider calls are
recorded as model id, token usage and timing only.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.errors import ModelError

SCHEMA = "thermalfea-study/1"
SUFFIX = ".tfstudy"
LOCK_NAME = "writer.lock"


def now() -> float:
    """Wall-clock time [s since epoch]; a single place tests can patch."""
    return time.time()


def new_id(prefix: str) -> str:
    """A short unique identifier such as ``prop-3f9a1c2b``."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def canonical(data: Any) -> str:
    """Canonical JSON text (sorted keys, no whitespace) used for hashing."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)


def digest(data: Any) -> str:
    """SHA-256 hex digest of the canonical JSON of ``data``."""
    return hashlib.sha256(canonical(data).encode("utf-8")).hexdigest()


def physical_view(model_json: dict[str, Any]) -> dict[str, Any]:
    """Model JSON with generated identities replaced by names (for replay and idempotency).

    Part UIDs are freshly generated for every instance, so two models built by the same
    operations differ only in identities. References to a part UID are replaced by
    ``"part:<name>"`` and every ``uid`` key is dropped; resolved tags and the automatic
    ``all`` selection are removed because they belong to a particular build.
    """
    parts = {p.get("uid"): p.get("name") for p in model_json.get("parts", [])}

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                k: walk(v)
                for k, v in value.items()
                if k not in ("uid", "tags", "fingerprints", "part_id")
            }
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, str) and value in parts:
            return f"part:{parts[value]}"
        return value

    view = walk(copy.deepcopy(model_json))
    sels = view.get("selections")
    if isinstance(sels, dict):
        sels.pop("all", None)
    regions = model_json.get("regions", [])
    # keep region->part ownership by name (part_id dropped above)
    for out, src in zip(view.get("regions", []), regions, strict=False):
        if src.get("part_id") in parts:
            out["part"] = parts[src["part_id"]]
    view.pop("reviews", None)
    return view


def physical_digest(model_json: dict[str, Any]) -> str:
    """Digest of :func:`physical_view`; equal for physically identical models."""
    return digest(physical_view(model_json))


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        # On Windows the replace fails while another process has the target open (e.g. a
        # job monitor reading status.json at that instant); retry briefly instead of failing.
        for attempt in range(50):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.01 * (1 + attempt % 5))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _empty_manifest(title: str) -> dict[str, Any]:
    t = now()
    return {
        "schema": SCHEMA,
        "study_id": new_id("study"),
        "title": title,
        "created": t,
        "updated": t,
        "status": "draft",
        "objective": {"current": None, "revisions": []},
        "plan": {"steps": [], "revisions": []},
        "baseline": {"model_hash": None, "source": None},
        "revisions": [],
        "journal": [],
        "history": [],
        "operations": {},
        "proposals": {},
        "decisions": {},
        "approvals": [],
        "envelopes": [],
        "variants": {},
        "runs": {},
        "evidence": {},
        "verdicts": [],
        "requirements": {"current": [], "revisions": []},
        "claims": [],
        "dispositions": [],
        "methods_used": [],
        "feedback": [],
        "budget": {},
        "provider": {"enabled": False, "name": None, "model": None, "scope": None,
                     "remote_authorized": False, "calls": []},
        "context_attachments": [],
        "replay": {"source_study": None, "deviations": []},
        "reports": [],
    }


@dataclass
class StudyRecord:
    """The on-disk study (folder) and its in-memory manifest.

    Every mutation goes through :meth:`update` which rewrites ``study.json`` atomically, so
    a crash never leaves a half-written manifest.
    """

    root: Path
    data: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ lifecycle
    @classmethod
    def create(cls, root: str | Path, title: str = "Untitled study") -> StudyRecord:
        root = Path(root)
        if root.suffix != SUFFIX:
            root = root.with_name(root.name + SUFFIX)
        if (root / "study.json").exists():
            raise ModelError(f"a study already exists at {root}")
        for sub in ("models", "runs", "reports"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        record = cls(root, _empty_manifest(title))
        record.save()
        return record

    @classmethod
    def open(cls, root: str | Path) -> StudyRecord:
        root = Path(root)
        path = root / "study.json"
        if not path.is_file():
            raise ModelError(f"no study found at {root}")
        data = json.loads(path.read_text("utf-8"))
        if data.get("schema") != SCHEMA:
            raise ModelError(
                f"unsupported study schema {data.get('schema')!r}; this version reads {SCHEMA}"
            )
        return cls(root, data)

    @property
    def path(self) -> Path:
        return self.root / "study.json"

    def save(self) -> None:
        self.data["updated"] = now()
        _atomic_write_text(self.path, json.dumps(self.data, indent=2, sort_keys=True, default=str))

    @contextmanager
    def update(self) -> Iterator[dict[str, Any]]:
        """Mutate the manifest and save it atomically on exit (nothing saved on error).

        A failed save also restores the in-memory manifest, so memory never runs ahead of
        the durable file (3A: a failed save is not a phantom success).
        """
        backup = copy.deepcopy(self.data)
        try:
            yield self.data
            self.save()
        except BaseException:
            self.data = backup
            raise

    # -------------------------------------------------------------- model store
    def put_model(self, model_json: dict[str, Any]) -> str:
        """Store a model snapshot by content; return its hash."""
        text = json.dumps(model_json, indent=1, sort_keys=True)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]
        path = self.root / "models" / f"{sha}.tfea"
        if not path.exists():
            _atomic_write_text(path, text)
        return sha

    def get_model(self, sha: str) -> dict[str, Any]:
        path = self.root / "models" / f"{sha}.tfea"
        if not path.is_file():
            raise ModelError(f"model snapshot {sha} is missing from the study")
        return json.loads(path.read_text("utf-8"))

    def has_model(self, sha: str) -> bool:
        return (self.root / "models" / f"{sha}.tfea").is_file()

    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / run_id

    # ------------------------------------------------------------------ events
    def event(self, kind: str, **fields: Any) -> dict[str, Any]:
        """Append one history event (all actions, including rejected/failed ones)."""
        entry = {"time": now(), "kind": kind, **fields}
        with self.update() as data:
            data["history"].append(entry)
        return entry

    # ------------------------------------------------------------------- locks
    def acquire_writer(self, holder: str) -> bool:
        """Claim the single-writer lock; ``False`` when another holder owns it (3A.1).

        The claim is an operating-system lock (:class:`WriterLock`), exclusive across
        processes and file handles and released by the OS if the holder dies. A second call
        with the same holder on this record keeps the existing claim.
        """
        mine = getattr(self, "_writer_lock", None)
        if mine is not None and mine.held:
            return mine.holder == holder
        lock = WriterLock.try_acquire(self.root, holder)
        if lock is None:
            return False
        self._writer_lock = lock
        return True

    def release_writer(self, holder: str) -> None:
        """Release this record's claim if ``holder`` owns it (never another instance's)."""
        mine = getattr(self, "_writer_lock", None)
        if mine is not None and mine.holder == holder:
            mine.release()
            self._writer_lock = None

    def writer(self) -> dict[str, Any] | None:
        """The current holder's information, or ``None`` when no live writer holds the lock."""
        return WriterLock.holder_info(self.root)


class WriterLock:
    """Exclusive single-writer claim on one study folder (3A.1, R2).

    An OS byte-range lock on ``writer.lock`` (``msvcrt.locking`` on Windows, ``flock``
    elsewhere) is held through an open handle for as long as the claim lasts. It is
    exclusive across processes and handles, protects first creation and takeover alike, and
    the OS releases it when the owner exits or dies, so a stale claim never needs to be
    stolen and a live one cannot be. Holder details (name, pid, time) are written at the
    start of the file for display only; they never decide ownership.
    """

    #: Byte offset of the locked region (beyond the holder details, readable by others).
    _OFFSET = 1 << 16

    def __init__(self, root: Path, holder: str, fd: int) -> None:
        self.root = Path(root)
        self.holder = holder
        self.token = uuid.uuid4().hex
        self._fd: int | None = fd

    @property
    def held(self) -> bool:
        return self._fd is not None

    @staticmethod
    def _lock_fd(fd: int) -> bool:
        os.lseek(fd, WriterLock._OFFSET, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    @staticmethod
    def _unlock_fd(fd: int) -> None:
        os.lseek(fd, WriterLock._OFFSET, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass

    @classmethod
    def try_acquire(cls, root: str | Path, holder: str) -> WriterLock | None:
        """Claim the study's writer lock without blocking; ``None`` if another holds it."""
        path = Path(root) / LOCK_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
        if not cls._lock_fd(fd):
            os.close(fd)
            return None
        lock = cls(Path(root), holder, fd)
        info = json.dumps({"holder": holder, "pid": os.getpid(), "time": now(),
                           "token": lock.token}).encode("utf-8")
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, info.ljust(4096, b" "))
        return lock

    def release(self) -> None:
        """Release this claim (idempotent; only this instance's handle is affected)."""
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, b" " * 4096)  # clear the display details; the file stays
        except OSError:
            pass
        self._unlock_fd(fd)
        os.close(fd)

    @classmethod
    def holder_info(cls, root: str | Path) -> dict[str, Any] | None:
        """Who holds the lock (display only); ``None`` when it is free."""
        path = Path(root) / LOCK_NAME
        if not path.is_file():
            return None
        try:
            fd = os.open(path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        except OSError:
            return None
        try:
            if cls._lock_fd(fd):
                cls._unlock_fd(fd)
                return None
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 4096).decode("utf-8", "replace").strip()
        finally:
            os.close(fd)
        try:
            info = json.loads(raw) if raw else {}
        except ValueError:
            info = {}
        info.pop("token", None)
        return info or {"holder": "unknown"}


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFO
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _process_created(pid: int) -> float | None:
    """Creation time [s since the epoch] of a process, or ``None`` where it is unknown.

    Tells a job's own worker from an unrelated process that later received the same pid.
    """
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFO
        if not handle:
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        ok = k32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times))
        k32.CloseHandle(handle)
        if not ok:
            return None
        ticks = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime
        return ticks / 1e7 - 11644473600.0  # 100 ns since 1601 -> s since 1970
    try:
        return os.stat(f"/proc/{pid}").st_ctime
    except OSError:
        return None
