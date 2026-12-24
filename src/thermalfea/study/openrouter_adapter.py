"""Minimal OpenRouter wire adapter for Workbench Increment 2B.

Uses only the Python standard library (``urllib.request``) behind an injectable
``transport`` function so all automated tests and offline browser fixtures run
with zero remote network traffic and zero credentials.

Environment settings (read in Python only; never returned to the browser):
  - ``OPENROUTER_API_KEY``: dedicated non-resetting, capped standard key.
  - ``THERMALFEA_OPENROUTER_MODEL``: single owner-configured OpenRouter model ID.
  - ``THERMALFEA_OPENROUTER_MAX_USD``: positive USD spending ceiling for this server.
  - ``THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS`` (optional): integer in [256, 32768]
    (default 4096).
  - ``THERMALFEA_OPENROUTER_REASONING_EFFORT`` (optional): OpenRouter unified
    ``reasoning.effort`` level (``none``, ``minimal``, ``low``, ``medium``, ``high``,
    ``xhigh``); omitted from requests when unset.
  - ``THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK`` (optional): integer in [1, 12]
    (default 3).
  - ``THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK`` (optional): integer in [1, 16]
    (default 4).
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import math
import os
import re
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
DEFAULT_TIMEOUT_S = 45.0
DEFAULT_MAX_OUTPUT_TOKENS = 4096
MIN_MAX_OUTPUT_TOKENS = 256
MAX_MAX_OUTPUT_TOKENS = 32768
DEFAULT_MAX_PROVIDER_CALLS_PER_ASK = 3
MIN_MAX_PROVIDER_CALLS_PER_ASK = 1
MAX_MAX_PROVIDER_CALLS_PER_ASK = 50
DEFAULT_MAX_TOOL_CALLS_PER_ASK = 4
MIN_MAX_TOOL_CALLS_PER_ASK = 1
MAX_MAX_TOOL_CALLS_PER_ASK = 200
VALID_REASONING_EFFORTS: tuple[str, ...] = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
)

_ROUTING_MODEL_ALIASES: frozenset[str] = frozenset({
    "openrouter/auto",
    "openrouter/free",
    "openrouter/bodybuilder",
})
_FORBIDDEN_MODEL_SUFFIXES: tuple[str, ...] = (":nitro", ":floor", ":online")


def validate_concrete_model_id(raw_model: str) -> str | None:
    """Return an error string if ``raw_model`` is not one concrete ``vendor/model`` ID (AD-04)."""
    model = str(raw_model or "").strip()
    if not model:
        return "Model ID is required (enter a concrete vendor/model identifier)."
    if len(model) > 140:
        return "Model ID is too long (maximum 140 characters)."
    if any(ch.isspace() for ch in model) or "," in model:
        return "Enter a single concrete vendor/model ID (no spaces or fallback lists)."
    lower = model.lower()
    if lower.startswith(("http://", "https://")) or "sk-or-" in lower:
        return "Model ID must not be a URL or credential."
    if lower in _ROUTING_MODEL_ALIASES:
        return (
            f"Automatic routing alias {model!r} is not permitted; "
            "choose a concrete vendor/model ID."
        )
    if any(lower.endswith(sfx) for sfx in _FORBIDDEN_MODEL_SUFFIXES):
        return (
            f"Routing modifier in {model!r} is not permitted; "
            "choose a concrete vendor/model ID."
        )
    if not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._:-]+", model):
        return "Model ID must use concrete 'vendor/model' format."
    return None

MODEL_IDENTITY_STATUSES: tuple[str, ...] = (
    "exact_match",
    "accepted_canonical_variant",
    "mismatch",
    "unreported",
)


def parse_reported_model_id(raw: Any, api_key: str | None = None) -> tuple[str | None, bool]:
    """Extract a clean provider-reported model identifier without fabricating requested model.

    Returns ``(reported_model, malformed)``. Missing, ``None``, or blank values yield
    ``(None, False)``; non-string, multi-line, URL/credential-like, or invalid values yield
    ``(None, True)``.
    """
    if raw is None:
        return None, False
    if isinstance(raw, bool) or not isinstance(raw, str):
        return None, True
    cleaned = raw.strip()
    if not cleaned:
        return None, False
    if len(cleaned) > 160 or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        return None, True
    lower = cleaned.lower()
    if lower.startswith(("http://", "https://")) or "sk-or-" in lower:
        return None, True
    if not re.fullmatch(r"[A-Za-z0-9._:/-]+", cleaned):
        return None, True
    return _sanitize_error_detail(cleaned, api_key), False


def classify_model_identity(requested: str, reported: str | None) -> str:
    """Classify provider-reported model identity relative to ``requested`` (AD-04, WB-21).

    Returns ``exact_match``, ``accepted_canonical_variant``, ``mismatch``, or ``unreported``.
    Never fabricates confirmation when provider metadata is absent or invalid.
    """
    req = str(requested or "").strip().lower()
    if reported is None or not isinstance(reported, str):
        return "unreported"
    ret = reported.strip().lower()
    if not ret or not req:
        return "unreported"
    if req == ret:
        return "exact_match"
    ret_base = ret.split(":", 1)[0]
    req_base = req.split(":", 1)[0]
    if ret_base == req_base:
        return "accepted_canonical_variant"
    if ret_base.startswith(req_base + "-"):
        suffix = ret_base[len(req_base) + 1 :]
        if re.fullmatch(r"\d{8}", suffix):
            return "accepted_canonical_variant"
    return "mismatch"


#: Outbound transport: (method, url, headers, body, timeout_s) -> (status, headers, body)
HttpTransport = Callable[
    [str, str, dict[str, str], bytes | None, float],
    tuple[int, dict[str, str], bytes],
]


class OpenRouterError(Exception):
    """Sanitized provider/configuration failure (never includes raw secrets)."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        uncertain_charge: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.uncertain_charge = uncertain_charge


