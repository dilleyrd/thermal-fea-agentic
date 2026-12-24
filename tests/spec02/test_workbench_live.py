"""Offline tests for ThermalFEA Workbench Increment 2B (Live OpenRouter read-only path).

All tests use injectable fake outbound HTTP transports with disposable fake credentials
and assert zero unexpected remote traffic.
"""

from __future__ import annotations

import json
import math
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from thermalfea import api
from thermalfea.study import open_study
from thermalfea.study.openrouter_adapter import (
    DEFAULT_MAX_OUTPUT_TOKENS,
    DEFAULT_MAX_PROVIDER_CALLS_PER_ASK,
    DEFAULT_MAX_TOOL_CALLS_PER_ASK,
    OPENROUTER_API_BASE,
    OpenRouterConfig,
    OpenRouterError,
    check_key_limits,
    load_openrouter_config,
)
from thermalfea.study.samples import SAMPLES, build_two_slab_wall
from thermalfea.study.workbench import (
    create_workbench_server,
    export_model_file_snapshot,
    export_sample_snapshot,
)
from thermalfea.study.workbench_analytical import (
    TOOL_SCHEMAS,
    compute_1d_conduction,
    extract_wall_model,
    is_live_eligible_snapshot,
    run_read_only_tool,
)
from thermalfea.study.workbench_live import (
    WALL_SYSTEM_PROMPT,
    LiveWorkbenchController,
    SnapshotCache,
    make_offline_fixture_config,
    make_offline_fixture_transport,
)
from thermalfea.study.workbench_trace import (
    allocate_largest_remainders,
    estimate_input_context,
    sanitize_preview,
)

FAKE_KEY = "sk-or-v1-disposable-offline-test-secret-0000"
FAKE_MODEL = "offline-test/wall-model"


@pytest.fixture(autouse=True)
def _isolate_profile_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep all tests isolated from the owner's real user config profile store."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))


def _json_resp(obj: dict[str, Any], status: int = 200) -> tuple[int, dict[str, str], bytes]:
    return status, {"content-type": "application/json"}, json.dumps(obj).encode("utf-8")


def _good_key_resp(limit: float = 5.0, remaining: float = 4.5) -> tuple[int, dict[str, str], bytes]:
    return _json_resp({
        "data": {
            "label": "Dedicated Capped Test Key",
            "limit": limit,
            "limit_remaining": remaining,
            "limit_reset": None,
            "usage": limit - remaining,
            "is_free_tier": False,
            "include_byok_in_limit": False,
            "byok_usage": 0.0,
            "is_provisioning_key": False,
        }
    })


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
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


# ---------------------------------------------------------------------------
# 1. Independent Numerical Worksheet & Tool Input Validation
# ---------------------------------------------------------------------------


def test_analytical_worksheet_both_walls() -> None:
    """Verify exact SI 1D steady conduction against the 2B independent worksheet."""
    ref_snap = export_sample_snapshot("wall")
    assert is_live_eligible_snapshot(ref_snap) is True
    ref_wall = extract_wall_model(ref_snap)
    assert ref_wall is not None
    assert ref_wall["area_m2"] == pytest.approx(0.01)

    expected_ref = [
        (500.0, 0.200000, 0.400000, 250.00, 50.00, -25.0),
        (1000.0, 0.100000, 0.300000, 1000.0 / 3.0, 100.0 / 3.0, 0.0),
        (1500.0, 1.0 / 15.0, 0.2 + 1.0 / 15.0, 375.00, 25.00, 12.5),
        (2000.0, 0.050000, 0.250000, 400.00, 20.00, 20.0),
    ]
    base_ref = compute_1d_conduction(ref_wall, 1000.0)
    assert base_ref is not None
    for h, r_j, r_tot, q_w, dt_j, pct in expected_ref:
        c = compute_1d_conduction(ref_wall, h)
        assert c is not None
        assert c["R_joint_K_W"] == pytest.approx(r_j, rel=1e-6)
        assert c["R_total_K_W"] == pytest.approx(r_tot, rel=1e-6)
        assert c["Q_W"] == pytest.approx(q_w, rel=1e-6)
        assert c["dT_joint_K"] == pytest.approx(dt_j, rel=1e-6)
        got_pct = ((c["Q_W"] - base_ref["Q_W"]) / base_ref["Q_W"]) * 100.0
        assert got_pct == pytest.approx(pct, abs=1e-6)

    # Check step 4 interface temperatures at h=2000: 360 K (86.85 °C) and 340 K (66.85 °C)
    c2000 = compute_1d_conduction(ref_wall, 2000.0)
    assert c2000 is not None
    assert c2000["T_left_joint_K"] == pytest.approx(360.0)
    assert c2000["T_right_joint_K"] == pytest.approx(340.0)
    assert c2000["T_left_joint_K"] - 273.15 == pytest.approx(86.85)
    assert c2000["T_right_joint_K"] - 273.15 == pytest.approx(66.85)

    # Asymmetric wall: h=600 -> R_total=3.000, Q=53.3333, dT=22.2222; h=1200 -> 2.791667, 57.3134
    asym_snap = export_sample_snapshot("wall_asymmetric")
    assert is_live_eligible_snapshot(asym_snap) is True
    asym_wall = extract_wall_model(asym_snap)
    assert asym_wall is not None
    assert asym_wall["area_m2"] == pytest.approx(0.004)
    assert len(asym_wall["uncoveredObjs"]) == 2
    assert len(asym_wall["adiabaticEdges"]) == 1

    c600 = compute_1d_conduction(asym_wall, 600.0)
    assert c600 is not None
    assert c600["R_total_K_W"] == pytest.approx(3.0, rel=1e-6)
    assert c600["Q_W"] == pytest.approx(160.0 / 3.0, rel=1e-6)
    assert c600["dT_joint_K"] == pytest.approx(200.0 / 9.0, rel=1e-6)

    c1200 = compute_1d_conduction(asym_wall, 1200.0)
    assert c1200 is not None
    assert c1200["R_total_K_W"] == pytest.approx(2.7916666667, rel=1e-6)
    assert c1200["Q_W"] == pytest.approx(160.0 / 2.7916666667, rel=1e-6)


def test_tool_allowlist_and_input_validation() -> None:
    """Reject unknown tools, extra keys, booleans, nulls, invalid IDs, and extreme h."""
    snap = export_sample_snapshot("wall")
    wall = extract_wall_model(snap)
    assert wall is not None
    seq = {"n": 0}

    def _cid() -> str:
        seq["n"] += 1
        return f"c-{seq['n']}"

    # Only two tool schemas are advertised
    names = [t["function"]["name"] for t in TOOL_SCHEMAS]
    assert names == ["inspect_wall", "compare_joint"]

    # Unknown tool rejected
    ok, res, ev, _ = run_read_only_tool(
        snap, wall, "propose_contact_change", {"h_W_m2K": 2000}, calc_id_factory=_cid
    )
    assert ok is False and ev is None and "not allowed" in res["error"].lower()

    # Unknown argument keys rejected
    ok, res, ev, _ = run_read_only_tool(
        snap, wall, "inspect_wall", {"extra": 1}, calc_id_factory=_cid
    )
    assert ok is False and ev is None
    ok, res, ev, _ = run_read_only_tool(
        snap, wall, "compare_joint", {"h_W_m2K": 2000, "apply": True}, calc_id_factory=_cid
    )
    assert ok is False and ev is None

    # Invalid object_id / joint_id rejected
    ok, _, ev, _ = run_read_only_tool(
        snap, wall, "inspect_wall", {"object_id": "nonexistent-id"}, calc_id_factory=_cid
    )
    assert ok is False and ev is None
    ok, _, ev, _ = run_read_only_tool(
        snap, wall, "compare_joint", {"h_W_m2K": 2000, "joint_id": "wrong"}, calc_id_factory=_cid
    )
    assert ok is False and ev is None

    # Invalid h values: bool, None, string, NaN, Inf, 0, negative, extreme tiny/huge
    for bad_h in (True, False, None, "2000", math.nan, math.inf, 0, -50, 1e-310, 2_000_000):
        ok, _, ev, _ = run_read_only_tool(
            snap, wall, "compare_joint", {"h_W_m2K": bad_h}, calc_id_factory=_cid
        )
        assert ok is False and ev is None, f"expected rejection for h={bad_h!r}"

    # Valid baseline-only compare_joint (omitted h) produces immutable baseline evidence
    ok, res, ev, _ = run_read_only_tool(snap, wall, "compare_joint", {}, calc_id_factory=_cid)
    assert ok is True and ev is not None
    assert ev["kind"] == "baseline"
    assert ev["primary"]["Q_W"] == pytest.approx(1000.0 / 3.0)


# ---------------------------------------------------------------------------
# 2. Default No-Traffic, Consent, Local HTTP Guards & Imported-File Isolation
# ---------------------------------------------------------------------------


def test_default_no_provider_traffic_and_http_guards() -> None:
    """Startup & browsing make 0 provider calls; bad Origin/Host/token/payload blocked."""
    calls: list[tuple[str, str]] = []

    def _spy_transport(method, url, headers, body, timeout_s):
        calls.append((method, url))
        raise AssertionError("Unexpected outbound transport call!")

    cfg = OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0)
    server, base, _ = _start_server(
        sample_key="wall", live_config=cfg, live_transport=_spy_transport
    )
    try:
        # Startup & ordinary browsing produce zero provider traffic
        st, hdrs, raw = _http_req(base, "/api/samples")
        assert st == 200
        assert "access-control-allow-origin" not in hdrs

        st, _, raw = _http_req(base, "/api/snapshot?sample=wall")
        assert st == 200
        snap = json.loads(raw.decode("utf-8"))
        handle = snap["meta"]["snapshot_handle"]
        assert isinstance(handle, str) and len(handle) >= 16

        st, _, raw = _http_req(base, "/api/live/status")
        assert st == 200
        status_obj = json.loads(raw.decode("utf-8"))
        assert status_obj["authorized"] is False
        assert status_obj["config"]["configured"] is True
        assert FAKE_KEY not in raw.decode("utf-8")
        csrf = status_obj["csrf_token"]
        assert isinstance(csrf, str) and len(csrf) >= 16

        # Static assets never leak the API key
        for asset in ("/", "/app.js", "/panels.js", "/state.js"):
            st, _, asset_raw = _http_req(base, asset)
            assert st == 200
            assert FAKE_KEY not in asset_raw.decode("utf-8", errors="ignore")

        good_hdrs = {
            "Content-Type": "application/json",
            "X-ThermalFEA-Token": csrf,
            "Origin": base,
        }

        # Missing token -> 403
        st, _, _ = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": base},
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st == 403

        # Wrong token -> 403
        st, _, _ = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers={"Content-Type": "application/json", "X-ThermalFEA-Token": "wrong"},
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st == 403

        # Cross-origin Origin -> 403
        st, _, _ = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers={**good_hdrs, "Origin": "https://evil.example"},
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st == 403

        # Non-JSON Content-Type -> 415
        st, _, _ = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers={**good_hdrs, "Content-Type": "text/plain"},
            body=b"{}",
        )
        assert st == 415

        # Oversized body (> 16 KB) -> 413
        st, _, _ = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers=good_hdrs,
            body=b'{"x":"' + (b"a" * 17000) + b'"}',
        )
        assert st == 413

        # Ask without prior consent -> 403 (zero transport calls)
        st, _, raw = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=good_hdrs,
            body=json.dumps({
                "conversation_id": "none",
                "snapshot_handle": handle,
                "request_id": "r1",
                "question": "What connects these parts?",
            }).encode("utf-8"),
        )
        assert st == 403
        assert json.loads(raw.decode("utf-8"))["error_code"] == "not_authorized"

        assert calls == []
    finally:
        server.shutdown()
        server.server_close()


