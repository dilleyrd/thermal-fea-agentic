"""2C.2A.2 Check 3 (WB-44): the effective execution path is classified once on the server.

Live via OpenRouter, the offline fixture, a known (marked) test double and any other
injected callable are distinguished in status, plan, start recheck, worker invocations,
records, manifest, summary and exports. No network: the HTTPS transport is only compared by
identity, never called.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from test_workbench_runner import ANSWER, Env
from workbench_fakes import MODEL, RecordingTransport, make_controller

from thermalfea.study.openrouter_adapter import OpenRouterConfig, stdlib_https_transport
from thermalfea.study.workbench_fixture import (
    classify_execution_path,
    execution_path_view,
    make_offline_fixture_config,
    mark_test_double,
)
from thermalfea.study.workbench_runner import _record_execution


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def test_wb44_classification_rules() -> None:
    live_cfg = OpenRouterConfig(api_key="sk-or-v1-x", model=MODEL)
    https = stdlib_https_transport
    assert classify_execution_path(live_cfg, https, https) == "live_openrouter"
    assert classify_execution_path(make_offline_fixture_config(), https, https) == \
        "offline_fixture"
    assert classify_execution_path(live_cfg, RecordingTransport(), https) == "unknown"
    double = mark_test_double(RecordingTransport())
    assert classify_execution_path(live_cfg, double, https) == "simulated_test_provider"
    # A truthy non-boolean attribute is not a mark.
    fake = RecordingTransport()
    fake.thermalfea_test_double = "yes"
    assert classify_execution_path(live_cfg, fake, https) == "unknown"
    for key in ("live_openrouter", "offline_fixture", "simulated_test_provider", "unknown"):
        v = execution_path_view(key)
        assert v["key"] == key and v["label"] and "network access" in v["note"]
    assert execution_path_view("bogus")["key"] == "unknown"


def test_wb44_marked_double_manual_path_is_simulated_everywhere(tmp_path: Path) -> None:
    t = mark_test_double(RecordingTransport(default=ANSWER))
    ctrl, _cache, h = make_controller(tmp_path, t)
    st = ctrl.status_payload("tok")
    assert st["config"]["execution_path"]["key"] == "simulated_test_provider"
    assert st["config"]["execution_path"]["label"] == "Simulated test provider"
    _, auth = ctrl.authorize(h)
    cid = auth["conversation_id"]
    _, r = ctrl.ask(conversation_id=cid, snapshot_handle=h, request_id="q1", question="Q?")
    inv = r["trace"]["invocations"][0]
    assert (inv["execution_path"], inv["execution_mode"], inv["executor"],
            inv["usage_basis"]) == ("simulated_test_provider", "simulated", "test_double",
                                    "synthetic")
    usage = ctrl.usage_summary()
    assert usage["active_mode"] == "simulated"
    assert usage["simulated"]["provider_calls"] == 1 and usage["real"]["provider_calls"] == 0
    _, exp = ctrl.export_investigation(conversation_id=cid, fmt="json")
    assert exp["export"]["export"]["mode"] == "simulated_test_provider"
    assert exp["export"]["export"]["is_simulated"] is True


def test_wb44_unknown_transport_stays_on_the_real_ledger(tmp_path: Path) -> None:
    ctrl, _cache, h = make_controller(tmp_path, RecordingTransport(default=ANSWER))
    _, auth = ctrl.authorize(h)
    ctrl.ask(conversation_id=auth["conversation_id"], snapshot_handle=h, request_id="q1",
             question="Q?")
    usage = ctrl.usage_summary()
    assert usage["active_mode"] == "real" and usage["real"]["provider_calls"] == 1
    assert ctrl.status_payload("tok")["config"]["execution_path"]["key"] == "unknown"


def _run(env: Env) -> dict[str, Any]:
    suite = env.suite([{"id": "P1", "text": "Literal prompt.", "references": []}])
    st, res = env.plan(suite, [env.profile("A", MODEL)])
    assert st == 200, res
    return res["plan"]


def test_wb44_runner_plan_start_worker_record_and_exports_agree(tmp_path: Path) -> None:
    env = Env(tmp_path, mark_test_double(RecordingTransport(default=ANSWER)))
    plan = _run(env)
    assert plan["execution_path"]["key"] == "simulated_test_provider"
    assert plan["execution_mode"] == "simulated"
    assert plan["disclosure"].startswith("SIMULATED: a scripted test provider")
    assert "nothing leaves" not in plan["disclosure"]  # no network-isolation claim
    assert not any("billed by OpenRouter" in w for w in plan["warnings"])
    done = env.run(plan)
    assert done["execution_path"]["key"] == "simulated_test_provider"
    _, rec = env.svc.record({"run_id": done["run_id"], "slot": 1})
    exe = rec["record"]["execution"]
    assert exe["simulated"] is True and exe["execution_path"] == "simulated_test_provider"
    assert exe["executor"] == "test_double" and exe["usage_basis"] == "synthetic"
    assert exe["selected_profile"]["model"] == MODEL  # named separately, never credited
    for inv in rec["record"]["question"]["invocations"]:
        assert inv["execution_path"] == "simulated_test_provider"
    st, data, _ = env.svc.download({"run_id": done["run_id"]})
    zf = zipfile.ZipFile(io.BytesIO(data))
    rid = done["run_id"]
    man = json.loads(zf.read(f"{rid}/manifest.json"))
    assert man["execution_path"]["key"] == "simulated_test_provider"
    summary = zf.read(f"{rid}/execution-summary.md").decode("utf-8")
    assert "SIMULATED (Simulated test provider)" in summary
    doc = json.loads(zf.read(f"{rid}/runs/p001/r001/investigation.json"))
    assert doc["export"]["mode"] == "simulated_test_provider"


def test_wb44_start_rechecks_the_execution_path(tmp_path: Path) -> None:
    env = Env(tmp_path, mark_test_double(RecordingTransport(default=ANSWER)))
    plan = _run(env)
    env.ctrl._transport = RecordingTransport(default=ANSWER)  # noqa: SLF001 - now unknown
    st, res = env.svc.start({"plan_id": plan["plan_id"],
                             "plan_fingerprint": plan["plan_fingerprint"]})
    assert st == 409 and res["error_code"] == "stale_plan"
    assert "execution path" in res["error"]


def test_wb44_unknown_runner_warns_and_live_wording_is_reserved(tmp_path: Path) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    plan = _run(env)
    assert plan["execution_path"]["key"] == "unknown"
    assert any("Unknown transport" in w for w in plan["warnings"])
    assert not plan["disclosure"].startswith("SIMULATED")


def test_wb44_older_records_without_new_fields_stay_explicit(tmp_path: Path) -> None:
    env = Env(tmp_path, RecordingTransport(default=ANSWER))
    done = env.run(_run(env))
    run = env.svc._runs[done["run_id"]]  # noqa: SLF001
    slot = {"profile_index": 1}
    legacy_live = {"invocations": [{"execution_mode": "live"}]}
    assert _record_execution(run, slot, legacy_live)["execution_path"] == "unknown"
    https = {"invocations": [{"execution_mode": "live", "transport": "openrouter_https"}]}
    assert _record_execution(run, slot, https)["execution_path"] == "live_openrouter"
    fixture = {"invocations": [{"execution_mode": "simulated"}]}
    assert _record_execution(run, slot, fixture)["execution_path"] == "offline_fixture"
    mixed = {"invocations": [{"execution_path": "offline_fixture"},
                             {"execution_path": "unknown"}]}
    out = _record_execution(run, slot, mixed)
    assert out["execution_path"] == "unknown" and "mixed" in out["basis"]
