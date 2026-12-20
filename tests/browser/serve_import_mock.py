"""Serve an imported model with a scripted provider double (test-only, never shipped).

Usage: python tests/browser/serve_import_mock.py <temp_dir> <model|study|pump> [delay_s]

Builds the disposable 2C.1 examples (or copies the pump-closure model) into <temp_dir>,
isolates APPDATA there, and serves the Workbench for that import with a live-style
configuration whose key is fake and whose transport never leaves the process. The double
asks for real read-only inspection tools (inspect_model, list_objects, trace_connections
for the first attached reference) and then answers from the returned tool JSON. It is a
stand-in for conversation checks, not a model. Prints ``READY <url>`` once listening.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Any


def _calls(calls: list[tuple[str, str, dict[str, Any]]]) -> dict[str, Any]:
    return {"content": "", "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(a)}}
        for cid, name, a in calls]}


Q6_NAMES = ("barrier_foot", "vertical_fit", "stud_anchor")


def _q6_reply(tool_msgs: list[dict[str, Any]]) -> dict[str, Any]:
    """2C.2A pump Q6 replay: three distinct ambiguous names in ONE call, then full IDs."""
    rounds = sum(1 for _ in tool_msgs) // 3
    if rounds == 0:
        return _calls([("q6a", "inspect_model", {}),
                       ("q6b", "list_objects", {"kind": "shared_boundary"}),
                       ("q6c", "list_objects", {"kind": "contact"})])
    if rounds == 1:
        return _calls([(f"q6n{i}", "inspect_object", {"name": n}) for i, n in enumerate(Q6_NAMES)])
    if rounds == 2:
        ids = []
        for m in tool_msgs[3:6]:
            res = json.loads(m["content"])
            ids.append(next(c["id"] for c in res.get("candidates", []) if c["kind"] == "contact"))
        return _calls([(f"q6i{i}", "inspect_object", {"object_id": x}) for i, x in enumerate(ids)])
    return {"content": (
        "  Three contacts join casing and flange-side parts: barrier_foot, vertical_fit and "
        "stud_anchor.\n\n```text\nliteral ``` fence inside\n```\n\n"
        "Series form: $$R = \\frac{1}{hA}$$  \n<b>not HTML</b>\n\n"
        "[[thermalfea-intent: answer]]\n")}


def _reply(body: dict[str, Any], delay: float) -> dict[str, Any]:
    msgs = body.get("messages") or []
    last_user = max(i for i, m in enumerate(msgs) if m.get("role") == "user")
    tool_msgs = [m for m in msgs[last_user + 1:] if m.get("role") == "tool"]
    question = str(msgs[last_user].get("content") or "")
    if delay:
        time.sleep(delay)
    if "routes for heat transfer" in question:
        return _q6_reply(tool_msgs)
    if "long trace" in question:  # wall sample, for nested Runner navigation (>= 21 events)
        if not tool_msgs:
            return _calls([(f"lt{i}", "compare_joint", {"h_W_m2K": h})
                           for i, h in enumerate((100, 200, 300, 400, 500))]
                          + [("lt5", "inspect_wall", {})])
        if len(tool_msgs) == 6:
            return _calls([("lt6", "compare_joint", {"joint_id": "bad"}),
                           ("lt7", "compare_joint", {"h_W_m2K": 600})])
        return {"content": "Six trials ran (offline mock reply).\n[[thermalfea-intent: answer]]"}
    if not tool_msgs:
        calls = [("t1", "inspect_model", {}), ("t2", "list_objects", {"kind": "part"})]
        if "attached" in question:
            try:
                start = question.index("[") if "references:" in question else question.index("{")
                blob = question[start:question.index("\n\nEngineer question:")]
                refs = json.loads(blob)
                refs = refs if isinstance(refs, list) else [refs]
                calls.append(("t3", "trace_connections", {"object_id": refs[0]["id"]}))
            except (ValueError, KeyError, IndexError):
                pass
        return {"content": "", "tool_calls": [
            {"id": cid, "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}
            for cid, name, args in calls]}
    lines = ["Here is what the read-only tools reported (offline mock reply):", ""]
    for m in tool_msgs:
        try:
            res = json.loads(m["content"])
        except ValueError:
            continue
        ins = res.get("inspection_id", "")
        if "analysis" in res:
            a = res["analysis"]
            lines.append(f"- Analysis: {a.get('analysis')}, {a.get('solution_kind')} "
                         f"({ins}).")
        if "objects" in res:
            names = ", ".join(o["label"] for o in res["objects"])
            lines.append(f"- Parts ({res.get('total_matching')}): {names} ({ins}).")
        if "connections" in res:
            conn = "; ".join(f"{c['relation']} → {c['to_label']} ({c['state']})"
                             for c in res["connections"][:8])
            lines.append(f"- Connections of {res['from']['label']}: {conn} ({ins}).")
    lines += ["", "No solution is loaded, so no temperatures or heat rates are reported.",
              "[[thermalfea-intent: answer]]"]
    return {"content": "\n".join(lines)}


def main() -> int:
    tmp = Path(sys.argv[1]).resolve()
    which = sys.argv[2] if len(sys.argv) > 2 else "model"
    delay = float(sys.argv[3]) if len(sys.argv) > 3 else 0.0
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["APPDATA"] = str(tmp / "appdata")
    os.environ["XDG_CONFIG_HOME"] = str(tmp / "appdata")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    repo = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "examples" / "workbench_2c1"))
    import make_inspection_examples as ex  # noqa: PLC0415

    from thermalfea.study.openrouter_adapter import OpenRouterConfig
    from thermalfea.study.workbench import (
        create_workbench_server,
        export_model_file_snapshot,
        export_study_snapshot,
    )

    if which == "pump":
        src = tmp / "pump" / "closure_steady.tfea"
        src.parent.mkdir(exist_ok=True)
        shutil.copy2(repo / "examples" / "pump_closure" / "out" / "closure_steady.tfea", src)
    else:
        paths = ex.write_examples(tmp / "examples")
        src = paths["model" if which == "model" else "study"]
    loader = export_study_snapshot if which == "study" else export_model_file_snapshot

    def transport(method: str, url: str, headers: Any, body: bytes | None,
                  timeout_s: float) -> tuple[int, dict[str, str], bytes]:
        req = json.loads((body or b"{}").decode("utf-8"))
        msg = _reply(req, delay)
        finish = "tool_calls" if msg.get("tool_calls") else "stop"
        out = {"model": req.get("model"), "choices": [
            {"finish_reason": finish, "message": {"role": "assistant", **msg}}],
            "usage": {"prompt_tokens": 400, "completion_tokens": 60, "cost": 0.0}}
        return 200, {"content-type": "application/json"}, json.dumps(out).encode("utf-8")

    # WB-44: a known isolated scripted double, labelled "Simulated test provider" everywhere.
    from thermalfea.study.workbench_fixture import mark_test_double

    mark_test_double(transport)
    server = create_workbench_server(
        lambda _s: loader(src),
        live_config=OpenRouterConfig(api_key="sk-or-v1-fake-browser-mock-not-a-key",
                                     model="mock-vendor/inspection-double",
                                     max_provider_calls_per_ask=8,
                                     max_tool_calls_per_ask=20,
                                     env_max_provider_calls_set=True,
                                     env_max_tool_calls_set=True),
        live_transport=transport,
        profile_store_path=tmp / "appdata" / "profiles.json",
        runner_output_root=tmp / "runs",
        suite_store_path=tmp / "appdata" / "suites.json",
        catalog_fetcher=None,
    )
    if os.environ.get("MOCK_RUNNER_SUITE"):
        from thermalfea.study.workbench_suites import SuiteStore

        SuiteStore(tmp / "appdata" / "suites.json").save({
            "schema": "thermalfea-prompt-suite/1", "suite_id": "long-trace",
            "name": "Long trace (test)", "source": {"kind": "sample", "sample_key": "wall"},
            "prompts": [{"id": "L1", "text": "Run a long trace of joint trials.",
                         "references": []}]}, expected_revision=None)
    pkg_delay = float(os.environ.get("MOCK_PACKAGE_DELAY") or 0)
    if pkg_delay > 0:  # WB-46 browser check: hold packaging so "Preparing" is observable
        server.runner.finalize_hook = lambda _run: time.sleep(pkg_delay)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    sys.stdout.write(f"READY http://127.0.0.1:{port}/\n")
    sys.stdout.flush()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