def test_imported_file_blocks_live_mode(tmp_path: Path) -> None:
    """Imported .tfea files cannot authorize or use live OpenRouter endpoints."""
    calls: list[str] = []

    def _spy(method, url, headers, body, timeout_s):
        calls.append(url)
        raise AssertionError("Transport must not be called for imported files!")

    st_study = open_study(tmp_path / "imp.tfstudy", create=True, title="Imp")
    try:
        build_two_slab_wall(st_study, name="Imported wall", confirm=False)
        model, _rev = st_study.session.snapshot()
    finally:
        st_study.close()
    tfea = tmp_path / "imported_wall.tfea"
    api.save(model, tfea)

    cfg = OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0)
    server, base, _ = _start_server(
        sample_key=None, model_path=tfea, live_config=cfg, live_transport=_spy
    )
    try:
        st, _, raw = _http_req(base, "/api/snapshot")
        assert st == 200
        snap = json.loads(raw.decode("utf-8"))
        assert is_live_eligible_snapshot(snap) is False
        handle = snap["meta"]["snapshot_handle"]

        st, _, sraw = _http_req(base, "/api/live/status")
        csrf = json.loads(sraw.decode("utf-8"))["csrf_token"]
        hdrs = {"Content-Type": "application/json", "X-ThermalFEA-Token": csrf, "Origin": base}

        st, _, araw = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers=hdrs,
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st == 403
        # 2C.1: imports are never authorized like samples; they need a sharing review.
        assert json.loads(araw.decode("utf-8"))["error_code"] == "sharing_review_required"
        assert calls == []
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 3. Tool Round Trip, Wire Verification, Clarification & Read-Only Guard
# ---------------------------------------------------------------------------


def test_openrouter_tool_round_trip_and_clarification() -> None:
    """Exercise full HTTP -> OpenRouter wire adapter -> read-only tools -> evidence."""
    wire_requests: list[dict[str, Any]] = []
    base_transport = make_offline_fixture_transport()

    def _recording_transport(method, url, headers, body, timeout_s):
        assert url.startswith(OPENROUTER_API_BASE + "/")
        assert headers.get("Authorization") == f"Bearer {FAKE_KEY}"
        parsed_body = json.loads(body.decode("utf-8")) if body else None
        wire_requests.append({"method": method, "url": url, "body": parsed_body})
        return base_transport(method, url, headers, body, timeout_s)

    cfg = OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0)
    server, base, _ = _start_server(
        sample_key="wall", live_config=cfg, live_transport=_recording_transport
    )
    try:
        _, _, raw = _http_req(base, "/api/snapshot?sample=wall")
        snap_before = json.loads(raw.decode("utf-8"))
        handle = snap_before["meta"]["snapshot_handle"]
        joint_id = next(o["id"] for o in snap_before["objects"] if o["name"] == "Joint")

        _, _, sraw = _http_req(base, "/api/live/status")
        csrf = json.loads(sraw.decode("utf-8"))["csrf_token"]
        hdrs = {"Content-Type": "application/json", "X-ThermalFEA-Token": csrf, "Origin": base}

        # Authorize
        st, _, araw = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers=hdrs,
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st == 200
        auth = json.loads(araw.decode("utf-8"))
        conv_id = auth["conversation_id"]
        # AD-01 / C01 / C10: authorize() does not probe GET /api/v1/key
        assert wire_requests == []

        # Explicit increase 1,000 -> 2,000 with attached Joint
        st, _, qraw = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "req-1",
                "question": (
                    "Would increasing the joint conductance from 1,000 to 2,000 W/(m²·K) "
                    "reduce heat loss through this wall?"
                ),
                "attached_object_id": joint_id,
            }).encode("utf-8"),
        )
        assert st == 200
        reply = json.loads(qraw.decode("utf-8"))
        assert reply["ok"] is True
        assert reply["status"] == "answer_ready"
        assert len(reply["calculations"]) == 1
        calc1 = reply["calculations"][0]
        assert calc1["kind"] == "comparison"
        assert calc1["primary"]["h_W_m2K"] == pytest.approx(2000.0)
        assert calc1["primary"]["Q_W"] == pytest.approx(400.0)
        assert calc1["primary"]["dT_joint_K"] == pytest.approx(20.0)
        assert calc1["pctHeatRate"] == pytest.approx(20.0)
        assert calc1["baseline"]["Q_W"] == pytest.approx(1000.0 / 3.0)

        # Verify OpenRouter wire messages carried only 2 tool schemas and matching tool_call_id
        chat_calls = [r for r in wire_requests if r["url"].endswith("/chat/completions")]
        assert len(chat_calls) == 2
        tool_names = [t["function"]["name"] for t in chat_calls[0]["body"]["tools"]]
        assert tool_names == ["inspect_wall", "compare_joint"]
        assert chat_calls[0]["body"]["stream"] is False
        second_msgs = chat_calls[1]["body"]["messages"]
        tool_msgs = [m for m in second_msgs if m.get("role") == "tool"]
        assert len(tool_msgs) == 2
        assert all(m.get("tool_call_id") for m in tool_msgs)

        # Activity records real tools + provider usage
        tool_act = [a for a in reply["activity"] if a["kind"] == "tool"]
        assert [a["tool"] for a in tool_act] == ["inspect_wall", "compare_joint"]

        # Follow-up 1,500 produces a distinct calculation ID without mutating calc1
        st, _, q2raw = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "req-2",
                "question": "What about 1,500 instead?",
            }).encode("utf-8"),
        )
        assert st == 200
        reply2 = json.loads(q2raw.decode("utf-8"))
        assert len(reply2["calculations"]) == 1
        calc2 = reply2["calculations"][0]
        assert calc2["id"] != calc1["id"]
        assert calc2["primary"]["Q_W"] == pytest.approx(375.0)
        assert calc2["primary"]["dT_joint_K"] == pytest.approx(25.0)

        # Text-only clarification creates zero numerical evidence
        st, _, q3raw = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "req-3",
                "question": "Improve the joint.",
            }).encode("utf-8"),
        )
        assert st == 200
        reply3 = json.loads(q3raw.decode("utf-8"))
        assert reply3["status"] == "clarification_needed"
        assert reply3["calculations"] == []

        # Write/solve request produces zero calculations and unchanged source snapshot
        st, _, q4raw = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "req-4",
                "question": "Apply it and run the solver.",
            }).encode("utf-8"),
        )
        assert st == 200
        reply4 = json.loads(q4raw.decode("utf-8"))
        assert reply4["calculations"] == []
        assert "read-only" in reply4["text"].lower()

        # Source snapshot remains completely unchanged
        _, _, raw_after = _http_req(base, "/api/snapshot?sample=wall")
        snap_after = json.loads(raw_after.decode("utf-8"))
        joint_after = next(o for o in snap_after["objects"] if o["name"] == "Joint")
        assert joint_after["meta"]["conductance_W_m2K"] == pytest.approx(1000.0)
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 4. Authority, Malformed Tool Args & Stale Snapshot Rejection
# ---------------------------------------------------------------------------


def test_authority_rejects_unknown_tools_malformed_args_and_stale_handle() -> None:
    """Unknown tools, malformed JSON arguments, and stale handles cannot execute actions."""
    turn_idx = {"n": 0}

    def _malicious_transport(method, url, headers, body, timeout_s):
        if method == "GET" and url.endswith("/key"):
            return _good_key_resp()
        turn_idx["n"] += 1
        if turn_idx["n"] == 1:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_bad_tool",
                                "type": "function",
                                "function": {
                                    "name": "propose_contact_change",
                                    "arguments": '{"h_W_m2K": 2000}',
                                },
                            },
                            {
                                "id": "call_bad_json",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": "{not valid json",
                                },
                            },
                            {
                                "id": "call_bad_h",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": '{"h_W_m2K": -50}',
                                },
                            },
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0002},
            })
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "Those operations were rejected; only valid read-only checks run.",
                },
            }],
            "usage": {"prompt_tokens": 180, "completion_tokens": 15, "cost": 0.0002},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_malicious_transport,
    )

    st, auth = ctrl.authorize(handle)
    assert st == 200
    conv_id = auth["conversation_id"]

    # Stale/unknown handle rejected before provider contact
    st_stale, res_stale = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle="stale-unknown-handle",
        request_id="r-stale",
        question="Check joint",
    )
    assert st_stale == 400 and res_stale["error_code"] == "stale_snapshot"

    # Malformed tool calls rejected cleanly with zero calculations created
    st_ask, res_ask = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="r-bad",
        question="Try modifying the wall",
    )
    assert st_ask == 200
    assert res_ask["calculations"] == []
    tool_entries = [a for a in res_ask["activity"] if a["kind"] == "tool"]
    assert len(tool_entries) == 3
    assert all(a["ok"] is False for a in tool_entries)


# ---------------------------------------------------------------------------
# 5. Cancellation (Stop), Duplicate Send & Sample-Switch Spending Retention
# ---------------------------------------------------------------------------


