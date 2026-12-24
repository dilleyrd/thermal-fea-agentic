"""Evidence-backed assessment: Markdown, CSV table and machine-readable manifest (A18, §8).

Every engineering number in the generated text comes from the manifest: a supplied input, a
stored run measurement, a reference calculation or an application verdict. The optional agent
narrative is published only if

* every number in it matches a manifest value (to its printed precision), and
* it does not claim unqualified success when the application's recommendation is not
  ``supported_within_evaluated_domain`` (decision precedence, §4.5).

Otherwise nothing is written and the refusal lists the offending claims.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from pathlib import Path
from typing import Any

from ..core.errors import ModelError
from .authority import AuthorityError
from .jobs import JobQueue
from .record import _atomic_write_text, new_id, now
from .revision_label import rev_name
from .session import StudySession

_SUCCESS = re.compile(
    r"\b(meets (all|every|the) (requirement|criteri)|satisf(y|ies) (all|every|the) "
    r"(requirement|criteri)|is acceptable|is verified|fully verified|passes all|"
    r"approved|safe to (use|operate)|acceptable for)", re.I)
_QUALIFIED = re.compile(r"\b(not|cannot|unless|except|pending|nominal|unresolved|fails?)\b",
                        re.I)
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _numbers(obj: Any, out: list[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        if math.isfinite(obj):
            out.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _numbers(v, out)
    elif isinstance(obj, str):
        out.extend(float(m) for m in _NUMBER.findall(obj))


def _matches(text_value: str, known: list[float]) -> bool:
    value = float(text_value)
    decimals = len(text_value.split(".")[1].split("e")[0].split("E")[0]) if "." in text_value \
        else 0
    tol = 0.5 * 10 ** (-decimals) if "e" not in text_value.lower() else abs(value) * 1e-3
    candidates = set(known)
    # allow common display conversions of stored SI values (K <-> degC, m <-> mm, W <-> kW)
    for k in known:
        candidates.update({k - 273.15, (k - 273.15) * 9 / 5 + 32, k * 1000.0, k / 1000.0,
                           k * 100.0})
    return any(abs(value - k) <= tol + 1e-12 for k in candidates)


def check_narrative(narrative: str, manifest: dict[str, Any], overall: list[str]
                    ) -> list[str]:
    """Problems that forbid publishing ``narrative`` (empty when it may be published)."""
    problems = []
    known: list[float] = []
    _numbers(manifest, known)
    for m in _NUMBER.finditer(narrative):
        token = m.group(0)
        if re.fullmatch(r"[-+]?\d", token):  # single digits (counts, list markers)
            continue
        if not _matches(token, known):
            problems.append(f"the number {token} does not resolve to stored evidence")
    supported = overall and all(s == "supported_within_evaluated_domain" for s in overall)
    if not supported:
        for sentence in re.split(r"(?<=[.!?])\s+", narrative):
            if _SUCCESS.search(sentence) and not _QUALIFIED.search(sentence):
                problems.append(f"unqualified success claim contradicts the verdict table: "
                                f"{sentence.strip()!r}")
    return problems


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def _figures(session: StudySession, jobs: JobQueue, folder: Path,
             runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic figures; every plotted point is listed with its run id in a CSV."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from .jobs import results_path

    figs: list[dict[str, Any]] = []
    folder.mkdir(parents=True, exist_ok=True)
    for i, search in enumerate(session.record.data["evidence"].get("searches", []) or []):
        fig = Figure(figsize=(6.4, 4.0), dpi=120)
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(1, 1, 1)
        ok = [p for p in search["samples"] if p["ok"]]
        bad = [p for p in search["samples"] if not p["ok"]]
        ax.plot([p["x"] for p in ok], [p["observed"] for p in ok], "o-", label="solved samples")
        if bad:
            lo = min(p["observed"] for p in ok) if ok else search["limit"]
            ax.plot([p["x"] for p in bad], [lo] * len(bad), "x", label="failed samples")
        ax.axhline(search["limit"], linestyle="--", label=f"limit {search['limit']:g}")
        for br in search["brackets"]:
            ax.axvspan(br["feasible"]["x"], br["infeasible"]["x"], alpha=0.3)
        ax.set_xlabel(f"{search['parameter']} [{search['unit']}]")
        ax.set_ylabel(f"observed [{search.get('observed_unit') or 'SI'}]")
        ax.set_title(f"Threshold search: {search.get('scenario')}")
        ax.legend(loc="best", fontsize=8)
        name = f"figure-{i + 1}-threshold"
        fig.savefig(folder / f"{name}.png")
        rows = ["x,observed,ok,run_id,purpose"] + [
            f"{p['x']!r},{p.get('observed', '')!r},{p['ok']},{p.get('run_id')},{p['purpose']}"
            for p in search["samples"]]
        _atomic_write_text(folder / f"{name}.csv", "\n".join(rows) + "\n")
        figs.append({"file": f"{name}.png", "data": f"{name}.csv",
                     "caption": f"{search.get('scenario')}: {search['parameter']} vs observed "
                                "quantity; shaded brackets; each point is a stored run",
                     "runs": [p.get("run_id") for p in search["samples"]]})
    current = [r for r in runs if r.get("state") == "complete" and r.get("basis_physical")
               == session.current_digest(r.get("variant"))]
    if current:
        from .. import api

        run = current[0]
        path = results_path(session.record, run)
        if path is not None:
            name = "figure-temperature"
            fig = api.plot_contour(api.Results(path), path=folder / f"{name}.png")
            del fig
            figs.append({"file": f"{name}.png", "data": None, "runs": [run["run_id"]],
                         "caption": f"Temperature field of run {run['run_id']} "
                                    f"({run.get('label')}), last stored step"})
    return figs


def write_report(
    session: StudySession, jobs: JobQueue, *, title: str, run_ids: list[str] | None = None,
    narrative: str | None = None,
) -> dict[str, Any]:
    """Write ``reports/<id>/`` (assessment.md, requirements.csv, manifest.json)."""
    rec = session.record
    data = rec.data
    runs = [data["runs"][r] for r in (run_ids or list(data["runs"]))
            if r in data["runs"]]
    if run_ids and len(runs) != len(run_ids):
        missing = sorted(set(run_ids) - set(data["runs"]))
        raise ModelError(f"unknown run(s): {', '.join(missing)}")
    current = {None: session.current_digest(None)}
    for name in data["variants"]:
        current[name] = session.current_digest(name)
    latest_verdict: dict[str, dict[str, Any]] = {}
    for v in data["verdicts"]:
        latest_verdict[v["run_id"]] = v
    manifest = {
        "schema": "thermalfea-assessment/1",
        "study_id": data["study_id"],
        "title": title,
        "generated": now(),
        "objective": data["objective"]["current"],
        "model_revision": session.revision(),
        "baseline_model_hash": data["baseline"]["model_hash"],
        "methods": data["methods_used"],
        "assumptions": [a for p in data["proposals"].values() if p["status"] == "applied"
                        for a in p.get("assumptions", [])],
        "decisions": [{k: d.get(k) for k in ("id", "question", "status", "answer")}
                      for d in data["decisions"].values()],
        "runs": [],
        "dispositions": data["dispositions"],
    }
    overall_status: list[str] = []
    rows_csv: list[dict[str, Any]] = []
    for run in runs:
        rid = run["run_id"]
        stale = run.get("basis_physical") != current.get(run.get("variant"))
        verdict = latest_verdict.get(rid)
        evidence = data["evidence"].get(rid, {})
        entry = {
            "run_id": rid, "label": run.get("label"), "variant": run.get("variant"),
            "state": run.get("state"), "case_model_hash": run.get("case_hash"),
            "revision": run.get("revision"), "mesh": run.get("mesh"),
            "status": "historical" if stale else "current",
            "error": run.get("error") or run.get("reason"),
            "findings": evidence.get("findings"), "references": evidence.get("references"),
            "verdict": verdict,
        }
        manifest["runs"].append(entry)
        if verdict:
            overall_status.append("historical" if stale else verdict["overall"]["status"])
            for row in verdict["rows"]:
                rows_csv.append({"run_id": rid, "label": run.get("label"),
                                 "status_of_evidence": entry["status"], **{
                                     k: row.get(k) for k in ("requirement", "operator", "limit",
                                                             "unit", "observed", "margin",
                                                             "uncertainty", "status", "note")}})
    if narrative:
        problems = check_narrative(narrative, manifest, overall_status)
        if problems:
            rec.event("report_refused", title=title, problems=problems)
            raise AuthorityError("report_contradicts_evidence",
                                 "the report was not published: " + "; ".join(problems),
                                 problems=problems)
        manifest["narrative"] = narrative
    # ------------------------------------------------------------------ markdown
    md = [f"# {title}", "",
          f"Study `{data['study_id']}` · model {rev_name(session.revision())} · "
          f"baseline `{data['baseline']['model_hash']}`", ""]
    obj = data["objective"]["current"]
    md += ["## Objective", "", (obj or {}).get("question", "_not recorded_"), ""]
    if obj and obj.get("facts"):
        md += ["| Fact | Kind |", "|---|---|"] + [
            f"| {f.get('text')} | {f.get('kind')} |" for f in obj["facts"]] + [""]
    md += ["## Assumptions", ""]
    md += [f"- {a.get('subject')}: {_fmt(a.get('value', ''))} ({a.get('source')})"
           for a in manifest["assumptions"]] or ["- none recorded"]
    md += ["", "## Methods", ""]
    md += [f"- {m.get('kind')} {m.get('id') or m.get('name')} v{m.get('version')} "
           f"(sha {m.get('sha')})" for m in data["methods_used"]] or ["- none recorded"]
    md += ["", "## Runs", "", "| Run | Label | State | Evidence | Mesh |", "|---|---|---|---|---|"]
    for e in manifest["runs"]:
        mesh = e["mesh"] or {}
        md.append(f"| `{e['run_id']}` | {e['label']} | {e['state']} | {e['status']} | "
                  f"{mesh.get('nodes', '—')} nodes |")
    md += ["", "Failed, cancelled and timed-out runs are listed and never used as evidence.", ""]
    md += ["## Requirements", ""]
    if rows_csv:
        md += ["| Run | Requirement | Limit | Observed | Margin | Status |",
               "|---|---|---|---|---|---|"]
        for r in rows_csv:
            md.append(f"| `{r['run_id']}` | {r['requirement']} | {r['operator']} "
                      f"{_fmt(r['limit'])} {r['unit'] or ''} | {_fmt(r['observed'])} | "
                      f"{_fmt(r['margin'])} | {r['status']}{' · ' + r['note'] if r['note'] else ''}"
                      " |")
    else:
        md.append("_No requirement has been evaluated._")
    md += ["", "## Verification findings", ""]
    for e in manifest["runs"]:
        for f in (e["findings"] or []):
            md.append(f"- `{e['run_id']}` {f['category']}: {f['test']} — **{f['status']}** "
                      f"({f['criterion']}; observed {_fmt(f['observed'])})")
        for ref in (e["references"] or []):
            for f in ref["findings"]:
                obs = f["observed"]
                md.append(f"- `{e['run_id']}` reference {ref['method']}: {f['test']} — "
                          f"**{f['status']}** (solved {_fmt(obs['value'])}, reference "
                          f"{_fmt(obs['reference'])} {f['unit']}; {f['criterion']})")
    md += ["", "## Conclusion", ""]
    if not overall_status:
        md.append("Insufficient evidence: no requirement has been evaluated.")
    for e in manifest["runs"]:
        if e["verdict"]:
            o = e["verdict"]["overall"]
            md.append(f"- `{e['run_id']}` ({e['label']}): **{o['status'].replace('_', ' ')}**"
                      + (f"; violated: {', '.join(o['violated'])}" if o["violated"] else "")
                      + (f"; blockers: {', '.join(o['blockers'])}" if o["blockers"] else "")
                      + (" — evidence is historical for the current model"
                         if e["status"] == "historical" else ""))
    md += ["", "Engineering acceptance is reserved for the responsible analyst.", ""]
    if narrative:
        md += ["## Analyst-facing narrative (checked against the evidence)", "", narrative, ""]
    md += ["## Limitations", "",
           "- Numbers are model predictions within the stated idealization and inputs.",
           "- Quasi-steady streams carry no fluid transport delay or storage.", ""]
    rid = new_id("report")
    folder = rec.root / "reports" / rid
    try:
        figs = _figures(session, jobs, folder, runs)
    except Exception as exc:  # a figure must never block the evidence report
        figs = [{"error": f"figure rendering failed: {exc}"}]
    manifest["figures"] = figs
    if figs:
        md += ["## Figures", ""]
        for f in figs:
            if f.get("file"):
                md += [f"![{f['caption']}]({f['file']})", "",
                       f"*{f['caption']}*" + (f" Data: `{f['data']}`." if f.get("data") else ""),
                       ""]
    _atomic_write_text(folder / "assessment.md", "\n".join(md))
    buf = io.StringIO()
    fields = ["run_id", "label", "status_of_evidence", "requirement", "operator", "limit", "unit",
              "observed", "margin", "uncertainty", "status", "note"]
    writer = csv.DictWriter(buf, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows_csv)
    _atomic_write_text(folder / "requirements.csv", buf.getvalue())
    _atomic_write_text(folder / "manifest.json",
                       json.dumps(manifest, indent=1, sort_keys=True, default=str))
    with rec.update() as d:
        d["reports"].append({"id": rid, "title": title, "time": now(),
                             "path": str(Path("reports") / rid)})
    return {"report_id": rid, "files": [str(folder / n) for n in (
        "assessment.md", "requirements.csv", "manifest.json")], "overall": overall_status,
        "solves": 0}
