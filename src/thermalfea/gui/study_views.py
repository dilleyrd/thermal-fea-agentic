"""Study workspace dock: a presentation widget for the agentic study (Spec 02 A30-A33, §5.1).

:class:`StudyDock` shows a study's state from a plain-JSON snapshot (:meth:`StudyDock.set_state`)
and emits *intent signals* when the analyst acts. It holds no engineering logic, does no file or
network I/O and never touches a ``Document``; a controller owns all of that and wires the signals.

Every state that matters (proposed, applied, declined, stale, superseded, current, historical)
is written as a word, never conveyed by color alone.
"""

from __future__ import annotations

import html
import json
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..study.revision_label import rev_name

_DASH = "—"
_ROLE_PREFIX = {"analyst": "You", "assistant": "Assistant", "tool": "Tool", "system": "Note"}
_PROPOSAL_WORD = {
    "proposed": "PROPOSED",
    "applied": "APPLIED",
    "rejected": "DECLINED",
    "stale": "STALE",
    "superseded": "SUPERSEDED",
}
_OVERALL_WORD = {
    "pass": "criteria met",
    "passed": "criteria met",
    "fail": "criterion exceeded",
    "failed": "criterion exceeded",
    "violated": "criterion exceeded",
    "blocked": "cannot be evaluated",
}
_ENTITY_WORD = {0: "point", 1: "boundary", 2: "part", 3: "part"}
_JUDGMENT_NOTE = "The application issues these verdicts; engineering acceptance is yours."
_CONFIRM_NOTE = "Confirming the model means later changes need your approval."


