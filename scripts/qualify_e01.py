"""E01 check, run inside a freshly installed environment (see docs/qualification/E01.md).

Usage: ``python scripts/qualify_e01.py OUT_DIR [--expect-agent]``. Prints one JSON line.

Checks: the conventional application opens, edits, solves and exports a model offline; no
network module is imported by a model open or solve; the agent provider reports whether its
optional package is installed; the desktop builds with the Study workspace; the MCP server
starts, negotiates and lists tools.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    expect_agent = "--expect-agent" in sys.argv
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("MPLBACKEND", "Agg")
    result: dict = {"python": sys.executable}
    import thermalfea
    from thermalfea import api
    from thermalfea.core.functions import Constant

    result["thermalfea"] = str(Path(thermalfea.__file__).parent)
    example = Path(thermalfea.__file__).parent / "gui" / "examples"
    model_path = sorted(example.glob("*.tfea"))[0]
    model = api.load(model_path)
    if model.bcs and hasattr(model.bcs[0], "T"):
        model.bcs[0].T = Constant(float(model.bcs[0].T(0.0)) + 1.0)  # an edit
    built = api.build(model)
    res = api.solve(model, api.mesh(model, built), built=built, path=out / "e01.tfea.h5")
    api.export_csv(res, out / "e01.csv")
    result["conventional"] = {"model": model_path.name, "steps": int(res.n_steps),
                              "csv": (out / "e01.csv").is_file()}
    result["network_modules_loaded"] = sorted(
        m for m in ("anthropic", "httpx", "httpx2", "requests", "urllib3") if m in sys.modules)
    from thermalfea.agent.providers import AnthropicProvider

    ok, why = AnthropicProvider().available()
    try:
        import anthropic  # noqa: F401
        has_pkg = True
    except ImportError:
        has_pkg = False
    result["agent_extra_installed"] = has_pkg
    result["provider_available"] = ok
    result["provider_message"] = why
    from PySide6.QtCore import QSettings

    from thermalfea.gui.app import build_application, create_app

    create_app([])
    ctx = build_application(QSettings(str(out / "s.ini"), QSettings.Format.IniFormat),
                            threaded=False, install_hook=False)
    result["desktop_study_menu"] = hasattr(ctx.study, "menu")
    ctx.shutdown()
    proc = subprocess.Popen([sys.executable, "-m", "thermalfea.agent.mcp_server", "--new",
                             str(out / "e01.tfstudy")], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "e01", "version": "1"}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    stdout, _ = proc.communicate("\n".join(json.dumps(m) for m in msgs) + "\n", timeout=60)
    lines = [json.loads(x) for x in stdout.splitlines() if x.strip()]
    result["mcp"] = {"protocol": lines[0]["result"]["protocolVersion"],
                     "tools": len(lines[1]["result"]["tools"])}
    result["pass"] = (result["conventional"]["csv"] and not result["network_modules_loaded"]
                      and result["desktop_study_menu"] and result["mcp"]["tools"] > 20
                      and has_pkg == expect_agent)
    print(json.dumps(result))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