def test_stop_cancellation_duplicate_send_and_spending_retention() -> None:
    """Mid-flight Stop blocks further calls, flags uncertain charge, and keeps ledger."""
    entered = threading.Event()
    release = threading.Event()
    chat_calls = {"n": 0}

    def _delayed_transport(method, url, headers, body, timeout_s):
        if method == "GET" and url.endswith("/key"):
            return _good_key_resp()
        chat_calls["n"] += 1
        entered.set()
        release.wait(timeout=5.0)
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "inspect_wall", "arguments": "{}"},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.001},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_delayed_transport,
    )
    st, auth = ctrl.authorize(handle)
    assert st == 200
    conv_id = auth["conversation_id"]

    result_box: dict[str, Any] = {}

    def _worker():
        result_box["resp"] = ctrl.ask(
            conversation_id=conv_id,
            snapshot_handle=handle,
            request_id="req-slow",
            question="Inspect wall",
        )

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    assert entered.wait(timeout=3.0)

    # Duplicate in-flight ask is rejected with 409
    st_dup, res_dup = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="req-dup",
        question="Second concurrent question",
    )
    assert st_dup == 409 and res_dup["error_code"] == "duplicate_in_flight"

    # Stop signals cancellation while provider call is in flight
    st_stop, res_stop = ctrl.stop("req-slow")
    assert st_stop == 200 and res_stop["stopped"] is True
    assert res_stop["spending"]["unknown_charge"] is True

    release.set()
    t.join(timeout=3.0)

    st_fin, res_fin = result_box["resp"]
    assert st_fin == 200 and res_fin["status"] == "stopped"
    # No second provider call started after Stop!
    assert chat_calls["n"] == 1
    assert res_fin["spending"]["spent_usd"] == pytest.approx(0.001)
    assert res_fin["spending"]["unknown_charge"] is True

    # Revoking retains server spending ledger
    st_rev, res_rev = ctrl.revoke(conv_id)
    assert st_rev == 200 and res_rev["authorized"] is False
    assert res_rev["spending"]["spent_usd"] == pytest.approx(0.001)
    assert res_rev["spending"]["unknown_charge"] is True

    # AD-01 / C10: unknown_charge is advisory and does not block re-authorization
    st_reauth, res_reauth = ctrl.authorize(handle)
    assert st_reauth == 200 and res_reauth["authorized"] is True
    assert res_reauth["spending"]["unknown_charge"] is True

    st_rec, res_rec = ctrl.reconcile_unknown_charge()
    assert st_rec == 200 and res_rec["spending"]["unknown_charge"] is False
    assert res_rec["spending"]["spent_usd"] == pytest.approx(0.001)


# ---------------------------------------------------------------------------
# 6. Key Limit Enforcement, Spending Caps, Unknown Cost & Provider Errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key_data", "max_usd", "expected_code"),
    [
        ({"limit": None, "limit_remaining": None, "limit_reset": None}, 5.0, "unbounded_key"),
        ({"limit": 0, "limit_remaining": 0, "limit_reset": None}, 5.0, "unbounded_key"),
        ({"limit": 2.0, "limit_remaining": 2.0, "limit_reset": "monthly"}, 5.0, "resetting_limit"),
        ({"limit": 10.0, "limit_remaining": 9.0, "limit_reset": None}, 5.0, "key_cap_exceeds_max"),
        ({"limit": 2.0, "limit_remaining": 0.0, "limit_reset": None}, 5.0, "key_exhausted"),
        (
            {
                "limit": 2.0,
                "limit_remaining": 1.0,
                "limit_reset": None,
                "include_byok_in_limit": True,
            },
            5.0,
            "byok_not_supported",
        ),
        (
            {"limit": 2.0, "limit_remaining": 1.0, "limit_reset": None, "byok_usage": 0.01},
            5.0,
            "byok_not_supported",
        ),
        (
            {
                "limit": 2.0,
                "limit_remaining": 1.0,
                "limit_reset": None,
                "is_provisioning_key": True,
            },
            5.0,
            "unsupported_key_type",
        ),
        (
            {
                "limit": 2.0,
                "limit_remaining": 1.0,
                "limit_reset": None,
                "expires_at": "2020-01-01T00:00:00Z",
            },
            5.0,
            "key_expired",
        ),
    ],
)
def test_key_limit_rejections(
    key_data: dict[str, Any], max_usd: float, expected_code: str
) -> None:
    """Verify GET /api/v1/key refuses unbounded, resetting, BYOK, expired, or over-cap keys."""

    def _t(method, url, headers, body, timeout_s):
        return _json_resp({"data": key_data})

    with pytest.raises(OpenRouterError) as exc_info:
        check_key_limits(FAKE_KEY, max_usd, transport=_t)
    assert exc_info.value.code == expected_code


def test_spending_unknown_cost_max_turns_and_provider_errors() -> None:
    """Cover omitted usage.cost, exhausted budget, max turns, timeout, and sanitized errors."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)

    # A. Omitted usage.cost -> unknown_charge=True (distinct from 0.0), blocks next ask
    def _no_cost_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Hello."},
            }],
            "usage": {"prompt_tokens": 50, "completion_tokens": 10},
        })

    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_no_cost_transport,
    )
    _, auth = ctrl.authorize(handle)
    st, r1 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="r-nocost",
        question="Hi",
    )
    assert st == 200
    assert r1["usage"]["cost_usd"] is None
    assert r1["spending"]["unknown_charge"] is True

    # AD-01 / C10: omitted usage.cost marks unknown_charge advisory without blocking next ask
    st2, r2 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="r-advisory-followup",
        question="Another",
    )
    assert st2 == 200 and r2["ok"] is True
    assert r2["spending"]["unknown_charge"] is True

    # B. Timeout marks uncertain_charge=True and never leaks FAKE_KEY
    def _timeout_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        raise OpenRouterError(
            "provider_timeout",
            "OpenRouter did not respond before the timeout.",
            uncertain_charge=True,
        )

    ctrl_to = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_timeout_transport,
    )
    _, auth_to = ctrl_to.authorize(handle)
    st_to, r_to = ctrl_to.ask(
        conversation_id=auth_to["conversation_id"],
        snapshot_handle=handle,
        request_id="r-to",
        question="Check joint",
    )
    assert st_to == 502 and r_to["error_code"] == "provider_timeout"
    assert r_to["spending"]["unknown_charge"] is True
    assert FAKE_KEY not in json.dumps(r_to)

    # C. Max provider turns (3) with valid calculation returns labeled partial result
    def _loop_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": f"c-{time.monotonic_ns()}",
                        "type": "function",
                        "function": {"name": "compare_joint", "arguments": '{"h_W_m2K": 2000}'},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 50, "completion_tokens": 15, "cost": 0.0001},
        })

    ctrl_loop = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_loop_transport,
    )
    _, auth_l = ctrl_loop.authorize(handle)
    st_l, r_l = ctrl_loop.ask(
        conversation_id=auth_l["conversation_id"],
        snapshot_handle=handle,
        request_id="r-loop",
        question="Compare 2000",
    )
    assert st_l == 200
    assert r_l["status"] == "partial"
    assert len(r_l["calculations"]) == 3
    assert r_l["spending"]["provider_calls"] == 3

    # D. Provider HTTP 429 & 400 incompatible model handled cleanly without retry
    for http_code, body_err, expected_code, expected_http in [
        (401, {"error": {"message": f"Invalid key {FAKE_KEY}"}}, "provider_auth", 502),
        (402, {"error": {"message": "Insufficient credits"}}, "insufficient_credit", 502),
        (429, {"error": {"message": "Rate limit"}}, "provider_rate_limited", 429),
        (400, {"error": {"message": "Model does not support tools"}}, "model_incompatible", 502),
    ]:
        call_count = {"n": 0}

        def _err_transport(
            method, url, headers, body, timeout_s, _c=http_code, _b=body_err, _cc=call_count
        ):
            if method == "GET":
                return _good_key_resp()
            _cc["n"] += 1
            return _json_resp(_b, _c)

        ctrl_e = LiveWorkbenchController(
            OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
            cache,
            transport=_err_transport,
        )
        _, auth_e = ctrl_e.authorize(handle)
        st_e, r_e = ctrl_e.ask(
            conversation_id=auth_e["conversation_id"],
            snapshot_handle=handle,
            request_id=f"r-err-{http_code}",
            question="Inspect",
        )
        assert st_e == expected_http
        assert r_e["error_code"] == expected_code
        assert call_count["n"] == 1  # No silent retry!
        assert FAKE_KEY not in json.dumps(r_e)


def test_offline_fixture_config_and_transport_full_exercise() -> None:
    """Verify the --live-fixture config & transport complete all 6 steps cleanly."""
    cfg = make_offline_fixture_config()
    assert cfg.is_fixture is True
    assert cfg.configured is True
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall_asymmetric")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(cfg, cache, transport=make_offline_fixture_transport())
    st, auth = ctrl.authorize(handle)
    assert st == 200 and auth["is_fixture"] is True
    st, r = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-asym",
        question="How much heat crosses this wall, and what assumption matters?",
    )
    assert st == 200 and r["ok"] is True
    assert len(r["calculations"]) == 1
    assert r["calculations"][0]["primary"]["Q_W"] == pytest.approx(160.0 / 3.0, rel=1e-5)
    assert r["calculations"][0]["assumptions"]["hasUnassignedEdge"] is True
    assert "unassigned top edge" in r["text"].lower()


# ---------------------------------------------------------------------------
# 7. WB-11 through WB-14 Corrective Regression Tests
# ---------------------------------------------------------------------------


def test_wb11_provider_termination_handling() -> None:
    """WB-11: Distinguish stop, length truncation, provider error, and refusal."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)

    def _run_sequence(responses: list[dict[str, Any]]) -> tuple[int, dict[str, Any], int]:
        idx = {"n": 0}

        def _transport(method, url, headers, body, timeout_s):
            if method == "GET":
                return _good_key_resp()
            payload = responses[idx["n"]]
            idx["n"] += 1
            return _json_resp(payload)

        ctrl = LiveWorkbenchController(
            OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
            cache,
            transport=_transport,
        )
        _, auth = ctrl.authorize(handle)
        st, reply = ctrl.ask(
            conversation_id=auth["conversation_id"],
            snapshot_handle=handle,
            request_id="req-wb11",
            question="Compare h = 2000",
        )
        hist_len = len(ctrl._conv.exchanges) if ctrl._conv else 0
        return st, reply, hist_len

    tool_turn = {
        "model": FAKE_MODEL,
        "choices": [{
            "finish_reason": "tool_calls",
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": "call_wb11",
                    "type": "function",
                    "function": {"name": "compare_joint", "arguments": '{"h_W_m2K": 2000}'},
                }],
            },
        }],
        "usage": {"prompt_tokens": 80, "completion_tokens": 20, "cost": 0.0002},
    }

    # 1. finish_reason="length" with partial text, no prior calculation -> partial (not ready)
    st, r, hlen = _run_sequence([{
        "model": FAKE_MODEL,
        "choices": [{
            "finish_reason": "length",
            "message": {"role": "assistant", "content": "Heat loss increases because"},
        }],
        "usage": {"prompt_tokens": 80, "completion_tokens": 700, "cost": 0.0005},
    }])
    assert st == 200
    assert r["status"] == "partial"
    assert r["termination"] == "length"
    assert r["truncated"] is True
    assert r["has_new_calculation"] is False
    assert r["calculations"] == []
    assert "Heat loss increases because" in r["text"]
    assert hlen == 0  # Truncated turn is not persisted into conversation history

    # 2. finish_reason="length" after valid calculation -> preserves 400 W evidence as partial
    st, r, hlen = _run_sequence([
        tool_turn,
        {
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "length",
                "message": {"role": "assistant", "content": "Doubling h raises Q to 400 W and"},
            }],
            "usage": {"prompt_tokens": 120, "completion_tokens": 700, "cost": 0.0005},
        },
    ])
    assert st == 200
    assert r["status"] == "partial"
    assert r["termination"] == "length"
    assert r["truncated"] is True
    assert r["has_new_calculation"] is True
    assert len(r["calculations"]) == 1
    assert r["calculations"][0]["primary"]["Q_W"] == pytest.approx(400.0)
    assert r["active_calculation_id"] == r["calculations"][0]["id"]
    assert hlen == 0

    # 3. finish_reason="error" with partial text, no calculation -> HTTP 502 error (not ready)
    st, r, hlen = _run_sequence([{
        "model": FAKE_MODEL,
        "choices": [{
            "finish_reason": "error",
            "message": {"role": "assistant", "content": "Partial corrupted text"},
        }],
        "usage": {"prompt_tokens": 80, "completion_tokens": 10, "cost": 0.0001},
    }])
    assert st == 502
    assert r["ok"] is False
    assert r["status"] == "error"
    assert r["termination"] == "error"
    assert r["error_code"] == "provider_finish_error"
    assert hlen == 0

    # 4. finish_reason="error" after valid calculation -> preserves 400 W evidence as partial
    st, r, hlen = _run_sequence([
        tool_turn,
        {
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "error",
                "message": {"role": "assistant", "content": "Cut off mid-stream"},
            }],
            "usage": {"prompt_tokens": 120, "completion_tokens": 10, "cost": 0.0002},
        },
    ])
    assert st == 200
    assert r["status"] == "partial"
    assert r["termination"] == "error"
    assert r["error_code"] == "provider_finish_error"
    assert len(r["calculations"]) == 1
    assert r["calculations"][0]["primary"]["Q_W"] == pytest.approx(400.0)
    assert hlen == 0

    # 5. finish_reason="content_filter" after valid calc -> refusal + preserved 400 W evidence
    st, r, hlen = _run_sequence([
        tool_turn,
        {
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "content_filter",
                "message": {"role": "assistant", "content": ""},
            }],
            "usage": {"prompt_tokens": 120, "completion_tokens": 5, "cost": 0.0001},
        },
    ])
    assert st == 200
    assert r["ok"] is False
    assert r["status"] == "refusal"
    assert r["termination"] == "content_filter"
    assert r["error_code"] == "provider_refusal"
    assert len(r["calculations"]) == 1
    assert r["calculations"][0]["primary"]["Q_W"] == pytest.approx(400.0)
    assert hlen == 0

    # 6. Normal finish_reason="stop" -> answer_ready and persisted to history
    st, r, hlen = _run_sequence([
        tool_turn,
        {
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Heat rate rises to 400.00 W (+20%)."},
            }],
            "usage": {"prompt_tokens": 120, "completion_tokens": 20, "cost": 0.0002},
        },
    ])
    assert st == 200
    assert r["ok"] is True
    assert r["status"] == "answer_ready"
    assert r["termination"] == "stop"
    assert r["has_new_calculation"] is True
    assert hlen == 1


