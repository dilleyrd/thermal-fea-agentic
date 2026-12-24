"""Study workspace: the desktop's integrated study, conversation and analyst controls (§5.1).

Threads
-------
* GUI thread: widgets, the :class:`Document` (single authoritative writer) and every analyst
  action (approve, decline, answer, stop, dispositions).
* Agent thread (a Python thread): the lead-agent loop and provider calls, so the window stays
  responsive.
* gmsh thread (the application's :class:`SerialWorker`): every tool call, so geometry work
  never runs concurrently with the window's own builds and meshes.
* Worker processes: solves (:mod:`thermalfea.study.jobs`).

Document reads and commits requested from the gmsh thread are marshalled to the GUI thread
with a blocking queued call; the GUI thread itself never waits on a tool, so no deadlock is
possible. Agent commits go through :meth:`Document.edit` and remain undoable; manual edits
and undo are journaled in the study and invalidate open proposals (A32).
"""

from __future__ import annotations

import copy
import json
import logging
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from thermalfea.core.errors import ThermalFEAError
from thermalfea.gui.document import Document
from thermalfea.gui.main_window import MainWindow
from thermalfea.gui.study_views import StudyDock
from thermalfea.model.serialize import from_json, to_json
from thermalfea.study import Study, analyst, authority, open_study
from thermalfea.study.record import SUFFIX
from thermalfea.study.session import ConflictError
from thermalfea.study.tools import call as call_tool

from ..study.revision_label import rev_name

_log = logging.getLogger(__name__)

EXAMPLES = [
    "Two 10 mm thick slabs have a common 100 mm by 100 mm contact face. Both conductivities "
    "are 10 W/(m·K). Hold the outside faces at 400 K and 300 K. Insulate the other edges. Use "
    "a contact conductance of 1,000 W/(m²·K). Show me your model before solving, then check "
    "the heat flow and temperature discontinuity.",
    "Use the reference 2 m copper oil cooler. Show me where cooling water touches the tube.",
    "On this closure, reduce the joint conductance to one tenth of its original value. Show "
    "me exactly what you intend to change first.",
    "Find the highest demonstrated oil flow that meets 325 K at the oil outlet between 0.001 "
    "and 0.004 kg/s. Hold cooling water at 0.003 kg/s.",
    "Show me which inputs, model version and results support your recommendation.",
]

DATA_SCOPE = (
    "When you use a remote assistant, ThermalFEA sends your messages, the context you attach "
    "and compact tool results (part names, dimensions, materials, loads, physical areas, "
    "requirement values and run summaries). It never sends meshes, result files, file "
    "paths or credentials. Nothing is sent until you authorize it for this study."
)


class _GuiCaller(QObject):
    """Runs a callable in the GUI thread and waits for it (from any other thread)."""

    _invoke = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._ident = threading.get_ident()  # constructed in the GUI thread
        self._invoke.connect(self._run, Qt.ConnectionType.BlockingQueuedConnection)

    @Slot(object)
    def _run(self, box: list[Any]) -> None:
        fn = box[0]
        try:
            box[1] = fn()
        except BaseException as exc:  # noqa: BLE001 (re-raised in the caller's thread)
            box[2] = exc

    def __call__(self, fn: Callable[[], Any]) -> Any:
        if threading.get_ident() == self._ident:
            return fn()
        box: list[Any] = [fn, None, None]
        self._invoke.emit(box)
        if box[2] is not None:
            raise box[2]
        return box[1]


class _Job(QObject):
    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__()
        self.fn = fn
        self.done = threading.Event()
        self.result: Any = None
        self.exc: BaseException | None = None

    @Slot()
    def run(self) -> None:
        try:
            self.result = self.fn()
        except BaseException as exc:  # noqa: BLE001
            self.exc = exc
        finally:
            self.done.set()


def run_on_worker(worker: Any, fn: Callable[[], Any], timeout_s: float = 600.0) -> Any:
    """Run ``fn`` on a :class:`SerialWorker`'s thread from a non-GUI thread and wait."""
    from PySide6.QtCore import QMetaObject

    job = _Job(fn)
    job.moveToThread(worker._thread)  # noqa: SLF001 (the gmsh thread of this process)
    QMetaObject.invokeMethod(job, "run", Qt.ConnectionType.QueuedConnection)
    if not job.done.wait(timeout_s):
        raise TimeoutError("the geometry thread did not finish the operation in time")
    if job.exc is not None:
        raise job.exc
    return job.result