def _is_int_in_range(val: Any, lo: int, hi: int) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and lo <= val <= hi


def _parse_bounded_int_env(
    src: dict[str, str],
    env_name: str,
    default: int,
    lo: int,
    hi: int,
    errors: list[str],
) -> int:
    raw = str(src.get(env_name) or "").strip()
    if not raw:
        return default
    if re.fullmatch(r"\d+", raw):
        parsed = int(raw)
        if lo <= parsed <= hi:
            return parsed
    errors.append(f"{env_name} must be a positive integer between {lo} and {hi}")
    return default


@dataclass(frozen=True)
class OpenRouterConfig:
    """Owner-supplied OpenRouter configuration loaded from environment variables (AD-01, AD-04).

    ``max_usd`` is optional and purely advisory on the Workbench: OpenRouter is the owner's
    billing reference, so an absent local USD amount never blocks authorization or asks.
    """

    api_key: str | None
    model: str | None = None
    max_usd: float | None = None
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    reasoning_effort: str | None = None
    max_provider_calls_per_ask: int = DEFAULT_MAX_PROVIDER_CALLS_PER_ASK
    max_tool_calls_per_ask: int = DEFAULT_MAX_TOOL_CALLS_PER_ASK
    config_errors: tuple[str, ...] = ()
    is_fixture: bool = False
    env_max_output_tokens_set: bool = False
    env_max_provider_calls_set: bool = False
    env_max_tool_calls_set: bool = False
    #: 3E: routing fields (``provider``, ``service_tier``) added to every request, or None.
    request_options: dict[str, Any] | None = None

    @property
    def credentials_ready(self) -> bool:
        """True when an API key (or offline fixture) is available server-side."""
        return bool(self.api_key) and not self.config_errors

    @property
    def configured(self) -> bool:
        valid_tokens = _is_int_in_range(
            self.max_output_tokens, MIN_MAX_OUTPUT_TOKENS, MAX_MAX_OUTPUT_TOKENS
        )
        valid_prov = _is_int_in_range(
            self.max_provider_calls_per_ask,
            MIN_MAX_PROVIDER_CALLS_PER_ASK,
            MAX_MAX_PROVIDER_CALLS_PER_ASK,
        )
        valid_tools = _is_int_in_range(
            self.max_tool_calls_per_ask,
            MIN_MAX_TOOL_CALLS_PER_ASK,
            MAX_MAX_TOOL_CALLS_PER_ASK,
        )
        valid_effort = (
            self.reasoning_effort is None or self.reasoning_effort in VALID_REASONING_EFFORTS
        )
        valid_model = bool(self.model) and validate_concrete_model_id(str(self.model)) is None
        return bool(
            self.api_key
            and valid_model
            and valid_tokens
            and valid_prov
            and valid_tools
            and valid_effort
            and not self.config_errors
        )

    def missing_reasons(self) -> list[str]:
        reasons: list[str] = []
        if not self.api_key:
            reasons.append("OPENROUTER_API_KEY is not set")
        if not self.model:
            reasons.append("No concrete OpenRouter model ID selected (select/apply a profile)")
        else:
            m_err = validate_concrete_model_id(self.model)
            if m_err is not None:
                reasons.append(m_err)
        if not _is_int_in_range(
            self.max_output_tokens, MIN_MAX_OUTPUT_TOKENS, MAX_MAX_OUTPUT_TOKENS
        ):
            reasons.append(
                f"THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS must be an integer between "
                f"{MIN_MAX_OUTPUT_TOKENS} and {MAX_MAX_OUTPUT_TOKENS}"
            )
        if not _is_int_in_range(
            self.max_provider_calls_per_ask,
            MIN_MAX_PROVIDER_CALLS_PER_ASK,
            MAX_MAX_PROVIDER_CALLS_PER_ASK,
        ):
            reasons.append(
                "THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK must be a positive integer "
                f"between {MIN_MAX_PROVIDER_CALLS_PER_ASK} and {MAX_MAX_PROVIDER_CALLS_PER_ASK}"
            )
        if not _is_int_in_range(
            self.max_tool_calls_per_ask,
            MIN_MAX_TOOL_CALLS_PER_ASK,
            MAX_MAX_TOOL_CALLS_PER_ASK,
        ):
            reasons.append(
                "THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK must be a positive integer "
                f"between {MIN_MAX_TOOL_CALLS_PER_ASK} and {MAX_MAX_TOOL_CALLS_PER_ASK}"
            )
        if (
            self.reasoning_effort is not None
            and self.reasoning_effort not in VALID_REASONING_EFFORTS
        ):
            allowed = ", ".join(VALID_REASONING_EFFORTS)
            reasons.append(f"THERMALFEA_OPENROUTER_REASONING_EFFORT must be one of: {allowed}")
        for err in self.config_errors:
            if err not in reasons:
                reasons.append(err)
        return reasons

    def public_summary(self) -> dict[str, Any]:
        """Return safe configuration metadata for the browser (NEVER includes api_key)."""
        return {
            "configured": self.configured,
            "credentials_ready": self.credentials_ready,
            "key_present": bool(self.api_key),
            "model": self.model or "",
            "max_usd": self.max_usd,
            "advisory_max_usd": self.max_usd,
            "spending_policy": "advisory_owner_managed",
            "max_output_tokens": self.max_output_tokens,
            "reasoning_effort": self.reasoning_effort,
            "max_provider_calls_per_ask": self.max_provider_calls_per_ask,
            "max_tool_calls_per_ask": self.max_tool_calls_per_ask,
            "is_fixture": self.is_fixture,
            "missing_reasons": self.missing_reasons(),
        }