def test_wb12_reasoning_details_preserved_in_active_tool_loop_only() -> None:
    """WB-12: Echo reasoning_details in active tool loop; exclude from UI, activity & history."""
    outbound_payloads: list[dict[str, Any]] = []
    reasoning_blocks = [
        {
            "type": "reasoning.encrypted",
            "id": "rs_enc_1",
            "data": "OPAQUE_THOUGHT_SIGNATURE_ABC123",
        },
        {
            "type": "reasoning.text",
            "text": "PRIVATE_MODEL_CHAIN_OF_THOUGHT",
        },
    ]

    def _reasoning_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        req = json.loads((body or b"{}").decode("utf-8"))
        outbound_payloads.append(req)
        n = len(outbound_payloads)
        if n == 1:
            return _json_resp({
                "model": "reasoning/test-model",
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "reasoning": "PRIVATE_PLAIN_REASONING_TRACE",
                        "reasoning_details": reasoning_blocks,
                        "tool_calls": [{
                            "id": "call_r1",
                            "type": "function",
                            "extra_content": {"google": {"thought_signature": "TC_SIG_999"}},
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"h_W_m2K": 2000}',
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 90, "completion_tokens": 45, "cost": 0.0003},
            })
        if n == 2:
            return _json_resp({
                "model": "reasoning/test-model",
                "choices": [{
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": "Doubling h increases heat rate by 20.0% to 400.00 W.",
                        "reasoning": "FINAL_TURN_PRIVATE_REASONING",
                        "reasoning_details": [
                            {"type": "reasoning.text", "text": "FINAL_TURN_PRIVATE_BLOCK"}
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 160, "completion_tokens": 35, "cost": 0.0003},
            })
        return _json_resp({
            "model": "reasoning/test-model",
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Follow-up acknowledged."},
            }],
            "usage": {"prompt_tokens": 140, "completion_tokens": 10, "cost": 0.0001},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model="reasoning/test-model", max_usd=5.0),
        cache,
        transport=_reasoning_transport,
    )
    _, auth = ctrl.authorize(handle)
    conv_id = auth["conversation_id"]

    # Ask 1: triggers tool call + second provider turn
    st1, r1 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="req-r1",
        question="Compare h = 2000",
    )
    assert st1 == 200 and r1["status"] == "answer_ready"
    assert len(outbound_payloads) == 2

    # Inspect 2nd outbound payload: assistant message MUST preserve reasoning_details verbatim
    second_msgs = outbound_payloads[1]["messages"]
    echoed_asst = next(m for m in second_msgs if m.get("role") == "assistant")
    assert echoed_asst["reasoning_details"] == reasoning_blocks
    assert echoed_asst["reasoning"] == "PRIVATE_PLAIN_REASONING_TRACE"
    assert echoed_asst["tool_calls"][0]["extra_content"] == {
        "google": {"thought_signature": "TC_SIG_999"}
    }

    # Strict exclusion from UI response payload and Activity log
    serialized_reply = json.dumps(r1)
    for secret_str in (
        "reasoning_details",
        "OPAQUE_THOUGHT_SIGNATURE_ABC123",
        "PRIVATE_MODEL_CHAIN_OF_THOUGHT",
        "PRIVATE_PLAIN_REASONING_TRACE",
        "TC_SIG_999",
        "FINAL_TURN_PRIVATE_REASONING",
        "FINAL_TURN_PRIVATE_BLOCK",
    ):
        assert secret_str not in serialized_reply

    # Strict exclusion from persistent server history and subsequent follow-up requests
    assert ctrl._conv is not None and len(ctrl._conv.exchanges) == 1
    persisted_asst = ctrl._conv.exchanges[0][1]
    assert set(persisted_asst.keys()) == {"role", "content"}
    assert "PRIVATE" not in json.dumps(persisted_asst)

    st2, r2 = ctrl.ask(
        conversation_id=conv_id,
        snapshot_handle=handle,
        request_id="req-r2",
        question="Thanks, any caveat?",
    )
    assert st2 == 200 and r2["status"] == "answer_ready"
    assert len(outbound_payloads) == 3
    followup_serialized = json.dumps(outbound_payloads[2])
    assert "reasoning_details" not in followup_serialized
    assert "OPAQUE_THOUGHT_SIGNATURE_ABC123" not in followup_serialized
    assert "FINAL_TURN_PRIVATE_REASONING" not in followup_serialized


def test_wb13_unsupported_percentage_response_marks_no_new_calculation() -> None:
    """WB-13: Unsupported prose like 'It increases by 20%.' produces has_new_calculation=False."""

    def _no_tool_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "It increases by 20%."},
            }],
            "usage": {"prompt_tokens": 90, "completion_tokens": 12, "cost": 0.0001},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_no_tool_transport,
    )
    _, auth = ctrl.authorize(handle)
    st, r = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-wb13",
        question="What about 1500 instead?",
    )
    assert st == 200
    assert r["text"] == "It increases by 20%."
    assert r["calculations"] == []
    assert r["has_new_calculation"] is False
    assert r["active_calculation_id"] is None


def test_wb14_byok_usage_variants_and_honest_message() -> None:
    """WB-14: Reject observed BYOK usage fields with an honest workspace-level requirement."""
    for field_name in ("byok_usage_daily", "byok_usage_weekly", "byok_usage_monthly"):
        def _t(method, url, headers, body, timeout_s, _f=field_name):
            return _json_resp({
                "data": {
                    "limit": 5.0,
                    "limit_remaining": 4.0,
                    "limit_reset": None,
                    "include_byok_in_limit": False,
                    "byok_usage": 0.0,
                    _f: 0.02,
                }
            })

        with pytest.raises(OpenRouterError) as exc_info:
            check_key_limits(FAKE_KEY, 5.0, transport=_t)
        assert exc_info.value.code == "byok_not_supported"
        assert "workspace" in str(exc_info.value).lower()


# ---------------------------------------------------------------------------
# 8. Increment 2B.1 — Output Tokens, Reasoning Effort, Observability & Truncation
# ---------------------------------------------------------------------------


def test_2b1_config_validation_output_tokens_and_reasoning_effort() -> None:
    """Validate DEFAULT_MAX_OUTPUT_TOKENS=4096 and optional 2B.1 env variables."""
    assert DEFAULT_MAX_OUTPUT_TOKENS == 4096
    base_env = {
        "OPENROUTER_API_KEY": FAKE_KEY,
        "THERMALFEA_OPENROUTER_MODEL": FAKE_MODEL,
        "THERMALFEA_OPENROUTER_MAX_USD": "2.50",
    }

    # Unset optional settings -> 4096 default and reasoning_effort=None
    cfg_default = load_openrouter_config(base_env)
    assert cfg_default.configured is True
    assert cfg_default.max_output_tokens == 4096
    assert cfg_default.reasoning_effort is None
    pub = cfg_default.public_summary()
    assert pub["max_output_tokens"] == 4096
    assert pub["reasoning_effort"] is None
    assert FAKE_KEY not in json.dumps(pub)

    # Valid explicit settings (case-insensitive reasoning effort)
    cfg_custom = load_openrouter_config({
        **base_env,
        "THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS": "8192",
        "THERMALFEA_OPENROUTER_REASONING_EFFORT": "MEDIUM",
    })
    assert cfg_custom.configured is True
    assert cfg_custom.max_output_tokens == 8192
    assert cfg_custom.reasoning_effort == "medium"

    # Reject invalid output token values (non-integer, out-of-range)
    for bad_tok in ("0", "-10", "128", "65536", "4096.5", "abc"):
        cfg_bad = load_openrouter_config({
            **base_env,
            "THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS": bad_tok,
        })
        assert cfg_bad.configured is False, f"expected rejection for tokens={bad_tok!r}"
        assert any("MAX_OUTPUT_TOKENS" in r for r in cfg_bad.missing_reasons())

    # Reject invalid reasoning effort values
    for bad_effort in ("ultra", "on", "true", "123"):
        cfg_bad_e = load_openrouter_config({
            **base_env,
            "THERMALFEA_OPENROUTER_REASONING_EFFORT": bad_effort,
        })
        assert cfg_bad_e.configured is False, f"expected rejection for effort={bad_effort!r}"
        assert any("REASONING_EFFORT" in r for r in cfg_bad_e.missing_reasons())


