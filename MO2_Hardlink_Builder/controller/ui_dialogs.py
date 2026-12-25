"""Native-styled preview, result, report, and filter dialogs."""

from dataclasses import fields
from pathlib import Path

from ..qt_compat import (
    ALIGN_RIGHT,
    DECORATION_ROLE,
    DISPLAY_ROLE,
    EDIT_ROLE,
    EDIT_TRIGGERS_SINGLE_CLICK,
    EXTENDED_SELECTION,
    FORM_ALL_NON_FIXED,
    FORM_DONT_WRAP,
    HORIZONTAL,
    NO_EDIT_TRIGGERS,
    NO_SELECTION,
    PM_FOCUS_FRAME_HMARGIN,
    SELECT_ROWS,
    TEXT_SELECTABLE_BY_MOUSE,
    TOOLTIP_ROLE,
    TOOL_BUTTON_TEXT_BESIDE_ICON,
    USER_ROLE,
    WINDOW_MAXIMIZED,
    QAbstractTableModel,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QIcon,
    QLabel,
    QLineEdit,
    QMessageBox,
    QModelIndex,
    QPlainTextEdit,
    QPushButton,
    QSettings,
    SIZE_POLICY_EXPANDING,
    SIZE_POLICY_MINIMUM_EXPANDING,
    QSortFilterProxyModel,
    QSplitter,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableView,
    QTimer,
    QToolTip,
    QVBoxLayout,
    QWidget,
    Qt,
)
from .domains import DOMAINS, LOGS_EPHEMERAL
from .external_rules import format_rule_lines, load_rules, parse_rule_lines, save_rules
from .review_model import (
    ACTION_COLUMN,
    CANCEL_TOOLTIP,
    CLEANUP_TOOLTIP,
    COLUMNS,
    DEFAULT_BULK_SCOPE,
    STATE_CHIPS,
    ReviewTableData,
    chip_label,
    chip_tooltip,
    is_editable_column,
    overview_fields,
    review_settings_key,
)
from .review_state import (
    ACTION_LABELS,
    STATUS_LABELS,
    choices_for,
)
from .ui_format import PreviewModel, UI_SETTING_DEFAULTS, build_domain_badges, normalize_ui_settings


def load_ui_settings() -> dict:
    store = QSettings("MO2_Hardlink_Builder", "UISettings")
    values = {key: store.value(key, default) for key, default in UI_SETTING_DEFAULTS.items()}
    return normalize_ui_settings(values)


def save_ui_settings(values) -> dict:
    normalized = normalize_ui_settings(values)
    store = QSettings("MO2_Hardlink_Builder", "UISettings")
    for key, value in normalized.items():
        store.setValue(key, value)
    store.sync()
    return normalized


def action_tooltip(action: str, mode: str = "redeploy") -> str:
    if action == "overwrite":
        return ("Set Overwrite: copy the runtime game file over the mod's staged file (saving the old staged file to reports) and redeploy it.")
    if action == "reuse":
        return "Set Reuse Staged File: restore the mod's staged file, backing up a replaced game copy first."
    if action == "keep":
        if mode == "cleanup":
            return "Keep: remember the selected file as kept so it stops being reported as unclean and is skipped by refresh."
        return "Set Keep Deleted: keep the runtime deletion and drop the manifest entry; the staged copy is saved to reports."
    if action == "move":
        return "Move to Overwrite: move the selected unclean file out of the game folder into overwrite/; an existing file there is replaced without a backup."
    if action == "move_overwrite":
        if mode == "restore":
            return "Move to Overwrite: move the game file into overwrite/ without relinking."
        return "Move to Overwrite: save this file in overwrite/ and link it back as an Overwrite entry so it stops being reported."
    if action == "ignore":
        if mode == "redeploy":
            return "Ignore: leave the file on disk and hide this exact unchanged copy from Redeploy; any edit makes it reappear."
        return "Ignore: leave the file on disk; Restore does not touch it."
    if action == "delete":
        if mode == "cleanup":
            return "Delete: permanently remove selected files from disk after confirmation; protected paths and rows no longer in the scan are refused."
        if mode == "restore":
            return "Delete: remove the selected game file after confirmation; baseline and protected files are refused."
        return "Delete: remove selected game files after confirmation at Apply; a baseline row with a verified backup is restored from that backup instead, and kept-deleted rows do not offer this choice."
    if action == "delete_logs":
        return "Clean: delete selected log and ephemeral files from the game folder after confirmation."
    if action == "keep_both":
        return "Keep Both: leave the existing overwrite/ file and save the incoming game file under reports."
    return ""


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


