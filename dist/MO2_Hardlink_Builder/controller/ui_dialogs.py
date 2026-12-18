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
    QStyle,
    QVBoxLayout,
    TEXT_SELECTABLE_BY_MOUSE,
)
from .ui_format import PreviewModel, ResultModel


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

        if model.can_confirm:
            self.close_button.setAutoDefault(False)

    def _confirm(self):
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
