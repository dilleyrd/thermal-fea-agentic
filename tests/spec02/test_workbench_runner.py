"""Offline acceptance tests for the 2C.0.3 Automated Investigation Runner (Checks 1-5).

Every test uses a recording fake transport, a temporary profile store, suite store and
output root. Nothing contacts OpenRouter, validates a key or spends money. Assertions are
about application behavior (what was sent, recorded and packaged), never answer quality.
"""

from __future__ import annotations

import io
import json
import threading
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
from workbench_fakes import (
    FAKE_KEY,
    MODEL,
    MODEL_B,
    RecordingTransport,
    make_controller,
    provider_body,
    tool_call,
)

from thermalfea.study.workbench import export_sample_snapshot
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
    validate_markdown_correspondence,
)
from thermalfea.study.workbench_live import (
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from thermalfea.study.workbench_runner import RunnerService, intent_counts
from thermalfea.study.workbench_suites import (
    SuiteConflictError,
    SuiteStore,
    SuiteValidationError,
    validate_suite,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


SNAP = export_sample_snapshot("wall")
OBJ = {o["name"]: o["id"] for o in SNAP["objects"]}
ANSWER = ({"content": "Q = 333.33 W.\n[[thermalfea-intent: answer]]"}, "stop")


class Env:
    def __init__(self, tmp: Path, transport: Any, *, clock: Any = None, writer: Any = None,
                 fixture: bool = False, ttl: float = 3600.0) -> None:
        self.tmp = tmp
        self.transport = transport
        if fixture:
            from thermalfea.study.workbench_live import LiveWorkbenchController, SnapshotCache

            cache = SnapshotCache()
            self.handle = cache.put(SNAP)
            self.ctrl = LiveWorkbenchController(make_offline_fixture_config(), cache,
                                                transport=transport,
                                                profile_store_path=tmp / "profiles.json")
        else:
            self.ctrl, _cache, self.handle = make_controller(tmp, transport)
        self.suites = SuiteStore(tmp / "suites.json")
        kw: dict[str, Any] = {}
        if clock is not None:
            kw["clock"] = clock
        if writer is not None:
            kw["file_writer"] = writer
        self.svc = RunnerService(
            manual=self.ctrl, suite_store=self.suites, profile_store=self.ctrl.profile_store,
            output_root=tmp / "out", snapshot_provider=lambda k: SNAP, transport=transport,
            timeout_s=5.0, static_root=tmp / "web", snapshot_ttl_s=ttl, **kw,
        )

    def profile(self, name: str, model: str, **settings: Any) -> dict[str, Any]:
        p = self.ctrl.profile_store.create_profile(name=name,
                                                   settings={"model": model, **settings})
        return {"kind": "saved", "profile_id": p["profile_id"], "revision": p["revision"],
                "settings_fingerprint": p["settings_fingerprint"]}

    def suite(self, prompts: list[dict[str, Any]], suite_id: str = "t-suite",
              name: str = "Test suite") -> dict[str, Any]:
        return self.suites.save({"schema": "thermalfea-prompt-suite/1", "suite_id": suite_id,
                                 "name": name, "source": {"kind": "sample", "sample_key": "wall"},
                                 "prompts": prompts}, expected_revision=None)

    def plan(self, suite: dict[str, Any], profiles: list[dict[str, Any]], **kw: Any):  # noqa: ANN201
        return self.svc.make_plan({"suite_id": suite["suite_id"],
                                   "suite_revision": suite["revision"], "profiles": profiles,
                                   **kw})

    def run(self, plan: dict[str, Any], *, wait: bool = True) -> dict[str, Any]:
        st, res = self.svc.start({"plan_id": plan["plan_id"],
                                  "plan_fingerprint": plan["plan_fingerprint"]})
        assert st == 200, res
        rid = res["run"]["run_id"]
        return self.wait(rid) if wait else res["run"]

    def wait(self, run_id: str, timeout: float = 30.0) -> dict[str, Any]:
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            _, s = self.svc.status({"run_id": run_id})
            if s["run"]["state"] != "running" and s["run"]["package"]["status"] != "pending":
                return s["run"]
            time.sleep(0.02)
        raise AssertionError("run did not finish")

    def zip(self, run_id: str) -> zipfile.ZipFile:
        st, data, name = self.svc.download({"run_id": run_id})
        assert st == 200 and name.endswith(".zip")
        return zipfile.ZipFile(io.BytesIO(data))


def _prompts2() -> list[dict[str, Any]]:
    return [
        {"id": "A1", "text": "First literal prompt about the joint.",
         "references": [OBJ["Joint"], OBJ["HotSlab"]]},
        {"id": "A2", "text": "Second literal prompt.", "references": []},
    ]


def _user_question(body: dict[str, Any]) -> str:
    return body["messages"][-1]["content"]


# ---------------------------------------------------------------------------
# Check 2: review and isolation
# ---------------------------------------------------------------------------


def test_check2_continuous_plan_isolation_and_literal_sends(tmp_path: Path) -> None:
    t = RecordingTransport(default=ANSWER)
    env = Env(tmp_path, t)
    # Manual session state that must survive untouched.
    st, auth = env.ctrl.authorize(env.handle)
    manual_cid = auth["conversation_id"]
    manual_profile = env.ctrl.active_profile_snapshot()
    p1 = env.profile("Full history", MODEL)
    p2 = env.profile("Current only", MODEL_B, history_mode="current_only")
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [p1, p2], mode="continuous", repetitions=2)
    assert st == 200, res
    plan = res["plan"]
    assert plan["counts"]["questions"] == 8 and plan["counts"]["conversations"] == 4
    assert any("restricts history" in w for w in plan["warnings"])
    assert plan["prompt_references"][0][0]["name"] == "Joint"
    run = env.run(plan)
    assert run["state"] == "completed" and run["counts"]["completed"] == 8

    assert len(t.bodies) == 8
    models = [b["model"] for b in t.bodies]
    assert models == [MODEL] * 4 + [MODEL_B] * 4  # profile order, then repetition, prompt
    texts = [_user_question(b) for b in t.bodies]
    for i, txt in enumerate(texts):
        prompt = _prompts2()[i % 2]
        assert txt.endswith("Engineer question: " + prompt["text"])
        # Ordered explicit references only on A1; nothing inferred for A2.
        if prompt["id"] == "A1":
            assert txt.index(OBJ["Joint"]) < txt.index(OBJ["HotSlab"])
        else:
            assert OBJ["Joint"] not in txt and OBJ["HotSlab"] not in txt
    # Full history: second prompt of a run sees the first exchange; never another run's.
    roles = [[m["role"] for m in b["messages"]] for b in t.bodies]
    assert roles[0] == ["system", "user"] and roles[1] == ["system", "user", "assistant", "user"]
    assert roles[2] == ["system", "user"]  # repetition 2 starts a fresh conversation
    assert roles[5] == ["system", "user"]  # current_only profile: no earlier exchange
    assert "First literal prompt" in json.dumps(t.bodies[1]["messages"][1])

    cids = {s["conversation_id"] for s in run["slots"]}
    assert len(cids) == 4 and manual_cid not in cids
    # Manual session untouched: same conversation, same active profile.
    assert env.ctrl._conv.conversation_id == manual_cid  # noqa: SLF001
    assert env.ctrl.active_profile_snapshot() == manual_profile
    # Usage accounted exactly once in the shared ledger.
    assert env.ctrl.usage_summary()["real"]["provider_calls"] == 8

    zf = env.zip(run["run_id"])
    names = sorted(n.split("/", 1)[1] for n in zf.namelist())
    assert names == sorted(["manifest.json", "prompts.json", "execution-summary.md"] + [
        f"runs/p00{p}/r00{r}/investigation.{x}" for p in (1, 2) for r in (1, 2)
        for x in ("json", "md")])
    first = json.loads(zf.read(f"{run['run_id']}/runs/p001/r001/investigation.json"))
    assert first["source"]["sample_key"] == "wall"
    assert first["profiles"][-1]["settings"]["model"] == MODEL


def test_check2_rejections_before_any_call(tmp_path: Path) -> None:
    t = RecordingTransport(default=ANSWER)
    env = Env(tmp_path, t)
    p1 = env.profile("P", MODEL)
    suite = env.suite(_prompts2())
    # Missing reference.
    bad = env.suite([{"id": "X", "text": "x", "references": ["no-such-object-id"]}],
                    suite_id="bad")
    st, res = env.plan(bad, [p1])
    assert st == 400 and res["error_code"] == "reference_unresolved"
    # Unapproved source change and ineligible source.
    st, res = env.plan(suite, [p1], sample_key="wall_asymmetric")
    assert st == 400 and res["error_code"] == "sample_override_unconfirmed"
    st, res = env.plan(suite, [p1], sample_key="imported.tfea")
    assert st == 400 and res["error_code"] == "source_not_eligible"
    st, res = env.plan(suite, [p1], sample_key="wall_asymmetric", confirm_sample_override=True)
    assert st == 200 and res["plan"]["source"]["sample_override"] is True
    # Stale plan: suite revised after review.
    st, res = env.plan(suite, [p1])
    plan = res["plan"]
    env.suites.save({**{k: suite[k] for k in ("schema", "suite_id", "name", "source")},
                     "prompts": [{"id": "A1", "text": "changed", "references": []}]},
                    expected_revision=1)
    st, res = env.svc.start({"plan_id": plan["plan_id"],
                             "plan_fingerprint": plan["plan_fingerprint"]})
    assert st == 409 and res["error_code"] == "stale_plan"
    # Stale plan: saved profile revised after review.
    suite2 = env.suite(_prompts2(), suite_id="s2")
    st, res = env.plan(suite2, [p1])
    plan2 = res["plan"]
    env.ctrl.profile_store.update_profile(profile_id=p1["profile_id"], expected_revision=1,
                                          settings={"model": MODEL, "history_mode": "recent"})
    st, res = env.svc.start({"plan_id": plan2["plan_id"],
                             "plan_fingerprint": plan2["plan_fingerprint"]})
    assert st == 409 and res["error_code"] == "stale_plan"
    # Tampered fingerprint.
    st, res = env.plan(suite2, [{"kind": "active"}])
    st, res2 = env.svc.start({"plan_id": res["plan"]["plan_id"], "plan_fingerprint": "x"})
    assert st == 409 and res2["error_code"] == "stale_plan"
    assert t.bodies == []  # no provider call happened for any rejected plan


def test_check2_duplicate_start_and_manual_dispatch_blocked(tmp_path: Path) -> None:
    release = threading.Event()
    entered = threading.Event()

    def held(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
        entered.set()
        assert release.wait(10)
        return ANSWER

    t = RecordingTransport(default=held)
    env = Env(tmp_path, t)
    st, auth = env.ctrl.authorize(env.handle)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}])
    plan = res["plan"]
    run = env.run(plan, wait=False)
    assert entered.wait(10)
    st, dup = env.svc.start({"plan_id": plan["plan_id"],
                             "plan_fingerprint": plan["plan_fingerprint"]})
    assert dup["duplicate_start"] is True and dup["run"]["run_id"] == run["run_id"]
    # A manual question is refused with an explanation while the run holds the gate.
    st, man = env.ctrl.ask(conversation_id=auth["conversation_id"], snapshot_handle=env.handle,
                           request_id="manual-1", question="Manual question?")
    assert st == 409 and man["error_code"] == "dispatch_busy"
    assert "investigation run" in man["error"].lower()
    release.set()
    done = env.wait(run["run_id"])
    assert done["state"] == "completed" and len(t.bodies) == 2
    # After the run the manual session works again.
    st, man = env.ctrl.ask(conversation_id=auth["conversation_id"], snapshot_handle=env.handle,
                           request_id="manual-2", question="Manual question?")
    assert st == 200 and man["status"] == "answer_ready"


