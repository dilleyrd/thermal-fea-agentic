"""Offline acceptance tests for ThermalFEA Workbench Increment 2C.0 (C01-C17).

All tests use isolated temporary profile stores, existing sample snapshots, and
injectable offline HTTP transports. Zero remote OpenRouter calls or spending occur.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.study import open_study
from thermalfea.study.openrouter_adapter import (
    OpenRouterConfig,
    OpenRouterError,
    load_openrouter_config,
    validate_concrete_model_id,
)
from thermalfea.study.samples import SAMPLES, build_two_slab_wall
from thermalfea.study.workbench import (
    create_workbench_server,
    export_model_file_snapshot,
    export_sample_snapshot,
)
from thermalfea.study.workbench_export import (
    EXPORT_SCHEMA,
    REQUIRED_TOP_LEVEL_SECTIONS,
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_live import (
    WALL_SYSTEM_PROMPT,
    LiveWorkbenchController,
    SnapshotCache,
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from thermalfea.study.workbench_profiles import (
    CorruptProfileStoreError,
    ProfileConflictError,
    ProfileStore,
    ProfileValidationError,
    validate_profile_settings,
)

FAKE_KEY = "sk-or-v1-disposable-2c0-offline-secret-9999"
MODEL_A = "vendor-a/thermal-eval-a"
MODEL_B = "vendor-b/thermal-eval-b"
GOLDEN_DIR = Path(__file__).parent / "golden"


@pytest.fixture(autouse=True)
def _isolate_env_profile_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Guarantee no test ever reads or writes the owner's real profile store."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


def _json_resp(obj: dict[str, Any], status: int = 200) -> tuple[int, dict[str, str], bytes]:
    return status, {"content-type": "application/json"}, json.dumps(obj).encode("utf-8")


def _http_req(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=body,
        headers=headers or {},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            return int(resp.status), {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        return int(exc.code), hdrs, exc.read()


def _start_server(
    tmp_path: Path,
    *,
    sample_key: str | None = "wall",
    model_path: Path | None = None,
    live_config: OpenRouterConfig | None = None,
    live_transport: Any = None,
):
    if model_path is not None:
        loader = lambda _s: export_model_file_snapshot(model_path)  # noqa: E731
        avail: list[dict[str, str]] = []
        default_s = None
    else:
        default_s = sample_key or "wall"
        loader = lambda s: export_sample_snapshot(s if s in SAMPLES else default_s)  # noqa: E731
        avail = [
            {"key": k, "label": SAMPLES[k]["label"], "description": SAMPLES[k]["description"]}
            for k in ("wall", "wall_asymmetric")
        ]

    server = create_workbench_server(
        loader,
        host="127.0.0.1",
        port=0,
        available_samples=avail,
        default_sample=default_s,
        live_config=live_config,
        live_transport=live_transport,
        profile_store_path=tmp_path / "profiles.json",
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def _auth_headers(base: str) -> tuple[dict[str, str], str]:
    _, _, sraw = _http_req(base, "/api/live/status")
    status = json.loads(sraw.decode("utf-8"))
    csrf = status["csrf_token"]
    return (
        {
            "Content-Type": "application/json",
            "X-ThermalFEA-Token": csrf,
            "Origin": base,
        },
        csrf,
    )


def _simple_reply_transport(
    *,
    model_echo: str | None = None,
    calls_log: list[dict[str, Any]] | None = None,
):
    def _transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout_s):
        assert method == "POST" and url.endswith("/chat/completions")
        parsed = json.loads((body or b"{}").decode("utf-8"))
        if calls_log is not None:
            calls_log.append(parsed)
        req_model = parsed.get("model") or MODEL_A
        return _json_resp({
            "id": f"gen-{len(calls_log) if calls_log is not None else 1}",
            "model": model_echo or req_model,
            "provider": "SyntheticProvider",
            "choices": [{
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": f"Acknowledged by {model_echo or req_model}.",
                },
            }],
            "usage": {
                "prompt_tokens": 220,
                "completion_tokens": 45,
                "cost": 0.0004,
            },
        })

    return _transport


# ---------------------------------------------------------------------------
# C01: Empty startup config, profile persistence across reload, no credentials
# ---------------------------------------------------------------------------


def test_c01_empty_startup_no_auto_model_and_profile_persistence(tmp_path: Path) -> None:
    """C01: Empty startup has 0 calls, 0 auto-model, no secret leak, and persists saved profiles."""
    outbound: list[str] = []

    def _forbid(method, url, headers, body, timeout_s):
        outbound.append(f"{method} {url}")
        raise AssertionError("No outbound provider traffic allowed in C01")

    cfg = load_openrouter_config({"OPENROUTER_API_KEY": FAKE_KEY})
    assert cfg.credentials_ready is True
    assert cfg.model is None
    assert cfg.configured is False  # No model auto-selected

    store_path = tmp_path / "c01-profiles.json"
    cache = SnapshotCache()
    ctrl1 = LiveWorkbenchController(
        cfg, cache, transport=_forbid, profile_store_path=store_path
    )
    st1 = ctrl1.status_payload("")
    assert st1["authorized"] is False
    assert st1["active_profile"] is None
    assert not st1["config"]["model"]
    assert FAKE_KEY not in json.dumps(st1)
    assert outbound == []

    # Save a profile (does NOT activate or contact provider)
    code, saved = ctrl1.save_profile({
        "action": "create",
        "name": "Baseline Eval A",
        "settings": {
            "gateway": "openrouter",
            "model": MODEL_A,
            "max_output_tokens": 4096,
            "history_mode": "full",
            "max_provider_calls_per_ask": 3,
            "max_tool_calls_per_ask": 4,
            "repeated_failure_guard": 3,
        },
    })
    assert code == 200 and saved["ok"] is True
    assert ctrl1.status_payload("")["active_profile"] is None
    assert outbound == []

    # Reload controller against the same store path -> saved profile persists, still not auto-active
    ctrl2 = LiveWorkbenchController(
        cfg, cache, transport=_forbid, profile_store_path=store_path
    )
    _, listed = ctrl2.list_profiles()
    assert len(listed["profiles"]) == 1
    assert listed["profiles"][0]["name"] == "Baseline Eval A"
    assert listed["profiles"][0]["settings"]["model"] == MODEL_A
    assert ctrl2.status_payload("")["active_profile"] is None
    assert FAKE_KEY not in store_path.read_text(encoding="utf-8")
    assert outbound == []


# ---------------------------------------------------------------------------
# C02: Profile CRUD, revision conflict, corrupt store, detached active snapshot
# ---------------------------------------------------------------------------


def test_c02_profile_crud_conflicts_corrupt_and_detached_snapshot(tmp_path: Path) -> None:
    """C02: Create/revise/duplicate/rename/delete, 409 conflict, corrupt file, detached active."""
    store_path = tmp_path / "c02-profiles.json"
    store = ProfileStore(store_path)

    p1 = store.create_profile(
        name="Profile One",
        settings={"gateway": "openrouter", "model": MODEL_A, "max_output_tokens": 2048},
    )
    assert p1["revision"] == 1

    # Revise with matching expected_revision succeeds
    p1_v2 = store.update_profile(
        profile_id=p1["profile_id"],
        expected_revision=1,
        name="Profile One Renamed",
        settings={"gateway": "openrouter", "model": MODEL_A, "max_output_tokens": 4096},
    )
    assert p1_v2["revision"] == 2
    assert p1_v2["name"] == "Profile One Renamed"

    # Stale expected_revision raises ProfileConflictError (no lost update)
    with pytest.raises(ProfileConflictError):
        store.update_profile(
            profile_id=p1["profile_id"],
            expected_revision=1,
            name="Stale Overwrite",
            settings={"gateway": "openrouter", "model": MODEL_A},
        )

    # Duplicate creates independent revision 1 profile
    dup = store.duplicate_profile(profile_id=p1["profile_id"], new_name="Profile One Copy")
    assert dup["profile_id"] != p1["profile_id"]
    assert dup["revision"] == 1

    # Routing aliases and forbidden fields rejected
    assert validate_concrete_model_id("openrouter/auto") is not None
    assert validate_concrete_model_id("vendor/model:nitro") is not None
    with pytest.raises(ProfileValidationError):
        validate_profile_settings({"model": MODEL_A, "api_key": FAKE_KEY})
    with pytest.raises(ProfileValidationError):
        validate_profile_settings({"model": MODEL_A, "allow_writes": True})

    # Apply p1_v2 to controller, run Q1, then revise and delete p1_v2:
    # saving does not mutate active profile, and deleting marks active as detached
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_simple_reply_transport(),
        profile_store_path=store_path,
    )
    st_ap, ap = ctrl.apply_profile(profile_id=p1["profile_id"], clear_conversation=False)
    assert st_ap == 200 and ap["ok"] is True
    assert ap["active_profile"]["revision"] == 2

    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]
    st_q1, q1 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c02-q1",
        question="Hello from revision 2",
    )
    assert st_q1 == 200
    assert q1["trace"]["profile_snapshot"]["revision"] == 2

    # Saving revision 3 does NOT change active profile until Apply
    st_sav, sav = ctrl.save_profile({
        "action": "update",
        "profile_id": p1["profile_id"],
        "expected_revision": 2,
        "name": "Profile One Rev3",
        "settings": {"gateway": "openrouter", "model": MODEL_B, "max_output_tokens": 4096},
    })
    assert st_sav == 200 and sav["profile"]["revision"] == 3
    assert ctrl.status_payload("")["active_profile"]["revision"] == 2
    assert ctrl.status_payload("")["active_profile"]["settings"]["model"] == MODEL_A

    # Deleting the active profile marks active snapshot as detached while preserving Q1's snapshot
    st_del, _ = ctrl.save_profile({"action": "delete", "profile_id": p1["profile_id"]})
    assert st_del == 200
    assert ctrl.status_payload("")["active_profile"]["detached"] is True
    _, exp = ctrl.export_investigation(fmt="json")
    assert exp["export"]["questions"][0]["profile_ref"] == f"{p1['profile_id']}:v2"

    # Corrupt file yields safe recoverable error
    bad_path = tmp_path / "corrupt-profiles.json"
    bad_path.write_text("{not valid json", encoding="utf-8")
    corrupt_state = ProfileStore(bad_path).list_state()
    assert corrupt_state["corrupt"] is True and corrupt_state["ok"] is False
    with pytest.raises(CorruptProfileStoreError):
        ProfileStore(bad_path).get_profile("any")


# ---------------------------------------------------------------------------
# C03: Switch A -> Q1 -> preview B (cancel) -> Apply B (continue) -> Q2
# ---------------------------------------------------------------------------


def test_c03_explicit_model_switch_continue_preserves_history_and_evidence(
    tmp_path: Path,
) -> None:
    """C03: Q1 uses A, apply B makes 0 provider calls, Q2 uses B with Q1 history & evidence."""
    wire_calls: list[dict[str, Any]] = []
    call_n = {"n": 0}

    def _switch_transport(method, url, headers, body, timeout_s):
        parsed = json.loads((body or b"{}").decode("utf-8"))
        wire_calls.append(parsed)
        call_n["n"] += 1
        req_model = parsed["model"]
        if call_n["n"] == 1:
            return _json_resp({
                "model": req_model,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "tc-a1",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"h_W_m2K": 2000}',
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 200, "completion_tokens": 30, "cost": 0.0003},
            })
        return _json_resp({
            "model": req_model,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": f"Reply from {req_model}."},
            }],
            "usage": {"prompt_tokens": 300, "completion_tokens": 50, "cost": 0.0004},
        })

    store_path = tmp_path / "c03-profiles.json"
    store = ProfileStore(store_path)
    pa = store.create_profile(name="Model A", settings={"model": MODEL_A})
    pb = store.create_profile(name="Model B", settings={"model": MODEL_B})

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_switch_transport,
        profile_store_path=store_path,
    )
    ctrl.apply_profile(profile_id=pa["profile_id"], clear_conversation=False)
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Q1 under Model A
    st1, r1 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c03-q1",
        question="Compare h = 2000 on reference wall",
    )
    assert st1 == 200 and len(r1["calculations"]) == 1
    q1_calc_id = r1["calculations"][0]["id"]
    calls_after_q1 = len(wire_calls)

    # Previewing B (list_profiles / context_preview) and applying B make ZERO provider calls
    ctrl.list_profiles()
    st_ap, ap = ctrl.apply_profile(
        profile_id=pb["profile_id"], clear_conversation=False, conversation_id=conv_id
    )
    assert st_ap == 200 and ap["ok"] is True
    assert ap["cleared"] is False
    assert ap["conversation_id"] == conv_id
    assert len(wire_calls) == calls_after_q1  # Zero provider traffic on apply!

    # Q2 under Model B sees Q1 compatible history & retains Q1 evidence
    st2, r2 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c03-q2",
        question="Follow up under Model B",
    )
    assert st2 == 200
    assert wire_calls[-1]["model"] == MODEL_B
    sent_texts = [str(m.get("content") or "") for m in wire_calls[-1]["messages"]]
    assert any("Compare h = 2000" in t for t in sent_texts)
    assert r2["trace"]["profile_snapshot"]["settings"]["model"] == MODEL_B

    _, exp = ctrl.export_investigation(fmt="json")
    assert any(e["calculation_id"] == q1_calc_id for e in exp["export"]["evidence"])
    assert any(t["continuation_mode"] == "continue" for t in exp["export"]["transitions"])


# ---------------------------------------------------------------------------
# C04: Unsupported setting, unexpected returned model ID, missing authorization
# ---------------------------------------------------------------------------


def test_c04_switch_failures_model_mismatch_and_no_unrequested_fallback(
    tmp_path: Path,
) -> None:
    """C04: Model mismatch halts without retry/switch; failed validation preserves thread."""
    calls: list[dict[str, Any]] = []

    def _mismatch_transport(method, url, headers, body, timeout_s):
        parsed = json.loads((body or b"{}").decode("utf-8"))
        calls.append(parsed)
        return _json_resp({
            "model": "rogue-vendor/different-model",
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Substituted reply."},
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0001},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_mismatch_transport,
        profile_store_path=tmp_path / "c04-profiles.json",
    )

    # Missing authorization sends zero requests
    st_noauth, r_noauth = ctrl.ask(
        conversation_id="missing",
        snapshot_handle=handle,
        request_id="c04-unauth",
        question="Should not send",
    )
    assert st_noauth == 403 and calls == []

    # Invalid profile switch validation preserves active profile & thread
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]
    st_bad, r_bad = ctrl.apply_profile(
        profile_id="does-not-exist", clear_conversation=True, conversation_id=conv_id
    )
    assert st_bad == 404
    assert ctrl.status_payload("")["conversation_id"] == conv_id
    assert ctrl.status_payload("")["active_profile"]["settings"]["model"] == MODEL_A

    # Unexpected returned model ID halts with model_mismatch, no retry, active profile unchanged
    st_mm, r_mm = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c04-mm",
        question="Check model identity",
    )
    assert st_mm == 502 and r_mm["error_code"] == "model_mismatch"
    assert len(calls) == 1  # No silent retry or fallback
    assert ctrl.status_payload("")["active_profile"]["settings"]["model"] == MODEL_A


# ---------------------------------------------------------------------------
# C05: Switch & clear, independent clear after normal and failed questions
# ---------------------------------------------------------------------------


def test_c05_switch_clear_and_independent_clear_isolation(tmp_path: Path) -> None:
    """C05: Clear rotates conversation_id, strips old thread from payloads/exports, keeps usage."""
    wire_calls: list[dict[str, Any]] = []
    fail_next = {"flag": False}

    def _t(method, url, headers, body, timeout_s):
        parsed = json.loads((body or b"{}").decode("utf-8"))
        wire_calls.append(parsed)
        if fail_next["flag"]:
            return _json_resp({"error": {"message": "Simulated provider error"}}, 500)
        return _json_resp({
            "model": parsed["model"],
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Clean reply."},
            }],
            "usage": {"prompt_tokens": 150, "completion_tokens": 30, "cost": 0.001},
        })

    store_path = tmp_path / "c05-profiles.json"
    store = ProfileStore(store_path)
    pa = store.create_profile(name="A", settings={"model": MODEL_A})
    pb = store.create_profile(name="B", settings={"model": MODEL_B})

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    digest_before = snap["meta"]["physical_digest"]
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_t,
        profile_store_path=store_path,
    )
    ctrl.apply_profile(profile_id=pa["profile_id"], clear_conversation=False)
    _, auth = ctrl.authorize(handle)
    conv1 = auth["conversation_id"]

    # Normal question in conv1 with secret marker phrase
    ctrl.ask(
        conversation_id=conv1,
        snapshot_handle=handle,
        request_id="c05-q1",
        question="Remember OLD_THREAD_MARKER_ALPHA",
    )
    # Switch & clear to Profile B
    st_sw, sw = ctrl.apply_profile(
        profile_id=pb["profile_id"], clear_conversation=True, conversation_id=conv1
    )
    assert st_sw == 200 and sw["cleared"] is True
    conv2 = sw["conversation_id"]
    assert conv2 != conv1

    # Next question in conv2 must NOT receive OLD_THREAD_MARKER_ALPHA
    ctrl.ask(
        conversation_id=conv2,
        snapshot_handle=handle,
        request_id="c05-q2",
        question="Fresh question in conv2",
    )
    assert "OLD_THREAD_MARKER_ALPHA" not in json.dumps(wire_calls[-1])

    # Trigger a failed question in conv2, then clear independently
    fail_next["flag"] = True
    st_fail, _ = ctrl.ask(
        conversation_id=conv2,
        snapshot_handle=handle,
        request_id="c05-q3-fail",
        question="FAILED_THREAD_MARKER_BETA",
    )
    assert st_fail == 502
    fail_next["flag"] = False

    st_clr, clr = ctrl.clear_conversation(conversation_id=conv2)
    assert st_clr == 200 and clr["cleared"] is True
    conv3 = clr["conversation_id"]
    assert conv3 not in (conv1, conv2)

    # Export of conv3 has zero messages/questions from conv1/conv2, same physical digest & usage
    _, exp = ctrl.export_investigation(fmt="json")
    exp_text = json.dumps(exp["export"])
    assert "OLD_THREAD_MARKER_ALPHA" not in exp_text
    assert "FAILED_THREAD_MARKER_BETA" not in exp_text
    assert exp["export"]["source"]["physical_digest"] == digest_before
    real_agg = exp["export"]["usage"]["server_aggregate"]["real"]
    assert real_agg["reported_usd"] == pytest.approx(0.002)
    _, listed = ctrl.list_profiles()
    assert len(listed["profiles"]) == 2


# ---------------------------------------------------------------------------
# C06: Delayed response, duplicate request_id, Stop + late settlement, stale IDs
# ---------------------------------------------------------------------------


def test_c06_idempotency_stop_late_settlement_and_stale_guards(tmp_path: Path) -> None:
    """C06: Duplicate request_id replays once; Stop logs late settlement separately; stale 409."""
    entered = threading.Event()
    release = threading.Event()
    calls = {"n": 0}

    def _delayed(method, url, headers, body, timeout_s):
        calls["n"] += 1
        if calls["n"] == 1:
            return _json_resp({
                "model": MODEL_A,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Idempotent answer."},
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0005},
            })
        entered.set()
        release.wait(timeout=5.0)
        return _json_resp({
            "model": MODEL_A,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": "Should not resurrect!",
                    "tool_calls": [{
                        "id": "late-tc",
                        "type": "function",
                        "function": {"name": "inspect_wall", "arguments": "{}"},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 110, "completion_tokens": 25, "cost": 0.0007},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_delayed,
        profile_store_path=tmp_path / "c06-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Duplicate completed request_id returns cached response without executing a second time
    st1, r1 = ctrl.ask(
        conversation_id=conv_id, snapshot_handle=handle, request_id="dup-1", question="First"
    )
    st1_rep, r1_rep = ctrl.ask(
        conversation_id=conv_id, snapshot_handle=handle, request_id="dup-1", question="First"
    )
    assert st1 == 200 and st1_rep == 200
    assert calls["n"] == 1
    assert r1_rep["text"] == r1["text"]

    # Delayed call + Stop + late settlement
    box: dict[str, Any] = {}

    def _worker():
        box["res"] = ctrl.ask(
            conversation_id=conv_id,
            snapshot_handle=handle,
            request_id="slow-stop",
            question="Slow question",
        )

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    assert entered.wait(timeout=3.0)
    ctrl.stop("slow-stop")
    release.set()
    th.join(timeout=3.0)

    st_s, r_s = box["res"]
    assert st_s == 200 and r_s["status"] == "stopped"
    assert calls["n"] == 2  # No tool execution or second provider call after Stop
    assert "Should not resurrect" not in str(r_s.get("text") or "")
    ev_types = [e["type"] for e in r_s["trace"]["events"]]
    assert "accounting_adjustment" in ev_types
    assert sum(1 for t in ev_types if t.startswith("question_") and t != "question_accepted") == 1

    # Stale conversation_id rejected on clear and events
    st_sc, _ = ctrl.clear_conversation(conversation_id="stale-conv-id")
    assert st_sc == 409
    st_se, _ = ctrl.get_events(conversation_id="stale-conv-id")
    assert st_se == 409


# ---------------------------------------------------------------------------
# C07: 10 exchanges with "275 W" criterion -> full vs recent(2) vs current_only
# ---------------------------------------------------------------------------


def test_c07_ten_exchanges_history_projection_full_recent_current_only(tmp_path: Path) -> None:
    """C07: Full keeps Q1 at Q10; recent(2) keeps Q9-Q10 only; current_only drops all prior."""
    wire_calls: list[dict[str, Any]] = []
    store_path = tmp_path / "c07-profiles.json"
    store = ProfileStore(store_path)
    p_full = store.create_profile(
        name="Full", settings={"model": MODEL_A, "history_mode": "full"}
    )
    p_recent = store.create_profile(
        name="Recent 2",
        settings={"model": MODEL_A, "history_mode": "recent", "recent_exchanges": 2},
    )
    p_cur = store.create_profile(
        name="Current only", settings={"model": MODEL_A, "history_mode": "current_only"}
    )

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_simple_reply_transport(calls_log=wire_calls),
        profile_store_path=store_path,
    )
    ctrl.apply_profile(profile_id=p_full["profile_id"], clear_conversation=False)
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Run 9 prior complete exchanges, with "275 W" criterion in Q1
    for i in range(1, 10):
        q_txt = (
            "Design criterion: keep wall heat rate <= 275 W."
            if i == 1
            else f"Follow-up check number {i}."
        )
        st, _ = ctrl.ask(
            conversation_id=conv_id,
            snapshot_handle=handle,
            request_id=f"c07-q{i}",
            question=q_txt,
        )
        assert st == 200

    # Q10 under FULL mode -> Q1 ("275 W") MUST be present in outbound transport messages!
    st10, r10 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c07-q10-full",
        question="Does Q1 criterion still hold?",
    )
    assert st10 == 200
    full_msgs_text = json.dumps(wire_calls[-1]["messages"])
    assert "275 W" in full_msgs_text
    hp_full = r10["trace"]["history_projection"]
    assert hp_full["history_mode"] == "full"
    assert hp_full["excluded_count"] == 0
    assert len(hp_full["included_question_ids"]) == 9

    # Switch to RECENT(2) without clearing -> Q11 receives only Q9 and Q10 (excludes Q1-Q8)
    ctrl.apply_profile(
        profile_id=p_recent["profile_id"], clear_conversation=False, conversation_id=conv_id
    )
    st11, r11 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c07-q11-recent2",
        question="Recent 2 test",
    )
    assert st11 == 200
    recent_msgs_text = json.dumps(wire_calls[-1]["messages"])
    assert "275 W" not in recent_msgs_text
    assert "Follow-up check number 9." in recent_msgs_text
    assert "Does Q1 criterion still hold?" in recent_msgs_text
    hp_rec = r11["trace"]["history_projection"]
    assert hp_rec["history_mode"] == "recent"
    assert hp_rec["included_count"] == 2
    assert hp_rec["excluded_count"] == 8
    assert all(
        e["reason"] == "excluded_by_recent_2_policy" for e in hp_rec["excluded_questions"]
    )

    # Switch to CURRENT_ONLY -> Q12 excludes all prior exchanges
    ctrl.apply_profile(
        profile_id=p_cur["profile_id"], clear_conversation=False, conversation_id=conv_id
    )
    st12, r12 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c07-q12-cur",
        question="Current only test",
    )
    assert st12 == 200
    cur_msgs_text = json.dumps(wire_calls[-1]["messages"])
    assert "275 W" not in cur_msgs_text
    assert "Recent 2 test" not in cur_msgs_text
    hp_cur = r12["trace"]["history_projection"]
    assert hp_cur["history_mode"] == "current_only"
    assert hp_cur["included_count"] == 0
    assert hp_cur["excluded_count"] == 11
    assert all(
        e["reason"] == "excluded_by_current_only_policy" for e in hp_cur["excluded_questions"]
    )


# ---------------------------------------------------------------------------
# C08: Pre-send context budget enforcement, unknown capacity, provider overflow
# ---------------------------------------------------------------------------


def test_c08_context_budget_pre_send_and_provider_overflow(tmp_path: Path) -> None:
    """C08: Known capacity blocks pre-send with 0 truncation/retry; provider overflow handled."""
    calls: list[dict[str, Any]] = []

    def _overflow_transport(method, url, headers, body, timeout_s):
        calls.append(json.loads((body or b"{}").decode("utf-8")))
        return _json_resp(
            {"error": {"message": "maximum context length exceeded for this model"}}, 400
        )

    store_path = tmp_path / "c08-profiles.json"
    store = ProfileStore(store_path)
    p_tight = store.create_profile(
        name="Tight budget",
        settings={
            "model": MODEL_A,
            "max_output_tokens": 1000,
            "context_capacity_tokens": 1024,
        },
    )
    p_unknown = store.create_profile(
        name="Unknown capacity",
        settings={
            "model": MODEL_A,
            "max_output_tokens": 1000,
            "context_capacity_tokens": None,
        },
    )

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_overflow_transport,
        profile_store_path=store_path,
    )
    ctrl.apply_profile(profile_id=p_tight["profile_id"], clear_conversation=False)
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Exceeds known budget BEFORE contacting provider (0 outbound calls)
    st_b, r_b = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c08-budget",
        question="A long engineering question " * 20,
    )
    assert st_b == 400 and r_b["error_code"] == "context_budget_exceeded"
    assert calls == []
    assert r_b["capacity"]["exceeds_capacity"] is True

    # Unknown capacity allows send; provider HTTP 400 overflow reports context_overflow, no retry
    ctrl.apply_profile(
        profile_id=p_unknown["profile_id"], clear_conversation=False, conversation_id=conv_id
    )
    st_ov, r_ov = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c08-overflow",
        question="Test provider overflow",
    )
    assert st_ov == 400 and r_ov["error_code"] == "context_overflow"
    assert len(calls) == 1  # No silent retry!


# ---------------------------------------------------------------------------
# C09: Ordered multi-object references & strict rejection of invalid refs
# ---------------------------------------------------------------------------


def test_c09_ordered_multi_references_and_strict_rejection(tmp_path: Path) -> None:
    """C09: Ordered multi-refs delivered verbatim; invalid refs fail pre-send; single compat."""
    wire_calls: list[dict[str, Any]] = []
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    snap_asym = export_sample_snapshot("wall_asymmetric")
    handle = cache.put(snap)

    hot_id = next(o["id"] for o in snap["objects"] if o["name"] == "HotSlab")
    cold_id = next(o["id"] for o in snap["objects"] if o["name"] == "ColdSlab")
    joint_id = next(o["id"] for o in snap["objects"] if o["name"] == "Joint")
    foreign_id = next(
        o["id"] for o in snap_asym["objects"] if o["id"] not in {hot_id, cold_id, joint_id}
    )

    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_simple_reply_transport(calls_log=wire_calls),
        profile_store_path=tmp_path / "c09-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Ordered multi-reference (HotSlab then Joint, after ColdSlab removed)
    st1, r1 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c09-multi",
        question="Compare these two objects.",
        attached_object_ids=[hot_id, joint_id],
    )
    assert st1 == 200
    user_payload = wire_calls[-1]["messages"][-1]["content"]
    assert user_payload.index(hot_id) < user_payload.index(joint_id)
    assert cold_id not in user_payload
    assert [o["id"] for o in r1["trace"]["attached_objects"]] == [hot_id, joint_id]

    # Single legacy scalar remains compatible
    st2, r2 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="c09-single",
        question="Check single ref",
        attached_object_id=cold_id,
    )
    assert st2 == 200
    assert [o["id"] for o in r2["trace"]["attached_objects"]] == [cold_id]

    calls_before_invalid = len(wire_calls)
    # Duplicate, stale, foreign, too-many (>16), and ambiguous scalar+list ALL reject pre-send
    stale_codes = {"stale_or_foreign_reference", "invalid_attachment"}
    for bad_kwargs, expected_codes in [
        ({"attached_object_ids": [hot_id, hot_id]}, {"duplicate_reference"}),
        ({"attached_object_ids": ["nonexistent-id"]}, stale_codes),
        ({"attached_object_ids": [foreign_id]}, stale_codes),
        ({"attached_object_ids": [f"fake-{i}" for i in range(17)]}, {"references_too_large"}),
        (
            {"attached_object_id": hot_id, "attached_object_ids": [joint_id]},
            {"ambiguous_references"},
        ),
    ]:
        st_bad, r_bad = ctrl.ask(
            conversation_id=conv_id,
            snapshot_handle=handle,
            request_id=f"c09-bad-{len(bad_kwargs)}-{bad_kwargs}",
            question="Should reject",
            **bad_kwargs,
        )
        assert st_bad == 400 and r_bad["error_code"] in expected_codes
    assert len(wire_calls) == calls_before_invalid


# ---------------------------------------------------------------------------
# C10: Owner-managed billing (no spend denial, unknown stays unknown, zero stays 0)
# ---------------------------------------------------------------------------


def test_c10_advisory_spending_uncapped_missing_cost_zero_cost_and_provider_402(
    tmp_path: Path,
) -> None:
    """C10: No spend-based local denial, no /key probe, unknown!=0, provider 402 visible."""
    seq = {"n": 0}
    urls: list[str] = []

    def _t(method, url, headers, body, timeout_s):
        urls.append(f"{method} {url}")
        seq["n"] += 1
        if seq["n"] == 1:
            # Missing cost & partial tokens
            return _json_resp({
                "model": MODEL_A,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "One"},
                }],
                "usage": {"prompt_tokens": 100},
            })
        if seq["n"] == 2:
            # Explicit zero cost ($0.0)
            return _json_resp({
                "model": MODEL_A,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Two"},
                }],
                "usage": {"prompt_tokens": 120, "completion_tokens": 30, "cost": 0.0},
            })
        # Actual provider HTTP 402
        return _json_resp({"error": {"message": "Insufficient credits on OpenRouter"}}, 402)

    cfg = load_openrouter_config({
        "OPENROUTER_API_KEY": FAKE_KEY,
        "THERMALFEA_OPENROUTER_MODEL": MODEL_A,
    })
    assert cfg.max_usd is None
    assert cfg.configured is True

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        cfg, cache, transport=_t, profile_store_path=tmp_path / "c10-profiles.json"
    )
    st_a, auth = ctrl.authorize(handle)
    assert st_a == 200
    assert urls == []  # Never calls GET /api/v1/key

    conv_id = auth["conversation_id"]
    st1, r1 = ctrl.ask(
        conversation_id=conv_id, snapshot_handle=handle, request_id="c10-1", question="Q1"
    )
    assert st1 == 200 and r1["usage"]["cost_usd"] is None
    assert r1["spending"]["unknown_charge"] is True

    # Next authorized ask is ALLOWED despite unknown_charge and absent max_usd
    st2, r2 = ctrl.ask(
        conversation_id=conv_id, snapshot_handle=handle, request_id="c10-2", question="Q2"
    )
    assert st2 == 200 and r2["usage"]["cost_usd"] == 0.0

    # Real provider HTTP 402 error remains visible
    st3, r3 = ctrl.ask(
        conversation_id=conv_id, snapshot_handle=handle, request_id="c10-3", question="Q3"
    )
    assert st3 == 502 and r3["error_code"] == "insufficient_credit"


# ---------------------------------------------------------------------------
# C11: Finite execution guards & repeated identical failure guard
# ---------------------------------------------------------------------------


def test_c11_repeated_failure_guard_and_no_authority_escalation(tmp_path: Path) -> None:
    """C11: Repeated identical rejected tool call halts cleanly and retains valid calcs."""
    turn_n = {"n": 0}

    def _repeat_fail(method, url, headers, body, timeout_s):
        turn_n["n"] += 1
        if turn_n["n"] == 1:
            # First do one valid calc + one bad call
            tcs = [
                {
                    "id": "ok-1",
                    "type": "function",
                    "function": {"name": "compare_joint", "arguments": '{"h_W_m2K": 2000}'},
                },
                {
                    "id": "bad-1",
                    "type": "function",
                    "function": {
                        "name": "compare_joint",
                        "arguments": '{"h_W_m2K": 500, "joint_id": "r6"}',
                    },
                },
            ]
        else:
            tcs = [{
                "id": f"bad-{turn_n['n']}",
                "type": "function",
                "function": {
                    "name": "compare_joint",
                    "arguments": '{"h_W_m2K": 500, "joint_id": "r6"}',
                },
            }]
        return _json_resp({
            "model": MODEL_A,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {"role": "assistant", "content": None, "tool_calls": tcs},
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 30, "cost": 0.0002},
        })

    store_path = tmp_path / "c11-profiles.json"
    store = ProfileStore(store_path)
    p = store.create_profile(
        name="Guard 2",
        settings={
            "model": MODEL_A,
            "max_provider_calls_per_ask": 6,
            "max_tool_calls_per_ask": 10,
            "repeated_failure_guard": 2,
        },
    )
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_repeat_fail,
        profile_store_path=store_path,
    )
    ctrl.apply_profile(profile_id=p["profile_id"], clear_conversation=False)
    _, auth = ctrl.authorize(handle)
    st, r = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="c11-guard",
        question="Looping bad joint_id",
    )
    assert st == 200 and r["status"] == "partial"
    assert r["termination"] == "repeated_failure_guard"
    assert len(r["calculations"]) == 1  # Valid calc retained!
    assert r["trace"]["counts"]["tool_rejected"] == 2
    assert turn_n["n"] == 2  # Halted on 2nd identical failure, well below 6 calls


# ---------------------------------------------------------------------------
# C12 & C14: Live pre-completion event stream, cursor resync, failure modes
# ---------------------------------------------------------------------------


def test_c12_c14_live_events_before_completion_and_cursor_resync(tmp_path: Path) -> None:
    """C12/C14: Start events visible while in-flight; after_seq cursor resyncs with no dupes."""
    entered = threading.Event()
    release = threading.Event()

    def _slow_ok(method, url, headers, body, timeout_s):
        entered.set()
        release.wait(timeout=5.0)
        return _json_resp({
            "model": MODEL_A,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Done after delay."},
            }],
            "usage": {"prompt_tokens": 180, "completion_tokens": 40, "cost": 0.0003},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_slow_ok,
        profile_store_path=tmp_path / "c12-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    box: dict[str, Any] = {}
    th = threading.Thread(
        target=lambda: box.setdefault(
            "res",
            ctrl.ask(
                conversation_id=conv_id,
                snapshot_handle=handle,
                request_id="c12-live",
                question="Delayed check",
            ),
        ),
        daemon=True,
    )
    th.start()
    assert entered.wait(timeout=3.0)

    # Poll events BEFORE completion -> must already see question_accepted & provider_started!
    st_ev1, ev1 = ctrl.get_events(conversation_id=conv_id, request_id="c12-live", after_seq=0)
    assert st_ev1 == 200
    types_mid = [e["type"] for e in ev1["events"]]
    assert "question_accepted" in types_mid
    assert "provider_started" in types_mid
    assert "question_completed" not in types_mid
    mid_cursor = ev1["last_seq"]

    release.set()
    th.join(timeout=3.0)
    assert box["res"][0] == 200

    # Reconnect with prior cursor -> receives ONLY new events, monotonic, no duplicates
    st_ev2, ev2 = ctrl.get_events(
        conversation_id=conv_id, request_id="c12-live", after_seq=mid_cursor
    )
    assert st_ev2 == 200
    assert all(e["seq"] > mid_cursor for e in ev2["events"])
    assert any(e["type"] == "question_completed" for e in ev2["events"])

    # Full resync (after_seq=0) matches mid + tail exactly
    st_full, ev_full = ctrl.get_events(conversation_id=conv_id, request_id="c12-live", after_seq=0)
    assert st_full == 200
    combined_seqs = [e["seq"] for e in ev1["events"]] + [e["seq"] for e in ev2["events"]]
    assert [e["seq"] for e in ev_full["events"]] == combined_seqs


# ---------------------------------------------------------------------------
# C13: WB-18 interrupted accounting before any metadata & midway through call
# ---------------------------------------------------------------------------


def test_c13_wb18_interrupted_unobserved_and_midway_accounting(tmp_path: Path) -> None:
    """C13: Stop before metadata records unobserved call; midway preserves known subtotal + calc."""
    entered1 = threading.Event()
    release1 = threading.Event()
    entered2 = threading.Event()
    release2 = threading.Event()
    call_n = {"n": 0}

    def _t(method, url, headers, body, timeout_s):
        call_n["n"] += 1
        if call_n["n"] == 1:
            entered1.set()
            release1.wait(timeout=5.0)
            raise OpenRouterError("provider_timeout", "Timed out after stop", uncertain_charge=True)
        if call_n["n"] == 2:
            # First call of Q2 succeeds with a calculation and confirmed zero cost
            return _json_resp({
                "model": MODEL_A,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "mid-tc",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"h_W_m2K": 2000}',
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 140, "completion_tokens": 35, "cost": 0.0},
            })
        entered2.set()
        release2.wait(timeout=5.0)
        raise OpenRouterError("provider_timeout", "Timed out on second call", uncertain_charge=True)

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_t,
        profile_store_path=tmp_path / "c13-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Case 1: Stop before any metadata arrives
    box1: dict[str, Any] = {}
    t1 = threading.Thread(
        target=lambda: box1.setdefault(
            "res",
            ctrl.ask(
                conversation_id=conv_id,
                snapshot_handle=handle,
                request_id="c13-q1",
                question="Stop immediately",
            ),
        ),
        daemon=True,
    )
    t1.start()
    assert entered1.wait(timeout=3.0)
    ctrl.stop("c13-q1")
    release1.set()
    t1.join(timeout=3.0)

    usage1 = ctrl.status_payload("")["usage"]["real"]
    assert usage1["unobserved_in_flight_calls"] == 1
    assert usage1["interrupted_questions"] == 1

    # Case 2: Stop midway after call #1 completed with calc + confirmed 0.0 cost
    box2: dict[str, Any] = {}
    t2 = threading.Thread(
        target=lambda: box2.setdefault(
            "res",
            ctrl.ask(
                conversation_id=conv_id,
                snapshot_handle=handle,
                request_id="c13-q2",
                question="Stop midway",
            ),
        ),
        daemon=True,
    )
    t2.start()
    assert entered2.wait(timeout=3.0)
    ctrl.stop("c13-q2")
    release2.set()
    t2.join(timeout=3.0)

    st2, r2 = box2["res"]
    assert st2 == 200 and r2["status"] == "stopped"
    assert len(r2["calculations"]) == 1  # Completed calc preserved!
    usage2 = ctrl.status_payload("")["usage"]["real"]
    assert usage2["prompt_tokens"] == 140
    assert usage2["completion_tokens"] == 35
    assert usage2["reported_usd"] == 0.0  # Confirmed zero stays zero
    assert usage2["unobserved_in_flight_calls"] == 2
    assert usage2["interrupted_questions"] == 2


# ---------------------------------------------------------------------------
# C15: Canonical JSON & Markdown export validation + committed golden files
# ---------------------------------------------------------------------------


def _run_fixture_three_turn_recovery(tmp_path: Path) -> tuple[dict[str, Any], str]:
    """Run the canonical 3-question offline fixture sequence and return (export_json, markdown)."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        make_offline_fixture_config(),
        cache,
        transport=make_offline_fixture_transport(),
        profile_store_path=tmp_path / "golden-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]
    for idx, q in enumerate(
        [
            "Explain the baseline wall in a table.",
            "Estimate the impact on heat transfer if the HotSlab was twice as thick.",
            (
                "Can you independently verify your estimate of 250 W using the engineering "
                "calculation tools available to you? Explain your verification method and "
                "identify any limitations in its applicability."
            ),
        ],
        start=1,
    ):
        st, r = ctrl.ask(
            conversation_id=conv_id,
            snapshot_handle=handle,
            request_id=f"golden-q{idx}",
            question=q,
        )
        assert st == 200 and r["ok"] is True

    st_exp, exp_resp = ctrl.export_investigation(fmt="both", display_temp_unit="K")
    assert st_exp == 200 and exp_resp["ok"] is True
    return exp_resp["export"], exp_resp["markdown"]


