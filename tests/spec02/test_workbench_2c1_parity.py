"""2C.1 Check 1: the decomposed ask path and the wall registry are behaviorally identical.

The golden file ``golden/ask_parity_2c1.json.gz`` (gzip JSON) was captured from the
pre-refactor code
(a6683ab + 2C.0.4 closeout). It holds every outbound request (catalog, wire input,
history), response, event, usage ledger and export for the wall scenarios in
``parity_scenarios.py``. The refactored controller must reproduce it exactly after
normalizing timestamps, elapsed times and random IDs.
"""

from __future__ import annotations

import gzip
import json
import os
import re
from pathlib import Path

import pytest
from parity_scenarios import SCENARIOS, run_all

GOLDEN = Path(__file__).parent / "golden" / "ask_parity_2c1.json.gz"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "appdata"))


def _golden() -> dict:
    return json.loads(gzip.decompress(GOLDEN.read_bytes()).decode("utf-8"))


def _diff_path(a: object, b: object, path: str = "") -> str | None:
    if type(a) is not type(b):
        return f"{path}: type {type(a).__name__} != {type(b).__name__}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                return f"{path}/{k}: missing on {'golden' if k not in a else 'current'} side"
            d = _diff_path(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: length {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            d = _diff_path(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    return None if a == b else f"{path}: {str(a)[:160]!r} != {str(b)[:160]!r}"


# Intended 2C.2A deviations from the pre-refactor golden (documented in
# docs/workbench-2c2a-guide.md, "Model-facing and record changes"). None of them changes
# an outbound request: the guard and limit wording is app-side text, and repeat_guard is
# an additive record. Every other path must still match exactly.
INTENDED_2C2A = (
    (re.compile(r"(error|limit_notice|text|truncation_notice)$"),
     "repeated-failure guard, model-call limit and truncation notices state what was "
     "recorded instead of a blanket 'completed calculations were preserved'"),
    (re.compile(r"/repeat_guard$"), "additive workbench-repeat-guard/1 record"),
    (re.compile(r"/(invocations|activity)\[\d+\]/transport$"),
     "additive per-invocation transport kind (here: injected_test_transport)"),
    (re.compile(r"/original_response$"),
     "additive original reply record (text as returned, display and history text)"),
    (re.compile(r"/export/(questions\[\d+\]/(requests|responses)|request_content|build|"
                r"solver_execution|evidence_summary)$"),
     "additive export sections: per-call request records, original replies, shared content, "
     "build identity, solver execution and evidence counts"),
    (re.compile(r"/preview/(context_policy|context_block|selected_evidence)$"),
     "additive context-policy report in the pre-send preview (defaults: directory off, "
     "calculation summaries)"),
    # 2C.2A.2 (WB-44): the recording transport of these scenarios is an unmarked injected
    # callable. It was labelled live/openrouter/provider_reported; it is now honestly
    # "unknown" (execution path, executor and usage basis) and the export mode says so.
    (re.compile(r"/(invocations|activity)\[\d+\]/(execution_mode|executor|usage_basis|"
                r"execution_path)$|/export/export/mode$"),
     "WB-44 execution path classification of an unmarked injected transport (unknown)"),
    # 2C.2A.2 intent parser /2: additive, versioned signal metadata on every completed reply
    # (parser policy, placement, format compliance, decision basis, transformations). The
    # status, value and raw marker of these standalone-marker replies are unchanged.
    (re.compile(r"/intent_signal/(parser_policy|placement|format|recognized_value|raw_suffix|"
                r"decision_basis|transformations)$"),
     "additive intent-parser /2 signal metadata"),
)
# 3F (AD-71): generated text writes a revision as Rev6, not r6. The golden is read with that one
# word changed, so everything else that was sent must still match exactly. The two characters
# more also change the recorded sizes of the message that names the wall.
_WALL_LINE = re.compile(r"(\(sample=\w+, source=)r(\d+\))")
_REV_MD = re.compile(r"((?:revision|Source rev:\*\*) `)r(\d+`)")
_SIZE_KEYS = {"bytes", "total_bytes", "share_pct", "estimated_tokens", "estimated_input_tokens",
              "estimated_input_tokens_from_bytes"}


def _with_rev(node: object) -> object:
    """The golden with the label of a calculation written as Rev6 instead of r6."""
    if isinstance(node, dict):
        return {k: re.sub(r"\(r(\d+)(?=[):])", r"(Rev\1", v)
                if k == "label" and isinstance(v, str)
                else _with_rev(v) for k, v in node.items()}
    return [_with_rev(v) for v in node] if isinstance(node, list) else node


def _at(node: object, path: str) -> object:
    for part in re.findall(r"[^/\[\]]+", path):
        node = node[int(part)] if isinstance(node, list) else node[part]  # type: ignore[index]
    return node


_MODE_LINE = re.compile(r"- \*\*Mode:\*\* `[^`]+`")
MD_2C2A = "\n## 9. Model Calls"  # Markdown sections 9-11 are new; 1-8 must match exactly.


def _all_diffs(a: object, b: object, path: str = "") -> list[str]:
    if type(a) is not type(b):
        return [path]
    if isinstance(a, dict):
        out: list[str] = []
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}")
            else:
                out.extend(_all_diffs(a[k], b[k], f"{path}/{k}"))
        return out
    if isinstance(a, list):
        if len(a) != len(b):
            return [path]
        return [d for i, (x, y) in enumerate(zip(a, b, strict=True))
                for d in _all_diffs(x, y, f"{path}[{i}]")]
    return [] if a == b else [path]


def test_ask_parity_against_pre_refactor_golden(tmp_path: Path) -> None:
    current = run_all(tmp_path)
    if os.environ.get("THERMALFEA_REGEN_PARITY") == "1":
        raw = json.dumps(current, indent=1, sort_keys=True, ensure_ascii=False)
        GOLDEN.write_bytes(gzip.compress(raw.encode("utf-8"), mtime=0))
        pytest.skip("golden regenerated")
    golden = _with_rev(json.loads(_WALL_LINE.sub(r"\1Rev\2", json.dumps(_golden()))))
    assert isinstance(golden, dict)
    assert set(golden) == set(SCENARIOS)
    seen: set[str] = set()
    for name in SCENARIOS:
        # Outbound requests (wire input, tools, history) are compared with no exception.
        diff = _diff_path(golden[name].get("wire"), current[name].get("wire"), name + "/wire")
        assert diff is None, diff
        cur = dict(current[name])
        if isinstance(cur.get("markdown"), str):
            assert MD_2C2A in cur["markdown"]
            cur["markdown"] = cur["markdown"].split(MD_2C2A)[0]
            # WB-44: only the Mode value of the header line may differ (live_openrouter ->
            # unknown_transport); every other Markdown character must still match.
            assert "- **Mode:** `unknown_transport`" in cur["markdown"]
            gold_md = golden[name].get("markdown")
            gold_md = gold_md and _REV_MD.sub(r"\1Rev\2", gold_md)
            if isinstance(gold_md, str):
                cur["markdown"] = _MODE_LINE.sub("- **Mode:** `<mode>`", cur["markdown"])
                golden[name] = dict(golden[name])
                golden[name]["markdown"] = _MODE_LINE.sub("- **Mode:** `<mode>`", gold_md)
        for d in _all_diffs(golden[name], cur, name):
            if d.rsplit("/", 1)[-1] in _SIZE_KEYS:
                was, now = (_at(x, d.split("/", 1)[1]) for x in (golden[name], cur))
                assert abs(now - was) <= max(8, 0.02 * was), d
                continue
            reason = next((r for pat, r in INTENDED_2C2A if pat.search(d)), None)
            assert reason is not None, f"unintended difference at {d}"
            seen.add(reason)
    assert len(seen) == len(INTENDED_2C2A), "an intended deviation is no longer observed"


def test_golden_numbers_are_the_engineering_baseline() -> None:
    """Independent of the refactor: the golden records the textbook wall results."""
    golden = _golden()
    ev = golden["reference_wall"]["export"]["evidence"]
    q = [round(e["si_outputs"]["Q_W"], 2) for e in ev]
    assert q[:2] == [333.33, 400.0]  # reference wall and the h = 2,000 trial
    asym = golden["asymmetric"]["wire"][1]["messages"]
    tool_msgs = [m["content"] for m in asym if m["role"] == "tool"]
    assert any("no condition was assigned there" in c for c in tool_msgs)
    assert all(not errs for s in golden.values() if isinstance(s, dict)
               for errs in [s.get("export_valid", [])])