def test_check2_output_root_must_be_outside_static_tree(tmp_path: Path) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    with pytest.raises(ValueError, match="outside the static"):
        RunnerService(manual=env.ctrl, suite_store=env.suites,
                      profile_store=env.ctrl.profile_store, output_root=tmp_path / "web" / "o",
                      snapshot_provider=lambda k: SNAP, transport=None, timeout_s=1,
                      static_root=tmp_path / "web")


# ---------------------------------------------------------------------------
# Check 3: independent mode, clarification, historical suite
# ---------------------------------------------------------------------------


def test_check3_independent_mode_isolated_and_clarification_does_not_steer(tmp_path: Path) -> None:
    def reply(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
        if "First literal prompt" in req["messages"][-1]["content"]:
            return ({"content": "Which target heat rate should I use?\n"
                                "[[thermalfea-intent: clarification]]"}, "stop")
        return ANSWER

    t = RecordingTransport(default=reply)
    env = Env(tmp_path, t)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [env.profile("P1", MODEL), env.profile("P2", MODEL_B)],
                       mode="independent", repetitions=2)
    plan = res["plan"]
    assert plan["counts"]["conversations"] == 8
    run = env.run(plan)
    assert run["state"] == "completed" and len(t.bodies) == 8  # no generated follow-up
    assert all([m["role"] for m in b["messages"]] == ["system", "user"] for b in t.bodies)
    assert len({s["conversation_id"] for s in run["slots"]}) == 8
    assert [s["prompt_index"] for s in run["slots"]] == [1, 2] * 4
    assert all(s["local_question_number"] == 1 for s in run["slots"])
    assert [s["status"] for s in run["slots"][:2]] == ["clarification_needed", "answer_ready"]
    assert _user_question(t.bodies[1]).endswith("Engineer question: Second literal prompt.")
    zf = env.zip(run["run_id"])
    names = [n.split("/", 1)[1] for n in zf.namelist()]
    assert "runs/p002/r002/q002/investigation.json" in names


