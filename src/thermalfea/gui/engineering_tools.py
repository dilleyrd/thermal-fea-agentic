"""Associative engineering dock and controller (Spec 01 §5, F20, T09).

Provides :class:`EngineeringPanel`, :class:`EngineeringController`, and
:func:`attach_engineering` as a clean layer above :mod:`thermalfea.api`,
:class:`~thermalfea.gui.document.Document`, and :class:`~thermalfea.gui.scene.SceneView`.

All model mutations go exclusively through :meth:`Document.edit` or
:meth:`Document.preview_edit` / :meth:`Document.commit_preview`, and all viewport
interactions go exclusively through :meth:`SceneView.highlight`.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from thermalfea import api
from thermalfea.core.errors import ModelError, ThermalFEAError
from thermalfea.gui.document import Document
from thermalfea.gui.main_window import MainWindow
from thermalfea.gui.scene import SceneView
from thermalfea.model.model import Model, Part
from thermalfea.model.selections import Selection
from thermalfea.model.serialize import from_json, to_json
from thermalfea.model.vocabulary import entity_word
from thermalfea.post.results import Results

_log = logging.getLogger(__name__)

VIEW_DOCK_ACTION_ID = "view.dock.engineering"
TOOLS_ACTION_ID = "tools.engineering"
_MEASUREMENT_COLUMNS: tuple[str, ...] = (
    "Request",
    "Quantity",
    "SI Value",
    "Display Value",
    "Details",
    "Run",
)
_TEMPERATURE_QUANTITIES = frozenset(
    {"min_temperature", "max_temperature", "mean_temperature", "outlet_temperature"}
)
_POWER_QUANTITIES = frozenset({"boundary_heat", "contact_heat", "directed_heat", "duty"})


def _display_unit_for(model: Model, request: Mapping[str, Any]) -> str | None:
    """Return the model's display unit identifier for a measurement request."""
    explicit = request.get("unit")
    if isinstance(explicit, str) and explicit:
        return explicit
    key = request.get("quantity", request.get("kind"))
    if key in _TEMPERATURE_QUANTITIES:
        return model.display_units.temperature
    if key in _POWER_QUANTITIES:
        return model.display_units.power
    if key == "energy_balance":
        if request.get("source") == "relative_imbalance":
            return "1"
        return model.display_units.power
    return None


def _run_summary_text(path: Path, *, active: bool) -> str:
    """Format a run selector label showing run_id and completion status."""
    prefix = "Active" if active else "Historical"
    try:
        res = Results(path)
        run_id = res.run_id or "legacy"
        status = res.status
    except (ThermalFEAError, OSError):
        run_id = "unavailable"
        status = "missing"
    return f"{prefix}: {run_id} ({status}) - {path.name}"


def _format_selection_preview(model: Model, rec: dict[str, Any]) -> str:
    """Format a selection resolution record into human-readable preview text."""
    dim = int(rec.get("dim", 1))
    word = entity_word(dim, model)
    lines = [
        f"Selection: {rec.get('selection', '')} ({word})",
        (
            f"State: {rec.get('state', 'unknown')} | "
            f"Change: {rec.get('change', 'unknown')} | "
            f"Count: {rec.get('member_count', len(rec.get('tags', [])))}"
        ),
        f"Members: {rec.get('tags', [])}",
    ]
    owners = rec.get("owner_names") or rec.get("owners") or []
    lines.append(f"Owners: {owners}")

    geom = rec.get("geometric_measure")
    if isinstance(geom, dict) and geom.get("value") is not None:
        unit = f" {geom['unit']}" if geom.get("unit") else ""
        lines.append(f"Geometric measure: {geom['value']:.6g}{unit}")
    for key, label in (
        ("physical_area", "Physical area"),
        ("physical_volume", "Physical volume"),
    ):
        measure = rec.get(key)
        if isinstance(measure, dict) and measure.get("value") is not None:
            lines.append(
                f"{label}: {measure['value']:.6g} {measure.get('unit', '')} "
                f"({measure.get('basis', '')})"
            )
    mesh_info = rec.get("mesh")
    if isinstance(mesh_info, dict):
        lines.append(
            f"Mesh: entities={mesh_info.get('entity_count', 0)}, "
            f"nodes={mesh_info.get('node_count', 0)}"
            + (
                f", measure={mesh_info['measure']:.6g} {mesh_info.get('unit', '')}"
                if mesh_info.get("measure") is not None
                else ""
            )
        )

    reasons = rec.get("reasons", {})
    if reasons:
        lines.append("Reasons:")
        for tag, rlist in sorted(reasons.items(), key=lambda kv: str(kv[0])):
            lines.append(f"  #{tag}: {', '.join(str(r) for r in rlist)}")

    checks = rec.get("checks", [])
    if checks:
        lines.append("Checks:")
        for chk in checks:
            flag = "PASS" if chk.get("passed") else "FAIL"
            lines.append(f"  [{flag}] {chk.get('code', '')}: {chk.get('message', '')}")

    uses = rec.get("uses", [])
    lines.append(f"Uses: {uses if uses else 'none'}")

    issues = rec.get("issues", [])
    if issues:
        lines.append("Issues:")
        for issue in issues:
            lines.append(
                f"  [{issue.get('severity', 'error')}] "
                f"{issue.get('code', '')}: {issue.get('message', '')}"
            )
    repairs = rec.get("repair_options", [])
    if repairs:
        lines.append("Repair options:")
        for opt in repairs:
            lines.append(f"  - {opt}")
    return "\n".join(lines)


def _format_config_diff(diff: dict[str, Any]) -> str:
    """Format configuration comparison differences into readable text."""
    left = diff.get("left") or "Base model"
    right = diff.get("right") or "Base model"
    differences = diff.get("differences", {})
    lines = [f"Compare: {left} vs {right}"]
    if not differences:
        lines.append("No differences.")
        return "\n".join(lines)
    for category, entries in differences.items():
        lines.append(f"[{category}]")
        for key, change in entries.items():
            lines.append(
                f"  {key}: {change.get('left')!r} -> {change.get('right')!r}"
            )
    return "\n".join(lines)