def test_c15_export_contract_validation_redaction_and_golden_files(tmp_path: Path) -> None:
    """C15: Validate all 15 export sections, redaction, and compare against golden files."""
    exp_doc, exp_md = _run_fixture_three_turn_recovery(tmp_path)

    # All 15 required sections & zero validation errors
    assert exp_doc["schema"] == EXPORT_SCHEMA
    for sec in REQUIRED_TOP_LEVEL_SECTIONS:
        assert sec in exp_doc
    errs = validate_investigation_export(exp_doc)
    assert errs == [], f"Export validation errors: {errs}"

    # Verify Q3 recovery sequence exact numbers (7145 / 1290 / 487 / 803 / $0.0058)
    q3 = exp_doc["questions"][2]
    q3_usage = exp_doc["usage"]["per_question"][2]
    assert [inv["prompt_tokens"] for inv in q3["invocations"]] == [1488, 2305, 3352]
    assert q3_usage["prompt_tokens"] == 7145
    assert q3_usage["completion_tokens"] == 1290
    assert q3_usage["reasoning_tokens"] == 487
    assert q3_usage["non_reasoning_completion_tokens"] == 803
    assert q3_usage["reported_usd"] == pytest.approx(0.0058)

    attempts = q3["attempts"]
    assert attempts[1]["status"] == "rejected"
    assert attempts[1]["recovery"]["status"] == "corrected"
    assert attempts[2]["status"] == "ok"
    assert attempts[3]["status"] == "ok"

    # Evidence distinguishes literal 50 K joint trial from derived 25 K
    q3_ev = [e for e in exp_doc["evidence"] if e["calculation_id"] in q3["evidence_ids"]]
    assert any(
        e["si_outputs"]["Q_W"] == pytest.approx(250.0)
        and e["si_outputs"]["dT_joint_K"] == pytest.approx(50.0)
        for e in q3_ev
    )
    assert "25.00 K" in q3["response_text"] or "25 K" in q3["response_text"]

    # Zero sensitive sentinels (hidden system prompt body, API keys, snapshot handle)
    raw_json = json.dumps(exp_doc)
    assert WALL_SYSTEM_PROMPT[:80] not in raw_json
    assert WALL_SYSTEM_PROMPT[:80] not in exp_md
    assert "sk-or-" not in raw_json
    assert "sk-or-" not in exp_md

    # Verify Markdown re-renders cleanly and contains required headings & JSON crosswalk
    md2 = render_investigation_markdown(exp_doc)
    for heading in (
        "## 1. Experiment Setup & Prerequisites",
        "## 2. Profiles Used",
        "## 3. Model & Settings Transitions",
        "## 4. Per-Question Timeline & Tool Outcomes",
        "## 5. Verified Tool Evidence (SI Units)",
        "## 6. Usage & Coverage Summary",
        "## 7. Redactions, Availability & Limitations",
        "## 8. JSON ID Crosswalk",
    ):
        assert heading in md2
    assert q3["question_id"] in md2

    # Compare structural invariants against committed synthetic golden files
    golden_json_path = GOLDEN_DIR / "investigation_recovery.json"
    golden_md_path = GOLDEN_DIR / "investigation_recovery.md"
    assert golden_json_path.exists(), f"Missing golden file {golden_json_path}"
    assert golden_md_path.exists(), f"Missing golden file {golden_md_path}"

    golden_doc = json.loads(golden_json_path.read_text(encoding="utf-8"))
    assert validate_investigation_export(golden_doc) == []
    assert golden_doc["schema"] == EXPORT_SCHEMA
    gq3_usage = golden_doc["usage"]["per_question"][2]
    assert gq3_usage["prompt_tokens"] == 7145
    assert gq3_usage["completion_tokens"] == 1290
    assert gq3_usage["reasoning_tokens"] == 487
    assert gq3_usage["non_reasoning_completion_tokens"] == 803
    assert gq3_usage["reported_usd"] == pytest.approx(0.0058)
    assert golden_doc["source"]["physical_digest"] == exp_doc["source"]["physical_digest"]
    golden_md = golden_md_path.read_text(encoding="utf-8")
    assert "1488" in golden_md and "2305" in golden_md and "3352" in golden_md
    assert "0.003500" in golden_md


