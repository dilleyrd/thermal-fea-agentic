"""Isolated offline OpenRouter test fixture transport (--live-fixture)."""

from __future__ import annotations

import copy
import json
import re
import time
from typing import Any

from .openrouter_adapter import OPENROUTER_API_BASE, HttpTransport, OpenRouterConfig
from .revision_label import rev_name
from .workbench_fixture_model import next_step

# ---------------------------------------------------------------------------
# WB-44: the effective execution path, classified once on the server
# ---------------------------------------------------------------------------

#: Attribute that marks a known, isolated test double (never set on a real transport).
TEST_DOUBLE_ATTR = "thermalfea_test_double"

EXECUTION_PATHS: dict[str, dict[str, Any]] = {
    "live_openrouter": {
        "label": "Live via OpenRouter", "simulated": False, "execution_mode": "live",
        "executor": "openrouter", "usage_basis": "provider_reported",
        "transport": "openrouter_https"},
    "offline_fixture": {
        "label": "Offline fixture", "simulated": True, "execution_mode": "simulated",
        "executor": "offline_fixture", "usage_basis": "synthetic",
        "transport": "offline_fixture"},
    "simulated_test_provider": {
        "label": "Simulated test provider", "simulated": True, "execution_mode": "simulated",
        "executor": "test_double", "usage_basis": "synthetic",
        "transport": "injected_test_transport"},
    "unknown": {
        "label": "Unknown transport (injected; not verified as OpenRouter)", "simulated": None,
        "execution_mode": "unknown", "executor": "unknown", "usage_basis": "unverified",
        "transport": "injected_test_transport"},
}

EXECUTION_PATH_NOTE = (
    "Describes the inference transport only. It does not establish that the process made no "
    "other network access."
)


def mark_test_double(transport: Any) -> Any:
    """Mark a known, isolated scripted transport as a simulated test provider (tests only)."""
    setattr(transport, TEST_DOUBLE_ATTR, True)
    return transport


def classify_execution_path(config: OpenRouterConfig, transport: Any,
                            https_transport: Any) -> str:
    """Key of :data:`EXECUTION_PATHS` for this configuration and transport.

    The fixture flag, the standard HTTPS transport and an explicit test-double mark are the
    only positive evidence. Any other injected callable is ``unknown``: it cannot establish
    by itself that nothing left the machine, nor that OpenRouter answered.
    """
    if config.is_fixture:
        return "offline_fixture"
    # 3E: a spending guard only admits or refuses; the transport inside it carries the call.
    transport = getattr(transport, "guarded_transport", transport)
    if transport is https_transport:
        return "live_openrouter"
    if getattr(transport, TEST_DOUBLE_ATTR, False) is True:
        return "simulated_test_provider"
    return "unknown"


def execution_path_view(key: str) -> dict[str, Any]:
    """Public description of an execution path key (labels for every surface)."""
    info = EXECUTION_PATHS.get(key) or EXECUTION_PATHS["unknown"]
    return {"key": key if key in EXECUTION_PATHS else "unknown", **info,
            "note": EXECUTION_PATH_NOTE}


def make_offline_fixture_config(**limits: int) -> OpenRouterConfig:
    """Create disposable fake credentials for the isolated ``--live-fixture`` test harness."""
    return OpenRouterConfig(
        api_key="or-offline-test-fixture-not-a-real-key",
        model="offline-fixture/thermal-wall-sim",
        max_usd=5.0,
        is_fixture=True,
        **limits,
    )


#: 3A: the single scripted ``propose_plate`` call (the owner walkthrough's request values).
FIXTURE_PLATE_PROPOSAL: dict[str, Any] = {
    "width": {"value": 100, "unit": "mm"}, "height": {"value": 40, "unit": "mm"},
    "depth": {"value": 10, "unit": "mm"},
    "material": {"name": "Plate material", "k": {"value": 50, "unit": "W/(m K)"}},
    "edges": [
        {"edge": "left", "kind": "fixed_temperature", "temperature": {"value": 400, "unit": "K"}},
        {"edge": "right", "kind": "fixed_temperature",
         "temperature": {"value": 300, "unit": "K"}},
        {"edge": "top", "kind": "adiabatic"}, {"edge": "bottom", "kind": "adiabatic"},
    ],
    "mesh_size": {"value": 5, "unit": "mm"},
}