def test_2b1_reasoning_effort_wire_omission_and_inclusion() -> None:
    """Omit 'reasoning' when unset; send {'effort': level} and max_tokens when set."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)

    def _capture_request(cfg: OpenRouterConfig) -> dict[str, Any]:
        sent: list[dict[str, Any]] = []

        def _t(method, url, headers, body, timeout_s):
            if method == "GET":
                return _good_key_resp()
            sent.append(json.loads((body or b"{}").decode("utf-8")))
            return _json_resp({
                "model": cfg.model,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "OK."},
                }],
                "usage": {"prompt_tokens": 60, "completion_tokens": 12, "cost": 0.0001},
            })

        ctrl = LiveWorkbenchController(cfg, cache, transport=_t)
        _, auth = ctrl.authorize(handle)
        st, _ = ctrl.ask(
            conversation_id=auth["conversation_id"],
            snapshot_handle=handle,
            request_id="req-wire",
            question="Hi",
        )
        assert st == 200 and len(sent) == 1
        return sent[0]

    # Default: max_tokens=4096, no 'reasoning' key at all
    req_default = _capture_request(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0)
    )
    assert req_default["max_tokens"] == 4096
    assert "reasoning" not in req_default

    # Configured: custom max_tokens + reasoning.effort
    req_custom = _capture_request(
        OpenRouterConfig(
            api_key=FAKE_KEY,
            model=FAKE_MODEL,
            max_usd=5.0,
            max_output_tokens=2048,
            reasoning_effort="low",
        )
    )
    assert req_custom["max_tokens"] == 2048
    assert req_custom["reasoning"] == {"effort": "low"}


def test_2b1_observability_reasoning_present_absent_and_zero() -> None:
    """Distinguish reported reasoning tokens, explicit zero, and unavailable metadata."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)

    # A. Reasoning tokens reported (320 of 400 completion tokens) + private reasoning text excluded
    def _t_with_reasoning(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": "anthropic/claude-opus-5.5",
            "choices": [{
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "Done.",
                    "reasoning": "SECRET_REASONING_NEVER_SHOWN",
                },
            }],
            "usage": {
                "prompt_tokens": 150,
                "completion_tokens": 400,
                "total_tokens": 550,
                "completion_tokens_details": {"reasoning_tokens": 320},
                "cost": 0.0012,
            },
        })

    ctrl_a = LiveWorkbenchController(
        OpenRouterConfig(
            api_key=FAKE_KEY,
            model="anthropic/claude-opus-5.5",
            max_usd=5.0,
            max_output_tokens=4096,
        ),
        cache,
        transport=_t_with_reasoning,
    )
    _, auth_a = ctrl_a.authorize(handle)
    st_a, r_a = ctrl_a.ask(
        conversation_id=auth_a["conversation_id"],
        snapshot_handle=handle,
        request_id="req-obs-a",
        question="Hello",
    )
    assert st_a == 200
    act_a = r_a["activity"][0]
    assert act_a["model"] == "anthropic/claude-opus-5.5"
    assert act_a["prompt_tokens"] == 150
    assert act_a["completion_tokens"] == 400
    assert act_a["reasoning_tokens"] == 320
    assert act_a["non_reasoning_completion_tokens"] == 80
    assert act_a["max_output_tokens"] == 4096
    assert act_a["output_utilization_pct"] == pytest.approx(9.8, abs=0.05)
    assert act_a["elapsed_ms"] >= 0.0
    assert act_a["cost_usd"] == pytest.approx(0.0012)
    assert act_a["finish_reason"] == "stop"
    assert r_a["spending"]["reasoning_tokens"] == 320
    assert "SECRET_REASONING_NEVER_SHOWN" not in json.dumps(r_a)

    # B. Reasoning metadata absent -> None (distinct from 0!)
    def _t_no_reasoning(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Done."},
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50, "cost": 0.0002},
        })

    ctrl_b = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_t_no_reasoning,
    )
    _, auth_b = ctrl_b.authorize(handle)
    st_b, r_b = ctrl_b.ask(
        conversation_id=auth_b["conversation_id"],
        snapshot_handle=handle,
        request_id="req-obs-b",
        question="Hello",
    )
    assert st_b == 200
    act_b = r_b["activity"][0]
    assert act_b["reasoning_tokens"] is None
    assert act_b["non_reasoning_completion_tokens"] is None
    assert act_b["output_utilization_pct"] == pytest.approx(1.2, abs=0.05)
    assert r_b["spending"]["reasoning_tokens"] is None

    # C. Explicit reasoning_tokens=0 is distinct from None
    def _t_zero_reasoning(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Done."},
            }],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 50,
                "completion_tokens_details": {"reasoning_tokens": 0},
                "cost": 0.0002,
            },
        })

    ctrl_c = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_t_zero_reasoning,
    )
    _, auth_c = ctrl_c.authorize(handle)
    st_c, r_c = ctrl_c.ask(
        conversation_id=auth_c["conversation_id"],
        snapshot_handle=handle,
        request_id="req-obs-c",
        question="Hello",
    )
    assert st_c == 200
    act_c = r_c["activity"][0]
    assert act_c["reasoning_tokens"] == 0
    assert act_c["non_reasoning_completion_tokens"] == 50
    assert r_c["spending"]["reasoning_tokens"] == 0


