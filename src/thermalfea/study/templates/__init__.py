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
    _restore_symbolic(model, api.load_template(path(name))["model"])
    meta["assumptions"] = [{
        "subject": f"template {meta['name']} v{meta['version']}",
        "value": meta["description"], "source": "retrieved", "consequential": True,
    }]
    return model, meta


def _has_ref(value: Any) -> bool:
    if isinstance(value, str):
        return value.startswith("$")
    if isinstance(value, dict):
        return any(_has_ref(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_ref(v) for v in value)
    return False


def _restore_symbolic(model: Model, embedded: dict[str, Any]) -> None:
    """Keep parameter references in recipes and expectations (foundation finding SF-1).

    ``instantiate_template`` returns a materialized instance whose recipe references such as
    ``$r_in`` are replaced by numbers. A study edits parameters on the instance afterwards and
    re-materializes every case before solving, so the symbolic recipes must be kept; otherwise
    a changed diameter would leave the wall recipes at the old radius.
    """
    import copy

    parts_by_old = {p["uid"]: p["name"] for p in embedded.get("parts", [])}
    new_by_name = {p.name: p.uid for p in model.parts}

    def remap(value: Any) -> Any:
        if isinstance(value, str) and value in parts_by_old:
            return new_by_name.get(parts_by_old[value], value)
        if isinstance(value, dict):
            return {k: remap(v) for k, v in value.items()}
        if isinstance(value, list):
            return [remap(v) for v in value]
        return value

    for name, sel in embedded.get("selections", {}).items():
        target = model.selections.get(name)
        if target is None:
            continue
        if sel.get("recipe") and _has_ref(sel["recipe"]):
            target.recipe = remap(copy.deepcopy(sel["recipe"]))
        if sel.get("expectations") and _has_ref(sel["expectations"]):
            target.expectations = remap(copy.deepcopy(sel["expectations"]))