def load_openrouter_config(env: dict[str, str] | None = None) -> OpenRouterConfig:
    """Load OpenRouter configuration from ``os.environ`` (or provided mapping)."""
    src = os.environ if env is None else env
    raw_key = str(src.get("OPENROUTER_API_KEY") or "").strip()
    raw_model = str(src.get("THERMALFEA_OPENROUTER_MODEL") or "").strip()
    raw_max = str(src.get("THERMALFEA_OPENROUTER_MAX_USD") or "").strip()
    max_usd: float | None = None
    if raw_max:
        try:
            val = float(raw_max)
            if math.isfinite(val) and val > 0.0:
                max_usd = val
        except ValueError:
            max_usd = None

    errors: list[str] = []
    max_output_tokens = _parse_bounded_int_env(
        src,
        "THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS",
        DEFAULT_MAX_OUTPUT_TOKENS,
        MIN_MAX_OUTPUT_TOKENS,
        MAX_MAX_OUTPUT_TOKENS,
        errors,
    )
    max_provider_calls = _parse_bounded_int_env(
        src,
        "THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK",
        DEFAULT_MAX_PROVIDER_CALLS_PER_ASK,
        MIN_MAX_PROVIDER_CALLS_PER_ASK,
        MAX_MAX_PROVIDER_CALLS_PER_ASK,
        errors,
    )
    max_tool_calls = _parse_bounded_int_env(
        src,
        "THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK",
        DEFAULT_MAX_TOOL_CALLS_PER_ASK,
        MIN_MAX_TOOL_CALLS_PER_ASK,
        MAX_MAX_TOOL_CALLS_PER_ASK,
        errors,
    )

    reasoning_effort: str | None = None
    raw_effort = str(src.get("THERMALFEA_OPENROUTER_REASONING_EFFORT") or "").strip().lower()
    if raw_effort:
        if raw_effort in VALID_REASONING_EFFORTS:
            reasoning_effort = raw_effort
        else:
            allowed = ", ".join(VALID_REASONING_EFFORTS)
            errors.append(
                f"THERMALFEA_OPENROUTER_REASONING_EFFORT={raw_effort!r} is invalid; "
                f"use one of: {allowed}"
            )

    return OpenRouterConfig(
        api_key=raw_key or None,
        model=raw_model or None,
        max_usd=max_usd,
        max_output_tokens=max_output_tokens,
        reasoning_effort=reasoning_effort,
        max_provider_calls_per_ask=max_provider_calls,
        max_tool_calls_per_ask=max_tool_calls,
        config_errors=tuple(errors),
        is_fixture=False,
        env_max_output_tokens_set=bool(
            str(src.get("THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS") or "").strip()
        ),
        env_max_provider_calls_set=bool(
            str(src.get("THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK") or "").strip()
        ),
        env_max_tool_calls_set=bool(
            str(src.get("THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK") or "").strip()
        ),
    )


