"""How a study revision is written for people and for the assistant (3F).

A saved revision is stored as an integer and stays one in every record, key and protocol field.
Text made by ThermalFEA writes it as ``Rev`` and the number, so it cannot be mistaken for a radius
such as ``r0``. ``web/workbench/rev.js`` is the same rule for the browser; both are checked with
``tests/data/revision_labels.json``.
"""

from __future__ import annotations

import re
from typing import Any

UNKNOWN = "an unrecorded revision"
#: What Rev0 means, wherever it is first shown.
REV0_NOTE = "Rev0 is the study before its first saved model."
_SELECTOR = re.compile(r"(?:rev|r)?(\d+)", re.IGNORECASE | re.ASCII)


def rev_name(number: Any) -> str:
    """``Rev2`` for 2. An absent or malformed number is said to be unrecorded, never Rev0."""
    if isinstance(number, int) and not isinstance(number, bool) and number >= 0:
        return f"Rev{number}"
    return UNKNOWN


def rev_change(baseline: Any, comparison: Any) -> str:
    """``Rev1 → Rev2``: the order of a comparison, baseline first."""
    return f"{rev_name(baseline)} → {rev_name(comparison)}"


def parse_selector(value: Any) -> int | None:
    """The revision a structured selector names: 2, ``2``, ``r2`` or ``Rev2``.

    Only for fields that hold nothing but a revision. Free text is never searched, because
    ``r2`` there may be a radius or the name of an object.
    """
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value >= 0 else None
    found = _SELECTOR.fullmatch(value.strip()) if isinstance(value, str) else None
    return int(found[1]) if found else None


__all__ = ["REV0_NOTE", "UNKNOWN", "parse_selector", "rev_change", "rev_name"]