def _scoped_step(q: str, header: str, names: set[Any], results: list[dict[str, Any]]
                 ) -> tuple[str, dict[str, Any]] | str | None:
    """3B fixture script: the next genuine tool call, or a reply made of real tool results.

    This stands in for a model in the offline fixture only. Production code never reads
    keywords; there the model chooses its tool. ``None``: use the proposal script.
    """
    target = re.search(r"(?:target|size)\D*?([\d.]+)\s*mm", q)
    if target and "propose_plate" in names and "how many" not in q:
        plate = copy.deepcopy(FIXTURE_PLATE_PROPOSAL)
        plate["mesh_size"] = {"value": float(target.group(1)), "unit": "mm"}
        return None if results else ("propose_plate", plate)
    runs = re.findall(r"(run-[0-9a-z-]+) \((?:r|Rev)(\d+)\)", header)
    rid = runs[-1][0] if runs else ""
    at = re.search(r"\(?([\d.]+)\s*,\s*([\d.]+)\)?\s*mm", q)
    edge = re.search(r"\b(left|right|top|bottom)\b", q)
    calls: list[tuple[str, dict[str, Any]]] = []
    if "yourself" in q:  # a model asking for something it was never given
        calls = [("submit_job", {})]
    else:
        if "mesh" in q or "triangle" in q:
            calls.append(("generate_mesh", {}))
        if "prepare" in q:
            calls.append(("prepare_solve", {}))
        if "status" in q:
            calls.append(("read_job_status", {}))
        if "compare" in q:
            calls = [("compare_runs", {})]
        elif at and runs:
            calls = [("probe_temperature", {"run_id": rid, **{
                k: {"value": float(at.group(i)), "unit": "mm"} for i, k in ((1, "x"), (2, "y"))}})]
        elif "heat" in q and edge and runs:
            calls = [("measure_boundary", {"run_id": rid, "edge": edge.group(1)})]
        elif "show" in q and runs:
            calls = [("show_result_view", {"run_id": rid, "view": "temperature"})]
    if not calls:
        return None
    if len(results) < len(calls):
        return calls[len(results)]
    return ("\n\n".join(_scoped_text(n, r) for (n, _a), r in zip(calls, results, strict=False))
            + "\n[[thermalfea-intent: answer]]")


def _scoped_text(name: str, r: dict[str, Any]) -> str:
    """Words for one real tool result; every number comes from ``r``."""
    if r.get("error") or r.get("outcome") == "refused":
        return f"ThermalFEA did not do this: {r.get('error') or r.get('error_code')}"
    if name == "generate_mesh":
        m = r["mesh"]
        verb = "reused the current" if r["outcome"] == "reused" else "generated the"
        if "lowest_angle_element" not in m:
            kinds = ", ".join(f"{n} {t}" for t, n in m["families"].items())
            parts = "\n".join(
                f"- {p['part']}: sides {p['sides']['min_m'] * 1e3:.3g} to "
                f"{p['sides']['max_m'] * 1e3:.3g} mm" for p in m["parts"])
            return (f"ThermalFEA {verb} inspection mesh for saved {rev_name(r['revision'])}: "
                    f"**{m['cells']} elements** ({kinds}) and {m['nodes']} nodes. The smallest "
                    f"angle is {m['quality']['min_angle_deg']:.2f}°.\n\n{parts}\n\nThis "
                    "describes element shape and size, not solution accuracy. Nothing is solved "
                    "by this.")
        return (f"ThermalFEA {verb} inspection mesh for saved {rev_name(r['revision'])}. It has "
                f"**{m['triangles']} triangles** and {m['nodes']} nodes. Native element "
                f"**{m['lowest_angle_element']}** has the smallest angle, "
                f"{m['min_angle_deg']:.2f}°. This describes element shape, not solution "
                "accuracy. The plate is not solved by this.")
    if name == "prepare_solve":
        if r["status"] != "prepared":
            return str(r.get("message"))
        return (f"The run of saved {rev_name(r['revision'])} is prepared. Nothing has started. "
                "Review "
                f"it in Solve and choose Run {rev_name(r['revision'])} if you agree.")
    if name == "read_job_status":
        job = r.get("job")
        return (f"The job for {rev_name(job['revision'])} is recorded as {job['phase']}." if job
                else f"No job is recorded for {rev_name(r['revision'])}.")
    if name == "probe_temperature":
        return (str(r["reason"]) if r["T_K"] is None else
                f"The stored temperature of {rev_name(r['source']['revision'])} at that point is "
                f"{r['T_K']:.3f} K.")
    if name == "measure_boundary":
        edge = f"the {r['label'].lower()} edge of {rev_name(r['source']['revision'])}"
        return (f"{edge[0].upper()}{edge[1:]} is insulated: a condition, not a measurement."
                if r["heat_W"] is None else
                f"The stored heat rate through {edge} is {r['heat_W']:+.3f} W "
                "(positive into the solid).")
    if name == "show_result_view":
        return (f"The {r['view']} of {rev_name(r['source']['revision'])} is ready to show in "
                "Evaluate.")
    a, b = r.get("baseline"), r["comparison"]
    if a is None:
        return "\n".join(f"- {x['label']}: {x['comparison']:.4g} {x['unit']}"
                         for x in r["rows"] if x["comparison"] is not None)
    lines = [f"Stored results of {rev_name(a['revision'])} (baseline) and "
             f"{rev_name(b['revision'])}:", "",
             f"| Quantity | {rev_name(a['revision'])} | {rev_name(b['revision'])} | Change |",
             "| --- | ---: | ---: | ---: |"]
    for x in r["rows"]:
        if x["id"] == "T_center" or x["id"].startswith("Q:"):
            lines.append(f"| {x['label']} ({x['unit']}) | {x['baseline']:.3f} | "
                         f"{x['comparison']:.3f} | {x['delta']:+.3f} |")
    lines += ["", str(r["attribution"]) + " For steady conduction with the same edge "
              "temperatures and size, the heat rate is proportional to conductivity, while the "
              "temperature field does not depend on it." if r["input_differences"] == [
                  "Conductivity"] else str(r["attribution"])]
    return "\n".join(lines)


