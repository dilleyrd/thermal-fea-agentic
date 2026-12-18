"""Offline tests for the 2C.0.4 editable agent list and model ID parsing (Check 3).

No network: catalog lookups use injected fetchers; the profile store, agent list and runner
output live in temporary folders.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from thermalfea.study.workbench_agents import (
    AgentListStore,
    ModelInputError,
    parse_model_input,
    validate_catalog,
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("anthropic/claude-opus-5.5", "anthropic/claude-opus-5.5"),
        ("  MiniMax/MiniMax-M4  ", "MiniMax/MiniMax-M4"),  # case preserved
        ("meta-llama/llama-4:free", "meta-llama/llama-4:free"),  # supported suffix kept
        ("https://openrouter.ai/openai/gpt-6.3-astra", "openai/gpt-6.3-astra"),
        ("https://www.openrouter.ai/openai/gpt-6.3-astra/providers?x=1#top",
         "openai/gpt-6.3-astra"),
        ("https://openrouter.ai/anthropic/claude-fable-5.2/", "anthropic/claude-fable-5.2"),
    ],
)
def test_parse_model_input_accepts_ids_and_model_pages(text: str, expected: str) -> None:
    assert parse_model_input(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "claude",  # no provider
        "http://openrouter.ai/openai/gpt-6.3-astra",  # not https
        "https://evil.example/openai/gpt-6.3-astra",  # foreign host
        "https://user:pw@openrouter.ai/openai/gpt-6.3-astra",  # credentials
        "https://openrouter.ai/models",  # not an individual model page
        "https://openrouter.ai/docs/quickstart",
        "https://openrouter.ai/api/v1/models",
        "sk-or-v1-abcdef0123456789",  # secret
        "openrouter/auto",  # routing alias
        "a/b c",
        "x" * 600,
    ],
)
def test_parse_model_input_rejects_unsafe_or_non_model_input(text: str) -> None:
    with pytest.raises(ModelInputError):
        parse_model_input(text)


def test_agent_list_store_distinguishes_uninitialized_and_empty(tmp_path: Path) -> None:
    store = AgentListStore(tmp_path / "agents.json")
    assert store.get() is None
    assert store.set(["p1", "p2", "p1", ""]) == ["p1", "p2"]
    assert store.get() == ["p1", "p2"]
    assert store.set([]) == []
    assert store.get() == []


def test_validate_catalog_filters_and_bounds() -> None:
    raw = {"data": [
        {"id": "openai/gpt-6.3-astra", "name": "Astra"},
        {"id": "openrouter/auto", "name": "Auto"},
        {"id": "bad id", "name": "x"},
        {"id": "x/y", "name": 5},
        {"id": "openai/gpt-6.3-astra", "name": "dup"},
        {"id": "z/<script>", "name": "<b>z</b>"},
    ]}
    out = validate_catalog(raw)
    assert out == [{"id": "openai/gpt-6.3-astra", "name": "Astra"}]
    with pytest.raises(ValueError):
        validate_catalog({"data": []})
    with pytest.raises(ValueError):
        validate_catalog(json.loads('{"nope": 1}'))



# ---------------------------------------------------------------------------
# RunnerService agent management, catalog and record lookup (Checks 3 and 6)
# ---------------------------------------------------------------------------

import time  # noqa: E402

from workbench_fakes import RecordingTransport, make_controller, tool_call  # noqa: E402

from thermalfea.study.workbench import export_sample_snapshot  # noqa: E402
from thermalfea.study.workbench_runner import RunnerService  # noqa: E402
from thermalfea.study.workbench_suites import SuiteStore  # noqa: E402

SNAP = export_sample_snapshot("wall")


def _svc(tmp_path: Path, transport=None, fetcher=None):  # noqa: ANN001, ANN202
    t = transport or RecordingTransport(default=({"content": "ok"}, "stop"))
    ctrl, _c, _h = make_controller(tmp_path, t)
    svc = RunnerService(
        manual=ctrl, suite_store=SuiteStore(tmp_path / "suites.json"),
        profile_store=ctrl.profile_store, output_root=tmp_path / "out",
        snapshot_provider=lambda k: SNAP, transport=t, timeout_s=5.0,
        agent_list=AgentListStore(tmp_path / "agents.json"), catalog_fetcher=fetcher,
    )
    return svc, ctrl, t


def test_agent_add_edit_remove_restore_and_reload(tmp_path: Path) -> None:
    svc, ctrl, t = _svc(tmp_path)
    active_before = ctrl.active_profile_snapshot()
    st, lst = svc.agents_list({})
    assert st == 200 and lst["initialized"] is False and lst["entries"] == []
    st, pv = svc.agents_preview({"model_input": "https://openrouter.ai/openai/gpt-6.3-astra?x=1",
                                 "display_name": "Astra"})
    assert st == 200 and pv["model"] == "openai/gpt-6.3-astra" and pv["identical"] is None
    assert pv["settings_source"].startswith("New profile")
    st, a = svc.agents_add({"model_input": "openai/gpt-6.3-astra", "display_name": "Astra"})
    assert st == 200
    astra = a["profile"]
    # Duplicate: identical settings require explicit confirmation; name collision suggests.
    st, dup = svc.agents_add({"model_input": "openai/gpt-6.3-astra", "display_name": "Astra 2"})
    assert st == 409 and dup["error_code"] == "identical_profile"
    st, dup = svc.agents_add({"model_input": "minimax/minimax-m4", "display_name": "Astra"})
    assert st == 409 and dup["suggested_name"] == "Astra (2)"
    # Same model, different settings is a legitimate second profile.
    ctrl.profile_store.create_profile(name="Astra recent", settings={
        "model": "openai/gpt-6.3-astra", "history_mode": "recent"})
    st, lst = svc.agents_list({})
    assert [e["name"] for e in lst["entries"]] == ["Astra"]  # list initialized on first add
    assert [h["name"] for h in lst["hidden"]] == ["Astra recent"]
    st, _ = svc.agents_restore({"profile_id": lst["hidden"][0]["profile_id"]})
    # Edit: version-checked revision showing what changes.
    st, pv = svc.agents_preview({"model_input": "openai/gpt-6.3-astra-pro", "display_name":
                                 "Astra Pro", "profile_id": astra["profile_id"]})
    assert {c["field"] for c in pv["changes"]} == {"Display name", "Model ID"}
    st, ed = svc.agents_edit({"profile_id": astra["profile_id"], "expected_revision": 1,
                              "model_input": "openai/gpt-6.3-astra-pro",
                              "display_name": "Astra Pro"})
    assert st == 200 and ed["profile"]["revision"] == 2
    st, stale = svc.agents_edit({"profile_id": astra["profile_id"], "expected_revision": 1,
                                 "model_input": "openai/x-1", "display_name": "Astra Pro"})
    assert st == 409
    st, cp = svc.agents_edit({"profile_id": astra["profile_id"], "expected_revision": 2,
                              "model_input": "openai/gpt-6.3-astra-pro",
                              "display_name": "Astra Pro", "save_as_copy": True})
    assert st == 200 and cp["profile"]["name"] == "Astra Pro (copy)"
    # Remove hides only; the profile and its revision remain.
    st, lst = svc.agents_remove({"profile_id": astra["profile_id"]})
    assert astra["profile_id"] not in [e["profile_id"] for e in lst["entries"]]
    assert ctrl.profile_store.get_profile(astra["profile_id"])["revision"] == 2
    # Reload: a fresh service over the same files sees the same list.
    svc2, _c2, _t2 = _svc(tmp_path)
    st, lst2 = svc2.agents_list({})
    assert [e["profile_id"] for e in lst2["entries"]] == [e["profile_id"] for e in lst["entries"]]
    # Intentionally empty list stays empty (distinct from uninitialized).
    for e in lst2["entries"]:
        svc2.agents_remove({"profile_id": e["profile_id"]})
    st, empty = svc2.agents_list({})
    assert empty["initialized"] is True and empty["entries"] == []
    # Nothing touched the manual session or sent a request; no secret persisted.
    assert ctrl.active_profile_snapshot() == active_before and t.bodies == []
    for f in tmp_path.glob("*.json"):
        assert "sk-or-" not in f.read_text(encoding="utf-8")


def test_catalog_success_timeout_and_offline(tmp_path: Path) -> None:
    calls: list[str] = []

    def ok():  # noqa: ANN202
        calls.append("fetch")
        return [{"id": "openai/gpt-6.3-astra", "name": "Astra"}]

    def slow():  # noqa: ANN202
        raise TimeoutError

    svc, _c, t = _svc(tmp_path, fetcher=ok)
    st, cat = svc.catalog({})
    assert st == 200 and cat["models"][0]["id"] == "openai/gpt-6.3-astra" and calls == ["fetch"]
    svc, _c, _t = _svc(tmp_path / "b", fetcher=slow)
    st, cat = svc.catalog({})
    assert st == 504 and cat["error_code"] == "catalog_timeout"
    svc, _c, _t = _svc(tmp_path / "c", fetcher=None)
    st, cat = svc.catalog({})
    assert st == 503 and "offline" in cat["error"]
    assert t.bodies == []  # the catalog never uses the provider transport


def test_fetch_openrouter_catalog_request_disclosure(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real fetcher sends one fixed GET with no key, cookie, prompt or profile data."""
    import io
    import urllib.request

    from thermalfea.study import workbench_agents as wa

    seen: dict[str, object] = {}

    class _Resp(io.BytesIO):
        def __enter__(self):  # noqa: ANN204
            return self

        def __exit__(self, *a):  # noqa: ANN002, ANN204
            return False

    def fake_urlopen(req, timeout):  # noqa: ANN001, ANN202
        seen.update(url=req.full_url, method=req.get_method(), headers=dict(req.header_items()),
                    data=req.data, timeout=timeout)
        return _Resp(json.dumps({"data": [{"id": "a/b", "name": "B"}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert wa.fetch_openrouter_catalog() == [{"id": "a/b", "name": "B"}]
    assert seen["url"] == "https://openrouter.ai/api/v1/models" and seen["method"] == "GET"
    assert seen["data"] is None and seen["timeout"] == wa.CATALOG_TIMEOUT_S
    hdrs = {k.lower(): v for k, v in seen["headers"].items()}
    assert "authorization" not in hdrs and "cookie" not in hdrs


def test_record_lookup_is_scoped_to_run_and_slot(tmp_path: Path) -> None:
    t = RecordingTransport([
        ({"content": None, "tool_calls": [tool_call("c1", "compare_joint", {})]}, "tool_calls"),
        ({"content": "Q = 333.33 W. \\(R=\\frac{L}{kA}\\)"}, "stop"),
        ({"content": "Which target do you want?\n[[thermalfea-intent: clarification]]"}, "stop"),
    ])
    svc, ctrl, _t = _svc(tmp_path, transport=t)
    suite = svc._suites.save({"schema": "thermalfea-prompt-suite/1", "suite_id": "r",  # noqa: SLF001
                              "name": "R", "source": {"kind": "sample", "sample_key": "wall"},
                              "prompts": [{"id": "A", "text": "Heat rate?", "references": []},
                                          {"id": "B", "text": "Improve it.", "references": []}]},
                             expected_revision=None)
    st, res = svc.make_plan({"suite_id": "r", "suite_revision": suite["revision"],
                             "profiles": [{"kind": "active"}]})
    plan = res["plan"]
    st, run = svc.start({"plan_id": plan["plan_id"], "plan_fingerprint": plan["plan_fingerprint"]})
    rid = run["run"]["run_id"]
    for _ in range(500):
        _, s = svc.status({"run_id": rid})
        if s["run"]["state"] != "running" and s["run"]["package"]["status"] != "pending":
            break
        time.sleep(0.02)
    view = s["run"]
    assert view["prompts"][1]["text"] == "Improve it." and view["results"]["totals"][
        "provider_calls"] == 3
    st, r1 = svc.record({"run_id": rid, "slot": 1})
    assert st == 200 and r1["record"]["question"]["status"] == "answer_ready"
    ev = r1["record"]["evidence"]
    assert len(ev) == 1 and ev[0]["calculation_id"] in r1["record"]["question"]["evidence_ids"]
    st, r2 = svc.record({"run_id": rid, "slot": 2})
    assert r2["record"]["question"]["intent"] == "clarification"
    # The record shown in Results is exactly the record in the reopened ZIP.
    import io
    import zipfile

    st, data, _name = svc.download({"run_id": rid})
    zf = zipfile.ZipFile(io.BytesIO(data))
    doc = json.loads(zf.read(f"{rid}/runs/p001/r001/investigation.json"))
    zq = {q["question_id"]: q for q in doc["questions"]}
    for rec in (r1, r2):
        q = rec["record"]["question"]
        assert q == zq[q["question_id"]]
        assert rec["record"]["export_id"] == doc["export"]["export_id"]
    assert r1["record"]["provider_reported_model"] == doc["questions"][0]["invocations"][-1][
        "actual_model"]
    # Investigation totals come from the run's own records, not process-wide usage.
    assert view["results"]["totals"]["provider_calls"] == sum(
        u["provider_calls"] for u in doc["usage"]["per_question"])
    for bad in ({"run_id": rid, "slot": 3}, {"run_id": rid, "slot": "1"},
                {"run_id": "run-nope", "slot": 1}, {"run_id": rid, "slot": True}):
        st, _ = svc.record(bad)
        assert st == 404


def test_snapshot_ids_stable_within_server_process(tmp_path: Path) -> None:
    """References bind to object IDs: a page reload must not regenerate part IDs."""
    import threading
    import urllib.request

    from thermalfea.study.workbench import create_workbench_server

    server = create_workbench_server(
        lambda s: export_sample_snapshot(s or "wall"), port=0,
        available_samples=[{"key": "wall", "label": "Wall", "description": ""}],
        default_sample="wall", profile_store_path=tmp_path / "p.json",
        runner_output_root=tmp_path / "runs", suite_store_path=tmp_path / "s.json",
        catalog_fetcher=None,
    )
    base = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        def get() -> dict:
            with urllib.request.urlopen(base + "/api/snapshot?sample=wall", timeout=60) as r:
                return json.loads(r.read())
        a, b = get(), get()
        ids = lambda d: [(o["name"], o["id"]) for o in d["objects"]]  # noqa: E731
        assert ids(a) == ids(b)
        assert a["meta"]["snapshot_handle"] != b["meta"]["snapshot_handle"]
    finally:
        server.shutdown()
        server.server_close()
