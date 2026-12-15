"""E01/A03: losing the provider mid-session keeps the study and model; work continues."""

from __future__ import annotations

from spec02_helpers import SLAB

from thermalfea.agent.orchestrator import Orchestrator
from thermalfea.agent.providers import ScriptedProvider


def test_provider_lost_mid_session_then_recovered(study):
    create = {"name": "create_model_from_dimensions", "input": {
        "operation_id": "c", "name": "Slab", "analysis": "planar", "length_unit": "mm",
        "depth": {"value": 100, "unit": "mm"},
        "parts": [{"name": "Slab", "x": 0, "y": 0, "width": 10, "height": 100,
                   "material": SLAB}]}}
    dying = ScriptedProvider([{"text": "building", "tool_calls": [create]},
                              {"raise": "provider_unreachable", "text": "network lost"}])
    orch = Orchestrator(study.context, dying)
    out = orch.send("build a 10 mm slab")
    assert out["status"] == "provider_error" and out["code"] == "provider_unreachable"
    model, rev = study.session.snapshot()
    assert [p.name for p in model.parts] == ["Slab"] and rev == 1  # committed work kept
    calls = study.record.data["provider"]["calls"]
    assert calls[-1]["error"] == "provider_unreachable"
    # a replacement provider continues on the same study and conversation
    orch.provider = ScriptedProvider([{"text": "continuing", "tool_calls": [
        {"name": "inspect_model", "input": {}}]}, {"text": "The slab is 10 mm thick."}])
    again = orch.send("continue")
    assert again["status"] == "done" and "10 mm" in again["text"]
    assert study.session.revision() == 1