def _num(value: Any) -> str:
    """Format a number compactly; pass other values through ``str``."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def _fmt(value: Any) -> str:
    """Render a JSON value as readable engineering text."""
    if value is None:
        return _DASH
    if isinstance(value, Mapping):
        if "value" in value and set(value) <= {"value", "unit"}:
            unit = str(value.get("unit") or "")
            if unit == "m2":
                unit = "m²"
            return f"{_num(value['value'])} {unit}".strip()
        return ", ".join(f"{_key(k)}: {_fmt(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(_fmt(v) for v in value) if value else _DASH
    return _num(value)


def _key(name: Any) -> str:
    return str(name).replace("_", " ")


def _items(state: Mapping[str, Any], key: str) -> list[Any]:
    value = state.get(key)
    return list(value) if isinstance(value, Sequence) and not isinstance(value, str) else []


def _selection_summary(sel: Mapping[str, Any] | None) -> str:
    """One-line description of the viewport selection."""
    if not sel:
        return "Nothing selected in the viewport"
    tags = list(sel.get("tags") or [])
    word = _ENTITY_WORD.get(int(sel.get("dim", 1)), "entity")
    count = len(tags)
    plural = word if count == 1 else ("boundaries" if word == "boundary" else word + "s")
    owners = ", ".join(str(o) for o in sel.get("owners") or []) or _DASH
    parts = [f"Selected: {count} {plural} of {owners}"]
    if sel.get("physical_area_m2") is not None:
        parts.append(f"{_num(sel['physical_area_m2'])} m²")
    used = [str(u.get("name")) for u in sel.get("used_by") or [] if isinstance(u, Mapping)]
    if used:
        parts.append("used by " + ", ".join(used))
    return " · ".join(parts)


def _ask_decline_reason() -> str | None:
    """Default decline-reason provider: ask in a dialog; ``None`` means cancelled."""
    text, ok = QInputDialog.getText(
        None, "Decline proposal", "Reason (optional, the assistant will see it):"
    )
    return str(text) if ok else None


class _ChatInput(QPlainTextEdit):
    """Multi-line input that reports Ctrl+Enter as a send request."""

    send_shortcut = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt override)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            self.send_shortcut.emit()
            return
        super().keyPressEvent(event)


def _table(parent: QWidget, headers: list[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers), parent)
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.horizontalHeader().setStretchLastSection(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    return table


def _fill(table: QTableWidget, rows: list[list[str]]) -> None:
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            table.setItem(r, c, QTableWidgetItem(text))


class StudyDock(QWidget):
    """The analyst-facing Study workspace panel (intent signals out, snapshots in)."""

    send_requested = Signal(str, bool)
    stop_requested = Signal()
    resume_requested = Signal()
    approve_requested = Signal(str)
    decline_requested = Signal(str, str)
    locate_requested = Signal(object)
    answer_requested = Signal(str, object)
    cancel_run_requested = Signal(str)
    open_run_requested = Signal(str)
    verify_run_requested = Signal(str)
    write_report_requested = Signal()
    open_report_requested = Signal(str)
    confirm_model_requested = Signal()
    disposition_requested = Signal(str)
    assistant_settings_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudyDock")
        self.decline_reason_provider: Callable[[], str | None] = _ask_decline_reason
        self._state: dict[str, Any] = {}
        self._stopped = False
        self._refreshing = False
        self._busy = False
        self._reply_text: dict[str, str] = {}
        self._decision_signature = ""
        self._proposals: list[dict[str, Any]] = []
        self._runs: list[dict[str, Any]] = []
        self._verdicts: list[dict[str, Any]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)
        root.addLayout(self._build_header())
        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, stretch=1)
        self.tabs.addTab(self._build_conversation(), "Conversation")
        self.tabs.addTab(self._build_plan(), "Plan && decisions")
        self.tabs.addTab(self._build_proposals(), "Proposals")
        self.tabs.addTab(self._build_runs(), "Runs")
        self.tabs.addTab(self._build_requirements(), "Requirements")
        self.tabs.addTab(self._build_evidence(), "Evidence")
        self.set_state({})

    # ------------------------------------------------------------------ construction

    def _build_header(self) -> QVBoxLayout:
        box = QVBoxLayout()
        row1 = QHBoxLayout()
        self.title_label = QLabel(_DASH, self)
        self.title_label.setObjectName("StudyTitleLabel")
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        self.model_label = QLabel("", self)
        self.revision_label = QLabel("", self)
        row1.addWidget(self.title_label, stretch=1)
        row1.addWidget(self.model_label)
        row1.addWidget(self.revision_label)
        box.addLayout(row1)
        row2 = QHBoxLayout()
        self.provider_label = QLabel("", self)
        self.provider_label.setWordWrap(True)
        self.settings_button = QPushButton("Assistant settings…", self)
        self.settings_button.clicked.connect(lambda: self.assistant_settings_requested.emit())
        row2.addWidget(self.provider_label, stretch=1)
        row2.addWidget(self.settings_button)
        box.addLayout(row2)
        row3 = QHBoxLayout()
        self.budget_label = QLabel("", self)
        self.budget_label.setWordWrap(True)
        self.stop_reason_label = QLabel("", self)
        self.stop_reason_label.setWordWrap(True)
        self.stop_button = QPushButton("Stop", self)
        self.stop_button.setToolTip("Stop the assistant after its current step")
        self.stop_button.clicked.connect(self._on_stop_clicked)
        self.pending_label = QLabel("", self)
        self.pending_label.setWordWrap(True)
        box.addWidget(self.pending_label)
        row3.addWidget(self.budget_label, stretch=1)
        row3.addWidget(self.stop_reason_label, stretch=1)
        row3.addWidget(self.stop_button)
        box.addLayout(row3)
        return box

    def _build_conversation(self) -> QWidget:
        tab = QWidget(self)
        lay = QVBoxLayout(tab)
        self.transcript = QTextBrowser(tab)
        self.transcript.setOpenLinks(False)
        lay.addWidget(self.transcript, stretch=1)
        self.examples_combo = QComboBox(tab)
        self.examples_combo.currentIndexChanged.connect(self._on_example_chosen)
        lay.addWidget(self.examples_combo)
        self.input_edit = _ChatInput(tab)
        self.input_edit.setPlaceholderText("Ask or describe the study (Ctrl+Enter sends)")
        self.input_edit.setFixedHeight(72)
        self.input_edit.send_shortcut.connect(self._on_send_clicked)
        lay.addWidget(self.input_edit)
        self.selection_label = QLabel("", tab)
        self.selection_label.setWordWrap(True)
        lay.addWidget(self.selection_label)
        row = QHBoxLayout()
        self.attach_checkbox = QCheckBox("Attach my current selection", tab)
        self.send_button = QPushButton("Send", tab)
        self.send_button.clicked.connect(self._on_send_clicked)
        row.addWidget(self.attach_checkbox, stretch=1)
        row.addWidget(self.send_button)
        lay.addLayout(row)
        self.busy_label = QLabel("", tab)
        lay.addWidget(self.busy_label)
        return tab

    def _build_plan(self) -> QWidget:
        tab = QWidget(self)
        lay = QVBoxLayout(tab)
        obj_box = QGroupBox("Objective", tab)
        obj_lay = QVBoxLayout(obj_box)
        self.objective_label = QLabel(_DASH, obj_box)
        self.objective_label.setWordWrap(True)
        obj_lay.addWidget(self.objective_label)
        self.facts_table = _table(obj_box, ["Fact", "Kind"])
        obj_lay.addWidget(self.facts_table)
        lay.addWidget(obj_box)
        plan_box = QGroupBox("Plan", tab)
        plan_lay = QVBoxLayout(plan_box)
        self.plan_list = QListWidget(plan_box)
        plan_lay.addWidget(self.plan_list)
        lay.addWidget(plan_box)
        dec_box = QGroupBox("Decisions waiting for you", tab)
        dec_outer = QVBoxLayout(dec_box)
        self.decisions_label = QLabel("", dec_box)
        dec_outer.addWidget(self.decisions_label)
        self.decisions_layout = QVBoxLayout()
        dec_outer.addLayout(self.decisions_layout)
        lay.addWidget(dec_box, stretch=1)
        return tab

    def _build_proposals(self) -> QWidget:
        tab = QWidget(self)
        lay = QVBoxLayout(tab)
        self.proposal_list = QListWidget(tab)
        self.proposal_list.currentItemChanged.connect(self._on_proposal_selected)
        lay.addWidget(self.proposal_list, stretch=1)
        self.proposal_detail = QTextBrowser(tab)
        lay.addWidget(self.proposal_detail, stretch=2)
        row = QHBoxLayout()
        self.proposal_locate_button = QPushButton("Locate", tab)
        self.approve_button = QPushButton("Approve and apply", tab)
        self.decline_button = QPushButton("Decline", tab)
        self.proposal_locate_button.clicked.connect(self._on_proposal_locate)
        self.approve_button.clicked.connect(self._on_approve)
        self.decline_button.clicked.connect(self._on_decline)
        for b in (self.proposal_locate_button, self.approve_button, self.decline_button):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        confirm_row = QHBoxLayout()
        self.confirm_note = QLabel(_CONFIRM_NOTE, tab)
        self.confirm_note.setWordWrap(True)
        self.confirm_button = QPushButton("Confirm model", tab)
        self.confirm_button.clicked.connect(lambda: self.confirm_model_requested.emit())
        confirm_row.addWidget(self.confirm_note, stretch=1)
        confirm_row.addWidget(self.confirm_button)
        lay.addLayout(confirm_row)
        return tab

    def _build_runs(self) -> QWidget:
        tab = QWidget(self)
        lay = QVBoxLayout(tab)
        self.runs_table = _table(
            tab, ["Run", "Variant", "State", "Progress", "Evidence", "Mesh", "Run id"]
        )
        self.runs_table.itemSelectionChanged.connect(self._update_run_buttons)
        lay.addWidget(self.runs_table, stretch=1)
        row = QHBoxLayout()
        self.cancel_run_button = QPushButton("Cancel", tab)
        self.verify_run_button = QPushButton("Verify", tab)
        self.open_run_button = QPushButton("Open in new window", tab)
        self.cancel_run_button.clicked.connect(partial(self._emit_run, self.cancel_run_requested))
        self.verify_run_button.clicked.connect(partial(self._emit_run, self.verify_run_requested))
        self.open_run_button.clicked.connect(partial(self._emit_run, self.open_run_requested))
        for b in (self.cancel_run_button, self.verify_run_button, self.open_run_button):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.run_error_label = QLabel("", tab)
        self.run_error_label.setWordWrap(True)
        lay.addWidget(self.run_error_label)
        return tab

    def _build_requirements(self) -> QWidget:
        tab = QWidget(self)
        lay = QVBoxLayout(tab)
        self.verdict_combo = QComboBox(tab)
        self.verdict_combo.currentIndexChanged.connect(lambda _i: self._show_verdict())
        lay.addWidget(self.verdict_combo)
        self.overall_label = QLabel(_DASH, tab)
        self.overall_label.setWordWrap(True)
        font = self.overall_label.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() + 1)
        self.overall_label.setFont(font)
        lay.addWidget(self.overall_label)
        self.requirements_table = _table(
            tab, ["Requirement", "Limit", "Observed", "Margin", "Status", "Note"]
        )
        lay.addWidget(self.requirements_table, stretch=1)
        self.judgment_note = QLabel(_JUDGMENT_NOTE, tab)
        self.judgment_note.setWordWrap(True)
        lay.addWidget(self.judgment_note)
        self.disposition_button = QPushButton("Record judgment…", tab)
        self.disposition_button.clicked.connect(self._on_disposition)
        lay.addWidget(self.disposition_button)
        return tab

    def _build_evidence(self) -> QWidget:
        tab = QWidget(self)
        lay = QVBoxLayout(tab)
        box = QGroupBox("Reports", tab)
        box_lay = QVBoxLayout(box)
        self.reports_list = QListWidget(box)
        self.reports_list.currentItemChanged.connect(lambda *_a: self._update_report_buttons())
        box_lay.addWidget(self.reports_list)
        row = QHBoxLayout()
        self.open_report_button = QPushButton("Open", box)
        self.write_report_button = QPushButton("Write report", box)
        self.open_report_button.clicked.connect(self._on_open_report)
        self.write_report_button.clicked.connect(lambda: self.write_report_requested.emit())
        row.addWidget(self.open_report_button)
        row.addWidget(self.write_report_button)
        row.addStretch(1)
        box_lay.addLayout(row)
        lay.addWidget(box, stretch=1)
        sel_box = QGroupBox("Current viewport selection", tab)
        sel_lay = QVBoxLayout(sel_box)
        self.evidence_selection_label = QLabel("", sel_box)
        self.evidence_selection_label.setWordWrap(True)
        sel_lay.addWidget(self.evidence_selection_label)
        lay.addWidget(sel_box)
        return tab

    # ------------------------------------------------------------------ public API

    def append_message(self, role: str, text: str) -> None:
        """Append one transcript entry; ``role`` is analyst, assistant, tool or system."""
        prefix = _ROLE_PREFIX.get(role, "Note")
        body = html.escape(str(text)).replace("\n", "<br>")
        self.transcript.append(f"<p><b>{html.escape(prefix)}:</b> {body}</p>")

    def clear_messages(self) -> None:
        """Remove every transcript entry."""
        self.transcript.clear()

    def set_busy(self, busy: bool, text: str = "") -> None:
        """Show or hide the agent-working indicator."""
        self._busy = bool(busy)
        self.busy_label.setText((text or "Assistant is working…") if busy else "")
        self.stop_button.setEnabled(True)

    def set_state(self, state: dict) -> None:
        """Refresh every view from ``state``; idempotent, never emits intent signals."""
        self._state = dict(state or {})
        self._refreshing = True
        try:
            self._refresh_header()
            self._refresh_examples()
            self._refresh_selection()
            self._refresh_plan()
            self._refresh_decisions()
            self._refresh_proposals()
            self._refresh_runs()
            self._refresh_verdicts()
            self._refresh_reports()
        finally:
            self._refreshing = False
        self._update_proposal_buttons()
        self._update_run_buttons()
        self._update_report_buttons()

    # ------------------------------------------------------------------ refresh

    def _refresh_header(self) -> None:
        st = self._state
        study = st.get("study") or {}
        self.title_label.setText(str(study.get("title") or "Untitled study"))
        status = study.get("status")
        self.model_label.setText(
            "Confirmed model" if status == "confirmed" else "Draft model" if status else _DASH
        )
        rev = study.get("revision")
        self.revision_label.setText(rev_name(rev) if rev is not None else "Revision —")
        self.confirm_button.setVisible(status == "draft")
        self.confirm_note.setVisible(status == "draft")

        prov = st.get("provider") or {}
        name, model = prov.get("name"), prov.get("model")
        if not (name or model) or not prov.get("available", bool(name or model)):
            msg = prov.get("message") or "Assistant not configured — the study works without it"
            self.provider_label.setText(f"Assistant: {msg}" if prov.get("message") else msg)
        else:
            remote = (
                "remote use authorized for this study"
                if prov.get("remote_authorized")
                else "remote use not authorized"
            )
            self.provider_label.setText(f"Assistant: {model or name} · {remote}")

        budget = st.get("budget") or {}
        limits, remaining = budget.get("limits") or {}, budget.get("remaining") or {}
        parts: list[str] = []
        for key, word in (
            ("solve_attempts", "Solves"),
            ("refinements", "Refinements"),
            ("model_turns", "turns"),
            ("tool_calls", "tool calls"),
        ):
            if key in remaining:
                left = _num(remaining[key])
                tail = f" of {_num(limits[key])}" if key in limits else ""
                parts.append(f"{word} left {left}{tail}")
        if "wall_time_s" in remaining:
            parts.append(f"time left {_num(round(float(remaining['wall_time_s'])))} s")
        self.budget_label.setText(" · ".join(parts) if parts else "Budget —")
        waiting = sum(1 for p in _items(st, "proposals") if p.get("status") == "proposed")
        waiting_d = len([d for d in _items(st, "decisions") if d.get("status", "open") == "open"])
        run = st.get("selected_run") or {}
        bits = [f"Waiting for you: {waiting_d} decision(s), {waiting} proposal(s)"]
        if run:
            bits.append(f"Latest run: {run.get('label')} ({run.get('state')}, "
                        f"{'current' if run.get('current') else 'historical'})")
        self.pending_label.setText(" · ".join(bits))
        stopped = budget.get("stopped")
        self._stopped = bool(stopped)
        if stopped:
            reason = stopped.get("reason") if isinstance(stopped, Mapping) else ""
            self.stop_button.setText("Resume")
            self.stop_button.setToolTip("Continue the study from where it stopped")
            self.stop_reason_label.setText(f"Stopped: {reason}" if reason else "Stopped")
        else:
            self.stop_button.setText("Stop")
            self.stop_button.setToolTip("Stop the assistant after its current step")
            self.stop_reason_label.setText("")
        self.stop_button.setEnabled(True)

    def _refresh_examples(self) -> None:
        examples = [str(e) for e in _items(self._state, "examples")]
        current = [self.examples_combo.itemText(i) for i in range(1, self.examples_combo.count())]
        if examples == current:
            return
        self.examples_combo.clear()
        self.examples_combo.addItem("Example prompts…")
        self.examples_combo.addItems(examples)
        self.examples_combo.setVisible(bool(examples))

    def _refresh_selection(self) -> None:
        sel = self._state.get("selection")
        summary = _selection_summary(sel if isinstance(sel, Mapping) else None)
        self.selection_label.setText(summary)
        self.attach_checkbox.setEnabled(bool(sel))
        if isinstance(sel, Mapping):
            owners = ", ".join(str(o) for o in sel.get("owners") or []) or _DASH
            used = ", ".join(str(u.get("name")) for u in sel.get("used_by") or []) or _DASH
            self.evidence_selection_label.setText(f"{summary}\nOwners: {owners}\nUsed by: {used}")
        else:
            self.evidence_selection_label.setText(summary)

    def _refresh_plan(self) -> None:
        obj = self._state.get("objective")
        facts = obj.get("facts") if isinstance(obj, Mapping) else None
        self.objective_label.setText(
            str(obj.get("question") or _DASH) if isinstance(obj, Mapping) else _DASH
        )
        _fill(
            self.facts_table,
            [[str(f.get("text", "")), str(f.get("kind", ""))] for f in facts or []],
        )
        self.plan_list.clear()
        for step in _items(self._state, "plan"):
            self.plan_list.addItem(f"[{step.get('status', 'pending')}] {step.get('text', '')}")

    def _refresh_decisions(self) -> None:
        decisions = [d for d in _items(self._state, "decisions") if isinstance(d, Mapping)]
        signature = json.dumps(decisions, sort_keys=True, default=str)
        if signature == self._decision_signature:
            return
        self._decision_signature = signature
        while self.decisions_layout.count():
            item = self.decisions_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        open_decisions = [d for d in decisions if d.get("status", "open") == "open"]
        self.decisions_label.setText(
            f"{len(open_decisions)} open decision(s)" if open_decisions else "No open decisions"
        )
        for dec in open_decisions:
            self.decisions_layout.addWidget(self._decision_group(dec))

    def _decision_group(self, dec: Mapping[str, Any]) -> QGroupBox:
        did = str(dec.get("id", ""))
        group = QGroupBox(str(dec.get("question") or "Decision"), self)
        group.setProperty("decision_id", did)
        lay = QVBoxLayout(group)
        for cand in dec.get("candidates") or []:
            lay.addLayout(self._candidate_row(did, cand, group))
        row = QHBoxLayout()
        use_sel = QPushButton("Use my viewport selection", group)
        use_sel.clicked.connect(
            lambda _c=False, d=did: self.answer_requested.emit(d, {"use_selection": True})
        )
        reply = QLineEdit(group)
        reply.setPlaceholderText("Or type your answer")
        reply.setText(self._reply_text.get(did, ""))
        reply.textChanged.connect(lambda t, d=did: self._reply_text.__setitem__(d, t))
        send = QPushButton("Reply", group)
        send.clicked.connect(partial(self._on_reply, did, reply))
        reply.returnPressed.connect(partial(self._on_reply, did, reply))
        row.addWidget(use_sel)
        row.addWidget(reply, stretch=1)
        row.addWidget(send)
        lay.addLayout(row)
        return group

    def _candidate_row(self, did: str, cand: Mapping[str, Any], parent: QWidget) -> QHBoxLayout:
        cid = str(cand.get("id", ""))
        bits = [str(cand.get("label") or cid)]
        if cand.get("contact"):
            bits.append(f"contact: {cand['contact']}")
        if cand.get("between"):
            bits.append("between " + " / ".join(str(b) for b in cand["between"]))
        if cand.get("physical_area") is not None:
            bits.append("area " + _fmt(cand["physical_area"]))
        if cand.get("conductance_W_m2K") is not None:
            bits.append(f"conductance {_num(cand['conductance_W_m2K'])} W/m²K")
        row = QHBoxLayout()
        label = QLabel(" · ".join(bits), parent)
        label.setWordWrap(True)
        highlight = cand.get("highlight")
        locate = QPushButton("Locate", parent)
        locate.setEnabled(bool(highlight))
        locate.clicked.connect(lambda _c=False, h=highlight: self.locate_requested.emit(h))
        choose = QPushButton("Choose", parent)
        choose.clicked.connect(
            lambda _c=False, d=did, c=cid: self.answer_requested.emit(d, {"candidate": c})
        )
        row.addWidget(label, stretch=1)
        row.addWidget(locate)
        row.addWidget(choose)
        return row

    def _refresh_proposals(self) -> None:
        prev = self._selected_proposal_id()
        newest_first = reversed(_items(self._state, "proposals"))  # input is oldest first
        self._proposals = [p for p in newest_first if isinstance(p, dict)]
        self.proposal_list.blockSignals(True)
        self.proposal_list.clear()
        for p in self._proposals:
            word = _PROPOSAL_WORD.get(str(p.get("status")), str(p.get("status", "")).upper())
            variant = f" ({p['variant']})" if p.get("variant") else ""
            item = QListWidgetItem(f"{word} — {p.get('title', p.get('id', ''))}{variant}")
            item.setData(Qt.ItemDataRole.UserRole, str(p.get("id", "")))
            self.proposal_list.addItem(item)
        self.proposal_list.blockSignals(False)
        row = next(
            (i for i, p in enumerate(self._proposals) if str(p.get("id")) == prev),
            0 if self._proposals else -1,
        )
        self.proposal_list.setCurrentRow(row)
        self._show_proposal()

    def _refresh_runs(self) -> None:
        prev = self._selected_run_id()
        self._runs = [r for r in _items(self._state, "runs") if isinstance(r, dict)]
        rows = []
        for r in self._runs:
            prog = r.get("progress")
            mesh = r.get("mesh")
            rows.append(
                [
                    str(r.get("label", "")),
                    str(r.get("variant") or _DASH),
                    str(r.get("state", "")),
                    f"{round(float(prog) * 100)}%" if isinstance(prog, (int, float)) else _DASH,
                    "current" if r.get("current") else "historical (model changed)",
                    f"{mesh.get('nodes')} nodes, {mesh.get('elements')} elements"
                    if isinstance(mesh, Mapping)
                    else _DASH,
                    str(r.get("run_id", "")),
                ]
            )
        self.runs_table.blockSignals(True)
        _fill(self.runs_table, rows)
        self.runs_table.blockSignals(False)
        row = next((i for i, r in enumerate(self._runs) if str(r.get("run_id")) == prev), -1)
        if row < 0:
            row = next((i for i, r in enumerate(self._runs) if r.get("current")), -1)
        if row >= 0:
            self.runs_table.selectRow(row)
        else:
            self.runs_table.clearSelection()

    def _refresh_verdicts(self) -> None:
        prev = self.verdict_combo.currentData()
        self._verdicts = [v for v in _items(self._state, "verdicts") if isinstance(v, dict)]
        self.verdict_combo.blockSignals(True)
        self.verdict_combo.clear()
        for v in self._verdicts:
            self.verdict_combo.addItem(
                f"{v.get('label') or 'run'}",
                str(v.get("verdict_id", "")),
            )
        idx = self.verdict_combo.findData(prev) if prev is not None else -1
        self.verdict_combo.setCurrentIndex(idx if idx >= 0 else (0 if self._verdicts else -1))
        self.verdict_combo.blockSignals(False)
        self._show_verdict()

    def _refresh_reports(self) -> None:
        cur = self.reports_list.currentItem()
        prev = cur.data(Qt.ItemDataRole.UserRole) if cur is not None else None
        self.reports_list.blockSignals(True)
        self.reports_list.clear()
        for rep in _items(self._state, "reports"):
            item = QListWidgetItem(f"{rep.get('title', rep.get('id', ''))} — {rep.get('path', '')}")
            item.setData(Qt.ItemDataRole.UserRole, str(rep.get("path", "")))
            self.reports_list.addItem(item)
        self.reports_list.blockSignals(False)
        row = 0 if self.reports_list.count() else -1
        for i in range(self.reports_list.count()):
            if self.reports_list.item(i).data(Qt.ItemDataRole.UserRole) == prev:
                row = i
        self.reports_list.setCurrentRow(row)

    # ------------------------------------------------------------------ details

    def _selected_proposal(self) -> dict[str, Any] | None:
        pid = self._selected_proposal_id()
        return next((p for p in self._proposals if str(p.get("id")) == pid), None)

    def _selected_proposal_id(self) -> str | None:
        item = self.proposal_list.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def _show_proposal(self) -> None:
        p = self._selected_proposal()
        if p is None:
            self.proposal_detail.setPlainText("No proposal selected.")
            self._update_proposal_buttons()
            return
        word = _PROPOSAL_WORD.get(str(p.get("status")), str(p.get("status", "")).upper())
        lines = [f"{word}: {p.get('title', '')}"]
        if p.get("variant"):
            lines.append(f"Variant: {p['variant']}")
        if p.get("base_revision") is not None:
            lines.append(f"Based on model {rev_name(p['base_revision'])}")
        lines += ["", "Changes:"]
        lines += [f"  • {c}" for c in p.get("changes") or []] or ["  (none)"]
        lines += ["", "Targets:"]
        for i, tgt in enumerate(p.get("targets") or [], 1):
            lines.append(f"  Target {i}")
            if isinstance(tgt, Mapping):
                lines += [f"    {_key(k)}: {_fmt(v)}" for k, v in tgt.items() if k != "highlight"]
        if not p.get("targets"):
            lines.append("  (none)")
        lines += ["", "Assumptions:"]
        for a in p.get("assumptions") or []:
            mark = " (needs your decision)" if a.get("consequential") else ""
            lines.append(
                f"  • {a.get('subject', '')}: {_fmt(a.get('value'))} "
                f"(source: {a.get('source', _DASH)}){mark}"
            )
        if not p.get("assumptions"):
            lines.append("  (none)")
        lines += ["", "Would make historical:"]
        lines += [
            f"  • {i.get('run_id', '')} {i.get('label', '')}".rstrip()
            for i in p.get("invalidates") or []
        ] or ["  (nothing)"]
        needs = p.get("needs") or {}
        lines += ["", "Applying needs:"]
        if needs.get("allowed"):
            via = f" ({needs['via']})" if needs.get("via") else ""
            lines.append(f"  Allowed by policy/approval{via}")
        else:
            lines.append(f"  {needs.get('needs') or _DASH}")
        if p.get("stale_reason"):
            lines += ["", f"Stale: {p['stale_reason']}"]
        self.proposal_detail.setPlainText("\n".join(lines))
        self._update_proposal_buttons()

    def _first_highlight(self) -> Any:
        p = self._selected_proposal()
        for tgt in (p or {}).get("targets") or []:
            if isinstance(tgt, Mapping) and tgt.get("highlight"):
                return tgt["highlight"]
        return None

    def _update_proposal_buttons(self) -> None:
        p = self._selected_proposal()
        proposed = p is not None and p.get("status") == "proposed"
        self.approve_button.setEnabled(proposed)
        self.decline_button.setEnabled(proposed)
        self.proposal_locate_button.setEnabled(self._first_highlight() is not None)

    def _show_verdict(self) -> None:
        vid = self.verdict_combo.currentData()
        v = next((x for x in self._verdicts if str(x.get("verdict_id")) == vid), None)
        self.disposition_button.setEnabled(v is not None)
        if v is None:
            self.overall_label.setText("No verdict yet")
            _fill(self.requirements_table, [])
            return
        rows = []
        for r in v.get("rows") or []:
            unit = r.get("unit", "")
            obs = r.get("observed")
            mar = r.get("margin")
            rows.append(
                [
                    str(r.get("requirement", "")),
                    f"{r.get('operator', '')} {_num(r.get('limit', _DASH))} {unit}".strip(),
                    f"{_num(obs)} {unit}".strip() if obs is not None else _DASH,
                    f"{_num(mar)} {unit}".strip() if mar is not None else _DASH,
                    str(r.get("status", "")),
                    str(r.get("note", "")),
                ]
            )
        _fill(self.requirements_table, rows)
        overall = v.get("overall") or {}
        raw = str(overall.get("status", ""))
        text = f"Recommendation: {_OVERALL_WORD.get(raw.lower(), raw.replace('_', ' ') or _DASH)}"
        if overall.get("violated"):
            text += " — violated: " + ", ".join(str(x) for x in overall["violated"])
        if overall.get("blockers"):
            text += " — blockers: " + ", ".join(str(x) for x in overall["blockers"])
        if not overall.get("unqualified"):
            text += " — no unqualified recommendation is possible on this evidence"
        self.overall_label.setText(text)

    # ------------------------------------------------------------------ slots

    def _on_stop_clicked(self) -> None:
        if self._stopped:
            self.resume_requested.emit()
        else:
            self.stop_requested.emit()

    def _on_example_chosen(self, index: int) -> None:
        if self._refreshing or index <= 0:
            return
        self.input_edit.setPlainText(self.examples_combo.itemText(index))
        self.examples_combo.blockSignals(True)
        self.examples_combo.setCurrentIndex(0)
        self.examples_combo.blockSignals(False)

    def _on_send_clicked(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        self.input_edit.clear()
        self.send_requested.emit(text, self.attach_checkbox.isChecked())

    def _on_reply(self, did: str, edit: QLineEdit) -> None:
        text = edit.text().strip()
        if text:
            self.answer_requested.emit(did, {"text": text})

    def _on_proposal_selected(self, *_args: Any) -> None:
        if not self._refreshing:
            self._show_proposal()

    def _on_proposal_locate(self) -> None:
        handle = self._first_highlight()
        if handle is not None:
            self.locate_requested.emit(handle)

    def _on_approve(self) -> None:
        pid = self._selected_proposal_id()
        if pid is not None and self.approve_button.isEnabled():
            self.approve_requested.emit(pid)

    def _on_decline(self) -> None:
        pid = self._selected_proposal_id()
        if pid is None or not self.decline_button.isEnabled():
            return
        reason = self.decline_reason_provider()
        if reason is not None:
            self.decline_requested.emit(pid, reason)

    def _selected_run_id(self) -> str | None:
        rows = self.runs_table.selectionModel().selectedRows()
        if not rows or rows[0].row() >= len(self._runs):
            return None
        return str(self._runs[rows[0].row()].get("run_id"))

    def _update_run_buttons(self) -> None:
        rid = self._selected_run_id()
        run = next((r for r in self._runs if str(r.get("run_id")) == rid), None)
        state = run.get("state") if run else None
        self.cancel_run_button.setEnabled(state in ("queued", "running"))
        self.verify_run_button.setEnabled(state == "complete")
        self.open_run_button.setEnabled(state == "complete")
        err = (run or {}).get("error")
        self.run_error_label.setText(f"Error: {err}" if err else "")

    def _emit_run(self, signal: Any) -> None:
        rid = self._selected_run_id()
        if rid is not None:
            signal.emit(rid)

    def _on_disposition(self) -> None:
        vid = self.verdict_combo.currentData()
        if vid is not None:
            self.disposition_requested.emit(str(vid))

    def _update_report_buttons(self) -> None:
        self.open_report_button.setEnabled(self.reports_list.currentItem() is not None)

    def _on_open_report(self) -> None:
        item = self.reports_list.currentItem()
        if item is not None:
            self.open_report_requested.emit(str(item.data(Qt.ItemDataRole.UserRole)))
