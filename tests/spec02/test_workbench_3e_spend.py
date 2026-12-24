"""3E: the enforced budget of a live evaluation. Offline: every transport here is a fake."""

from __future__ import annotations

import json
import subprocess
import sys
from decimal import Decimal

import pytest

from thermalfea.study import workbench
from thermalfea.study.openrouter_adapter import (
    OpenRouterConfig,
    OpenRouterError,
    chat_completion,
    stdlib_https_transport,
)
from thermalfea.study.workbench_fixture import classify_execution_path
from thermalfea.study.workbench_spend import SpendError, SpendGuard, SpendLedger, make_policy

MODEL = "openai/gpt-6-luna"


def endpoint(tag="openai", tier=None, prompt="0.0000001", completion="0.0000005", **over):
    return {"model_id": MODEL, "tag": tag, "service_tier": tier, "context_length": 1050000,
            "max_completion_tokens": 128000, "supported_parameters": ["tools", "max_tokens"],
            "pricing": {"prompt": prompt, "completion": completion,
                        "input_cache_write": "0.000000125",
                        "overrides": [{"min_prompt_tokens": 272000, "prompt": "0.0000002",
                                       "completion": "0.00000075",
                                       "input_cache_write": "0.00000025"}]}, **over}


def listing(*rows):
    return {"data": {"id": MODEL, "endpoints": list(rows) or [
        endpoint(), endpoint("openai/flex", "flex"), endpoint("openai/fast", "priority"),
        endpoint("azure", prompt="0.5")]}}


def policy(limit="10.00"):
    return make_policy(listing(), model=MODEL, route="openai", limit_usd=limit)