@dataclass(frozen=True)
class KeyLimitInfo:
    """Verified non-resetting key spending limit returned by ``GET /api/v1/key``."""

    limit_usd: float
    limit_remaining_usd: float
    usage_usd: float | None


@dataclass(frozen=True)
class ParsedToolCall:
    """One validated tool call requested by the model."""

    call_id: str
    name: str
    raw_arguments: str
    arguments: dict[str, Any] | None
    parse_error: str | None = None
    #: how ``raw_arguments`` came about: ``exact`` text, ``reserialized`` values or ``missing``
    arguments_form: str = "exact"


@dataclass
class ChatTurn:
    """One non-streaming OpenRouter Chat Completions response.

    ``model`` holds ONLY the sanitized provider-reported model identifier (or ``None`` when
    omitted/blank/malformed). It never falls back to ``requested_model`` (WB-21).
    """

    text: str
    tool_calls: list[ParsedToolCall]
    assistant_message: dict[str, Any]
    model: str | None
    finish_reason: str
    choice_error: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    elapsed_s: float = 0.0
    response_id: str | None = None
    provider_name: str | None = None
    requested_model: str = ""
    model_identity_status: str = "unreported"
    model_metadata_malformed: bool = False
    #: 2C.2A: decoded user-visible text exactly as returned (before any trimming), or None
    #: when the message had no content; and how it was encoded (string, blocks, absent).
    original_text: str | None = None
    content_kind: str = "absent"


def _sanitize_error_detail(text: str, api_key: str | None) -> str:
    cleaned = text or ""
    if api_key and api_key in cleaned:
        cleaned = cleaned.replace(api_key, "[REDACTED]")
    return cleaned[:220]


def stdlib_https_transport(
    method: str,
    url: str,
    headers: dict[str, str],
    body: bytes | None,
    timeout_s: float,
) -> tuple[int, dict[str, str], bytes]:
    """Perform one real HTTPS request against OpenRouter's fixed base URL."""
    if not url.startswith(OPENROUTER_API_BASE + "/"):
        raise OpenRouterError(
            "invalid_url",
            "Outbound requests are restricted to OpenRouter HTTPS API.",
        )
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        resp_body = b""
        try:
            resp_body = exc.read()
        except Exception:  # noqa: BLE001
            resp_body = b""
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        return int(exc.code), resp_headers, resp_body
    except TimeoutError as exc:
        raise OpenRouterError(
            "provider_timeout",
            "OpenRouter did not respond before the timeout.",
            uncertain_charge=True,
        ) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (TimeoutError, socket.timeout)):
            raise OpenRouterError(
                "provider_timeout",
                "OpenRouter did not respond before the timeout.",
                uncertain_charge=True,
            ) from exc
        raise OpenRouterError(
            "provider_network",
            "Could not reach OpenRouter over HTTPS (network or DNS error).",
            uncertain_charge=False,
        ) from exc