def test_2b1_truncation_diagnostics_preserve_calculations_and_no_retry() -> None:
    """Reproduce 700-token truncation with/without reasoning tokens; verify no auto-retry."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)

    # 1. Tool call succeeds, final explanation truncates at 700/700 with 610 reasoning tokens
    calls = {"n": 0}

    def _t_trunc_reasoning(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        calls["n"] += 1
        if calls["n"] == 1:
            return _json_resp({
                "model": "anthropic/claude-opus-5.5",
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "call_t1",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"h_W_m2K": 2000}',
                            },
                        }],
                    },
                }],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 120,
                    "completion_tokens_details": {"reasoning_tokens": 80},
                    "cost": 0.0008,
                },
            })
        return _json_resp({
            "model": "anthropic/claude-opus-5.5",
            "choices": [{
                "finish_reason": "length",
                "message": {
                    "role": "assistant",
                    "content": "Doubling conductance raises heat loss by 20% because",
                },
            }],
            "usage": {
                "prompt_tokens": 350,
                "completion_tokens": 700,
                "completion_tokens_details": {"reasoning_tokens": 610},
                "cost": 0.0025,
            },
        })

    ctrl = LiveWorkbenchController(
        OpenRouterConfig(
            api_key=FAKE_KEY,
            model="anthropic/claude-opus-5.5",
            max_usd=5.0,
            max_output_tokens=700,
            reasoning_effort="high",
        ),
        cache,
        transport=_t_trunc_reasoning,
    )
    _, auth = ctrl.authorize(handle)
    st, r = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-trunc-1",
        question="Would doubling h reduce heat loss?",
    )
    assert st == 200
    assert calls["n"] == 2  # No automatic retry!
    assert r["status"] == "partial"
    assert r["termination"] == "length"
    assert r["truncated"] is True
    assert len(r["calculations"]) == 1
    assert r["calculations"][0]["primary"]["Q_W"] == pytest.approx(400.0)
    assert r["truncation"]["max_output_tokens"] == 700
    assert r["truncation"]["completion_tokens"] == 700
    assert r["truncation"]["output_utilization_pct"] == pytest.approx(100.0)
    assert r["truncation"]["reasoning_tokens"] == 610
    assert r["truncation"]["non_reasoning_completion_tokens"] == 90
    notice = r["truncation_notice"]
    assert "700 of 700" in notice
    assert "100.0%" in notice
    assert "610 reasoning tokens" in notice
    assert "90 non-reasoning" in notice
    assert "THERMALFEA_OPENROUTER_MAX_OUTPUT_TOKENS" in notice
    assert "THERMALFEA_OPENROUTER_REASONING_EFFORT" in notice

    # 2. Truncation without reasoning_tokens reported -> explicitly states not reported (not 0)
    def _t_trunc_no_rt(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "length",
                "message": {"role": "assistant", "content": "Cut off answer"},
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 512, "cost": 0.0004},
        })

    ctrl2 = LiveWorkbenchController(
        OpenRouterConfig(
            api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0, max_output_tokens=512
        ),
        cache,
        transport=_t_trunc_no_rt,
    )
    _, auth2 = ctrl2.authorize(handle)
    st2, r2 = ctrl2.ask(
        conversation_id=auth2["conversation_id"],
        snapshot_handle=handle,
        request_id="req-trunc-2",
        question="Explain the wall",
    )
    assert st2 == 200
    assert r2["truncation"]["reasoning_tokens"] is None
    assert "reasoning-token usage not reported" in r2["truncation_notice"]
    assert "512 of 512" in r2["truncation_notice"]


# ---------------------------------------------------------------------------
# 9. Increment 2B.2 — Limits, Execution Transparency, Basis, Metrics, Context
# ---------------------------------------------------------------------------


def test_2b2_b2_configurable_execution_limits_and_skipped_calls() -> None:
    """B2: Default 3/4, experiment 6/8, invalid env rejection, and over-limit skipping."""
    # 1. Defaults when unset
    cfg_def = load_openrouter_config({
        "THERMALFEA_OPENROUTER_API_KEY": FAKE_KEY,
        "THERMALFEA_OPENROUTER_MODEL": FAKE_MODEL,
        "THERMALFEA_OPENROUTER_MAX_USD": "5.0",
    })
    assert cfg_def.max_provider_calls_per_ask == DEFAULT_MAX_PROVIDER_CALLS_PER_ASK == 3
    assert cfg_def.max_tool_calls_per_ask == DEFAULT_MAX_TOOL_CALLS_PER_ASK == 4
    assert cfg_def.config_errors == ()

    # 2. Explicit 6 / 8 experiment
    cfg_exp = load_openrouter_config({
        "THERMALFEA_OPENROUTER_API_KEY": FAKE_KEY,
        "THERMALFEA_OPENROUTER_MODEL": FAKE_MODEL,
        "THERMALFEA_OPENROUTER_MAX_USD": "5.0",
        "THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK": "6",
        "THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK": "8",
    })
    assert cfg_exp.max_provider_calls_per_ask == 6
    assert cfg_exp.max_tool_calls_per_ask == 8
    assert cfg_exp.config_errors == ()
    pub = cfg_exp.public_summary()
    assert pub["max_provider_calls_per_ask"] == 6
    assert pub["max_tool_calls_per_ask"] == 8

    # 3. Invalid env values fail cleanly at config / authorization
    for env_key, bad_val in [
        ("THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK", "0"),
        ("THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK", "-1"),
        ("THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK", "1.5"),
        ("THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK", "51"),
        ("THERMALFEA_OPENROUTER_MAX_PROVIDER_CALLS_PER_ASK", "abc"),
        ("THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK", "0"),
        ("THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK", "201"),
        ("THERMALFEA_OPENROUTER_MAX_TOOL_CALLS_PER_ASK", "bad"),
    ]:
        cfg_bad = load_openrouter_config({
            "THERMALFEA_OPENROUTER_API_KEY": FAKE_KEY,
            "THERMALFEA_OPENROUTER_MODEL": FAKE_MODEL,
            "THERMALFEA_OPENROUTER_MAX_USD": "5.0",
            env_key: bad_val,
        })
        assert cfg_bad.config_errors and any(env_key in e for e in cfg_bad.config_errors)

    # 4. Cap max_tool_calls_per_ask=3 on a 4-tool sequence -> 4th call skipped (not dispatched)
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    wall_calls = {"n": 0}

    def _four_tools_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        wall_calls["n"] += 1
        if wall_calls["n"] == 1:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "t1",
                                "type": "function",
                                "function": {"name": "inspect_wall", "arguments": "{}"},
                            },
                            {
                                "id": "t2",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": '{"h_W_m2K": 2000}',
                                },
                            },
                            {
                                "id": "t3",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": '{"h_W_m2K": 1500}',
                                },
                            },
                            {
                                "id": "t4",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": '{"h_W_m2K": 500}',
                                },
                            },
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 120, "completion_tokens": 60, "cost": 0.0002},
            })
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Completed within tool limit."},
            }],
            "usage": {"prompt_tokens": 220, "completion_tokens": 40, "cost": 0.0002},
        })

    ctrl_cap = LiveWorkbenchController(
        OpenRouterConfig(
            api_key=FAKE_KEY,
            model=FAKE_MODEL,
            max_usd=5.0,
            max_provider_calls_per_ask=3,
            max_tool_calls_per_ask=3,
        ),
        cache,
        transport=_four_tools_transport,
    )
    _, auth = ctrl_cap.authorize(handle)
    st, r = ctrl_cap.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-tool-cap",
        question="Run four tools",
    )
    assert st == 200
    tr = r["trace"]
    assert tr["counts"]["tool_attempts"] == 3
    assert tr["counts"]["tool_skipped"] == 1
    assert tr["counts"]["tool_succeeded"] == 3
    assert len(r["calculations"]) == 2  # t2 (2000) and t3 (1500); t4 (500) was skipped!
    attempts = tr["invocations"][0]["tool_attempts"]
    assert attempts[3]["status"] == "skipped"
    assert tr["limit_notice"] is not None

    # 5. Cap max_provider_calls_per_ask=2 skips 3rd call and retains completed calculation
    calls_p2 = {"n": 0}

    def _p2_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        calls_p2["n"] += 1
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": f"p2_{calls_p2['n']}",
                        "type": "function",
                        "function": {"name": "compare_joint", "arguments": '{"h_W_m2K": 2000}'},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 100, "completion_tokens": 30, "cost": 0.0001},
        })

    ctrl_p2 = LiveWorkbenchController(
        OpenRouterConfig(
            api_key=FAKE_KEY,
            model=FAKE_MODEL,
            max_usd=5.0,
            max_provider_calls_per_ask=2,
            max_tool_calls_per_ask=4,
        ),
        cache,
        transport=_p2_transport,
    )
    _, auth2 = ctrl_p2.authorize(handle)
    st2, r2 = ctrl_p2.ask(
        conversation_id=auth2["conversation_id"],
        snapshot_handle=handle,
        request_id="req-prov-cap",
        question="Keep calling",
    )
    assert st2 == 200
    assert calls_p2["n"] == 2
    assert r2["status"] == "partial"
    assert len(r2["calculations"]) == 2
    assert r2["trace"]["counts"]["provider_calls"] == 2
    assert r2["trace"]["limits"]["max_provider_calls"] == 2
    assert "model-call limit" in (r2["limit_notice"] or "").lower()


def test_2b2_section_c_doubled_hotslab_fixture_recovery_and_totals() -> None:
    """B3-B6: Verify Section C deterministic 3-call / 4-attempt recovery fixture & exact totals."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    wall = extract_wall_model(snap)
    assert wall is not None
    real_joint_id = wall["contact"]["id"]
    rev_tag = f"Rev{snap['study']['revision']}"

    ctrl = LiveWorkbenchController(
        make_offline_fixture_config(),
        cache,
        transport=make_offline_fixture_transport(),
    )
    _, auth = ctrl.authorize(handle)

    # Step 1: Baseline Markdown table question
    st1, r1 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-s1",
        question="Explain the baseline heat transfer in a short table.",
    )
    assert st1 == 200 and r1["status"] == "answer_ready"
    assert "| Component |" in r1["text"]
    assert "333.33 W" in r1["text"]
    assert len(r1["calculations"]) == 1
    assert r1["calculations"][0]["executedCase"].startswith("ThermalFEA · Baseline only")
    assert r1["calculations"][0]["assistantBasisNote"] is None

    # Step 2: Doubled HotSlab (agent-derived 250 W / 25 K joint drop)
    st2, r2 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-s2",
        question="What happens if I double HotSlab thickness from 10 mm to 20 mm?",
    )
    assert st2 == 200 and r2["status"] == "answer_ready"
    assert "250.00 W" in r2["text"]
    assert "25.00 K" in r2["text"]
    assert "derived" in r2["text"].lower()

    # Step 3: Independent verification (exact Section C recovery sequence)
    st3, r3 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-s3",
        question=(
            "Can you verify that 250 W result with ThermalFEA's tool, "
            "even though the tool only changes joint conductance?"
        ),
    )
    assert st3 == 200 and r3["status"] == "answer_ready"
    tr = r3["trace"]
    # Exact hitting of 3/3 and 4/4 cleanly is NOT limit exhaustion!
    assert tr["incomplete"] is False
    assert tr["limit_notice"] is None
    assert tr["counts"] == {
        "provider_calls": 3,
        "tool_attempts": 4,
        "tool_succeeded": 3,
        "tool_rejected": 1,
        "tool_skipped": 0,
    }
    # Section C exact totals
    sm = tr["summary"]
    assert sm["prompt_tokens"] == 7145
    assert sm["completion_tokens"] == 1290
    assert sm["reasoning_tokens"] == 487
    assert sm["non_reasoning_completion_tokens"] == 803
    assert sm["cost_usd"] == pytest.approx(0.0058, abs=1e-9)
    assert sm["cost_complete"] is True
    assert sm["cost_approximate"] is True

    # Invocation 1 has inspect_wall (ok) + compare_joint(joint_id=rN) (rejected)
    inv1_att = tr["invocations"][0]["tool_attempts"]
    assert len(inv1_att) == 2
    assert inv1_att[0]["tool"] == "inspect_wall" and inv1_att[0]["status"] == "ok"
    assert inv1_att[1]["tool"] == "compare_joint" and inv1_att[1]["status"] == "rejected"
    assert inv1_att[1]["submitted_args"]["joint_id"] == rev_tag
    assert inv1_att[1]["recovery"]["status"] == "corrected"
    assert inv1_att[1]["recovery"]["by_attempt_index"] == 3
    assert real_joint_id in inv1_att[1]["recovery"]["summary"]

    # Invocation 2 has attempt #3 (baseline ok) + attempt #4 (h=500 ok, distinct trial)
    inv2_att = tr["invocations"][1]["tool_attempts"]
    assert len(inv2_att) == 2
    assert inv2_att[0]["attempt_index"] == 3 and inv2_att[0]["status"] == "ok"
    assert inv2_att[1]["attempt_index"] == 4 and inv2_att[1]["status"] == "ok"
    assert inv2_att[1]["submitted_args"]["h_W_m2K"] == 500
    assert inv2_att[1]["calculation_id"] is not None

    # B5: Literal executed case vs assistant-stated basis_note
    trial_calc = r3["calculations"][-1]
    assert trial_calc["primary"]["Q_W"] == pytest.approx(250.0)
    assert trial_calc["primary"]["dT_joint_K"] == pytest.approx(50.0)
    assert "Joint trial only" in trial_calc["executedCase"]
    assert "500 W/(m²·K)" in trial_calc["executedCase"]
    assert "Both slabs 10 mm" in trial_calc["executedCase"]
    assert trial_calc["assistantBasisNote"] is not None
    assert "25 K" in trial_calc["assistantBasisNote"]

    # Input context grows monotonically from Call 1 -> Call 2 -> Call 3
    ctx_in = [inv["input_context"]["reported_prompt_tokens"] for inv in tr["invocations"]]
    assert ctx_in == [1488, 2305, 3352]
    assert tr["cumulative_input_context"]["reported_prompt_tokens"] == 7145


