"""Prompt suites for the Workbench Automated Investigation Runner (2C.0.3).

A prompt suite is data only: an ordered list of literal prompts with optional ordered
object references and a designated source: a built-in sample (``{"kind": "sample",
"sample_key": ...}``) or, since 2C.2A.1, the generic loaded-source selector
``{"kind": "loaded"}``. The selector names no file, path, snapshot or permission; it means
"the imported model or study the Workbench has loaded when a plan is reviewed". Suites for
the loaded source carry no references. It never carries scripts, paths,
inference settings, authority, expected answers or grading fields; unknown keys are
rejected. Built-in suites ship with the package and are immutable; saved suites live in a
small atomic local store separate from Agent Profiles, with stable IDs, revisions,
content fingerprints and explicit conflict errors.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from importlib import resources
from pathlib import Path
from typing import Any

from .record import _atomic_write_text, digest
from .workbench_analytical import ELIGIBLE_SAMPLE_KEYS
from .workbench_profiles import _check_safe_text, utc_now_iso

SUITE_SCHEMA = "thermalfea-prompt-suite/1"
SUITE_STORE_SCHEMA = "thermalfea-suite-store/1"
MAX_SUITE_PROMPTS = 200
MAX_PROMPT_CHARS = 2000  # equals the live controller's per-question limit
MAX_PROMPT_REFERENCES = 16
BUILTIN_SUITE_FILES = ("historical-v1.json", "screening-v1.json")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_SUITE_KEYS = {"schema", "suite_id", "revision", "name", "source", "prompts"}
_PROMPT_KEYS = {"id", "text", "references"}
_SOURCE_KEYS = {"kind", "sample_key"}


class SuiteValidationError(ValueError):
    """A suite document violates the prompt-suite schema."""


class SuiteConflictError(RuntimeError):
    """A save was based on a stale revision or targets an immutable built-in."""


def default_suite_store_path() -> Path:
    """Suite store beside the profile store (``%APPDATA%\\ThermalFEA`` or XDG config)."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else (Path.home() / "AppData" / "Roaming")
        return root / "ThermalFEA" / "workbench-suites.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg) if xdg else (Path.home() / ".config")
    return root / "thermalfea" / "workbench-suites.json"


def suite_content_fingerprint(suite: dict[str, Any]) -> str:
    """SHA-256 over the content that is sent or bound: schema, source and ordered prompts."""
    return digest({
        "schema": suite["schema"],
        "source": suite["source"],
        "prompts": suite["prompts"],
    })


def _check_unknown(obj: dict[str, Any], allowed: set[str], where: str) -> None:
    extra = sorted(set(obj) - allowed)
    if extra:
        raise SuiteValidationError(
            f"{where} has unsupported field(s) {', '.join(extra)}. Suites hold literal prompts "
            "and references only (no settings, scripts, paths, expected answers or grading)."
        )


