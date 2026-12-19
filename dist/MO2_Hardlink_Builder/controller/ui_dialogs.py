"""Native-styled preview, result, report, and filter dialogs."""

from pathlib import Path

from ..qt_compat import (
    ALIGN_RIGHT,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QIcon,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStyle,
    QVBoxLayout,
    QWidget,
    TEXT_SELECTABLE_BY_MOUSE,
)
from .external_rules import format_rule_lines, load_rules, parse_rule_lines, save_rules
from .review_state import (
    ACTION_LABELS,
    MAPPED_LABEL,
    ReviewState,
    choices_for,
)
from .ui_format import PreviewModel, ResultModel, _format_mtime


def standard_icon(widget, name: str) -> QIcon:
    style = widget.style()
    enum = getattr(QStyle, "StandardPixmap", None)
    source = enum if enum is not None else QStyle
    pixmap = getattr(source, name, None)
    if pixmap is None:
        return QIcon()
    try:
        return style.standardIcon(pixmap)
    except Exception:
        return QIcon()


class FormattedDialog(QDialog):
    """Shared aligned key-value presentation with secondary details."""

    def __init__(self, title, subtitle, rows, warnings, details, parent=None):
        super().__init__(parent)
        self.setWindowTitle(str(title))
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)

        if subtitle:
            heading = QLabel(str(subtitle))
            heading.setWordWrap(True)
            layout.addWidget(heading)

        if warnings:
            warning_row = QHBoxLayout()
            icon_label = QLabel()
            warning_icon = standard_icon(self, "SP_MessageBoxWarning")
            if not warning_icon.isNull():
                icon_label.setPixmap(warning_icon.pixmap(24, 24))
                warning_row.addWidget(icon_label, 0)
            warning_text = QLabel("\n".join(str(item) for item in warnings))
            warning_text.setWordWrap(True)
            warning_row.addWidget(warning_text, 1)
            layout.addLayout(warning_row)

        form = QFormLayout()
        form.setLabelAlignment(ALIGN_RIGHT)
        for key, value in rows:
            key_label = QLabel(str(key))
            value_label = QLabel(str(value))
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(TEXT_SELECTABLE_BY_MOUSE)
            form.addRow(key_label, value_label)
        layout.addLayout(form)

        self.details_button = QPushButton("Show Details")
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(self._toggle_details)
        layout.addWidget(self.details_button)

        self.details_view = QPlainTextEdit()
        self.details_view.setReadOnly(True)
        self.details_view.setPlainText(str(details or "No additional details."))
        self.details_view.setMinimumHeight(280)
        self.details_view.setVisible(False)
        layout.addWidget(self.details_view)

        self.button_row = QHBoxLayout()
        self.button_row.addStretch(1)
        layout.addLayout(self.button_row)
        self.body_layout = layout

    def _toggle_details(self, checked):
        self.details_view.setVisible(bool(checked))
        self.details_button.setText("Hide Details" if checked else "Show Details")
        if checked:
            self.adjustSize()
            self.resize(self.width(), max(self.height(), 620))
        else:
            self.adjustSize()


