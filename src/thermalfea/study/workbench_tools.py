"""Explicit read-only Workbench tool registry (2C.1, AD-03).

A :class:`ToolSpec` owns everything about one provider-visible tool: its name, wire
definition (OpenAI/OpenRouter function schema), version, strict executor, safe trace
target description and catalog metadata. A :class:`ToolCatalog` is a frozen, ordered
selection of specs for one source. The same catalog object supplies the wire schemas
sent to the provider, the catalog hash recorded in invocations and exports, the dispatch
table and the trace allowlist, so they can never disagree.

There is no registry-wide discovery: a source context names its catalog explicitly, the
model can only call names in that frozen selection, and unknown or excluded names fail
closed before any executor runs. Executors receive frozen data only (no paths, study
handles, Gmsh sessions or solver access).
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .record import digest

__all__ = ["ToolCatalog", "ToolResult", "ToolSpec", "build_catalog"]


@dataclass(frozen=True)
class ToolResult:
    """Outcome of one executor call.

    ``payload`` is the exact tool message returned to the provider. ``evidence`` is an
    immutable calculation record (wall tools) and ``inspection`` an immutable inspection
    record (general tools); at most one is set and only on success.
    """

    ok: bool
    payload: dict[str, Any]
    summary: str
    evidence: dict[str, Any] | None = None
    inspection: dict[str, Any] | None = None
    #: 3A: a typed proposal for owner review (proposal-only engineering tools).
    proposal: dict[str, Any] | None = None
    #: 3B: one ThermalFEA operation done or refused for a scoped tool (recorded either way).
    operation: dict[str, Any] | None = None


Executor = Callable[[Any, Any, Callable[[], str]], ToolResult]


@dataclass(frozen=True)
class ToolSpec:
    """One provider-visible read-only tool."""

    name: str
    definition: dict[str, Any]
    version: str
    execute: Executor
    target_desc: Callable[[Mapping[str, Any]], str]
    defaults: dict[str, Any] = field(default_factory=dict)
    units: str = "SI (m, K, W)"
    restrictions: tuple[str, ...] = ()
    authority_class: str = "read_only"


@dataclass(frozen=True)
class ToolCatalog:
    """Frozen ordered tool selection for one source (wire, hash, dispatch, allowlist)."""

    specs: tuple[ToolSpec, ...]
    snapshot: dict[str, Any]

    @property
    def catalog_id(self) -> str:
        return str(self.snapshot["catalog_id"])

    @property
    def names(self) -> frozenset[str]:
        return frozenset(s.name for s in self.specs)

    @property
    def wire_schemas(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(s.definition) for s in self.specs]

    def get(self, name: Any) -> ToolSpec | None:
        if not isinstance(name, str):
            return None
        return next((s for s in self.specs if s.name == name), None)

    def public_snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self.snapshot)


def build_catalog(
    specs: list[ToolSpec],
    *,
    schema_version: str,
    restrictions: list[str],
    units: str = "SI (m, K, W)",
) -> ToolCatalog:
    """Freeze ``specs`` into a catalog whose ID is the hash of the exact wire schemas."""
    if len({s.name for s in specs}) != len(specs):
        raise ValueError("duplicate tool names in catalog")
    schemas = [copy.deepcopy(s.definition) for s in specs]
    catalog_hash = digest(schemas)
    tools_meta = [
        {
            "name": s.name,
            "schema_id": f"{schema_version}:{s.name}",
            "schema_version": schema_version,
            "tool_version": s.version,
            "description": str(s.definition["function"]["description"]),
            "definition": copy.deepcopy(s.definition),
            "defaults": copy.deepcopy(s.defaults),
            "authority_class": s.authority_class,
            "units": s.units,
            "restrictions": list(s.restrictions),
            "sha256": digest(s.definition),
        }
        for s in specs
    ]
    snapshot = {
        "catalog_id": f"cat-{catalog_hash[:12]}",
        "schema_version": schema_version,
        "sha256": catalog_hash,
        "hash_algorithm": "sha256-canonical-json/1",
        "authority_class": "read_only",
        "units": units,
        "allowed_tools": sorted(s.name for s in specs),
        "restrictions": list(restrictions),
        "tools": tools_meta,
    }
    return ToolCatalog(specs=tuple(specs), snapshot=snapshot)
