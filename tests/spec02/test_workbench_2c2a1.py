"""Offline acceptance checks for 2C.2A.1: Investigations on the loaded source (Checks 1-3).

Everything runs against disposable copies, temporary stores and a recording transport. No
key is checked and no network is used. The two owner question sets in ``golden/`` are test
inputs only: their text is sent literally and nothing about the test reaches the provider.
Assertions concern application fidelity (what was sent, bound, recorded and packaged),
never whether a reply is right.
"""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from wb2c2a import (
    FAKE_KEY,
    MODEL,
    RecordingTransport,
    answer,
    pump_snapshot,
    share_approve,
    tool_call,
    tools,
)
from workbench_fakes import MODEL_B

from thermalfea import api
from thermalfea.study import open_study
from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.workbench import export_sample_snapshot, export_study_snapshot
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_live import (
    WALL_SYSTEM_PROMPT,
    LiveWorkbenchController,
    SnapshotCache,
)
from thermalfea.study.workbench_runner import RunnerService
from thermalfea.study.workbench_suites import (
    SuiteStore,
    SuiteValidationError,
    export_suite_document,
    load_builtin_suites,
    validate_suite,
)

GOLDEN = Path(__file__).parent / "golden"
OWNER_FILES = ("pump-behavior-12.json", "pump-original-7.json")
REPO = Path(__file__).resolve().parents[2]
INSPECTION_TOOLS = ["inspect_model", "list_objects", "inspect_object", "trace_connections"]