class Provider:
    """A fake provider: replies with a stated cost, or raises what it is given."""

    def __init__(self, cost=0.001, model=MODEL, error=None, status=200, usage=None):
        self.cost, self.model, self.error, self.status = cost, model, error, status
        self.usage, self.bodies = usage, []

    def __call__(self, method, url, headers, body, timeout_s):
        self.bodies.append(json.loads(body))
        if self.error:
            raise self.error
        usage = self.usage if self.usage is not None else {
            "prompt_tokens": 10, "completion_tokens": 5, "cost": self.cost}
        reply = {"id": "gen-1", "model": self.model, "provider": "OpenAI", "usage": usage,
                 "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]}
        return self.status, {}, json.dumps(reply).encode()


def call(guard, model=MODEL, **kw):
    kw.setdefault("request_options", guard.request_options)
    return chat_completion("k", model, [{"role": "user", "content": "hi"}], [],
                           transport=guard, **kw)


@pytest.fixture
def make(tmp_path):
    ledgers = []

    def build(provider, limit="10.00", name="b"):
        root = tmp_path / name
        led = SpendLedger(root) if root.exists() else SpendLedger.create(root, policy(limit))
        ledgers.append(led)
        return SpendGuard(led, provider)
    yield build
    for led in ledgers:
        led.close()


def test_policy_takes_the_highest_price_of_the_pinned_route_only():
    p = policy()
    assert p["price_per_token_usd"] == {"input": "2.5E-7", "output": "7.5E-7"}
    assert p["request_options"] == {
        "provider": {"order": ["openai"], "only": ["openai"], "allow_fallbacks": False,
                     "max_price": {"prompt": 0.1, "completion": 0.5}},
        "service_tier": "default"}


@pytest.mark.parametrize("rows, text", [
    ([endpoint(prompt="0")], "unpriced"),
    ([endpoint(pricing={"completion": "0.1"})], "not a number"),
    ([endpoint(max_completion_tokens=None)], "completion limit"),
    ([endpoint("azure")], "no standard endpoint"),
    ([endpoint(supported_parameters=[])], "with tools"),
    ([endpoint(pricing={"prompt": "1", "completion": "1", "request": "0.01"})], "per request"),
])
def test_an_unpriced_or_unbounded_route_is_declined(rows, text):
    with pytest.raises(SpendError, match=text):
        make_policy(listing(*rows), model=MODEL, route="openai", limit_usd="10")


def test_a_call_is_reserved_before_it_is_sent_and_settled_at_the_stated_cost(make):
    seen = []

    class Watching(Provider):
        def __call__(self, *a):
            seen.append((guard.ledger.reserved, guard.ledger.path.read_text().count("reserve\"")))
            return super().__call__(*a)
    provider = Watching(cost=0.0021)
    guard = make(provider)
    call(guard, max_tokens=4096)
    n = len(json.dumps(provider.bodies[0]).encode())
    # hand calculation: every body byte and 4,096 tokens at 2.5e-7, 128,000 tokens at 7.5e-7
    assert seen == [(Decimal(n + 4096) * Decimal("2.5e-7") + Decimal("0.096"), 1)]
    s = guard.ledger.summary()
    assert (s["settled_usd"], Decimal(s["reserved_usd"]), s["remaining_usd"]) == (
        "0.0021", 0, "9.9979")
    assert provider.bodies[0]["provider"]["only"] == ["openai"]


def test_a_call_whose_bound_does_not_fit_is_not_sent(make):
    provider = Provider()
    guard = make(provider, limit="0.05")
    with pytest.raises(OpenRouterError, match="Nothing was sent") as err:
        call(guard)
    assert err.value.code == "spend_limit_reached"
    assert provider.bodies == [] and guard.ledger.summary()["refused_calls"] == 1


@pytest.mark.parametrize("provider", [
    Provider(error=OpenRouterError("provider_timeout", "t", uncertain_charge=True)),
    Provider(error=ConnectionResetError("dropped")),
    Provider(status=500), Provider(status=429),
])
def test_a_lost_reply_keeps_its_full_reservation(make, provider):
    guard = make(provider)
    with pytest.raises(OpenRouterError):
        call(guard)
    s = guard.ledger.summary()
    assert s["settled_usd"] == "0" and s["unresolved_calls"] == 1
    assert Decimal(s["reserved_usd"]) > Decimal("0.09")


def test_retries_after_timeouts_cannot_pass_the_ceiling(make):
    provider = Provider(error=OpenRouterError("provider_timeout", "t", uncertain_charge=True))
    guard = make(provider, limit="0.30")
    codes = []
    for _ in range(6):
        with pytest.raises(OpenRouterError) as err:
            call(guard)
        codes.append(err.value.code)
    assert codes == ["provider_timeout"] * 3 + ["spend_limit_reached"] * 3
    assert len(provider.bodies) == 3 and guard.ledger.remaining >= 0


def test_a_restart_continues_the_same_allowance_without_counting_twice(make):
    first = make(Provider(cost=0.5), limit="1.00")
    call(first)
    first.guarded_transport = Provider(error=TimeoutError())
    with pytest.raises(OpenRouterError):
        call(first)
    before = first.ledger.summary()
    first.ledger.close()
    again = make(Provider(cost=0.2), limit="99")
    assert again.ledger.summary() == before
    assert again.ledger.limit == Decimal("1.00")


def test_a_crash_after_the_reservation_leaves_it_reserved(make):
    guard = make(Provider())
    guard.ledger.append("reserve", call_id="x", bound_usd="0.1")
    guard.ledger.close()
    assert make(Provider()).ledger.reserved == Decimal("0.1")


def test_an_existing_budget_is_never_replaced(tmp_path):
    SpendLedger.create(tmp_path / "b", policy()).close()
    with pytest.raises(SpendError, match="already has a ledger"):
        SpendLedger.create(tmp_path / "b", policy("50"))


def test_a_torn_or_unreadable_ledger_is_refused(tmp_path):
    led = SpendLedger.create(tmp_path / "b", policy())
    led.close()
    whole = led.path.read_text()
    for damaged in (whole + '{"kind": "reser', whole + "{}\n", "", whole.rstrip("\n")):
        led.path.write_text(damaged)
        with pytest.raises(SpendError):
            SpendLedger(tmp_path / "b")


def test_two_servers_cannot_use_one_budget(tmp_path):
    led = SpendLedger.create(tmp_path / "b", policy())
    out = subprocess.run([sys.executable, "-m", "thermalfea.study.workbench_spend", "show",
                          str(tmp_path / "b")], capture_output=True, text=True)
    led.close()
    assert out.returncode == 2 and "Another program" in out.stderr


def test_another_model_or_route_is_refused_before_sending(make):
    provider = Provider()
    guard = make(provider)
    wrong_route = {**guard.request_options, "service_tier": "priority"}
    for kw, code in (({"model": "openai/gpt-6-luna-pro"}, "spend_model_not_allowed"),
                     ({"request_options": None}, "spend_route_not_allowed"),
                     ({"request_options": wrong_route}, "spend_route_not_allowed"),
                     ({"max_tokens": 200000}, "spend_output_not_bounded")):
        with pytest.raises(OpenRouterError) as err:
            call(guard, **kw)
        assert err.value.code == code
    with pytest.raises(OpenRouterError):
        guard("GET", "https://openrouter.ai/api/v1/key", {}, None, 1.0)
    assert provider.bodies == []


@pytest.mark.parametrize("provider, reason", [
    (Provider(model="openai/gpt-6-sol"), "gpt-6-sol"),
    (Provider(model=None), "None"),
    (Provider(usage={"prompt_tokens": 1}), "did not state its cost"),
    (Provider(cost=3.0), "above its reserved bound"),
])
def test_an_unverifiable_reply_stops_paid_calls_for_good(make, provider, reason):
    guard = make(provider)
    call(guard)
    assert reason in guard.ledger.stopped
    guard.ledger.close()
    again = make(Provider())
    with pytest.raises(OpenRouterError) as err:
        call(again)
    assert err.value.code == "spend_stopped"


def test_dated_model_name_and_own_key_charge_are_accounted(make):
    guard = make(Provider(model=f"{MODEL}-20260922", usage={
        "cost": 0.001, "is_byok": True, "cost_details": {"upstream_inference_cost": 0.02}}))
    call(guard)
    assert guard.ledger.stopped is None and guard.ledger.settled == Decimal("0.021")


def test_the_ledger_holds_no_key_or_request_text(make):
    guard = make(Provider())
    chat_completion("sk-or-secret", MODEL, [{"role": "user", "content": "private words"}], [],
                    transport=guard, request_options=guard.request_options)
    text = guard.ledger.path.read_text()
    assert "sk-or-secret" not in text and "private words" not in text


def test_a_guarded_https_transport_is_still_reported_as_live(make):
    cfg = OpenRouterConfig(api_key="k", model=MODEL)
    assert classify_execution_path(cfg, make(stdlib_https_transport), stdlib_https_transport) \
        == "live_openrouter"
    assert classify_execution_path(cfg, make(Provider(), name="c"), stdlib_https_transport) \
        == "unknown"


def test_live_start_needs_a_key_and_one_clear_mode(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    for argv, text in ((["--serve", "--live"], "needs OPENROUTER_API_KEY"),
                       (["--serve", "--live", "--live-fixture"], "not both"),
                       (["--serve", "--live-budget", str(tmp_path)], "needs --live")):
        with pytest.raises(SystemExit):
            workbench.main(argv)
        assert text in capsys.readouterr().err