_ITEM_FLAG = getattr(Qt, "ItemFlag", Qt)
_ITEM_IS_EDITABLE = getattr(_ITEM_FLAG, "ItemIsEditable")
_BACKGROUND_ROLE = getattr(getattr(Qt, "ItemDataRole", Qt), "BackgroundRole")
_HEADER_RESIZE = getattr(QHeaderView, "ResizeMode", QHeaderView)
_HEADER_INTERACTIVE = getattr(_HEADER_RESIZE, "Interactive")
_HEADER_STRETCH = getattr(_HEADER_RESIZE, "Stretch", _HEADER_INTERACTIVE)


def _confirm(parent, title, text) -> bool:
    try:
        yes = QMessageBox.StandardButton.Yes
        buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    except AttributeError:
        yes = QMessageBox.Yes
        buttons = QMessageBox.Yes | QMessageBox.No
    return QMessageBox.question(parent, title, text, buttons) == yes


class ReviewTableModel(QAbstractTableModel):
    """Flat table adapter over ReviewTableData. No per-row widgets."""

    def __init__(self, data_obj: ReviewTableData, parent=None):
        super().__init__(parent)
        self.data_obj = data_obj

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.data_obj.row_count()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.data_obj.column_count()

    def headerData(self, section, orientation, role=DISPLAY_ROLE):
        if role == DISPLAY_ROLE and orientation == HORIZONTAL:
            return self.data_obj.header(section)
        if role == TOOLTIP_ROLE and orientation == HORIZONTAL:
            return self.data_obj.header_tooltip(section)
        return None

    def data(self, index, role=DISPLAY_ROLE):
        if not index.isValid():
            return None
        row = index.row()
        column = index.column()
        if role == DISPLAY_ROLE:
            return self.data_obj.cell(row, column)
        if role == EDIT_ROLE:
            if self.data_obj.mode == "deploy" or column != self.data_obj.action_column:
                return None
            r = self.data_obj.row_for_index(row)
            return self.data_obj.action(r) if r is not None else None
        if role == TOOLTIP_ROLE:
            return self.data_obj.tooltip(row, column)
        if role == USER_ROLE:
            r = self.data_obj.row_for_index(row)
            return str(r.get("key")) if r is not None else None
        if role == DECORATION_ROLE and column == 2 and self.data_obj.mode != "deploy":
            r = self.data_obj.row_for_index(row) or {}
            parent = self.parent()
            if parent is not None and hasattr(parent, "style"):
                status = str(r.get("status") or "")
                if r.get("blocked") or status in ("pending_mod_collision", "blocked", "protected"):
                    name = "SP_MessageBoxCritical"
                elif status in ("unclean", "overwrite_conflict", "runtime_modified", "both_changed", "refchange"):
                    name = "SP_MessageBoxWarning"
                elif status == "new_unmanaged":
                    name = "SP_FileIcon"
                elif status == "kept":
                    name = "SP_DialogApplyButton"
                elif status in ("deleted_runtime", "srcdeleted", "ephemeral", "verify"):
                    name = "SP_DialogDiscardButton"
                else:
                    name = "SP_DialogOkButton"
                return standard_icon(parent, name)
        return None

    def flags(self, index):
        base = super().flags(index)
        if (index.isValid() and self.data_obj.mode != "deploy"
                and index.column() == self.data_obj.action_column):
            return base | _ITEM_IS_EDITABLE
        return base

    def setData(self, index, value, role=EDIT_ROLE):
        if (not index.isValid() or self.data_obj.mode == "deploy"
                or index.column() != self.data_obj.action_column):
            return False
        if role not in (EDIT_ROLE, DISPLAY_ROLE):
            return False
        if self.data_obj.set_action(index.row(), str(value)):
            self.dataChanged.emit(index, index)
            return True
        return False

    def refresh(self):
        rows = self.data_obj.row_count()
        if rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(rows - 1, self.data_obj.column_count() - 1),
            )


class ReviewFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.states = set()
        self.search_text = ""
        self.setDynamicSortFilter(True)

    def configure(self, states=None, search=""):
        self.states = set(states or ())
        self.search_text = str(search or "")
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        if isinstance(model, ReviewTableModel):
            return model.data_obj.row_matches(source_row, self.states, self.search_text)
        return True

    def lessThan(self, left, right):
        model = self.sourceModel()
        if isinstance(model, ReviewTableModel):
            lv = model.data_obj.sort_value(left.row(), left.column())
            rv = model.data_obj.sort_value(right.row(), right.column())
            if lv == rv:
                return left.row() < right.row()
            return lv < rv
        return super().lessThan(left, right)


class ReviewNameDelegate(QStyledItemDelegate):
    def helpEvent(self, event, view, option, index):
        if event is not None and index.isValid():
            text = str(index.data(DISPLAY_ROLE) or "")
            if text:
                margin = 0
                try:
                    if PM_FOCUS_FRAME_HMARGIN is not None:
                        margin = int(view.style().pixelMetric(PM_FOCUS_FRAME_HMARGIN, option, view))
                except Exception:
                    margin = 0
                width = max(1, option.rect.width() - 2 * (margin + 1))
                elided = option.fontMetrics.elidedText(text, view.textElideMode(), width)
                if elided != text:
                    QToolTip.showText(event.globalPos(), text, view)
                    return True
            QToolTip.hideText()
        return super().helpEvent(event, view, option, index)


class ReviewActionDelegate(QStyledItemDelegate):
    """Click/edit Action editor using native QComboBox, no persistent row widgets."""

    def __init__(self, data_obj: ReviewTableData, action_width=320, parent=None):
        super().__init__(parent)
        self.data_obj = data_obj
        self.action_width = int(action_width)

    def createEditor(self, parent, option, index):
        row = self.data_obj.row_by_key(index.data(USER_ROLE))
        choices = choices_for(row, self.data_obj.mode) if row is not None else ()
        if not choices:
            return None
        editor = QComboBox(parent)
        longest = 0
        for action in choices:
            label = self.data_obj.option_label(row, action) if row is not None else ACTION_LABELS.get(action, action)
            editor.addItem(label, action)
            tip = action_tooltip(action, self.data_obj.mode)
            if tip:
                editor.setItemData(editor.count() - 1, tip, TOOLTIP_ROLE)
            longest = max(longest, editor.fontMetrics().horizontalAdvance(label))
        editor.setMaxVisibleItems(max(1, len(choices)))
        editor.view().setMinimumWidth(max(self.action_width, longest + 64))
        return editor

    def setEditorData(self, editor, index):
        row = self.data_obj.row_by_key(index.data(USER_ROLE))
        current = self.data_obj.action(row) if row is not None else None
        pos = editor.findData(current)
        if pos >= 0:
            editor.setCurrentIndex(pos)

    def setModelData(self, editor, model, index):
        action = editor.currentData()
        if action:
            model.setData(index, action, EDIT_ROLE)


class DiffDialog(QDialog):
    def __init__(self, row, parent=None):
        super().__init__(parent)
        path = str(row.get("path") or row.get("key") or "File")
        status = STATUS_LABELS.get(str(row.get("status") or ""), str(row.get("status") or ""))
        self.setWindowTitle(f"Diff - {path}")
        self.resize(820, 560)
        layout = QVBoxLayout(self)
        meta = QLabel(f"{path}  |  {status}")
        meta.setWordWrap(True)
        layout.addWidget(meta)
        self.text_edit = QPlainTextEdit(self)
        self.text_edit.setReadOnly(True)
        diff = str(row.get("diff") or "")
        note = str(row.get("diffNote") or "")
        self.text_edit.setPlainText(diff if diff.strip() else (note or "No text diff is available for this file."))
        layout.addWidget(self.text_edit, 1)
        row_layout = QHBoxLayout()
        row_layout.addStretch(1)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.reject)
        row_layout.addWidget(close_button)
        layout.addLayout(row_layout)