def _format_audit_summary(
    audit: dict[str, Any],
    *,
    strict: bool,
    reviews: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Format global coverage audit metrics and recorded reviews into readable text."""
    glob = audit.get("global", {})
    lines = [
        f"Strict mode: {'enabled' if strict else 'disabled'}",
        f"Exterior area: {glob.get('exterior_area_m2', 0.0):.6g} m^2",
        f"Loaded area: {glob.get('loaded_area_m2', 0.0):.6g} m^2",
        f"Explicit insulation area: {glob.get('explicit_insulation_area_m2', 0.0):.6g} m^2",
        f"Implicit zero-flux area: {glob.get('implicit_zero_flux_area_m2', 0.0):.6g} m^2",
        f"Uncovered boundaries: {len(audit.get('uncovered_exteriors', []))}",
        f"Additive overlaps: {len(audit.get('additive_overlaps', []))}",
        f"Conflicting temperatures: {len(audit.get('conflicting_temperatures', []))}",
        f"Unanchored components: {len(audit.get('unanchored_components', []))}",
    ]
    if reviews:
        lines.append(f"Recorded reviews ({len(reviews)}):")
        for rev in reviews:
            scope_parts: list[str] = []
            if rev.get("build_id") is not None:
                scope_parts.append(f"build_id={rev['build_id']}")
            if rev.get("fingerprint") is not None:
                scope_parts.append(f"fingerprint={rev['fingerprint']}")
            if rev.get("revision") is not None:
                scope_parts.append(f"revision={rev['revision']}")
            scope = ", ".join(scope_parts) if scope_parts else "unscoped"
            lines.append(
                f"  - [{rev.get('code', '')}] {rev.get('subject', '')}: "
                f"{rev.get('reason', '')} ({scope})"
            )
    return "\n".join(lines)


def _parse_json_dict(
    text: str, field_name: str, *, allow_empty: bool = False
) -> dict[str, Any] | None:
    """Parse a JSON object string into a Python dict."""
    stripped = text.strip()
    if not stripped:
        return None if allow_empty else {}
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise ModelError(f"{field_name}: invalid JSON ({exc.msg})") from None
    if not isinstance(parsed, dict):
        raise ModelError(f"{field_name}: expected a JSON object")
    return parsed


class PartDialog(QDialog):
    """Modal dialog for creating, renaming, or duplicating a part."""

    def __init__(
        self,
        title: str,
        *,
        initial_name: str = "",
        domain_selections: Sequence[str] = (),
        selected_selections: Sequence[str] = (),
        show_selections: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit(initial_name, self)
        form.addRow("Part name:", self.name_edit)
        layout.addLayout(form)

        self.selections_label = QLabel("Domain selections (optional):", self)
        self.selections_list = QListWidget(self)
        self.selections_list.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        selected_set = set(selected_selections)
        for sel_name in domain_selections:
            item = QListWidgetItem(sel_name)
            item.setData(Qt.ItemDataRole.UserRole, sel_name)
            self.selections_list.addItem(item)
            if sel_name in selected_set:
                item.setSelected(True)
        self.selections_label.setVisible(show_selections)
        self.selections_list.setVisible(show_selections)
        layout.addWidget(self.selections_label)
        layout.addWidget(self.selections_list)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def part_name(self) -> str:
        """Return the trimmed part name."""
        return self.name_edit.text().strip()

    def selected_selections(self) -> list[str]:
        """Return the selected domain selection names."""
        return [
            str(item.data(Qt.ItemDataRole.UserRole) or item.text())
            for item in self.selections_list.selectedItems()
        ]


class DeletePartDialog(QDialog):
    """Modal dialog showing part dependencies and optional reassignment target."""

    def __init__(
        self,
        part: Part,
        users: Sequence[str],
        other_parts: Sequence[Part],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Delete part: {part.name}")
        layout = QVBoxLayout(self)

        self.part_label = QLabel(f"Part: {part.name} ({part.uid})", self)
        layout.addWidget(self.part_label)

        layout.addWidget(QLabel("Referenced by:", self))
        self.dependencies_text = QPlainTextEdit(self)
        self.dependencies_text.setReadOnly(True)
        self.dependencies_text.setPlainText(
            "\n".join(users) if users else "No active dependencies."
        )
        layout.addWidget(self.dependencies_text)

        form = QFormLayout()
        self.reassign_combo = QComboBox(self)
        self.reassign_combo.addItem("None (refuse if referenced)", None)
        for other in other_parts:
            self.reassign_combo.addItem(other.name, other.uid)
        form.addRow("Reassign references to:", self.reassign_combo)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def reassign_uid(self) -> str | None:
        """Return the chosen reassignment part UID or ``None``."""
        data = self.reassign_combo.currentData()
        return str(data) if isinstance(data, str) and data else None


class AttributeDialog(QDialog):
    """Modal dialog for creating or updating a typed attribute."""

    def __init__(
        self,
        model: Model,
        *,
        default_owner: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add typed attribute")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit(self)
        self.kind_combo = QComboBox(self)
        for kind in ("text", "number", "bool", "enum"):
            self.kind_combo.addItem(kind)
        self.value_edit = QLineEdit(self)
        self.allowed_edit = QLineEdit(self)
        self.allowed_edit.setPlaceholderText("Comma-separated values (enum only)")
        self.unit_edit = QLineEdit(self)
        self.unit_edit.setPlaceholderText("Optional, e.g. mm, degC")
        self.quantity_edit = QLineEdit(self)
        self.quantity_edit.setPlaceholderText("Optional, e.g. length")

        self.target_combo = QComboBox(self)
        for part in model.parts:
            self.target_combo.addItem(f"part:{part.name}", ("owner", part.uid))
        for sel_name in model.selections:
            self.target_combo.addItem(f"selection:{sel_name}", ("selection", sel_name))
        if default_owner is not None:
            idx = self.target_combo.findData(("owner", default_owner))
            if idx >= 0:
                self.target_combo.setCurrentIndex(idx)

        self.source_combo = QComboBox(self)
        for source in ("analyst", "measured", "case_input", "template"):
            self.source_combo.addItem(source)

        form.addRow("Name:", self.name_edit)
        form.addRow("Kind:", self.kind_combo)
        form.addRow("Value:", self.value_edit)
        form.addRow("Allowed (enum):", self.allowed_edit)
        form.addRow("Unit:", self.unit_edit)
        form.addRow("Quantity:", self.quantity_edit)
        form.addRow("Target:", self.target_combo)
        form.addRow("Source:", self.source_combo)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def parsed_payload(self) -> dict[str, Any]:
        """Validate and return keyword arguments for :meth:`EngineeringController.set_attribute`."""
        name = self.name_edit.text().strip()
        if not name:
            raise ModelError("attribute requires a non-empty name")
        kind = self.kind_combo.currentText()
        raw_val = self.value_edit.text().strip()
        value: Any
        if kind == "number":
            try:
                num = float(raw_val)
            except ValueError as exc:
                raise ModelError(
                    f"attribute {name!r}: expected numeric value, got {raw_val!r}"
                ) from exc
            if not math.isfinite(num):
                raise ModelError(f"attribute {name!r}: numeric value must be finite")
            value = num
        elif kind == "bool":
            lowered = raw_val.lower()
            if lowered in ("true", "1", "yes"):
                value = True
            elif lowered in ("false", "0", "no"):
                value = False
            else:
                raise ModelError(
                    f"attribute {name!r}: expected bool ('true'/'false'), got {raw_val!r}"
                )
        elif kind == "enum":
            value = raw_val
        else:
            value = self.value_edit.text()

        target = self.target_combo.currentData()
        if not isinstance(target, tuple) or len(target) != 2:
            raise ModelError("select a valid part or selection target")
        target_key, target_ref = target

        kwargs: dict[str, Any] = {
            "kind": kind,
            "source": self.source_combo.currentText(),
            target_key: target_ref,
        }
        unit = self.unit_edit.text().strip()
        if unit:
            kwargs["unit"] = unit
        quantity = self.quantity_edit.text().strip()
        if quantity:
            kwargs["quantity"] = quantity
        if kind == "enum":
            allowed = [s.strip() for s in self.allowed_edit.text().split(",") if s.strip()]
            if allowed:
                kwargs["allowed"] = allowed
        return {"name": name, "value": value, **kwargs}


class RecipeDialog(QDialog):
    """Modal dialog for creating or editing a declarative selection recipe."""

    def __init__(
        self,
        *,
        initial_name: str = "",
        initial_dim: int = 1,
        initial_recipe: Mapping[str, Any] | None = None,
        initial_expectations: Mapping[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Selection recipe")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit(initial_name, self)
        self.dim_combo = QComboBox(self)
        self.dim_combo.addItem("Curve (1)", 1)
        self.dim_combo.addItem("Surface (2)", 2)
        self.dim_combo.addItem("Point (0)", 0)
        dim_idx = self.dim_combo.findData(int(initial_dim))
        if dim_idx >= 0:
            self.dim_combo.setCurrentIndex(dim_idx)

        self.recipe_edit = QPlainTextEdit(self)
        self.recipe_edit.setPlainText(
            json.dumps(dict(initial_recipe) if initial_recipe is not None else {}, indent=2)
        )
        self.expectations_edit = QPlainTextEdit(self)
        self.expectations_edit.setPlaceholderText(
            'Optional JSON object, e.g. {"nonempty": true}'
        )
        if initial_expectations:
            self.expectations_edit.setPlainText(
                json.dumps(dict(initial_expectations), indent=2)
            )

        form.addRow("Selection name:", self.name_edit)
        form.addRow("Entity kind:", self.dim_combo)
        form.addRow("Recipe (JSON):", self.recipe_edit)
        form.addRow("Expectations (JSON):", self.expectations_edit)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def parsed_payload(self) -> tuple[str, int, dict[str, Any], dict[str, Any] | None]:
        """Validate and return ``(name, dim, recipe, expectations)``."""
        name = self.name_edit.text().strip()
        if not name:
            raise ModelError("selection recipe requires a non-empty name")
        dim = int(self.dim_combo.currentData())
        recipe = _parse_json_dict(self.recipe_edit.toPlainText(), "Recipe JSON") or {}
        expectations = _parse_json_dict(
            self.expectations_edit.toPlainText(), "Expectations JSON", allow_empty=True
        )
        return name, dim, recipe, expectations


class ReviewDialog(QDialog):
    """Modal dialog for recording a scoped engineering review exception."""

    def __init__(
        self,
        *,
        code: str = "",
        subject: str = "",
        reason: str = "",
        build_id: str | None = None,
        revision: int = 0,
        fingerprint: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Record scoped review")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.code_edit = QLineEdit(code, self)
        self.subject_edit = QLineEdit(subject, self)
        self.reason_edit = QPlainTextEdit(reason, self)
        self.reason_edit.setPlaceholderText("Written engineering justification...")
        self.scope_label = QLabel(
            f"Scope: build_id={build_id or 'unbuilt'} | "
            f"revision={revision} | fingerprint={fingerprint or 'n/a'}",
            self,
        )
        self.scope_label.setWordWrap(True)

        form.addRow("Issue code:", self.code_edit)
        form.addRow("Subject:", self.subject_edit)
        form.addRow("Reason:", self.reason_edit)
        form.addRow("Review scope:", self.scope_label)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def review_code(self) -> str:
        """Return the trimmed issue code."""
        return self.code_edit.text().strip()

    def review_subject(self) -> str:
        """Return the trimmed review subject."""
        return self.subject_edit.text().strip()

    def review_reason(self) -> str:
        """Return the trimmed written reason."""
        return self.reason_edit.toPlainText().strip()


class ConfigurationDialog(QDialog):
    """Modal dialog for creating or updating a named configuration."""

    def __init__(
        self,
        existing_configs: Sequence[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("New configuration")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.name_edit = QLineEdit(self)
        self.base_combo = QComboBox(self)
        self.base_combo.addItem("Base model", None)
        for cname in existing_configs:
            self.base_combo.addItem(cname, cname)
        self.description_edit = QLineEdit(self)
        self.parameters_edit = QPlainTextEdit("{}", self)
        self.materials_edit = QPlainTextEdit("{}", self)

        form.addRow("Name:", self.name_edit)
        form.addRow("Base:", self.base_combo)
        form.addRow("Description:", self.description_edit)
        form.addRow("Parameters (JSON):", self.parameters_edit)
        form.addRow("Materials (JSON):", self.materials_edit)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def parsed_payload(self) -> dict[str, Any]:
        """Validate and return arguments for :meth:`EngineeringController.define_configuration`."""
        name = self.name_edit.text().strip()
        if not name:
            raise ModelError("configuration name must be non-empty")
        params = _parse_json_dict(
            self.parameters_edit.toPlainText(), "Parameters JSON", allow_empty=True
        )
        mats = _parse_json_dict(
            self.materials_edit.toPlainText(), "Materials JSON", allow_empty=True
        )
        base = self.base_combo.currentData()
        return {
            "name": name,
            "base": str(base) if isinstance(base, str) and base else None,
            "description": self.description_edit.text().strip(),
            "parameters": params if params else None,
            "materials": mats if mats else None,
        }


class MaterializeDialog(QDialog):
    """Modal dialog for exporting a materialized configuration or applying it to the document."""

    def __init__(
        self,
        config_names: Sequence[str] = (),
        *,
        initial_config: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Materialize configuration")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        self.config_combo = QComboBox(self)
        self.config_combo.addItem("Base model", None)
        for cname in config_names:
            self.config_combo.addItem(cname, cname)
        if initial_config is not None:
            idx = self.config_combo.findData(initial_config)
            if idx >= 0:
                self.config_combo.setCurrentIndex(idx)

        self.apply_checkbox = QCheckBox("Apply to current document", self)
        self.apply_checkbox.setChecked(False)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(self)
        self.path_edit.setPlaceholderText("Standalone .tfea file path")
        self.browse_button = QPushButton("Browse...", self)
        self.browse_button.clicked.connect(self._browse_path)
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(self.browse_button)

        self.apply_checkbox.toggled.connect(self._sync_path_enabled)
        self._sync_path_enabled(False)

        form.addRow("Configuration:", self.config_combo)
        form.addRow("", self.apply_checkbox)
        form.addRow("Output file:", path_row)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _sync_path_enabled(self, checked: bool) -> None:
        self.path_edit.setEnabled(not checked)
        self.browse_button.setEnabled(not checked)

    def _browse_path(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save materialized model",
            self.path_edit.text().strip(),
            "ThermalFEA models (*.tfea);;All files (*)",
        )
        if chosen:
            self.path_edit.setText(chosen)

    def config_name(self) -> str | None:
        """Return the selected configuration name or ``None`` for base model."""
        data = self.config_combo.currentData()
        return str(data) if isinstance(data, str) and data else None


class SaveTemplateDialog(QDialog):
    """Modal dialog for saving a versioned analysis template."""

    def __init__(
        self,
        default_name: str,
        *,
        default_required: Sequence[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Save analysis template")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(self)
        self.path_edit.setPlaceholderText("Template .json file path")
        self.browse_button = QPushButton("Browse...", self)
        self.browse_button.clicked.connect(self._browse_path)
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(self.browse_button)

        self.name_edit = QLineEdit(default_name, self)
        self.version_edit = QLineEdit("1.0.0", self)
        self.required_inputs_edit = QLineEdit(", ".join(default_required), self)
        self.required_inputs_edit.setPlaceholderText("Comma-separated parameter names")
        self.description_edit = QLineEdit(self)

        form.addRow("Template file:", path_row)
        form.addRow("Template name:", self.name_edit)
        form.addRow("Version:", self.version_edit)
        form.addRow("Required inputs:", self.required_inputs_edit)
        form.addRow("Description:", self.description_edit)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _browse_path(self) -> None:
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save analysis template",
            self.path_edit.text().strip(),
            "JSON templates (*.json);;All files (*)",
        )
        if chosen:
            self.path_edit.setText(chosen)

    def required_inputs(self) -> list[str] | None:
        """Return parsed required input names or ``None`` when blank."""
        raw = self.required_inputs_edit.text().strip()
        if not raw:
            return None
        return [item.strip() for item in raw.split(",") if item.strip()]


class InstantiateTemplateDialog(QDialog):
    """Modal dialog for instantiating a model from a saved template."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Instantiate analysis template")
        layout = QVBoxLayout(self)

        form = QFormLayout()
        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(self)
        self.path_edit.setPlaceholderText("Template .json file path")
        self.browse_button = QPushButton("Browse...", self)
        self.browse_button.clicked.connect(self._browse_path)
        path_row.addWidget(self.path_edit, stretch=1)
        path_row.addWidget(self.browse_button)

        self.case_name_edit = QLineEdit(self)
        self.case_name_edit.setPlaceholderText("Optional case name")
        self.inputs_edit = QPlainTextEdit("{}", self)
        self.load_checkbox = QCheckBox("Load into current document", self)
        self.load_checkbox.setChecked(True)

        form.addRow("Template file:", path_row)
        form.addRow("Case name:", self.case_name_edit)
        form.addRow("Inputs (JSON):", self.inputs_edit)
        form.addRow("", self.load_checkbox)
        layout.addLayout(form)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)

    def _browse_path(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Open analysis template",
            self.path_edit.text().strip(),
            "JSON templates (*.json);;All files (*)",
        )
        if chosen:
            self.path_edit.setText(chosen)

    def parsed_inputs(self) -> dict[str, float]:
        """Parse template input overrides as a ``dict[str, float]``."""
        raw = _parse_json_dict(self.inputs_edit.toPlainText(), "Inputs JSON") or {}
        out: dict[str, float] = {}
        for k, v in raw.items():
            if (
                isinstance(v, bool)
                or not isinstance(v, (int, float))
                or not math.isfinite(float(v))
            ):
                raise ModelError(f"template input {k!r} must be a finite number")
            out[str(k)] = float(v)
        return out