class DocumentStore:
    """:class:`ModelStore` over the desktop :class:`Document` (the single writer)."""

    def __init__(self, document: Document, gui: _GuiCaller) -> None:
        self.document = document
        self.gui = gui
        self.listeners: list[Callable[[dict[str, Any], dict[str, Any], str, str], None]] = []
        self._committing = False
        self._last = to_json(document.model)
        self._history: list[dict[str, Any]] = []
        self._generation = document.generation
        self.on_replaced: Callable[[], None] | None = None
        document.model_changed.connect(self._on_changed)

    def read(self) -> tuple[dict[str, Any], int]:
        return self.gui(lambda: (copy.deepcopy(to_json(self.document.model)),
                                 self.document.revision))

    def commit(self, expected_revision: int, model_json: dict[str, Any], description: str
               ) -> int:
        def do() -> int:
            if self.document.revision != expected_revision:
                raise ConflictError(
                    f"stale revision: expected {rev_name(expected_revision)}, the document is at "
                    f"{rev_name(self.document.revision)}",
                    expected=expected_revision, actual=self.document.revision)
            fresh = from_json(copy.deepcopy(model_json))

            def mutate(m: Any) -> None:
                m.__dict__.update(vars(fresh))

            before = to_json(self.document.model)
            self._committing = True
            try:
                self.document.edit(f"Study: {description}", mutate)
            finally:
                self._committing = False
            self._history.append(before)
            self._last = to_json(self.document.model)
            return self.document.revision

        return self.gui(do)

    def _on_changed(self) -> None:
        doc = self.document
        if doc.generation != self._generation:
            self._generation = doc.generation
            self._last = to_json(doc.model)
            if self.on_replaced is not None:
                self.on_replaced()
            return
        after = to_json(doc.model)
        if self._committing:
            self._last = after
            return
        before, self._last = self._last, after
        # QUndoStack applies the snapshot before moving its index, so recognise an undo by
        # its effect: the model returns to the state before the latest change
        if self._history and after == self._history[-1]:
            self._history.pop()
            kind, text = "undo", "Undo"
        else:
            self._history.append(before)
            kind = "manual"
            index = doc.undo_stack.index()
            text = doc.undo_stack.text(index) if index > 0 else ""
            cmd = doc.undo_stack.command(doc.undo_stack.count() - 1)
            text = (cmd.text() if cmd is not None else text) or "manual edit"
        for listener in list(self.listeners):
            listener(before, after, text or "manual edit", kind)

    def detach(self) -> None:
        try:
            self.document.model_changed.disconnect(self._on_changed)
        except (RuntimeError, TypeError):
            pass


