"""Frozen per-source conversation context for the Workbench ask path (2C.1).

A :class:`SourceContext` is built once per cached snapshot and frozen for every
conversation that uses it. It carries the tool catalog, instructions, prompt framing and
reference summarizer that apply to that source, so the controller no longer branches on
"is this a wall". The built-in sample walls keep their historical catalog, prompt and
header byte for byte; imported sources get the general inspection catalog and a
sanitized projection (see ``workbench_inspection``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .workbench_tools import ToolCatalog

__all__ = ["SourceContext"]


@dataclass(frozen=True)
class SourceContext:
    """Everything source-specific that one conversation needs, frozen at load time.

    Attributes
    ----------
    kind : str
        ``"sample_wall"`` (built-in wall samples) or ``"import"`` (``--model``/``--study``).
    snapshot : dict
        The full local snapshot. Never sent wholesale; tools and projections read it.
    catalog : ToolCatalog
        The only tools this source exposes (wire schemas, hash, dispatch, allowlist).
    system_prompt, instruction_id : str
        Instructions sent with every provider call and their recorded identity.
    sample_key : str
        Built-in sample key, or ``""`` for imports (imports never gain sample authority).
    revision : int or None
        Study revision actually loaded, or None.
    header : callable
        Builds the engineering header line for the user message.
    summarize_reference : callable
        ``object_id -> dict | None``: the permitted summary for an explicit reference.
    reference_source_identity : str
        Identity recorded on each frozen reference summary.
    """

    kind: str
    snapshot: dict[str, Any]
    catalog: ToolCatalog
    system_prompt: str
    instruction_id: str
    sample_key: str
    revision: int | None
    header: Callable[[], str]
    summarize_reference: Callable[[str], dict[str, Any] | None]
    reference_source_identity: str
    wall: dict[str, Any] | None = None
    index: Any = None
    projection: Any = None
    identity: dict[str, Any] = field(default_factory=dict)
    #: 3B: ``(name, args, initiator) -> result`` for the operations the owner allowed; the
    #: study service checks the scope again. ``None``: this source has no such tools.
    operations: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]] | None = None
    #: 3F: writes one entry to the study's private assistant log; ``None``: not kept
    record: Callable[[dict[str, Any]], bool] | None = None
    #: 3F: ``question_id -> shared plan`` (text, included, withheld) under the scope in force
    plan: Callable[[str], dict[str, Any] | None] | None = None

    @property
    def is_wall(self) -> bool:
        return self.kind == "sample_wall"

    def build_user_prompt(
        self, question: str, attached_objects: list[dict[str, Any]],
        plan_text: str | None = None,
    ) -> tuple[str, str, str]:
        """Return ``(wire_prompt, engineering_header, attached_json)`` (wall format kept).

        ``plan_text`` stands between header and question of this request only. The version
        kept for later history is built without it, so an old plan is never sent again.
        """
        eng_header = self.header()
        attached_json = ""
        header = eng_header
        if len(attached_objects) == 1:
            attached_json = json.dumps(attached_objects[0], allow_nan=False)
            header += "\nUser explicitly attached this object: " + attached_json
        elif len(attached_objects) > 1:
            attached_json = json.dumps(attached_objects, allow_nan=False)
            header += (
                f"\nUser explicitly attached {len(attached_objects)} ordered references: "
                + attached_json
            )
        if plan_text:
            header += f"\n\n{plan_text}"
        return f"{header}\n\nEngineer question: {question}", eng_header, attached_json