class EngineeringPanel(QWidget):
    """Associative engineering workspace panel with 5 focused tabs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Top status bar
        status_row = QHBoxLayout()
        self.status_label = QLabel("Stale (Geometry/Mesh/Results)", self)
        self.status_label.setObjectName("EngineeringStatusLabel")
        self.status_label.setWordWrap(True)
        self.strict_checkbox = QCheckBox("Strict mode", self)
        status_row.addWidget(self.status_label, stretch=1)
        status_row.addWidget(self.strict_checkbox)
        root.addLayout(status_row)

        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs, stretch=1)

        # Tab 1: Parts & Attributes
        parts_tab = QWidget(self.tabs)
        parts_layout = QVBoxLayout(parts_tab)
        parts_box = QGroupBox("Parts", parts_tab)
        parts_box_layout = QVBoxLayout(parts_box)
        self.parts_list = QListWidget(parts_box)
        parts_box_layout.addWidget(self.parts_list)
        parts_btn_row = QHBoxLayout()
        self.new_part_button = QPushButton("New part...", parts_box)
        self.rename_part_button = QPushButton("Rename...", parts_box)
        self.duplicate_part_button = QPushButton("Duplicate...", parts_box)
        self.delete_part_button = QPushButton("Delete...", parts_box)
        for btn in (
            self.new_part_button,
            self.rename_part_button,
            self.duplicate_part_button,
            self.delete_part_button,
        ):
            parts_btn_row.addWidget(btn)
        parts_box_layout.addLayout(parts_btn_row)
        parts_layout.addWidget(parts_box)

        attrs_box = QGroupBox("Typed attributes", parts_tab)
        attrs_box_layout = QVBoxLayout(attrs_box)
        self.attributes_list = QListWidget(attrs_box)
        attrs_box_layout.addWidget(self.attributes_list)
        attrs_btn_row = QHBoxLayout()
        self.add_attribute_button = QPushButton("Add attribute...", attrs_box)
        attrs_btn_row.addWidget(self.add_attribute_button)
        attrs_btn_row.addStretch(1)
        attrs_box_layout.addLayout(attrs_btn_row)
        parts_layout.addWidget(attrs_box)
        self.tabs.addTab(parts_tab, "Parts & Attributes")

        # Tab 2: Selection Rules
        sels_tab = QWidget(self.tabs)
        sels_layout = QVBoxLayout(sels_tab)
        sels_box = QGroupBox("Selections & recipes", sels_tab)
        sels_box_layout = QVBoxLayout(sels_box)
        self.selections_list = QListWidget(sels_box)
        sels_box_layout.addWidget(self.selections_list)
        sels_btn_row = QHBoxLayout()
        self.preview_button = QPushButton("Preview selection", sels_box)
        self.define_recipe_button = QPushButton("New / Edit recipe...", sels_box)
        sels_btn_row.addWidget(self.preview_button)
        sels_btn_row.addWidget(self.define_recipe_button)
        sels_box_layout.addLayout(sels_btn_row)
        sels_layout.addWidget(sels_box)

        preview_box = QGroupBox("Selection preview", sels_tab)
        preview_box_layout = QVBoxLayout(preview_box)
        self.preview_text = QPlainTextEdit(preview_box)
        self.preview_text.setReadOnly(True)
        preview_box_layout.addWidget(self.preview_text)
        sels_layout.addWidget(preview_box)
        self.tabs.addTab(sels_tab, "Selection Rules")

        # Tab 3: Interfaces & Audit
        audit_tab = QWidget(self.tabs)
        audit_layout = QVBoxLayout(audit_tab)
        iface_box = QGroupBox("Shared interfaces", audit_tab)
        iface_box_layout = QVBoxLayout(iface_box)
        self.interfaces_list = QListWidget(iface_box)
        iface_box_layout.addWidget(self.interfaces_list)
        audit_layout.addWidget(iface_box)

        uncov_box = QGroupBox("Uncovered exterior boundaries", audit_tab)
        uncov_box_layout = QVBoxLayout(uncov_box)
        self.uncovered_list = QListWidget(uncov_box)
        uncov_box_layout.addWidget(self.uncovered_list)
        audit_layout.addWidget(uncov_box)

        audit_btn_row = QHBoxLayout()
        self.record_review_button = QPushButton("Record review...", audit_tab)
        audit_btn_row.addWidget(self.record_review_button)
        audit_btn_row.addStretch(1)
        audit_layout.addLayout(audit_btn_row)

        summary_box = QGroupBox("Audit summary", audit_tab)
        summary_box_layout = QVBoxLayout(summary_box)
        self.audit_summary = QPlainTextEdit(summary_box)
        self.audit_summary.setReadOnly(True)
        summary_box_layout.addWidget(self.audit_summary)
        audit_layout.addWidget(summary_box)
        self.tabs.addTab(audit_tab, "Interfaces & Audit")

        # Tab 4: Parameters & Configs
        params_tab = QWidget(self.tabs)
        params_layout = QVBoxLayout(params_tab)
        param_box = QGroupBox("Parameters (SI)", params_tab)
        param_box_layout = QVBoxLayout(param_box)
        self.params_list = QListWidget(param_box)
        param_box_layout.addWidget(self.params_list)
        params_layout.addWidget(param_box)

        cfg_box = QGroupBox("Configurations", params_tab)
        cfg_box_layout = QVBoxLayout(cfg_box)
        self.configs_list = QListWidget(cfg_box)
        cfg_box_layout.addWidget(self.configs_list)
        cfg_btn_row = QHBoxLayout()
        self.new_config_button = QPushButton("New config...", cfg_box)
        self.materialize_config_button = QPushButton("Materialize...", cfg_box)
        self.save_template_button = QPushButton("Save template...", cfg_box)
        self.instantiate_template_button = QPushButton("Instantiate template...", cfg_box)
        for btn in (
            self.new_config_button,
            self.materialize_config_button,
            self.save_template_button,
            self.instantiate_template_button,
        ):
            cfg_btn_row.addWidget(btn)
        cfg_box_layout.addLayout(cfg_btn_row)
        cmp_row = QHBoxLayout()
        self.compare_left_combo = QComboBox(cfg_box)
        self.compare_right_combo = QComboBox(cfg_box)
        self.compare_button = QPushButton("Compare", cfg_box)
        cmp_row.addWidget(self.compare_left_combo, stretch=1)
        cmp_row.addWidget(self.compare_right_combo, stretch=1)
        cmp_row.addWidget(self.compare_button)
        cfg_box_layout.addLayout(cmp_row)
        self.compare_text = QPlainTextEdit(cfg_box)
        self.compare_text.setReadOnly(True)
        cfg_box_layout.addWidget(self.compare_text)
        params_layout.addWidget(cfg_box)
        self.tabs.addTab(params_tab, "Parameters & Configs")

        # Tab 5: Runs & Criteria
        runs_tab = QWidget(self.tabs)
        runs_layout = QVBoxLayout(runs_tab)
        run_row = QHBoxLayout()
        run_row.addWidget(QLabel("Run:", runs_tab))
        self.runs_combo = QComboBox(runs_tab)
        run_row.addWidget(self.runs_combo, stretch=1)
        self.evaluate_criteria_button = QPushButton("Evaluate criteria", runs_tab)
        run_row.addWidget(self.evaluate_criteria_button)
        runs_layout.addLayout(run_row)

        meas_box = QGroupBox("Measurements", runs_tab)
        meas_box_layout = QVBoxLayout(meas_box)
        self.measurements_table = QTableWidget(0, len(_MEASUREMENT_COLUMNS), meas_box)
        self.measurements_table.setHorizontalHeaderLabels(list(_MEASUREMENT_COLUMNS))
        self.measurements_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.measurements_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.measurements_table.verticalHeader().setVisible(False)
        header = self.measurements_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        meas_box_layout.addWidget(self.measurements_table)
        runs_layout.addWidget(meas_box)

        crit_box = QGroupBox("Criteria verdicts", runs_tab)
        crit_box_layout = QVBoxLayout(crit_box)
        self.criteria_list = QListWidget(crit_box)
        crit_box_layout.addWidget(self.criteria_list)
        runs_layout.addWidget(crit_box)
        self.tabs.addTab(runs_tab, "Runs & Criteria")


class EngineeringController(QObject):
    """Controller owning the Engineering dock, state sync, and API actions."""

    def __init__(
        self,
        window: MainWindow,
        document: Document,
        view: SceneView | None = None,
    ) -> None:
        super().__init__(window)
        self.window = window
        self.document = document
        self.view = view
        self.panel = EngineeringPanel(window)
        self.dock = QDockWidget("Engineering", window)
        self.dock.setObjectName("EngineeringDock")
        self.dock.setWidget(self.panel)
        self._last_audit: dict[str, Any] | None = None
        self._last_audit_selection: dict[str, Any] | None = None
        self._active_dialog: QDialog | None = None
        self._ad_hoc_measurements: list[dict[str, Any]] = []

        # View & Tools menu actions
        toggle_action = self.dock.toggleViewAction()
        window.actions[VIEW_DOCK_ACTION_ID] = toggle_action
        window.menus["view"].addAction(toggle_action)

        tools_action = QAction("Engineering...", window)
        tools_action.setToolTip(
            "Open the Engineering panel for parts, selections, audit, configs, and criteria."
        )
        tools_action.triggered.connect(lambda _checked=False: self.show_dock())
        window.actions[TOOLS_ACTION_ID] = tools_action
        window.menus["tools"].addAction(tools_action)

        # Document signals
        document.model_changed.connect(self._on_model_changed)
        document.geometry_built.connect(self.refresh)
        document.mesh_changed.connect(self.refresh)
        document.results_changed.connect(self._on_results_changed)
        document.stale_changed.connect(self.refresh)

        # Panel interactions
        self.panel.strict_checkbox.toggled.connect(self._on_strict_toggled)
        self.panel.new_part_button.clicked.connect(
            lambda _checked=False: self._open_new_part_dialog()
        )
        self.panel.rename_part_button.clicked.connect(
            lambda _checked=False: self._open_rename_part_dialog()
        )
        self.panel.duplicate_part_button.clicked.connect(
            lambda _checked=False: self._open_duplicate_part_dialog()
        )
        self.panel.delete_part_button.clicked.connect(
            lambda _checked=False: self._open_delete_part_dialog()
        )
        self.panel.add_attribute_button.clicked.connect(
            lambda _checked=False: self._open_add_attribute_dialog()
        )
        self.panel.selections_list.currentItemChanged.connect(
            lambda cur, _prev: self._on_selection_item_activated(cur)
        )
        self.panel.selections_list.itemClicked.connect(self._on_selection_item_activated)
        self.panel.preview_button.clicked.connect(
            lambda _checked=False: self._preview_selected_item()
        )
        self.panel.define_recipe_button.clicked.connect(
            lambda _checked=False: self._open_recipe_dialog()
        )
        self.panel.interfaces_list.currentItemChanged.connect(
            lambda cur, _prev: self._highlight_curve_item(cur)
        )
        self.panel.interfaces_list.itemClicked.connect(self._highlight_curve_item)
        self.panel.uncovered_list.currentItemChanged.connect(
            lambda cur, _prev: self._highlight_curve_item(cur)
        )
        self.panel.uncovered_list.itemClicked.connect(self._highlight_curve_item)
        self.panel.record_review_button.clicked.connect(
            lambda _checked=False: self._open_review_dialog()
        )
        self.panel.new_config_button.clicked.connect(
            lambda _checked=False: self._open_config_dialog()
        )
        self.panel.materialize_config_button.clicked.connect(
            lambda _checked=False: self._open_materialize_dialog()
        )
        self.panel.save_template_button.clicked.connect(
            lambda _checked=False: self._open_save_template_dialog()
        )
        self.panel.instantiate_template_button.clicked.connect(
            lambda _checked=False: self._open_instantiate_template_dialog()
        )
        self.panel.compare_button.clicked.connect(
            lambda _checked=False: self._on_compare_clicked()
        )
        self.panel.runs_combo.currentIndexChanged.connect(self._on_run_combo_changed)
        self.panel.evaluate_criteria_button.clicked.connect(
            lambda _checked=False: self._on_evaluate_criteria_clicked()
        )

        self.refresh()

    # ------------------------------------------------------------------ dock visibility
    def show_dock(self) -> None:
        """Show and raise the Engineering dock."""
        self.dock.show()
        self.dock.raise_()

    # ------------------------------------------------------------------ signal handlers
    def _on_model_changed(self) -> None:
        self._ad_hoc_measurements.clear()
        self.refresh()

    def _on_results_changed(self) -> None:
        self._ad_hoc_measurements.clear()
        self.refresh(select_active_run=True)

    def _on_strict_toggled(self, checked: bool) -> None:
        if bool(checked) != bool(self.document.model.strict):
            try:
                self.set_strict(checked)
            except ThermalFEAError as exc:
                self.window.show_error("Strict mode", str(exc))
                self.refresh()

    def _on_selection_item_activated(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(name, str) or not name or self.document.built is None:
            return
        try:
            self.preview_selection(name)
        except ThermalFEAError as exc:
            self.panel.preview_text.setPlainText(str(exc))

    def _preview_selected_item(self) -> None:
        item = self.panel.selections_list.currentItem()
        if item is None:
            return
        name = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(name, str) or not name:
            return
        try:
            self.preview_selection(name)
        except ThermalFEAError as exc:
            self.window.show_error("Selection preview", str(exc))

    def _highlight_curve_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, dict):
            self._last_audit_selection = dict(data)
            if self.view is not None and "curve" in data:
                self.view.highlight(1, [int(data["curve"])])

    def _on_compare_clicked(self) -> None:
        left = self.panel.compare_left_combo.currentData()
        right = self.panel.compare_right_combo.currentData()
        try:
            self.compare_configurations(left, right)
        except ThermalFEAError as exc:
            self.window.show_error("Configuration comparison", str(exc))

    def _on_run_combo_changed(self, _index: int) -> None:
        self._ad_hoc_measurements.clear()
        self._refresh_status()
        self._refresh_runs_outputs()

    def _on_evaluate_criteria_clicked(self) -> None:
        try:
            self.evaluate_criteria()
        except ThermalFEAError as exc:
            self.window.show_error("Evaluate criteria", str(exc))

    # ------------------------------------------------------------------ refresh
    def refresh(self, *, select_active_run: bool = False) -> None:
        """Synchronize all panel widgets with the document's live state."""
        resolution = self._safe_resolve_case()
        self._refresh_runs_combo(select_active=select_active_run)
        self._refresh_status(resolution)
        self._refresh_parts_and_attributes(resolution)
        self._refresh_selections(resolution)
        self._refresh_audit_tab()
        self._refresh_parameters_and_configs()
        self._refresh_runs_outputs()

    def _safe_resolve_case(self) -> tuple[Any | None, bool]:
        doc = self.document
        if doc.built is None:
            return None, False
        try:
            res = api.resolve_case(doc.model, doc.built, doc.mesh, apply=False)
            unresolved = any(
                rec.get("state") in ("blocked", "ambiguous", "missing")
                for rec in res.selections.values()
            )
            return res, unresolved
        except ModelError:
            return None, True

    def _refresh_status(
        self, resolved_info: tuple[Any | None, bool] | None = None
    ) -> None:
        doc = self.document
        if resolved_info is None:
            resolved_info = self._safe_resolve_case()
        _res, unresolved = resolved_info

        stale_parts: list[str] = []
        if doc.geometry_stale:
            stale_parts.append("Geometry")
        if doc.mesh_stale:
            stale_parts.append("Mesh")
        if doc.results_stale:
            stale_parts.append("Results")
        badges = [f"Stale ({'/'.join(stale_parts)})" if stale_parts else "Current"]

        if any(not part.selections for part in doc.model.parts):
            badges.append("Draft")
        if unresolved:
            badges.append("Unresolved")
        if self.is_historical_run():
            badges.append("Historical")

        self.panel.status_label.setText(" | ".join(badges))
        cb = self.panel.strict_checkbox
        cb.blockSignals(True)
        try:
            cb.setChecked(bool(doc.model.strict))
        finally:
            cb.blockSignals(False)

    def _refresh_parts_and_attributes(
        self, resolved_info: tuple[Any | None, bool]
    ) -> None:
        doc = self.document
        model = doc.model
        resolution, _ = resolved_info

        parts_list = self.panel.parts_list
        prev_part_uid = (
            parts_list.currentItem().data(Qt.ItemDataRole.UserRole)
            if parts_list.currentItem() is not None
            else None
        )
        parts_list.blockSignals(True)
        try:
            parts_list.clear()
            selected_row = -1
            for idx, part in enumerate(model.parts):
                tags: list[str] = []
                if not part.selections:
                    tags.append("draft")
                resolved_tags: set[int] = set()
                vol_sum = 0.0
                has_vol = bool(part.selections) and resolution is not None
                for sel_name in part.selections:
                    if resolution is not None and sel_name in resolution.selections:
                        srec = resolution.selections[sel_name]
                        resolved_tags.update(srec.get("tags", []))
                        pvol = srec.get("physical_volume")
                        if isinstance(pvol, dict) and pvol.get("value") is not None:
                            vol_sum += float(pvol["value"])
                        else:
                            has_vol = False
                    else:
                        has_vol = False
                if len(part.selections) > 1 or len(resolved_tags) > 1:
                    tags.append("multi-domain")

                sels_text = ", ".join(part.selections) if part.selections else "none"
                tag_text = f" [{', '.join(tags)}]" if tags else ""
                vol_text = f" | vol={vol_sum:.6g} m^3" if has_vol else ""
                item = QListWidgetItem(
                    f"{part.name}{tag_text} | selections: {sels_text}{vol_text}"
                )
                item.setData(Qt.ItemDataRole.UserRole, part.uid)
                parts_list.addItem(item)
                if part.uid == prev_part_uid:
                    selected_row = idx
            if selected_row >= 0:
                parts_list.setCurrentRow(selected_row)
        finally:
            parts_list.blockSignals(False)

        part_names = {p.uid: p.name for p in model.parts}
        attrs_list = self.panel.attributes_list
        attrs_list.blockSignals(True)
        try:
            attrs_list.clear()
            for attr in model.attributes:
                owner = attr.get("owner")
                sel = attr.get("selection")
                target = (
                    f"part:{part_names.get(owner, owner)}"
                    if owner
                    else f"selection:{sel}"
                )
                unit = f" {attr['unit']}" if attr.get("unit") else ""
                kind = attr.get("kind", "")
                kind_tag = f" ({kind})" if kind else ""
                rev = attr.get("review_status", "unreviewed")
                item = QListWidgetItem(
                    f"{attr.get('name', '')} = {attr.get('value')!r}{unit}{kind_tag} "
                    f"| {target} | {rev}"
                )
                item.setData(Qt.ItemDataRole.UserRole, attr.get("uid", ""))
                attrs_list.addItem(item)
        finally:
            attrs_list.blockSignals(False)

    def _refresh_selections(self, resolved_info: tuple[Any | None, bool]) -> None:
        doc = self.document
        model = doc.model
        resolution, _ = resolved_info
        sels_list = self.panel.selections_list
        prev_sel = (
            sels_list.currentItem().data(Qt.ItemDataRole.UserRole)
            if sels_list.currentItem() is not None
            else None
        )
        sels_list.blockSignals(True)
        try:
            sels_list.clear()
            selected_row = -1
            for idx, (name, sel) in enumerate(model.selections.items()):
                word = entity_word(sel.dim, model)
                if resolution is not None and name in resolution.selections:
                    rec = resolution.selections[name]
                    state = rec.get("state", "unknown")
                    count = rec.get("member_count", len(rec.get("tags", [])))
                    change = rec.get("change", "")
                    measure = rec.get("physical_area") or rec.get("physical_volume")
                    if isinstance(measure, dict) and measure.get("value") is not None:
                        meas_text = f"{measure['value']:.6g} {measure.get('unit', '')}"
                    else:
                        meas_text = "n/a"
                else:
                    state = "unbuilt"
                    count = len(sel.tags)
                    change = ""
                    meas_text = "n/a"
                parts = [f"{name} ({word}) [{state}] count={count}", meas_text]
                if change:
                    parts.append(change)
                item = QListWidgetItem(" | ".join(parts))
                item.setData(Qt.ItemDataRole.UserRole, name)
                sels_list.addItem(item)
                if name == prev_sel:
                    selected_row = idx
            if selected_row >= 0:
                sels_list.setCurrentRow(selected_row)
        finally:
            sels_list.blockSignals(False)

    def _refresh_audit_tab(self) -> None:
        doc = self.document
        iface_list = self.panel.interfaces_list
        uncov_list = self.panel.uncovered_list
        self._last_audit_selection = None
        iface_list.blockSignals(True)
        uncov_list.blockSignals(True)
        try:
            iface_list.clear()
            uncov_list.clear()
            if doc.built is None:
                self._last_audit = None
                self.panel.audit_summary.setPlainText(
                    "Build geometry to run interface and boundary coverage audit."
                )
                return
            try:
                audit = api.coverage_audit(doc.model, doc.built, doc.mesh)
            except ThermalFEAError as exc:
                self._last_audit = None
                self.panel.audit_summary.setPlainText(f"Audit unavailable: {exc}")
                return
            self._last_audit = audit

            for iface in audit.get("interfaces", {}).get("interfaces", []):
                curve = int(iface["curve"])
                side_texts = []
                for side in iface.get("sides", []):
                    pname = side.get("part_name") or "unowned"
                    area = side.get("area")
                    area_str = f"{area:.6g} m^2" if area is not None else "n/a"
                    side_texts.append(f"{pname}: {area_str}")
                rev = "reviewed" if iface.get("reviewed") else "unreviewed"
                unequal = " | unequal thickness" if iface.get("unequal_thickness") else ""
                text = (
                    f"Boundary #{curve} | {iface.get('classification')} | "
                    f"{iface.get('treatment')} | {', '.join(side_texts)} | {rev}{unequal}"
                )
                item = QListWidgetItem(text)
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    {
                        "curve": curve,
                        "subject": iface.get("subject", f"curve:{curve}"),
                        "code": "unreviewed-continuity",
                    },
                )
                iface_list.addItem(item)

            for entry in audit.get("uncovered_exteriors", []):
                curve = int(entry["curve"])
                pname = entry.get("part_name") or "unowned"
                area = entry.get("area")
                area_str = f"{area:.6g} m^2" if area is not None else "n/a"
                rev = "reviewed" if entry.get("reviewed") else "unreviewed"
                item = QListWidgetItem(
                    f"Boundary #{curve} | {pname} | {area_str} | {rev}"
                )
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    {
                        "curve": curve,
                        "subject": f"curve:{curve}",
                        "code": "uncovered-exterior",
                    },
                )
                uncov_list.addItem(item)

            self.panel.audit_summary.setPlainText(
                _format_audit_summary(
                    audit,
                    strict=bool(doc.model.strict),
                    reviews=doc.model.reviews,
                )
            )
        finally:
            iface_list.blockSignals(False)
            uncov_list.blockSignals(False)

    def _refresh_parameters_and_configs(self) -> None:
        model = self.document.model
        params_list = self.panel.params_list
        params_list.blockSignals(True)
        try:
            params_list.clear()
            try:
                si_values = api.evaluate_parameters(model)
                eval_error = None
            except ModelError as exc:
                si_values = {}
                eval_error = str(exc)
            for pname, spec in model.parameters.items():
                unit = spec.get("unit", "1")
                src = (
                    f"expr={spec['expression']}"
                    if spec.get("expression") is not None
                    else f"default={spec.get('default')}"
                )
                if pname in si_values:
                    val_str = f"{si_values[pname]:.6g} SI"
                elif eval_error:
                    val_str = "unresolved"
                else:
                    val_str = "unset"
                params_list.addItem(f"{pname} = {val_str} (unit={unit}, {src})")
            if eval_error and not model.parameters:
                params_list.addItem(f"Parameter error: {eval_error}")
        finally:
            params_list.blockSignals(False)

        configs_list = self.panel.configs_list
        left_combo = self.panel.compare_left_combo
        right_combo = self.panel.compare_right_combo
        prev_left = left_combo.currentData()
        prev_right = right_combo.currentData()
        configs_list.blockSignals(True)
        left_combo.blockSignals(True)
        right_combo.blockSignals(True)
        try:
            configs_list.clear()
            left_combo.clear()
            right_combo.clear()
            left_combo.addItem("Base model", None)
            right_combo.addItem("Base model", None)
            for cname, cfg in model.configurations.items():
                base = cfg.get("base")
                desc = cfg.get("description", "")
                base_str = f" (base: {base})" if base else ""
                desc_str = f" - {desc}" if desc else ""
                item = QListWidgetItem(f"{cname}{base_str}{desc_str}")
                item.setData(Qt.ItemDataRole.UserRole, cname)
                configs_list.addItem(item)
                left_combo.addItem(cname, cname)
                right_combo.addItem(cname, cname)
            idx_l = left_combo.findData(prev_left)
            if idx_l >= 0:
                left_combo.setCurrentIndex(idx_l)
            idx_r = right_combo.findData(prev_right)
            if idx_r >= 0:
                right_combo.setCurrentIndex(idx_r)
        finally:
            configs_list.blockSignals(False)
            left_combo.blockSignals(False)
            right_combo.blockSignals(False)

    def _refresh_runs_combo(self, *, select_active: bool = False) -> None:
        doc = self.document
        combo = self.panel.runs_combo
        prev_data = combo.currentData()
        prev_resolved = Path(prev_data).resolve() if prev_data is not None else None

        entries: list[tuple[str, Path]] = []
        if doc.results_path is not None:
            entries.append((_run_summary_text(doc.results_path, active=True), doc.results_path))
        for hist_path in doc.result_history:
            p = Path(hist_path)
            if doc.results_path is not None and p.resolve() == doc.results_path.resolve():
                continue
            entries.append((_run_summary_text(p, active=False), p))

        combo.blockSignals(True)
        try:
            combo.clear()
            for label, path in entries:
                combo.addItem(label, path)
            if combo.count() > 0:
                chosen = 0
                if not select_active and prev_resolved is not None:
                    for idx in range(combo.count()):
                        item_path = combo.itemData(idx)
                        if item_path is not None and Path(item_path).resolve() == prev_resolved:
                            chosen = idx
                            break
                combo.setCurrentIndex(chosen)
        finally:
            combo.blockSignals(False)

    def _refresh_runs_outputs(self) -> None:
        model = self.document.model
        run_path = self.selected_run_path()
        table = self.panel.measurements_table
        crit_list = self.panel.criteria_list

        table.setRowCount(0)
        rows: list[dict[str, Any]] = []
        if run_path is not None and run_path.is_file():
            for req in model.requests:
                try:
                    rows.append(self.evaluate_measurement(req, run_path=run_path, _record=False))
                except ThermalFEAError as exc:
                    rows.append({
                        "request": req.get("name") or req.get("uid") or "",
                        "quantity": req.get("quantity", req.get("kind", "")),
                        "status": "unavailable",
                        "reason": str(exc),
                    })
            for rec in self._ad_hoc_measurements:
                rows.append(rec)
        self._populate_measurements_table(rows)

        crit_list.blockSignals(True)
        try:
            crit_list.clear()
            if run_path is None or not run_path.is_file():
                crit_list.addItem("Overall status: unevaluated (no results)")
                for crit in model.criteria:
                    crit_list.addItem(
                        f"{crit.get('name', crit.get('request', ''))}: unavailable (no results)"
                    )
                return
            try:
                report = api.evaluate_criteria(
                    Results(run_path), model.requests, model.criteria
                )
            except ThermalFEAError as exc:
                crit_list.addItem(f"Criteria error: {exc}")
                return
            self._populate_criteria_list(report)
        finally:
            crit_list.blockSignals(False)

    def _populate_measurements_table(self, rows: list[dict[str, Any]]) -> None:
        table = self.panel.measurements_table
        table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            req_name = str(row.get("request") or "")
            qty = str(row.get("quantity") or "")
            if row.get("status") == "available":
                si_str = f"{row['value_si']:.6g} {row.get('si_unit', '')}".strip()
                disp_str = f"{row['value']:.6g} {row.get('unit', '')}".strip()
                details = []
                if row.get("time") is not None:
                    details.append(f"t={row['time']:g} s")
                loc = row.get("location")
                if isinstance(loc, dict) and loc.get("coordinates_si") is not None:
                    coords = loc["coordinates_si"]
                    details.append(f"xy=({coords[0]:g}, {coords[1]:g}) m")
                if row.get("area_si") is not None:
                    details.append(f"area={row['area_si']:.6g} m^2")
                detail_str = ", ".join(details)
                run_str = str(row.get("run_id") or "")
            else:
                si_str = str(row.get("status", "unavailable"))
                disp_str = ""
                detail_str = str(row.get("reason", ""))
                run_str = ""
            for c_idx, text in enumerate(
                (req_name, qty, si_str, disp_str, detail_str, run_str)
            ):
                table.setItem(r_idx, c_idx, QTableWidgetItem(text))

    def _populate_criteria_list(self, report: dict[str, Any]) -> None:
        crit_list = self.panel.criteria_list
        crit_list.clear()
        run_id = report.get("run_id") or "legacy"
        crit_list.addItem(f"Overall status: {report.get('status')} (run: {run_id})")
        for group_label, key in (("required", "required"), ("optional", "optional")):
            for v in report.get(key, []):
                name = v.get("name") or v.get("request") or ""
                status = v.get("status", "unavailable")
                if v.get("margin_si") is not None:
                    unit = v.get("unit", "")
                    si_unit = v.get("si_unit", "")
                    text = (
                        f"[{group_label}] {name}: {status} | "
                        f"observed={v.get('observed'):.6g} {unit} "
                        f"({v.get('operator')} {v.get('limit'):.6g} {unit}) | "
                        f"margin={v.get('margin'):.6g} {unit} "
                        f"(margin_si={v.get('margin_si'):.6g} {si_unit})"
                    )
                else:
                    reason = v.get("reason", "")
                    text = f"[{group_label}] {name}: {status}" + (
                        f" ({reason})" if reason else ""
                    )
                crit_list.addItem(text)

    # ------------------------------------------------------------------ modal dialog workflows
    def _exec_dialog(self, dialog: QDialog) -> int:
        self._active_dialog = dialog
        try:
            return int(dialog.exec())
        finally:
            self._active_dialog = None

    def _selected_part(self) -> Part | None:
        item = self.panel.parts_list.currentItem()
        if item is None:
            return None
        uid = item.data(Qt.ItemDataRole.UserRole)
        return next((p for p in self.document.model.parts if p.uid == uid), None)

    def _select_part_uid(self, uid: str) -> None:
        for idx in range(self.panel.parts_list.count()):
            item = self.panel.parts_list.item(idx)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == uid:
                self.panel.parts_list.setCurrentRow(idx)
                return

    def _domain_selection_names(self) -> list[str]:
        return [
            name
            for name, sel in self.document.model.selections.items()
            if sel.dim == 2
        ]

    def _open_new_part_dialog(self) -> Part | None:
        dlg = PartDialog(
            "New part",
            domain_selections=self._domain_selection_names(),
            show_selections=True,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        try:
            part = self.create_part(dlg.part_name(), dlg.selected_selections())
        except ThermalFEAError as exc:
            self.window.show_error("New part", str(exc))
            return None
        self._select_part_uid(part.uid)
        return part

    def _open_rename_part_dialog(self) -> None:
        part = self._selected_part()
        if part is None:
            self.window.show_error("Rename part", "Select a part to rename.")
            return
        dlg = PartDialog(
            f"Rename part: {part.name}",
            initial_name=part.name,
            show_selections=False,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return
        try:
            self.rename_part(part.uid, dlg.part_name())
        except ThermalFEAError as exc:
            self.window.show_error("Rename part", str(exc))

    def _open_duplicate_part_dialog(self) -> Part | None:
        part = self._selected_part()
        if part is None:
            self.window.show_error("Duplicate part", "Select a part to duplicate.")
            return
        dlg = PartDialog(
            f"Duplicate part: {part.name}",
            initial_name=f"{part.name} copy",
            show_selections=False,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        try:
            part = self.duplicate_part(part.uid, dlg.part_name())
        except ThermalFEAError as exc:
            self.window.show_error("Duplicate part", str(exc))
            return None
        self._select_part_uid(part.uid)
        return part

    def _open_delete_part_dialog(self) -> bool:
        part = self._selected_part()
        if part is None:
            self.window.show_error("Delete part", "Select a part to delete.")
            return False
        users = api.part_users(self.document.model, part.uid)
        others = [p for p in self.document.model.parts if p.uid != part.uid]
        dlg = DeletePartDialog(part, users, others, parent=self.window)
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return False
        try:
            self.delete_part(part.uid, reassign=dlg.reassign_uid())
            return True
        except ThermalFEAError as exc:
            self.window.show_error("Delete part", str(exc))
            return False

    def _open_add_attribute_dialog(self) -> dict[str, Any] | None:
        selected = self._selected_part()
        dlg = AttributeDialog(
            self.document.model,
            default_owner=selected.uid if selected is not None else None,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        try:
            payload = dlg.parsed_payload()
            name = payload.pop("name")
            value = payload.pop("value")
            return self.set_attribute(name, value, **payload)
        except ThermalFEAError as exc:
            self.window.show_error("Add attribute", str(exc))
            return None

    def _open_recipe_dialog(self) -> Selection | None:
        item = self.panel.selections_list.currentItem()
        initial_name = ""
        initial_dim = 1
        initial_recipe: Mapping[str, Any] | None = None
        initial_expectations: Mapping[str, Any] | None = None
        if item is not None:
            sel_name = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(sel_name, str) and sel_name in self.document.model.selections:
                sel = self.document.model.selections[sel_name]
                initial_name = sel.name
                initial_dim = sel.dim
                initial_recipe = sel.recipe
                initial_expectations = sel.expectations or None

        dlg = RecipeDialog(
            initial_name=initial_name,
            initial_dim=initial_dim,
            initial_recipe=initial_recipe,
            initial_expectations=initial_expectations,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        try:
            name, dim, recipe, expectations = dlg.parsed_payload()
            sel = self.define_recipe(name, dim, recipe, expectations=expectations)
            for idx in range(self.panel.selections_list.count()):
                row_item = self.panel.selections_list.item(idx)
                if row_item is not None and row_item.data(Qt.ItemDataRole.UserRole) == name:
                    self.panel.selections_list.setCurrentRow(idx)
                    break
            if self.document.built is not None:
                self.preview_selection(name)
            return sel
        except ThermalFEAError as exc:
            self.window.show_error("Selection recipe", str(exc))
            return None

    def _current_audit_item_data(self) -> dict[str, Any]:
        if isinstance(self._last_audit_selection, dict):
            return self._last_audit_selection
        for list_widget in (self.panel.interfaces_list, self.panel.uncovered_list):
            item = list_widget.currentItem()
            if item is not None:
                data = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(data, dict):
                    return data
        return {}

    def _open_review_dialog(self) -> dict[str, Any] | None:
        data = self._current_audit_item_data()
        build_id = (
            self.document.built.build_id if self.document.built is not None else None
        )
        fingerprint = api.review_fingerprint(self.document.model)
        dlg = ReviewDialog(
            code=str(data.get("code", "")),
            subject=str(data.get("subject", "")),
            build_id=build_id,
            revision=self.document.revision,
            fingerprint=fingerprint,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        try:
            return self.record_review(
                dlg.review_code(),
                dlg.review_subject(),
                dlg.review_reason(),
                build_id=build_id,
                revision=None,
            )
        except ThermalFEAError as exc:
            self.window.show_error("Record review", str(exc))
            return None

    def _open_config_dialog(self) -> dict[str, Any] | None:
        dlg = ConfigurationDialog(
            list(self.document.model.configurations),
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        try:
            payload = dlg.parsed_payload()
            name = payload.pop("name")
            return self.define_configuration(name, **payload)
        except ThermalFEAError as exc:
            self.window.show_error("New configuration", str(exc))
            return None

    def _open_materialize_dialog(self) -> tuple[Model, dict[str, Any]] | None:
        cfg_item = self.panel.configs_list.currentItem()
        initial_cfg = (
            cfg_item.data(Qt.ItemDataRole.UserRole)
            if cfg_item is not None
            else None
        )
        dlg = MaterializeDialog(
            list(self.document.model.configurations),
            initial_config=initial_cfg if isinstance(initial_cfg, str) else None,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        cfg_name = dlg.config_name()
        apply_now = dlg.apply_checkbox.isChecked()
        try:
            if apply_now:
                return self.materialize_configuration(cfg_name, apply=True)
            out_raw = dlg.path_edit.text().strip()
            if not out_raw:
                self.window.show_error(
                    "Materialize configuration",
                    "Specify an output .tfea file path or choose Apply to current document.",
                )
                return None
            mat_model, manifest = self.materialize_configuration(cfg_name, apply=False)
            target = Path(out_raw)
            target.parent.mkdir(parents=True, exist_ok=True)
            api.save(mat_model, target)
            return mat_model, manifest
        except (ThermalFEAError, OSError) as exc:
            self.window.show_error("Materialize configuration", str(exc))
            return None

    def _open_save_template_dialog(self) -> dict[str, Any] | None:
        default_required = [
            pname
            for pname, spec in self.document.model.parameters.items()
            if isinstance(spec, Mapping)
            and spec.get("expression") is None
            and spec.get("default") is None
        ]
        dlg = SaveTemplateDialog(
            self.document.model.name,
            default_required=default_required,
            parent=self.window,
        )
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        out_raw = dlg.path_edit.text().strip()
        if not out_raw:
            self.window.show_error("Save template", "Specify a template file path.")
            return None
        try:
            return self.save_template(
                out_raw,
                name=dlg.name_edit.text().strip() or None,
                version=dlg.version_edit.text().strip() or "1.0.0",
                required_inputs=dlg.required_inputs(),
                description=dlg.description_edit.text().strip(),
            )
        except (ThermalFEAError, OSError) as exc:
            self.window.show_error("Save template", str(exc))
            return None

    def _open_instantiate_template_dialog(self) -> Model | None:
        dlg = InstantiateTemplateDialog(parent=self.window)
        if self._exec_dialog(dlg) != int(QDialog.DialogCode.Accepted):
            return None
        in_raw = dlg.path_edit.text().strip()
        if not in_raw:
            self.window.show_error("Instantiate template", "Specify a template file path.")
            return None
        try:
            inputs = dlg.parsed_inputs()
            case_name = dlg.case_name_edit.text().strip() or None
            return self.instantiate_template(
                in_raw,
                inputs=inputs,
                apply_to_document=dlg.load_checkbox.isChecked(),
                name=case_name,
            )
        except (ThermalFEAError, OSError) as exc:
            self.window.show_error("Instantiate template", str(exc))
            return None

    # ------------------------------------------------------------------ Tab 1: Parts & Attributes
    def set_strict(self, enabled: bool) -> bool:
        """Toggle strict audit mode via an undoable document edit."""
        return self.document.edit(
            "Toggle strict mode",
            lambda m: setattr(m, "strict", bool(enabled)),
        )

    def create_part(self, name: str, selections: list[str] | None = None) -> Part:
        """Create a new part (draft or multi-selection) via :meth:`Document.edit`."""
        holder: dict[str, str] = {}

        def mutate(model: Model) -> None:
            part = api.create_part(model, name, selections)
            holder["uid"] = part.uid

        self.document.edit(f"Create part {name.strip()}", mutate)
        return next(p for p in self.document.model.parts if p.uid == holder["uid"])

    def rename_part(self, uid: str, new_name: str) -> None:
        """Rename a part via :meth:`Document.edit`."""
        self.document.edit(
            f"Rename part {new_name.strip()}",
            lambda m: api.rename_part(m, uid, new_name),
        )

    def duplicate_part(self, uid: str, new_name: str) -> Part:
        """Duplicate a part and its assignments via :meth:`Document.edit`."""
        holder: dict[str, str] = {}

        def mutate(model: Model) -> None:
            part = api.duplicate_part(model, uid, new_name)
            holder["uid"] = part.uid

        self.document.edit(f"Duplicate part {new_name.strip()}", mutate)
        return next(p for p in self.document.model.parts if p.uid == holder["uid"])

    def delete_part(self, uid: str, reassign: str | None = None) -> None:
        """Delete a part (with optional reassignment) via :meth:`Document.edit`."""
        self.document.edit(
            "Delete part",
            lambda m: api.delete_part(m, uid, reassign=reassign),
        )

    def set_attribute(self, name: str, value: Any, **kwargs: Any) -> dict[str, Any]:
        """Create or update a typed attribute via :meth:`Document.edit`."""
        holder: dict[str, str] = {}

        def mutate(model: Model) -> None:
            rec = api.set_attribute(model, name, value, **kwargs)
            holder["uid"] = str(rec["uid"])

        self.document.edit(f"Set attribute {name}", mutate)
        return next(
            a for a in self.document.model.attributes if a.get("uid") == holder["uid"]
        )

    # ------------------------------------------------------------------ Tab 2: Selection Rules
    def define_recipe(
        self,
        name: str,
        dim: int,
        recipe: dict[str, Any],
        expectations: dict[str, Any] | None = None,
    ) -> Selection:
        """Create or update a declarative selection recipe via :meth:`Document.edit`."""
        self.document.edit(
            f"Define selection recipe {name}",
            lambda m: api.define_selection_recipe(
                m, name, dim, recipe, expectations=expectations
            ),
        )
        return self.document.model.selections[name]

    def preview_selection(self, name: str) -> dict[str, Any]:
        """Preview a selection recipe/membership and highlight its entities in the viewport."""
        if self.document.built is None:
            raise ModelError("build the geometry before previewing selections")
        rec = api.preview_selection(
            self.document.model, self.document.built, name, self.document.mesh
        )
        self.panel.preview_text.setPlainText(
            _format_selection_preview(self.document.model, rec)
        )
        if self.view is not None:
            self.view.highlight(int(rec["dim"]), [int(t) for t in rec.get("tags", [])])
        return rec

    # ------------------------------------------------------------------ Tab 3: Interfaces & Audit
    def record_review(
        self,
        code: str,
        subject: str,
        reason: str,
        *,
        build_id: str | None = None,
        revision: int | None = None,
    ) -> dict[str, Any]:
        """Record a scoped review exception via :meth:`Document.edit`."""
        effective_build = (
            build_id
            if build_id is not None
            else (self.document.built.build_id if self.document.built is not None else None)
        )
        holder: dict[str, str] = {}

        def mutate(model: Model) -> None:
            rec = api.record_review(
                model,
                code,
                subject,
                reason,
                build_id=effective_build,
                revision=revision,
            )
            holder["uid"] = str(rec["uid"])

        self.document.edit(f"Record review {code}", mutate)
        return next(
            r for r in self.document.model.reviews if r.get("uid") == holder["uid"]
        )

    # ------------------------------------------------------------------ Tab 4: Parameters & Configs
    def define_configuration(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """Create or update a named configuration via :meth:`Document.edit`."""
        self.document.edit(
            f"Define configuration {name}",
            lambda m: api.define_configuration(m, name, **kwargs),
        )
        return self.document.model.configurations[name]

    def compare_configurations(
        self, left: str | None, right: str | None
    ) -> dict[str, Any]:
        """Compare two configurations and populate the comparison view."""
        diff = api.compare_configurations(self.document.model, left, right)
        self.panel.compare_text.setPlainText(_format_config_diff(diff))
        return diff

    def materialize_configuration(
        self,
        name: str | None = None,
        *,
        overrides: Mapping[str, float] | None = None,
        base_dir: Path | None = None,
        apply: bool = False,
    ) -> tuple[Model, dict[str, Any]]:
        """Materialize a configuration as a standalone model, or apply via grouped edit."""
        mat_model, manifest = api.materialize_configuration(
            self.document.model, name, overrides=overrides, base_dir=base_dir
        )
        if not apply:
            return mat_model, manifest
        payload = to_json(mat_model)
        preview = self.document.preview_edit(
            f"Apply configuration {name or 'base'}",
            lambda m: m.__dict__.update(vars(from_json(payload))),
        )
        self.document.commit_preview(preview)
        return self.document.model, manifest

    def save_template(self, path: str | Path, **kwargs: Any) -> dict[str, Any]:
        """Save the current model as a versioned analysis template."""
        return api.save_template(self.document.model, path, **kwargs)

    def instantiate_template(
        self,
        path: str | Path,
        inputs: Mapping[str, float] | None = None,
        *,
        apply_to_document: bool = False,
        **kwargs: Any,
    ) -> Model:
        """Instantiate an independent model from a template."""
        instance = api.instantiate_template(path, inputs, **kwargs)
        if apply_to_document:
            self.document.set_model(instance)
        return instance

    # ------------------------------------------------------------------ Tab 5: Runs & Criteria
    def selected_run_path(self) -> Path | None:
        """Return the currently selected results file path (active or archived)."""
        data = self.panel.runs_combo.currentData()
        if data is not None:
            return Path(data)
        return self.document.results_path

    def select_run(self, run_path: str | Path | None) -> None:
        """Select a specific run (active or archived) in the run selector."""
        combo = self.panel.runs_combo
        if run_path is None:
            if combo.count() > 0:
                combo.setCurrentIndex(0)
            return
        target = Path(run_path).resolve()
        for idx in range(combo.count()):
            data = combo.itemData(idx)
            if data is not None and Path(data).resolve() == target:
                combo.setCurrentIndex(idx)
                return
        raise ModelError(f"run path {run_path!r} is not in the document's active or history runs")

    def is_historical_run(self) -> bool:
        """True when the selected run is an archived run from ``document.result_history``."""
        selected = self.selected_run_path()
        if selected is None:
            return False
        sel_resolved = selected.resolve()
        active = self.document.results_path
        if active is not None and sel_resolved == active.resolve():
            return False
        return any(Path(p).resolve() == sel_resolved for p in self.document.result_history)

    def evaluate_measurement(
        self,
        request: dict[str, Any],
        *,
        run_path: str | Path | None = None,
        _record: bool = True,
    ) -> dict[str, Any]:
        """Evaluate one measurement request against stored results without solving."""
        target = Path(run_path) if run_path is not None else self.selected_run_path()
        if target is None or not target.is_file():
            raise ModelError("no results file is available")
        req = dict(request)
        display_unit = _display_unit_for(self.document.model, req)
        if req.get("unit") is None and display_unit is not None:
            req["unit"] = display_unit
        evidence = api.measure(Results(target), req)
        if _record:
            self._ad_hoc_measurements.append(evidence)
            self._populate_measurements_table(self._current_measurement_rows(target))
        return evidence

    def _current_measurement_rows(self, run_path: Path) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for req in self.document.model.requests:
            try:
                rows.append(self.evaluate_measurement(req, run_path=run_path, _record=False))
            except ThermalFEAError as exc:
                rows.append({
                    "request": req.get("name") or req.get("uid") or "",
                    "quantity": req.get("quantity", req.get("kind", "")),
                    "status": "unavailable",
                    "reason": str(exc),
                })
        rows.extend(self._ad_hoc_measurements)
        return rows

    def evaluate_criteria(
        self, *, run_path: str | Path | None = None
    ) -> dict[str, Any]:
        """Evaluate all model criteria against stored results without solving."""
        target = Path(run_path) if run_path is not None else self.selected_run_path()
        if target is None or not target.is_file():
            raise ModelError("no results file is available")
        report = api.evaluate_criteria(
            Results(target),
            self.document.model.requests,
            self.document.model.criteria,
        )
        self.panel.criteria_list.blockSignals(True)
        try:
            self._populate_criteria_list(report)
        finally:
            self.panel.criteria_list.blockSignals(False)
        return report


def attach_engineering(
    window: MainWindow,
    document: Document,
    view: SceneView | None = None,
) -> EngineeringController:
    """Install the Engineering dock and controller in ``window`` (hidden by default)."""
    controller = EngineeringController(window, document, view)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, controller.dock)
    controller.dock.hide()
    window.engineering_dock = controller.dock  # type: ignore[attr-defined]
    controller.refresh()
    return controller
