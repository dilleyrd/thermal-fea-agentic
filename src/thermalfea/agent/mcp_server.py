"""Local Model Context Protocol server for ThermalFEA studies (A02, A04, A22, §5).

Transport: stdio, newline-delimited JSON-RPC 2.0, stdlib only. Protocol revisions
``2025-06-18`` (preferred), ``2025-03-26`` and ``2024-11-05`` are negotiated in ``initialize``:
a supported requested revision is echoed, otherwise the server answers with its preferred one
and the client decides whether to continue.

Modes
-----
``--study PATH``          headless: the server is the study's single writer (lock file).
``--study PATH --attach`` attached: every call is forwarded to the open desktop through its
                          loopback bridge (127.0.0.1, per-session token in ``bridge.json``),
                          so the desktop document stays the one authoritative model.
``--study PATH --copy``   isolated copy: a desktop or another process holds the study; work
                          on a copy, never presented as committed to the original.
``--new PATH --title T``  create a new study and serve it headlessly.

The tools are exactly :data:`thermalfea.study.tools.REGISTRY`. There is no shell, no file
access beyond the study folder and no arbitrary code execution. If the client declares the
``elicitation`` capability, the extra tool ``request_analyst_approval`` asks the *human*
through the client's UI; only an explicit human "accept" with ``approve: true`` is recorded
(channel ``elicitation``). A model writing "approved" in text authorizes nothing.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import socket
import sys
from pathlib import Path
from typing import IO, Any

from .. import __name__ as _pkg  # noqa: F401
from ..study import authority, open_study
from ..study.tools import REGISTRY, ToolContext, call

SUPPORTED = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "thermalfea", "title": "ThermalFEA studies", "version": "0.2.0"}
INSTRUCTIONS = (
    "ThermalFEA thermal finite-element studies. Working rules: (1) Start with "
    "get_study_status; record the objective with set_objective. (2) Every value needs a unit. "
    "(3) When several targets are plausible, never guess and do not ask only in prose: call "
    "the change tool with the parts (e.g. propose_contact_change with 'between') so "
    "ThermalFEA opens a decision the analyst answers by pointing, or use ask_analyst; then "
    "poll get_decision and repeat the request with decision_id. (4) Proposals that need the "
    "analyst stay pending until the analyst approves them in ThermalFEA (or through "
    "request_analyst_approval when your client supports elicitation); you cannot approve. "
    "(5) Numerical verdicts come only from the application: verify every solved answer with "
    "check_reference when a reference applies (series_slabs, counterflow_entu) and with "
    "verify_run / evaluate_requirements; hand calculations are explanations, not verdicts. "
    "(6) For a threshold, call threshold_search; if it returns a decision for a study "
    "envelope, wait for the analyst (get_decision) and call it again. (7) Ask "
    "check_capability before answering whether the model can compute something. Cite runs.")
log = logging.getLogger(__name__)


class Backend:
    """Executes tool calls: locally on a study or remotely through the desktop bridge."""

    def tools(self) -> list[dict[str, Any]]:
        return [t.spec() for t in sorted(REGISTRY.values(), key=lambda t: t.name)]

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def approve_via_elicitation(self, proposal_id: str, note: str) -> dict[str, Any]:
        raise NotImplementedError

    def proposal(self, proposal_id: str) -> dict[str, Any]:
        return self.call("get_proposal", {"proposal_id": proposal_id})


class LocalBackend(Backend):
    def __init__(self, study: Any) -> None:
        self.study = study
        self.ctx: ToolContext = study.context

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return call(self.ctx, name, args)

    def approve_via_elicitation(self, proposal_id: str, note: str) -> dict[str, Any]:
        from ..study import analyst

        return analyst.approve(self.study.session, proposal_id, channel="elicitation",
                               note=note)


class BridgeBackend(Backend):
    """Forward calls to the desktop (one JSON line per request, token authenticated)."""

    def __init__(self, info: dict[str, Any]) -> None:
        self.info = info
        self.sock = socket.create_connection(("127.0.0.1", int(info["port"])), timeout=600)
        self.file = self.sock.makefile("rwb")
        self._n = 0
        hello = self._send({"op": "hello", "token": info["token"]})
        if hello.get("status") != "ok":
            raise RuntimeError(f"desktop refused the connection: {hello.get('message')}")

    def _send(self, msg: dict[str, Any]) -> dict[str, Any]:
        self._n += 1
        msg["id"] = self._n
        self.file.write((json.dumps(msg) + "\n").encode("utf-8"))
        self.file.flush()
        line = self.file.readline()
        if not line:
            return {"status": "error", "code": "bridge_closed",
                    "message": "the desktop closed the connection"}
        return json.loads(line)

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        return self._send({"op": "call", "tool": name, "args": args})

    def approve_via_elicitation(self, proposal_id: str, note: str) -> dict[str, Any]:
        return self._send({"op": "elicited_approval", "proposal_id": proposal_id,
                           "note": note})


def _result(out: dict[str, Any]) -> dict[str, Any]:
    is_error = out.get("status") in ("error",)
    return {"content": [{"type": "text", "text": json.dumps(out, default=str)}],
            "structuredContent": json.loads(json.dumps(out, default=str)),
            "isError": is_error}


APPROVAL_TOOL = {
    "name": "request_analyst_approval",
    "title": "Ask the analyst to approve a proposal",
    "description": ("Show one pending proposal to the human analyst through the client's "
                    "own form and record their decision. Only the human can approve."),
    "inputSchema": {"type": "object", "properties": {"proposal_id": {"type": "string"}},
                    "required": ["proposal_id"], "additionalProperties": False},
}


class Server:
    def __init__(self, backend: Backend, reader: IO[str], writer: IO[str]) -> None:
        self.backend = backend
        self.reader = reader
        self.writer = writer
        self.client_caps: dict[str, Any] = {}
        self.protocol: str | None = None
        self._pending: list[dict[str, Any]] = []
        self._next = 0

    # ---------------------------------------------------------------- io
    def _write(self, msg: dict[str, Any]) -> None:
        self.writer.write(json.dumps(msg, separators=(",", ":")) + "\n")
        self.writer.flush()

    def _read(self) -> dict[str, Any] | None:
        if self._pending:
            return self._pending.pop(0)
        while True:
            line = self.reader.readline()
            if not line:
                return None
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line)
            except ValueError:
                self._write({"jsonrpc": "2.0", "id": None,
                             "error": {"code": -32700, "message": "parse error"}})

    def _request_client(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        """Send a server->client request and wait for its response (buffering other input)."""
        self._next += 1
        rid = f"srv-{self._next}"
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            line = self.reader.readline()
            if not line:
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == rid and "method" not in msg:
                return msg
            self._pending.append(msg)

    # ------------------------------------------------------------- serve
    def serve(self) -> None:
        while True:
            msg = self._read()
            if msg is None:
                return
            if "method" not in msg:
                continue  # a stray response
            try:
                self._handle(msg)
            except Exception as exc:  # noqa: BLE001 (never crash the session)
                log.exception("request failed")
                if "id" in msg:
                    self._write({"jsonrpc": "2.0", "id": msg["id"],
                                 "error": {"code": -32603, "message": f"internal error: {exc}"}})

    def _handle(self, msg: dict[str, Any]) -> None:
        method, mid = msg["method"], msg.get("id")
        params = msg.get("params") or {}
        if mid is None:  # notification
            return
        if method == "initialize":
            requested = params.get("protocolVersion")
            self.protocol = requested if requested in SUPPORTED else SUPPORTED[0]
            self.client_caps = params.get("capabilities") or {}
            result = {"protocolVersion": self.protocol,
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            tools = self.backend.tools()
            for t in tools:
                t["annotations"] = {"readOnlyHint": t.pop("access") == "read"}
            if "elicitation" in self.client_caps:
                tools.append(dict(APPROVAL_TOOL))
            result = {"tools": tools}
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == APPROVAL_TOOL["name"]:
                result = _result(self._elicit_approval(args))
            else:
                result = _result(self.backend.call(str(name), args))
        else:
            self._write({"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32601, "message": f"method not found: {method}"}})
            return
        self._write({"jsonrpc": "2.0", "id": mid, "result": result})

    def _elicit_approval(self, args: dict[str, Any]) -> dict[str, Any]:
        if "elicitation" not in self.client_caps:
            return {"status": "refused", "code": "elicitation_unsupported", "committed": False}
        pid = args.get("proposal_id")
        view = self.backend.proposal(str(pid))
        prop = view.get("proposal")
        if not prop:
            return view
        if prop["status"] != "proposed":
            return {"status": "refused", "code": "proposal_not_open", "committed": False,
                    "message": f"the proposal is {prop['status']}"}
        lines = [f"ThermalFEA asks you to approve: {prop['title']}", ""]
        lines += [f"- {c}" for c in prop.get("changes", [])][:20]
        for t in prop.get("targets", [])[:4]:
            area = (t.get("physical_area") or {}).get("value")
            lines.append(f"Target: {t.get('selection') or t.get('contact') or t.get('load')}"
                         + (f", area {area:.6g} m^2" if isinstance(area, (int, float)) else "")
                         + (f", owners {', '.join(t.get('owners', []))}" if t.get("owners")
                            else ""))
        lines.append(f"Applying needs: {prop['needs'].get('needs', '')}")
        reply = self._request_client("elicitation/create", {
            "message": "\n".join(lines),
            "requestedSchema": {"type": "object", "properties": {
                "approve": {"type": "boolean", "title": "Approve this change",
                            "description": "Only you can approve; the assistant cannot."},
                "note": {"type": "string", "title": "Note (optional)"}},
                "required": ["approve"]},
        })
        if reply is None or "result" not in reply:
            return {"status": "refused", "code": "no_human_answer", "committed": False}
        res = reply["result"]
        content = res.get("content") or {}
        if res.get("action") == "accept" and content.get("approve") is False:
            return {"status": "declined_by_analyst", "committed": False, "action": "accept",
                    "message": "the analyst answered the form and did not approve"}
        if res.get("action") != "accept" or content.get("approve") is not True:
            return {"status": "not_approved_in_client", "committed": False,
                    "action": res.get("action"),
                    "message": ("the client did not return an approval (declined, cancelled or "
                                "not interactive); the proposal is still pending and the "
                                "analyst can approve it in ThermalFEA")}
        return self.backend.approve_via_elicitation(str(pid), str(content.get("note", "")))


def bridge_info(study_path: Path) -> dict[str, Any] | None:
    path = study_path / "bridge.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def build_backend(args: argparse.Namespace) -> tuple[Backend, Any]:
    if args.new:
        study = open_study(args.new, create=True, title=args.title or "Untitled study",
                           client="mcp")
        study.record.acquire_writer(f"mcp-{id(study)}")
        return LocalBackend(study), study
    path = Path(args.study)
    if args.attach:
        info = bridge_info(path)
        if info is None:
            raise SystemExit("no desktop is attached to this study (open it in ThermalFEA and "
                             "enable 'Allow external assistants')")
        return BridgeBackend(info), None
    if args.copy:
        dst = Path(args.copy)
        shutil.copytree(path, dst, ignore=shutil.ignore_patterns("writer.lock", "bridge.json"))
        study = open_study(dst, client="mcp")
        with study.record.update() as data:
            data["replay"]["source_study"] = str(path)
            data["title"] = data["title"] + " (isolated copy)"
        path = dst
    else:
        study = open_study(path, client="mcp")
    holder = f"mcp-{id(study)}"
    if not study.record.acquire_writer(holder):
        study.close()
        raise SystemExit("another program (the desktop?) holds this study; use --attach to "
                         "work through it or --copy to work on an isolated copy")
    for s_ in study.session.reconcile_interrupted():  # a previous server was interrupted
        log.warning("reconciled interrupted operation %s (%s): %s",
                    s_["operation_id"], s_["tool"], s_["action"])
    return LocalBackend(study), study


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="thermalfea-mcp", description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--study", help="study folder (*.tfstudy)")
    group.add_argument("--new", help="create a study folder and serve it")
    parser.add_argument("--title", help="title of a new study")
    parser.add_argument("--attach", action="store_true", help="work through the open desktop")
    parser.add_argument("--copy", help="work on an isolated copy at this folder")
    parser.add_argument("--log", help="log file (stdout is the protocol channel)")
    args = parser.parse_args(argv)
    logging.basicConfig(filename=args.log, level=logging.INFO) if args.log else None
    backend, study = build_backend(args)
    stdin = sys.stdin
    stdout = sys.stdout
    sys.stdout = sys.stderr  # nothing else may write to the protocol channel
    try:
        Server(backend, stdin, stdout).serve()
    finally:
        if study is not None:
            study.record.release_writer(f"mcp-{id(study)}")
            study.close()
    return 0


__all__ = ["Server", "SUPPORTED", "main"]
_ = authority

if __name__ == "__main__":
    sys.exit(main())
