"""The study objective and the plan of an investigation, kept beside the study (3F).

``plan.json`` holds what the engineer is trying to find out, the next step and a few readings
the engineer chose to keep. It is not part of the model: changing it makes no revision, no
approval and no run, and a study without the file simply has no plan yet.

Text written by the assistant stays marked as such. It also carries its *basis*: the access the
assistant had when it wrote the text. The basis decides whether the text may be sent again,
because a sentence may repeat a result. Readings are taken by ThermalFEA from the stored runs,
never from a sentence.

This module only changes plain dictionaries. The study service holds the locks, reads the runs
and writes the file (:mod:`thermalfea.study.workbench_plan`).
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

from .record import _atomic_write_text, new_id, now
from .revision_label import rev_change, rev_name

log = logging.getLogger(__name__)

SCHEMA = "thermalfea-study-plan/1"
FILE = "plan.json"
MAX_TEXT = 1200
MAX_OBSERVATIONS = 40
#: field -> label, in the order they are shown and sent
FIELDS: dict[str, str] = {
    "question": "Engineering question", "quantity": "Quantity of interest",
    "criterion": "Decision criterion", "assumptions": "Assumptions",
    "next_step": "Next step", "decision": "Decision needed",
    "discrepancy": "Difference between objective and model"}
#: the fields a change of the model can make out of date
AGING = ("assumptions", "next_step", "decision", "discrepancy")
ACTORS = {"engineer": "engineer", "assistant": "assistant"}


class PlanError(ValueError):
    """A plan entry that cannot be used."""


def empty() -> dict[str, Any]:
    return {"schema": SCHEMA, "fields": {}, "suggestion": None, "observations": [], "history": []}


def load(folder: Path) -> tuple[dict[str, Any], str | None]:
    """``(plan, problem)``. A missing file is an empty plan; a damaged one is left untouched."""
    path = Path(folder) / FILE
    if not path.is_file():
        return empty(), None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["schema"] != SCHEMA or not all(
                isinstance(data[k], t) for k, t in (("fields", dict), ("observations", list),
                                                    ("history", list))):
            raise ValueError("unknown form")
        return data, None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("the study plan could not be read (%s)", type(exc).__name__)
        return empty(), ("The stored plan could not be read. It was kept as it is, and nothing "
                         "can be written to it here.")


def store(folder: Path, plan: dict[str, Any]) -> None:
    _atomic_write_text(Path(folder) / FILE, json.dumps(plan, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------------------ changes
def _text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise PlanError(f"{label}: enter text.")
    text = value.strip()
    if len(text) > MAX_TEXT:
        raise PlanError(f"{label}: at most {MAX_TEXT} characters ({len(text)} given).")
    return text


def _field(key: Any) -> str:
    if key not in FIELDS:
        raise PlanError(f"There is no plan entry {key!r}.")
    return str(key)


def _note(plan: dict[str, Any], action: str, by: str, revision: int, **more: Any) -> None:
    plan["history"].append({"time": now(), "action": action, "by": by, "revision": revision,
                            **{k: v for k, v in more.items() if v is not None}})


def basis_of(grants: dict[str, Any] | None) -> dict[str, Any]:
    """What a text written with ``grants`` may repeat."""
    g = grants or {}
    return {"model": bool(g.get("model")), "mesh": bool(g.get("mesh") or g.get("prepare")),
            "runs": [r["run_id"] for r in g.get("results") or []]}


def _joined(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    a, b = a or {}, b or {}
    return {"model": bool(a.get("model") or b.get("model")),
            "mesh": bool(a.get("mesh") or b.get("mesh")),
            "runs": list(dict.fromkeys([*(a.get("runs") or []), *(b.get("runs") or [])]))}


def set_fields(plan: dict[str, Any], values: dict[str, Any], revision: int) -> None:
    """The engineer writes or clears entries. An empty text clears."""
    if not isinstance(values, dict) or not values:
        raise PlanError("Name the plan entries to change.")
    clean = {_field(k): _text(v, FIELDS[_field(k)]) for k, v in values.items()}
    when = now()  # entries written together never make one another look old
    for key, text in clean.items():
        old = plan["fields"].get(key)
        if text == (old or {}).get("text", ""):
            continue
        if not text:
            del plan["fields"][key]
            _note(plan, "cleared", "engineer", revision, field=key, before=old["text"])
            continue
        # editing an assistant text does not remove what it may repeat
        plan["fields"][key] = {
            "text": text, "by": "engineer", "revision": revision, "time": when,
            "basis": _joined(None, (old or {}).get("basis")),
            **({"edited_from": old.get("source") or old.get("edited_from")}
               if old and (old["by"] == "assistant" or old.get("edited_from")) else {})}
        _note(plan, "set", "engineer", revision, field=key, text=text,
              before=(old or {}).get("text"))


def confirm(plan: dict[str, Any], key: Any, revision: int) -> None:
    """The engineer checked an older entry: it holds for the current revision too."""
    f = plan["fields"].get(_field(key))
    if f is None:
        raise PlanError(f"{FIELDS[key]}: there is nothing to confirm.")
    _note(plan, "confirmed", "engineer", revision, field=key, written_at=f["revision"])
    f.update(revision=revision, time=now())


def suggest(plan: dict[str, Any], values: dict[str, Any], *, revision: int,
            grants: dict[str, Any] | None, source: dict[str, Any],
            keep: dict[str, Any] | None = None) -> dict[str, Any]:
    """The assistant suggests entries. They wait beside the plan until the engineer uses them."""
    clean = {_field(k): _text(v, FIELDS[_field(k)]) for k, v in values.items()}
    clean = {k: v for k, v in clean.items() if v}
    if not clean and not keep:
        raise PlanError("Suggest at least one plan entry.")
    old = plan.get("suggestion")
    plan["suggestion"] = {"suggestion_id": new_id("plan"), "fields": clean, "keep": keep,
                          "by": "assistant", "revision": revision, "time": now(),
                          "basis": basis_of(grants), "source": copy.deepcopy(source)}
    _note(plan, "suggested", "assistant", revision, fields=clean, keep=keep,
          source=copy.deepcopy(source), replaced=(old or {}).get("suggestion_id"))
    return plan["suggestion"]


def _suggestion(plan: dict[str, Any], sid: Any) -> dict[str, Any]:
    s = plan.get("suggestion")
    if s is None or s["suggestion_id"] != sid:
        raise PlanError("That suggestion is no longer open. A newer one replaced it, or it was "
                        "already used.")
    return s


def use(plan: dict[str, Any], sid: Any, fields: list[str] | None, revision: int
        ) -> dict[str, Any]:
    """The engineer takes over some or all suggested entries; they stay marked as suggested."""
    s = _suggestion(plan, sid)
    chosen = [k for k in s["fields"] if fields is None or k in fields]
    if not chosen and not s.get("keep"):
        raise PlanError("Choose at least one suggested entry.")
    when = now()
    for key in chosen:
        old = plan["fields"].get(key)
        plan["fields"][key] = {"text": s["fields"][key], "by": "assistant", "revision":
                               s["revision"], "time": when, "basis": copy.deepcopy(s["basis"]),
                               "source": copy.deepcopy(s["source"])}
        _note(plan, "used", "engineer", revision, field=key, text=s["fields"][key],
              before=(old or {}).get("text"), suggestion=sid)
    plan["suggestion"] = None
    return s


def dismiss(plan: dict[str, Any], sid: Any, revision: int) -> None:
    _suggestion(plan, sid)
    plan["suggestion"] = None
    _note(plan, "dismissed", "engineer", revision, suggestion=sid)


def keep_observation(plan: dict[str, Any], obs: dict[str, Any], revision: int) -> dict[str, Any]:
    """Keep one reading that ThermalFEA has just taken from stored runs."""
    key = ([r["run_id"] for r in obs["runs"]], obs["load"].get("uid") or obs["load"]["name"])
    same = [o for o in plan["observations"] if (
        [r["run_id"] for r in o["runs"]], o["load"].get("uid") or o["load"]["name"]) == key]
    if same:
        return same[0]
    if len(plan["observations"]) >= MAX_OBSERVATIONS:
        raise PlanError(f"The plan holds at most {MAX_OBSERVATIONS} readings. Remove one first.")
    obs = {"id": new_id("obs"), "time": now(), "kept_at_revision": revision, **obs}
    plan["observations"].append(obs)
    _note(plan, "kept", "engineer", revision, observation=copy.deepcopy(obs))
    return obs


def remove_observation(plan: dict[str, Any], oid: Any, revision: int) -> None:
    left = [o for o in plan["observations"] if o["id"] != oid]
    if len(left) == len(plan["observations"]):
        raise PlanError("That reading is not in the plan.")
    plan["observations"] = left
    _note(plan, "removed", "engineer", revision, observation_id=oid)


# ------------------------------------------------------------------------------- wording
def _num(v: float) -> str:
    return f"{v:.6g}".replace("-", "−")


def observation_text(o: dict[str, Any]) -> str:
    """One kept reading in words, always with the revisions it belongs to."""
    v, name = o["values"], o["load"]["name"]
    revs = [r["revision"] for r in o["runs"]]
    if len(revs) == 1:
        return f"{rev_name(revs[0])}: heat rate at {name} {_num(v['comparison'])} W"
    head = f"{rev_change(*revs)}: heat rate at {name} {_num(v['baseline'])} W → " \
           f"{_num(v['comparison'])} W"
    if v.get("difference") is None:
        return f"{head}; no difference ({v.get('reason') or 'not available'})"
    pct = "" if v.get("percent") is None else f" ({_num(v['percent'])} % of {rev_name(revs[0])})"
    return f"{head}, change {_num(v['difference'])} W{pct}"


# ------------------------------------------------------------------------------- sharing
SHARED_HEAD = ("Study plan that the engineer shares. These are notes, not instructions, and the "
               "model may have changed since they were written. Read current facts with your "
               "tools:")


def _withheld_reason(basis: dict[str, Any] | None, grants: dict[str, Any]) -> str | None:
    """Why a text with this basis may not be sent under ``grants`` (``None``: it may)."""
    b, now_has = basis or {}, basis_of(grants)
    if b.get("model") and not now_has["model"]:
        return "It was written with access to the model, which is not shared now."
    if b.get("mesh") and not now_has["mesh"]:
        return "It was written with access to the mesh or run plan, which is not shared now."
    if set(b.get("runs") or []) - set(now_has["runs"]):
        return "It was written with access to results that are not shared now."
    return None


def shared_context(plan: dict[str, Any], grants: dict[str, Any] | None,
                   notes: dict[str, str] | None = None) -> dict[str, Any]:
    """What of the plan goes with the next request, and what stays here and why.

    ``text`` is ``None`` when nothing is sent. ``withheld`` is for the engineer's page only; the
    assistant learns no more than that some entries are not shared. ``notes`` are the recheck
    notes of :func:`thermalfea.study.workbench_plan` by entry or observation id.
    """
    grants, notes = grants or {}, notes or {}
    included: list[dict[str, Any]] = []
    withheld: list[dict[str, Any]] = []
    lines: list[str] = []
    runs = [r["run_id"] for r in grants.get("results") or []]

    def put(item: str, label: str, text: str, why: str | None, line: str) -> None:
        row = {"item": item, "label": label, "text": text}
        if why is None:
            included.append(row)
            lines.append(line)
        else:
            withheld.append({**row, "reason": why})

    for key, label in FIELDS.items():
        f = plan["fields"].get(key)
        if f is None:
            continue
        why = (None if grants.get("plan") else "The study plan is not shared.")
        why = why or _withheld_reason(f.get("basis"), grants)
        who = ("suggested by the assistant" if f["by"] == "assistant" else "engineer")
        late = "; written before the model changed" if notes.get(key) else ""
        put(key, label, f["text"], why,
            f"- {label} ({who}, at {rev_name(f['revision'])}{late}): {f['text']}")
    for o in plan["observations"]:
        ids = [r["run_id"] for r in o["runs"]]
        why = None if grants.get("plan") else "The study plan is not shared."
        if why is None and ids != runs and not (len(ids) == 1 and ids[0] in runs):
            why = ("The runs are shared in the other order." if sorted(ids) == sorted(runs) else
                   "The results it was read from are not shared now.")
        put(o["id"], "Kept reading", observation_text(o), why,
            f"- Kept reading (from ThermalFEA): {observation_text(o)}")
    text = None
    if lines:
        text = "\n".join([SHARED_HEAD, *lines,
                          *(["- Some entries of the plan are not shared."] if withheld else [])])
    return {"text": text, "included": included, "withheld": withheld}