class ReviewDialog(QDialog):
    # Shared large table window for Redeploy, Restore, and Clean-up Baseline.

    def __init__(self, model: PreviewModel, parent=None, profile_key="", rows=None, mode=None):
        super().__init__(parent)
        self.model = model
        self.mode = str(mode or getattr(model, "mode", None) or "redeploy")
        self.read_only = self.mode in ("restore", "deploy")
        self.choice = None
        self._profile_key = str(profile_key or "")
        self._chip_guard = False
        self._ui_settings = load_ui_settings()
        raw_rows = list(rows) if rows is not None else self._rows_from_model(model)
        counts_name = "deploy_counts" if self.mode == "deploy" else "restore_counts"
        base_counts = dict(getattr(model, counts_name, ()) or ())
        self.data = ReviewTableData(raw_rows, mode=self.mode, base_counts=base_counts)
        self.review_state = self.data.state

        self.setWindowTitle(str(getattr(model, "title", "") or "Review"))
        self.resize(1180, 720)
        layout = QVBoxLayout(self)

        self.title_label = QLabel(str(getattr(model, "title", "") or "Review"))
        self.title_label.setProperty("role", "title")
        font = self.title_label.font()
        font.setBold(True)
        if font.pointSize() > 0:
            font.setPointSize(font.pointSize() + 4)
        self.title_label.setFont(font)
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(str(getattr(model, "subtitle", "") or ""))
        self.subtitle_label.setProperty("role", "status")
        self.subtitle_label.setWordWrap(True)
        layout.addWidget(self.subtitle_label)

        warnings = tuple(getattr(model, "warnings", ()) or ())
        self.warnings_label = QLabel("\n".join(str(item) for item in warnings))
        self.warnings_label.setWordWrap(True)
        self.warnings_label.setVisible(bool(warnings))
        layout.addWidget(self.warnings_label)

        self.cleanup_button = QPushButton("Clean up...", self)
        self.cleanup_button.setToolTip(CLEANUP_TOOLTIP)
        self.cleanup_button.clicked.connect(self._request_cleanup)
        self.cleanup_button.setVisible(bool(getattr(model, "offer_cleanup", False)))
        layout.addWidget(self.cleanup_button)

        self.filter_bar = QWidget(self)
        filters = QHBoxLayout(self.filter_bar)
        filters.setContentsMargins(0, 0, 0, 0)
        self.all_chip = QPushButton("All", self)
        self.all_chip.setToolTip(chip_tooltip("All"))
        self.all_chip.setCheckable(True)
        self.all_chip.setChecked(True)
        self.all_chip.clicked.connect(lambda checked=False: self._chip_clicked("All", bool(checked)))
        filters.addWidget(self.all_chip)
        self.chips = {}
        for name in STATE_CHIPS:
            chip = QPushButton(str(name), self)
            chip.setToolTip(chip_tooltip(name))
            chip.setCheckable(True)
            chip.clicked.connect(lambda checked=False, n=name: self._chip_clicked(n, bool(checked)))
            filters.addWidget(chip)
            self.chips[name] = chip
        filters.addStretch(1)
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search file, mod, status, action")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(240)
        self.search_edit.textChanged.connect(self._update_filter)
        filters.addWidget(self.search_edit)
        layout.addWidget(self.filter_bar)
        self.filter_bar.setVisible(not self.read_only)

        self.qt_model = ReviewTableModel(self.data, self)
        self.proxy = ReviewFilterProxy(self)
        self.proxy.setSourceModel(self.qt_model)
        self.table = QTableView(self)
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(SELECT_ROWS)
        if self.read_only:
            self.table.setSelectionMode(NO_SELECTION)
            self.table.setEditTriggers(NO_EDIT_TRIGGERS)
        else:
            self.table.setSelectionMode(EXTENDED_SELECTION)
            self.table.setEditTriggers(EDIT_TRIGGERS_SINGLE_CLICK)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(True)
        header.setSectionResizeMode(_HEADER_INTERACTIVE)
        if len(COLUMNS):
            header.setSectionResizeMode(0, _HEADER_STRETCH)
        for column, width_value in ((1, 165), (2, 140), (3, 90), (4, 180)):
            if column < self.data.column_count():
                header.resizeSection(column, width_value)
        for column in (0, 1):
            self.table.setItemDelegateForColumn(column, ReviewNameDelegate(self))
        if not self.read_only:
            self.table.setItemDelegateForColumn(
                ACTION_COLUMN,
                ReviewActionDelegate(self.data, self._ui_settings["actionMenuMinWidth"], self),
            )
        self.table.clicked.connect(self._on_cell_clicked)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.table, 1)

        self.matches_label = QLabel("")
        self.matches_label.setProperty("role", "status")
        layout.addWidget(self.matches_label)

        self.empty_label = QLabel("")
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)

        self.bulk_widget = QWidget(self)
        self.bulk_layout = QGridLayout(self.bulk_widget)
        self.bulk_layout.setContentsMargins(0, 0, 0, 0)
        self.bulk_layout.setHorizontalSpacing(6)
        self.bulk_layout.setVerticalSpacing(6)
        self._bulk_order = []
        self.bulk_buttons = {}
        if self.read_only:
            bulk_specs = ()
        elif self.mode == "cleanup":
            bulk_specs = (
                ("Keep", "keep", False),
                ("Move to Overwrite", "move", False),
                ("Delete", "delete", True),
            )
        else:
            bulk_specs = (
                ("Set Overwrite", "overwrite", False),
                ("Set Reuse Staged File", "reuse", False),
                ("Set Keep Deleted", "keep", False),
                ("Move to Overwrite", "move_overwrite", False),
                ("Ignore", "ignore", False),
                ("Delete", "delete", False),
                ("Clean", "delete_logs", False),
            )
        for label, action, confirm in bulk_specs:
            button = QPushButton(label, self)
            button.ensurePolished()
            button.setToolTip(action_tooltip(action, self.mode))
            button.setMinimumWidth(max(button.sizeHint().width(), button.fontMetrics().horizontalAdvance(label) + 32))
            button.clicked.connect(
                lambda checked=False, a=action, c=confirm: self._bulk(a, c)
            )
            button.setEnabled(False)
            self._bulk_order.append(button)
            self.bulk_buttons[action] = button
        layout.addWidget(self.bulk_widget)
        self.bulk_widget.setVisible(not self.read_only)

        footer_row = QHBoxLayout()
        self.footer_label = QLabel(self.data.footer_text())
        self.footer_label.setWordWrap(True)
        footer_row.addWidget(self.footer_label, 1)
        self.cancel_button = QPushButton("Cancel", self)
        self.cancel_button.setToolTip(CANCEL_TOOLTIP)
        self.cancel_button.clicked.connect(self.reject)
        footer_row.addWidget(self.cancel_button)
        fallback_label = "Restore" if self.mode == "restore" else ("Clean Up" if self.mode == "cleanup" else "Apply")
        self.apply_button = QPushButton(str(model.confirm_label or fallback_label), self)
        self.apply_button.setToolTip(self.data.apply_tooltip())
        self.apply_button.clicked.connect(self._apply)
        footer_row.addWidget(self.apply_button)
        layout.addLayout(footer_row)

        self._settings = QSettings("MO2_Hardlink_Builder", "ReviewDialog")
        try:
            saved_header = self._settings.value(self._settings_key("header"))
            if saved_header is not None:
                header.restoreState(saved_header)
            if not self._ui_settings["reviewMaximized"]:
                saved_geometry = self._settings.value(self._settings_key("geometry"))
                if saved_geometry is not None:
                    self.restoreGeometry(saved_geometry)
        except Exception:
            pass
        if self._ui_settings["reviewMaximized"]:
            self.setWindowState(self.windowState() | WINDOW_MAXIMIZED)

        self._update_filter()
        self._refresh_footer()
        self._layout_bulk_buttons(max(1, self.width() - 64))
        self.table.setFocus()

    def _chip_clicked(self, name, checked):
        if self._chip_guard:
            return
        self._chip_guard = True
        try:
            if name == "All":
                if checked:
                    for chip in self.chips.values():
                        chip.setChecked(False)
                elif not any(chip.isChecked() for chip in self.chips.values()):
                    self.all_chip.setChecked(True)
            else:
                self.all_chip.setChecked(False)
                if not any(chip.isChecked() for chip in self.chips.values()):
                    self.all_chip.setChecked(True)
        finally:
            self._chip_guard = False
        self._update_filter()

    def _update_filter(self, *_args):
        states = {name for name, chip in self.chips.items() if chip.isChecked()}
        self.proxy.configure(states=states, search=self.search_edit.text())
        visible = self.proxy.rowCount()
        total = self.data.row_count()
        self.matches_label.setText(f"{visible} of {total} row(s)")
        if total == 0:
            message = {
                "restore": "No exceptions or conflicts found. Ready to restore game root to Clean.",
                "cleanup": "No unclean or kept files found. Nothing to clean.",
                "deploy": "No files to deploy. Nothing will be written to the game root.",
            }.get(self.mode, "No external changes found.")
        elif visible == 0:
            message = "No rows match the current filter."
        else:
            message = ""
        self.empty_label.setText(message)
        self.empty_label.setVisible(bool(message))

    def _selected_source_rows(self):
        rows = []
        selection = self.table.selectionModel()
        if selection is None:
            return rows
        for index in selection.selectedRows():
            rows.append(self.proxy.mapToSource(index).row())
        return sorted(set(rows))

    def _on_selection_changed(self, *_args):
        self._update_bulk_buttons()

    def _update_bulk_buttons(self):
        selected = [self.data.row_for_index(idx) for idx in self._selected_source_rows()]
        selected = [row for row in selected if row is not None]
        for action, button in self.bulk_buttons.items():
            if action == "delete_logs":
                supported = any(
                    row.get("domain") == LOGS_EPHEMERAL and "delete" in choices_for(row, self.mode)
                    for row in selected
                )
            else:
                supported = any(action in choices_for(row, self.mode) for row in selected)
            button.setEnabled(bool(selected) and supported)

    def _bulk(self, action, confirm=False):
        if self.read_only:
            return
        rows = self._selected_source_rows()
        if action == "delete_logs":
            rows = [
                idx for idx in rows
                if (self.data.row_for_index(idx) or {}).get("domain") == LOGS_EPHEMERAL
                and "delete" in choices_for(self.data.row_for_index(idx), self.mode)
            ]
            action = "delete"
        else:
            rows = [
                idx for idx in rows
                if action in choices_for(self.data.row_for_index(idx), self.mode)
            ]
        if not rows:
            return
        if confirm:
            if self.mode == "cleanup":
                text = f"Delete {len(rows)} selected file(s) permanently? This cannot be undone."
            elif action == "delete" and self.mode == "restore" and any(
                (self.data.row_for_index(idx) or {}).get("domain") == LOGS_EPHEMERAL for idx in rows
            ):
                text = f"Clean {len(rows)} selected log or ephemeral row(s)?"
            else:
                text = f"Apply Delete to {len(rows)} selected row(s)?"
            if not _confirm(self, "Confirm Delete", text):
                return
        self.data.apply_bulk(rows, action)
        self.qt_model.refresh()
        self._refresh_footer()
        self._update_bulk_buttons()

    def _on_cell_clicked(self, index):
        if self.read_only or not index.isValid() or index.column() != ACTION_COLUMN:
            return
        if not is_editable_column(index.column()):
            return
        QTimer.singleShot(0, lambda i=index: self._open_action_popup(i))

    def _open_action_popup(self, index):
        if self.read_only or not index.isValid() or index.column() != ACTION_COLUMN:
            return
        self.table.setCurrentIndex(index)
        self.table.edit(index)
        editors = [item for item in self.table.findChildren(QComboBox) if item.isVisible()]
        if editors:
            editors[-1].showPopup()

    def _on_double_click(self, index):
        if self.read_only or not index.isValid() or index.column() == ACTION_COLUMN:
            return
        source_row = self.proxy.mapToSource(index).row()
        row = self.data.row_for_index(source_row)
        if row is not None:
            DiffDialog(row, self).exec()

    def _layout_bulk_buttons(self, width):
        width = max(1, int(width))
        if getattr(self, "_bulk_width", None) == width:
            return
        self._bulk_width = width
        while self.bulk_layout.count():
            self.bulk_layout.takeAt(0)
        gap = self.bulk_layout.horizontalSpacing()
        row = column = 0
        used = 0
        for button in self._bulk_order:
            needed = button.minimumWidth()
            if column and used + gap + needed > width:
                row += 1
                column = 0
                used = 0
            self.bulk_layout.addWidget(button, row, column)
            used = needed if column == 0 else used + gap + needed
            column += 1

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "bulk_layout"):
            self._layout_bulk_buttons(self.width() - 64)

    def _request_cleanup(self):
        if not bool(getattr(self.model, "offer_cleanup", False)):
            return
        self.choice = "cleanup"
        self.accept()

    def _refresh_footer(self, *_args):
        self.footer_label.setText(self.data.footer_text())
        can_confirm = bool(getattr(self.model, "can_confirm", True))
        self.apply_button.setEnabled(bool(self.data.apply_enabled) and can_confirm)
        self._update_filter()
        self._update_bulk_buttons()

    def _apply(self):
        if not self.data.apply_enabled or not bool(getattr(self.model, "can_confirm", True)):
            return
        if self.mode == "cleanup":
            counts = self.data.summary_counts()
            if counts["delete"]:
                text = (
                    f"Confirm Clean-up: {counts['move']} move to Overwrite, "
                    f"{counts['keep']} keep, {counts['delete']} delete. "
                    "Delete is permanent and cannot be undone."
                )
                if not _confirm(self, "Confirm Clean-up", text):
                    return
        elif self.mode in ("reconcile", "redeploy"):
            text = self.data.delete_confirmation_text()
            if text and not _confirm(self, "Confirm Redeploy", text):
                return
        self.choice = "confirm"
        self.accept()

    def done(self, result):
        try:
            if self._settings is not None:
                if not self.isMaximized():
                    self._settings.setValue(self._settings_key("geometry"), self.saveGeometry())
                self._settings.setValue(
                    self._settings_key("header"), self.table.horizontalHeader().saveState()
                )
        except Exception:
            pass
        super().done(result)

    def _settings_key(self, kind):
        return review_settings_key(kind, self.mode, self._profile_key)

    @staticmethod
    def _rows_from_model(model):
        review = getattr(model, "review", None)
        if review is not None:
            rows = review.rows
        else:
            rows = getattr(model, "deploy_rows", ()) or ()
        raw_rows = []
        for row in rows:
            if hasattr(row, "__dataclass_fields__"):
                item = {field.name: getattr(row, field.name) for field in fields(row)}
            elif isinstance(row, dict):
                item = dict(row)
            else:
                item = {}
            item.update({
                "matchedRule": item.get("matched_rule") or item.get("matchedRule"),
                "ruleDefaultAction": (
                    item.get("default_action") if item.get("matched_rule") or item.get("matchedRule") else None
                ),
                "legacyKeepMapped": bool(item.get("legacy_keep_mapped")),
                "mutableRule": item.get("mutable_rule") or item.get("mutableRule"),
                "stagingPath": item.get("staging_path") or item.get("stagingPath") or "",
                "stagingInModFolder": bool(item.get("in_mod_folder")),
                "gameSize": item.get("game_size"),
                "gameMtimeNs": item.get("game_mtime_ns"),
                "stagingSize": item.get("staging_size"),
                "stagingMtimeNs": item.get("staging_mtime_ns"),
                "diffNote": item.get("diff_note") or "",
                "fallbackWarnings": list(item.get("fallback_warnings") or ()),
                "mod": item.get("mod") or item.get("owner") or "",
                "owner": item.get("owner") or item.get("mod") or "Unmanaged",
                "informational": bool(item.get("informational")),
                "readOnly": bool(item.get("read_only") or item.get("readOnly")),
                "generated": bool(item.get("generated")),
                "overwritePath": item.get("overwrite_path") or item.get("overwritePath") or "",
                "incomingPath": item.get("incoming_path") or item.get("incomingPath") or "",
                "blockedReason": item.get("blocked_reason") or item.get("blockedReason") or "",
            })
            raw_rows.append(item)
        return raw_rows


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
        try:
            if FORM_ALL_NON_FIXED is not None:
                form.setFieldGrowthPolicy(FORM_ALL_NON_FIXED)
            if FORM_DONT_WRAP is not None:
                form.setRowWrapPolicy(FORM_DONT_WRAP)
        except Exception:
            pass
        for key, value in rows:
            key_label = QLabel(str(key))
            value_text = str(value)
            value_label = QLabel(value_text)
            value_label.setWordWrap(True)
            value_label.setSizePolicy(SIZE_POLICY_EXPANDING, SIZE_POLICY_MINIMUM_EXPANDING)
            value_label.setTextInteractionFlags(TEXT_SELECTABLE_BY_MOUSE)
            explicit_lines = value_text.count("\n") + 1
            approx_lines = max(explicit_lines, (len(value_text) + 54) // 55)
            value_label.setMinimumHeight(
                max(20, value_label.fontMetrics().lineSpacing() * approx_lines + 6)
            )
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

        if model.can_confirm and self.confirm_button is not None:
            self.close_button.setAutoDefault(False)

    def _confirm(self):
        self.choice = "confirm"
        self.accept()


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
            "status: runtime_modified, refchange, both_changed, deleted_runtime, srcdeleted\n"
            "action: overwrite, reuse, keep, move_overwrite, delete\n"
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


def _section_label(text, parent):
    label = QLabel(str(text), parent)
    font = label.font()
    font.setBold(True)
    label.setFont(font)
    return label


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MO2 Hardlinker [Cyberpunk 2077] Settings")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)

        layout.addWidget(_section_label("Notifications", self))
        self.popup_check = QCheckBox("Show a result pop-up after operations", self)
        self.popup_check.setToolTip(
            "Show a native summary after Deploy, Redeploy, Restore, and Clean-up."
        )
        self.popup_check.toggled.connect(self._popup_toggled)
        layout.addWidget(self.popup_check)
        notifications = QFormLayout()
        self.seconds_spin = QSpinBox(self)
        self.seconds_spin.setRange(0, 300)
        self.seconds_spin.setSpecialValueText("Stay open")
        self.seconds_spin.setSuffix(" seconds")
        self.seconds_spin.setToolTip("0 keeps the pop-up open until you close it.")
        notifications.addRow("Auto-close after", self.seconds_spin)
        layout.addLayout(notifications)

        layout.addWidget(_section_label("Review window", self))
        self.maximize_check = QCheckBox("Open the review window maximized", self)
        self.maximize_check.setToolTip("Start Redeploy, Restore, and Clean-up tables at maximum size.")
        layout.addWidget(self.maximize_check)
        review = QFormLayout()
        self.action_width_spin = QSpinBox(self)
        self.action_width_spin.setRange(160, 1600)
        self.action_width_spin.setSingleStep(20)
        self.action_width_spin.setSuffix(" px")
        self.action_width_spin.setToolTip(
            "Minimum width of the Action dropdown list; wide labels make it grow."
        )
        review.addRow("Action menu width", self.action_width_spin)
        layout.addLayout(review)

        row = QHBoxLayout()
        self.reset_button = QPushButton("Reset Defaults", self)
        self.reset_button.clicked.connect(lambda: self._populate(UI_SETTING_DEFAULTS))
        row.addWidget(self.reset_button)
        row.addStretch(1)
        cancel_button = QPushButton("Cancel", self)
        cancel_button.clicked.connect(self.reject)
        row.addWidget(cancel_button)
        self.save_button = QPushButton("Save", self)
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save)
        row.addWidget(self.save_button)
        layout.addLayout(row)

        self.values = load_ui_settings()
        self._populate(self.values)

    def _populate(self, values):
        self.popup_check.setChecked(bool(values["popupEnabled"]))
        self.seconds_spin.setValue(int(values["autoCloseSeconds"]))
        self.maximize_check.setChecked(bool(values["reviewMaximized"]))
        self.action_width_spin.setValue(int(values["actionMenuMinWidth"]))
        self._popup_toggled(self.popup_check.isChecked())

    def _popup_toggled(self, checked):
        self.seconds_spin.setEnabled(bool(checked))

    def _save(self):
        self.values = save_ui_settings({
            "popupEnabled": self.popup_check.isChecked(),
            "autoCloseSeconds": self.seconds_spin.value(),
            "reviewMaximized": self.maximize_check.isChecked(),
            "actionMenuMinWidth": self.action_width_spin.value(),
        })
        self.accept()