class AssistantDialog(QDialog):
    """Provider choice and per-study authorization of remote use (A03, A23)."""

    def __init__(self, parent: QWidget | None, provider: str | None, model: str | None,
                 authorized: bool, available: str) -> None:
        super().__init__(parent)
        self.setWindowTitle("Assistant settings")
        form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItem("No assistant (the study works without one)", "none")
        self.provider.addItem("Anthropic Claude (remote)", "anthropic")
        self.provider.setCurrentIndex(1 if provider == "anthropic" else 0)
        self.model = QLineEdit(model or "claude-opus-5-5")
        self.authorize = QCheckBox("Authorize sending this study's data to the assistant")
        self.authorize.setChecked(authorized)
        scope = QLabel(DATA_SCOPE)
        scope.setWordWrap(True)
        status = QLabel(available)
        status.setWordWrap(True)
        form.addRow("Assistant", self.provider)
        form.addRow("Model", self.model)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(scope)
        layout.addWidget(self.authorize)
        layout.addWidget(status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class StudyController(QObject):
    """Wires a study, its agent and the analyst controls to the desktop document.

    Parameters
    ----------
    window, document, view
        The application's window, document and viewport.
    gmsh_worker : callable
        Returns the application's gmsh :class:`SerialWorker` (``None`` when not threaded:
        tools then run inline in the GUI thread, as in tests).
    settings : QSettings, optional
    """

    agent_event = Signal(str, object)
    _agent_finished = Signal(object)

    def __init__(self, window: MainWindow, document: Document, view: Any,
                 gmsh_worker: Callable[[], Any] | None = None,
                 settings: QSettings | None = None) -> None:
        super().__init__(window)
        self.window = window
        self.document = document
        self.view = view
        self._gmsh_worker = gmsh_worker or (lambda: None)
        self.settings = settings
        self.gui = _GuiCaller()
        self.study: Study | None = None
        self.store: DocumentStore | None = None
        self.orchestrator: Any = None
        self.provider_factory: Callable[[str, str], Any] | None = None
        self.selection: dict[str, Any] | None = None
        self._agent_thread: threading.Thread | None = None
        self.cost_cap_usd: float | None = None
        self.bridge: BridgeServer | None = None
        self.dock_widget = StudyDock()
        self.dock = QDockWidget("Study", window)
        self.dock.setObjectName("dock.study")
        self.dock.setWidget(self.dock_widget)
        self.open_run_command: Callable[[Path], Any] = self._spawn_viewer
        self.build_geometry: Callable[[], None] | None = None
        self.open_url: Callable[[Any], Any] = QDesktopServices.openUrl
        self.side_overlay: list[Any] = []
        self._wire()
        self._timer = QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._poll)
        self.refresh()

    # ---------------------------------------------------------------- wiring
    def _wire(self) -> None:
        d = self.dock_widget
        d.send_requested.connect(self.send)
        d.stop_requested.connect(self.stop)
        d.resume_requested.connect(self.resume)
        d.approve_requested.connect(self.approve)
        d.decline_requested.connect(self.decline)
        d.locate_requested.connect(self.locate)
        d.answer_requested.connect(self.answer)
        d.cancel_run_requested.connect(self.cancel_run)
        d.open_run_requested.connect(self.open_run)
        d.verify_run_requested.connect(self.verify_run)
        d.write_report_requested.connect(self.write_report)
        d.open_report_requested.connect(self.open_report)
        d.confirm_model_requested.connect(self.confirm_model)
        d.disposition_requested.connect(self.record_disposition)
        d.assistant_settings_requested.connect(self.assistant_settings)
        self.agent_event.connect(self._on_agent_event, Qt.ConnectionType.QueuedConnection)
        self._agent_finished.connect(self._on_agent_finished,
                                     Qt.ConnectionType.QueuedConnection)
        sel = getattr(self.view, "selection_changed", None)
        if sel is not None:
            sel.connect(self._on_selection)

    def install_menu(self) -> None:
        menu = self.window.menuBar().addMenu("&Study")
        self.menu = menu
        for text, slot in (("&New study…", self.new_study_dialog),
                           ("&Open study…", self.open_study_dialog),
                           ("Work on a &copy…", self.copy_study_dialog),
                           ("&Close study", self.close_study),
                           (None, None),
                           ("Assistant &settings…", self.assistant_settings),
                           ("Study &limits…", self.limits_dialog),
                           ("Allow e&xternal assistants to attach", "bridge"),
                           (None, None),
                           ("&Inspect saved results", self.inspect_saved),
                           ("&Replay in a new study…", self.replay_dialog),
                           ("Owner &review record…", self.review_record),
                           ("Show study &workspace", self.show)):
            if text is None:
                menu.addSeparator()
                continue
            action = QAction(text, self.window)
            if slot == "bridge":
                action.setCheckable(True)
                action.toggled.connect(self.enable_bridge)
                self.bridge_action = action
                menu.addAction(action)
                continue
            action.triggered.connect(slot)
            menu.addAction(action)

    def show(self) -> None:
        self.dock.show()
        self.dock.raise_()

    # --------------------------------------------------------------- studies
    def _status(self, text: str) -> None:
        try:
            self.window.show_status(text)
        except Exception:
            pass

    def new_study(self, path: str | Path, title: str, *, blank: bool = True) -> Study:
        """Start a study; with ``blank`` the document is cleared first (A30)."""
        self.close_study()
        if blank:
            self.document.new()
        self._attach(open_study(path, create=True, title=title, store=self._make_store(),
                                client="desktop"))
        return self.study  # type: ignore[return-value]

    def open_study(self, path: str | Path) -> Study:
        """Open a saved study and load its baseline model into the document."""
        self.close_study()
        from thermalfea.study.record import StudyRecord

        record = StudyRecord.open(path)
        sha = record.data["baseline"]["model_hash"]
        if sha:
            self.document.set_model(from_json(record.get_model(sha)))
        store = self._make_store()
        revs = [r["revision"] for r in record.data["revisions"] if r.get("variant") is None]
        # the document restarts its revision count; map the study's onto it
        self.document.revision = max(revs, default=0)
        store._last = to_json(self.document.model)
        self._attach(open_study(path, store=store, client="desktop"))
        return self.study  # type: ignore[return-value]

    def _make_store(self) -> DocumentStore:
        if self.store is not None:
            self.store.detach()
        self.store = DocumentStore(self.document, self.gui)
        self.store.on_replaced = self._document_replaced
        return self.store

    def _attach(self, study: Study) -> None:
        self.study = study
        study.context.selection = lambda: self.selection
        study.session.on_change.append(lambda _what: self.gui_refresh())
        study.jobs.on_update.append(lambda _rid, _run: None)
        held = study.record.acquire_writer(f"desktop-{os.getpid()}")
        if not held:
            self._status("Another program holds this study; it is open read-only here")
        self.dock_widget.clear_messages()
        chat = study.record.root / "chat" / "messages.jsonl"
        if chat.is_file():
            for line in chat.read_text("utf-8").splitlines()[-40:]:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                self.dock_widget.append_message(item.get("role", "system"), item.get("text", ""))
        self._make_orchestrator()
        self._timer.start()
        self.show()
        self.refresh()
        self._status(f"Study: {study.record.data['title']}")

    def _document_replaced(self) -> None:
        if self.study is not None:
            self.dock_widget.append_message(
                "system", "A different model was opened, so the study was closed. Its record "
                "is saved; reopen it from Study > Open study.")
            self.close_study()

    def close_study(self) -> None:
        if self.study is None:
            return
        if self.orchestrator is not None:
            self.orchestrator.cancel()
        if self.bridge is not None:
            self.bridge.close()
            self.bridge = None
        self.study.record.release_writer(f"desktop-{os.getpid()}")
        self.study.close()
        self.study = None
        self.orchestrator = None
        if self.store is not None:
            self.store.detach()
            self.store = None
        self._timer.stop()
        self.refresh()

    def new_study_dialog(self) -> None:
        title, ok = QInputDialog.getText(self.window, "New study", "Study title:")
        if not ok or not title.strip():
            return
        folder = QFileDialog.getExistingDirectory(self.window, "Folder for the study")
        if not folder:
            return
        blank = QMessageBox.question(
            self.window, "New study", "Start from a blank model?\n\nNo keeps the model that is "
            "open now as the study's starting point.") == QMessageBox.StandardButton.Yes
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in title).strip() or "study"
        try:
            self.new_study(Path(folder) / (safe + SUFFIX), title.strip(), blank=blank)
        except ThermalFEAError as exc:
            self.window.show_error("New study", str(exc))

    def open_study_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self.window, "Open a study folder (*.tfstudy)")
        if folder:
            try:
                self.open_study(folder)
            except ThermalFEAError as exc:
                self.window.show_error("Open study", str(exc))

    def copy_study_dialog(self) -> None:
        if self.study is None:
            return
        folder = QFileDialog.getExistingDirectory(self.window, "Folder for the copy")
        if not folder:
            return
        import shutil

        src = self.study.record.root
        dst = Path(folder) / (src.stem + " copy" + SUFFIX)
        self.close_study()
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("writer.lock"))
        self.open_study(dst)

    # -------------------------------------------------------------- provider
    def _make_orchestrator(self) -> None:
        self.orchestrator = None
        if self.study is None:
            return
        prov = self.study.record.data["provider"]
        name = prov.get("name") or (self.settings.value("assistant/provider", "none")
                                    if self.settings else "none")
        model = prov.get("model") or (self.settings.value("assistant/model", "claude-opus-5-5")
                                      if self.settings else "claude-opus-5-5")
        if not name or name == "none":
            return
        try:
            from thermalfea.agent.orchestrator import Orchestrator
            from thermalfea.agent.providers import make_provider
        except ImportError:
            return
        factory = self.provider_factory or (lambda n, m: make_provider(n, m))
        try:
            provider = factory(str(name), str(model))
        except Exception as exc:  # unknown provider name in settings
            _log.warning("assistant unavailable: %s", exc)
            return
        if provider is None:
            return
        worker = self._gmsh_worker()
        execute = (lambda fn: run_on_worker(worker, fn)) if worker is not None else None
        self.orchestrator = Orchestrator(
            self.study.context, provider, execute=execute,
            on_event=lambda kind, payload: self.agent_event.emit(kind, payload),
            cost_cap_usd=self.cost_cap_usd,
            chat_log=self.study.record.root / "chat" / "messages.jsonl")

    def assistant_settings(self) -> None:
        if self.study is None:
            QMessageBox.information(self.window, "Assistant settings",
                                    "Open or create a study first (Study > New study).")
            return
        prov = self.study.record.data["provider"]
        avail = self._provider_text()
        dlg = AssistantDialog(self.window, prov.get("name"), prov.get("model"),
                              bool(prov.get("remote_authorized")), avail)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.configure_assistant(dlg.provider.currentData(), dlg.model.text().strip(),
                                 dlg.authorize.isChecked())

    def configure_assistant(self, name: str, model: str, authorize_remote: bool) -> None:
        """Analyst action: choose the provider and authorize remote use for this study."""
        assert self.study is not None
        with self.study.record.update() as data:
            data["provider"].update(name=None if name == "none" else name, model=model,
                                    remote_authorized=bool(authorize_remote),
                                    scope=DATA_SCOPE if authorize_remote else None)
            data["history"].append({"time": __import__("time").time(),
                                    "kind": "provider_settings", "provider": name,
                                    "model": model, "remote_authorized": authorize_remote,
                                    "channel": "desktop"})
        if self.settings is not None:
            self.settings.setValue("assistant/provider", name)
            self.settings.setValue("assistant/model", model)
        self._make_orchestrator()
        self.refresh()

    def _provider_text(self) -> str:
        if self.orchestrator is None:
            return "Assistant not configured — the study works without it"
        ok, why = self.orchestrator.provider.available()
        return "" if ok else why

    # ------------------------------------------------------------ conversation
    def send(self, text: str, attach: bool = False) -> None:
        if not text.strip():
            return
        if self.study is None:
            self.dock_widget.append_message("system", "Start or open a study first "
                                                      "(Study > New study).")
            return
        self.dock_widget.append_message("analyst", text)
        if self.orchestrator is None:
            self.dock_widget.append_message(
                "system", "No assistant is configured. You can still work with the model, "
                "the proposals and the runs; set one up in Assistant settings.")
            return
        if self._agent_thread is not None and self._agent_thread.is_alive():
            self.dock_widget.append_message("system", "The assistant is still working; press "
                                                      "Stop to interrupt it.")
            return
        attachments = []
        if attach and self.selection:
            attachments.append(self.selection_context())
        self.dock_widget.set_busy(True, "Assistant working…")
        orch = self.orchestrator
        if self._gmsh_worker() is None:  # inline (tests): run in the GUI thread
            self._agent_finished.emit(orch.send(text, attachments))
            return

        def work() -> None:
            try:
                out = orch.send(text, attachments)
            except Exception as exc:  # noqa: BLE001 (reported, never lost)
                out = {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
            self._agent_finished.emit(out)

        self._agent_thread = threading.Thread(target=work, name="study-agent", daemon=True)
        self._agent_thread.start()

    def selection_context(self) -> dict[str, Any]:
        """Only the selected object and its direct users (A28); nothing else of the model."""
        assert self.study is not None and self.selection is not None
        from thermalfea.study.tools import describe_handle

        model, rev = self.study.session.snapshot()
        built = self.study.session.built(model)
        return {"selected_object": describe_handle(model, built, self.selection),
                "revision": rev}

    @Slot(str, object)
    def _on_agent_event(self, kind: str, payload: Any) -> None:
        if kind == "assistant":
            self.dock_widget.append_message("assistant", str(payload))
        elif kind == "tool":
            res = payload.get("result", {})
            note = res.get("message") or res.get("status")
            self.dock_widget.append_message("tool", f"{payload['name']}: {note}")
            self.refresh()
            self._highlight_from(res)
        elif kind in ("error", "stopped"):
            self.dock_widget.append_message("system", str(payload))
        self.refresh()

    @Slot(object)
    def _on_agent_finished(self, out: Any) -> None:
        self.dock_widget.set_busy(False)
        if isinstance(out, dict) and out.get("status") not in ("done", None):
            if out.get("message"):
                self.dock_widget.append_message("system", out["message"])
        self.refresh()

    def _highlight_from(self, result: dict[str, Any]) -> None:
        prop = result.get("proposal") or {}
        for target in prop.get("targets", []):
            if target.get("highlight"):
                self.locate(target["highlight"])
                return

    # --------------------------------------------------------------- analyst
    def _guard(self, what: str, fn: Callable[[], Any]) -> Any:
        try:
            out = fn()
        except ThermalFEAError as exc:
            self.dock_widget.append_message("system", f"{what}: {exc}")
            self.refresh()
            return None
        self.refresh()
        return out

    def approve(self, proposal_id: str) -> None:
        if self.study is None:
            return
        out = self._guard("Approve", lambda: analyst.approve(self.study.session, proposal_id,
                                                             channel="desktop"))
        if out:
            self.dock_widget.append_message(
                "system", f"Applied: {self.study.record.data['proposals'][proposal_id]['title']}"
                          f" (now {rev_name(out['revision'])}). Undo reverses it.")

    def decline(self, proposal_id: str, reason: str = "") -> None:
        if self.study is not None:
            self._guard("Decline", lambda: analyst.decline(self.study.session, proposal_id,
                                                           channel="desktop", reason=reason))

    def answer(self, decision_id: str, answer: dict[str, Any]) -> None:
        if self.study is None:
            return
        kwargs: dict[str, Any] = {}
        if "candidate" in answer:
            kwargs["candidate"] = answer["candidate"]
        elif answer.get("use_selection"):
            if not self.selection:
                self.dock_widget.append_message("system", "Select an entity in the view first.")
                return
            kwargs["picked"] = dict(self.selection)
        else:
            kwargs["text"] = str(answer.get("text", ""))
        out = self._guard("Answer", lambda: analyst.answer_decision(
            self.study.session, decision_id, channel="desktop", **kwargs))
        if out and self.orchestrator is not None:
            ans = out["answer"]
            dec = self.study.record.data["decisions"][decision_id]
            label = next((c.get("label") or c.get("contact") or c["id"]
                          for c in dec["candidates"] if c["id"] == ans.get("candidate")),
                         ans.get("text"))
            self.send(f"I answered your question in ThermalFEA: {label}. Please continue.")

    def locate(self, handle: Any) -> None:
        if not isinstance(handle, dict) or not handle.get("tags"):
            return
        if self.document.built is None and self.build_geometry is not None:
            self.build_geometry()
        try:
            self.view.highlight(int(handle.get("dim", 1)), [int(t) for t in handle["tags"]])
        except Exception as exc:  # noqa: BLE001 (a stale handle must not break the window)
            _log.warning("cannot highlight %s: %s", handle, exc)
        self.show_sides(handle.get("side_markers") or [])

    def show_sides(self, markers: list[dict[str, Any]]) -> None:
        """Label each side of a highlighted interface in the view (A10); [] clears it."""
        from thermalfea.gui.scene import OverlayMarker

        items = []
        seen: set[tuple[str, int]] = set()
        for m in markers:
            key = (m["part"], int(m.get("curve", 0)))
            if key in seen:
                continue
            seen.add(key)
            area = m.get("area_m2")
            text = f"{m['part']} side" + (f" ({area:.4g} m²)" if area else "")
            items.append(OverlayMarker(float(m["x"]), float(m["y"]), text=text))
        try:
            self.view.set_overlay("study-sides", items)
        except Exception as exc:  # noqa: BLE001 (presentation only)
            _log.warning("cannot draw contact sides: %s", exc)
        self.side_overlay = items

    def _on_selection(self, dim: int, tags: list) -> None:
        self.selection = {"dim": int(dim), "tags": [int(t) for t in tags],
                          "revision": self.document.revision} if tags else None
        self.refresh()

    def stop(self) -> None:
        if self.study is None:
            return
        if self.orchestrator is not None:
            self.orchestrator.cancel()
        ids = analyst.stop(self.study.session, self.study.jobs, channel="desktop")
        self.dock_widget.append_message("system", "Stopped. No new work starts until you press "
                                        "Resume." + (f" Cancelled {len(ids)} run(s); their "
                                                     "partial results are kept." if ids else ""))
        self.refresh()

    def resume(self) -> None:
        if self.study is not None:
            self._guard("Resume", lambda: analyst.resume(self.study.session, channel="desktop"))

    def confirm_model(self) -> None:
        if self.study is not None:
            self._guard("Confirm", lambda: analyst.confirm_model(self.study.session,
                                                                 channel="desktop"))

    def record_disposition(self, verdict_id: str) -> None:
        if self.study is None:
            return
        labels = {"Accepted": "accepted", "Accepted with a recorded deviation":
                  "accepted_with_deviation", "Rejected": "rejected",
                  "Needs more work": "needs_more_work"}
        shown, ok = QInputDialog.getItem(self.window, "Record judgment", "Your decision:",
                                         list(labels), 3, False)
        if not ok:
            return
        decision = labels[shown]
        rationale, ok = QInputDialog.getMultiLineText(self.window, "Record judgment",
                                                      "Rationale:")
        if not ok:
            return
        self._guard("Judgment", lambda: analyst.record_disposition(
            self.study.session, channel="desktop", analyst=os.environ.get("USERNAME", "analyst"),
            subject=verdict_id, decision=decision, rationale=rationale, verdict_id=verdict_id))

    # ---------------------------------------------------------------- limits
    def limits_dialog(self) -> None:
        """Show the study limits and remaining allowance; edits are analyst actions (§6)."""
        if self.study is None:
            return
        from PySide6.QtWidgets import QDoubleSpinBox

        state = authority.budget_state(self.study.record)
        dlg = QDialog(self.window)
        dlg.setWindowTitle("Study limits")
        form = QFormLayout()
        names = {"solve_attempts": "Solve attempts", "refinements": "Refinement levels",
                 "wall_time_s": "Solver wall time [s]", "model_turns": "Assistant turns",
                 "tool_calls": "Operations"}
        boxes = {}
        for key, label in names.items():
            box = QDoubleSpinBox()
            box.setDecimals(0)
            box.setRange(0, 1e7)
            box.setValue(float(state["limits"][key]))
            boxes[key] = box
            form.addRow(f"{label} (used {state['used'].get(key, 0):g})", box)
        lay = QVBoxLayout(dlg)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.set_limits({k: b.value() for k, b in boxes.items()})

    def set_limits(self, limits: dict[str, float]) -> None:
        if self.study is not None:
            self._guard("Limits", lambda: analyst.set_limits(self.study.session, limits,
                                                             channel="desktop"))

    # ---------------------------------------------------------- replay/review
    def inspect_saved(self) -> dict[str, Any] | None:
        """Read the saved evidence with zero solves and summarize it (A34)."""
        if self.study is None:
            return None
        from thermalfea.study import replay

        out = replay.inspect_saved(self.study.record)
        lines = [f"{r['label']}: {r['state']}"
                 + ("" if r["results_available"] or r["state"] != "complete"
                    else " (results file missing)") for r in out["runs"]]
        lines += [f"Method {m['method']} {m.get('version', '')}: "
                  + ("unchanged" if m.get("compatible") else m.get("message", "changed"))
                  for m in out["methods"]]
        self.dock_widget.append_message(
            "system", "Saved evidence (no solve was run):\n" + "\n".join(lines or ["none"])
            + ("\nGaps: " + "; ".join(out["gaps"]) if out["gaps"] else ""))
        return out

    def replay_into(self, target_path: str | Path, *, confirm: Callable[[str], bool]
                    ) -> dict[str, Any] | None:
        """Plan, show, authorize (analyst) and run a replay into an isolated new study."""
        if self.study is None:
            return None
        from thermalfea.study import replay

        source = self.study.record.root
        p = replay.plan(self.study.record)
        text = (f"Replay {len(p['steps'])} recorded step(s) and {p['estimate']['solves']} "
                f"solve(s) into a new study without the assistant.\n"
                + ("Prior decisions applied as recorded: " + "; ".join(
                    str(d["question"]) for d in p["prior_decisions"]) + "\n"
                   if p["prior_decisions"] else "")
                + ("Blocked: " + "; ".join(p["blockers"]) + "\n" if p["blockers"] else "")
                + "Earlier approvals and spending authority are not transferred. Continue?")
        if not confirm(text):
            return None
        target = open_study(target_path, create=True,
                            title=self.study.record.data["title"] + " (replay)")
        try:
            replay.authorize(target.record, p, channel="desktop")
            out = replay.replay(source, target, p)
        finally:
            target.close()
        detail = []
        for r in out["runs"]:
            for c in r.get("comparisons", []):
                detail.append(f"  {r.get('label')} · {c.get('requirement') or c['quantity']}: "
                              f"original {c['original']:.6g}, replayed {c['replayed']:.6g} "
                              f"({'within' if c['within'] else 'outside'} {c['tolerance']})")
        msg = (f"Replay {out['status'].replace('_', ' ')}: "
               + ", ".join(f"{r.get('label')}: {r.get('status')}" for r in out["runs"])
               + ("\n" + "\n".join(detail) if detail else "")
               + (f". Stopped at step {out['checkpoint']['seq']}: "
                  f"{out['checkpoint']['message']}" if out.get("checkpoint") else ""))
        self.dock_widget.append_message("system", msg + f"\nNew study: {target_path}")
        return out

    def replay_dialog(self) -> None:
        if self.study is None:
            return
        folder = QFileDialog.getExistingDirectory(self.window, "Folder for the replayed study")
        if not folder:
            return
        name = self.study.record.root.stem + " replay" + SUFFIX
        self.replay_into(Path(folder) / name, confirm=lambda text: QMessageBox.question(
            self.window, "Replay in a new study", text) == QMessageBox.StandardButton.Yes)

    def review_record(self) -> Path | None:
        """Create (or open) the blank owner review record beside the study (A35)."""
        if self.study is None:
            return None
        from thermalfea.study import review

        folder = self.study.record.root / "owner-review"
        path = folder / "owner-review.json"
        rec = review.load(path) if path.is_file() else review.blank(
            {"study": self.study.record.data["study_id"]})
        review.save(rec, path)
        page = folder / "owner-review.html"
        page.write_text(review.to_html(rec), "utf-8")
        from PySide6.QtCore import QUrl

        self.open_url(QUrl.fromLocalFile(str(page)))
        return page

    # ---------------------------------------------------------------- bridge
    def execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Run one tool as the desktop agent does (gmsh thread, or GUI thread inline)."""
        assert self.study is not None
        ctx = self.study.context
        worker = self._gmsh_worker()
        if worker is not None:
            return run_on_worker(worker, lambda: call_tool(ctx, name, args))
        return self.gui(lambda: call_tool(ctx, name, args))

    def enable_bridge(self, enabled: bool) -> None:
        """Explicitly allow (or stop) external assistants attaching to this study (A01)."""
        if self.bridge is not None:
            self.bridge.close()
            self.bridge = None
        if enabled and self.study is not None:
            self.bridge = BridgeServer(self)
            self._status(f"External assistants may attach to this study (port {self.bridge.port})")
        self.refresh()

    # ------------------------------------------------------------------ runs
    def _tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert self.study is not None
        return call_tool(self.study.context, name, args)

    def cancel_run(self, run_id: str) -> None:
        if self.study is not None:
            self._guard("Cancel", lambda: self.study.jobs.cancel(run_id, grace_s=5.0))

    def verify_run(self, run_id: str) -> None:
        if self.study is None:
            return
        out = self._tool("verify_run", {"run_id": run_id})
        lines = [f"{f['category']}: {f['status']} ({f['test']})"
                 for f in out.get("findings", [])] or [out.get("message", "")]
        self.dock_widget.append_message("system", "Verification of the run:\n" + "\n".join(lines))
        self.refresh()

    def open_run(self, run_id: str) -> None:
        """Open a run's own case and results in a separate window (baseline unchanged)."""
        if self.study is None:
            return
        run_dir = self.study.record.run_dir(run_id)
        if not (run_dir / "case.tfea").is_file():
            return
        self.open_run_command(run_dir / "case.tfea")

    def _spawn_viewer(self, case: Path) -> None:
        cmd = ([sys.executable, str(case)] if getattr(sys, "frozen", False)
               else [sys.executable, "-m", "thermalfea.gui.app", str(case)])
        subprocess.Popen(cmd, cwd=str(case.parent))

    def write_report(self) -> None:
        if self.study is None:
            return
        out = self._tool("write_report", {"title": self.study.record.data["title"]})
        if out.get("status") == "ok":
            self.dock_widget.append_message("system", "Assessment written (Evidence tab).")
        else:
            self.dock_widget.append_message("system", out.get("message", "report failed"))
        self.refresh()

    def open_report(self, path: str) -> None:
        if self.study is None:
            return
        target = self.study.record.root / path / "assessment.md"
        from PySide6.QtCore import QUrl

        self.open_url(QUrl.fromLocalFile(str(target)))

    def _poll(self) -> None:
        if self.study is None:
            return
        if self.study.jobs.active():
            self.study.jobs.reconnect()
            self.refresh()

    # --------------------------------------------------------------- refresh
    def gui_refresh(self) -> None:
        if threading.get_ident() == self.gui._ident:
            self.refresh()
        else:
            QTimer.singleShot(0, self, self.refresh)

    def state(self) -> dict[str, Any]:
        if self.study is None:
            return {"study": None, "examples": EXAMPLES,
                    "provider": {"available": False, "message":
                                 "No study is open. Study > New study starts one."}}
        st = self.study
        data = st.record.data
        session = st.session
        props = sorted(data["proposals"].values(), key=lambda p: p["created"])[-50:]
        proposals = [{k: p.get(k) for k in (
            "id", "title", "status", "variant", "base_revision", "changes", "targets",
            "assumptions", "invalidates", "authority", "stale_reason")}
            | {"needs": session.requirement(p)} for p in props]
        latest = {}
        for v in data["verdicts"]:
            latest[v["run_id"]] = v
        current = {None: session.current_digest(None)}
        for name in data["variants"]:
            current[name] = session.current_digest(name)
        runs = [{"run_id": r["run_id"], "label": r.get("label"), "variant": r.get("variant"),
                 "state": r.get("state"), "progress": r.get("progress"),
                 "current": r.get("basis_physical") == current.get(r.get("variant")),
                 "mesh": r.get("mesh"), "error": r.get("error") or r.get("reason")}
                for r in data["runs"].values()]
        verdicts = [{"verdict_id": v["id"], "run_id": v["run_id"],
                     "label": data["runs"].get(v["run_id"], {}).get("label"),
                     "rows": v["rows"], "overall": v["overall"]} for v in latest.values()]
        prov = data["provider"]
        provider = {"name": prov.get("name"), "model": prov.get("model"),
                    "available": self.orchestrator is not None,
                    "remote_authorized": bool(prov.get("remote_authorized")),
                    "message": self._provider_text()}
        sel = None
        if self.selection:
            try:
                model, _rev = session.snapshot()
                from thermalfea.study.tools import describe_handle

                sel = describe_handle(model, session.built(model), self.selection) \
                    if self._gmsh_worker() is None or self.document.built is not None else \
                    dict(self.selection)
            except Exception:  # noqa: BLE001 (selection description is best effort)
                sel = dict(self.selection)
        return {
            "study": {"title": data["title"], "status": data["status"],
                      "revision": session.revision(), "path": str(st.record.root)},
            "provider": provider,
            "budget": authority.budget_state(st.record),
            "objective": data["objective"]["current"],
            "plan": data["plan"]["steps"],
            "proposals": proposals,
            "decisions": [d for d in data["decisions"].values() if d["status"] == "open"],
            "runs": runs,
            "verdicts": verdicts,
            "reports": data["reports"],
            "selection": sel,
            "selected_run": runs[-1] if runs else None,
            "examples": EXAMPLES,
        }

    def refresh(self) -> None:
        try:
            self.dock_widget.set_state(self.state())
        except Exception:  # noqa: BLE001 (a refresh must never break the window)
            _log.exception("study refresh failed")

    def shutdown(self) -> None:
        if self.orchestrator is not None:
            self.orchestrator.cancel()
        if self._agent_thread is not None:
            self._agent_thread.join(timeout=5)
        self.close_study()


class BridgeServer:
    """Loopback endpoint for an external MCP server attached to this desktop (A02, §5).

    Listens on 127.0.0.1 only and writes ``bridge.json`` (port and a random per-session token)
    into the study folder, removed again on close. Each request is one JSON line. Tool calls
    run like the desktop agent's (on the gmsh thread, commits through the document);
    ``elicited_approval`` records an approval the human gave in the client's own form.
    """

    def __init__(self, controller: StudyController) -> None:
        import secrets
        import socket

        self.controller = controller
        self.token = secrets.token_hex(16)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        assert controller.study is not None
        self.info_path = controller.study.record.root / "bridge.json"
        from thermalfea.study.record import _atomic_write_text

        _atomic_write_text(self.info_path, json.dumps({"port": self.port, "token": self.token,
                                                       "pid": os.getpid()}))
        self.thread = threading.Thread(target=self._accept, name="study-bridge", daemon=True)
        self.thread.start()

    def _accept(self) -> None:
        self.sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _addr = self.sock.accept()
            except OSError:
                continue
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: Any) -> None:
        f = conn.makefile("rwb")
        authed = False
        try:
            for line in f:
                try:
                    msg = json.loads(line)
                except ValueError:
                    break
                if not authed:
                    authed = msg.get("op") == "hello" and msg.get("token") == self.token
                    out = {"status": "ok" if authed else "refused",
                           "message": "" if authed else "bad token"}
                else:
                    out = self._dispatch(msg)
                out["id"] = msg.get("id")
                f.write((json.dumps(out, default=str) + "\n").encode("utf-8"))
                f.flush()
                if not authed:
                    break
        finally:
            conn.close()

    def _dispatch(self, msg: dict[str, Any]) -> dict[str, Any]:
        c = self.controller
        study = c.study
        if study is None:
            return {"status": "error", "code": "no_study", "message": "the study was closed"}
        if msg.get("op") == "call":
            out = c.execute_tool(str(msg.get("tool")), dict(msg.get("args") or {}))
        elif msg.get("op") == "elicited_approval":
            pid = str(msg.get("proposal_id"))
            try:
                out = c.gui(lambda: analyst.approve(study.session, pid, channel="elicitation",
                                                    note=str(msg.get("note", ""))))
            except ThermalFEAError as exc:
                out = {"status": "refused", "code": getattr(exc, "code", "error"),
                       "message": str(exc), "committed": False}
        else:
            out = {"status": "error", "code": "unknown_op"}
        c.gui_refresh()
        return out

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        try:
            self.info_path.unlink()
        except OSError:
            pass


def attach_study(window: MainWindow, document: Document, view: Any,
                 gmsh_worker: Callable[[], Any] | None = None,
                 settings: QSettings | None = None) -> StudyController:
    """Install the Study dock and menu (hidden until a study is started or opened)."""
    controller = StudyController(window, document, view, gmsh_worker, settings)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, controller.dock)
    controller.dock.hide()
    window.study_dock = controller.dock  # type: ignore[attr-defined]
    controller.install_menu()
    return controller


__all__ = ["DocumentStore", "StudyController", "attach_study", "run_on_worker"]

# keep QPlainTextEdit importable for dialogs built by subclasses/tests
_ = QPlainTextEdit
