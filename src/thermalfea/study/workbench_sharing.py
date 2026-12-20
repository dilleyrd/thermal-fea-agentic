"""Source-scoped sharing review and session grants for imported sources (2C.1, AD-06).

Local inspection never needs this module. Before any fact from an imported ``.tfea`` or
``.tfstudy`` may reach a provider, the engineer reviews a structured preview of the
eligible data (:func:`build_share_preview`) and approves one versioned scope for one
conversation, snapshot, revision, destination and exact model. The resulting
:class:`SharingGrant` is checked in Python before every outbound call, including
continuations after tool results (:func:`grant_problem`). Profiles, sample consent,
imported content and assistant requests never create or widen a grant.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

SHARE_SCOPE_ID = "workbench-share/read-only-inspection"
SHARE_SCOPE_VERSION = 2  # 2C.2A.2: inspection facts /3 and result scope metadata
REVIEW_TTL_S = 600.0

TRANSMITTED_PER_SEND = (
    "Your question text, exactly as typed.",
    "Permitted conversation history (as set by the profile's history policy).",
    "If enabled in the profile: an object directory (ID, kind and name only) and earlier "
    "inspection results (see Context policy below).",
    "Explicit references you attach, as their permitted summaries.",
    "One identity line: source kind, study revision and snapshot ID (no file name, no path).",
    "Results of the four read-only tools the model requests during this conversation.",
)
EXCLUDED = (
    "File names and local paths",
    "API keys, tokens and credentials",
    "Source files and scripts",
    "Study title, objectives, notes and earlier study conversations",
    "Proposals, approvals and study history entries",
    "Run artifacts, meshes and solver fields",
    "Raw geometry coordinates and drawing data",
    "Expression text and table values of non-constant properties",
)
SENSITIVITY_NOTE = (
    "Part, material, contact and condition names, and engineering values such as "
    "conductivities, temperatures and areas, can be commercially sensitive. Treat them as "
    "shared once they are sent."
)
DESTINATION_NOTE = (
    "Requests go to OpenRouter, which routes them to an upstream model provider. Either may "
    "process or retain what is sent under their own terms. ThermalFEA cannot recall data "
    "after it has been sent."
)
_KIND_FIELDS = {
    "part": ["name", "material assignment", "section area (m²)", "region thickness (m)",
             "thickness basis"],
    "material": ["name", "conductivity k (value or representation)", "ρ, c_p", "users",
                 "table input domain and comparison with input temperatures"],
    "contact": ["name", "conductance h", "contact length (m)", "contact area (m²)", "sides",
                "derived resistance 1/(h·A) with its basis"],
    "shared_boundary": ["the two parts", "treatment", "length (m)", "area (m²)"],
    "condition": ["name", "type", "active or suppressed", "values with units", "owner parts",
                  "covered exterior segment count"],
    "exterior_segment": ["owner part", "length (m)", "area (m²) and basis", "coverage"],
    "named_region": ["name", "dimension", "member count", "used by"],
}
_KIND_TITLES = {
    "part": "Parts",
    "material": "Materials",
    "contact": "Contacts",
    "shared_boundary": "Shared boundaries",
    "condition": "Conditions",
    "exterior_segment": "Exterior segments",
    "named_region": "Named regions",
}


@dataclass
class SharingGrant:
    """Session-only permission to send one projection to one exact destination model."""

    grant_id: str
    conversation_id: str
    snapshot_handle: str
    snapshot_id: str
    projection_digest: str
    revision: int | None
    model: str
    approved_at_utc: str
    destination: str = "openrouter"
    scope_id: str = SHARE_SCOPE_ID
    scope_version: int = SHARE_SCOPE_VERSION
    revoked: bool = False
    revoked_at_utc: str | None = None
    renewals: list[dict[str, Any]] = field(default_factory=list)
    sent_categories: dict[str, int] = field(default_factory=dict)
    sent_object_ids: set[str] = field(default_factory=set)
    #: 2C.2A: the context policy approved with this grant (history, directory, prior
    #: tool information). Narrower policies stay within scope; wider ones need review.
    context_policy: dict[str, Any] | None = None

    def view(self) -> dict[str, Any]:
        """Safe public view (no handle, token or path)."""
        return {
            "grant_id": self.grant_id,
            "conversation_id": self.conversation_id,
            "snapshot_id": self.snapshot_id,
            "projection_digest": self.projection_digest,
            "revision": self.revision,
            "destination": self.destination,
            "model": self.model,
            "scope_id": self.scope_id,
            "scope_version": self.scope_version,
            "approved_at_utc": self.approved_at_utc,
            "revoked": self.revoked,
            "revoked_at_utc": self.revoked_at_utc,
            "renewals": copy.deepcopy(self.renewals),
            "sent_categories": dict(sorted(self.sent_categories.items())),
            "sent_object_count": len(self.sent_object_ids),
            "context_policy": copy.deepcopy(self.context_policy),
        }


def build_share_preview(source: Any, *, local_label: str | None) -> dict[str, Any]:
    """Structured preview of everything eligible for release for ``source``.

    ``local_label`` (the file name) is returned for the local review screen only; it is
    marked as never sent.
    """
    index = source.index
    ident = index.identity()
    categories = []
    for kind in _KIND_TITLES:
        objs = [o for o in index._ordered() if o.kind == kind]
        if not objs:
            continue
        sample = objs[0]
        categories.append({
            "kind": kind,
            "title": _KIND_TITLES[kind],
            "count": len(objs),
            "examples": [o.label for o in objs[:4]],
            "fields": _KIND_FIELDS[kind],
            "example_record": index._object_view(sample, full=True),
        })
    analysis = copy.deepcopy(index._facts["analysis"])
    return {
        "source": {
            "local_label": local_label,
            "local_label_note": "Shown here only. The file name and path are never sent.",
            "kind": ident["source_kind"],
            "revision": ident["revision"],
            "revision_note": ident["revision_note"],
            "snapshot_id": ident["snapshot_id"],
            "physical_digest": ident["physical_digest"],
        },
        "scope": {
            "id": SHARE_SCOPE_ID,
            "version": SHARE_SCOPE_VERSION,
            "projection_digest": index.projection_digest,
            "description": "Read-only engineering inspection facts of this loaded snapshot.",
        },
        "transmitted_per_send": list(TRANSMITTED_PER_SEND),
        "eligible": {"analysis": analysis, "categories": categories,
                     "relationships": "Typed links between these objects (one hop per call)."},
        "excluded": list(EXCLUDED),
        "sensitivity_note": SENSITIVITY_NOTE,
        "destination_note": DESTINATION_NOTE,
        "local_alternative": (
            "Decline to keep working locally. The Explorer, Object Inspector connections and "
            "Locate stay available without sending anything."
        ),
    }


def grant_problem(
    grant: SharingGrant | None,
    *,
    source: Any,
    model_id: str,
    snapshot_alive: Callable[[str], bool],
    current_policy: dict[str, Any] | None = None,
) -> tuple[str, str] | None:
    """Why an outbound call for ``source`` must not happen now, or ``None`` if allowed."""
    if grant is None:
        return ("sharing_not_approved",
                "Sharing has not been approved for this source. Review sharing first.")
    if grant.revoked:
        return ("sharing_revoked",
                "Sharing was revoked. Nothing more is sent; review sharing again to continue.")
    ident = source.identity
    if grant.snapshot_id != ident.get("snapshot_id") or (
        grant.projection_digest != source.index.projection_digest
    ):
        return ("sharing_source_changed",
                "The loaded source or its sharing scope changed. Review sharing again.")
    if grant.model != model_id:
        return ("sharing_model_changed",
                f"Sharing was approved for {grant.model!r}, but the active model is "
                f"{model_id!r}. Review sharing for the new model before sending.")
    if not snapshot_alive(grant.snapshot_handle):
        return ("sharing_snapshot_expired",
                "The approved snapshot expired. Reload the source and review sharing again.")
    if current_policy is not None:
        from .workbench_context import policy_expansions

        wider = policy_expansions(grant.context_policy, current_policy)
        if wider:
            return ("sharing_policy_changed",
                    "The context policy now includes more than was approved ("
                    + ", ".join(wider) + "). Review sharing for this policy before sending.")
    return None
