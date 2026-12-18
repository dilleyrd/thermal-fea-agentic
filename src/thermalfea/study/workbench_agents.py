"""Editable AI agent list for Workbench Investigations (2C.0.4).

An *agent* in the Investigations list is a pointer to a saved Agent Profile (the single
server-owned source of executable settings). This module adds only:

* :func:`parse_model_input` — local parsing of an OpenRouter model ID or model-page URL
  (never fetched; query and fragment discarded; foreign hosts and credentials rejected);
* :class:`AgentListStore` — a small preference of which saved profile IDs appear in the
  Investigations list, kept separately from any run selection; removal hides an entry and
  never deletes the profile or prior records;
* :func:`fetch_openrouter_catalog` — an explicit, bounded, credential-free GET of the public
  model list used only to help fill the Add model form.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .openrouter_adapter import validate_concrete_model_id
from .record import _atomic_write_text

AGENT_LIST_SCHEMA = "thermalfea-agent-list/1"
CATALOG_URL = "https://openrouter.ai/api/v1/models"
CATALOG_TIMEOUT_S = 12.0
CATALOG_MAX_BYTES = 8 * 1024 * 1024
CATALOG_MAX_ENTRIES = 3000
MAX_MODEL_INPUT_CHARS = 500
_OPENROUTER_HOSTS = {"openrouter.ai", "www.openrouter.ai"}
_PAGE_SUFFIXES = {"providers", "activity", "api", "benchmarks", "playground", "apps", "uptime"}
_NON_MODEL_FIRST = {
    "models", "docs", "api", "settings", "chat", "rankings", "enterprise", "pricing", "keys",
    "credits", "activity", "apps", "privacy", "terms", "about", "careers", "announcements",
    "sign-in", "sign-up", "workspaces", "provider",
}

#: Type of an injectable catalog fetcher: () -> list of {"id", "name"} or raises.
CatalogFetcher = Callable[[], list[dict[str, str]]]


class ModelInputError(ValueError):
    """The text is not a usable OpenRouter model ID or individual model-page URL."""


def parse_model_input(text: Any) -> str:
    """Resolve an exact ``provider/model`` ID from an ID or an HTTPS OpenRouter model page.

    Case and supported suffixes (for example ``:free``) are preserved; URL query and
    fragment are discarded. Raises :class:`ModelInputError` with a plain message.
    """
    raw = str(text or "").strip()
    if not raw:
        raise ModelInputError("Enter an OpenRouter model ID or model page URL.")
    if len(raw) > MAX_MODEL_INPUT_CHARS:
        raise ModelInputError("That entry is too long to be a model ID or model page URL.")
    if "sk-or-" in raw.lower():
        raise ModelInputError("That looks like an API key. Never paste keys here.")
    candidate = raw
    if "://" in raw:
        try:
            parts = urllib.parse.urlsplit(raw)
        except ValueError as exc:
            raise ModelInputError("That URL could not be read.") from exc
        if parts.scheme != "https":
            raise ModelInputError("Use an https://openrouter.ai model page URL.")
        if parts.username or parts.password or parts.port not in (None, 443):
            raise ModelInputError("Model page URLs must not contain credentials or ports.")
        if (parts.hostname or "").lower() not in _OPENROUTER_HOSTS:
            raise ModelInputError("Only openrouter.ai model page URLs are accepted.")
        segs = [urllib.parse.unquote(p) for p in parts.path.split("/") if p]
        if segs and segs[-1].lower() in _PAGE_SUFFIXES and len(segs) == 3:
            segs = segs[:2]
        if len(segs) != 2 or segs[0].lower() in _NON_MODEL_FIRST:
            raise ModelInputError(
                "That page is not an individual model. Open a model on OpenRouter and copy "
                "its address, or paste the provider/model ID."
            )
        candidate = "/".join(segs)
    err = validate_concrete_model_id(candidate)
    if err:
        raise ModelInputError(err)
    return candidate


class AgentListStore:
    """Which saved profile IDs are shown in the Investigations agent list.

    ``None`` from :meth:`get` means uninitialized (first use shows every saved profile);
    an empty list means the owner intentionally emptied it.
    """

    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def get(self) -> list[str] | None:
        with self._lock:
            if not self._path.exists():
                return None
            try:
                doc = json.loads(self._path.read_text(encoding="utf-8"))
                ids = doc["profile_ids"]
                if doc.get("schema") != AGENT_LIST_SCHEMA or not isinstance(ids, list):
                    return None
                return [str(i) for i in ids if isinstance(i, str)]
            except Exception:  # noqa: BLE001 - unreadable preference falls back to defaults
                return None

    def set(self, profile_ids: list[str]) -> list[str]:
        clean: list[str] = []
        for pid in profile_ids:
            if isinstance(pid, str) and pid and pid not in clean:
                clean.append(pid)
        with self._lock:
            _atomic_write_text(
                self._path,
                json.dumps({"schema": AGENT_LIST_SCHEMA, "profile_ids": clean}, indent=2) + "\n",
            )
        return clean


def default_agent_list_path(profile_store_path: Path) -> Path:
    """Preference file beside the profile store."""
    return Path(profile_store_path).with_name("workbench-agent-list.json")


def validate_catalog(raw: Any) -> list[dict[str, str]]:
    """Keep well-formed ``{id, name}`` entries whose IDs parse; bounded; inert strings."""
    data = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(data, list):
        raise ValueError("Catalog response had no model list.")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in data:
        if not isinstance(m, dict):
            continue
        mid, name = m.get("id"), m.get("name")
        if not isinstance(mid, str) or not isinstance(name, str) or mid in seen:
            continue
        try:
            if parse_model_input(mid) != mid:
                continue
        except ModelInputError:
            continue
        seen.add(mid)
        out.append({"id": mid, "name": name.strip()[:120] or mid})
        if len(out) >= CATALOG_MAX_ENTRIES:
            break
    if not out:
        raise ValueError("Catalog contained no usable models.")
    return out


def fetch_openrouter_catalog() -> list[dict[str, str]]:
    """One explicit GET of the public model list: no key, cookies, prompts or model data."""
    req = urllib.request.Request(
        CATALOG_URL,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "ThermalFEA-Workbench"},
    )
    with urllib.request.urlopen(req, timeout=CATALOG_TIMEOUT_S) as resp:  # noqa: S310 fixed URL
        body = resp.read(CATALOG_MAX_BYTES + 1)
    if len(body) > CATALOG_MAX_BYTES:
        raise ValueError("Catalog response is too large.")
    return validate_catalog(json.loads(body.decode("utf-8")))