def validate_suite(raw: Any, *, require_revision: bool = False) -> dict[str, Any]:
    """Validate and normalize a suite document; raise :class:`SuiteValidationError`.

    Prompt text is preserved exactly (Unicode, inner whitespace and line breaks); it must
    contain non-whitespace characters and fit the live per-question limit.
    """
    if not isinstance(raw, dict):
        raise SuiteValidationError("A suite must be a JSON object.")
    _check_unknown(raw, _SUITE_KEYS, "Suite")
    if raw.get("schema") != SUITE_SCHEMA:
        raise SuiteValidationError(f"Unsupported suite schema {raw.get('schema')!r}; "
                                   f"expected {SUITE_SCHEMA!r}.")
    suite_id = raw.get("suite_id")
    if not isinstance(suite_id, str) or not _ID_RE.match(suite_id):
        raise SuiteValidationError(
            "suite_id must be 1-64 characters: letters, digits, '-', '_' or '.'."
        )
    rev = raw.get("revision", 1)
    if isinstance(rev, bool) or not isinstance(rev, int) or rev < 1:
        if require_revision or "revision" in raw:
            raise SuiteValidationError("revision must be a positive integer.")
    try:
        name = _check_safe_text("Suite name", raw.get("name") or "", max_len=80)
    except ValueError as exc:
        raise SuiteValidationError(str(exc)) from exc

    src = raw.get("source")
    if not isinstance(src, dict):
        raise SuiteValidationError("source must be an object.")
    _check_unknown(src, _SOURCE_KEYS, "source")
    loaded = src == {"kind": "loaded"}
    if not loaded and (
        src.get("kind") != "sample" or src.get("sample_key") not in ELIGIBLE_SAMPLE_KEYS
    ):
        raise SuiteValidationError(
            "source must be a built-in sample ({'kind': 'sample', 'sample_key': 'wall' or "
            "'wall_asymmetric'}) or exactly {'kind': 'loaded'} for the imported model or "
            "study loaded in the Workbench."
        )

    prompts = raw.get("prompts")
    if not isinstance(prompts, list) or not prompts:
        raise SuiteValidationError("prompts must be a non-empty list.")
    if len(prompts) > MAX_SUITE_PROMPTS:
        raise SuiteValidationError(f"A suite may hold at most {MAX_SUITE_PROMPTS} prompts.")
    seen: set[str] = set()
    out_prompts: list[dict[str, Any]] = []
    for i, p in enumerate(prompts, start=1):
        if not isinstance(p, dict):
            raise SuiteValidationError(f"Prompt {i} must be an object.")
        _check_unknown(p, _PROMPT_KEYS, f"Prompt {i}")
        pid = p.get("id")
        if not isinstance(pid, str) or not _ID_RE.match(pid):
            raise SuiteValidationError(f"Prompt {i} has an invalid id.")
        if pid in seen:
            raise SuiteValidationError(f"Duplicate prompt id {pid!r}.")
        seen.add(pid)
        text = p.get("text")
        if not isinstance(text, str) or not text.strip():
            raise SuiteValidationError(f"Prompt {pid} has empty text.")
        if len(text) > MAX_PROMPT_CHARS:  # WB-34: validate the original text
            raise SuiteValidationError(
                f"Prompt {pid} exceeds the {MAX_PROMPT_CHARS}-character question limit."
            )
        refs = p.get("references", [])
        if not isinstance(refs, list) or any(not isinstance(r, str) or not r.strip()
                                             for r in refs):
            raise SuiteValidationError(f"Prompt {pid} references must be a list of object IDs.")
        if len(refs) > MAX_PROMPT_REFERENCES:
            raise SuiteValidationError(
                f"Prompt {pid} has more than {MAX_PROMPT_REFERENCES} references."
            )
        if len(set(refs)) != len(refs):
            raise SuiteValidationError(f"Prompt {pid} lists a reference more than once.")
        if loaded and refs:
            raise SuiteValidationError(
                f"Prompt {pid} has references, but question sets for the loaded source "
                "support none. Remove them, or write the object into the question text."
            )
        out_prompts.append({"id": pid, "text": text, "references": list(refs)})

    suite = {
        "schema": SUITE_SCHEMA,
        "suite_id": suite_id,
        "revision": rev if isinstance(rev, int) and not isinstance(rev, bool) and rev > 0 else 1,
        "name": name,
        "source": ({"kind": "loaded"} if loaded
                   else {"kind": "sample", "sample_key": src["sample_key"]}),
        "prompts": out_prompts,
    }
    return suite


def _annotate(suite: dict[str, Any], *, builtin: bool) -> dict[str, Any]:
    out = copy.deepcopy(suite)
    out["fingerprint"] = suite_content_fingerprint(suite)
    out["builtin"] = builtin
    return out


def load_builtin_suites() -> list[dict[str, Any]]:
    """Immutable suites shipped with the package, in a stable order."""
    out: list[dict[str, Any]] = []
    pkg = resources.files("thermalfea.study") / "suites"
    for fname in BUILTIN_SUITE_FILES:
        raw = json.loads((pkg / fname).read_text(encoding="utf-8"))
        out.append(_annotate(validate_suite(raw), builtin=True))
    return out


