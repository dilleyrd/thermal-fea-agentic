"""Offline regression tests for ThermalFEA Workbench Increment 2C.0.1 (WB-19 to WB-22).

All tests run 100% offline with isolated temporary profile stores and injected fake
transports. Zero real OpenRouter calls, credential access, or spending occur.
"""

from __future__ import annotations

import copy
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from thermalfea.study.openrouter_adapter import (
    OpenRouterConfig,
    chat_completion,
    classify_model_identity,
    parse_reported_model_id,
)
from thermalfea.study.samples import SAMPLES
from thermalfea.study.workbench import create_workbench_server, export_sample_snapshot
from thermalfea.study.workbench_export import (
    render_investigation_markdown,
    validate_investigation_export,
)
from thermalfea.study.workbench_live import (
    LiveWorkbenchController,
    SnapshotCache,
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from thermalfea.study.workbench_profiles import ProfileStore

FAKE_KEY = "sk-or-v1-disposable-2c01-offline-secret-0001"
MODEL_A = "vendor-a/wall-eval-a"
MODEL_B = "vendor-b/wall-eval-b"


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
    live_config: OpenRouterConfig,
    live_transport: Any,
):
    loader = lambda s: export_sample_snapshot(s if s in SAMPLES else "wall")  # noqa: E731
    avail = [
        {"key": k, "label": SAMPLES[k]["label"], "description": SAMPLES[k]["description"]}
        for k in ("wall", "wall_asymmetric")
    ]
    server = create_workbench_server(
        loader,
        host="127.0.0.1",
        port=0,
        available_samples=avail,
        default_sample="wall",
        live_config=live_config,
        live_transport=live_transport,
        profile_store_path=tmp_path / "profiles.json",
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def _build_recovery_export(tmp_path: Path) -> tuple[dict[str, Any], str]:
    """Generate one fresh valid recovery export matching the 7,145/1,290/487/803/$0.0058 case."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        make_offline_fixture_config(),
        cache,
        transport=make_offline_fixture_transport(),
        profile_store_path=tmp_path / "recovery-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    cid = auth["conversation_id"]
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
        st, res = ctrl.ask(
            conversation_id=cid,
            snapshot_handle=handle,
            request_id=f"rec-q{idx}",
            question=q,
        )
        assert st == 200 and res["ok"] is True
    st_exp, exp = ctrl.export_investigation(fmt="both", display_temp_unit="K")
    assert st_exp == 200 and exp["ok"] is True
    return exp["export"], exp["markdown"]


# ---------------------------------------------------------------------------
# WB-19: Reviewed configuration must equal activated configuration
# ---------------------------------------------------------------------------


def test_wb19_saved_revision_delete_fingerprint_and_http_binding(tmp_path: Path) -> None:
    """WB19-03/04/05/06/07/09/10: Enforce revision & fingerprint binding without state loss."""
    wire_calls: list[dict[str, Any]] = []

    def _rec_transport(method, url, headers, body, timeout_s):
        parsed = json.loads((body or b"{}").decode("utf-8"))
        wire_calls.append(parsed)
        return _json_resp({
            "model": parsed["model"],
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": f"Reply from {parsed['model']}"},
            }],
            "usage": {"prompt_tokens": 110, "completion_tokens": 25, "cost": 0.0002},
        })

    cfg = OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A)
    server, base, _ = _start_server(tmp_path, live_config=cfg, live_transport=_rec_transport)
    try:
        _, _, sraw = _http_req(base, "/api/live/status")
        status0 = json.loads(sraw.decode("utf-8"))
        csrf = status0["csrf_token"]
        hdrs = {"Content-Type": "application/json", "X-ThermalFEA-Token": csrf, "Origin": base}

        _, _, snap_raw = _http_req(base, "/api/snapshot?sample=wall")
        handle = json.loads(snap_raw.decode("utf-8"))["meta"]["snapshot_handle"]

        # Authorize and run Q1 under initial env MODEL_A
        st_a, _, araw = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers=hdrs,
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st_a == 200
        conv_id = json.loads(araw.decode("utf-8"))["conversation_id"]
        st_q1, _, _ = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "wb19-q1",
                "question": "Q1 baseline",
            }).encode("utf-8"),
        )
        assert st_q1 == 200

        # Save Profile P1 v1
        p1_v1_settings = {
            "gateway": "openrouter",
            "model": MODEL_A,
            "reasoning_effort": "low",
            "max_output_tokens": 2048,
            "history_mode": "recent",
            "recent_exchanges": 3,
            "retain_prior_tool_payloads": False,
            "max_provider_calls_per_ask": 4,
            "max_tool_calls_per_ask": 6,
            "repeated_failure_guard": 2,
            "context_capacity_tokens": 32000,
            "advisory_cost_warning_usd": 2.5,
        }
        st_s1, _, s1_raw = _http_req(
            base,
            "/api/live/profiles/save",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "action": "save",
                "name": "Profile P1",
                "settings": p1_v1_settings,
            }).encode("utf-8"),
        )
        assert st_s1 == 200
        p1_v1 = json.loads(s1_raw.decode("utf-8"))["profile"]
        pid = p1_v1["profile_id"]
        fp_v1 = p1_v1["settings_fingerprint"]
        calls_before = len(wire_calls)

        # HTTP apply WITHOUT revision/fingerprint binding is rejected (400)
        st_nb, _, nb_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({"profile_id": pid, "clear_conversation": True}).encode("utf-8"),
        )
        assert st_nb == 400
        assert json.loads(nb_raw.decode("utf-8"))["error_code"] == "missing_review_binding"

        # WB19-05 + WB19-10: Mismatched fingerprint rejects (409) & does NOT clear conversation
        st_fp, _, fp_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "profile_id": pid,
                "expected_profile_revision": 1,
                "expected_settings_fingerprint": "0" * 64,
                "clear_conversation": True,
                "conversation_id": conv_id,
            }).encode("utf-8"),
        )
        assert st_fp == 409
        assert json.loads(fp_raw.decode("utf-8"))["error_code"] == "profile_fingerprint_mismatch"

        # Revise P1 to v2 (changing model to MODEL_B & effort to high) while review holds v1
        p1_v2_settings = {
            **p1_v1_settings,
            "model": MODEL_B,
            "reasoning_effort": "high",
            "max_output_tokens": 4096,
            "history_mode": "full",
            "max_provider_calls_per_ask": 5,
            "max_tool_calls_per_ask": 9,
            "repeated_failure_guard": 4,
            "context_capacity_tokens": 64000,
            "advisory_cost_warning_usd": 4.0,
        }
        st_s2, _, s2_raw = _http_req(
            base,
            "/api/live/profiles/save",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "action": "save",
                "profile_id": pid,
                "expected_revision": 1,
                "name": "Profile P1",
                "settings": p1_v2_settings,
            }).encode("utf-8"),
        )
        assert st_s2 == 200
        p1_v2 = json.loads(s2_raw.decode("utf-8"))["profile"]
        fp_v2 = p1_v2["settings_fingerprint"]
        assert fp_v2 != fp_v1

        # WB19-03 + WB19-10: Confirming stale v1 review fails (409) without clearing conversation
        st_stale, _, stale_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "profile_id": pid,
                "expected_profile_revision": 1,
                "expected_settings_fingerprint": fp_v1,
                "clear_conversation": True,
                "conversation_id": conv_id,
            }).encode("utf-8"),
        )
        assert st_stale == 409
        assert json.loads(stale_raw.decode("utf-8"))["error_code"] == "profile_revision_mismatch"

        # Verify conversation was NOT cleared after failed Clear & apply
        _, _, status_mid_raw = _http_req(base, "/api/live/status")
        status_mid = json.loads(status_mid_raw.decode("utf-8"))
        assert status_mid["conversation_id"] == conv_id

        # WB19-06: Apply reviewed v2 with exact revision + fingerprint succeeds
        st_ok, _, ok_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "profile_id": pid,
                "expected_profile_revision": 2,
                "expected_settings_fingerprint": fp_v2,
                "clear_conversation": False,
                "expected_active_version": status_mid["active_profile_version"],
                "conversation_id": conv_id,
            }).encode("utf-8"),
        )
        assert st_ok == 200
        applied = json.loads(ok_raw.decode("utf-8"))["active_profile"]
        assert applied["revision"] == 2
        assert applied["settings_fingerprint"] == fp_v2
        for k, v in p1_v2_settings.items():
            assert applied["settings"][k] == v

        # Zero provider traffic during save/review/apply!
        assert len(wire_calls) == calls_before

        # WB19-08: NEXT outbound provider request uses reviewed model, max_tokens & reasoning effort
        st_q2, _, _ = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "wb19-q2",
                "question": "Q2 under reviewed v2",
            }).encode("utf-8"),
        )
        assert st_q2 == 200
        sent_q2 = wire_calls[-1]
        assert sent_q2["model"] == MODEL_B
        assert sent_q2["max_tokens"] == 4096
        assert sent_q2["reasoning"] == {"effort": "high"}

        # WB19-04: Save a second profile, delete it before confirm -> 404 without state loss
        st_d1, _, d1_raw = _http_req(
            base,
            "/api/live/profiles/save",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "action": "save",
                "name": "Temp Deleted",
                "settings": p1_v1_settings,
            }).encode("utf-8"),
        )
        temp_p = json.loads(d1_raw.decode("utf-8"))["profile"]
        st_del, _, _ = _http_req(
            base,
            "/api/live/profiles/save",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "action": "delete",
                "profile_id": temp_p["profile_id"],
                "expected_revision": 1,
            }).encode("utf-8"),
        )
        assert st_del == 200
        st_apply_del, _, del_err_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "profile_id": temp_p["profile_id"],
                "expected_profile_revision": 1,
                "expected_settings_fingerprint": temp_p["settings_fingerprint"],
                "clear_conversation": True,
                "conversation_id": conv_id,
            }).encode("utf-8"),
        )
        assert st_apply_del == 404
        assert json.loads(del_err_raw.decode("utf-8"))["error_code"] == "profile_not_found"

        # WB19-07: Ad hoc activation matches every reviewed setting.
        # 2C.0.2 (WB-23): retain_prior_tool_payloads=true is now rejected field-specifically,
        # so the reviewed ad hoc settings use the only supported value (false).
        ad_hoc_settings = {
            **p1_v1_settings,
            "model": "vendor-c/adhoc-eval",
            "reasoning_effort": "medium",
            "max_output_tokens": 3072,
            "history_mode": "current_only",
            "retain_prior_tool_payloads": False,
        }
        st_true, _, true_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "ad_hoc_settings": {**ad_hoc_settings, "retain_prior_tool_payloads": True},
                "ad_hoc_name": "Reviewed Ad Hoc",
                "clear_conversation": False,
                "conversation_id": conv_id,
            }).encode("utf-8"),
        )
        assert st_true == 400
        true_err = json.loads(true_raw.decode("utf-8"))
        assert true_err["error_code"] == "unsupported_setting"
        assert true_err["field"] == "retain_prior_tool_payloads"
        st_ah, _, ah_raw = _http_req(
            base,
            "/api/live/profiles/apply",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "ad_hoc_settings": ad_hoc_settings,
                "ad_hoc_name": "Reviewed Ad Hoc",
                "clear_conversation": False,
                "conversation_id": conv_id,
            }).encode("utf-8"),
        )
        assert st_ah == 200
        ah_prof = json.loads(ah_raw.decode("utf-8"))["active_profile"]
        assert ah_prof["ad_hoc"] is True
        for k, v in ad_hoc_settings.items():
            assert ah_prof["settings"][k] == v

        # WB19-09: Historical snapshots on Q1 & Q2 remain frozen in export
        st_exp, _, exp_raw = _http_req(
            base,
            "/api/live/export",
            method="POST",
            headers=hdrs,
            body=json.dumps({"conversation_id": conv_id, "format": "json"}).encode("utf-8"),
        )
        assert st_exp == 200
        exp_doc = json.loads(exp_raw.decode("utf-8"))["export"]
        assert validate_investigation_export(exp_doc) == []
        assert exp_doc["questions"][0]["profile_ref"] == "ad-hoc-env:v1"
        assert exp_doc["questions"][1]["profile_ref"] == f"{pid}:v2"
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# WB-20: Backend isolation guarantees after Clear & Clear-and-apply
# ---------------------------------------------------------------------------


def test_wb20_clear_isolation_payloads_exports_and_usage_survival(tmp_path: Path) -> None:
    """WB20-07..10: Cleared messages/refs/calcs vanish from payloads/exports; usage survives."""
    wire_calls: list[dict[str, Any]] = []

    def _t(method, url, headers, body, timeout_s):
        parsed = json.loads((body or b"{}").decode("utf-8"))
        wire_calls.append(parsed)
        return _json_resp({
            "model": parsed["model"],
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Ack."},
            }],
            "usage": {"prompt_tokens": 120, "completion_tokens": 30, "cost": 0.0012},
        })

    store_path = tmp_path / "wb20-profiles.json"
    store = ProfileStore(store_path)
    pa = store.create_profile(name="A", settings={"model": MODEL_A})
    pb = store.create_profile(name="B", settings={"model": MODEL_B})

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    hot_id = next(o["id"] for o in snap["objects"] if o["name"] == "HotSlab")

    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY),
        cache,
        transport=_t,
        profile_store_path=store_path,
    )
    ctrl.apply_profile(
        profile_id=pa["profile_id"],
        expected_profile_revision=1,
        expected_settings_fingerprint=pa["settings_fingerprint"],
        clear_conversation=False,
    )
    _, auth = ctrl.authorize(handle)
    c1 = auth["conversation_id"]

    ctrl.ask(
        conversation_id=c1,
        snapshot_handle=handle,
        request_id="wb20-q1",
        question="SECRET_MARKER_BEFORE_CLEAR",
        attached_object_ids=[hot_id],
    )

    # Clear & apply to Profile B
    st_sw, sw = ctrl.apply_profile(
        profile_id=pb["profile_id"],
        expected_profile_revision=1,
        expected_settings_fingerprint=pb["settings_fingerprint"],
        clear_conversation=True,
        conversation_id=c1,
    )
    assert st_sw == 200 and sw["cleared"] is True
    c2 = sw["conversation_id"]
    assert c2 != c1

    # Stale events/export requests against old c1 fail cleanly (409)
    st_old_ev, _ = ctrl.get_events(conversation_id=c1)
    st_old_exp, _ = ctrl.export_investigation(conversation_id=c1, fmt="json")
    assert st_old_ev == 409 and st_old_exp == 409

    # New question in c2 receives zero cleared messages or references
    ctrl.ask(
        conversation_id=c2,
        snapshot_handle=handle,
        request_id="wb20-q2",
        question="Fresh follow-up",
    )
    assert "SECRET_MARKER_BEFORE_CLEAR" not in json.dumps(wire_calls[-1])
    assert hot_id not in json.dumps(wire_calls[-1])

    # Export of c2 contains zero cleared records; server usage preserves total ($0.0024)
    _, exp2 = ctrl.export_investigation(conversation_id=c2, fmt="json")
    doc2 = exp2["export"]
    assert validate_investigation_export(doc2) == []
    assert "SECRET_MARKER_BEFORE_CLEAR" not in json.dumps(doc2)
    assert len(doc2["questions"]) == 1
    assert doc2["usage"]["conversation"]["provider_calls"] == 1
    assert doc2["usage"]["server_aggregate"]["real"]["provider_calls"] == 2
    assert doc2["usage"]["server_aggregate"]["real"]["reported_usd"] == pytest.approx(0.0024)


# ---------------------------------------------------------------------------
# WB-21: Accurate provider-reported model identity
# ---------------------------------------------------------------------------


def test_wb21_model_identity_classification_and_malformed_parsing() -> None:
    """WB21-01..06: Distinguish exact, canonical variant, mismatch, unreported, and malformed."""
    assert classify_model_identity("vendor/model-x", "vendor/model-x") == "exact_match"
    assert (
        classify_model_identity("vendor/model-x", "vendor/model-x-20250514")
        == "accepted_canonical_variant"
    )
    assert (
        classify_model_identity("vendor/model-x", "vendor/model-x:exacto")
        == "accepted_canonical_variant"
    )
    assert classify_model_identity("vendor/model-x", "other/model-y") == "mismatch"
    assert classify_model_identity("vendor/model-x", None) == "unreported"
    assert classify_model_identity("vendor/model-x", "   ") == "unreported"

    # Malformed values never coerce into strings or requested model
    for bad_val in (123, True, {"id": "vendor/m"}, ["vendor/m"], "http://evil.example", "a b"):
        rep, mal = parse_reported_model_id(bad_val)
        assert rep is None and mal is True
    assert parse_reported_model_id(None) == (None, False)
    assert parse_reported_model_id("   ") == (None, False)


@pytest.mark.parametrize(
    ("raw_payload_model", "include_key", "expected_reported", "expected_status", "expected_mal"),
    [
        ("vendor-a/wall-eval-a", True, "vendor-a/wall-eval-a", "exact_match", False),
        (
            "vendor-a/wall-eval-a-20250514",
            True,
            "vendor-a/wall-eval-a-20250514",
            "accepted_canonical_variant",
            False,
        ),
        (None, False, None, "unreported", False),
        (None, True, None, "unreported", False),
        ("   ", True, None, "unreported", False),
        (42, True, None, "unreported", True),
        ({"nested": "vendor-a/wall-eval-a"}, True, None, "unreported", True),
    ],
)
def test_wb21_end_to_end_adapter_controller_trace_and_export(
    tmp_path: Path,
    raw_payload_model: Any,
    include_key: bool,
    expected_reported: str | None,
    expected_status: str,
    expected_mal: bool,
) -> None:
    """WB21-01..08: Consistent model identity from adapter -> trace -> JSON & Markdown export."""
    calls = {"n": 0}

    def _t(method, url, headers, body, timeout_s):
        calls["n"] += 1
        payload: dict[str, Any] = {
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Steady response."},
            }],
            "usage": {"prompt_tokens": 90, "completion_tokens": 20, "cost": 0.0001},
        }
        if include_key:
            payload["model"] = raw_payload_model
        return _json_resp(payload)

    # 1. Raw adapter check
    turn = chat_completion(
        api_key=FAKE_KEY,
        model=MODEL_A,
        messages=[{"role": "user", "content": "hi"}],
        tools=[],
        max_tokens=256,
        transport=_t,
    )
    assert turn.requested_model == MODEL_A
    assert turn.model == expected_reported
    assert turn.model_identity_status == expected_status
    assert turn.model_metadata_malformed is expected_mal

    # 2. Controller -> trace -> export check (single dispatch, no fallback/retry)
    calls["n"] = 0
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_t,
        profile_store_path=tmp_path / "wb21-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    cid = auth["conversation_id"]
    st, r = ctrl.ask(
        conversation_id=cid,
        snapshot_handle=handle,
        request_id="wb21-q1",
        question="Summarize wall",
    )
    assert st == 200 and r["ok"] is True
    assert calls["n"] == 1
    assert r["requested_model"] == MODEL_A
    assert r["provider_reported_model"] == expected_reported
    assert r["model_identity_status"] == expected_status
    inv = r["trace"]["invocations"][0]
    assert inv["requested_model"] == MODEL_A
    assert inv["provider_reported_model"] == expected_reported
    assert inv["actual_model"] == expected_reported
    assert inv["model_identity_status"] == expected_status
    if expected_reported is None:
        assert r["trace"]["models_reported"] == []
        assert r["trace"]["unreported_model_calls"] == 1
    else:
        assert r["trace"]["models_reported"] == [expected_reported]
        assert r["trace"]["unreported_model_calls"] == 0

    st_e, exp = ctrl.export_investigation(conversation_id=cid, fmt="both")
    assert st_e == 200
    doc = exp["export"]
    md = exp["markdown"]
    assert validate_investigation_export(doc) == []
    if expected_status == "unreported":
        assert f"Requested: {MODEL_A} (provider unreported)" in md
        assert any(
            a["path"] == "questions[wb21-q1].invocations[1].provider_reported_model"
            for a in doc["availability"]
        )
    elif expected_status == "accepted_canonical_variant":
        assert f"{MODEL_A} → {expected_reported} (canonical variant)" in md
    assert ctrl.status_payload("")["active_profile"]["settings"]["model"] == MODEL_A


def test_wb21_confirmed_mismatch_still_halts_without_retry(tmp_path: Path) -> None:
    """WB21-03: Confirmed unexpected provider model halts with model_mismatch and 0 retries."""
    calls = {"n": 0}

    def _mm(method, url, headers, body, timeout_s):
        calls["n"] += 1
        return _json_resp({
            "model": "rogue-vendor/other-model",
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Substituted."},
            }],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10, "cost": 0.0001},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=_mm,
        profile_store_path=tmp_path / "wb21-mm-profiles.json",
    )
    _, auth = ctrl.authorize(handle)
    st, r = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="wb21-mm",
        question="Test mismatch",
    )
    assert st == 502 and r["error_code"] == "model_mismatch"
    assert r["model_identity_status"] == "mismatch"
    assert r["provider_reported_model"] == "rogue-vendor/other-model"
    assert calls["n"] == 1
    assert ctrl.status_payload("")["active_profile"]["settings"]["model"] == MODEL_A


# ---------------------------------------------------------------------------
# WB-22: Investigation export cross-record consistency validation
# ---------------------------------------------------------------------------


def test_wb22_recovery_export_corruptions_and_legitimate_incomplete_cases(tmp_path: Path) -> None:
    """WB22-01..15: Reject every inconsistent export; accept valid complete & incomplete exports."""
    base_doc, base_md = _build_recovery_export(tmp_path)

    # WB22-01: Unmodified recovery export passes and preserves established totals
    assert validate_investigation_export(base_doc) == []
    q3_u = base_doc["usage"]["per_question"][2]
    assert q3_u["provider_calls"] == 3
    assert q3_u["tool_attempts"] == 4
    assert q3_u["tool_rejected"] == 1
    assert q3_u["prompt_tokens"] == 7145
    assert q3_u["completion_tokens"] == 1290
    assert q3_u["reasoning_tokens"] == 487
    assert q3_u["non_reasoning_completion_tokens"] == 803
    assert q3_u["reported_usd"] == pytest.approx(0.0058)
    assert "25.00 K" in base_md and "50.00 K" in base_md

    # WB22-02: Remove context records from completed Q3
    d02 = copy.deepcopy(base_doc)
    d02["questions"][2]["context"] = []
    e02 = validate_investigation_export(d02)
    assert e02 and any("context" in e.lower() and "rec-q3" in e for e in e02)

    # WB22-03: Remove execution events from completed Q3
    d03 = copy.deepcopy(base_doc)
    d03["questions"][2]["events"] = []
    e03 = validate_investigation_export(d03)
    assert e03 and any("empty events" in e.lower() for e in e03)

    # WB22-04: Remove provider invocations while preserving usage claims
    d04 = copy.deepcopy(base_doc)
    d04["questions"][2]["invocations"] = []
    e04 = validate_investigation_export(d04)
    assert e04 and any("empty invocations" in e.lower() for e in e04)
    assert any("provider_calls" in e for e in e04)

    # WB22-05: Duplicate and out-of-order event sequence numbers
    d05a = copy.deepcopy(base_doc)
    d05a["questions"][2]["events"][1]["seq"] = d05a["questions"][2]["events"][0]["seq"]
    assert any("monotonic" in e.lower() for e in validate_investigation_export(d05a))
    d05b = copy.deepcopy(base_doc)
    d05b["questions"][2]["events"][0], d05b["questions"][2]["events"][1] = (
        d05b["questions"][2]["events"][1],
        d05b["questions"][2]["events"][0],
    )
    assert any("monotonic" in e.lower() for e in validate_investigation_export(d05b))

    # WB22-06: Remove terminal event OR duplicate terminal event
    d06a = copy.deepcopy(base_doc)
    d06a["questions"][2]["events"] = [
        ev for ev in d06a["questions"][2]["events"] if ev["type"] != "question_completed"
    ]
    assert any("terminal event" in e.lower() for e in validate_investigation_export(d06a))
    d06b = copy.deepcopy(base_doc)
    dup_term = copy.deepcopy(d06b["questions"][2]["events"][-1])
    dup_term["seq"] = dup_term["seq"] + 1
    d06b["questions"][2]["events"].append(dup_term)
    d06b["export"]["cutoff_sequences_by_question"]["rec-q3"] = dup_term["seq"]
    assert any("terminal event" in e.lower() for e in validate_investigation_export(d06b))

    # WB22-07: Incorrect export cutoff
    d07 = copy.deepcopy(base_doc)
    d07["export"]["cutoff_sequences_by_question"]["rec-q3"] = 999
    assert any("cutoff" in e.lower() for e in validate_investigation_export(d07))

    # WB22-08: Tool attempt associated with nonexistent invocation
    d08 = copy.deepcopy(base_doc)
    d08["questions"][2]["attempts"][0]["invocation_index"] = 99
    assert any("nonexistent invocation" in e.lower() for e in validate_investigation_export(d08))

    # WB22-09: Evidence associated with wrong question or wrong attempt
    d09a = copy.deepcopy(base_doc)
    d09a["evidence"][-1]["source_question_id"] = "rec-q1"
    assert any("source_question_id" in e for e in validate_investigation_export(d09a))
    d09b = copy.deepcopy(base_doc)
    d09b["evidence"][-1]["source_attempt_index"] = 1
    assert any("source_attempt_index" in e for e in validate_investigation_export(d09b))

    # WB22-10: Remove referenced profile OR tamper settings_fingerprint
    d10a = copy.deepcopy(base_doc)
    d10a["profiles"] = []
    assert any("profile_ref" in e for e in validate_investigation_export(d10a))
    d10b = copy.deepcopy(base_doc)
    d10b["profiles"][0]["settings_fingerprint"] = "f" * 64
    assert any("settings_fingerprint" in e for e in validate_investigation_export(d10b))

    # WB22-11: Contradictory provider counts, token totals, or coverage counts
    d11a = copy.deepcopy(base_doc)
    d11a["usage"]["per_question"][2]["prompt_tokens"] = 9999
    assert any("prompt_tokens" in e for e in validate_investigation_export(d11a))
    d11b = copy.deepcopy(base_doc)
    d11b["usage"]["conversation"]["cost_known_calls"] = 1
    assert any("cost_known_calls" in e for e in validate_investigation_export(d11b))

    # WB22-12: Mark an incomplete execution as complete
    # (2C.0.2: also mirror the additive WB-25 intent fields a real stopped record carries.)
    def _as_unfinished(q: dict[str, Any], *, running: bool) -> None:
        q["intent"] = None if running else "unknown"
        q["intent_basis"] = None if running else "unknown"
        q["next_action"] = None if running else "unknown"
        q["clarification"] = False
        q["intent_signal"] = None if running else {"status": "not_evaluated", "value": None}
        q["intent_inference"] = None
        for ev in q["events"]:
            for k in ("intent", "intent_basis", "next_action", "intent_signal_status"):
                ev.get("payload", {}).pop(k, None)

    stopped_with_answer = copy.deepcopy(base_doc)
    stopped_with_answer["questions"][2]["status"] = "stopped"
    stopped_with_answer["questions"][2]["incomplete"] = True
    stopped_with_answer["questions"][2]["events"][-1]["type"] = "question_stopped"
    stopped_with_answer["export"]["complete"] = False
    assert any(
        "cannot claim intent" in e for e in validate_investigation_export(stopped_with_answer)
    )

    d12 = copy.deepcopy(base_doc)
    d12["questions"][2]["status"] = "stopped"
    d12["questions"][2]["incomplete"] = True
    d12["questions"][2]["events"][-1]["type"] = "question_stopped"
    _as_unfinished(d12["questions"][2], running=False)
    d12["export"]["complete"] = True
    assert any("export.complete" in e for e in validate_investigation_export(d12))

    # WB22-13: Legitimately stopped & in-progress exports remain VALID
    d13_stopped = copy.deepcopy(d12)
    d13_stopped["export"]["complete"] = False
    assert validate_investigation_export(d13_stopped) == []

    d13_running = copy.deepcopy(base_doc)
    d13_running["questions"][2]["status"] = "running"
    d13_running["questions"][2]["incomplete"] = True
    _as_unfinished(d13_running["questions"][2], running=True)
    d13_running["questions"][2]["events"] = [
        ev for ev in d13_running["questions"][2]["events"] if ev["type"] != "question_completed"
    ]
    d13_running["export"]["cutoff_sequences_by_question"]["rec-q3"] = (
        d13_running["questions"][2]["events"][-1]["seq"]
    )
    d13_running["export"]["complete"] = False
    assert validate_investigation_export(d13_running) == []

    # WB22-14: Unreported model identity + unknown usage valid when disclosed, invalid if hidden
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl_un = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=MODEL_A),
        cache,
        transport=lambda m, u, h, b, t: _json_resp({
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "No model or cost metadata."},
            }],
            "usage": {"prompt_tokens": 80, "completion_tokens": 15},
        }),
        profile_store_path=tmp_path / "wb22-14-profiles.json",
    )
    _, auth_un = ctrl_un.authorize(handle)
    ctrl_un.ask(
        conversation_id=auth_un["conversation_id"],
        snapshot_handle=handle,
        request_id="wb22-un",
        question="Test unreported",
    )
    _, exp_un = ctrl_un.export_investigation(fmt="json")
    doc_un = exp_un["export"]
    assert validate_investigation_export(doc_un) == []
    # Stripping availability disclosure must fail validation
    doc_un_bad = copy.deepcopy(doc_un)
    doc_un_bad["availability"] = []
    errs_un = validate_investigation_export(doc_un_bad)
    assert any("provider_reported_model" in e for e in errs_un)
    assert any("cost_usd" in e for e in errs_un)
    assert render_investigation_markdown(doc_un)  # Renders cleanly without error

    # WB22-15: Malformed nested structures return clean validation errors (no unhandled exceptions)
    for mutator in [
        lambda d: d.__setitem__("questions", "not-a-list"),
        lambda d: d["questions"].__setitem__(0, "not-a-dict"),
        lambda d: d["questions"][2].__setitem__("events", [None, 42]),
        lambda d: d["questions"][2].__setitem__("invocations", ["bad"]),
        lambda d: d["questions"][2].__setitem__("attempts", [123]),
        lambda d: d.__setitem__("usage", None),
        lambda d: d.__setitem__("profiles", ["bad"]),
        lambda d: d.__setitem__("evidence", [None]),
    ]:
        bad = copy.deepcopy(base_doc)
        mutator(bad)
        errs = validate_investigation_export(bad)
        assert isinstance(errs, list) and len(errs) >= 1