class PreviewDialog(FormattedDialog):
    def __init__(self, model: PreviewModel, parent=None):
        super().__init__(
            model.title,
            model.subtitle,
            model.rows,
            model.warnings,
            model.details,
            parent,
        )
        self.model = model
        self.choice = None
        self.review_state = None
        self._row_buttons = {}
        self._row_mapped_labels = {}
        self._review_summary = None

        close_label = "Close" if model.mode == "dry_run" else "Cancel"
        self.close_button = QPushButton(close_label)
        self.close_button.clicked.connect(self.reject)
        self.button_row.addWidget(self.close_button)

        self.confirm_button = None
        if model.confirm_label:
            self.confirm_button = QPushButton(model.confirm_label)
            self.confirm_button.setEnabled(bool(model.can_confirm))
            self.confirm_button.clicked.connect(self._confirm)
            self.button_row.addWidget(self.confirm_button)
            if model.can_confirm:
                self.confirm_button.setDefault(True)
            else:
                self.close_button.setDefault(True)
        else:
            self.close_button.setDefault(True)

        if model.review is not None:
            self._build_review_section(model.review)
            self._refresh_review()

        if model.can_confirm and self.confirm_button is not None:
            self.close_button.setAutoDefault(False)

    def _build_review_section(self, review):
        rows = [
            {
                "key": row.key,
                "path": row.path,
                "status": row.status,
                "matchedRule": row.matched_rule,
                "ruleDefaultAction": row.default_action,
            }
            for row in review.rows
        ]
        self.review_state = ReviewState(rows)
        by_key = {row.key: row for row in review.rows}

        heading = QLabel(review.title)
        summary = QLabel("")
        summary.setWordWrap(True)
        self._review_summary = summary
        batch = QHBoxLayout()
        batch.addWidget(QLabel("All:"))
        for action in ("overwrite", "reuse", "keep"):
            btn = QPushButton(f"All: {ACTION_LABELS[action]}")
            btn.clicked.connect(lambda checked=False, a=action: self._review_click_batch(a))
            batch.addWidget(btn)
        batch.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(220)
        container = QWidget()
        container_layout = QVBoxLayout(container)
        for group in review.groups:
            group_box = QWidget()
            group_layout = QVBoxLayout(group_box)
            header = QHBoxLayout()
            header.addWidget(QLabel(group.label), 1)
            for action in ("overwrite", "reuse", "keep"):
                btn = QPushButton(ACTION_LABELS[action])
                btn.setToolTip(f"Set {group.label}: {ACTION_LABELS[action]}")
                btn.clicked.connect(
                    lambda checked=False, keys=group.keys, a=action: self._review_click_group(keys, a)
                )
                header.addWidget(btn)
            collapse = QPushButton("Collapse")
            collapse.setCheckable(True)
            collapse.toggled.connect(lambda checked, box=group_box, b=collapse: self._toggle_group(box, b, checked))
            header.addWidget(collapse)
            group_layout.addLayout(header)
            for key in group.keys:
                row = by_key.get(key)
                if row is None:
                    continue
                group_layout.addWidget(self._build_review_row(row))
            container_layout.addWidget(group_box)
        container_layout.addStretch(1)
        scroll.setWidget(container)

        section = QWidget()
        section_layout = QVBoxLayout(section)
        section_layout.addWidget(heading)
        section_layout.addWidget(summary)
        section_layout.addLayout(batch)
        section_layout.addWidget(scroll)
        idx = self.body_layout.indexOf(self.details_button) if hasattr(self, "details_button") else -1
        if idx >= 0:
            self.body_layout.insertWidget(idx, section)
        else:
            self.body_layout.addWidget(section)

    def _build_review_row(self, row):
        box = QWidget()
        layout = QVBoxLayout(box)
        game_text = (
            f"game: {row.game_size} bytes @ {_format_mtime(row.game_mtime_ns)}"
            if row.game_size is not None else "game: absent"
        )
        staged_text = (
            f"staged: {row.staging_size} bytes @ {_format_mtime(row.staging_mtime_ns)}"
        )
        head = QLabel(
            f"{row.path}\nMod: {row.mod} | {row.status_label} | {staged_text} | {game_text}"
        )
        head.setWordWrap(True)
        layout.addWidget(head)
        if row.matched_rule:
            badge = QLabel(f"Rule: {row.matched_rule}")
            badge.setWordWrap(True)
            layout.addWidget(badge)
        if row.in_mod_folder:
            notice = QLabel(
                "Note: updating or reinstalling this mod in MO2 will replace the edited staging "
                "file (prior copy stays in reports\\runtime-replaced-<stamp>)."
            )
            notice.setWordWrap(True)
            layout.addWidget(notice)
        for warning in row.fallback_warnings:
            warn_label = QLabel(f"Fallback warning: {warning}")
            warn_label.setWordWrap(True)
            layout.addWidget(warn_label)
        if row.diff:
            diff_view = QPlainTextEdit()
            diff_view.setReadOnly(True)
            diff_view.setPlainText(row.diff)
            diff_view.setMaximumHeight(100)
            layout.addWidget(diff_view)
        elif row.diff_note:
            note = QLabel(f"Diff: {row.diff_note}")
            note.setWordWrap(True)
            layout.addWidget(note)
        mapped_label = QLabel(MAPPED_LABEL)
        mapped_label.setVisible(False)
        layout.addWidget(mapped_label)
        self._row_mapped_labels[row.key] = mapped_label

        buttons_row = QHBoxLayout()
        for action in choices_for({"status": row.status}):
            btn = QPushButton(ACTION_LABELS[action])
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked=False, k=row.key, a=action: self._review_click(k, a))
            buttons_row.addWidget(btn)
            self._row_buttons.setdefault(row.key, {})[action] = btn
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)
        return box

    @staticmethod
    def _toggle_group(box, button, checked):
        box.setVisible(not checked)
        button.setText("Expand" if checked else "Collapse")

    def _review_click(self, key, action):
        if self.review_state is not None and self.review_state.click(key, action):
            self._refresh_review()

    def _review_click_group(self, keys, action):
        if self.review_state is not None and self.review_state.click_group(keys, action):
            self._refresh_review()

    def _review_click_batch(self, action):
        if self.review_state is not None and self.review_state.click_batch(action):
            self._refresh_review()

    def _refresh_review(self):
        if self.review_state is None:
            return
        if self._review_summary is not None:
            self._review_summary.setText(self.review_state.summary_text())
        for key, buttons in self._row_buttons.items():
            clicked = self.review_state.resolutions.get(key)
            for action, btn in buttons.items():
                btn.setChecked(clicked == action)
            mapped_label = self._row_mapped_labels.get(key)
            if mapped_label is not None:
                mapped_label.setVisible(self.review_state.effective(key) == "overwrite" and clicked == "keep")
        if self.confirm_button is not None:
            self.confirm_button.setEnabled(bool(self.review_state.can_apply))

    def _confirm(self):
        if self.review_state is not None and not self.review_state.can_apply:
            return
        self.choice = "confirm"
        self.accept()