def test_check3_historical_suite_order_and_calculation_then_clarification(tmp_path: Path) -> None:
    script = [
        ({"content": None, "tool_calls": [tool_call("c1", "compare_joint", {})]}, "tool_calls"),
        ({"content": "Baseline 333.33 W. Which goal do you have?\n"
                     "[[thermalfea-intent: clarification]]"}, "stop"),
    ]
    t = RecordingTransport(script, default=ANSWER)
    env = Env(tmp_path, t)
    hist = env.suites.get("historical")
    assert hist["builtin"] is True and len(hist["prompts"]) == 7
    st, res = env.svc.make_plan({"suite_id": "historical", "suite_revision": 1,
                                 "profiles": [{"kind": "active"}]})
    run = env.run(res["plan"])
    assert run["state"] == "completed"
    questions = [_user_question(b) for b in t.bodies if b["messages"][-1]["role"] == "user"]
    sent = [q.split("Engineer question: ", 1)[1] for q in questions]
    assert sent == [p["text"] for p in hist["prompts"]]
    assert run["slots"][0]["status"] == "clarification_needed"
    # Next prompt unchanged and no intent control marker replayed in history.
    nxt = t.bodies[2]
    assert _user_question(nxt).endswith(hist["prompts"][1]["text"])
    assert "thermalfea-intent" not in json.dumps(nxt["messages"][1:], ensure_ascii=False)
    zf = env.zip(run["run_id"])
    doc = json.loads(zf.read(f"{run['run_id']}/runs/p001/r001/investigation.json"))
    assert doc["questions"][0]["evidence_generated"] is True
    assert doc["questions"][0]["intent"] == "clarification"