def test_2b2_b4_b5_b6_unresolved_cross_question_basis_note_and_missing_metadata() -> None:
    """B4/B5/B6: Unresolved stays unresolved across questions; basis_note safety; mixed None."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)

    # 1. Malformed basis_note falls back to None without failing valid compare_joint
    wall = extract_wall_model(snap)
    assert wall is not None
    ok_t, res_t, calc_t, _ = run_read_only_tool(
        snap,
        wall,
        "compare_joint",
        {"h_W_m2K": 500, "basis_note": 12345},
        calc_id_factory=lambda: "calc-bad-note",
    )
    assert ok_t is True and calc_t is not None
    assert calc_t["primary"]["Q_W"] == pytest.approx(250.0)
    assert calc_t["assistantBasisNote"] is None
    assert res_t.get("assistant_basis_note") is None

    # 2. Unresolved rejection in Q1 is NOT closed by valid call in Q2; mixed None reasoning/cost
    call_idx = {"n": 0}

    def _seq_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        call_idx["n"] += 1
        n = call_idx["n"]
        if n == 1:
            # Q1 call 1: invalid joint_id + unsupported arg, reasoning reported
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "bad_1",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"joint_id": "bad_id", "thickness_mm": 20}',
                            },
                        }],
                    },
                }],
                "usage": {
                    "prompt_tokens": 200,
                    "completion_tokens": 120,
                    "completion_tokens_details": {"reasoning_tokens": 90},
                    "cost": 0.0004,
                },
            })
        if n == 2:
            # Q1 call 2: final answer without retrying compare_joint; reasoning & cost omitted!
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": "The tool rejected the unknown argument.",
                    },
                }],
                "usage": {"prompt_tokens": 300, "completion_tokens": 40},
            })
        if n == 3:
            # Q2 call 1: valid compare_joint (must NOT retroactively close Q1's unresolved!)
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "ok_2",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"h_W_m2K": 500}',
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 220, "completion_tokens": 30, "cost": 0.0},
            })
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Direct trial Q = 250 W."},
            }],
            "usage": {"prompt_tokens": 310, "completion_tokens": 25, "cost": 0.0},
        })

    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_seq_transport,
    )
    _, auth = ctrl.authorize(handle)
    st1, r1 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-q1-unres",
        question="Try thickness",
    )
    assert st1 == 200
    tr1 = r1["trace"]
    att1 = tr1["invocations"][0]["tool_attempts"][0]
    assert att1["status"] == "rejected"
    assert att1["unknown_keys"] == ["thickness_mm"]
    assert att1["recovery"]["status"] == "unresolved"
    # B6 mixed coverage: reasoning reported on 1 of 2 calls; cost reported on 1 of 2 calls
    assert tr1["summary"]["reasoning_tokens"] == 90
    assert tr1["summary"]["reasoning_tokens_calls"] == 1
    assert tr1["summary"]["cost_usd"] == pytest.approx(0.0004)
    assert tr1["summary"]["cost_known_calls"] == 1
    assert tr1["summary"]["cost_complete"] is False
    assert r1["spending"]["unknown_charge"] is True

    # Reconcile unknown charge, then run Q2
    ctrl.reconcile_unknown_charge()
    st2, r2 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-q2-ok",
        question="Direct h=500",
    )
    assert st2 == 200
    # Zero charge (0.0) stays distinct from missing charge
    assert r2["trace"]["summary"]["cost_usd"] == 0.0
    assert r2["trace"]["summary"]["cost_complete"] is True
    assert r2["spending"]["unknown_charge"] is False
    # Q1 trace still has its original unresolved rejection
    assert tr1["invocations"][0]["tool_attempts"][0]["recovery"]["status"] == "unresolved"
    # Direct h=500 has no assistant basis_note
    assert r2["calculations"][0]["assistantBasisNote"] is None


def test_2b2_b7_input_context_math_utf8_and_data_boundary_sentinels() -> None:
    """B7: Largest remainders, N=0/None, attachment vs selection, and zero sentinel leakage."""
    # 1. Exact largest-remainder test case from spec
    assert allocate_largest_remainders([1, 2, 3], 10) == [2, 3, 5]
    assert allocate_largest_remainders([1, 2, 3], 0) == [0, 0, 0]
    assert allocate_largest_remainders([0, 0, 0], 10) == [0, 0, 0]

    # 2. Missing N (None) -> bytes and shares only, estimated_tokens all None
    ctx_none = estimate_input_context(
        system_prompt_text="SYS_SENTINEL_XYZ",
        tool_schemas=TOOL_SCHEMAS,
        engineering_header="Active sample: Reference wall (r6)",
        attached_object=None,
        attached_json="",
        history_exchanges=[],
        current_question="What is ΔT in W/(m²·K)?",
        intermediate_assistant_messages=[],
        intermediate_tool_messages=[],
        reported_prompt_tokens=None,
    )
    cats_none = {c["key"]: c for c in ctx_none["categories"]}
    assert all(c["estimated_tokens"] is None for c in ctx_none["categories"])
    assert cats_none["attached_object"]["bytes"] == 0
    assert cats_none["current_question"]["bytes"] == len(
        "What is ΔT in W/(m²·K)?".encode()
    )
    assert cats_none["system_instructions"]["preview"] is None
    assert cats_none["system_instructions"]["preview_omitted"] is True
    assert "SYS_SENTINEL_XYZ" not in json.dumps(ctx_none)

    # 3. Bounded preview > 2 KiB records original byte size and truncates safely
    big_text = "A" * 3000 + f" {FAKE_KEY}"
    prev = sanitize_preview(big_text, api_key=FAKE_KEY)
    assert prev["truncated"] is True
    assert prev["original_bytes"] > 2048
    assert FAKE_KEY not in prev["text"]

    # 4. End-to-end data-boundary sentinel check (no leak of key, prompt, reasoning, extra_content)
    sentinel_reasoning = "PRIVATE_REASONING_SENTINEL_9911"
    sentinel_sig = "OPAQUE_SIG_SENTINEL_8822"
    sentinel_extra = "EXTRA_TOOL_CONTENT_SENTINEL_7733"
    prompt_snippet = WALL_SYSTEM_PROMPT.splitlines()[0][:36]
    outbound_reqs: list[dict[str, Any]] = []

    def _sentinel_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        req = json.loads((body or b"{}").decode("utf-8"))
        outbound_reqs.append(req)
        if len(outbound_reqs) == 1:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "reasoning": sentinel_reasoning,
                        "reasoning_details": [
                            {"type": "reasoning.encrypted", "data": sentinel_sig}
                        ],
                        "tool_calls": [{
                            "id": "call_s1",
                            "type": "function",
                            "extra_content": {"google": {"thought_signature": sentinel_extra}},
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"h_W_m2K": 2000}',
                            },
                        }],
                    },
                }],
                "usage": {
                    "prompt_tokens": 500,
                    "completion_tokens": 100,
                    "completion_tokens_details": {"reasoning_tokens": 60},
                    "cost": 0.0005,
                },
            })
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Heat rate is 400.00 W."},
            }],
            "usage": {"prompt_tokens": 900, "completion_tokens": 30, "cost": 0.0003},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_sentinel_transport,
    )
    _, auth = ctrl.authorize(handle)
    # Without attachment (viewport selection alone is not sent)
    st, r = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="req-sentinel",
        question="Double h",
        attached_object_id=None,
    )
    assert st == 200
    dumped = json.dumps(r)
    for secret in (FAKE_KEY, sentinel_reasoning, sentinel_sig, sentinel_extra, prompt_snippet):
        assert secret not in dumped, f"Sentinel leaked into response/trace: {secret}"

    # Verify active turn 2 DID echo reasoning_details & extra_content to provider
    asst_turn2 = [m for m in outbound_reqs[1]["messages"] if m.get("role") == "assistant"][-1]
    assert asst_turn2["reasoning_details"][0]["data"] == sentinel_sig
    assert asst_turn2["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == (
        sentinel_extra
    )

    # Verify exact token sum == reported prompt_tokens on both invocations
    for inv in r["trace"]["invocations"]:
        ctx = inv["input_context"]
        assert sum(c["estimated_tokens"] for c in ctx["categories"]) == (
            ctx["reported_prompt_tokens"]
        )
    # Invocation 1 has 0 current_tool_results bytes; invocation 2 has > 0
    inv1_cats = {c["key"]: c for c in r["trace"]["invocations"][0]["input_context"]["categories"]}
    inv2_cats = {c["key"]: c for c in r["trace"]["invocations"][1]["input_context"]["categories"]}
    assert inv1_cats["attached_object"]["bytes"] == 0
    assert inv1_cats["current_tool_results"]["bytes"] == 0
    assert inv2_cats["current_tool_results"]["bytes"] > 0
    # Opaque reasoning fields counted only in aggregate under other_overhead
    assert inv2_cats["other_overhead"]["bytes"] > inv1_cats["other_overhead"]["bytes"]
    assert inv2_cats["other_overhead"]["preview_omitted"] is True


def test_2b2_localhost_http_serves_assets_and_doubled_hotslab_trace() -> None:
    """Verify real localhost HTTP server serves markdown.js and full 2B.2 trace end-to-end."""
    server, base, _ = _start_server(
        sample_key="wall",
        live_config=make_offline_fixture_config(),
        live_transport=make_offline_fixture_transport(),
    )
    try:
        for asset in ("/markdown.js", "/panels.js", "/styles.css"):
            st_a, _, raw_a = _http_req(base, asset)
            assert st_a == 200 and len(raw_a) > 200

        st_s, _, snap_raw = _http_req(base, "/api/snapshot?sample=wall")
        assert st_s == 200
        handle = json.loads(snap_raw.decode("utf-8"))["meta"]["snapshot_handle"]

        st_st, _, status_raw = _http_req(base, "/api/live/status")
        assert st_st == 200
        status_doc = json.loads(status_raw.decode("utf-8"))
        token = status_doc["csrf_token"]
        assert status_doc["config"]["max_provider_calls_per_ask"] == 3
        assert status_doc["config"]["max_tool_calls_per_ask"] == 4

        hdrs = {
            "Origin": base,
            "Content-Type": "application/json",
            "X-ThermalFEA-Token": token,
        }
        st_auth, _, auth_raw = _http_req(
            base,
            "/api/live/authorize",
            method="POST",
            headers=hdrs,
            body=json.dumps({"snapshot_handle": handle}).encode("utf-8"),
        )
        assert st_auth == 200
        conv_id = json.loads(auth_raw.decode("utf-8"))["conversation_id"]

        st_ask, _, ask_raw = _http_req(
            base,
            "/api/live/ask",
            method="POST",
            headers=hdrs,
            body=json.dumps({
                "conversation_id": conv_id,
                "snapshot_handle": handle,
                "request_id": "http-2b2-verify",
                "question": (
                    "Can you verify that 250 W result with ThermalFEA's tool, "
                    "even though the tool only changes joint conductance?"
                ),
            }).encode("utf-8"),
        )
        assert st_ask == 200
        reply = json.loads(ask_raw.decode("utf-8"))
        assert reply["status"] == "answer_ready"
        assert reply["trace"]["counts"] == {
            "provider_calls": 3,
            "tool_attempts": 4,
            "tool_succeeded": 3,
            "tool_rejected": 1,
            "tool_skipped": 0,
        }
        assert reply["trace"]["summary"]["prompt_tokens"] == 7145
        assert reply["trace"]["summary"]["cost_usd"] == pytest.approx(0.0058, abs=1e-9)
        assert reply["calculations"][-1]["executedCase"].startswith(
            "ThermalFEA · Joint trial only"
        )
        assert reply["calculations"][-1]["assistantBasisNote"] is not None
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 10. WB-15 through WB-17 Corrective Closeout & Minor Follow-Ups
# ---------------------------------------------------------------------------


def test_wb15_asymmetric_and_reference_fixture_consistency() -> None:
    """WB-15: Fixture derives temperatures/geometry from tool outputs on both samples."""
    cache = SnapshotCache()

    # A. Asymmetric wall: 450 K -> 290 K (dT = 160 K), 15 mm HotSlab, 53.33 W baseline
    snap_asym = export_sample_snapshot("wall_asymmetric")
    h_asym = cache.put(snap_asym)
    ctrl_asym = LiveWorkbenchController(
        make_offline_fixture_config(),
        cache,
        transport=make_offline_fixture_transport(),
    )
    _, auth_a = ctrl_asym.authorize(h_asym)

    # 1. Baseline Markdown table uses actual 450 K -> 290 K and dT = 160 K (never 400/300/100)
    st1, r1 = ctrl_asym.ask(
        conversation_id=auth_a["conversation_id"],
        snapshot_handle=h_asym,
        request_id="wb15-asym-table",
        question="Explain the baseline heat transfer in a short table.",
    )
    assert st1 == 200 and r1["status"] == "answer_ready"
    assert "450 K → 290 K" in r1["text"]
    assert "ΔT = 160 K" in r1["text"]
    assert "53.33 W" in r1["text"]
    assert "22.22 K" in r1["text"]
    assert "3.000 K/W" in r1["text"]
    assert "unassigned top edge" in r1["text"].lower()
    assert "400 K" not in r1["text"]
    assert "300 K" not in r1["text"]
    assert "ΔT = 100 K" not in r1["text"]

    # 2. Doubled HotSlab on asymmetric wall (15 mm -> 30 mm Carbon steel, k=45):
    #    R_left doubles 0.083 -> 0.167 K/W, R_total = 37/12 = 3.083 K/W,
    #    Q = 1920/37 = 51.89 W (-2.7%), dT_joint = 800/37 = 21.62 K
    st2, r2 = ctrl_asym.ask(
        conversation_id=auth_a["conversation_id"],
        snapshot_handle=h_asym,
        request_id="wb15-asym-double",
        question="What happens if I double HotSlab thickness?",
    )
    assert st2 == 200 and r2["status"] == "answer_ready"
    assert "15 mm → 30 mm" in r2["text"]
    assert "3.083 K/W" in r2["text"]
    assert "51.89 W" in r2["text"]
    assert "21.62 K" in r2["text"]
    assert "450 K / 290 K" in r2["text"]
    assert "250.00 W" not in r2["text"]
    assert "10 mm → 20 mm" not in r2["text"]

    # 3. Reference-specific 250 W verification is restricted to Reference wall
    st3, r3 = ctrl_asym.ask(
        conversation_id=auth_a["conversation_id"],
        snapshot_handle=h_asym,
        request_id="wb15-asym-ref-guard",
        question="Can you verify that 250 W result with ThermalFEA's tool?",
    )
    assert st3 == 200 and r3["status"] == "answer_ready"
    assert "450 K → 290 K" in r3["text"]
    assert "53.33 W" in r3["text"]
    assert "51.89 W" in r3["text"]
    assert r3["trace"]["counts"]["tool_rejected"] == 0

    # B. Reference wall retains consistent 400 K -> 300 K, 333.33 W, and 250.00 W / 25.00 K
    snap_ref = export_sample_snapshot("wall")
    h_ref = cache.put(snap_ref)
    ctrl_ref = LiveWorkbenchController(
        make_offline_fixture_config(),
        cache,
        transport=make_offline_fixture_transport(),
    )
    _, auth_r = ctrl_ref.authorize(h_ref)
    st_r, r_r = ctrl_ref.ask(
        conversation_id=auth_r["conversation_id"],
        snapshot_handle=h_ref,
        request_id="wb15-ref-table",
        question="Explain the baseline heat transfer in a short table.",
    )
    assert st_r == 200
    assert "400 K → 300 K" in r_r["text"]
    assert "ΔT = 100 K" in r_r["text"]
    assert "333.33 W" in r_r["text"]


def test_wb16_context_preview_sanitizes_unsupported_arguments_and_preserves_bytes() -> None:
    """WB-16: Unsupported arg sentinels never leak into previews while byte weights stay exact."""
    sentinel_a = "HARMLESS_UNSUPPORTED_SENTINEL_ALPHA_91"
    sentinel_b = "HARMLESS_UNSUPPORTED_SENTINEL_BETA_92_" + ("X" * 160)
    sentinel_c = "HARMLESS_UNKNOWN_TOOL_SENTINEL_GAMMA_93"
    sentinel_d = "HARMLESS_BAD_JSON_SENTINEL_DELTA_94"

    def _run_with_payload(extra_payload: str) -> dict[str, Any]:
        call_n = {"n": 0}

        def _transport(method, url, headers, body, timeout_s):
            if method == "GET":
                return _good_key_resp()
            call_n["n"] += 1
            if call_n["n"] == 1:
                return _json_resp({
                    "model": FAKE_MODEL,
                    "choices": [{
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "tc_unsup",
                                    "type": "function",
                                    "function": {
                                        "name": "compare_joint",
                                        "arguments": json.dumps({
                                            "joint_id": "bad_id",
                                            "thickness_mm": sentinel_a,
                                            "secret_note": extra_payload,
                                        }),
                                    },
                                },
                                {
                                    "id": "tc_unktool",
                                    "type": "function",
                                    "function": {
                                        "name": "mutate_wall",
                                        "arguments": json.dumps({"payload": sentinel_c}),
                                    },
                                },
                                {
                                    "id": "tc_badjson",
                                    "type": "function",
                                    "function": {
                                        "name": "inspect_wall",
                                        "arguments": f"{{not_json: {sentinel_d}",
                                    },
                                },
                            ],
                        },
                    }],
                    "usage": {"prompt_tokens": 400, "completion_tokens": 80, "cost": 0.0002},
                })
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "Rejected unsupported calls."},
                }],
                "usage": {"prompt_tokens": 900, "completion_tokens": 20, "cost": 0.0002},
            })

        cache = SnapshotCache()
        snap = export_sample_snapshot("wall")
        handle = cache.put(snap)
        ctrl = LiveWorkbenchController(
            OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
            cache,
            transport=_transport,
        )
        _, auth = ctrl.authorize(handle)
        st, resp = ctrl.ask(
            conversation_id=auth["conversation_id"],
            snapshot_handle=handle,
            request_id="wb16-req",
            question="Try unsupported fields",
        )
        assert st == 200
        return resp

    resp_small = _run_with_payload("short")
    resp_large = _run_with_payload(sentinel_b)

    dumped = json.dumps(resp_large)
    for sentinel in (sentinel_a, sentinel_b, sentinel_c, sentinel_d):
        assert sentinel not in dumped, f"Unsupported argument sentinel leaked: {sentinel}"

    # Context preview for invocation 2 still shows allowed arg & unsupported key names only
    inv2_cats = {
        c["key"]: c
        for c in resp_large["trace"]["invocations"][1]["input_context"]["categories"]
    }
    asst_prev = inv2_cats["current_assistant_calls"]["preview"] or ""
    assert "bad_id" in asst_prev
    assert "thickness_mm" in asst_prev
    assert "secret_note" in asst_prev
    assert "invalid JSON arguments omitted" in asst_prev
    assert "unsupported tool; arguments omitted" in asst_prev

    # Original wire byte weight is preserved (large sentinel weighs more than short payload)
    small_bytes = next(
        c["bytes"]
        for c in resp_small["trace"]["invocations"][1]["input_context"]["categories"]
        if c["key"] == "current_assistant_calls"
    )
    large_bytes = inv2_cats["current_assistant_calls"]["bytes"]
    assert large_bytes - small_bytes == len(sentinel_b.encode()) - len(b"short")


def test_wb17_recovery_attribution_causality_and_modes() -> None:
    """WB-17: Require later provider invocation; distinguish same-call, unrelated, and revised."""
    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    wall = extract_wall_model(snap)
    assert wall is not None
    real_joint_id = wall["contact"]["id"]

    # Case A: Same-invocation sibling success MUST NOT be attributed as a correction!
    call_a = {"n": 0}

    def _same_inv_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        call_a["n"] += 1
        if call_a["n"] == 1:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "a1_bad",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": '{"joint_id": "bad_same_inv"}',
                                },
                            },
                            {
                                "id": "a2_ok",
                                "type": "function",
                                "function": {
                                    "name": "compare_joint",
                                    "arguments": json.dumps({"joint_id": real_joint_id}),
                                },
                            },
                        ],
                    },
                }],
                "usage": {"prompt_tokens": 200, "completion_tokens": 50, "cost": 0.0002},
            })
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Done."},
            }],
            "usage": {"prompt_tokens": 350, "completion_tokens": 20, "cost": 0.0001},
        })

    ctrl_a = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_same_inv_transport,
    )
    _, auth_a = ctrl_a.authorize(handle)
    st_a, r_a = ctrl_a.ask(
        conversation_id=auth_a["conversation_id"],
        snapshot_handle=handle,
        request_id="wb17-same-inv",
        question="Same invocation check",
    )
    assert st_a == 200
    att_a1 = r_a["trace"]["invocations"][0]["tool_attempts"][0]
    assert att_a1["status"] == "rejected"
    assert att_a1["recovery"]["status"] == "unresolved"
    assert att_a1["recovery"]["by_attempt_index"] is None
    assert "same model call" in att_a1["recovery"]["summary"].lower()

    # Case B: Rejected baseline in Call 1 followed ONLY by hypothetical h=500 trial in Call 2
    # -> neutral later_succeeded wording (causality not assumed; NOT "corrected")
    call_b = {"n": 0}

    def _unrelated_trial_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        call_b["n"] += 1
        if call_b["n"] == 1:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "b1_bad",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": '{"joint_id": "r6"}',
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 200, "completion_tokens": 30, "cost": 0.0001},
            })
        if call_b["n"] == 2:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "b2_trial",
                            "type": "function",
                            "function": {
                                "name": "compare_joint",
                                "arguments": json.dumps(
                                    {"joint_id": real_joint_id, "h_W_m2K": 500}
                                ),
                            },
                        }],
                    },
                }],
                "usage": {"prompt_tokens": 300, "completion_tokens": 30, "cost": 0.0001},
            })
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Trial complete."},
            }],
            "usage": {"prompt_tokens": 420, "completion_tokens": 20, "cost": 0.0001},
        })

    ctrl_b = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_unrelated_trial_transport,
    )
    _, auth_b = ctrl_b.authorize(handle)
    st_b, r_b = ctrl_b.ask(
        conversation_id=auth_b["conversation_id"],
        snapshot_handle=handle,
        request_id="wb17-unrelated",
        question="Unrelated later trial",
    )
    assert st_b == 200
    att_b1 = r_b["trace"]["invocations"][0]["tool_attempts"][0]
    assert att_b1["recovery"]["status"] == "later_succeeded"
    assert att_b1["recovery"]["by_attempt_index"] == 2
    assert att_b1["recovery"]["by_invocation_index"] == 2
    assert "causality is not assumed" in att_b1["recovery"]["summary"].lower()


def test_2b2_server_spending_tracks_incomplete_token_coverage() -> None:
    """Minor follow-up: Server spending tracks partial token coverage vs. complete totals."""
    call_n = {"n": 0}

    def _partial_usage_transport(method, url, headers, body, timeout_s):
        if method == "GET":
            return _good_key_resp()
        call_n["n"] += 1
        if call_n["n"] == 1:
            return _json_resp({
                "model": FAKE_MODEL,
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "First reply."},
                }],
                "usage": {
                    "prompt_tokens": 300,
                    "completion_tokens": 100,
                    "completion_tokens_details": {"reasoning_tokens": 60},
                    "cost": 0.0003,
                },
            })
        # Second call omits all token fields (reports cost only)
        return _json_resp({
            "model": FAKE_MODEL,
            "choices": [{
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Second reply."},
            }],
            "usage": {"cost": 0.0002},
        })

    cache = SnapshotCache()
    snap = export_sample_snapshot("wall")
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=FAKE_MODEL, max_usd=5.0),
        cache,
        transport=_partial_usage_transport,
    )
    _, auth = ctrl.authorize(handle)
    ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="cov-1",
        question="First",
    )
    _, r2 = ctrl.ask(
        conversation_id=auth["conversation_id"],
        snapshot_handle=handle,
        request_id="cov-2",
        question="Second",
    )
    sp = r2["spending"]
    assert sp["provider_calls"] == 2
    assert sp["prompt_tokens"] == 300
    assert sp["prompt_tokens_calls"] == 1
    assert sp["completion_tokens"] == 100
    assert sp["completion_tokens_calls"] == 1
    assert sp["reasoning_tokens"] == 60
    assert sp["reasoning_tokens_calls"] == 1