def _auth_headers(api_key: str, *, include_json: bool = False) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "X-Title": "ThermalFEA Workbench",
    }
    if include_json:
        headers["Content-Type"] = "application/json"
    return headers


def _parse_iso_utc(raw: Any) -> _dt.datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = _dt.datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.UTC)
    return dt.astimezone(_dt.UTC)


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def check_key_limits(
    api_key: str,
    max_usd: float,
    *,
    transport: HttpTransport = stdlib_https_transport,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> KeyLimitInfo:
    """Verify dedicated, non-resetting, capped OpenRouter key metadata before inference (B6).

    Note on BYOK (WB-14): ``GET /api/v1/key`` only reports ``include_byok_in_limit``
    (whether BYOK charges count against the key cap) and historical ``byok_usage*``
    totals. Seeing ``include_byok_in_limit=False`` and ``byok_usage=0`` does NOT
    conclusively establish that the OpenRouter account or workspace has no configured
    BYOK provider credentials. This check rejects observed BYOK usage or BYOK limit
    tracking, and relies on the owner using a dedicated OpenRouter account/workspace
    without configured BYOK credentials.
    """
    if not api_key:
        raise OpenRouterError("missing_key", "OPENROUTER_API_KEY is not configured.")
    if not _is_finite_number(max_usd) or float(max_usd) <= 0.0:
        raise OpenRouterError("invalid_max_usd", "THERMALFEA_OPENROUTER_MAX_USD must be positive.")

    url = f"{OPENROUTER_API_BASE}/key"
    status, _hdrs, raw = transport("GET", url, _auth_headers(api_key), None, timeout_s)
    if status in (401, 403):
        raise OpenRouterError(
            "provider_auth",
            "OpenRouter rejected the configured API key (unauthorized or expired).",
        )
    if status == 429:
        raise OpenRouterError("provider_rate_limited", "OpenRouter rate-limited the key check.")
    if status != 200:
        raise OpenRouterError(
            "key_check_failed",
            f"OpenRouter key limit verification failed (HTTP {status}).",
        )

    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise OpenRouterError(
            "invalid_key_response",
            "OpenRouter returned unreadable key metadata.",
        ) from exc

    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise OpenRouterError("invalid_key_response", "OpenRouter key metadata is missing 'data'.")

    if data.get("is_provisioning_key") is True:
        raise OpenRouterError(
            "unsupported_key_type",
            "Use a dedicated standard OpenRouter inference key, not a provisioning key.",
        )

    # Reject keys with observed BYOK usage or BYOK limit tracking (WB-14).
    # Note: include_byok_in_limit=False and byok_usage=0 do NOT prove that the
    # OpenRouter account/workspace has no BYOK credentials configured.
    byok_fields = (
        "byok_usage",
        "byok_usage_daily",
        "byok_usage_weekly",
        "byok_usage_monthly",
    )
    observed_byok_usage = any(
        _is_finite_number(data.get(k)) and float(data[k]) > 0.0 for k in byok_fields
    )
    if data.get("include_byok_in_limit") is True or observed_byok_usage:
        raise OpenRouterError(
            "byok_not_supported",
            (
                "OpenRouter key reports BYOK usage or BYOK limit tracking; use a dedicated "
                "OpenRouter account or workspace without configured BYOK credentials."
            ),
        )

    # Reject expired keys if expires_at is present.
    expires_raw = data.get("expires_at")
    if expires_raw is not None:
        expires_dt = _parse_iso_utc(expires_raw)
        if expires_dt is None:
            raise OpenRouterError(
                "unverifiable_expiry",
                "OpenRouter key expiration timestamp could not be verified.",
            )
        if expires_dt <= _dt.datetime.now(_dt.UTC):
            raise OpenRouterError("key_expired", "Configured OpenRouter key has expired.")

    # Reject resetting limits (must be a fixed, non-resetting cap).
    limit_reset = data.get("limit_reset")
    if limit_reset not in (None, "", "none"):
        raise OpenRouterError(
            "resetting_limit",
            f"OpenRouter key uses a resetting limit ({limit_reset!r}); use a non-resetting cap.",
        )

    limit_val = data.get("limit")
    rem_val = data.get("limit_remaining")
    if not _is_finite_number(limit_val) or float(limit_val) <= 0.0:
        raise OpenRouterError(
            "unbounded_key",
            "OpenRouter key has no positive spending cap; set a non-resetting USD limit.",
        )
    if not _is_finite_number(rem_val):
        raise OpenRouterError(
            "unverifiable_limit",
            "OpenRouter key metadata did not report remaining USD allowance.",
        )

    limit_usd = float(limit_val)
    rem_usd = float(rem_val)
    if rem_usd <= 0.0:
        raise OpenRouterError(
            "key_exhausted",
            "Configured OpenRouter key has no remaining credit limit.",
        )
    if limit_usd > float(max_usd) + 1e-9:
        raise OpenRouterError(
            "key_cap_exceeds_max",
            (
                f"OpenRouter key cap (${limit_usd:.2f}) exceeds THERMALFEA_OPENROUTER_MAX_USD "
                f"(${float(max_usd):.2f}). Lower the key cap or raise the configured maximum."
            ),
        )

    usage_raw = data.get("usage")
    usage_usd = float(usage_raw) if _is_finite_number(usage_raw) else None
    return KeyLimitInfo(limit_usd=limit_usd, limit_remaining_usd=rem_usd, usage_usd=usage_usd)


def chat_completion(
    api_key: str,
    model: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    max_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    reasoning_effort: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    transport: HttpTransport = stdlib_https_transport,
    on_request: Callable[[dict[str, Any], int], None] | None = None,
    request_options: dict[str, Any] | None = None,
) -> ChatTurn:
    """Execute one non-streaming OpenRouter Chat Completions turn with tools.

    ``on_request`` (2C.2A) receives the exact body object and its serialized byte length
    immediately before the transport is called, so a record is made from what is sent.
    ``request_options`` (3E) pins the provider route of a budgeted evaluation.
    """
    url = f"{OPENROUTER_API_BASE}/chat/completions"
    effective_max_tokens = int(max_tokens)
    body_obj: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "max_tokens": effective_max_tokens,
        "temperature": 0.2,
        "stream": False,
    }
    if reasoning_effort is not None:
        body_obj["reasoning"] = {"effort": reasoning_effort}
    for key in ("provider", "service_tier"):
        if request_options and key in request_options:
            body_obj[key] = request_options[key]
    body_bytes = json.dumps(body_obj, allow_nan=False).encode("utf-8")
    if on_request is not None:
        on_request(body_obj, len(body_bytes))

    t0 = time.perf_counter()
    try:
        status, _hdrs, raw = transport(
            "POST",
            url,
            _auth_headers(api_key, include_json=True),
            body_bytes,
            timeout_s,
        )
    except OpenRouterError:
        raise
    except Exception as exc:  # noqa: BLE001
        detail = _sanitize_error_detail(str(exc), api_key)
        raise OpenRouterError(
            "provider_transport_error",
            f"Unexpected transport error while contacting OpenRouter: {detail}",
            uncertain_charge=True,
        ) from exc
    elapsed_s = time.perf_counter() - t0

    if status != 200:
        err_msg = ""
        try:
            err_json = json.loads(raw.decode("utf-8"))
            if isinstance(err_json, dict):
                inner = err_json.get("error")
                if isinstance(inner, dict):
                    err_msg = str(inner.get("message") or "")
                elif isinstance(inner, str):
                    err_msg = inner
        except Exception:  # noqa: BLE001
            err_msg = ""
        err_lower = err_msg.lower()
        if status in (401, 403):
            raise OpenRouterError(
                "provider_auth",
                "OpenRouter rejected the request (invalid or expired API key).",
            )
        if status == 402:
            raise OpenRouterError(
                "insufficient_credit",
                "OpenRouter reported insufficient credit or key spending limit reached.",
            )
        if status == 429:
            raise OpenRouterError(
                "provider_rate_limited",
                "OpenRouter rate-limited this request. Wait briefly and try again.",
            )
        if status == 400 and any(
            k in err_lower
            for k in (
                "context length",
                "maximum context",
                "context_length_exceeded",
                "too many tokens",
                "prompt is too long",
            )
        ):
            raise OpenRouterError(
                "context_overflow",
                (
                    "The model rejected the request because the assembled context exceeded "
                    "its context window. Switch history to Recent exchanges or Current only, "
                    "remove references, or clear the conversation."
                ),
            )
        if status in (400, 404) and any(
            k in err_lower for k in ("tool", "function", "model", "not found", "unsupported")
        ):
            detail = _sanitize_error_detail(err_msg, api_key) if err_msg else ""
            suffix = f" ({detail})" if detail else ""
            raise OpenRouterError(
                "model_incompatible",
                (
                    "The configured OpenRouter model rejected a requested parameter or does "
                    f"not support the tool-calling interface{suffix}."
                ),
            )
        if status >= 500:
            raise OpenRouterError(
                "provider_server_error",
                f"OpenRouter returned server error HTTP {status}.",
                uncertain_charge=True,
            )
        raise OpenRouterError(
            "provider_error",
            f"OpenRouter request failed (HTTP {status}).",
        )

    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise OpenRouterError(
            "invalid_response",
            "OpenRouter returned invalid JSON.",
            uncertain_charge=True,
        ) from exc

    if not isinstance(payload, dict):
        raise OpenRouterError(
            "invalid_response",
            "OpenRouter returned an unexpected payload type.",
            uncertain_charge=True,
        )
    if "error" in payload and not payload.get("choices"):
        raise OpenRouterError(
            "provider_error",
            "OpenRouter returned an error response without a completion choice.",
            uncertain_charge=True,
        )

    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise OpenRouterError(
            "invalid_response",
            "OpenRouter response did not include a completion choice.",
            uncertain_charge=True,
        )
    choice = choices[0]
    msg = choice.get("message")
    if not isinstance(msg, dict):
        raise OpenRouterError(
            "invalid_response",
            "OpenRouter choice is missing an assistant message.",
            uncertain_charge=True,
        )

    finish_reason = str(choice.get("finish_reason") or "").strip().lower()
    raw_choice_err = choice.get("error")
    choice_error: str | None = None
    if isinstance(raw_choice_err, dict):
        choice_error = _sanitize_error_detail(
            str(raw_choice_err.get("message") or raw_choice_err.get("code") or "provider error"),
            api_key,
        )
    elif isinstance(raw_choice_err, str) and raw_choice_err.strip():
        choice_error = _sanitize_error_detail(raw_choice_err.strip(), api_key)
    if choice_error and not finish_reason:
        finish_reason = "error"

    raw_content = msg.get("content")
    original_text: str | None
    if isinstance(raw_content, str):
        original_text, content_kind = raw_content, "string"
        text = raw_content.strip()
    elif isinstance(raw_content, list):
        parts = [
            str(b.get("text") or "")
            for b in raw_content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        original_text, content_kind = "".join(parts), "text_blocks"
        text = "".join(parts).strip()
    else:
        original_text, content_kind = None, "absent"
        text = ""

    parsed_calls: list[ParsedToolCall] = []
    wire_calls: list[dict[str, Any]] = []
    raw_tool_calls = msg.get("tool_calls")
    if isinstance(raw_tool_calls, list):
        for idx, tc in enumerate(raw_tool_calls):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            call_id = str(tc.get("id") or f"call_{idx + 1}")
            name = str(fn.get("name") or "").strip()
            raw_args = fn.get("arguments")
            form = "exact" if isinstance(raw_args, str) else "missing"
            if isinstance(raw_args, dict):
                form = "reserialized"
                args_str = json.dumps(raw_args, allow_nan=False)
                args_obj: dict[str, Any] | None = raw_args
                parse_err = None
            elif isinstance(raw_args, str):
                args_str = raw_args
                try:
                    decoded = json.loads(raw_args) if raw_args.strip() else {}
                    if isinstance(decoded, dict):
                        args_obj = decoded
                        parse_err = None
                    else:
                        args_obj = None
                        parse_err = "Tool arguments must decode to a JSON object."
                except Exception:  # noqa: BLE001
                    args_obj = None
                    parse_err = "Tool arguments were not valid JSON."
            else:
                args_str = "{}"
                args_obj = None
                parse_err = "Tool arguments were missing or non-string."

            parsed_calls.append(
                ParsedToolCall(
                    call_id=call_id,
                    name=name,
                    raw_arguments=args_str,
                    arguments=args_obj,
                    parse_error=parse_err,
                    arguments_form=form,
                )
            )
            # Preserve provider-specific tool_call fields (e.g. thought signatures) for active loop
            wire_tc = copy.deepcopy(tc)
            wire_tc["id"] = call_id
            wire_tc["type"] = str(tc.get("type") or "function")
            wire_fn = copy.deepcopy(fn) if isinstance(fn, dict) else {}
            wire_fn["name"] = name
            wire_fn["arguments"] = args_str
            wire_tc["function"] = wire_fn
            wire_calls.append(wire_tc)

    # Preserve assistant message fields required by OpenRouter reasoning models during an
    # active tool-calling exchange (WB-12). Kept internal; never exposed to UI/activity/history.
    preserved_content: Any = copy.deepcopy(raw_content) if raw_content is not None else None
    if isinstance(preserved_content, str) and not preserved_content.strip():
        preserved_content = None
    assistant_message: dict[str, Any] = {"role": "assistant", "content": preserved_content}
    if wire_calls:
        assistant_message["tool_calls"] = wire_calls
    for reasoning_key in ("reasoning_details", "reasoning", "reasoning_content"):
        if reasoning_key in msg and msg[reasoning_key] is not None:
            assistant_message[reasoning_key] = copy.deepcopy(msg[reasoning_key])

    usage_raw = payload.get("usage")
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: float | None = None
    if isinstance(usage_raw, dict):
        raw_pt = usage_raw.get("prompt_tokens")
        if _is_finite_number(raw_pt) and float(raw_pt) >= 0.0:
            prompt_tokens = int(raw_pt)
        raw_ct = usage_raw.get("completion_tokens")
        if _is_finite_number(raw_ct) and float(raw_ct) >= 0.0:
            completion_tokens = int(raw_ct)
        raw_tt = usage_raw.get("total_tokens")
        if _is_finite_number(raw_tt) and float(raw_tt) >= 0.0:
            total_tokens = int(raw_tt)
        comp_details = usage_raw.get("completion_tokens_details")
        if isinstance(comp_details, dict):
            raw_rt = comp_details.get("reasoning_tokens")
            if _is_finite_number(raw_rt) and float(raw_rt) >= 0.0:
                reasoning_tokens = int(raw_rt)
        raw_cost = usage_raw.get("cost")
        if _is_finite_number(raw_cost) and float(raw_cost) >= 0.0:
            cost_usd = float(raw_cost)

    non_reasoning_tokens: int | None = (
        completion_tokens - reasoning_tokens
        if (
            completion_tokens is not None
            and reasoning_tokens is not None
            and completion_tokens >= reasoning_tokens
        )
        else None
    )
    output_util_pct: float | None = (
        round((completion_tokens / effective_max_tokens) * 100.0, 1)
        if (completion_tokens is not None and effective_max_tokens > 0)
        else None
    )
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "reasoning_tokens": reasoning_tokens,
        "non_reasoning_completion_tokens": non_reasoning_tokens,
        "max_output_tokens": effective_max_tokens,
        "output_utilization_pct": output_util_pct,
        "cost_usd": cost_usd,
    }

    resp_model, model_malformed = parse_reported_model_id(payload.get("model"), api_key)
    identity_status = classify_model_identity(model, resp_model)
    resp_id_raw = payload.get("id")
    resp_id = (
        _sanitize_error_detail(str(resp_id_raw).strip(), api_key)[:96]
        if isinstance(resp_id_raw, str) and resp_id_raw.strip()
        else None
    )
    prov_raw = payload.get("provider")
    provider_name = (
        _sanitize_error_detail(str(prov_raw).strip(), api_key)[:80]
        if isinstance(prov_raw, str) and prov_raw.strip()
        else None
    )
    return ChatTurn(
        text=text,
        tool_calls=parsed_calls,
        assistant_message=assistant_message,
        model=resp_model,
        finish_reason=finish_reason,
        choice_error=choice_error,
        usage=usage,
        cost_usd=cost_usd,
        elapsed_s=elapsed_s,
        response_id=resp_id,
        provider_name=provider_name,
        requested_model=model,
        model_identity_status=identity_status,
        model_metadata_malformed=model_malformed,
        original_text=original_text,
        content_kind=content_kind,
    )