# ---------------------------------------------------------------------------
# Check 4: progress, interruption and failure policy
# ---------------------------------------------------------------------------


def test_check4_stop_twice_while_call_held_no_later_dispatch(tmp_path: Path) -> None:
    release = threading.Event()
    entered = threading.Event()

    def held(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
        entered.set()
        assert release.wait(10)
        return ANSWER

    t = RecordingTransport(default=held)
    env = Env(tmp_path, t)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}], repetitions=2)
    run = env.run(res["plan"], wait=False)
    assert entered.wait(10)
    _, s = env.svc.status({"run_id": run["run_id"]})
    cur = s["run"]["current"]
    assert cur["slot"] == 1 and cur["prompt_id"] == "A1" and cur["request_id"]
    st, ev = env.svc.run_events({"run_id": run["run_id"], "request_id": cur["request_id"]})
    assert st == 200 and ev["trace"]["request_id"] == cur["request_id"]
    st, s1 = env.svc.stop({"run_id": run["run_id"]})
    st, s2 = env.svc.stop({"run_id": run["run_id"]})
    assert s1["stop_already_requested"] is False and s2["stop_already_requested"] is True
    release.set()
    done = env.wait(run["run_id"])
    assert done["state"] == "stopped" and len(t.bodies) == 1
    assert done["slots"][0]["outcome"] == "interrupted"
    assert {s["outcome"] for s in done["slots"][1:]} == {"unattempted"}
    assert done["package"]["status"] == "complete"  # a valid package of a partial run
    zf = env.zip(run["run_id"])
    doc = json.loads(zf.read(f"{run['run_id']}/runs/p001/r001/investigation.json"))
    assert doc["questions"][0]["status"] == "stopped"
    assert validate_investigation_export(doc) == []
    led = env.ctrl.usage_summary()["real"]
    assert led["interrupted_questions"] == 1


@pytest.mark.parametrize("failure", ["mismatch", "provider_error", "exception"])
def test_check4_failures_halt_without_retry(tmp_path: Path, failure: str) -> None:
    def bad(req: dict[str, Any]) -> Any:
        if failure == "mismatch":
            body = provider_body({"content": "ok"}, "stop", model="other-vendor/other-model")
            return 200, {"content-type": "application/json"}, json.dumps(body).encode()
        if failure == "provider_error":
            return 500, {"content-type": "application/json"}, b'{"error":{"message":"boom"}}'
        raise OSError("connection reset")

    t = RecordingTransport([ANSWER], default=bad)
    env = Env(tmp_path, t)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}], repetitions=2)
    run = env.run(res["plan"])
    assert run["state"] == "halted" and run["reason"]
    assert [s["outcome"] for s in run["slots"]] == ["completed", "failed", "unattempted",
                                                    "unattempted"]
    n_calls = len(t.bodies)
    assert n_calls <= 3  # second question's own bounded attempts only; no batch retry
    if failure == "mismatch":
        assert run["reason"] == "model_mismatch" and n_calls == 2
    assert env.ctrl.usage_summary()["real"]["provider_calls"] <= n_calls
    zf = env.zip(run["run_id"])
    assert f"{run['run_id']}/runs/p001/r001/investigation.json" in zf.namelist()
    man = json.loads(zf.read(f"{run['run_id']}/manifest.json"))
    assert man["outcome"]["state"] == "halted"
    assert [s["outcome"] for s in man["slots"]][-1] == "unattempted"


