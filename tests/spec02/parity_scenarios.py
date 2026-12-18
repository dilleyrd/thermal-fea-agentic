"""Characterization scenarios for the wall ask path (2C.1 refactor parity, Check 1).

Each scenario drives the real :class:`LiveWorkbenchController` with a recording fake
transport and returns everything observable: every outbound request body (messages,
tools, parameters), every HTTP-style response, the server event stream, usage ledgers,
history projections and the JSON/Markdown export. Volatile values (timestamps, elapsed
times, random conversation/export IDs, per-process part UIDs and geometry build IDs) are
normalized so the result is deterministic. The golden file was produced from the code
before the refactor; the parity test compares the refactored code with it.

Regenerate only deliberately: ``THERMALFEA_REGEN_PARITY=1`` with the pre-change code.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from workbench_fakes import FAKE_KEY, MODEL, RecordingTransport, provider_body, tool_call

from thermalfea.study.openrouter_adapter import OpenRouterConfig
from thermalfea.study.workbench import export_sample_snapshot
from thermalfea.study.workbench_export import validate_investigation_export
from thermalfea.study.workbench_live import LiveWorkbenchController, SnapshotCache

SNAPS = {k: export_sample_snapshot(k) for k in ("wall", "wall_asymmetric")}

_VOLATILE_KEYS = {
    "ts_utc", "started_at_utc", "finished_at_utc", "consent_at_utc", "consent_timestamp_utc",
    "elapsed_ms", "question_elapsed_ms", "provider_time_ms", "tool_time_ms", "wall_ms",
    "exported_at", "exported_at_utc", "created_at_utc", "updated_at_utc", "git_sha",
    "git_dirty", "python_version", "platform", "packages", "elapsed_s", "applied_at_utc",
    "export_id", "versions", "environment", "generated_at_utc",
}
_PATTERNS = [
    (re.compile(r"\b[0-9a-f]{40}\b"), "<git-sha>"),
    (re.compile(r"conv-[A-Za-z0-9_-]{16}"), "conv-*"),
    (re.compile(r"exp-[0-9a-f]{8}"), "exp-*"),
    (re.compile(r"study-[0-9a-f]{8}"), "study-*"),
    (re.compile(r"adhoc-[0-9a-f]{8}"), "adhoc-*"),
    (re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?"), "<ts>"),
    (re.compile(r"\b\d+(\.\d+)? ms\b"), "<n> ms"),
    (re.compile(r"\b\d+(\.\d+)? s\b"), "<n> s"),
    (re.compile(r"\b\d+(\.\d+)?\s?ms\)"), "<n>ms)"),
]
_HEX32 = re.compile(r"\b[0-9a-f]{32}\b")


class _Norm:
    def __init__(self) -> None:
        self.uids: dict[str, str] = {}

    def s(self, text: str) -> str:
        for pat, rep in _PATTERNS:
            text = pat.sub(rep, text)
        return _HEX32.sub(lambda m: self.uids.setdefault(m.group(0), f"<uid{len(self.uids)}>"),
                          text)

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: self(v) for k, v in obj.items() if k not in _VOLATILE_KEYS}
        if isinstance(obj, list):
            return [self(v) for v in obj]
        if isinstance(obj, str):
            return self.s(obj)
        if isinstance(obj, float):
            return round(obj, 9)
        return obj


def _ctrl(tmp: Path, transport: Any, sample: str = "wall") -> tuple[Any, str, str]:
    cache = SnapshotCache()
    handle = cache.put(SNAPS[sample])
    ctrl = LiveWorkbenchController(OpenRouterConfig(api_key=FAKE_KEY, model=MODEL), cache,
                                   transport=transport,
                                   profile_store_path=tmp / "profiles.json")
    st, auth = ctrl.authorize(handle)
    assert st == 200, auth
    return ctrl, handle, auth["conversation_id"]


def _ask(ctrl: Any, handle: str, conv: str, rid: str, q: str, **kw: Any) -> dict[str, Any]:
    st, res = ctrl.ask(conversation_id=conv, snapshot_handle=handle, request_id=rid,
                       question=q, **kw)
    return {"http": st, "response": res}


def _apply(ctrl: Any, conv: str, **settings: Any) -> None:
    base = dict(ctrl.active_profile_snapshot()["settings"])
    base.update(settings)
    st, res = ctrl.apply_profile(ad_hoc_settings=base, ad_hoc_name="parity",
                                 conversation_id=conv)
    assert st == 200, res


def _finish(ctrl: Any, conv: str, t: RecordingTransport, steps: list[dict[str, Any]],
            *, export: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"steps": steps, "wire": t.bodies}
    st, ev = ctrl.get_events(conversation_id=conv)
    out["events_snapshot"] = {"http": st, **ev} if st == 200 else {"http": st}
    out["usage"] = ctrl.usage_summary()
    if export:
        st, doc = ctrl.export_investigation(conversation_id=conv, fmt="both")
        assert st == 200, doc
        errs = validate_investigation_export(doc["export"])
        out["export_valid"] = errs
        out["export"] = doc["export"]
        out["markdown"] = doc["markdown"]
    return out


def _ans(text: str = "Done.", intent: str = "answer") -> tuple[dict[str, Any], str]:
    return ({"content": f"{text}\n[[thermalfea-intent: {intent}]]"}, "stop")


def _tools(*calls: dict[str, Any]) -> tuple[dict[str, Any], str]:
    return ({"content": "", "tool_calls": list(calls)}, "tool_calls")


# ---------------------------------------------------------------------------- scenarios


def s_reference_wall(tmp: Path) -> dict[str, Any]:
    t = RecordingTransport([
        _tools(tool_call("c1", "compare_joint", {}),
               tool_call("c2", "compare_joint", {"h_W_m2K": 2000})),
        _ans("Baseline 333.33 W; at h = 2,000 the heat rate is 400 W."),
        _tools(tool_call("c3", "inspect_wall", {})),
        _ans("Both slabs are 10 mm."),
        _ans("Which goal: less heat loss or better contact?", "clarification"),
    ])
    ctrl, h, conv = _ctrl(tmp, t)
    steps = [
        _ask(ctrl, h, conv, "q1", "  What is the heat rate, and at h = 2000?  \n"),
        _ask(ctrl, h, conv, "q2", "Describe the wall.",
             attached_object_ids=[o["id"] for o in SNAPS["wall"]["objects"]
                                  if o["name"] in ("Joint", "HotSlab")][::-1]),
        _ask(ctrl, h, conv, "q3", "Improve the joint."),
        _ask(ctrl, h, conv, "q1", "duplicate id replays"),
    ]
    return _finish(ctrl, conv, t, steps)


def s_asymmetric(tmp: Path) -> dict[str, Any]:
    t = RecordingTransport([
        _tools(tool_call("a1", "inspect_wall", {}), tool_call("a2", "compare_joint", {})),
        _ans("Top edge has no assigned condition."),
    ])
    ctrl, h, conv = _ctrl(tmp, t, "wall_asymmetric")
    steps = [_ask(ctrl, h, conv, "q1", "Which exterior surfaces have no condition?")]
    return _finish(ctrl, conv, t, steps)


def s_recovery(tmp: Path) -> dict[str, Any]:
    bad_json = {"id": "b3", "type": "function",
                "function": {"name": "compare_joint", "arguments": "{not json"}}
    t = RecordingTransport([
        _tools(tool_call("b1", "compare_joint", {"joint_id": "r6", "h_W_m2K": 500}),
               tool_call("b2", "solve_model", {"run": True}), bad_json),
        _tools(tool_call("b4", "compare_joint", {"h_W_m2K": 500, "basis_note": "equivalent"}),
               tool_call("b5", "inspect_wall", {"object_id": "nope"}),
               tool_call("b6", "compare_joint", {"h_W_m2K": True})),
        _ans("h = 500 gives 250 W."),
    ])
    ctrl, h, conv = _ctrl(tmp, t)
    steps = [_ask(ctrl, h, conv, "q1", "Try h = 500 for the joint.")]
    return _finish(ctrl, conv, t, steps)


def s_guards(tmp: Path) -> dict[str, Any]:
    same = tool_call("g", "compare_joint", {"joint_id": "bad"})
    t = RecordingTransport([
        _tools(same), _tools(same), _tools(same),
        _tools(*[tool_call(f"k{i}", "inspect_wall", {}) for i in range(3)]),
        _ans("after skip"),
        _tools(tool_call("m1", "inspect_wall", {})),
        _tools(tool_call("m2", "inspect_wall", {})),
    ])
    ctrl, h, conv = _ctrl(tmp, t)
    steps = [_ask(ctrl, h, conv, "q1", "Repeated failure")]
    _apply(ctrl, conv, max_tool_calls_per_ask=2)
    steps.append(_ask(ctrl, h, conv, "q2", "Tool limit"))
    _apply(ctrl, conv, max_tool_calls_per_ask=50, max_provider_calls_per_ask=2)
    steps.append(_ask(ctrl, h, conv, "q3", "Provider-call limit"))
    return _finish(ctrl, conv, t, steps)


def s_terminations(tmp: Path) -> dict[str, Any]:
    def status(code: int) -> Any:
        return lambda req: (code, {}, b'{"error":{"message":"busy"}}')

    def other_model(req: dict[str, Any]) -> Any:
        body = provider_body({"content": "hi"}, "stop", model="vendor-z/other")
        return 200, {}, json.dumps(body).encode("utf-8")

    t = RecordingTransport([
        ({"content": "partial text"}, "length"),
        ({"content": ""}, "content_filter"),
        ({"content": "boom"}, "error"),
        ({"content": "[[thermalfea-intent: answer]]"}, "stop"),
        status(429),
        status(503),
        other_model,
        _tools(tool_call("e1", "compare_joint", {})),
        ({"content": "after calc"}, "error"),
    ])
    ctrl, h, conv = _ctrl(tmp, t)
    steps = [_ask(ctrl, h, conv, f"q{i}", f"Termination {i}") for i in range(1, 9)]
    _apply(ctrl, conv, history_mode="current_only")
    t.script.append(_ans("current only"))
    steps.append(_ask(ctrl, h, conv, "q9", "History current only"))
    _apply(ctrl, conv, history_mode="recent", recent_exchanges=1)
    t.script.append(_ans("recent"))
    steps.append(_ask(ctrl, h, conv, "q10", "History recent 1"))
    steps.append({"rejects": [
        _ask(ctrl, h, conv, "", "x"),
        _ask(ctrl, h, conv, "q11", "   "),
        _ask(ctrl, h, conv, "q12", "x" * 2001),
        _ask(ctrl, "bogus", conv, "q13", "x"),
        _ask(ctrl, h, "conv-wrong", "q14", "x"),
        _ask(ctrl, h, conv, "q15", "x", attached_object_ids=["missing-id"]),
    ]})
    return _finish(ctrl, conv, t, steps)


def s_stop(tmp: Path) -> dict[str, Any]:
    gate = threading.Event()
    entered = threading.Event()

    def held(req: dict[str, Any]) -> Any:
        entered.set()
        gate.wait(5)
        body = provider_body({"content": "late"}, "stop", model=str(req["model"]))
        return 200, {}, json.dumps(body).encode("utf-8")

    t = RecordingTransport([held])
    ctrl, h, conv = _ctrl(tmp, t)
    pre = threading.Event()
    pre.set()
    steps = [_ask(ctrl, h, conv, "q1", "Stopped before dispatch", cancel_event=pre)]
    box: dict[str, Any] = {}
    th = threading.Thread(target=lambda: box.update(_ask(ctrl, h, conv, "q2", "Held call")))
    th.start()
    assert entered.wait(5)
    steps.append({"stop": ctrl.stop("q2")})
    gate.set()
    th.join(5)
    steps.append(box)
    t.script.append(_ans("after stop"))
    steps.append(_ask(ctrl, h, conv, "q3", "Continue"))
    steps.append({"stop_idle": ctrl.stop()})
    return _finish(ctrl, conv, t, steps)


def s_catalog(tmp: Path) -> dict[str, Any]:
    from thermalfea.study import workbench_live as wl
    from thermalfea.study.workbench_analytical import build_tool_catalog_snapshot

    ctrl, h, conv = _ctrl(tmp, RecordingTransport([]))
    st, prev = ctrl.preview_context(conversation_id=conv, snapshot_handle=h,
                                    question="Preview", attached_object_ids=[])
    return {
        "catalog": build_tool_catalog_snapshot(),
        "instruction_sha": wl._PROMPT_SHA256,
        "instruction_id": wl._INSTRUCTION_ID,
        "system_prompt": wl.WALL_SYSTEM_PROMPT,
        "preview": {"http": st, **prev},
    }


SCENARIOS = {
    "reference_wall": s_reference_wall,
    "asymmetric": s_asymmetric,
    "recovery": s_recovery,
    "guards": s_guards,
    "terminations": s_terminations,
    "stop": s_stop,
    "catalog": s_catalog,
}


def run_all(tmp: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, fn in SCENARIOS.items():
        d = tmp / name
        d.mkdir(parents=True, exist_ok=True)
        out[name] = _Norm()(fn(d))
    return json.loads(json.dumps(out, sort_keys=True, default=str))