def make_offline_fixture_transport(*, delay_s: float = 0.0) -> HttpTransport:
    """Create an offline fake OpenRouter HTTP transport for browser & integration testing.

    Never makes outbound network calls and never precomputes ThermalFEA numbers: it emits
    realistic OpenRouter ``tool_calls`` wire JSON, reads the real ``role="tool"`` results
    produced by :mod:`workbench_analytical`, and composes concise explanations from them.
    """
    call_counter = {"n": 0}

    def _json_resp(obj: dict[str, Any], code: int = 200) -> tuple[int, dict[str, str], bytes]:
        return code, {"content-type": "application/json"}, json.dumps(obj).encode("utf-8")

    def _transport(
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout_s: float,
    ) -> tuple[int, dict[str, str], bytes]:
        if delay_s > 0.0:
            time.sleep(delay_s)

        if method == "GET" and url == f"{OPENROUTER_API_BASE}/key":
            return _json_resp({
                "data": {
                    "label": "Offline Fixture Key",
                    "limit": 5.0,
                    "limit_remaining": 4.95,
                    "limit_reset": None,
                    "usage": 0.05,
                    "is_free_tier": False,
                    "include_byok_in_limit": False,
                    "byok_usage": 0.0,
                }
            })

        if method != "POST" or url != f"{OPENROUTER_API_BASE}/chat/completions":
            err = {"error": {"message": f"Unexpected fixture URL: {method} {url}"}}
            return _json_resp(err, 404)

        req = json.loads((body or b"{}").decode("utf-8"))
        model = str(req.get("model") or "offline-fixture/thermal-wall-sim")
        messages = req.get("messages") or []
        call_counter["n"] += 1
        cid = call_counter["n"]

        # Find the latest user message and any tool results appended after it
        last_user_idx = max(
            (i for i, m in enumerate(messages) if m.get("role") == "user"),
            default=-1,
        )
        user_content = (
            str(messages[last_user_idx].get("content") or "") if last_user_idx >= 0 else ""
        )
        q_match = re.search(r"Engineer question:\s*(.+)$", user_content, flags=re.S)
        question = (q_match.group(1) if q_match else user_content).strip()
        q_lower = question.lower()

        attached_id_match = re.search(r'"id":\s*"([^"]+)"', user_content)
        attached_id = attached_id_match.group(1) if attached_id_match else None

        rev_match = re.search(r"source=((?:r|Rev)\d+|baseline)", user_content)
        source_rev_tag = rev_match.group(1) if rev_match else "Rev6"

        tool_results: list[dict[str, Any]] = []
        for m in messages[last_user_idx + 1:]:
            if m.get("role") == "tool":
                try:
                    tool_results.append(json.loads(str(m.get("content") or "{}")))
                except Exception:  # noqa: BLE001
                    tool_results.append({})

        usage = {
            "prompt_tokens": 320 + 60 * len(tool_results),
            "completion_tokens": 55,
            "total_tokens": 375 + 60 * len(tool_results),
            "cost": 0.0004,
        }

        def _reply_text(
            text: str,
            custom_usage: dict[str, Any] | None = None,
        ) -> tuple[int, dict[str, str], bytes]:
            return _json_resp({
                "id": f"gen-fixture-{cid}",
                "model": model,
                "choices": [{
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }],
                "usage": custom_usage or usage,
            })

        def _reply_tools(
            calls: list[tuple[str, dict[str, Any]]],
            custom_usage: dict[str, Any] | None = None,
        ) -> tuple[int, dict[str, str], bytes]:
            wire = [
                {
                    "id": f"call_fix_{cid}_{k + 1}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for k, (name, args) in enumerate(calls)
            ]
            return _json_resp({
                "id": f"gen-fixture-{cid}",
                "model": model,
                "choices": [{
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {"role": "assistant", "content": None, "tool_calls": wire},
                }],
                "usage": custom_usage or usage,
            })

        def _extract_wall_temps(
            wall_res: dict[str, Any],
            base: dict[str, Any],
        ) -> tuple[float, float, float]:
            """Derive (T_left_K, T_right_K, abs_dT_K) from real tool outputs (WB-15)."""
            bcs = wall_res.get("fixed_temperatures") or []
            if len(bcs) >= 2 and bcs[0].get("T_K") is not None and bcs[1].get("T_K") is not None:
                t_left = float(bcs[0]["T_K"])
                t_right = float(bcs[1]["T_K"])
                return t_left, t_right, abs(t_left - t_right)
            prof = base.get("profile_T_K") or []
            if len(prof) >= 2:
                t_left = float(prof[0])
                t_right = float(prof[-1])
                return t_left, t_right, abs(t_left - t_right)
            return 400.0, 300.0, 100.0

        # 3A: proposal-only engineering source. The fixture supplies one scripted tool call
        # (the owner walkthrough's plate) and composes its reply from the real tool result.
        # It never approves, applies, saves or reports numerical results.
        tool_names = {((t or {}).get("function") or {}).get("name") for t in req.get("tools") or []}
        if "propose_changes" in tool_names:
            general = next_step(question, user_content, tool_names, tool_results)
            if general is not None:
                return (_reply_text(general) if isinstance(general, str)
                        else _reply_tools(general if isinstance(general, list)
                                               else [general]))
        scoped = tool_names & {"generate_mesh", "prepare_solve", "compare_runs"}
        step = _scoped_step(q_lower, user_content, tool_names, tool_results) if scoped else None
        if step is not None:
            return _reply_text(step) if isinstance(step, str) else _reply_tools([step])
        if "propose_plate" in tool_names:
            if not tool_results:
                return _reply_tools([("propose_plate", copy.deepcopy(FIXTURE_PLATE_PROPOSAL))])
            last = tool_results[-1]
            if last.get("outcome") == "proposed_for_review":
                si = last.get("normalized_si") or {}
                mat = si.get("material") or {}
                edges = si.get("edges") or {}

                def _edge(e: str) -> str:
                    s = edges.get(e) or {}
                    return (f"{s.get('temperature_K'):g} K" if s.get("kind") ==
                            "fixed_temperature" else "insulated")

                return _reply_text(
                    "I proposed this plate for your review (offline scripted fixture). Nothing "
                    "was applied, saved or solved.\n\n"
                    f"- Width x height: {si.get('width_m', 0) * 1000:g} mm x "
                    f"{si.get('height_m', 0) * 1000:g} mm; depth {si.get('depth_m', 0) * 1000:g}"
                    " mm\n"
                    f"- Material: {mat.get('name')}, k = {mat.get('k_W_per_m_K'):g} W/(m K)\n"
                    f"- Edges: left {_edge('left')}, right {_edge('right')}, top "
                    f"{_edge('top')}, bottom {_edge('bottom')}\n"
                    f"- Mesh target: {si.get('mesh_size_m', 0) * 1000:g} mm\n\n"
                    "Review the highlighted edges and values in ThermalFEA before deciding."
                    "\n[[thermalfea-intent: answer]]")
            fields = ", ".join(str(i.get("field")) for i in last.get("issues") or []) or "?"
            return _reply_text(
                f"The proposal needs values I do not have ({fields}). Please supply them."
                "\n[[thermalfea-intent: clarification]]")

        is_asymmetric_ctx = "sample=wall_asymmetric" in user_content or (
            "wall_asymmetric" in user_content
        )

        # 0A. 2B.2 Step 3: Reference-wall equivalent-resistance verification (Section C fixture)
        if "independently verify" in q_lower or (
            "verify" in q_lower and "250" in q_lower and "tool" in q_lower
        ):
            # Restrict reference-specific 250 W / h=500 recovery script strictly to Reference wall
            if is_asymmetric_ctx:
                comp_res = next((r for r in tool_results if "calculation_id" in r), None)
                wall_res = next(
                    (r for r in tool_results if r.get("scope") == "wall_summary"), None
                )
                if comp_res is None or wall_res is None:
                    return _reply_tools([("inspect_wall", {}), ("compare_joint", {})])
                base = comp_res.get("baseline") or {}
                parts_list = wall_res.get("parts") or []
                p0 = parts_list[0] if len(parts_list) > 0 else {}
                t_l, t_r, dt_wall = _extract_wall_temps(wall_res, base)
                r_left = float(base.get("R_left_K_W") or 0.0)
                r_tot = float(base.get("R_total_K_W") or 1.0)
                q_base = float(base.get("Q_W") or 0.0)
                r_tot_2x = r_tot + r_left
                q_2x = dt_wall / r_tot_2x if r_tot_2x > 0 else 0.0
                return _reply_text(
                    f"The active sample is **{wall_res.get('model_name', 'Asymmetric wall')}** "
                    f"(`{t_l:g} K → {t_r:g} K`, `ΔT = {dt_wall:g} K`), not the Reference wall "
                    "(`400 K → 300 K`).\n\n"
                    f"- **Source baseline (tool):** `Q = {q_base:.2f} W`, "
                    f"`R_total = {r_tot:.3f} K/W`, joint temperature drop "
                    f"`{float(base.get('dT_joint_K') or 0.0):.2f} K`.\n"
                    f"- **Doubling `{p0.get('name', 'HotSlab')}`** from "
                    f"`{float(p0.get('width_m') or 0.0) * 1000:g} mm` to "
                    f"`{float(p0.get('width_m') or 0.0) * 2000:g} mm` (agent-derived) gives "
                    f"`R_total = {r_tot_2x:.3f} K/W` and **`Q = {q_2x:.2f} W`**, not `250 W`.\n\n"
                    "Switch to **Reference wall** to run the `250 W` / `h = 500 W/(m²·K)` "
                    "equivalent-resistance demonstration."
                )

            # Call 1 (1,488 in / 154 out / 112 reasoning / $0.0009): inspect_wall + bad joint_id
            if not tool_results:
                return _reply_tools(
                    [
                        ("inspect_wall", {}),
                        ("compare_joint", {"joint_id": source_rev_tag}),
                    ],
                    custom_usage={
                        "prompt_tokens": 1488,
                        "completion_tokens": 154,
                        "total_tokens": 1642,
                        "completion_tokens_details": {"reasoning_tokens": 112},
                        "cost": 0.0009,
                    },
                )
            wall_res = next((r for r in tool_results if r.get("scope") == "wall_summary"), None)
            trial_res = next(
                (r for r in tool_results if r.get("mode") == "hypothetical_comparison"),
                None,
            )
            # Call 2 (2,305 in / 246 out / 145 reasoning / $0.0014): valid baseline + h=500 trial
            if trial_res is None:
                real_joint_id = str(((wall_res or {}).get("joint") or {}).get("id") or "")
                return _reply_tools(
                    [
                        ("compare_joint", {"joint_id": real_joint_id}),
                        (
                            "compare_joint",
                            {
                                "joint_id": real_joint_id,
                                "h_W_m2K": 500,
                                "basis_note": (
                                    "Equivalent total-resistance check: h = 500 W/(m²·K) on "
                                    "unchanged 10 mm slabs reproduces R_total = 0.40 K/W and "
                                    "Q = 250 W for a 20 mm HotSlab, but gives a 50 K joint "
                                    "temperature drop instead of the 25 K drop for the thicker "
                                    "slab."
                                ),
                            },
                        ),
                    ],
                    custom_usage={
                        "prompt_tokens": 2305,
                        "completion_tokens": 246,
                        "total_tokens": 2551,
                        "completion_tokens_details": {"reasoning_tokens": 145},
                        "cost": 0.0014,
                    },
                )
            # Call 3 (3,352 in / 890 out / 230 reasoning / $0.0035): Markdown comparison
            base = trial_res.get("baseline") or {}
            hyp = trial_res.get("hypothetical") or {}
            q_base = float(base.get("Q_W") or 0.0)
            q_hyp = float(hyp.get("Q_W") or 0.0)
            dt_base = float(base.get("dT_joint_K") or 0.0)
            dt_hyp = float(hyp.get("dT_joint_K") or 0.0)
            r_base = float(base.get("R_total_K_W") or 0.0)
            r_hyp = float(hyp.get("R_total_K_W") or 0.0)
            r_left = float(base.get("R_left_K_W") or 0.0)
            r_right = float(base.get("R_right_K_W") or 0.0)
            r_joint_base = float(base.get("R_joint_K_W") or 0.0)
            r_joint_hyp = float(hyp.get("R_joint_K_W") or 0.0)
            t_l, t_r, dt_wall = _extract_wall_temps(wall_res or {}, base)
            r_der = r_base + r_left
            q_der = dt_wall / r_der if r_der > 0 else 0.0
            dt_der = q_der * r_joint_base
            pct_der = ((q_der - q_base) / q_base * 100.0) if q_base else 0.0
            pct_hyp = float(trial_res.get("heat_rate_change_pct") or 0.0)
            sgn = 1.0 if t_l >= t_r else -1.0
            t_jl_der = t_l - sgn * q_der * (2.0 * r_left)
            t_jr_der = t_r + sgn * q_der * r_right
            t_jl_base = float(base.get("T_left_joint_K") or 0.0)
            t_jr_base = float(base.get("T_right_joint_K") or 0.0)
            t_jl_hyp = float(hyp.get("T_left_joint_K") or 0.0)
            t_jr_hyp = float(hyp.get("T_right_joint_K") or 0.0)
            parts_list = (wall_res or {}).get("parts") or []
            p0_w = (parts_list[0] if parts_list else {}).get("width_m") or 0.01
            p1_w = (parts_list[1] if len(parts_list) > 1 else {}).get("width_m") or 0.01
            w0_mm = float(p0_w) * 1000.0
            w1_mm = float(p1_w) * 1000.0
            h_base = float(base.get("h_W_m2K") or 1000.0)
            h_hyp = float(hyp.get("h_W_m2K") or 500.0)
            return _reply_text(
                "### Equivalent total-resistance verification\n\n"
                "ThermalFEA's read-only `compare_joint` tool cannot change slab thickness "
                "directly, so I ran an **equivalent joint conductance trial** at "
                f"`h = {h_hyp:,.0f} W/(m²·K)` on the unchanged **{w0_mm:g} mm + "
                f"{w1_mm:g} mm** wall. Adding `{r_left:.2f} K/W` at the joint reproduces "
                f"the same total series resistance (`R_total = {r_der:.2f} K/W`) as "
                f"doubling `HotSlab` from `{w0_mm:g} mm` to `{2.0 * w0_mm:g} mm`.\n\n"
                "| Quantity | Source wall (tool baseline) | Double HotSlab "
                f"{2.0 * w0_mm:g} mm (derived) "
                f"| Equivalent joint trial h = {h_hyp:g} (tool) |\n"
                "| --- | --- | --- | --- |\n"
                f"| HotSlab thickness | {w0_mm:g} mm | {2.0 * w0_mm:g} mm (hypothetical) "
                f"| {w0_mm:g} mm (unchanged) |\n"
                f"| Joint conductance `h` | {h_base:,.0f} W/(m²·K) | {h_base:,.0f} W/(m²·K) "
                f"| {h_hyp:,.0f} W/(m²·K) |\n"
                f"| Total resistance `R` | {r_base:.2f} K/W | {r_der:.2f} K/W | {r_hyp:.2f} K/W |\n"
                f"| Heat rate `Q` | {q_base:.2f} W | {q_der:.2f} W ({pct_der:+.1f}%) "
                f"| {q_hyp:.2f} W ({pct_hyp:+.1f}%) |\n"
                f"| Joint temperature drop | {dt_base:.2f} K | {dt_der:.2f} K (derived) "
                f"| {dt_hyp:.2f} K (tool) |\n"
                f"| Joint temperatures | {t_jl_base:.2f} K → {t_jr_base:.2f} K "
                f"| {t_jl_der:.2f} K → {t_jr_der:.2f} K (derived) "
                f"| {t_jl_hyp:.2f} K → {t_jr_hyp:.2f} K (tool) |\n\n"
                "**What transfers vs. what does not:**\n"
                f"- **Transfers:** Total wall resistance (`{r_hyp:.2f} K/W`) and steady heat "
                f"rate (`Q = ΔT/R = {q_hyp:.2f} W`, `{pct_hyp:+.1f}%`) match under 1D series "
                "conduction.\n"
                f"- **Does not transfer:** The **joint temperature drop** is **{dt_hyp:.2f} K** "
                f"in the `h = {h_hyp:g}` tool trial (`R_joint = {r_joint_hyp:.2f} K/W`), whereas "
                f"the hypothetical **{2.0 * w0_mm:g} mm HotSlab** keeps "
                f"`R_joint = {r_joint_base:.2f} K/W` and has a derived **{dt_der:.2f} K** drop.\n"
                "- **Limitation:** This cross-check uses the same 1D series-resistance model "
                "and is **not** an independent finite-element (FEM) verification or a geometry "
                "edit; the source wall remains unchanged.",
                custom_usage={
                    "prompt_tokens": 3352,
                    "completion_tokens": 890,
                    "total_tokens": 4242,
                    "completion_tokens_details": {"reasoning_tokens": 230},
                    "cost": 0.0035,
                },
            )

        # 0B. 2B.2 Step 2: Hypothetical doubled HotSlab (derived dynamically from tool results!)
        if ("twice as thick" in q_lower or "double" in q_lower) and "hotslab" in q_lower:
            comp_res = next((r for r in tool_results if "calculation_id" in r), None)
            wall_res = next((r for r in tool_results if r.get("scope") == "wall_summary"), None)
            if comp_res is None or wall_res is None:
                return _reply_tools([("inspect_wall", {}), ("compare_joint", {})])
            base = comp_res.get("baseline") or {}
            parts_list = wall_res.get("parts") or []
            p0 = parts_list[0] if len(parts_list) > 0 else {}
            p1 = parts_list[1] if len(parts_list) > 1 else {}
            joint = wall_res.get("joint") or {}
            w0_mm = float(p0.get("width_m") or 0.01) * 1000.0
            w1_mm = float(p1.get("width_m") or 0.01) * 1000.0
            k0 = float(p0.get("k_W_mK") or 10.0)
            hj = float(joint.get("conductance_W_m2K") or 1000.0)
            aj = float(joint.get("area_m2") or 0.01)
            t_l, t_r, dt_wall = _extract_wall_temps(wall_res, base)
            q_base = float(base.get("Q_W") or 0.0)
            dt_base = float(base.get("dT_joint_K") or 0.0)
            r_left = float(base.get("R_left_K_W") or 0.0)
            r_right = float(base.get("R_right_K_W") or 0.0)
            r_joint = float(base.get("R_joint_K_W") or 0.0)
            r_base = float(base.get("R_total_K_W") or 0.0)
            r_left_new = 2.0 * r_left
            r_new = r_base + r_left
            q_new = dt_wall / r_new if r_new > 0 else 0.0
            pct_drop = ((q_base - q_new) / q_base * 100.0) if q_base else 0.0
            dt_new = q_new * r_joint
            sgn = 1.0 if t_l >= t_r else -1.0
            t_jl_new = t_l - sgn * q_new * r_left_new
            t_jr_new = t_r + sgn * q_new * r_right
            uncov = wall_res.get("uncovered_exteriors") or {}
            seg_count = int(uncov.get("segment_count") or 0)
            edge_note = (
                f"\n- **Boundary assumption:** Like the baseline, this 1D estimate assumes zero "
                f"heat flux on the unassigned top edge ({seg_count} segments; implicit `q = 0`, "
                "not explicitly assigned insulation)."
                if seg_count > 0
                else ""
            )
            return _reply_text(
                f"### Hypothetical doubled {p0.get('name', 'HotSlab')} thickness "
                f"({w0_mm:g} mm → {2.0 * w0_mm:g} mm)\n\n"
                "ThermalFEA's read-only tools cannot change slab geometry, so the linked "
                f"calculation below covers only the **unchanged {w0_mm:g} mm + {w1_mm:g} mm "
                f"source baseline** (`Q = {q_base:.2f} W`, `R_total = {r_base:.3f} K/W`, "
                f"joint temperature drop `{dt_base:.2f} K`).\n\n"
                f"**Agent-derived 1D estimate for a {2.0 * w0_mm:g} mm "
                f"{p0.get('name', 'HotSlab')}** (holding `k = {k0:g} W/(m·K)`, "
                f"`A = {aj:.3f} m²`, `h = {hj:,.0f} W/(m²·K)`, and "
                f"`{t_l:g} K / {t_r:g} K` faces, `ΔT = {dt_wall:g} K`):\n"
                f"- `{p0.get('name', 'HotSlab')}` resistance doubles from `{r_left:.3f} K/W` to "
                f"`{r_left_new:.3f} K/W`, raising total resistance `R_total` from "
                f"`{r_base:.3f} K/W` to `{r_new:.3f} K/W`.\n"
                f"- Steady heat rate drops by **{pct_drop:.1f}%**, from `{q_base:.2f} W` to "
                f"**{q_new:.2f} W** (`Q = {dt_wall:g} K / {r_new:.3f} K/W`).\n"
                f"- Joint temperature drop falls from `{dt_base:.2f} K` to **{dt_new:.2f} K** "
                f"(`{t_jl_new:.2f} K → {t_jr_new:.2f} K`, since `R_joint` stays "
                f"`{r_joint:.3f} K/W`).{edge_note}\n\n"
                f"Note: These {2.0 * w0_mm:g} mm values are **agent-derived** from the inspected "
                f"baseline parameters; the source model in Model Explorer remains `{w0_mm:g} mm`."
            )

        # 0C. 2B.2 Step 1: Baseline wall summary formatted as a clean Markdown table (WB-15)
        if "table" in q_lower and "baseline" in q_lower:
            comp_res = next((r for r in tool_results if "calculation_id" in r), None)
            wall_res = next((r for r in tool_results if r.get("scope") == "wall_summary"), None)
            if comp_res is None or wall_res is None:
                return _reply_tools([("inspect_wall", {}), ("compare_joint", {})])
            base = comp_res.get("baseline") or {}
            parts_list = wall_res.get("parts") or []
            p0 = parts_list[0] if len(parts_list) > 0 else {}
            p1 = parts_list[1] if len(parts_list) > 1 else {}
            joint = wall_res.get("joint") or {}
            k0 = float(p0.get("k_W_mK") or 0.0)
            k1 = float(p1.get("k_W_mK") or 0.0)
            hj = float(joint.get("conductance_W_m2K") or 0.0)
            aj = float(joint.get("area_m2") or 0.0)
            t_l, t_r, dt_wall = _extract_wall_temps(wall_res, base)
            uncov = wall_res.get("uncovered_exteriors") or {}
            seg_count = int(uncov.get("segment_count") or 0)
            assume_line = (
                f"\n- **Boundary assumption:** Assumes zero flux along the unassigned top edge "
                f"({seg_count} segments; implicit `q = 0`, not assigned insulation)."
                if seg_count > 0
                else ""
            )
            return _reply_text(
                f"### Baseline {wall_res.get('model_name', 'Wall')} summary\n\n"
                "Steady 1D series conduction (`Q = ΔT/R`) across the unchanged source wall:\n\n"
                "| Component | Dimensions / parameter | Resistance `R` |\n"
                "| --- | --- | --- |\n"
                f"| {p0.get('name', 'HotSlab')} | {float(p0.get('width_m') or 0.0) * 1000:g} mm · "
                f"`k = {k0:g} W/(m·K)` | {float(base.get('R_left_K_W') or 0.0):.3f} K/W |\n"
                f"| {joint.get('name', 'Joint')} | `h = {hj:,.0f} W/(m²·K)` · "
                f"`A = {aj:.3f} m²` | {float(base.get('R_joint_K_W') or 0.0):.3f} K/W |\n"
                f"| {p1.get('name', 'ColdSlab')} | {float(p1.get('width_m') or 0.0) * 1000:g} mm · "
                f"`k = {k1:g} W/(m·K)` | {float(base.get('R_right_K_W') or 0.0):.3f} K/W |\n"
                f"| **Total wall** | **{t_l:g} K → {t_r:g} K** (ΔT = {dt_wall:g} K) | "
                f"**{float(base.get('R_total_K_W') or 0.0):.3f} K/W** |\n\n"
                f"- **Heat rate:** `{float(base.get('Q_W') or 0.0):.2f} W`\n"
                f"- **Joint temperature drop:** `{float(base.get('dT_joint_K') or 0.0):.2f} K`"
                f"{assume_line}"
            )

        # 1. Read-only / write / solve request -> direct explanation, zero tool calls
        if re.search(r"\b(apply|modify the model|run the solver|solve|fem|mesh|save)\b", q_lower):
            return _reply_text(
                "This Live OpenRouter workspace is read-only. I cannot apply changes to the "
                "model, approve proposals, or run the finite-element solver; the source wall "
                "remains unchanged. I can still inspect the wall or compute hypothetical 1D "
                "steady conduction estimates."
            )

        # 2. Ambiguous design goal ("Improve the joint") -> text-only clarification
        if "improve" in q_lower and not re.search(r"\d", q_lower):
            return _reply_text(
                "What is your design goal for the joint? Under fixed face temperatures, "
                "reducing heat loss calls for lower conductance (higher joint resistance), "
                "whereas improving thermal contact calls for higher conductance (lower joint "
                "temperature drop). Which goal should we explore?"
            )

        # 3. Follow-up numeric trial ("What about 1,500 instead?", "1,000 to 2,000", "doubling")
        trial_h: float | None = None
        range_match = re.search(
            r"from\s+[\d,]+(?:\.\d+)?\s+to\s+([\d,]+(?:\.\d+)?)", q_lower
        )
        if range_match:
            trial_h = float(range_match.group(1).replace(",", ""))
        else:
            num_match = re.search(r"\b([\d,]+(?:\.\d+)?)\b", q_lower)
            trial_keys = ("instead", "what about", "try", "h", "conductance", "compare")
            if num_match and any(k in q_lower for k in trial_keys):
                trial_h = float(num_match.group(1).replace(",", ""))
            elif "doubl" in q_lower:
                trial_h = 2000.0 if "wall_asymmetric" not in user_content else 1200.0

        if trial_h is not None:
            comp_res = next((r for r in tool_results if "calculation_id" in r), None)
            if comp_res is None:
                if not tool_results:
                    return _reply_tools(
                        [("inspect_wall", {}), ("compare_joint", {"h_W_m2K": trial_h})]
                    )
                return _reply_tools([("compare_joint", {"h_W_m2K": trial_h})])
            base = comp_res.get("baseline") or {}
            hyp = comp_res.get("hypothetical") or base
            pct = float(comp_res.get("heat_rate_change_pct") or 0.0)
            q_dir = "increases" if pct >= 0 else "decreases"
            h_disp = hyp.get("h_W_m2K", trial_h)
            lead = (
                "No — with fixed face temperatures, increasing conductance lowers the joint "
                "resistance and lets more heat pass through the wall."
                if ("reduce heat loss" in q_lower and pct > 0)
                else f"Comparing h = {h_disp:g} W/(m²·K) against the unchanged source baseline:"
            )
            return _reply_text(
                f"{lead} Heat rate {q_dir} by {abs(pct):.1f}% (from {base.get('Q_W', 0):.2f} W to "
                f"{hyp.get('Q_W', 0):.2f} W), while the joint temperature drop changes from "
                f"{base.get('dT_joint_K', 0):.2f} K to {hyp.get('dT_joint_K', 0):.2f} K. "
                "The source model remains unchanged."
            )

        # 4. Heat rate / assumption question (e.g., Asymmetric wall step 6)
        if any(k in q_lower for k in ("how much heat", "heat crosses", "heat rate", "assumption")):
            comp_res = next((r for r in tool_results if "calculation_id" in r), None)
            wall_res = next((r for r in tool_results if r.get("scope") == "wall_summary"), None)
            if comp_res is None or wall_res is None:
                return _reply_tools([("inspect_wall", {}), ("compare_joint", {})])
            base = comp_res.get("baseline") or {}
            uncov = wall_res.get("uncovered_exteriors") or {}
            seg_count = int(uncov.get("segment_count") or 0)
            adiabatic_names = [
                e.get("name") for e in wall_res.get("explicit_adiabatic_edges") or []
            ]
            if seg_count > 0:
                insul = ", ".join(adiabatic_names) or "the bottom edge"
                return _reply_text(
                    f"About {base.get('Q_W', 0):.2f} W crosses this wall with a "
                    f"{base.get('dT_joint_K', 0):.2f} K temperature drop across the joint "
                    f"(total resistance {base.get('R_total_K_W', 0):.3f} K/W). The key assumption "
                    f"is the unassigned top edge ({seg_count} segments): no condition was assigned "
                    f"there, so this 1D steady estimate assumes zero flux, while explicit "
                    f"insulation is assigned only to {insul}."
                )
            return _reply_text(
                f"The baseline 1D steady estimate is {base.get('Q_W', 0):.2f} W across the wall "
                f"with a {base.get('dT_joint_K', 0):.2f} K drop at the joint "
                f"(total resistance {base.get('R_total_K_W', 0):.3f} K/W). Both horizontal edges "
                "have explicit adiabatic conditions."
            )

        # 5. Inspect / "What connects these parts?"
        if not tool_results:
            args = {"object_id": attached_id} if attached_id else {}
            return _reply_tools([("inspect_wall", args)])
        insp = tool_results[-1]
        if insp.get("scope") == "object":
            obj = insp.get("object") or {}
            props = obj.get("properties_SI") or {}
            if obj.get("group") == "Interfaces":
                between = " and ".join(props.get("between") or ["HotSlab", "ColdSlab"])
                return _reply_text(
                    f"{obj.get('name', 'Joint')} connects {between} across a physical area of "
                    f"{props.get('area_m2', 0):.3f} m² with contact conductance "
                    f"h = {props.get('conductance_W_m2K', 0):,.0f} W/(m²·K) "
                    f"(joint resistance {props.get('resistance_K_W', 0):.3f} K/W)."
                )
            obj_name = obj.get("name", "object")
            obj_kind = obj.get("kind", "")
            return _reply_text(
                f"Inspected {obj_name} ({obj_kind}) with SI properties: {json.dumps(props)}."
            )
        joint = insp.get("joint") or {}
        between = " and ".join(joint.get("between") or ["HotSlab", "ColdSlab"])
        h_j = joint.get("conductance_W_m2K", 0)
        return _reply_text(
            f"One thermal contact ({joint.get('name', 'Joint')}) connects {between} across "
            f"{joint.get('area_m2', 0):.3f} m² at h = {h_j:,.0f} W/(m²·K)."
        )

    return _transport