def test_check4_unavailable_usage_and_expired_snapshot(tmp_path: Path) -> None:
    now = [1000.0]

    def no_cost(req: dict[str, Any]) -> Any:
        now[0] += 7200.0  # each call advances the fake clock by two hours
        body = provider_body({"content": "Answer text."}, "stop", model=req["model"],
                             usage={"prompt_tokens": 50})
        return 200, {"content-type": "application/json"}, json.dumps(body).encode()

    t = RecordingTransport(default=no_cost)
    env = Env(tmp_path, t, clock=lambda: now[0], ttl=3600.0)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}])
    run = env.run(res["plan"])
    assert run["state"] == "halted" and run["reason"] == "snapshot_expired"
    assert [s["outcome"] for s in run["slots"]] == ["completed", "failed"]
    assert len(t.bodies) == 1
    summary = env.zip(run["run_id"]).read(f"{run['run_id']}/execution-summary.md").decode()
    assert "partial/unknown" in summary and "unavailable, not zero" in summary
    assert env.ctrl.usage_summary()["real"]["provider_calls"] == 1


# ---------------------------------------------------------------------------
# Check 5: reopen the artifact
# ---------------------------------------------------------------------------


def test_check5_zip_round_trip_integrity_and_privacy(tmp_path: Path) -> None:
    replies = [
        ({"content": "Manual reply."}, "stop"),  # consumed by the manual session below
        ({"content": "Answer with marker.\n[[thermalfea-intent: answer]]",
          "reasoning": "PRIVATE-REASONING-SENTINEL"}, "stop"),
        ({"content": "Answer without marker."}, "stop"),
        ({"content": "Odd marker.\n[[thermalfea-intent: maybe]]"}, "stop"),
        ({"content": "[[thermalfea-intent: answer]]"}, "stop"),  # WB-27 empty -> failed
    ]
    t = RecordingTransport(replies, default=ANSWER)
    env = Env(tmp_path, t)
    # Manual transcript that must never appear in the package.
    _, auth = env.ctrl.authorize(env.handle)
    env.ctrl.ask(conversation_id=auth["conversation_id"], snapshot_handle=env.handle,
                 request_id="m1", question="MANUAL-TRANSCRIPT-SENTINEL question")
    t.bodies.clear()
    math_text = "Compute ΔT = Q·R for h = 1,250 W/(m²·K):\n\n\\[R=\\frac{1}{h_cA}\\]  "
    suite = env.suite([
        {"id": "U1", "text": math_text, "references": []},
        {"id": "U2", "text": "Second prompt.", "references": []},
    ], name="../../etc/passwd suite")
    same = env.profile("Same name", MODEL)
    same2 = env.profile("Same name 2", MODEL)
    st, res = env.plan(suite, [same, same2])
    run = env.run(res["plan"])
    rid = run["run_id"]
    assert run["state"] == "halted" and run["reason"] == "empty_reply"  # 4th question
    zf = env.zip(rid)
    names = zf.namelist()
    for n in names:
        assert n.startswith(f"{rid}/") and ".." not in n and not n.startswith("/")
        assert "\\" not in n
    rel = sorted(n.split("/", 1)[1] for n in names)
    assert rel == sorted(["manifest.json", "prompts.json", "execution-summary.md",
                          "runs/p001/r001/investigation.json", "runs/p001/r001/investigation.md",
                          "runs/p002/r001/investigation.json", "runs/p002/r001/investigation.md"])
    blob = b"".join(zf.read(n) for n in names)
    assert FAKE_KEY.encode() not in blob
    assert b"PRIVATE-REASONING-SENTINEL" not in blob
    assert b"MANUAL-TRANSCRIPT-SENTINEL" not in blob
    assert b"X-ThermalFEA-Token" not in blob

    prompts = json.loads(zf.read(f"{rid}/prompts.json"))
    assert prompts["prompts"][0]["text"] == math_text  # exact, incl. trailing spaces
    man = json.loads(zf.read(f"{rid}/manifest.json"))
    assert man["schema"] == "thermalfea-investigation-batch/1" and man["batch_id"] == rid
    # 2C.2A.2 (WB-44): an unmarked injected recording transport is "unknown", not live.
    assert man["execution_mode"] == "unknown" and man["package"]["status"] == "complete"
    assert man["execution_path"]["key"] == "unknown"
    for art in man["artifacts"]:
        data = zf.read(f"{rid}/{art['path']}")
        import hashlib

        assert hashlib.sha256(data).hexdigest() == art["sha256"], art["path"]
    exports = {}
    for c in man["conversations"]:
        doc = json.loads(zf.read(f"{rid}/{c['json']}"))
        md = zf.read(f"{rid}/{c['markdown']}").decode("utf-8")
        assert validate_investigation_export(doc) == []
        assert render_investigation_markdown(doc) == md
        # 2C.2A: the runner record carries the same per-call records and originals.
        assert validate_markdown_correspondence(doc, md) == []
        assert all(q.get("requests") for q in doc["questions"])
        assert doc["export"]["export_id"] == c["export_id"] and c["export_id"] in md
        assert doc["export"]["conversation_id"] == c["conversation_id"]
        exports[c["key"]] = doc
    # Every attempted slot links to its question in the right export.
    for s in man["slots"]:
        if s["request_id"]:
            doc = exports[s["conversation_key"]]
            q = next(q for q in doc["questions"] if q["question_id"] == s["request_id"])
            assert q["order"] == s["local_question_number"]
    # Token totals reconcile with the spy log (each fake call reports 100 prompt tokens).
    calls = len(t.bodies)
    pt = sum(u["prompt_tokens"] or 0 for d in exports.values()
             for u in d["usage"]["per_question"])
    assert pt == 100 * calls
    summary = zf.read(f"{rid}/execution-summary.md").decode("utf-8")
    assert f"Provider calls: {calls:,}" in summary
    # Intent counts reconcile with eligible final records, in manifest and summary.
    recs = [next((q for q in exports[s["conversation_key"]]["questions"]
                  if q["question_id"] == s["request_id"]), None) if s["request_id"] else None
            for s in man["slots"]]
    assert man["intent_diagnostics"]["overall"] == intent_counts(recs)
    ov = man["intent_diagnostics"]["overall"]
    assert ov["eligible_completed"] == 3 and ov["excluded_not_completed"] == 1
    assert ov["signal_valid"]["count"] == 1 and ov["signal_absent"]["count"] == 1
    assert ov["signal_malformed"]["count"] == 1
    assert "| Overall | 3 |" in summary
    for word in ("better", "best", "winner", "score", "grade", "rank", "recommend"):
        assert word not in summary.lower().replace("no grading, ranking", "")