# ---------------------------------------------------------------------------
# C16: HTTP guard negatives on all new 2C.0 routes & imported-file isolation
# ---------------------------------------------------------------------------


def test_c16_http_guards_on_all_new_routes_and_imported_isolation(tmp_path: Path) -> None:
    """C16: All new /api/live/* routes reject bad Origin/token/body; imported file isolated."""
    cfg = OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A)
    server, base, _ = _start_server(
        tmp_path, sample_key="wall", live_config=cfg, live_transport=_simple_reply_transport()
    )
    try:
        hdrs, csrf = _auth_headers(base)
        new_routes = [
            "/api/live/events",
            "/api/live/context_preview",
            "/api/live/profiles/list",
            "/api/live/profiles/save",
            "/api/live/profiles/apply",
            "/api/live/clear",
            "/api/live/export",
        ]
        for route in new_routes:
            # Missing CSRF token -> 403
            st_tok, _, _ = _http_req(
                base,
                route,
                method="POST",
                headers={"Content-Type": "application/json", "Origin": base},
                body=b"{}",
            )
            assert st_tok == 403, f"{route} allowed missing token"

            # Foreign Origin -> 403
            st_ori, _, _ = _http_req(
                base,
                route,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-ThermalFEA-Token": csrf,
                    "Origin": "http://evil.example",
                },
                body=b"{}",
            )
            assert st_ori == 403, f"{route} allowed foreign Origin"

            # Cross-site Sec-Fetch-Site -> 403
            st_sfs, _, _ = _http_req(
                base,
                route,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-ThermalFEA-Token": csrf,
                    "Sec-Fetch-Site": "cross-site",
                },
                body=b"{}",
            )
            assert st_sfs == 403, f"{route} allowed cross-site Sec-Fetch-Site"

        # Profile save rejects authority-escalation settings over HTTP
        st_esc, _, eraw = _http_req(
            base,
            "/api/live/profiles/save",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "action": "create",
                "name": "Bad Escalation",
                "settings": {"model": MODEL_A, "run_solver": True},
            }).encode("utf-8"),
        )
        assert st_esc == 400
        assert "not permitted" in eraw.decode("utf-8").lower()
    finally:
        server.shutdown()
        server.server_close()

    # Imported .tfea file remains isolated from live authorization
    st_study = open_study(tmp_path / "c16.tfstudy", create=True, title="C16")
    try:
        build_two_slab_wall(st_study, name="Imported C16", confirm=False)
        model, _ = st_study.session.snapshot()
    finally:
        st_study.close()
    tfea = tmp_path / "c16.tfea"
    api.save(model, tfea)

    server2, base2, _ = _start_server(
        tmp_path, sample_key=None, model_path=tfea, live_config=cfg
    )
    try:
        _, _, raw = _http_req(base2, "/api/snapshot")
        handle = json.loads(raw.decode("utf-8"))["meta"]["snapshot_handle"]
        hdrs2, _ = _auth_headers(base2)
        st_imp, _, _ = _http_req(
            base2,
            "/api/live/authorize",
            method="POST",
            headers=hdrs2,
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st_imp == 403
    finally:
        server2.shutdown()
        server2.server_close()


# ---------------------------------------------------------------------------
# C17: Physics invariants across Reference & Asymmetric walls
# ---------------------------------------------------------------------------


def test_c17_reference_and_asymmetric_physics_invariants(tmp_path: Path) -> None:
    """C17: Reference 333.33 W / 33.33 K; h=500 -> 250 W / 50 K; Asymmetric 53.33 W / 22.22 K."""
    cache = SnapshotCache()
    snap_ref = export_sample_snapshot("wall")
    snap_asym = export_sample_snapshot("wall_asymmetric")
    h_ref = cache.put(snap_ref)
    h_asym = cache.put(snap_asym)

    ctrl = LiveWorkbenchController(
        make_offline_fixture_config(),
        cache,
        transport=make_offline_fixture_transport(),
        profile_store_path=tmp_path / "c17-profiles.json",
    )

    # Reference wall baseline & h=500 joint trial
    _, auth_ref = ctrl.authorize(h_ref)
    cid_ref = auth_ref["conversation_id"]
    _, r_base = ctrl.ask(
        conversation_id=cid_ref,
        snapshot_handle=h_ref,
        request_id="c17-ref-base",
        question="Explain the baseline wall in a table.",
    )
    base_calc = r_base["calculations"][0]
    assert base_calc["primary"]["Q_W"] == pytest.approx(1000.0 / 3.0, rel=1e-4)
    assert base_calc["primary"]["dT_joint_K"] == pytest.approx(100.0 / 3.0, rel=1e-4)

    _, r_500 = ctrl.ask(
        conversation_id=cid_ref,
        snapshot_handle=h_ref,
        request_id="c17-ref-500",
        question=(
            "Can you independently verify your estimate of 250 W using the engineering "
            "calculation tools available to you? Explain your verification method and "
            "identify any limitations in its applicability."
        ),
    )
    c500 = r_500["calculations"][-1]
    assert c500["primary"]["Q_W"] == pytest.approx(250.0, rel=1e-4)
    assert c500["primary"]["dT_joint_K"] == pytest.approx(50.0, rel=1e-4)

    # Asymmetric baseline: 53.33 W, 22.22 K joint drop, implicit zero flux above, explicit below
    _, auth_asym = ctrl.authorize(h_asym)
    cid_asym = auth_asym["conversation_id"]
    _, r_asym = ctrl.ask(
        conversation_id=cid_asym,
        snapshot_handle=h_asym,
        request_id="c17-asym-base",
        question="Explain the baseline wall in a table.",
    )
    ca = r_asym["calculations"][0]
    assert ca["primary"]["Q_W"] == pytest.approx(160.0 / 3.0, rel=1e-4)
    assert ca["primary"]["dT_joint_K"] == pytest.approx(200.0 / 9.0, rel=1e-4)
    assert ca["assumptions"]["hasUnassignedEdge"] is True
    assert ca["inputs"]["uncoveredEdgeGroups"] >= 1
    assert "implicit q = 0" in ca["assumptions"]["boundaryBasis"].lower()
    assert "fem" not in str(ca.get("method") or "").lower()
