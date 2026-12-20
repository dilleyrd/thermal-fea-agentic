"""2C.2A.2 Check 5 (part 2): evidence traceability and visibility per call.

An inspection record can exist locally while its payload is absent from a later call. Each
request record states which recorded results it carries (current question, supplied earlier
results) and which it does not (with the reason, or ``unknown``). Compared against the
recorded provider bodies. Viewing records never calls a provider. Offline only.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from test_workbench_2c2a_context import EX
from wb2c2a import RecordingTransport, answer, import_controller, share_approve, tool_call, tools

from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_context import BLOCK_HEADER
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
    validate_markdown_correspondence,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def snap(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return export_model_file_snapshot(
        EX.write_examples(tmp_path_factory.mktemp("ev") / "ex")["model"])


Q1 = [tools(tool_call("a", "inspect_object", {"name": "Die attach"})),
      answer("The die attach conductance is in inspection-1.")]
Q2 = [tools(tool_call("b", "list_objects", {"kind": "part", "limit": 2})),
      answer("Q2 relies on inspection-1 and inspection-2.")]


def _run(tmp: Path, snap: dict[str, Any], *, select: bool = False,
         **settings: Any) -> tuple[Any, str, RecordingTransport, dict[str, Any]]:
    t = RecordingTransport([*copy.deepcopy(Q1), *copy.deepcopy(Q2)])
    ctrl, h, _ = import_controller(tmp, snap, t, approve=False, **settings)
    conv = share_approve(ctrl, h)["conversation_id"]
    st, r1 = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q1", question="Q1?")
    assert r1["status"] == "answer_ready", r1
    if select:
        st, _ = ctrl.select_evidence({"conversation_id": conv, "inspection_id": "inspection-1",
                                      "include": True})
        assert st == 200
    st, r2 = ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id="q2", question="Q2?")
    assert r2["status"] == "answer_ready", r2
    st, exp = ctrl.export_investigation(conversation_id=conv, fmt="json")
    return ctrl, conv, t, exp["export"]


def _vis(doc: dict[str, Any], qid: str, call: int) -> dict[str, Any]:
    q = next(q for q in doc["questions"] if q["question_id"] == qid)
    return next(r for r in q["requests"] if r["invocation_index"] == call)["evidence_visibility"]


def _tool_payload_ids(body: dict[str, Any]) -> set[str]:
    ids = set()
    for m in body["messages"]:
        c = str(m.get("content") or "")
        if m["role"] == "tool":
            ids.add(json.loads(c).get("inspection_id"))
        if m["role"] == "user" and c.startswith(BLOCK_HEADER):
            for r in json.loads(c.split("\n", 1)[1]).get("prior_inspection_results",
                                                         {}).get("records", []):
                ids.add(r["inspection_id"])
    return ids - {None}


def test_default_policy_excludes_payload_although_the_answer_mentions_its_id(
    tmp_path: Path, snap: dict[str, Any],
) -> None:
    ctrl, conv, t, doc = _run(tmp_path, snap)
    assert validate_investigation_export(doc) == []
    v = _vis(doc, "q2", 1)
    assert v["supplied_prior"] == [] and v["current_turn"] == []
    assert v["excluded_prior"] == [{"reason": "policy_calculation_summaries",
                                    "ids": ["inspection-1"]}]
    body = t.bodies[2]  # q2, call 1
    history = [m["content"] for m in body["messages"] if m["role"] == "assistant"]
    assert any("inspection-1" in h for h in history)  # mentioned in text ...
    assert _tool_payload_ids(body) == set()  # ... but its payload is not in the request
    assert any(i["inspection_id"] == "inspection-1" for i in doc["inspections"])  # local record
    # The follow-up call of q2 carries q2's own result as current-turn evidence.
    v2 = _vis(doc, "q2", 2)
    assert v2["current_turn"] == ["inspection-2"]
    assert _tool_payload_ids(t.bodies[3]) == {"inspection-2"}
    ins = {i["inspection_id"]: i for i in doc["inspections"]}
    assert ins["inspection-2"]["source_invocation_index"] == 1
    assert ins["inspection-1"]["source"]["snapshot_id"] == doc["source"]["snapshot_id"]
    md = render_investigation_markdown(doc)
    assert "Earlier results recorded locally, not sent (policy_calculation_summaries): " \
           "`inspection-1`" in md
    assert validate_markdown_correspondence(doc, md) == []


@pytest.mark.parametrize("mode", ["selected", "all_compatible"])
def test_selected_and_all_results_are_supplied_and_match_the_body(
    tmp_path: Path, snap: dict[str, Any], mode: str,
) -> None:
    _ctrl, _conv, t, doc = _run(tmp_path, snap, select=mode == "selected",
                                prior_tool_information=mode)
    v = _vis(doc, "q2", 1)
    assert v["supplied_prior"] == ["inspection-1"]
    assert v["excluded_prior"] == []
    assert _tool_payload_ids(t.bodies[2]) == {"inspection-1"}  # exactly what the record says
    assert validate_investigation_export(doc) == []


def test_same_number_ids_in_separate_conversations_stay_separate(
    tmp_path: Path, snap: dict[str, Any],
) -> None:
    _c1, conv1, _t1, doc1 = _run(tmp_path / "a", snap)
    _c2, conv2, _t2, doc2 = _run(tmp_path / "b", snap)
    assert conv1 != conv2
    for doc, conv in ((doc1, conv1), (doc2, conv2)):
        ins = {i["inspection_id"]: i for i in doc["inspections"]}
        assert doc["export"]["conversation_id"] == conv
        assert ins["inspection-1"]["source_question_id"] == "q1"  # resolved within its own


def test_missing_link_and_older_exports(tmp_path: Path, snap: dict[str, Any]) -> None:
    _ctrl, _conv, _t, doc = _run(tmp_path, snap)
    bad = copy.deepcopy(doc)
    _vis(bad, "q2", 1)["excluded_prior"][0]["ids"].append("inspection-99")
    errs = validate_investigation_export(bad)
    assert any("inspection-99" in e for e in errs)
    wrong = copy.deepcopy(doc)
    _vis(wrong, "q2", 2)["current_turn"] = ["inspection-1"]  # belongs to q1
    assert any("belongs to another question" in e for e in validate_investigation_export(wrong))
    old = copy.deepcopy(doc)  # a 2C.2A.1 export: no visibility, no invocation link
    for q in old["questions"]:
        for r in q["requests"]:
            r.pop("evidence_visibility", None)
    for i in old["inspections"]:
        i.pop("source_invocation_index", None)
    assert validate_investigation_export(old) == []
    assert "Evidence visibility: not recorded (record predates 2C.2A.2)" in \
        render_investigation_markdown(old)


def test_viewing_records_makes_no_calls(tmp_path: Path, snap: dict[str, Any]) -> None:
    ctrl, conv, t, _doc = _run(tmp_path, snap)
    n = len(t.bodies)
    for rid in ("q1", "q2"):
        st, rec = ctrl.request_records({"conversation_id": conv, "request_id": rid})
        assert st == 200
    ctrl.export_investigation(conversation_id=conv, fmt="both")
    ctrl.preview_context(conversation_id=conv, snapshot_handle=ctrl._conv.snapshot_handle)  # noqa: SLF001
    assert len(t.bodies) == n
