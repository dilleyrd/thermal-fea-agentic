"""Replaceable reasoning providers (A03, A23).

A provider turns ``(system, messages, tools)`` into one assistant turn. Messages use the
Anthropic content-block layout (``{"role", "content": [blocks]}``), which the offline adapter
also reads, so engineering code never depends on a particular provider.

* :class:`ScriptedProvider` · deterministic offline adapter for tests and demonstrations; no
  network, no credentials.
* :class:`AnthropicProvider` · Claude through the official ``anthropic`` SDK (optional
  ``[agent]`` extra). The key comes from ``ANTHROPIC_API_KEY`` or the SDK's own credential
  resolution; it is never logged, stored in a study or included in an export.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_MODEL = "claude-opus-5-5"


class ProviderError(Exception):
    """The provider could not produce a turn (missing credentials, network, refusal, ...)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class ProviderTurn:
    """One assistant turn: text, tool calls, the raw content to replay, usage."""

    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    content: list[Any]
    model: str
    usage: dict[str, Any] = field(default_factory=dict)
    elapsed_s: float = 0.0


class ReasoningProvider(Protocol):
    name: str
    model: str
    remote: bool

    def available(self) -> tuple[bool, str]:
        """``(True, "")`` when usable; otherwise ``(False, reason)``."""

    def turn(self, system: str, messages: list[dict[str, Any]],
             tools: list[dict[str, Any]]) -> ProviderTurn: ...


class ScriptedProvider:
    """Deterministic adapter: each turn comes from ``script(messages) -> dict``.

    The script returns ``{"text": str, "tool_calls": [{"name", "input"}]}``. A list of such
    dicts is consumed in order. Used to test the orchestrator and as the offline adapter
    behind the replacement contract.
    """

    name = "offline"
    remote = False

    def __init__(self, script: list[dict[str, Any]] | Callable[[list[dict[str, Any]]],
                                                                  dict[str, Any]],
                 model: str = "scripted-1") -> None:
        self.model = model
        self._script = script
        self._i = 0

    def available(self) -> tuple[bool, str]:
        return True, ""

    def turn(self, system: str, messages: list[dict[str, Any]],
             tools: list[dict[str, Any]]) -> ProviderTurn:
        if callable(self._script):
            step = self._script(messages)
        else:
            if self._i >= len(self._script):
                step = {"text": "Script finished."}
            else:
                step = self._script[self._i]
            self._i += 1
        if step.get("raise"):
            raise ProviderError(step["raise"], step.get("text", "scripted provider failure"))
        calls = [ToolCall(f"call_{self._i}_{k}", c["name"], dict(c.get("input", {})))
                 for k, c in enumerate(step.get("tool_calls", []))]
        content: list[Any] = []
        if step.get("text"):
            content.append({"type": "text", "text": step["text"]})
        content += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.input}
                    for c in calls]
        return ProviderTurn(step.get("text", ""), calls, "tool_use" if calls else "end_turn",
                            content, self.model, {"input_tokens": 0, "output_tokens": 0})


class AnthropicProvider:
    """Claude via the Messages API with client-side tools and a manual loop.

    Effort defaults to ``medium`` (explicit, as Opus 5.5's default). Server-side ``fallbacks``
    (``"default"``) are on so that a classifier decline is re-run on the recommended fallback
    model; a final ``refusal`` is surfaced as a :class:`ProviderError`.
    """

    name = "anthropic"
    remote = True

    def __init__(self, model: str = DEFAULT_MODEL, *, effort: str = "medium",
                 max_tokens: int = 16000, timeout_s: float = 120.0,
                 fallbacks: bool = True) -> None:
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.fallbacks = fallbacks
        self._client: Any = None

    def available(self) -> tuple[bool, str]:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, ("the optional agent package is not installed "
                           "(pip install thermalfea[agent])")
        if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                or os.environ.get("ANTHROPIC_PROFILE")):
            return False, ("no Anthropic credential found (set ANTHROPIC_API_KEY or run "
                           "'ant auth login')")
        return True, ""

    def _get_client(self) -> Any:
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(timeout=self.timeout_s, max_retries=2)
        return self._client

    def turn(self, system: str, messages: list[dict[str, Any]],
             tools: list[dict[str, Any]]) -> ProviderTurn:
        ok, why = self.available()
        if not ok:
            raise ProviderError("provider_unavailable", why)
        import anthropic

        client = self._get_client()
        kwargs: dict[str, Any] = dict(
            model=self.model, max_tokens=self.max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            tools=tools, messages=messages,
            output_config={"effort": self.effort},
        )
        t0 = time.perf_counter()
        try:
            if self.fallbacks:
                try:
                    response = client.beta.messages.create(
                        betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
                except anthropic.BadRequestError as exc:
                    if "fallback" not in str(exc).lower():
                        raise
                    self.fallbacks = False
                    response = client.messages.create(**kwargs)
            else:
                response = client.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise ProviderError("provider_auth", "the Anthropic credential was rejected") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("provider_rate_limited",
                                "the provider is rate limited; try again later") from exc
        except anthropic.APITimeoutError as exc:
            raise ProviderError("provider_timeout", "the provider did not answer in time") \
                from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("provider_unreachable",
                                "the provider cannot be reached (network)") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError("provider_error",
                                f"provider error {exc.status_code}") from exc
        elapsed = time.perf_counter() - t0
        if response.stop_reason == "refusal":
            raise ProviderError("provider_refusal",
                                "the provider declined this request; the study is unchanged")
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in response.content
                 if getattr(b, "type", "") == "tool_use"]
        u = response.usage
        usage = {k: getattr(u, k, None) for k in (
            "input_tokens", "output_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens")}
        return ProviderTurn(text, calls, str(response.stop_reason), list(response.content),
                            str(response.model), usage, elapsed)


#: Published Anthropic prices (USD per million tokens) used only for the cost guard; read from
#: the claude-api reference (cached 2026-11-03). Cache reads are $0.20/M on Opus 5.5.
PRICES = {"claude-opus-5-5": (4.0, 20.0, 0.20), "claude-sonnet-5-5": (2.0, 10.0, 0.10),
          "claude-haiku-5-5": (0.10, 0.50, 0.01)}


def estimated_cost_usd(model: str, usage: dict[str, Any]) -> float | None:
    """Cost estimate of one call from its reported usage (None for unknown models)."""
    price = PRICES.get(model) or next((v for k, v in PRICES.items() if model.startswith(k)),
                                      None)
    if price is None:
        return None
    inp, out, cached = price
    cache_write = usage.get("cache_creation_input_tokens") or 0
    return ((usage.get("input_tokens") or 0) * inp + cache_write * inp * 1.25
            + (usage.get("output_tokens") or 0) * out
            + (usage.get("cache_read_input_tokens") or 0) * cached) / 1e6


def make_provider(name: str | None, model: str | None = None) -> ReasoningProvider | None:
    if name in (None, "", "none"):
        return None
    if name == "anthropic":
        return AnthropicProvider(model or DEFAULT_MODEL)
    raise ProviderError("provider_unknown", f"unknown provider {name!r}")
