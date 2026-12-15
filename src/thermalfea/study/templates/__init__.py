"""Packaged, versioned analysis templates (A08, M3, M4).

Each ``<name>.tfea-template`` was produced by ``scripts/make_study_templates.py`` from the
accepted example builders. A template supplies a reproducible case; the method packages say
how and when to use it.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ...core.errors import ModelError
from ...model.model import Model

HERE = Path(__file__).resolve().parent
SUFFIX = ".tfea-template"


def available() -> list[str]:
    return sorted(p.name[: -len(SUFFIX)] for p in HERE.glob(f"*{SUFFIX}"))


def path(name: str) -> Path:
    p = HERE / f"{name}{SUFFIX}"
    if not p.is_file():
        raise ModelError(f"unknown template {name!r}; available: {', '.join(available())}")
    return p


def info(name: str) -> dict[str, Any]:
    from ... import api

    p = path(name)
    tpl = api.load_template(p)
    return {"name": tpl["name"], "version": tpl["version"],
            "description": tpl.get("description", ""),
            "parameters": {k: {kk: v.get(kk) for kk in ("unit", "default", "min", "max")}
                           for k, v in tpl["model"].get("parameters", {}).items()
                           if v.get("expression") is None},
            "sha": hashlib.sha256(p.read_bytes()).hexdigest()[:16]}


def instantiate(name: str, inputs: dict[str, float]) -> tuple[Model, dict[str, Any]]:
    """An independent model from a template (fresh identities) and its provenance."""
    from ... import api

    meta = info(name)
    unknown = sorted(set(inputs) - set(meta["parameters"]))
    if unknown:
        raise ModelError(f"template {name} has no independent parameter(s) "
                         f"{', '.join(unknown)}; parameters: {', '.join(meta['parameters'])}")
    model = api.instantiate_template(path(name), inputs or None)
    meta["assumptions"] = [{
        "subject": f"template {meta['name']} v{meta['version']}",
        "value": meta["description"], "source": "retrieved", "consequential": True,
    }]
    return model, meta