@pytest.mark.parametrize("fail_on", [2, 1])
def test_wb32_publication_failure_keeps_last_committed_pair(tmp_path: Path, fail_on: int) -> None:
    """WB-32: fail the Nth publication (the atomic pointer write) of one conversation."""
    from thermalfea.study.workbench_runner import _write_text

    commits = {"n": 0}

    def flaky(path: Path, text: str) -> None:
        if path.name == ".committed":
            commits["n"] += 1
            if commits["n"] == fail_on:
                raise OSError("disk full (simulated)")
        _write_text(path, text)

    t = RecordingTransport(default=ANSWER)
    env = Env(tmp_path, t, writer=flaky)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}])
    run = env.run(res["plan"])
    assert run["state"] == "halted" and run["reason"] == "export_failed"
    assert len(t.bodies) == fail_on  # nothing dispatched after the failed publication
    zf = env.zip(run["run_id"])
    rid = run["run_id"]
    names = [n.split("/", 1)[1] for n in zf.namelist()]
    assert not any(".gen" in n or ".committed" in n for n in names)  # staging excluded
    man = json.loads(zf.read(f"{rid}/manifest.json"))
    assert man["package"]["status"] == "partial"
    errs = man["package"]["validation_errors"]
    assert any(f"slot {fail_on}" in e and "missing from export" in e for e in errs), errs
    if fail_on == 2:
        doc = json.loads(zf.read(f"{rid}/runs/p001/r001/investigation.json"))
        md = zf.read(f"{rid}/runs/p001/r001/investigation.md").decode("utf-8")
        assert [q["question_id"] for q in doc["questions"]] == [run["slots"][0]["request_id"]]
        assert render_investigation_markdown(doc) == md  # Q1 matches in both formats
        assert validate_investigation_export(doc) == []
        art = {a["path"]: a["sha256"] for a in man["artifacts"]}
        import hashlib

        assert art["runs/p001/r001/investigation.json"] == hashlib.sha256(
            zf.read(f"{rid}/runs/p001/r001/investigation.json")).hexdigest()
    else:
        # First checkpoint failed: no pair is invented.
        assert "runs/p001/r001/investigation.json" not in names


def test_wb33_stop_before_registration_prevents_the_call(tmp_path: Path) -> None:
    """WB-33: a deterministic barrier between slot publication and controller registration."""
    t = RecordingTransport(default=ANSWER)
    env = Env(tmp_path, t)
    published = threading.Event()
    release = threading.Event()

    def barrier(run: Any, slot: Any) -> None:
        published.set()
        assert release.wait(10)

    env.svc.dispatch_hook = barrier
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}], repetitions=2)
    run = env.run(res["plan"], wait=False)
    assert published.wait(10)
    _, s1 = env.svc.stop({"run_id": run["run_id"]})
    _, s2 = env.svc.stop({"run_id": run["run_id"]})
    assert s1["stop_already_requested"] is False and s2["stop_already_requested"] is True
    release.set()
    done = env.wait(run["run_id"])
    assert t.bodies == []  # zero sends: the published slot never reached the provider
    assert done["state"] == "stopped"
    assert [s["outcome"] for s in done["slots"]] == ["interrupted"] + ["unattempted"] * 3
    assert env.ctrl.shared.gate.state() == {"holder": None, "reservation": None}
    led = env.ctrl.usage_summary()["real"]
    assert led["provider_calls"] == 0 and led["interrupted_questions"] == 1
    doc = json.loads(env.zip(run["run_id"]).read(
        f"{run['run_id']}/runs/p001/r001/investigation.json"))
    q = doc["questions"][0]
    assert q["status"] == "stopped" and q["invocations"] == []
    assert any(e["type"] == "stop_requested" for e in q["events"])
    assert validate_investigation_export(doc) == []


