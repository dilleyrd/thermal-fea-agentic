"""Enforced spending ceiling for one live evaluation (3E).

On the Workbench a local USD amount is advice (AD-01): OpenRouter is the owner's billing
reference. An evaluation with a fixed allowance needs more. :class:`SpendGuard` wraps the one
HTTPS transport, so every provider call of the server passes it: manual questions, tool
continuations and Investigation runs. It is used only when the server is started with
``--live-budget``.

The ledger folder holds ``ledger.jsonl``, an append-only file whose first line is the policy
(model, route, ceiling, prices). There is no operation that changes the policy or removes a
line, so a restart or another study continues the same allowance.

Before a call, the guard writes and flushes a reservation of the most the call could cost:

* input: one token for every byte of the serialized body (messages, history, tool schemas and
  results), plus an allowance for text that a provider adds. A token never covers less than one
  byte, and JSON uses more bytes than the chat format uses tokens;
* output: the completion limit of the *route*, not the smaller ``max_tokens`` of the request.
  This stays a bound if a provider bills reasoning beyond the requested limit;
* the highest listed price of the pinned route, cache writes and long-context steps included.

The call is made only when settled charges, unresolved reservations and this bound together
stay within the ceiling. A reply that states its cost settles the reservation. Every other
outcome (timeout, dropped or unreadable reply, HTTP error, missing cost, a crash) leaves it
reserved in full.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import threading
import uuid
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .openrouter_adapter import (
    OPENROUTER_API_BASE,
    HttpTransport,
    OpenRouterError,
    classify_model_identity,
    stdlib_https_transport,
    validate_concrete_model_id,
)
from .record import WriterLock

__all__ = ["SpendGuard", "SpendLedger", "make_policy", "SpendError"]

POLICY_SCHEMA = "thermalfea-spend-policy/1"
LEDGER_NAME = "ledger.jsonl"
#: Input tokens allowed for text a provider may add around the messages and tool schemas.
PROVIDER_INPUT_ALLOWANCE = 4096
_PRICE_KEYS = ("prompt", "completion", "input_cache_read", "input_cache_write")


class SpendError(ValueError):
    """The policy or ledger cannot be used; no paid call may be made with it."""


def _money(value: Any, what: str) -> Decimal:
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise SpendError(f"{what} is not a number") from exc
    if not out.is_finite() or out < 0:
        raise SpendError(f"{what} must be a finite amount of zero or more")
    return out


def make_policy(endpoints: dict[str, Any], *, model: str, route: str,
                limit_usd: str) -> dict[str, Any]:
    """Policy for one model on one pinned route, from OpenRouter's endpoint listing.

    ``endpoints`` is the reply of ``GET /api/v1/models/{model}/endpoints``. Prices are USD per
    token. An endpoint without a prompt or completion price is refused.
    """
    problem = validate_concrete_model_id(model)
    if problem:
        raise SpendError(problem)
    limit = _money(limit_usd, "The ceiling")
    if limit <= 0:
        raise SpendError("The ceiling must be positive")
    data = endpoints.get("data") or {}
    if data.get("id") != model:
        raise SpendError(f"The endpoint listing is for {data.get('id')!r}, not {model!r}")
    rows = [e for e in data.get("endpoints") or []
            if e.get("tag") == route and e.get("service_tier") in (None, "default")]
    if not rows:
        raise SpendError(f"{model} has no standard endpoint on route {route!r}")
    price_in = price_out = base_in = base_out = Decimal(0)
    for e in rows:
        if e.get("model_id") != model or "tools" not in (e.get("supported_parameters") or []):
            raise SpendError("The route does not offer this model with tools")
        pricing = e.get("pricing") or {}
        base_in = max(base_in, _money(pricing.get("prompt"), "The prompt price"))
        base_out = max(base_out, _money(pricing.get("completion"), "The completion price"))
        if _money(pricing.get("request", 0), "The request price") > 0:
            raise SpendError("The route has a price per request, which this policy cannot bound")
        for step in [pricing, *(pricing.get("overrides") or [])]:
            for key in _PRICE_KEYS:
                if key in step:
                    amount = _money(step[key], key)
                    if key == "completion":
                        price_out = max(price_out, amount)
                    else:
                        price_in = max(price_in, amount)
    if base_in <= 0 or base_out <= 0:
        raise SpendError("The route is unpriced")
    limits = [e.get("max_completion_tokens") for e in rows]
    if not all(isinstance(n, int) and n > 0 for n in limits):
        raise SpendError("The route does not state its completion limit")
    million = Decimal(1_000_000)
    return {
        "schema": POLICY_SCHEMA, "model": model, "limit_usd": str(limit),
        "price_per_token_usd": {"input": str(price_in), "output": str(price_out)},
        "max_completion_tokens": max(limits),
        "context_length": min(int(e["context_length"]) for e in rows),
        "request_options": {
            "provider": {"order": [route], "only": [route], "allow_fallbacks": False,
                         "max_price": {"prompt": float(base_in * million),
                                       "completion": float(base_out * million)}},
            "service_tier": "default"},
        "basis": "highest listed input, cache and output price of the pinned route, "
                 "long-context steps included",
    }


class SpendLedger:
    """Append-only record of one evaluation's reservations and charges (USD)."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.path = self.root / LEDGER_NAME
        if not self.path.is_file():
            raise SpendError(f"There is no {LEDGER_NAME} in the budget folder")
        lock = WriterLock.try_acquire(self.root, "live budget")
        if lock is None:
            raise SpendError("Another program is using this budget. Stop it first.")
        self._writer = lock
        self._lock = threading.RLock()
        try:
            self._load()
        except BaseException:
            lock.release()
            raise

    @classmethod
    def create(cls, root: str | Path, policy: dict[str, Any]) -> SpendLedger:
        """Start a ledger. An existing one is never replaced."""
        folder = Path(root)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with open(folder / LEDGER_NAME, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps({"kind": "policy", "time": _now(), **policy}) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        except FileExistsError as exc:
            raise SpendError("This budget folder already has a ledger. Its ceiling and "
                             "charges stay in force.") from exc
        return cls(folder)

    def close(self) -> None:
        self._writer.release()

    def _load(self) -> None:
        text = self.path.read_text(encoding="utf-8")
        try:
            rows = [json.loads(line) for line in text.splitlines()]
        except ValueError as exc:
            raise SpendError("The ledger has an unreadable line, so the amount spent is "
                             "unknown") from exc
        if not rows or not text.endswith("\n") or rows[0].get("schema") != POLICY_SCHEMA:
            raise SpendError("The ledger does not start with a policy or its end is missing")
        self.policy = {k: v for k, v in rows[0].items() if k not in ("kind", "time")}
        self.limit = _money(self.policy["limit_usd"], "The ceiling")
        self.price_in = _money(self.policy["price_per_token_usd"]["input"], "The input price")
        self.price_out = _money(self.policy["price_per_token_usd"]["output"], "The output price")
        self._bounds: dict[str, Decimal] = {}
        self._settled: dict[str, Decimal] = {}
        self.stopped: str | None = None
        self.refusals = 0
        for row in rows[1:]:
            self._take(row)

    def _take(self, row: dict[str, Any]) -> None:
        kind, cid = row.get("kind"), row.get("call_id")
        if kind == "reserve":
            if cid in self._bounds:
                raise SpendError("The ledger reserves one call twice")
            self._bounds[cid] = _money(row["bound_usd"], "A reservation")
        elif kind == "settle":
            if cid not in self._bounds or cid in self._settled:
                raise SpendError("The ledger settles a call that it did not reserve once")
            self._settled[cid] = _money(row["cost_usd"], "A charge")
        elif kind == "stop":
            self.stopped = str(row["reason"])
        elif kind == "refuse":
            self.refusals += 1
        elif kind != "hold":
            raise SpendError(f"The ledger has an unknown record {kind!r}")

    def append(self, kind: str, **fields: Any) -> None:
        """Write one record durably, then count it."""
        row = {"kind": kind, "time": _now(), **fields}
        with self._lock:
            with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(row) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._take(row)

    @property
    def settled(self) -> Decimal:
        return sum(self._settled.values(), Decimal(0))

    @property
    def reserved(self) -> Decimal:
        return sum((b for c, b in self._bounds.items() if c not in self._settled), Decimal(0))

    @property
    def remaining(self) -> Decimal:
        return self.limit - self.settled - self.reserved

    def summary(self) -> dict[str, Any]:
        """Amounts for the page and the evidence (no path, key or request content)."""
        with self._lock:
            return {
                "enforced": True, "model": self.policy["model"],
                "route": self.policy["request_options"]["provider"]["only"][0],
                "limit_usd": str(self.limit), "settled_usd": str(self.settled),
                "reserved_usd": str(self.reserved), "remaining_usd": str(self.remaining),
                "calls": len(self._bounds), "settled_calls": len(self._settled),
                "unresolved_calls": len(self._bounds) - len(self._settled),
                "refused_calls": self.refusals, "stopped": self.stopped,
            }


class SpendGuard:
    """Transport that admits a provider call only within the ledger's ceiling."""

    def __init__(self, ledger: SpendLedger,
                 transport: HttpTransport = stdlib_https_transport) -> None:
        self.ledger = ledger
        #: The transport that carries admitted calls (used to classify the execution path).
        self.guarded_transport = transport
        self._serial = threading.Lock()

    @property
    def request_options(self) -> dict[str, Any]:
        """Routing fields that every request must carry."""
        return json.loads(json.dumps(self.ledger.policy["request_options"]))

    def bound(self, n_bytes: int) -> Decimal:
        """Most a call with a body of ``n_bytes`` can cost, in USD."""
        led = self.ledger
        tokens_in = n_bytes + PROVIDER_INPUT_ALLOWANCE
        return led.price_in * tokens_in + led.price_out * int(led.policy["max_completion_tokens"])

    def _refuse(self, code: str, text: str, **facts: Any) -> OpenRouterError:
        self.ledger.append("refuse", code=code, remaining_usd=str(self.ledger.remaining), **facts)
        return OpenRouterError(code, text)

    def __call__(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                 timeout_s: float) -> tuple[int, dict[str, str], bytes]:
        with self._serial:  # one call at a time: a reservation is resolved before the next
            return self._dispatch(method, url, headers, body, timeout_s)

    def _dispatch(self, method: str, url: str, headers: dict[str, str], body: bytes | None,
                  timeout_s: float) -> tuple[int, dict[str, str], bytes]:
        led, policy = self.ledger, self.ledger.policy
        if led.stopped:
            raise self._refuse("spend_stopped", f"Paid calls are stopped: {led.stopped}")
        try:
            obj = json.loads(body or b"")
        except ValueError:
            obj = None
        if method != "POST" or url != f"{OPENROUTER_API_BASE}/chat/completions" or \
                not isinstance(obj, dict):
            raise self._refuse("spend_request_not_allowed",
                               "The live budget covers chat completions only.")
        if obj.get("model") != policy["model"] or "models" in obj:
            raise self._refuse(
                "spend_model_not_allowed",
                f"This budget is for {policy['model']} only. Nothing was sent.",
                requested_model=str(obj.get("model"))[:140])
        options = policy["request_options"]
        if any(obj.get(k) != v for k, v in options.items()) or "plugins" in obj or \
                obj.get("stream"):
            raise self._refuse("spend_route_not_allowed",
                               "The request does not carry the pinned route. Nothing was sent.")
        cap = obj.get("max_tokens")
        if not isinstance(cap, int) or not 0 < cap <= int(policy["max_completion_tokens"]):
            raise self._refuse("spend_output_not_bounded",
                               "The request has no usable output limit. Nothing was sent.")
        bound = self.bound(len(body or b""))
        if led.settled + led.reserved + bound > led.limit:
            raise self._refuse(
                "spend_limit_reached",
                f"This call could cost up to ${bound:.4f}, and ${led.remaining:.4f} of the "
                f"${led.limit:.2f} evaluation budget is free. Nothing was sent.",
                bound_usd=str(bound))
        cid = uuid.uuid4().hex[:16]
        led.append("reserve", call_id=cid, bound_usd=str(bound), body_bytes=len(body or b""),
                   max_tokens=cap, remaining_usd=str(led.remaining - bound))
        try:
            status, resp_headers, raw = self.guarded_transport(
                method, url, headers, body, timeout_s)
        except BaseException as exc:
            led.append("hold", call_id=cid, reason=getattr(exc, "code", type(exc).__name__))
            raise
        self._reconcile(cid, bound, status, raw)
        return status, resp_headers, raw

    def _reconcile(self, cid: str, bound: Decimal, status: int, raw: bytes) -> None:
        led = self.ledger
        try:
            reply = json.loads(raw)
        except ValueError:
            reply = None
        usage = reply.get("usage") if isinstance(reply, dict) else None
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if status != 200 or isinstance(cost, bool) or not isinstance(cost, int | float):
            led.append("hold", call_id=cid, reason=f"HTTP {status} without a stated cost")
            if status == 200:
                led.append("stop", reason="a reply did not state its cost")
            return
        details = usage.get("cost_details") or {}
        upstream = details.get("upstream_inference_cost") if usage.get("is_byok") else None
        charge = _money(cost, "The charge") + _money(upstream or 0, "The upstream charge")
        reported = reply.get("model")
        led.append(
            "settle", call_id=cid, cost_usd=str(charge), bound_usd=str(bound),
            model=str(reported)[:140] if reported else None,
            provider=str(reply.get("provider"))[:80] if reply.get("provider") else None,
            service_tier=reply.get("service_tier"), byok=bool(usage.get("is_byok")),
            response_id=str(reply.get("id"))[:96] if reply.get("id") else None,
            tokens={"prompt": usage.get("prompt_tokens"),
                    "completion": usage.get("completion_tokens"),
                    "reasoning": (usage.get("completion_tokens_details") or {}).get(
                        "reasoning_tokens"),
                    "cached": (usage.get("prompt_tokens_details") or {}).get("cached_tokens")})
        identity = classify_model_identity(led.policy["model"], reported)
        if identity not in ("exact_match", "accepted_canonical_variant"):
            led.append("stop", reason=f"the reply came from {str(reported)[:140]!r}")
        elif charge > bound:
            led.append("stop", reason="a charge was above its reserved bound")


def _now() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat(timespec="milliseconds")


def main(argv: list[str] | None = None) -> int:
    """Create a budget folder from a saved endpoint listing, or show one. No network."""
    p = argparse.ArgumentParser(prog="python -m thermalfea.study.workbench_spend",
                                description="Enforced budget of one live evaluation.")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create", help="Start a budget. An existing one is never replaced.")
    c.add_argument("folder")
    c.add_argument("--endpoints", required=True, help="Saved OpenRouter endpoint listing (JSON).")
    c.add_argument("--model", required=True)
    c.add_argument("--route", required=True, help="Endpoint tag to pin, for example openai.")
    c.add_argument("--limit-usd", required=True)
    s = sub.add_parser("show", help="Show the amounts of a budget.")
    s.add_argument("folder")
    args = p.parse_args(argv)
    try:
        if args.cmd == "create":
            listing = json.loads(Path(args.endpoints).read_text(encoding="utf-8"))
            ledger = SpendLedger.create(args.folder, make_policy(
                listing, model=args.model, route=args.route, limit_usd=args.limit_usd))
        else:
            ledger = SpendLedger(args.folder)
    except (SpendError, OSError, ValueError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    sys.stdout.write(json.dumps(ledger.summary(), indent=2) + "\n")
    ledger.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
