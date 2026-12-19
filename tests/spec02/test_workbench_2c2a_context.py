"""2C.2A Checks 4 and 5: directory, retained information, sharing and reproducibility.

The same instructions and model are held fixed while one context control changes at a
time; the recorded outbound requests are compared. Expected objects come from the
example's construction (names) and the earlier tool results the model actually received.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from wb2c2a import (
    MODEL,
    RecordingTransport,
    answer,
    import_controller,
    pump_snapshot,
    share_approve,
    tool_call,
    tools,
)
from workbench_fakes import make_controller

from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_context import BLOCK_HEADER
from thermalfea.study.workbench_export import (
    validate_investigation_export,
    validate_markdown_correspondence,
)
from thermalfea.study.workbench_profiles import validate_profile_settings

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "wb2c2a_ex_c", REPO / "examples" / "workbench_2c1" / "make_inspection_examples.py")
assert _spec and _spec.loader
EX = importlib.util.module_from_spec(_spec)
sys.modules["wb2c2a_ex_c"] = EX
_spec.loader.exec_module(EX)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def snap(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    paths = EX.write_examples(tmp_path_factory.mktemp("ctx") / "ex")
    return export_model_file_snapshot(paths["model"])


def _ask(ctrl: Any, h: str, conv: str, rid: str, q: str, **kw: Any) -> tuple[int, dict]:
    return ctrl.ask(conversation_id=conv, snapshot_handle=h, request_id=rid, question=q, **kw)


def _blocks(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [json.loads(m["content"].split("\n", 1)[1]) for m in body["messages"]
            if m["role"] == "user" and m["content"].startswith(BLOCK_HEADER)]


Q1_SCRIPT = [
    tools(tool_call("a", "inspect_object", {"name": "Fin side convection"}),
          tool_call("b", "list_objects", {"kind": "part", "limit": 2})),
    answer("The fin block has convection on top."),  # the suppressed fact is not repeated
]


def _run_config(tmp: Path, snap: dict[str, Any], *, select: list[str] | None = None,
                **settings: Any) -> tuple[list[dict[str, Any]], Any, str, str]:
    t = RecordingTransport([*copy.deepcopy(Q1_SCRIPT), answer("Q2 answer.")])
    ctrl, h, _ = import_controller(tmp, snap, t, approve=False, **settings)
    conv = share_approve(ctrl, h)["conversation_id"]
    st, r1 = _ask(ctrl, h, conv, "q1", "What is on the fin block?")
    assert st == 200 and r1["status"] == "answer_ready", r1.get("error")
    for iid in select or []:
        st, _ = ctrl.select_evidence({"conversation_id": conv, "inspection_id": iid,
                                      "include": True})
        assert st == 200
    st, r2 = _ask(ctrl, h, conv, "q2", "Is anything on the fin side not applied?")
    assert st == 200, r2
    return t.bodies, ctrl, h, conv


# ------------------------------------------------------------------ Check 4


def test_five_configurations_change_only_the_intended_request_parts(
    tmp_path: Path, snap: dict[str, Any]
) -> None:
    runs = {
        "conversation_only": _run_config(tmp_path / "a", snap, prior_tool_information="none"),
        "calc_summaries": _run_config(tmp_path / "b", snap),
        "object_references": _run_config(tmp_path / "c", snap, object_directory="referenced",
                                         prior_tool_information="none"),
        "selected": _run_config(tmp_path / "d", snap, prior_tool_information="selected",
                                select=["inspection-1"]),
        "full_compatible": _run_config(tmp_path / "e", snap,
                                       prior_tool_information="all_compatible"),
    }
    import re

    def norm(body: dict[str, Any]) -> dict[str, Any]:  # each load has its own snapshot ID
        return json.loads(re.sub(r"snap-[0-9a-f]{12}", "snap-X", json.dumps(body)))

    q2 = {k: norm(v[0][2]) for k, v in runs.items()}  # request of q2, call 1
    base = q2["conversation_only"]
    # Same instructions, model and tools in every configuration.
    for body in q2.values():
        assert body["messages"][0] == base["messages"][0]
        assert body["tools"] == base["tools"] and body["model"] == MODEL
    # Conversation only retains q1's user text and visible reply, no block, no suppressed fact.
    assert [m["role"] for m in base["messages"]] == ["system", "user", "assistant", "user"]
    assert "suppressed" not in json.dumps(base["messages"][1:])
    # Imported sources have zero calculation summaries: identical request, shown honestly.
    assert q2["calc_summaries"]["messages"] == base["messages"]
    _, ctrl_b, h_b, conv_b = runs["calc_summaries"]
    st, prev = ctrl_b.preview_context(conversation_id=conv_b, snapshot_handle=h_b)
    assert prev["context_block"]["evidence"]["applicable_summaries"] == 0
    # Object references: a directory of the identities returned in q1, nothing else.
    (blk,) = _blocks(q2["object_references"])
    d = blk["object_directory"]
    assert d["mode"] == "referenced" and set(blk) == {"object_directory"}
    names = {e["name"] for e in d["entries"]}
    assert "Fin side convection" in names and len(d["entries"]) == 3  # 1 + 2 listed parts
    assert all(set(e) == {"id", "kind", "name"} for e in d["entries"])
    # Selected: exactly the chosen earlier result, labelled, cursor removed.
    (blk,) = _blocks(q2["selected"])
    recs = blk["prior_inspection_results"]["records"]
    assert [r["inspection_id"] for r in recs] == ["inspection-1"]
    assert "suppressed" in json.dumps(recs)
    # All compatible: every successful earlier inspection, partial page kept partial.
    (blk,) = _blocks(q2["full_compatible"])
    recs = blk["prior_inspection_results"]["records"]
    assert [r["inspection_id"] for r in recs] == ["inspection-1", "inspection-2"]
    assert recs[1]["complete"] is False and "next_cursor" not in recs[1]["result"]
    # The block sits right before the question and is not in the stored question text.
    for k in ("object_references", "selected", "full_compatible"):
        msgs = q2[k]["messages"]
        assert msgs[-2]["content"].startswith(BLOCK_HEADER)
        assert not msgs[-1]["content"].startswith(BLOCK_HEADER)


def test_blocks_never_accumulate_and_refs_survive_regardless_of_directory(
    tmp_path: Path, snap: dict[str, Any]
) -> None:
    t = RecordingTransport([*copy.deepcopy(Q1_SCRIPT), answer("2"), answer("3")])
    ctrl, h, _ = import_controller(tmp_path, snap, t, approve=False, object_directory="all",
                                   prior_tool_information="all_compatible")
    conv = share_approve(ctrl, h)["conversation_id"]
    parts = {o["name"]: o["id"] for o in snap["objects"] if o["group"] == "Parts"}
    assert _ask(ctrl, h, conv, "q1", "First?")[0] == 200
    st, _ = _ask(ctrl, h, conv, "q2", "Second?",
                 attached_object_ids=[parts["Fin block"], parts["Power die"]])
    assert st == 200
    assert _ask(ctrl, h, conv, "q3", "Third?")[0] == 200
    for body in t.bodies:
        assert len(_blocks(body)) == 1  # once per request, never replayed in history
    q2_user = t.bodies[2]["messages"][-1]["content"]
    assert q2_user.index("Fin block") < q2_user.index("Power die")  # explicit order kept
    d = _blocks(t.bodies[0])[0]["object_directory"]
    assert d["mode"] == "all" and d["count"] == len(d["entries"])
    kinds = [e["kind"] for e in d["entries"]]
    assert kinds == sorted(kinds, key=["part", "material", "contact", "shared_boundary",
                                       "condition", "exterior_segment", "named_region"].index)


def test_duplicate_names_stay_distinct_in_the_directory(tmp_path: Path) -> None:
    pump = pump_snapshot(tmp_path / "p")
    t = RecordingTransport([answer()])
    ctrl, h, _ = import_controller(tmp_path, pump, t, approve=False, object_directory="all")
    conv = share_approve(ctrl, h)["conversation_id"]
    assert _ask(ctrl, h, conv, "q1", "Overview?")[0] == 200
    entries = _blocks(t.bodies[0])[0]["object_directory"]["entries"]
    vf = [e for e in entries if e["name"] == "vertical_fit"]
    assert {e["kind"] for e in vf} == {"contact", "named_region"} and len(vf) == 2


def test_deselection_and_incompatible_selection_block_with_zero_calls(
    tmp_path: Path, snap: dict[str, Any]
) -> None:
    bodies, ctrl, h, conv = _run_config(tmp_path, snap, prior_tool_information="selected",
                                        select=["inspection-2"])
    assert _blocks(bodies[2])
    st, _ = ctrl.select_evidence({"conversation_id": conv, "inspection_id": "inspection-2",
                                  "include": False})
    n = len(bodies)
    ctrl._transport.script.append(answer("q3"))
    st, _ = _ask(ctrl, h, conv, "q3", "After removal?")
    assert st == 200 and not _blocks(bodies[n])
    # A selection whose source question falls outside the history window blocks the send.
    st, _ = ctrl.select_evidence({"conversation_id": conv, "inspection_id": "inspection-1",
                                  "include": True})
    st, res = ctrl.apply_profile(ad_hoc_name="narrow", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], history_mode="current_only"),
        conversation_id=conv)
    assert st == 200
    n = len(bodies)
    st, res = _ask(ctrl, h, conv, "q4", "Blocked?")
    assert st == 409 and res["error_code"] == "selection_unavailable"
    assert "inspection-1" in res["error"] and len(bodies) == n


def test_legacy_profiles_keep_defaults_and_wall_policy_rules(tmp_path: Path) -> None:
    legacy = {"model": MODEL, "history_mode": "full"}
    explicit = {**legacy, "object_directory": "off",
                "prior_tool_information": "calculation_summaries"}
    assert validate_profile_settings(legacy) == validate_profile_settings(explicit)
    assert "object_directory" not in validate_profile_settings(legacy)
    rv = validate_profile_settings({**legacy, "retain_prior_tool_payloads": True})
    assert "prior_tool_information" not in rv  # the legacy flag never maps onto the new one
    # Wall: calculation summaries are the existing default and can be turned off.
    calc = tool_call("w1", "compare_joint", {})
    t = RecordingTransport([tools(calc), answer("Q=333 W"), answer("again"), answer("x")])
    ctrl, _c, h = make_controller(tmp_path, t)
    st, auth = ctrl.authorize(h)
    conv = auth["conversation_id"]
    assert _ask(ctrl, h, conv, "q1", "Baseline?")[0] == 200
    assert _ask(ctrl, h, conv, "q2", "Again?")[0] == 200
    hist = t.bodies[2]["messages"][2]["content"]
    assert "[ThermalFEA live-calc-1" in hist
    ctrl.apply_profile(ad_hoc_name="none", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], prior_tool_information="none"),
        conversation_id=conv)
    assert _ask(ctrl, h, conv, "q3", "Third?")[0] == 200
    assert all("[ThermalFEA live-calc" not in m.get("content", "")
               for m in t.bodies[3]["messages"])
    ctrl.apply_profile(ad_hoc_name="dir", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], object_directory="all"),
        conversation_id=conv)
    n = len(t.bodies)
    st, res = _ask(ctrl, h, conv, "q4", "Directory?")
    assert st == 409 and res["error_code"] == "policy_unsupported_for_source"
    assert len(t.bodies) == n


# ------------------------------------------------------------------ Check 5


def test_policy_change_between_preview_and_approval_is_stale(tmp_path: Path,
                                                            snap: dict[str, Any]) -> None:
    t = RecordingTransport([answer()])
    ctrl, h, _ = import_controller(tmp_path, snap, t, approve=False)
    st, prev = ctrl.share_preview({"snapshot_handle": h})
    assert "context_disclosure" in prev and prev["context_policy"]["object_directory"] == "off"
    ctrl.apply_profile(ad_hoc_name="wider", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], object_directory="all"))
    st, res = ctrl.share_approve({"review_id": prev["review_id"], "model": MODEL,
                                  "projection_digest": prev["scope"]["projection_digest"]})
    assert st == 409 and res["error_code"] == "review_stale" and t.bodies == []


def test_widen_after_approval_needs_review_narrowing_does_not(tmp_path: Path,
                                                             snap: dict[str, Any]) -> None:
    t = RecordingTransport([answer("1"), answer("2"), answer("3"), answer("4")])
    ctrl, h, _ = import_controller(tmp_path, snap, t, approve=False,
                                   object_directory="referenced")
    conv = share_approve(ctrl, h)["conversation_id"]
    assert _ask(ctrl, h, conv, "q1", "One?")[0] == 200
    before = copy.deepcopy(ctrl.active_profile_snapshot()["settings"])
    st, res = ctrl.apply_profile(ad_hoc_name="wide", ad_hoc_settings=dict(
        before, object_directory="all"), conversation_id=conv)
    assert res["transition"]["sharing_scope_outcome"] == "sharing_renewal_required"
    n = len(t.bodies)
    st, res = _ask(ctrl, h, conv, "q2", "Two?")
    assert st == 403 and res["error_code"] == "sharing_policy_changed" and len(t.bodies) == n
    # Renewal approves the wider policy; ordinary growth then needs no further review.
    share_approve(ctrl, h, conversation_id=conv)
    assert _ask(ctrl, h, conv, "q3", "Three?")[0] == 200
    st, res = ctrl.apply_profile(ad_hoc_name="narrow", ad_hoc_settings=dict(
        before, object_directory="off"), conversation_id=conv)
    assert res["transition"].get("sharing_scope_outcome") != "sharing_renewal_required"
    assert _ask(ctrl, h, conv, "q4", "Four?")[0] == 200
    st, status = 200, ctrl.status_payload("tok")
    assert status["sharing"]["context_policy"]["object_directory"] == "all"
    # q1 had no eligible identities (not sent), q3 sent "all", q4 is Off.
    assert status["sharing"]["sent_categories"]["object_directory"] == 1


def test_exports_evidence_links_and_corruption(tmp_path: Path, snap: dict[str, Any]) -> None:
    t = RecordingTransport([
        *copy.deepcopy(Q1_SCRIPT),
        tools(tool_call("f1", "inspect_object", {"name": "Nope"})),
        tools(tool_call("f2", "inspect_object", {"name": "Nope"})),
        tools(tool_call("f3", "inspect_object", {"name": "Nope"})),
    ])
    ctrl, h, conv = import_controller(tmp_path, snap, t)
    assert _ask(ctrl, h, conv, "q1", "Inspect?")[1]["status"] == "answer_ready"
    st, r2 = _ask(ctrl, h, conv, "q2", "Fail?")
    assert r2["termination"] == "repeated_failure_guard"
    st, doc = ctrl.export_investigation(conversation_id=conv, fmt="both")
    ex, md = doc["export"], doc["markdown"]
    assert validate_investigation_export(ex) == []
    assert validate_markdown_correspondence(ex, md) == []
    ev = ex["evidence_summary"]
    assert ev["inspections"]["count"] == 2 and ev["calculations"]["count"] == 0
    assert ex["solver_execution"]["analytical"] == "none"
    assert ex["environment"]["solver_backend"].startswith("none")
    assert ex["build"]["commit"] is None or len(ex["build"]["commit"]) == 40
    reqs = [rq["request_record_id"] for q in ex["questions"] for rq in q["requests"]]
    assert reqs == sorted(reqs, key=lambda x: (x.split(":")[0], int(x.rsplit("-", 1)[1])))
    bad = copy.deepcopy(ex)
    bad["questions"][0]["requests"][0]["messages"][1]["entry_id"] = "c-0000000000000000"
    assert any("not in request_content" in e for e in validate_investigation_export(bad))
    # Older export without request records stays valid.
    old = json.loads((REPO / "tests" / "spec02" / "golden" / "investigation_recovery.json")
                     .read_text(encoding="utf-8"))
    assert validate_investigation_export(old) == []