def test_wb33_stop_during_call_settles_honestly_and_releases_gate(tmp_path: Path) -> None:
    entered, release = threading.Event(), threading.Event()

    def held(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
        entered.set()
        assert release.wait(10)
        return ANSWER

    t = RecordingTransport(default=held)
    env = Env(tmp_path, t)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}])
    run = env.run(res["plan"], wait=False)
    assert entered.wait(10)
    env.svc.stop({"run_id": run["run_id"]})
    env.svc.stop({"run_id": run["run_id"]})
    release.set()
    done = env.wait(run["run_id"])
    assert len(t.bodies) == 1 and done["state"] == "stopped"
    assert [s["outcome"] for s in done["slots"]] == ["interrupted", "unattempted"]
    led = env.ctrl.usage_summary()["real"]
    # The admitted call settled and was accounted once; the stop is counted once.
    assert led["provider_calls"] == 1 and led["interrupted_questions"] == 1
    # It settled after Stop, so it is observed (not left as an unobserved in-flight call).
    assert led["unobserved_in_flight_calls"] == 0
    assert env.ctrl.shared.gate.state() == {"holder": None, "reservation": None}
    doc = json.loads(env.zip(run["run_id"]).read(
        f"{run['run_id']}/runs/p001/r001/investigation.json"))
    q = doc["questions"][0]
    assert q["status"] == "stopped" and len(q["invocations"]) == 1
    assert validate_investigation_export(doc) == []


def test_wb34_exact_prompt_whitespace_through_transport_history_and_export(
    tmp_path: Path,
) -> None:
    t = RecordingTransport(default=ANSWER)
    env = Env(tmp_path, t)
    p1 = "  Indented first line\n\tTabbed ΔT = Q·R W/(m²·K)  \n\n  "
    p2 = "Second prompt.   "
    suite = env.suite([{"id": "W1", "text": p1, "references": []},
                       {"id": "W2", "text": p2, "references": []}])
    assert suite["prompts"][0]["text"] == p1
    st, res = env.plan(suite, [{"kind": "active"}])
    assert res["plan"]["prompts"][0]["text"] == p1
    run = env.run(res["plan"])
    assert _user_question(t.bodies[0]).endswith("Engineer question: " + p1)
    assert _user_question(t.bodies[1]).endswith("Engineer question: " + p2)
    assert "Engineer question: " + p1 in t.bodies[1]["messages"][1]["content"]  # history
    zf = env.zip(run["run_id"])
    rid = run["run_id"]
    assert json.loads(zf.read(f"{rid}/prompts.json"))["prompts"][0]["text"] == p1
    doc = json.loads(zf.read(f"{rid}/runs/p001/r001/investigation.json"))
    assert [q["user_text"] for q in doc["questions"]] == [p1, p2]
    assert validate_investigation_export(doc) == []
    # Blank input is still rejected; length is checked on the original text.
    with pytest.raises(SuiteValidationError):
        validate_suite({**{k: suite[k] for k in ("schema", "suite_id", "name", "source")},
                        "prompts": [{"id": "B", "text": " \n\t ", "references": []}]})
    with pytest.raises(SuiteValidationError):
        validate_suite({**{k: suite[k] for k in ("schema", "suite_id", "name", "source")},
                        "prompts": [{"id": "L", "text": "x" * 1990 + " " * 20,
                                     "references": []}]})


def test_check5_zero_denominator_and_simulated_labels(tmp_path: Path) -> None:
    t = RecordingTransport(default=({"content": "  "}, "stop"))
    env = Env(tmp_path, make_offline_fixture_transport() if False else t, fixture=True)
    suite = env.suite(_prompts2())
    st, res = env.plan(suite, [{"kind": "active"}])
    assert res["plan"]["execution_mode"] == "simulated"
    assert res["plan"]["disclosure"].startswith("SIMULATED")
    run = env.run(res["plan"])
    zf = env.zip(run["run_id"])
    man = json.loads(zf.read(f"{run['run_id']}/manifest.json"))
    assert man["execution_mode"] == "simulated"
    ov = man["intent_diagnostics"]["overall"]
    assert ov["eligible_completed"] == 0 and ov["signal_valid"]["fraction"] is None
    summary = zf.read(f"{run['run_id']}/execution-summary.md").decode("utf-8")
    assert "SIMULATED" in summary and "0 of 0 (unavailable)" in summary


# ---------------------------------------------------------------------------
# Suite validation
# ---------------------------------------------------------------------------