CANARY_DIR = "CANARYDIR-2c2a1-77aa"
CANARY_FILE = "CANARYFILE-2c2a1-88bb"
CANARY_MODEL = "CANARYMODEL-2c2a1-99cc"
CANARY_OBJECTIVE = "CANARYOBJECTIVE-2c2a1-00dd"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.fixture(scope="module")
def pump(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return pump_snapshot(tmp_path_factory.mktemp("pump"))


def owner_suite(name: str) -> dict[str, Any]:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def changed_copy(snap: dict[str, Any]) -> dict[str, Any]:
    """The pump as if its file were edited: a stored conductivity and the physical digest."""
    out = copy.deepcopy(snap)
    out["inspection"]["materials"][0]["k"]["value"] += 1.0
    out["meta"]["physical_digest"] = "0" * 64
    return out


class Env:
    """Manual controller with a loaded import plus an Investigation runner beside it."""

    def __init__(self, tmp: Path, snap: dict[str, Any], transport: Any,
                 runner_transport: Any = None) -> None:
        self.tmp = tmp
        self.cache = SnapshotCache()
        self.handle = self.cache.put(snap)
        self.transport = transport
        self.ctrl = LiveWorkbenchController(
            OpenRouterConfig(api_key=FAKE_KEY, model=MODEL), self.cache, transport=transport,
            profile_store_path=tmp / "profiles.json")
        self.suites = SuiteStore(tmp / "suites.json")
        self.svc = RunnerService(
            manual=self.ctrl, suite_store=self.suites, profile_store=self.ctrl.profile_store,
            output_root=tmp / "out", snapshot_provider=export_sample_snapshot,
            transport=runner_transport or transport, timeout_s=5.0, static_root=tmp / "web")

    def profile(self, name: str, model: str = MODEL, **settings: Any) -> dict[str, Any]:
        p = self.ctrl.profile_store.create_profile(name=name,
                                                   settings={"model": model, **settings})
        return {"kind": "saved", "profile_id": p["profile_id"], "revision": p["revision"],
                "settings_fingerprint": p["settings_fingerprint"]}

    def save(self, raw: dict[str, Any]) -> dict[str, Any]:
        return self.suites.save(raw, expected_revision=None)

    def plan(self, suite: dict[str, Any], profiles: list[dict[str, Any]],
             **kw: Any) -> tuple[int, dict[str, Any]]:
        body = {"suite_id": suite["suite_id"], "suite_revision": suite["revision"],
                "profiles": profiles, "snapshot_handle": self.handle, **kw}
        return self.svc.make_plan(body)

    def start(self, plan: dict[str, Any], **kw: Any) -> tuple[int, dict[str, Any]]:
        return self.svc.start({"plan_id": plan["plan_id"],
                               "plan_fingerprint": plan["plan_fingerprint"], **kw})

    def run(self, plan: dict[str, Any]) -> dict[str, Any]:
        st, res = self.start(plan, approve_sharing=True)
        assert st == 200, res
        return self.wait(res["run"]["run_id"])

    def wait(self, run_id: str, timeout: float = 60.0) -> dict[str, Any]:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            _, s = self.svc.status({"run_id": run_id})
            if s["run"]["state"] != "running" and s["run"]["package"]["status"] != "pending":
                return s["run"]
            time.sleep(0.02)
        raise AssertionError("run did not finish")

    def zip(self, run_id: str) -> zipfile.ZipFile:
        st, data, _name = self.svc.download({"run_id": run_id})
        assert st == 200
        return zipfile.ZipFile(io.BytesIO(data))


def wall_free(body: dict[str, Any]) -> bool:
    blob = json.dumps(body, ensure_ascii=False)
    names = [t["function"]["name"] for t in body.get("tools", [])]
    return (names == INSPECTION_TOOLS and "inspect_wall" not in blob
            and "Active wall" not in blob and WALL_SYSTEM_PROMPT[:80] not in blob)


# ---------------------------------------------------------------------------
# Check 1: source fidelity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fname", OWNER_FILES)
def test_check1_owner_suites_round_trip_literally(tmp_path: Path, fname: str) -> None:
    raw = owner_suite(fname)
    assert export_suite_document(validate_suite(raw)) == raw
    store = SuiteStore(tmp_path / "suites.json")
    saved = store.save(raw, expected_revision=None)
    reopened = SuiteStore(tmp_path / "suites.json").get(raw["suite_id"])
    assert reopened is not None and reopened["fingerprint"] == saved["fingerprint"]
    assert export_suite_document(reopened) == raw  # IDs, order, punctuation, whitespace
    assert [p["text"] for p in reopened["prompts"]] == [p["text"] for p in raw["prompts"]]


def test_check1_selector_rules_and_sample_shape_unchanged() -> None:
    base = owner_suite("pump-original-7.json")
    for bad in ({"kind": "loaded", "sample_key": "wall"}, {"kind": "loaded", "path": "x"},
                {"kind": "import"}, {"kind": "loaded", "snapshot_id": "snap-1"}):
        with pytest.raises(SuiteValidationError):
            validate_suite({**base, "source": bad})
    refd = copy.deepcopy(base)
    refd["prompts"][0]["references"] = ["0d4a1599ffb853359c67ee7b6df2c5ef"]
    with pytest.raises(SuiteValidationError, match="support none"):
        validate_suite(refd)
    # Built-in sample suites keep their document shape and content fingerprints.
    for s in load_builtin_suites():
        assert s["source"]["kind"] == "sample" and set(s["source"]) == {"kind", "sample_key"}
    # Fingerprints computed with the 69d7f7f module (before 2C.2A.1).
    now = {s["suite_id"]: s["fingerprint"] for s in load_builtin_suites()}
    assert now == json.loads((GOLDEN / "builtin_suite_fingerprints_69d7f7f.json")
                              .read_text(encoding="utf-8"))


def test_check1_pump_tfea_run_is_literal_bound_and_wall_free(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport(default=answer("Recorded."))
    env = Env(tmp_path, pump, t)
    raw = owner_suite("pump-behavior-12.json")
    suite = env.save(raw)
    st, res = env.plan(suite, [env.profile("A")])
    assert st == 200, res
    plan = res["plan"]
    src = plan["source"]
    assert src["kind"] == "loaded" and src["source_kind"] == "tfea" and src["revision"] is None
    assert src["snapshot_id"] == env.ctrl.snapshot_entry(env.handle).snapshot_id
    assert plan["sharing_review"]["source"]["local_label"] == "closure_steady.tfea"
    assert "closure_steady" not in json.dumps({k: v for k, v in plan.items()
                                               if k != "sharing_review"})
    run = env.run(plan)
    assert run["state"] == "completed" and run["counts"]["completed"] == 12
    assert len(t.bodies) == 12 and all(wall_free(b) for b in t.bodies)
    for body, p in zip(t.bodies, raw["prompts"], strict=True):
        user = body["messages"][-1]["content"]
        assert user.endswith("Engineer question: " + p["text"])
        assert f"snapshot {src['snapshot_id']}" in user
    zf = env.zip(run["run_id"])
    rid = run["run_id"]
    prompts = json.loads(zf.read(f"{rid}/prompts.json"))
    assert [p["text"] for p in prompts["prompts"]] == [p["text"] for p in raw["prompts"]]
    manifest = json.loads(zf.read(f"{rid}/manifest.json"))
    assert manifest["source"] == src and manifest["package"]["status"] == "complete"
    assert manifest["tool_catalog_sha256"] == plan["tool_catalog_sha256"]
    doc = json.loads(zf.read(f"{rid}/runs/p001/r001/investigation.json"))
    assert validate_investigation_export(doc) == []
    assert doc["source"]["snapshot_id"] == src["snapshot_id"]
    assert doc["tool_catalogs"][0]["allowed_tools"] == sorted(INSPECTION_TOOLS)
    summary = zf.read(f"{rid}/execution-summary.md").decode("utf-8")
    assert f"loaded tfea snapshot {src['snapshot_id']}" in summary
    every = b"".join(zf.read(n) for n in zf.namelist()).decode("utf-8")
    for leak in ("closure_steady", str(tmp_path), FAKE_KEY, "Bearer"):
        assert leak not in every


def _canary_study(root: Path) -> Path:
    spec = importlib.util.spec_from_file_location(
        "wb2c2a1_examples", REPO / "examples" / "workbench_2c1" / "make_inspection_examples.py")
    assert spec and spec.loader
    ex = importlib.util.module_from_spec(spec)
    sys.modules["wb2c2a1_examples"] = ex
    spec.loader.exec_module(ex)
    d = root / CANARY_DIR
    d.mkdir(parents=True)
    model = ex.build_heat_spreader_model()
    model.name = CANARY_MODEL
    api.save(model, d / "unused.tfea")
    study = ex.build_heat_spreader_study(d / f"{CANARY_FILE}.tfstudy")
    st = open_study(study)
    try:
        st.call("set_objective", {"question": f"Objective {CANARY_OBJECTIVE}"})
    finally:
        st.close()
    return study


def test_check1_tfstudy_run_records_revision_and_leaks_nothing(tmp_path: Path) -> None:
    study = _canary_study(tmp_path)
    snap = export_study_snapshot(study)
    assert CANARY_OBJECTIVE in json.dumps(snap)  # really present locally
    t = RecordingTransport(default=answer("Recorded."))
    env = Env(tmp_path, snap, t)
    suite = env.save(owner_suite("pump-original-7.json"))  # portable question list
    st, res = env.plan(suite, [env.profile("A")])
    assert st == 200, res
    plan = res["plan"]
    assert plan["source"]["source_kind"] == "tfstudy"
    assert isinstance(plan["source"]["revision"], int)
    run = env.run(plan)
    assert run["counts"]["completed"] == 7 and all(wall_free(b) for b in t.bodies)
    assert f"study revision r{plan['source']['revision']}" in t.bodies[0]["messages"][-1][
        "content"]
    zf = env.zip(run["run_id"])
    every = b"".join(zf.read(n) for n in zf.namelist()).decode("utf-8")
    outbound = json.dumps(t.bodies, ensure_ascii=False)
    for canary in (CANARY_DIR, CANARY_FILE, CANARY_MODEL, CANARY_OBJECTIVE, FAKE_KEY,
                   str(tmp_path)):
        assert canary not in every and canary not in outbound


def test_check1_missing_or_wrong_source_blocks_and_walls_still_work(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport(default=answer())
    env = Env(tmp_path, export_sample_snapshot("wall"), t)  # a wall page, no import loaded
    suite = env.save(owner_suite("pump-behavior-12.json"))
    prof = env.profile("A")
    for extra in ({}, {"snapshot_handle": ""}, {"snapshot_handle": "nope"}):
        st, res = env.svc.make_plan({"suite_id": suite["suite_id"], "suite_revision": 1,
                                     "profiles": [prof], **extra})
        assert st == 409 and res["error_code"] == "source_unavailable"
        assert "never used in its place" in res["error"]
    st, res = env.plan(suite, [prof])  # the wall handle is not an import
    assert st == 409 and res["error_code"] == "source_unavailable"
    imp = env.cache.put(pump)
    st, res = env.plan(suite, [prof], snapshot_handle=imp, sample_key="wall")
    assert st == 400 and res["error_code"] == "source_mismatch"
    # Existing wall selection still plans, runs and exports.
    wall_suite = next(s for s in env.suites.list_suites() if s["suite_id"] == "historical")
    st, res = env.svc.make_plan({"suite_id": "historical",
                                 "suite_revision": wall_suite["revision"], "profiles": [prof]})
    assert st == 200 and res["plan"]["source"]["kind"] == "sample"
    run = env.run(res["plan"])
    assert run["state"] == "completed" and t.bodies
    assert all("inspect_wall" in json.dumps(b) for b in t.bodies)
    assert env.zip(run["run_id"]).namelist()


# ---------------------------------------------------------------------------
# Check 2: manual parity (application fidelity, never model correctness)
# ---------------------------------------------------------------------------

WRONG = "The casing conductivity is 19.4 W/(mÂ·K)."


def _parity_script() -> list[Any]:
    return [
        tools(tool_call("c1", "list_objects", {"kind": "materiel"})),  # rejected (enum)
        tools(tool_call("c2", "inspect_object", {"name": "casing", "kind": "part"})),
        answer(WRONG),  # intentionally wrong; must be preserved as received
        answer("Second reply."),
        answer("Third reply, after history."),
    ]


def test_check2_runner_bodies_equal_manual_bodies(tmp_path: Path, pump: dict[str, Any]) -> None:
    questions = ["What conductivity is assigned to the casing?", "And the liner?",
                 "Summarize what you said earlier."]
    manual_t = RecordingTransport(_parity_script())
    runner_t = RecordingTransport(_parity_script())
    env = Env(tmp_path, pump, manual_t, runner_transport=runner_t)
    sel = env.profile("Parity")
    st, res = env.ctrl.apply_profile(profile_id=sel["profile_id"],
                                     expected_profile_revision=sel["revision"],
                                     expected_settings_fingerprint=sel["settings_fingerprint"])
    assert st == 200, res
    cid = share_approve(env.ctrl, env.handle)["conversation_id"]
    for i, q in enumerate(questions):
        st, res = env.ctrl.ask(conversation_id=cid, snapshot_handle=env.handle,
                               request_id=f"manual-{i}", question=q)
        assert st == 200, res
    manual_q = len(env.ctrl._conv.questions)  # noqa: SLF001
    suite = env.save({"schema": "thermalfea-prompt-suite/1", "suite_id": "parity",
                      "name": "Parity", "source": {"kind": "loaded"},
                      "prompts": [{"id": f"P{i}", "text": q} for i, q in enumerate(questions)]})
    st, res = env.plan(suite, [sel])
    assert st == 200, res
    run = env.run(res["plan"])
    assert run["state"] == "completed"

    # Same snapshot, profile, questions and scripted replies: identical provider bodies
    # (instructions, schemas, message order and text, context, tool messages, settings).
    assert len(manual_t.bodies) == len(runner_t.bodies) == 5
    for m, r in zip(manual_t.bodies, runner_t.bodies, strict=True):
        assert json.dumps(m, sort_keys=True) == json.dumps(r, sort_keys=True)
    roles = [[x["role"] for x in b["messages"]] for b in runner_t.bodies]
    assert roles[1][-2:] == ["assistant", "tool"] and "tool" in roles[2]
    assert roles[4][:6] == ["system", "user", "assistant", "user", "assistant", "user"]
    for b in runner_t.bodies:  # no hidden hints, suite labels or scoring text
        blob = json.dumps(b, ensure_ascii=False)
        for marker in ("parity", "Parity", "suite", "expected", "score", "P0", "P1"):
            assert marker not in blob
    # The intentionally wrong answer is preserved exactly as received.
    doc = json.loads(env.zip(run["run_id"]).read(
        f"{run['run_id']}/runs/p001/r001/investigation.json"))
    first = doc["questions"][0]
    assert first["responses"][-1]["original"]["text"].startswith(WRONG)
    assert render_investigation_markdown(doc).count(WRONG) >= 1
    # The manual conversation is untouched by the run.
    assert env.ctrl._conv.conversation_id == cid  # noqa: SLF001
    assert len(env.ctrl._conv.questions) == manual_q  # noqa: SLF001


# ---------------------------------------------------------------------------
# Check 3: approval and isolation
# ---------------------------------------------------------------------------


def test_check3_no_call_before_approval_or_after_decline(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport(default=answer())
    env = Env(tmp_path, pump, t)
    suite = env.save(owner_suite("pump-original-7.json"))
    st, res = env.plan(suite, [env.profile("A")])
    plan = res["plan"]
    assert plan["requires_sharing_approval"] is True
    assert any("starts fresh" in w for w in plan["warnings"])
    for extra in ({}, {"approve_sharing": False}, {"approve_sharing": "yes"}):
        st, res = env.start(plan, **extra)
        assert st == 403 and res["error_code"] == "sharing_approval_required"
    assert t.bodies == [] and env.ctrl._conv is None  # noqa: SLF001
    # A saved suite conveys no authority: a fresh plan needs its own approval.
    st, res2 = env.plan(suite, [env.profile("B", MODEL_B)])
    st, res = env.start(res2["plan"])
    assert st == 403 and t.bodies == []


def test_check3_changed_source_after_review_blocks_start(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport(default=answer())
    env = Env(tmp_path, pump, t)
    suite = env.save(owner_suite("pump-original-7.json"))
    prof = env.profile("A")
    _, res = env.plan(suite, [prof])
    env.cache.put(changed_copy(pump))  # the owner reloads an edited file
    st, out = env.start(res["plan"], approve_sharing=True)
    assert st == 409 and out["error_code"] == "stale_plan" and t.bodies == []
    # Reviewing the new load works; it is bound to the new snapshot.
    latest = env.ctrl.latest_import_entry()
    st, res = env.plan(suite, [prof], snapshot_handle=latest.handle)
    assert st == 200 and res["plan"]["source"]["snapshot_id"] == latest.snapshot_id
    # An unchanged reload (same projection) does not invalidate the reviewed plan, and the
    # worker stays bound to the reviewed snapshot.
    env.cache.put(copy.deepcopy(changed_copy(pump)))
    run = env.run(res["plan"])
    assert run["state"] == "completed"
    assert all(f"snapshot {latest.snapshot_id}." in b["messages"][1]["content"]
               for b in t.bodies)


def test_check3_revocation_between_calls_stops_before_next_send(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    t = RecordingTransport(default=answer())
    env = Env(tmp_path, pump, t)
    suite = env.save(owner_suite("pump-behavior-12.json"))
    _, res = env.plan(suite, [env.profile("A")])

    def hook(run: Any, slot: Any) -> None:
        if slot.index == 3:
            run.worker.revoke()

    env.svc.dispatch_hook = hook
    run = env.run(res["plan"])
    assert len(t.bodies) == 2
    assert run["state"] == "halted" and run["reason"] == "sharing_revoked"
    assert run["counts"]["completed"] == 2 and run["counts"]["failed"] == 1
    assert run["counts"]["unattempted"] == 9
    doc = json.loads(env.zip(run["run_id"]).read(
        f"{run['run_id']}/runs/p001/r001/investigation.json"))
    assert [q["question_id"] for q in doc["questions"]] == [
        f"{run['run_id']}-s0001", f"{run['run_id']}-s0002"]


def test_check3_source_change_mid_question_blocks_the_continuation(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    env_holder: dict[str, Env] = {}

    def first(req: dict[str, Any]) -> Any:
        env_holder["env"].cache.put(changed_copy(pump))  # changed while the call runs
        return tools(tool_call("c1", "inspect_model", {}))

    t = RecordingTransport([first], default=answer())
    env = Env(tmp_path, pump, t)
    env_holder["env"] = env
    suite = env.save(owner_suite("pump-behavior-12.json"))
    _, res = env.plan(suite, [env.profile("A")])
    run = env.run(res["plan"])
    assert len(t.bodies) == 1  # the continuation after the tool result is never sent
    assert run["state"] == "halted" and run["reason"] == "source_changed"
    assert run["slots"][0]["termination"] == "source_changed"
    assert run["counts"]["completed"] == 0 and run["counts"]["unattempted"] == 11
    rec = env.svc.record({"run_id": run["run_id"], "slot": 1})[1]["record"]["question"]
    assert rec["requests"][-1]["state"] == "blocked_before_dispatch"  # recorded, never sent


@pytest.mark.parametrize("mode", ["continuous", "independent"])
def test_check3_two_profiles_isolated_from_each_other_and_manual_chat(
    tmp_path: Path, pump: dict[str, Any], mode: str
) -> None:
    def reply(req: dict[str, Any]) -> Any:
        return answer(f"reply-from-{req['model']}")

    t = RecordingTransport(default=reply)
    env = Env(tmp_path, pump, t)
    # Manual chat with its own approval and one exchange; it must stay untouched.
    cid = share_approve(env.ctrl, env.handle)["conversation_id"]
    env.ctrl.ask(conversation_id=cid, snapshot_handle=env.handle, request_id="manual-1",
                 question="Manual question MANUAL-ONLY-TEXT")
    manual_grant = env.ctrl._conv.grant.view()  # noqa: SLF001
    manual_profile = env.ctrl.active_profile_snapshot()
    n_manual = len(t.bodies)
    suite = env.save(owner_suite("pump-behavior-12.json"))
    _, res = env.plan(suite, [env.profile("A", MODEL), env.profile("B", MODEL_B)], mode=mode)
    plan = res["plan"]
    assert plan["counts"]["questions"] == 24
    assert plan["counts"]["conversations"] == (2 if mode == "continuous" else 24)
    run = env.run(plan)
    assert run["state"] == "completed" and run["counts"]["completed"] == 24
    bodies = t.bodies[n_manual:]
    assert len(bodies) == 24
    assert [b["model"] for b in bodies] == [MODEL] * 12 + [MODEL_B] * 12
    for b in bodies:
        blob = json.dumps(b, ensure_ascii=False)
        assert "MANUAL-ONLY-TEXT" not in blob
        other = MODEL_B if b["model"] == MODEL else MODEL
        assert f"reply-from-{other}" not in blob
    if mode == "continuous":
        assert [len(bodies[0]["messages"]), len(bodies[12]["messages"])] == [2, 2]
        assert len(bodies[11]["messages"]) == 2 + 2 * 11
    else:
        assert all(len(b["messages"]) == 2 for b in bodies)
    assert len({s["conversation_id"] for s in run["slots"]}) == plan["counts"]["conversations"]
    assert env.ctrl._conv.conversation_id == cid  # noqa: SLF001
    assert env.ctrl._conv.grant.view() == manual_grant  # noqa: SLF001
    assert env.ctrl.active_profile_snapshot() == manual_profile


def test_check3_stop_mid_run_prevents_any_later_dispatch(
    tmp_path: Path, pump: dict[str, Any]
) -> None:
    entered, release = threading.Event(), threading.Event()

    def held(req: dict[str, Any]) -> Any:
        entered.set()
        release.wait(10)
        return answer("held")

    t = RecordingTransport([answer(), answer(), held], default=answer())
    env = Env(tmp_path, pump, t)
    suite = env.save(owner_suite("pump-behavior-12.json"))
    _, res = env.plan(suite, [env.profile("A")])
    st, out = env.start(res["plan"], approve_sharing=True)
    assert st == 200
    rid = out["run"]["run_id"]
    assert entered.wait(10)
    env.svc.stop({"run_id": rid})
    release.set()
    run = env.wait(rid)
    time.sleep(0.2)
    assert len(t.bodies) == 3 and run["state"] == "stopped"
    assert run["counts"]["completed"] == 2 and run["counts"]["unattempted"] == 9
    assert env.ctrl.shared.gate.state() == {"holder": None, "reservation": None}
