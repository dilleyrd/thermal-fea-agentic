"""Offline fakes shared by the 2C.0.3 Workbench tests (no network, no real keys).

``RecordingTransport`` replays scripted provider replies and records every outbound request
body so tests can compare what was actually sent with the reviewed plan. A reply may be a
``(message, finish_reason)`` tuple, a callable taking the request body, or an exception.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.workbench import export_sample_snapshot
from thermalfea.study.workbench_live import LiveWorkbenchController, SnapshotCache

FAKE_KEY = "sk-or-v1-disposable-2c03-offline-secret-0001"
MODEL = "vendor-a/wall-eval-a"
MODEL_B = "vendor-b/wall-eval-b"


def provider_body(
    message: dict[str, Any],
    finish: str = "stop",
    *,
    model: str = MODEL,
    usage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an OpenRouter-shaped chat completion body."""
    return {
        "model": model,
        "choices": [{"finish_reason": finish, "message": {"role": "assistant", **message}}],
        "usage": usage
        if usage is not None
        else {"prompt_tokens": 100, "completion_tokens": 20, "cost": 0.0001},
    }


def tool_call(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


Reply = tuple[dict[str, Any], str] | Callable[[dict[str, Any]], Any] | BaseException


class RecordingTransport:
    """Spy transport. Replies echo the requested model unless a reply overrides it."""

    def __init__(self, script: list[Reply] | None = None, default: Reply | None = None) -> None:
        self.script: list[Reply] = list(script or [])
        self.default = default
        self.bodies: list[dict[str, Any]] = []
        self.lock = threading.Lock()

    def __call__(self, method, url, headers, body, timeout_s):  # noqa: ANN001
        req = json.loads((body or b"{}").decode("utf-8"))
        with self.lock:
            self.bodies.append(req)
            reply = self.script.pop(0) if self.script else self.default
        if reply is None:
            raise AssertionError("RecordingTransport ran out of scripted replies")
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            reply = reply(req)
            if isinstance(reply, tuple) and len(reply) == 3:
                return reply
        message, finish = reply
        out = provider_body(message, finish, model=str(req.get("model") or MODEL))
        return 200, {"content-type": "application/json"}, json.dumps(out).encode("utf-8")

    def user_messages(self, index: int) -> list[str]:
        return [m["content"] for m in self.bodies[index]["messages"] if m["role"] == "user"]


def make_controller(
    tmp_path: Path,
    transport: Any,
    *,
    model: str = MODEL,
    sample: str = "wall",
    cache: SnapshotCache | None = None,
) -> tuple[LiveWorkbenchController, SnapshotCache, str]:
    """Controller with an isolated profile store and a cached sample snapshot handle."""
    cache = cache or SnapshotCache()
    handle = cache.put(export_sample_snapshot(sample))
    ctrl = LiveWorkbenchController(
        OpenRouterConfig(api_key=FAKE_KEY, model=model),
        cache,
        transport=transport,
        profile_store_path=tmp_path / "profiles.json",
    )
    return ctrl, cache, handle