def test_suite_validation_and_store_conflicts(tmp_path: Path) -> None:
    store = SuiteStore(tmp_path / "s.json")
    base = {"schema": "thermalfea-prompt-suite/1", "suite_id": "x", "name": "X",
            "source": {"kind": "sample", "sample_key": "wall"},
            "prompts": [{"id": "P1", "text": "Line one\n  line two ", "references": []}]}
    for bad in (
        {**base, "schema": "other/1"},
        {**base, "prompts": []},
        {**base, "prompts": [{"id": "P1", "text": "   ", "references": []}]},
        {**base, "prompts": [base["prompts"][0], base["prompts"][0]]},
        {**base, "source": {"kind": "file", "path": "C:/x.tfea"}},
        {**base, "prompts": [{**base["prompts"][0], "expected": "42"}]},
        {**base, "model": "vendor/x"},
    ):
        with pytest.raises(SuiteValidationError):
            validate_suite(bad)
    s = store.save(base, expected_revision=None)
    assert s["revision"] == 1 and s["prompts"][0]["text"] == "Line one\n  line two "
    with pytest.raises(SuiteConflictError):
        store.save(base, expected_revision=None)
    with pytest.raises(SuiteConflictError):
        store.save({**base, "suite_id": "historical"}, expected_revision=None)
    s2 = store.save(base, expected_revision=1)
    assert s2["revision"] == 2
    with pytest.raises(SuiteConflictError):
        store.save(base, expected_revision=1)
    dup = store.duplicate("historical", new_suite_id="hist-copy", new_name="Copy")
    assert dup["builtin"] is False and len(dup["prompts"]) == 7


# ---------------------------------------------------------------------------
# HTTP routes: same localhost protections, bounded bodies, authorized download
# ---------------------------------------------------------------------------


def test_runner_http_routes_token_caps_and_download(tmp_path: Path) -> None:
    import urllib.error
    import urllib.request

    from thermalfea.study.workbench import create_workbench_server

    server = create_workbench_server(
        lambda s: export_sample_snapshot("wall"),
        port=0,
        available_samples=[{"key": "wall", "label": "Wall", "description": ""}],
        default_sample="wall",
        live_config=make_offline_fixture_config(),
        live_transport=make_offline_fixture_transport(),
        profile_store_path=tmp_path / "p.json",
        runner_output_root=tmp_path / "runs-out",
        suite_store_path=tmp_path / "suites.json",
    )
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(path: str, body: Any, token: str | None) -> tuple[int, bytes, str]:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(base + path, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("X-ThermalFEA-Token", token)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read(), r.headers.get("Content-Type") or ""
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers.get("Content-Type") or ""

    try:
        with urllib.request.urlopen(base + "/api/live/status", timeout=10) as r:
            token = json.loads(r.read())["csrf_token"]
        st, _, _ = post("/api/live/runner/suites", {}, None)
        assert st == 403
        st, raw, _ = post("/api/live/runner/suites", {}, token)
        assert st == 200 and {s["suite_id"] for s in json.loads(raw)["suites"]} >= {
            "historical", "screening"}
        big = {"schema": "thermalfea-prompt-suite/1", "suite_id": "big", "name": "Big",
               "source": {"kind": "sample", "sample_key": "wall"},
               "prompts": [{"id": f"P{i}", "text": "x" * 1500, "references": []}
                           for i in range(20)]}
        st, raw, _ = post("/api/live/runner/suites/save", {"suite": big}, token)
        assert st == 200, raw  # ~30 KB accepted on the suite route only
        st, _, _ = post("/api/live/runner/plan", {"pad": "y" * 20000}, token)
        assert st == 413  # other routes keep the 16 KiB cap
        st, raw, _ = post("/api/live/runner/plan", {
            "suite_id": "historical", "suite_revision": 1, "profiles": [{"kind": "active"}]},
            token)
        plan = json.loads(raw)["plan"]
        assert plan["execution_mode"] == "simulated"
        st, raw, _ = post("/api/live/runner/start", {
            "plan_id": plan["plan_id"], "plan_fingerprint": plan["plan_fingerprint"]}, token)
        run_id = json.loads(raw)["run"]["run_id"]
        for _ in range(500):
            st, raw, _ = post("/api/live/runner/status", {"run_id": run_id}, token)
            run = json.loads(raw)["run"]
            if run["state"] != "running" and run["package"]["status"] != "pending":
                break
            time.sleep(0.02)
        assert run["state"] == "completed" and run["counts"]["completed"] == 7
        st, raw, ctype = post("/api/live/runner/download", {"run_id": run_id}, token)
        assert st == 200 and ctype == "application/zip"
        zf = zipfile.ZipFile(io.BytesIO(raw))
        assert f"{run_id}/manifest.json" in zf.namelist()
        assert token.encode() not in b"".join(zf.read(n) for n in zf.namelist())
        st, _, _ = post("/api/live/runner/download", {"run_id": "../../etc"}, token)
        assert st == 404
        # Artifacts live under the output root, never under the static web directory.
        assert list((tmp_path / "runs-out").iterdir())
    finally:
        server.shutdown()
        server.server_close()
