"""Versioned engineering method packages (A12, A20, A21).

A package is ``packages/<id>/<version>/`` with ``method.json`` (applicability, inputs,
approved tools, checks, limits, regression cases, status) and ``instructions.md``. Its
identity is the SHA-256 of both files, recorded in every study that uses it. Released
packages are never edited in place: a change is a new version (see :mod:`.governance`).
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from pathlib import Path
from typing import Any

from ...core.errors import ModelError

PACKAGES = Path(__file__).resolve().parent / "packages"


def _version_key(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split(".") if x.isdigit())


@cache
def _load(mid: str, version: str) -> dict[str, Any]:
    folder = PACKAGES / mid / version
    meta_path, text_path = folder / "method.json", folder / "instructions.md"
    if not meta_path.is_file() or not text_path.is_file():
        raise ModelError(f"method {mid} {version} is not installed")
    meta_b, text_b = meta_path.read_bytes(), text_path.read_bytes()
    meta = json.loads(meta_b)
    meta["instructions"] = text_b.decode("utf-8")
    meta["sha"] = hashlib.sha256(meta_b + b"\0" + text_b).hexdigest()[:16]
    return meta


def versions(mid: str) -> list[str]:
    folder = PACKAGES / mid
    if not folder.is_dir():
        return []
    return sorted((p.name for p in folder.iterdir() if (p / "method.json").is_file()),
                  key=_version_key)


def ids() -> list[str]:
    return sorted(p.name for p in PACKAGES.iterdir() if p.is_dir())


def get(ref: str) -> dict[str, Any]:
    """``"M3"`` (latest released) or ``"M3@1.0.0"`` (exact version)."""
    mid, _, version = ref.partition("@")
    available = versions(mid)
    if not available:
        raise ModelError(f"unknown method {mid!r}; methods: {', '.join(ids())}")
    if version:
        if version not in available:
            raise ModelError(f"method {mid} has no version {version}; versions: "
                             f"{', '.join(available)}")
        return dict(_load(mid, version))
    released = [v for v in available if _load(mid, v).get("status") == "released"]
    if not released:
        raise ModelError(f"method {mid} has no released version")
    return dict(_load(mid, released[-1]))


def summary() -> list[dict[str, Any]]:
    out = []
    for mid in ids():
        try:
            m = get(mid)
        except ModelError:
            continue
        out.append({k: m[k] for k in ("id", "version", "title", "status", "applicability",
                                      "limits", "sha")})
    return out


def check_compatible(ref: str, recorded_sha: str | None) -> dict[str, Any]:
    """Is the installed method identical to the version a study recorded (E11)?"""
    m = get(ref)
    ok = recorded_sha is None or recorded_sha == m["sha"]
    return {"method": m["id"], "version": m["version"], "sha": m["sha"],
            "compatible": ok,
            "message": "" if ok else (
                f"method {m['id']} {m['version']} differs from the recorded version "
                f"(sha {recorded_sha} vs installed {m['sha']}); treat as a deviation")}
