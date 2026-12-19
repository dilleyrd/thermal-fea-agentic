"""Versioned local Agent Profile store and validation for Workbench 2C.0 (AD-04, AD-14, AD-16).

Stores named, non-secret OpenRouter inference configurations atomically in the user's
application configuration directory (never inside a study, source file, repository, or
web asset). Selecting, saving, editing, or deleting a profile never changes the active
model or historical execution snapshots until the user explicitly applies a transition.
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import math
import os
import re
import threading
from pathlib import Path
from typing import Any

from .openrouter_adapter import (
    MAX_MAX_OUTPUT_TOKENS,
    MIN_MAX_OUTPUT_TOKENS,
    VALID_REASONING_EFFORTS,
    classify_model_identity,
    validate_concrete_model_id,
)
from .record import _atomic_write_text, digest, new_id

PROFILE_SCHEMA = "thermalfea-agent-profile/1"
STORE_SCHEMA = "thermalfea-profile-store/1"

DEFAULT_PROFILE_MAX_OUTPUT_TOKENS = 8192
DEFAULT_PROFILE_MAX_PROVIDER_CALLS = 20
MAX_PROFILE_PROVIDER_CALLS = 50
DEFAULT_PROFILE_MAX_TOOL_CALLS = 50
MAX_PROFILE_TOOL_CALLS = 200
DEFAULT_PROFILE_REPEATED_FAILURE_GUARD = 3
MAX_PROFILE_REPEATED_FAILURE_GUARD = 20
DEFAULT_PROFILE_RECENT_EXCHANGES = 6
MAX_PROFILE_RECENT_EXCHANGES = 50
MIN_CONTEXT_CAPACITY_TOKENS = 1024
MAX_CONTEXT_CAPACITY_TOKENS = 2_000_000

VALID_HISTORY_MODES: tuple[str, ...] = ("full", "recent", "current_only")
VALID_GATEWAYS: tuple[str, ...] = ("openrouter",)

_ALLOWED_SETTINGS_KEYS: frozenset[str] = frozenset({
    "gateway",
    "model",
    "reasoning_effort",
    "max_output_tokens",
    "history_mode",
    "recent_exchanges",
    "retain_prior_tool_payloads",
    "max_provider_calls_per_ask",
    "max_tool_calls_per_ask",
    "repeated_failure_guard",
    "context_capacity_tokens",
    "advisory_cost_warning_usd",
    # 2C.2A context controls (stored only when not default, so existing profiles keep
    # their fingerprints and previous effective behaviour).
    "object_directory",
    "prior_tool_information",
})
VALID_OBJECT_DIRECTORY: tuple[str, ...] = ("off", "referenced", "all")
VALID_PRIOR_TOOL_INFORMATION: tuple[str, ...] = (
    "none", "calculation_summaries", "selected", "all_compatible")

_FORBIDDEN_KEY_FRAGMENTS: tuple[str, ...] = (
    "api_key",
    "secret",
    "token",
    "password",
    "authorization",
    "bearer",
    "consent",
    "approve",
    "authority",
    "allow_write",
    "allow_mutation",
    "run_solver",
    "auto_apply",
    "fallback",
    "system_prompt",
    "messages",
)

_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"sk-or-[A-Za-z0-9_\-]{6,}", re.I),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}", re.I),
    re.compile(r"\bbearer\s+[A-Za-z0-9._\-]{8,}", re.I),
    re.compile(r"https?://", re.I),
)


class ProfileValidationError(ValueError):
    """Raised when profile metadata or settings violate 2C.0 validation rules."""


class UnsupportedSettingError(ProfileValidationError):
    """Raised when a structurally valid setting requests behavior ThermalFEA cannot provide.

    Existing saved revisions carrying the value stay readable; only new saves and
    activations are rejected (WB-23).
    """

    def __init__(self, field_name: str, message: str) -> None:
        super().__init__(message)
        self.field = field_name


class ProfileConflictError(RuntimeError):
    """Raised when a concurrent or stale profile revision edit is attempted."""


class CorruptProfileStoreError(RuntimeError):
    """Raised when the persisted profile store JSON is unreadable or corrupt."""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with ``Z`` suffix."""
    return _dt.datetime.now(_dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def default_profile_store_path() -> Path:
    """Resolve the user application config directory path for saved profiles."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else (Path.home() / "AppData" / "Roaming")
        return root / "ThermalFEA" / "workbench-profiles.json"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg) if xdg else (Path.home() / ".config")
    return root / "thermalfea" / "workbench-profiles.json"


def _check_safe_text(label: str, text: str, *, max_len: int) -> str:
    if not isinstance(text, str):
        raise ProfileValidationError(f"{label} must be a string.")
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        raise ProfileValidationError(f"{label} must not be empty.")
    if len(cleaned) > max_len:
        raise ProfileValidationError(f"{label} must be at most {max_len} characters.")
    for pat in _SECRET_VALUE_PATTERNS:
        if pat.search(cleaned):
            raise ProfileValidationError(
                f"{label} must not contain credentials, tokens, or URLs."
            )
    return cleaned


def _require_bounded_int(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ProfileValidationError(f"{name} must be an integer between {lo} and {hi}.")
    if val < lo or val > hi:
        raise ProfileValidationError(f"{name} must be between {lo} and {hi}; got {val}.")
    return int(val)


def validate_profile_settings(raw: Any) -> dict[str, Any]:
    """Validate and resolve a complete, non-secret 2C.0 Agent Profile settings dict."""
    if not isinstance(raw, dict):
        raise ProfileValidationError("Profile settings must be a JSON object.")

    for key in sorted(raw.keys()):
        if key in _ALLOWED_SETTINGS_KEYS:
            continue
        kl = str(key).lower()
        if any(frag in kl for frag in _FORBIDDEN_KEY_FRAGMENTS):
            raise ProfileValidationError(
                f"Setting {key!r} is not permitted in Agent Profiles "
                "(profiles cannot store secrets, consent, or engineering authority)."
            )
        raise ProfileValidationError(f"Unknown profile setting: {key!r}.")

    gateway = str(raw.get("gateway", "openrouter")).strip().lower()
    if gateway not in VALID_GATEWAYS:
        raise ProfileValidationError(
            f"Unsupported gateway {gateway!r}; Workbench 2C.0 supports 'openrouter' only."
        )

    model_raw = raw.get("model")
    if not isinstance(model_raw, str):
        raise ProfileValidationError("model must be a concrete vendor/model string.")
    model_err = validate_concrete_model_id(model_raw)
    if model_err is not None:
        raise ProfileValidationError(model_err)
    model = model_raw.strip()

    raw_effort = raw.get("reasoning_effort")
    if raw_effort is None or (isinstance(raw_effort, str) and not raw_effort.strip()):
        reasoning_effort: str | None = None
    elif isinstance(raw_effort, str):
        eff = raw_effort.strip().lower()
        if eff in ("provider default", "default"):
            reasoning_effort = None
        elif eff in VALID_REASONING_EFFORTS:
            reasoning_effort = eff
        else:
            allowed = ", ".join(VALID_REASONING_EFFORTS)
            raise ProfileValidationError(
                f"reasoning_effort {raw_effort!r} is invalid; use provider default or: {allowed}."
            )
    else:
        raise ProfileValidationError("reasoning_effort must be a string or null.")

    max_output_tokens = _require_bounded_int(
        raw.get("max_output_tokens", DEFAULT_PROFILE_MAX_OUTPUT_TOKENS),
        "max_output_tokens",
        MIN_MAX_OUTPUT_TOKENS,
        MAX_MAX_OUTPUT_TOKENS,
    )

    history_mode = str(raw.get("history_mode", "full")).strip().lower()
    if history_mode not in VALID_HISTORY_MODES:
        raise ProfileValidationError(
            f"history_mode must be one of: {', '.join(VALID_HISTORY_MODES)}."
        )

    recent_exchanges = _require_bounded_int(
        raw.get("recent_exchanges", DEFAULT_PROFILE_RECENT_EXCHANGES),
        "recent_exchanges",
        1,
        MAX_PROFILE_RECENT_EXCHANGES,
    )

    retain_tools_raw = raw.get("retain_prior_tool_payloads", False)
    if not isinstance(retain_tools_raw, bool):
        raise ProfileValidationError("retain_prior_tool_payloads must be a boolean.")

    max_provider_calls = _require_bounded_int(
        raw.get("max_provider_calls_per_ask", DEFAULT_PROFILE_MAX_PROVIDER_CALLS),
        "max_provider_calls_per_ask",
        1,
        MAX_PROFILE_PROVIDER_CALLS,
    )
    max_tool_calls = _require_bounded_int(
        raw.get("max_tool_calls_per_ask", DEFAULT_PROFILE_MAX_TOOL_CALLS),
        "max_tool_calls_per_ask",
        1,
        MAX_PROFILE_TOOL_CALLS,
    )
    repeated_failure_guard = _require_bounded_int(
        raw.get("repeated_failure_guard", DEFAULT_PROFILE_REPEATED_FAILURE_GUARD),
        "repeated_failure_guard",
        1,
        MAX_PROFILE_REPEATED_FAILURE_GUARD,
    )

    cap_raw = raw.get("context_capacity_tokens")
    if cap_raw is None or cap_raw == "":
        context_capacity_tokens: int | None = None
    else:
        context_capacity_tokens = _require_bounded_int(
            cap_raw,
            "context_capacity_tokens",
            MIN_CONTEXT_CAPACITY_TOKENS,
            MAX_CONTEXT_CAPACITY_TOKENS,
        )

    warn_raw = raw.get("advisory_cost_warning_usd")
    if warn_raw is None or warn_raw == "":
        advisory_cost_warning_usd: float | None = None
    elif isinstance(warn_raw, bool) or not isinstance(warn_raw, (int, float)):
        raise ProfileValidationError("advisory_cost_warning_usd must be a positive number or null.")
    else:
        wval = float(warn_raw)
        if not math.isfinite(wval) or wval <= 0.0:
            raise ProfileValidationError(
                "advisory_cost_warning_usd must be a finite positive USD amount."
            )
        advisory_cost_warning_usd = round(wval, 6)

    directory = str(raw.get("object_directory", "off") or "off").strip().lower()
    if directory not in VALID_OBJECT_DIRECTORY:
        raise ProfileValidationError(
            f"object_directory must be one of: {', '.join(VALID_OBJECT_DIRECTORY)}.")
    prior = str(raw.get("prior_tool_information", "calculation_summaries")
                or "calculation_summaries").strip().lower()
    if prior not in VALID_PRIOR_TOOL_INFORMATION:
        raise ProfileValidationError(
            "prior_tool_information must be one of: "
            f"{', '.join(VALID_PRIOR_TOOL_INFORMATION)}.")

    out = {
        "gateway": gateway,
        "model": model,
        "reasoning_effort": reasoning_effort,
        "max_output_tokens": max_output_tokens,
        "history_mode": history_mode,
        "recent_exchanges": recent_exchanges,
        "retain_prior_tool_payloads": retain_tools_raw,
        "max_provider_calls_per_ask": max_provider_calls,
        "max_tool_calls_per_ask": max_tool_calls,
        "repeated_failure_guard": repeated_failure_guard,
        "context_capacity_tokens": context_capacity_tokens,
        "advisory_cost_warning_usd": advisory_cost_warning_usd,
    }
    # The legacy retain_prior_tool_payloads flag never maps onto these controls.
    if directory != "off":
        out["object_directory"] = directory
    if prior != "calculation_summaries":
        out["prior_tool_information"] = prior
    return out


RETAIN_TOOL_PAYLOADS_UNSUPPORTED_MESSAGE = (
    "retain_prior_tool_payloads=true is unavailable: ThermalFEA never sends original tool "
    "requests or results from earlier questions. Earlier exchanges can include assistant "
    "replies and calculation summaries. Turn this setting off (edit or clone), save, then "
    "review and apply."
)


def unsupported_settings(settings: dict[str, Any] | None) -> list[dict[str, Any]]:
    """List structurally valid settings whose requested behavior is unavailable (WB-23).

    Returns one ``{"field", "requested", "supported", "message"}`` entry per issue.
    Never modifies ``settings``.
    """
    if not isinstance(settings, dict):
        return []
    issues: list[dict[str, Any]] = []
    if settings.get("retain_prior_tool_payloads") is True:
        issues.append({
            "field": "retain_prior_tool_payloads",
            "requested": True,
            "supported": False,
            "message": RETAIN_TOOL_PAYLOADS_UNSUPPORTED_MESSAGE,
        })
    return issues


def require_supported_settings(settings: dict[str, Any]) -> None:
    """Raise :class:`UnsupportedSettingError` for the first unavailable requested setting."""
    issues = unsupported_settings(settings)
    if issues:
        raise UnsupportedSettingError(issues[0]["field"], issues[0]["message"])


def annotate_profile_support(profile: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a stored profile with a computed, non-persisted ``support`` block."""
    out = copy.deepcopy(profile)
    issues = unsupported_settings(out.get("settings"))
    out["support"] = {"activatable": not issues, "unsupported_settings": issues}
    return out


def settings_fingerprint(settings: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint over canonical resolved settings."""
    return digest(settings)


def build_profile_snapshot(
    *,
    profile_id: str,
    name: str,
    revision: int,
    settings: dict[str, Any],
    created_at_utc: str | None = None,
    updated_at_utc: str | None = None,
    ad_hoc: bool = False,
    detached: bool = False,
) -> dict[str, Any]:
    """Create an immutable versioned profile snapshot for activation, history, and export."""
    resolved = validate_profile_settings(settings)
    ts = utc_now_iso()
    return {
        "schema": PROFILE_SCHEMA,
        "profile_id": str(profile_id),
        "name": _check_safe_text("Profile name", name, max_len=80),
        "revision": int(revision),
        "created_at_utc": created_at_utc or ts,
        "updated_at_utc": updated_at_utc or ts,
        "ad_hoc": bool(ad_hoc),
        "detached": bool(detached),
        "settings": resolved,
        "settings_fingerprint": settings_fingerprint(resolved),
    }


def is_model_id_mismatch(requested: str, returned: str | None) -> bool:
    """Return True only when ``returned`` is a confirmed unexpected mismatch (AD-04, WB-21)."""
    return classify_model_identity(requested, returned) == "mismatch"


class ProfileStore:
    """Thread-safe, atomic local store for saved Workbench Agent Profiles (AD-16)."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path is not None else default_profile_store_path()
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def _read_doc_locked(self) -> dict[str, Any]:
        if not self._path.exists():
            return {
                "schema": STORE_SCHEMA,
                "updated_at_utc": utc_now_iso(),
                "last_selected_draft_id": None,
                "profiles": [],
            }
        try:
            raw_text = self._path.read_text(encoding="utf-8")
            doc = json.loads(raw_text)
        except Exception as exc:  # noqa: BLE001
            raise CorruptProfileStoreError(
                f"Saved profile file could not be read or parsed ({type(exc).__name__}). "
                "Fix or remove the file before saving new profiles."
            ) from exc
        if not isinstance(doc, dict) or doc.get("schema") != STORE_SCHEMA:
            raise CorruptProfileStoreError(
                "Saved profile file has an unrecognized or corrupt schema header."
            )
        profiles = doc.get("profiles")
        if not isinstance(profiles, list):
            raise CorruptProfileStoreError(
                "Saved profile file is missing a valid 'profiles' list."
            )
        for item in profiles:
            if not isinstance(item, dict) or not item.get("profile_id"):
                raise CorruptProfileStoreError("Saved profile file contains a malformed entry.")
            try:
                validate_profile_settings(item.get("settings"))
            except ProfileValidationError as exc:
                raise CorruptProfileStoreError(
                    f"Saved profile {item.get('profile_id')!r} failed validation: {exc}"
                ) from exc
        return doc

    def _write_doc_locked(self, doc: dict[str, Any]) -> None:
        doc["schema"] = STORE_SCHEMA
        doc["updated_at_utc"] = utc_now_iso()
        text = json.dumps(doc, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        _atomic_write_text(self._path, text)

    def list_state(self) -> dict[str, Any]:
        """Return all saved profiles and optional last draft ID (or recoverable corrupt error)."""
        with self._lock:
            try:
                doc = self._read_doc_locked()
            except CorruptProfileStoreError as exc:
                return {
                    "ok": False,
                    "corrupt": True,
                    "error": str(exc),
                    "profiles": [],
                    "last_selected_draft_id": None,
                }
            return {
                "ok": True,
                "corrupt": False,
                "error": None,
                "profiles": [annotate_profile_support(p) for p in doc["profiles"]],
                "last_selected_draft_id": doc.get("last_selected_draft_id"),
            }

    def get_profile(self, profile_id: str) -> dict[str, Any] | None:
        with self._lock:
            doc = self._read_doc_locked()
            for item in doc["profiles"]:
                if item.get("profile_id") == profile_id:
                    return copy.deepcopy(item)
            return None

    def create_profile(self, *, name: str, settings: dict[str, Any]) -> dict[str, Any]:
        clean_name = _check_safe_text("Profile name", name, max_len=80)
        resolved = validate_profile_settings(settings)
        require_supported_settings(resolved)
        with self._lock:
            doc = self._read_doc_locked()
            if any(p["name"].lower() == clean_name.lower() for p in doc["profiles"]):
                raise ProfileValidationError(
                    f"A saved profile named {clean_name!r} already exists."
                )
            ts = utc_now_iso()
            prof = build_profile_snapshot(
                profile_id=new_id("prof"),
                name=clean_name,
                revision=1,
                settings=resolved,
                created_at_utc=ts,
                updated_at_utc=ts,
            )
            doc["profiles"].append(prof)
            doc["last_selected_draft_id"] = prof["profile_id"]
            self._write_doc_locked(doc)
            return copy.deepcopy(prof)

    def update_profile(
        self,
        *,
        profile_id: str,
        name: str | None = None,
        settings: dict[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            doc = self._read_doc_locked()
            idx = next(
                (i for i, p in enumerate(doc["profiles"]) if p["profile_id"] == profile_id),
                -1,
            )
            if idx < 0:
                raise ProfileValidationError(f"Profile {profile_id!r} was not found.")
            cur = doc["profiles"][idx]
            cur_rev = int(cur["revision"])
            if expected_revision is not None and int(expected_revision) != cur_rev:
                raise ProfileConflictError(
                    f"Profile revision conflict: expected v{expected_revision}, "
                    f"current saved revision is v{cur_rev}."
                )
            new_name = (
                _check_safe_text("Profile name", name, max_len=80)
                if name is not None
                else cur["name"]
            )
            if any(
                i != idx and p["name"].lower() == new_name.lower()
                for i, p in enumerate(doc["profiles"])
            ):
                raise ProfileValidationError(
                    f"Another saved profile is already named {new_name!r}."
                )
            new_settings = (
                validate_profile_settings(settings)
                if settings is not None
                else copy.deepcopy(cur["settings"])
            )
            # A new revision may never carry an unavailable request forward (WB-23);
            # the existing revision on disk is left untouched.
            require_supported_settings(new_settings)
            updated = build_profile_snapshot(
                profile_id=profile_id,
                name=new_name,
                revision=cur_rev + 1,
                settings=new_settings,
                created_at_utc=cur.get("created_at_utc"),
                updated_at_utc=utc_now_iso(),
            )
            doc["profiles"][idx] = updated
            doc["last_selected_draft_id"] = profile_id
            self._write_doc_locked(doc)
            return copy.deepcopy(updated)

    def duplicate_profile(
        self,
        *,
        profile_id: str,
        new_name: str | None = None,
        settings: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Clone a saved profile; ``settings`` optionally supplies corrected settings."""
        override = validate_profile_settings(settings) if settings is not None else None
        with self._lock:
            doc = self._read_doc_locked()
            src = next((p for p in doc["profiles"] if p["profile_id"] == profile_id), None)
            if src is None:
                raise ProfileValidationError(f"Profile {profile_id!r} was not found.")
            clone_settings = (
                override if override is not None else copy.deepcopy(src["settings"])
            )
            require_supported_settings(clone_settings)
            existing_lower = {p["name"].lower() for p in doc["profiles"]}
            if new_name is not None:
                candidate = _check_safe_text("Profile name", new_name, max_len=80)
                if candidate.lower() in existing_lower:
                    raise ProfileValidationError(
                        f"A saved profile named {candidate!r} already exists."
                    )
            else:
                base = f"{src['name']} (copy)"
                candidate = base
                n = 2
                while candidate.lower() in existing_lower:
                    candidate = f"{src['name']} (copy {n})"
                    n += 1
            ts = utc_now_iso()
            dup = build_profile_snapshot(
                profile_id=new_id("prof"),
                name=candidate,
                revision=1,
                settings=clone_settings,
                created_at_utc=ts,
                updated_at_utc=ts,
            )
            doc["profiles"].append(dup)
            doc["last_selected_draft_id"] = dup["profile_id"]
            self._write_doc_locked(doc)
            return copy.deepcopy(dup)

    def delete_profile(
        self,
        *,
        profile_id: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            doc = self._read_doc_locked()
            idx = next(
                (i for i, p in enumerate(doc["profiles"]) if p["profile_id"] == profile_id),
                -1,
            )
            if idx < 0:
                raise ProfileValidationError(f"Profile {profile_id!r} was not found.")
            cur = doc["profiles"][idx]
            cur_rev = int(cur["revision"])
            if expected_revision is not None and int(expected_revision) != cur_rev:
                raise ProfileConflictError(
                    f"Profile revision conflict: expected v{expected_revision}, "
                    f"current saved revision is v{cur_rev}."
                )
            removed = doc["profiles"].pop(idx)
            if doc.get("last_selected_draft_id") == profile_id:
                doc["last_selected_draft_id"] = (
                    doc["profiles"][0]["profile_id"] if doc["profiles"] else None
                )
            self._write_doc_locked(doc)
            return copy.deepcopy(removed)

    def set_last_selected_draft(self, profile_id: str | None) -> None:
        with self._lock:
            doc = self._read_doc_locked()
            if profile_id is not None and not any(
                p["profile_id"] == profile_id for p in doc["profiles"]
            ):
                raise ProfileValidationError(f"Profile {profile_id!r} was not found.")
            doc["last_selected_draft_id"] = profile_id
            self._write_doc_locked(doc)
