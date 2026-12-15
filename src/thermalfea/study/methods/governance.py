"""Method governance: modes, domain checks, feedback and reviewed promotion (A12, A21, E11).

* *Established* mode enforces a method's released version, applicability domain and checks;
  a request outside the domain is refused (pause for review) or, if the analyst agrees,
  run as an identified *experimental variant*. The released method is never altered.
* *Exploratory* mode may try a new approach with disclosed assumptions; its results are
  labelled experimental.
* Corrections become *feedback records* with case evidence, kept apart from the methods.
  Promotion to a new version needs an analyst channel, a version bump and passing regression
  evidence; it writes a new package folder and never edits a released one.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ...core.errors import ModelError
from ..authority import ANALYST_CHANNELS, AuthorityError
from ..record import StudyRecord, new_id, now
from . import catalog


def domain_check(method_ref: str, values: dict[str, float], *, mode: str = "established"
                 ) -> dict[str, Any]:
    """Compare inputs with the method's declared domain (e.g. ``{"m_oil_kg_s": 0.003}``)."""
    if mode not in ("established", "exploratory"):
        raise ModelError("mode must be established or exploratory")
    m = catalog.get(method_ref)
    domain = (m.get("applicability") or {}).get("domain") or {}
    outside = []
    for key, value in values.items():
        rng = domain.get(key)
        if rng is not None and not (rng[0] <= value <= rng[1]):
            outside.append({"input": key, "value": value, "domain": rng})
    if not outside:
        return {"method": m["id"], "version": m["version"], "within_domain": True,
                "mode": mode, "action": "proceed"}
    if mode == "established":
        return {"method": m["id"], "version": m["version"], "within_domain": False,
                "outside": outside, "mode": mode, "action": "pause_for_review",
                "message": "outside the released method's domain: the established method "
                           "cannot be applied; ask the analyst, or run an identified "
                           "experimental variant with disclosed assumptions"}
    return {"method": m["id"], "version": m["version"], "within_domain": False,
            "outside": outside, "mode": mode, "action": "experimental_variant",
            "label": f"experimental ({m['id']} outside its domain)",
            "message": "exploratory: results are an experimental variant, not the released "
                       "method"}


def record_feedback(record: StudyRecord, *, method: str, correction: str,
                    evidence: dict[str, Any], by: str) -> dict[str, Any]:
    """Store a correction as a proposed improvement (never applied to the method)."""
    m = catalog.get(method)
    fb = {"id": new_id("feedback"), "time": now(), "method": m["id"], "version": m["version"],
          "correction": correction, "evidence": evidence, "by": by, "status": "proposed",
          "scope": "this case only until a reviewed version is released"}
    with record.update() as data:
        data["feedback"].append(fb)
    return fb


def promote(method_id: str, *, base_version: str, new_version: str, changes: dict[str, Any],
            instructions_addendum: str, regression: dict[str, Any], reviewer: str,
            channel: str, packages: Path | None = None) -> dict[str, Any]:
    """Release a reviewed new version (new folder) if regression evidence passed."""
    if channel not in ANALYST_CHANNELS:
        raise AuthorityError("approval_channel_invalid", "only a reviewer promotes a method")
    if not regression or regression.get("failed", 1) != 0 or not regression.get("passed"):
        raise AuthorityError("regression_required",
                             "promotion needs passing regression evidence (passed > 0, "
                             "failed = 0) for the method's regression cases")
    root = packages or catalog.PACKAGES
    src = root / method_id / base_version
    dst = root / method_id / new_version
    if not (src / "method.json").is_file():
        raise ModelError(f"{method_id} {base_version} is not installed")
    if dst.exists():
        raise ModelError(f"{method_id} {new_version} already exists; released versions are "
                         "never edited")
    if catalog._version_key(new_version) <= catalog._version_key(base_version):
        raise ModelError("the new version must be greater than the base version")
    shutil.copytree(src, dst)
    meta = json.loads((dst / "method.json").read_text("utf-8"))
    meta.update(changes, version=new_version, status="released",
                derived_from=base_version, reviewed_by=reviewer, regression=regression)
    (dst / "method.json").write_text(json.dumps(meta, indent=2), "utf-8")
    with (dst / "instructions.md").open("a", encoding="utf-8") as fh:
        fh.write("\n\n## Changes in " + new_version + "\n\n" + instructions_addendum + "\n")
    catalog._load.cache_clear()
    return {"method": method_id, "version": new_version, "base": base_version,
            "sha": catalog.get(f"{method_id}@{new_version}")["sha"]}