class OperationResultDialog(QDialog):
    def __init__(self, model, parent=None, auto_close_seconds=8):
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle(str(model.title))
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)

        layout.addWidget(_section_label(model.title, self))
        subtitle = str(getattr(model, "subtitle", "") or "")
        if subtitle:
            subtitle_label = QLabel(subtitle, self)
            subtitle_label.setWordWrap(True)
            layout.addWidget(subtitle_label)

        form = QFormLayout()
        for key, value in tuple(getattr(model, "rows", ()) or ())[:5]:
            form.addRow(str(key), QLabel(str(value), self))
        layout.addLayout(form)

        warnings = tuple(getattr(model, "warnings", ()) or ())
        if warnings:
            warning_label = QLabel("\n".join(str(item) for item in warnings), self)
            warning_label.setWordWrap(True)
            layout.addWidget(warning_label)

        self.auto_close_seconds = max(0, int(auto_close_seconds))
        if self.auto_close_seconds:
            note = f"Closes automatically in {self.auto_close_seconds} seconds."
        else:
            note = "Stays open until closed."
        note_label = QLabel(note, self)
        layout.addWidget(note_label)

        row = QHBoxLayout()
        row.addStretch(1)
        close_button = QPushButton("Close", self)
        close_button.setDefault(True)
        close_button.clicked.connect(self.accept)
        row.addWidget(close_button)
        layout.addLayout(row)

        if self.auto_close_seconds:
            self._auto_close_timer = QTimer(self)
            self._auto_close_timer.setSingleShot(True)
            self._auto_close_timer.timeout.connect(self.accept)
            self._auto_close_timer.start(self.auto_close_seconds * 1000)
