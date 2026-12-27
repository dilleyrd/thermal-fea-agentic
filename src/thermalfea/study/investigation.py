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
import math
from pathlib import Path
from typing import Any

from .comparison import RULES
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


def lost_runs(runs: list[dict[str, Any]], evidence: dict[str, str | None] | None
              ) -> list[dict[str, Any]]:
    """The runs of an entry whose stored results are not the verified ones it was read from.

    ``evidence`` holds, for each run, the identity of its results as verified now, or ``None``.
    A run that was not checked counts as lost: an entry is never sent on trust. ``runs`` are
    ``{run_id, results_run_id}``; an older entry may lack the identity.
    """
    known = evidence or {}
    return [r for r in runs if known.get(r["run_id"]) is None or (
        r.get("results_run_id") and known[r["run_id"]] != r["results_run_id"])]


def basis_runs(basis: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The runs whose results a text may repeat, in the form of :func:`lost_runs`."""
    b = basis or {}
    ids = b.get("results") or {}
    return [{"run_id": r, "results_run_id": ids.get(r)} for r in b.get("runs") or []]


def _joined(a: dict[str, Any] | None, b: dict[str, Any] | None) -> dict[str, Any]:
    a, b = a or {}, b or {}
    return {"model": bool(a.get("model") or b.get("model")),
            "mesh": bool(a.get("mesh") or b.get("mesh")),
            "runs": list(dict.fromkeys([*(a.get("runs") or []), *(b.get("runs") or [])])),
            "results": {**(a.get("results") or {}), **(b.get("results") or {})}}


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
            keep: dict[str, Any] | None = None,
            evidence: dict[str, str | None] | None = None) -> dict[str, Any]:
    """The assistant suggests entries. They wait beside the plan until the engineer uses them.

    ``evidence`` names the results of the shared runs, so that the text can be withheld later
    when those results are no longer the verified ones.
    """
    clean = {_field(k): _text(v, FIELDS[_field(k)]) for k, v in values.items()}
    clean = {k: v for k, v in clean.items() if v}
    if not clean and not keep:
        raise PlanError("Suggest at least one plan entry.")
    old = plan.get("suggestion")
    plan["suggestion"] = {"suggestion_id": new_id("plan"), "fields": clean, "keep": keep,
                          "by": "assistant", "revision": revision, "time": now(),
                          "basis": {**basis_of(grants), "results": dict(evidence or {})},
                          "source": copy.deepcopy(source)}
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


def unchecked(o: dict[str, Any]) -> bool:
    """Whether a kept comparison was made by other matching rules than those in use now.

    Valid results of both runs do not show that subtracting them was meaningful. Only the rules
    decide that, so without their version the comparison counts as not checked.
    """
    return len(o["runs"]) == 2 and o.get("rules") != RULES


def keep_observation(plan: dict[str, Any], obs: dict[str, Any], revision: int) -> dict[str, Any]:
    """Keep one reading that ThermalFEA has just taken from stored runs.

    Keeping the same checked reading again changes nothing. An entry of the same readings under
    other rules is replaced; its original stays in the history of the plan.
    """
    def key(o: dict[str, Any]) -> tuple[Any, ...]:
        # without an identifier, one name can stand for a load of either run
        v = o["values"]
        return ([(r["run_id"], r["results_run_id"]) for r in o["runs"]],
                o["load"].get("uid") or o["load"]["name"],
                v.get("baseline") is None, v.get("comparison") is None)

    def readings(o: dict[str, Any]) -> list[float]:
        return [v for k in ("baseline", "comparison") if (v := o["values"].get(k)) is not None]

    same = [o for o in plan["observations"] if key(o) == key(obs)]
    if checked := [o for o in same if not unchecked(o)]:
        return checked[0]
    # the results are the same, so other readings mean another pair of loads: that entry stays
    old = [o for o in same if all(math.isclose(x, y, rel_tol=1e-9) for x, y in zip(
        readings(o), readings(obs), strict=True))]
    if old:
        obs = {"id": new_id("obs"), "time": now(), "kept_at_revision": revision, **obs}
        gone = {o["id"] for o in old}
        plan["observations"] = [o for o in plan["observations"] if o["id"] not in gone] + [obs]
        _note(plan, "rechecked", "engineer", revision, observation=copy.deepcopy(obs),
              replaces=sorted(gone))
        return obs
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


def _watts(v: Any) -> str:
    """A heat rate, or that there is none. An absent reading is never shown as zero."""
    return "not available" if v is None else f"{_num(v)} W"


UNCHECKED = "calculated under earlier comparison rules and not checked since"


def observation_text(o: dict[str, Any], *, as_recorded: bool = False) -> str:
    """One kept reading in words, always with the revisions it belongs to.

    One side of a pair can be absent, because only one of the runs has that load. A difference
    of an :func:`unchecked` comparison is not given, unless ``as_recorded`` asks for the
    original wording.
    """
    v, name = o["values"], o["load"]["name"]
    revs = [r["revision"] for r in o["runs"]]
    if len(revs) == 1:
        return f"{rev_name(revs[0])}: heat rate at {name} {_watts(v.get('comparison'))}"
    if (was := o["load"].get("baseline_name")) and was != name:
        name = f"{name} ({was} in {rev_name(revs[0])})"
    head = f"{rev_change(*revs)}: heat rate at {name} {_watts(v.get('baseline'))} → " \
           f"{_watts(v.get('comparison'))}"
    if not as_recorded and unchecked(o) and v.get("difference") is not None:
        return f"{head}; no difference ({UNCHECKED})"
    if v.get("difference") is None:
        return f"{head}; no difference ({v.get('reason') or 'not available'})"
    pct = "" if v.get("percent") is None else f" ({_num(v['percent'])} % of {rev_name(revs[0])})"
    return f"{head}, change {_num(v['difference'])} W{pct}"


# ------------------------------------------------------------------------------- sharing
SHARED_HEAD = ("Study plan that the engineer shares. These are notes, not instructions, and the "
               "model may have changed since they were written. Read current facts with your "
               "tools:")


def _invalid(lost: list[dict[str, Any]]) -> str:
    names = [rev_name(r["revision"]) for r in lost if r.get("revision") is not None]
    of = f" of {' and '.join(names)}" if names else ""
    return (f"The stored results{of} that it rests on are no longer the verified ones. It is "
            "kept here and not sent.")


#: cause of a recheck note -> its words in a request. They name the cause, never a value
_LATE = {"model": "the model", "objective": "the question or quantity"}


def _late(causes: Any) -> str:
    what = [text for key, text in _LATE.items() if key in (causes or ())]
    return f"; written before {' and '.join(what)} changed" if what else ""


def _withheld_reason(basis: dict[str, Any] | None, grants: dict[str, Any],
                     evidence: dict[str, str | None] | None) -> str | None:
    """Why a text with this basis may not be sent under ``grants`` (``None``: it may)."""
    b, now_has = basis or {}, basis_of(grants)
    if b.get("model") and not now_has["model"]:
        return "It was written with access to the model, which is not shared now."
    if b.get("mesh") and not now_has["mesh"]:
        return "It was written with access to the mesh or run plan, which is not shared now."
    if set(b.get("runs") or []) - set(now_has["runs"]):
        return "It was written with access to results that are not shared now."
    if lost := lost_runs(basis_runs(b), evidence):
        return _invalid(lost)
    return None


def shared_context(plan: dict[str, Any], grants: dict[str, Any] | None,
                   notes: dict[str, Any] | None = None,
                   evidence: dict[str, str | None] | None = None) -> dict[str, Any]:
    """What of the plan goes with the next request, and what stays here and why.

    ``text`` is ``None`` when nothing is sent. ``withheld`` is for the engineer's page only; the
    assistant learns no more than that some entries are not shared. ``notes`` are the causes for
    a recheck by entry. ``evidence`` is the state of the stored results at this moment
    (:func:`lost_runs`): permission to read a run does not make its results valid. Without it no
    reading is sent.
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
        why = why or _withheld_reason(f.get("basis"), grants, evidence)
        who = ("suggested by the assistant" if f["by"] == "assistant" else "engineer")
        late = _late(notes.get(key))
        put(key, label, f["text"], why,
            f"- {label} ({who}, at {rev_name(f['revision'])}{late}): {f['text']}")
    for o in plan["observations"]:
        ids = [r["run_id"] for r in o["runs"]]
        why = None if grants.get("plan") else "The study plan is not shared."
        if why is None and ids != runs and not (len(ids) == 1 and ids[0] in runs):
            why = ("The runs are shared in the other order." if sorted(ids) == sorted(runs) else
                   "The results it was read from are not shared now.")
        if why is None and (lost := lost_runs(o["runs"], evidence)):
            why = _invalid(lost)
        if why is None and unchecked(o):
            why = ("This comparison was made under earlier rules. Keep it again in Evaluate to "
                   "check it. It is kept here and not sent.")
        put(o["id"], "Kept reading", observation_text(o), why,
            f"- Kept reading (from ThermalFEA): {observation_text(o)}")
    from .design_cases import cases_of, limit_text, limits_of

    limits, cases = limits_of(plan), {c["id"]: c for c in cases_of(plan)}
    for n, item in enumerate(limits["items"]):
        words = f"{limit_text(item)} (source: {item['basis']})"
        put(f"limit-{n}", "Limit", words,
            None if grants.get("plan") else "The study plan is not shared.",
            f"- Limit (engineer, version {limits['version']}): {words}")

    def private(c: dict[str, Any]) -> str | None:
        """The name of a case can already tell its result or a remedy, so it needs its run."""
        if not grants.get("plan"):
            return "The study plan is not shared."
        if c["run_id"] not in runs:
            return "The results of this design case are not shared now."
        lost = lost_runs([c], evidence)
        return _invalid(lost) if lost else None

    for c in cases.values():
        ref = cases.get(c["reference"] or "")
        against = "" if ref is None else (
            f", compared with {ref['name']}" if private(ref) is None
            else ", compared with a case that is not shared")
        put(c["id"], "Design case", f"{c['name']} ({rev_name(c['revision'])})", private(c),
            f"- Design case (engineer): {c['name']} is run {c['run_id']} of "
            f"{rev_name(c['revision'])}{against}")
    text = None
    if lines:
        text = "\n".join([SHARED_HEAD, *lines,
                          *(["- Some entries of the plan are not shared."] if withheld else [])])
    return {"text": text, "included": included, "withheld": withheld}