class ResultDialog(FormattedDialog):
    def __init__(self, model: ResultModel, parent=None, open_state_callback=None):
        super().__init__(
            model.title,
            model.subtitle,
            model.rows,
            model.warnings,
            model.details,
            parent,
        )
        self.open_state_callback = open_state_callback
        if open_state_callback is not None:
            self.open_state_button = QPushButton("Open State Folder")
            self.open_state_button.setAutoDefault(False)
            self.open_state_button.clicked.connect(open_state_callback)
            self.button_row.addWidget(self.open_state_button)
        self.close_button = QPushButton("Close")
        self.close_button.setDefault(True)
        self.close_button.clicked.connect(self.accept)
        self.button_row.addWidget(self.close_button)


class TextReportDialog(QDialog):
    def __init__(self, title: str, subtitle: str, text: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(str(title))
        self.resize(680, 500)
        layout = QVBoxLayout(self)
        if subtitle:
            heading = QLabel(str(subtitle))
            heading.setWordWrap(True)
            layout.addWidget(heading)
        self.text_view = QPlainTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setPlainText(str(text))
        layout.addWidget(self.text_view, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        close_button = QPushButton("Close")
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)
        row.addWidget(close_button)
        layout.addLayout(row)


class ExternalRulesDialog(QDialog):
    def __init__(self, rules_path: Path, parent=None):
        super().__init__(parent)
        self.rules_path = Path(rules_path)
        self.setWindowTitle("External Changes Rules")
        self.resize(640, 420)
        layout = QVBoxLayout(self)
        help_label = QLabel(
            "Optional sticky rules, one per line:\n"
            "status|action|pattern|label\n"
            "status: runtime_modified, both_changed, deleted_runtime\n"
            "action: overwrite, reuse, keep\n"
            "Empty by default. Matched rows stay badged and 1-click overridable."
        )
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        self.rules_edit = QPlainTextEdit()
        self.rules_edit.setPlainText(format_rule_lines(load_rules(self.rules_path)))
        layout.addWidget(self.rules_edit, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        row.addWidget(cancel_button)
        save_button = QPushButton("Save Rules")
        save_button.setDefault(True)
        save_button.clicked.connect(self._save)
        row.addWidget(save_button)
        layout.addLayout(row)

    def _save(self):
        try:
            save_rules(self.rules_path, parse_rule_lines(self.rules_edit.toPlainText()))
        except OSError as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self.accept()


class HarvestFilterDialog(QDialog):
    def __init__(self, filter_path: Path, parent=None):
        super().__init__(parent)
        self.filter_path = Path(filter_path)
        self.setWindowTitle("Harvest Filter")
        self.resize(640, 460)
        layout = QVBoxLayout(self)

        help_label = QLabel(
            "One case-insensitive pattern per line. Blank lines and # comments are ignored.\n"
            "Built-in Cyberpunk noise rules are always applied."
        )
        help_label.setWordWrap(True)
        layout.addWidget(help_label)

        self.filter_edit = QPlainTextEdit()
        try:
            self.filter_edit.setPlainText(self.filter_path.read_text(encoding="utf-8"))
        except OSError:
            self.filter_edit.setPlainText("")
        layout.addWidget(self.filter_edit, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel_button = QPushButton("Cancel")
        cancel_button.clicked.connect(self.reject)
        row.addWidget(cancel_button)
        save_button = QPushButton("Save Filter")
        save_button.setDefault(True)
        save_button.clicked.connect(self._save)
        row.addWidget(save_button)
        layout.addLayout(row)

    def _save(self):
        try:
            self.filter_path.write_text(self.filter_edit.toPlainText(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self.accept()
