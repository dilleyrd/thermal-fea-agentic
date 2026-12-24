"""Shared offline helpers for the 2C.2A checks (no network, no real key, disposable data).

The pump closure model is copied from the tracked example into a temporary folder before
it is loaded. Provider replies come from :class:`RecordingTransport`, which keeps every
outbound request body. Placeholders such as ``$contact:LABEL`` in the reduced regression
vectors are resolved from candidates the model actually received, never sent literally.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from workbench_fakes import FAKE_KEY, MODEL, RecordingTransport, tool_call

from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.workbench import export_model_file_snapshot
from thermalfea.study.workbench_live import LiveWorkbenchController, SnapshotCache

REPO = Path(__file__).resolve().parents[2]
PUMP = REPO / "examples" / "pump_closure" / "out" / "closure_steady.tfea"
CASES = json.loads((Path(__file__).parent / "golden" / "regression_cases_2c2a.json")
                   .read_text(encoding="utf-8"))


def pump_snapshot(tmp: Path) -> dict[str, Any]:
    dst = tmp / "pump" / "closure_steady.tfea"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PUMP, dst)
    return export_model_file_snapshot(dst)


def import_controller(
    tmp: Path, snap: dict[str, Any], transport: Any, *, calls: int = 8, tools: int = 30,
    guard: int = 3, approve: bool = True, **settings: Any,
) -> tuple[LiveWorkbenchController, str, str | None]:
    cache = SnapshotCache()
    handle = cache.put(snap)
    ctrl = LiveWorkbenchController(OpenRouterConfig(api_key=FAKE_KEY, model=MODEL), cache,
                                   transport=transport,
                                   profile_store_path=tmp / "profiles.json")
    st, res = ctrl.apply_profile(ad_hoc_name="inspection", ad_hoc_settings=dict(
        ctrl.active_profile_snapshot()["settings"], max_provider_calls_per_ask=calls,
        max_tool_calls_per_ask=tools, repeated_failure_guard=guard, **settings))
    assert st == 200, res
    conv = None
    if approve:
        conv = share_approve(ctrl, handle)["conversation_id"]
    return ctrl, handle, conv


def share_approve(ctrl: LiveWorkbenchController, handle: str,
                  conversation_id: str | None = None, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"snapshot_handle": handle, **extra}
    if conversation_id:
        body["conversation_id"] = conversation_id
    st, prev = ctrl.share_preview(body)
    assert st == 200, prev
    st, res = ctrl.share_approve({"review_id": prev["review_id"],
                                  "model": prev["destination"]["model"],
                                  "projection_digest": prev["scope"]["projection_digest"]})
    assert st == 200, res
    return res


def answer(text: str = "Done.") -> tuple[dict[str, Any], str]:
    return {"content": f"{text}\n[[thermalfea-intent: answer]]"}, "stop"


#: 3C: assistant tools that return no study data (always offered)
STUDY_TOOLS = {"propose_plate", "propose_changes", "describe_operations", "look_up",
               "convert_units", "calculate_film", "request_access", "suggest_plan",
               "show_in_workbench",
               "prepare_export"}


def tools(*calls: dict[str, Any]) -> tuple[dict[str, Any], str]:
    return {"content": "", "tool_calls": list(calls)}, "tool_calls"


def received_tool_results(req: dict[str, Any]) -> list[dict[str, Any]]:
    return [json.loads(m["content"]) for m in req["messages"] if m.get("role") == "tool"]


def resolve_placeholder(req: dict[str, Any], value: Any) -> Any:
    """Turn ``$contact:LABEL`` into the full ID from candidates the model received."""
    if not (isinstance(value, str) and value.startswith("$")):
        return value
    kind, label = value[1:].split(":", 1)
    for body in received_tool_results(req):
        for c in body.get("candidates", []) + body.get("objects", []):
            if c.get("label") == label and c.get("kind") == kind:
                return c["id"]
    raise AssertionError(f"{value} was not in anything the model received")


def batch_from_vector(prefix: str, attempts: list[dict[str, Any]]) -> Any:
    """A transport reply that issues one recorded batch, resolving placeholders."""
    def reply(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
        calls = []
        for i, a in enumerate(attempts):
            args = {k: resolve_placeholder(req, v) for k, v in a["arguments"].items()}
            calls.append(tool_call(f"{prefix}{i}", a["tool"], args))
        return tools(*calls)
    return reply


def case(name: str) -> dict[str, Any]:
    return next(c for c in CASES["cases"] if c["case"] == name)


def attempts_of(resp: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for inv in resp["trace"]["invocations"] for a in inv["tool_attempts"]]


__all__ = [
    "CASES", "FAKE_KEY", "MODEL", "PUMP", "REPO", "RecordingTransport", "answer",
    "attempts_of", "batch_from_vector", "case", "import_controller", "pump_snapshot",
    "received_tool_results", "resolve_placeholder", "share_approve", "tool_call", "tools",
]
