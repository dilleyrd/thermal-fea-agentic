"""Kept comparisons that were made under earlier matching rules (C3, saved entries).

The studies are real. An entry of ``7d78412`` is made by taking the version of the rules out of
the stored plan and putting back the difference that the released program subtracted.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from test_workbench_3a1_assistant_scope import new_study
from test_workbench_3a_assistant import ask, serve, stop
from test_workbench_3b_assistant import session, state
from test_workbench_3e_live_findings import _runs
from test_workbench_3f_correction import BODY, _facts, _pick, _reopen, _stored
from test_workbench_3f_plan import _isolate_env, folder, plan  # noqa: F401
from wb2c2a import RecordingTransport, answer, tools
from workbench_fakes import tool_call

from thermalfea.study import investigation as inv
from thermalfea.study.comparison import RULES


def _released(doc: dict[str, Any]) -> dict[str, Any]:
    """The plan as 3F stored it: no version of the rules, and every pair subtracted."""
    doc = copy.deepcopy(doc)
    for o in [*doc["observations"], *(h["observation"] for h in doc["history"])]:
        v = o["values"]
        o.pop("rules")
        v.pop("reason_code")
        v["difference"] = v["comparison"] - v["baseline"]
        v["percent"], v["reason"] = 100 * v["difference"] / v["baseline"], None
    return doc


@pytest.fixture
def old(tmp_path: Any) -> Iterator[Any]:
    """A closed and reopened study with an unsupported Heater and a valid Sink comparison."""
    t = RecordingTransport(default=answer())
    server, c = serve(tmp_path, t)
    v, auth = new_study(c)
    r1, r2 = _runs(c, auth, BODY, [_pick(7, 3)])
    where, key = folder(c, auth), v["study"]["study_key"]
    for ids in ([r1, r2], [r2, r1]):
        for load in ("Heater", "Sink"):
            plan(c, auth, "keep", run_ids=ids, load=load)
    c.ok("/api/study/close", auth)
    doc = _released(_stored(where))
    (where / inv.FILE).write_text(json.dumps(doc), "utf-8")
    view, auth = _reopen(c, key)
    try:
        yield SimpleNamespace(c=c, t=t, auth=auth, runs=[r1, r2], where=where, doc=doc, view=view,
                              key=key, grants={"plan": True, "results": [r1, r2]})
    finally:
        stop(server)


def _changes(doc: dict[str, Any]) -> list[str]:
    """The changes of the stored entries as an earlier program wrote them."""
    return [inv.observation_text(o, as_recorded=True).split(", change ")[1]
            for o in doc["observations"]]


def _request(old: Any, qid: str, **grants: Any) -> str:
    old.t.bodies.clear()
    ask(old.c, *session(old.c, old.auth, **grants), qid, "Go on.")
    return json.dumps(old.t.bodies, ensure_ascii=False)


def _export(old: Any, fmt: str = "json") -> str:
    return old.c.ok("/api/study/history/export", {**old.auth, "format": fmt})["text"]


def test_an_unchecked_comparison_is_shown_without_its_change_and_not_sent(old: Any) -> None:
    changes = _changes(old.doc)
    rows = old.view["plan"]["observations"]
    assert len(rows) == 4 and all("no difference (calculated under earlier" in o["text"]
                                  and "Open in Evaluate" in o["note"] for o in rows)
    assert not any(x in json.dumps(old.view["plan"], ensure_ascii=False) for x in changes)
    assert _stored(old.where) == old.doc  # opening the study rewrote nothing
    preview = old.c.ok("/api/study/plan/context", {**old.auth, "grants": old.grants})["plan"]
    assert preview["text"] is None and len(preview["withheld"]) == 4
    assert sum("earlier rules" in w["reason"] for w in preview["withheld"]) == 2
    sent = _request(old, "q1", **old.grants)
    assert "Kept reading" not in sent and not any(x in sent for x in changes)
    # the history keeps the original words, as what was recorded and not as a verified reading
    events = [e for e in json.loads(_export(old))["events"] if e["title"] == "Kept a reading"]
    for e, change in zip(events, changes, strict=True):
        d = e["details"]
        assert change not in d["reading"] and change in d["originally_recorded"]
        assert d["label"] == "unknown" and "not checked since" in d["problems"][0]
        assert d["recorded_values"]["difference"] is not None and "values" not in d
    assert "**Originally recorded**" in _export(old, "markdown")


def test_keep_again_checks_the_entry_and_the_original_stays_traceable(old: Any) -> None:
    c, auth, ids = old.c, old.auth, old.runs
    before = _facts(old.where)
    for load in ("Heater", "Sink"):
        view = plan(c, auth, "keep", run_ids=ids, load=load, pair=[load, load])
    doc = _stored(old.where)
    assert len(doc["observations"]) == 4 and _facts(old.where) == before
    assert not state(c, auth)["assistant_scope"]["active"]  # nothing was allowed
    heater, sink = doc["observations"][-2:]
    assert heater["rules"] == sink["rules"] == RULES
    was = {o["load"]["name"]: o["values"] for o in old.doc["observations"][:2]}
    assert heater["values"]["difference"] is heater["values"]["percent"] is None
    assert heater["values"]["reason_code"] == "members_changed"
    for new, name in ((heater, "Heater"), (sink, "Sink")):
        assert [new["values"][k] for k in ("baseline", "comparison")] == [
            was[name][k] for k in ("baseline", "comparison")]
    assert sink["values"]["difference"] == was["Sink"]["difference"]
    assert view["observations"][-1]["note"] is None and ", change " in view["observations"][-1][
        "text"]
    # again: nothing is written a second time; the entries of the other order still wait
    for load in ("Heater", "Sink"):
        plan(c, auth, "keep", run_ids=ids, load=load)
    assert _stored(old.where) == doc
    assert sum(inv.unchecked(o) for o in doc["observations"]) == 2
    sent = _request(old, "q1", **old.grants)
    assert "other boundary segments" in sent and "heat rate at Sink" in sent
    changes = _changes(old.doc)
    assert changes[1] in sent and changes[0] not in sent
    assert "Kept reading" not in _request(old, "q2", plan=True)
    assert "Kept reading" not in _request(old, "q3", results=ids)
    assert "Kept reading" not in _request(old, "q4", plan=True, results=ids[::-1])
    # the original entries are untouched, and the check leads back to them
    assert doc["history"][:4] == old.doc["history"]
    events = {e["id"]: e for e in json.loads(_export(old))["events"]}
    again = [e for e in events.values() if e["title"] == "Checked a kept reading again"]
    assert len(again) == 2 and all(e["details"]["label"] == "verified from run" for e in again)
    first = [events[next(x for x in e["from"] if x.startswith("plan:"))] for e in again]
    assert all("later entry replaces it" in e["details"]["problems"][0] for e in first)


def test_a_checked_entry_survives_a_restart_and_damage_still_withholds_it(old: Any) -> None:
    c, auth, ids = old.c, old.auth, old.runs
    plan(c, auth, "keep", run_ids=ids, load="Sink")
    c.ok("/api/study/close", auth)
    view, old.auth = _reopen(c, old.key)
    row = view["plan"]["observations"][-1]
    assert row["note"] is None and "Sink" in row["text"] and ", change " in row["text"]
    handle, conv = session(c, old.auth, **old.grants)
    file = next((old.where / "runs" / ids[1]).rglob("*.h5"))
    file.write_bytes(file.read_bytes()[:1000])
    old.t.bodies.clear()
    status, out = c.post("/api/live/ask", {"conversation_id": conv, "snapshot_handle": handle,
                                           "request_id": "q1", "question": "Go on."})
    assert status == 403 and out["error_code"] == "engineering_scope_expired" and not old.t.bodies
    rows = state(c, old.auth)["plan"]["observations"]
    assert all("no longer pass verification" in o["note"] for o in rows)
    status, out = c.post("/api/study/plan", {**old.auth, "action": "keep", "run_ids": ids,
                                             "load": "Heater"})
    assert status == 422 and sum(map(inv.unchecked, _stored(old.where)["observations"])) == 3


def test_a_suggestion_to_keep_checks_the_old_entry_too(old: Any) -> None:
    c, t, auth = old.c, old.t, old.auth
    t.script = [tools(tool_call("s", "suggest_plan", {"keep_loads": ["Heater"]})), answer()]
    ask(c, *session(c, auth, results=old.runs), "q1", "Keep it?")
    s = state(c, auth)["plan"]["suggestion"]
    view = plan(c, auth, "use", suggestion_id=s["suggestion_id"])
    assert len(view["observations"]) == 4
    assert "other boundary segments" in view["observations"][-1]["text"]


def _entry(name: str, a: float | None, b: float | None, *, uid: str | None = None,
           rules: int | None = RULES) -> dict[str, Any]:
    d = None if a is None or b is None else b - a
    return {"runs": [{"run_id": "r1", "revision": 1, "results_run_id": "x"},
                     {"run_id": "r2", "revision": 2, "results_run_id": "y"}],
            "load": {"name": name, "uid": uid}, **({"rules": rules} if rules else {}),
            "values": {"baseline": a, "comparison": b, "difference": d, "percent": None,
                       "reason": None if d is not None else "one side"}}


def test_an_entry_of_another_pair_of_loads_is_not_replaced() -> None:
    """Without an identifier one name can stand for two pairs. The old one stays, marked."""
    p = inv.empty()
    first = inv.keep_observation(p, _entry("Hot side", 13.0, 13.0, rules=None), 2)
    second = inv.keep_observation(p, _entry("Hot side", -13.0, -13.0), 2)
    assert [o["id"] for o in p["observations"]] == [first["id"], second["id"]]
    assert inv.unchecked(first) and not inv.unchecked(second)
    assert inv.keep_observation(p, _entry("Hot side", -13.0, -13.0), 2) is second
    # rules of a later program are not the rules in use either
    assert inv.unchecked(_entry("Hot side", 1.0, 2.0, rules=RULES + 1))


def test_one_sided_and_single_run_entries() -> None:
    p = inv.empty()
    old = inv.keep_observation(p, _entry("Vent", None, -43.0, rules=None), 2)
    assert "not available → −43 W; no difference (one side)" in inv.observation_text(old)
    new = inv.keep_observation(p, _entry("Vent", None, -43.0), 2)
    assert p["observations"] == [new] and p["history"][-1]["replaces"] == [old["id"]]
    single = _entry("Vent", None, -43.0, rules=None)
    single["runs"] = single["runs"][1:]
    assert not inv.unchecked(single)
