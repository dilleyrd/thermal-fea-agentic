"""Studies page with a live-style connection over a scripted provider (test only, no network).

Usage: python serve_live_mock.py FOLDER PORT LIMIT_USD

The page, consent, profiles, budget ledger and study services are the real ones. Only the
innermost transport is replaced: it answers from the offline script, states a cost and loses the
reply of a question with "simulate lost reply". A question with "simulate many tool calls" asks for
more tools than the profile allows. The key is a placeholder. The page names this
connection "Simulated test provider".
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

MODEL = "openai/gpt-6-luna"
#: Shape of OpenRouter's endpoint listing, prices as listed on 2026-12-24 [USD per token].
LISTING = {"data": {"id": MODEL, "endpoints": [{
    "tag": "openai", "model_id": MODEL, "context_length": 1_050_000,
    "max_completion_tokens": 128_000, "supported_parameters": ["tools", "max_tokens"],
    "pricing": {"prompt": "0.0000001", "completion": "0.0000005"}}]}}


def many_tools(request: dict[str, Any]) -> dict[str, Any]:
    """51 requests for a harmless lookup, then a closing sentence once results are back."""
    done = request["messages"][-1]["role"] == "tool"
    message: dict[str, Any] = {"role": "assistant", "content": "I could not finish."}
    if not done:
        message = {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"many{k}", "type": "function",
             "function": {"name": "describe_operations", "arguments": "{}"}} for k in range(51)]}
    return {"id": "gen-many", "model": MODEL, "provider": "OpenAI",
            "choices": [{"index": 0, "finish_reason": "stop" if done else "tool_calls",
                         "message": message}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110,
                      "cost": 0.000015}}


def scripted(inner: Any) -> Any:
    from thermalfea.study.openrouter_adapter import OpenRouterError
    from thermalfea.study.workbench_fixture import mark_test_double

    def transport(method: str, url: str, headers: dict[str, str], body: bytes | None,
                  timeout_s: float) -> tuple[int, dict[str, str], bytes]:
        asked = [m for m in json.loads(body or b"{}").get("messages", []) if m["role"] == "user"]
        text = str(asked[-1]["content"]) if asked else ""
        if "simulate lost reply" in text:
            raise OpenRouterError("timeout", "The provider did not reply in time (simulated).")
        if "simulate many tool calls" in text:
            return 200, {}, json.dumps(many_tools(json.loads(body or b"{}"))).encode()
        return inner(method, url, headers, body, timeout_s)

    return mark_test_double(transport)


def main() -> int:
    root, port, limit = Path(sys.argv[1]).resolve(), int(sys.argv[2]), sys.argv[3]
    root.mkdir(parents=True, exist_ok=True)
    os.environ["APPDATA"] = os.environ["XDG_CONFIG_HOME"] = str(root / "appdata")
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
    from thermalfea.study.openrouter_adapter import OpenRouterConfig
    from thermalfea.study.workbench import create_workbench_server, export_sample_snapshot
    from thermalfea.study.workbench_live import make_offline_fixture_transport
    from thermalfea.study.workbench_spend import SpendGuard, SpendLedger, make_policy

    budget = root / "budget"
    ledger = SpendLedger(budget) if (budget / "ledger.jsonl").is_file() else SpendLedger.create(
        budget, make_policy(LISTING, model=MODEL, route="openai", limit_usd=limit))
    guard = SpendGuard(ledger, scripted(make_offline_fixture_transport()))
    server = create_workbench_server(
        lambda _s: export_sample_snapshot("wall"), port=port,
        live_config=OpenRouterConfig(api_key="sk-or-v1-offline-test-key-never-sent", model=MODEL,
                                     request_options=guard.request_options),
        live_transport=guard, catalog_fetcher=None, studies_root=root / "studies")
    sys.stdout.write(f"READY http://127.0.0.1:{port}/study.html\n")
    sys.stdout.flush()
    try:
        server.serve_forever()
    finally:
        server.server_close()
        ledger.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