class SuiteStore:
    """Atomic local store of user suites (latest revision per suite_id) plus built-ins."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path is not None else default_suite_store_path()
        self._lock = threading.Lock()
        self._builtins = load_builtin_suites()

    @property
    def path(self) -> Path:
        return self._path

    def _read_locked(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            doc = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise SuiteValidationError(
                f"Suite store could not be read ({type(exc).__name__}); fix or remove "
                f"{self._path.name} before saving."
            ) from exc
        if not isinstance(doc, dict) or doc.get("schema") != SUITE_STORE_SCHEMA:
            raise SuiteValidationError("Suite store has an unrecognized schema header.")
        suites = doc.get("suites")
        if not isinstance(suites, list):
            raise SuiteValidationError("Suite store is missing its 'suites' list.")
        return [validate_suite(s) for s in suites]

    def _write_locked(self, suites: list[dict[str, Any]]) -> None:
        doc = {"schema": SUITE_STORE_SCHEMA, "updated_at_utc": utc_now_iso(), "suites": suites}
        _atomic_write_text(
            self._path, json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        )

    def list_suites(self) -> list[dict[str, Any]]:
        with self._lock:
            saved = self._read_locked()
        return [copy.deepcopy(b) for b in self._builtins] + [
            _annotate(s, builtin=False) for s in saved
        ]

    def get(self, suite_id: str) -> dict[str, Any] | None:
        return next((s for s in self.list_suites() if s["suite_id"] == suite_id), None)

    def save(self, raw: Any, *, expected_revision: int | None) -> dict[str, Any]:
        """Create (``expected_revision`` None) or revise a saved suite.

        Built-in IDs are immutable; a stale ``expected_revision`` raises
        :class:`SuiteConflictError` without writing.
        """
        suite = validate_suite(raw)
        if any(b["suite_id"] == suite["suite_id"] for b in self._builtins):
            raise SuiteConflictError(
                f"{suite['suite_id']!r} is a built-in suite and cannot be changed. "
                "Duplicate it to make an editable copy."
            )
        with self._lock:
            saved = self._read_locked()
            idx = next(
                (i for i, s in enumerate(saved) if s["suite_id"] == suite["suite_id"]), None
            )
            if idx is None:
                if expected_revision is not None:
                    raise SuiteConflictError(
                        f"Suite {suite['suite_id']!r} no longer exists; save it as new."
                    )
                suite["revision"] = 1
                saved.append(suite)
            else:
                current = saved[idx]["revision"]
                if expected_revision != current:
                    raise SuiteConflictError(
                        f"Suite {suite['suite_id']!r} is at revision {current}, not "
                        f"{expected_revision}. Reload it and reapply your edits."
                    )
                suite["revision"] = current + 1
                saved[idx] = suite
            self._write_locked(saved)
        return _annotate(suite, builtin=False)

    def duplicate(self, suite_id: str, *, new_suite_id: str, new_name: str) -> dict[str, Any]:
        src = self.get(suite_id)
        if src is None:
            raise SuiteValidationError(f"Suite {suite_id!r} was not found.")
        clone = {
            "schema": SUITE_SCHEMA,
            "suite_id": new_suite_id,
            "revision": 1,
            "name": new_name,
            "source": copy.deepcopy(src["source"]),
            "prompts": copy.deepcopy(src["prompts"]),
        }
        if self.get(new_suite_id) is not None:
            raise SuiteConflictError(f"A suite with id {new_suite_id!r} already exists.")
        return self.save(clone, expected_revision=None)


def export_suite_document(suite: dict[str, Any]) -> dict[str, Any]:
    """Portable JSON for a suite (no store annotations)."""
    return {
        "schema": SUITE_SCHEMA,
        "suite_id": suite["suite_id"],
        "revision": suite["revision"],
        "name": suite["name"],
        "source": copy.deepcopy(suite["source"]),
        "prompts": copy.deepcopy(suite["prompts"]),
    }
