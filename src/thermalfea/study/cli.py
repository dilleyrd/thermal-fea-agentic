"""``thermalfea-study``: analyst actions on a study from a terminal (channel ``cli``).

For headless work: the analyst reviews and approves proposals, answers decisions, grants a
bounded study envelope, edits limits, stops or resumes. These actions are deliberately not
MCP tools, so an agent cannot perform them.
"""

from __future__ import annotations

import argparse
import json
import sys

from ..core.errors import ThermalFEAError
from . import analyst, authority, open_study


def _print(obj: object) -> None:
    sys.stdout.write(json.dumps(obj, indent=1, default=str) + "\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="thermalfea-study", description=__doc__.splitlines()[0])
    p.add_argument("study")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("proposals")
    sub.add_parser("decisions")
    a = sub.add_parser("approve")
    a.add_argument("proposal")
    a.add_argument("--note", default="")
    d = sub.add_parser("decline")
    d.add_argument("proposal")
    d.add_argument("--reason", default="")
    ans = sub.add_parser("answer")
    ans.add_argument("decision")
    g = ans.add_mutually_exclusive_group(required=True)
    g.add_argument("--candidate")
    g.add_argument("--text")
    g.add_argument("--tags", help="comma-separated geometry entity tags (dim 1)")
    e = sub.add_parser("envelope")
    e.add_argument("--param", action="append", required=True,
                   help="NAME=MIN:MAX (in the parameter's declared unit)")
    e.add_argument("--max-solves", type=int, required=True)
    e.add_argument("--purpose", default="")
    lim = sub.add_parser("limits")
    lim.add_argument("--set", action="append", default=[], help="KEY=VALUE")
    sub.add_parser("confirm")
    sub.add_parser("stop")
    sub.add_parser("resume")
    wb = sub.add_parser("export-workbench", help="Export or serve a read-only Workbench snapshot")
    wb.add_argument("--out", help="Write JSON snapshot to this file")
    wb.add_argument("--serve", action="store_true", help="Serve the read-only viewer on 127.0.0.1")
    wb.add_argument("--port", type=int, default=8765, help="Localhost port (default: 8765)")
    wb.add_argument("--no-open", action="store_true", help="Do not auto-open the browser")
    args = p.parse_args(argv)
    if args.cmd == "export-workbench":
        from . import workbench

        wb_argv = ["--study", args.study, "--port", str(args.port)]
        if args.out:
            wb_argv += ["--out", args.out]
        if args.serve:
            wb_argv.append("--serve")
        if args.no_open:
            wb_argv.append("--no-open")
        return workbench.main(wb_argv)
    study = open_study(args.study, actor="analyst", client="cli")
    try:
        s = study.session
        if args.cmd == "status":
            _print(study.call("get_study_status"))
        elif args.cmd == "proposals":
            _print([{k: v.get(k) for k in ("id", "title", "status", "changes", "targets",
                                            "authority")} | {"needs": s.requirement(v)}
                    for v in study.record.data["proposals"].values()])
        elif args.cmd == "decisions":
            _print(list(study.record.data["decisions"].values()))
        elif args.cmd == "approve":
            _print(analyst.approve(s, args.proposal, channel="cli", note=args.note))
        elif args.cmd == "decline":
            _print(analyst.decline(s, args.proposal, channel="cli", reason=args.reason))
        elif args.cmd == "answer":
            kw: dict = {}
            if args.candidate:
                kw["candidate"] = args.candidate
            elif args.text:
                kw["text"] = args.text
            else:
                kw["picked"] = {"dim": 1, "tags": [int(t) for t in args.tags.split(",")]}
            _print(analyst.answer_decision(s, args.decision, channel="cli", **kw))
        elif args.cmd == "envelope":
            params = {}
            for item in args.param:
                name, _, rng = item.partition("=")
                lo, _, hi = rng.partition(":")
                params[name] = {"min": float(lo), "max": float(hi)}
            _print(analyst.grant_envelope(s, channel="cli", parameters=params,
                                          max_solves=args.max_solves, purpose=args.purpose))
        elif args.cmd == "limits":
            vals = {k: float(v) for k, _, v in (i.partition("=") for i in args.set)}
            _print(analyst.set_limits(s, vals, channel="cli") if vals
                   else authority.budget_state(study.record))
        elif args.cmd == "confirm":
            analyst.confirm_model(s, channel="cli")
            _print({"status": "confirmed"})
        elif args.cmd == "stop":
            _print({"cancelled": analyst.stop(s, study.jobs, channel="cli")})
        elif args.cmd == "resume":
            analyst.resume(s, channel="cli")
            _print({"status": "resumed"})
    except ThermalFEAError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    finally:
        study.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
