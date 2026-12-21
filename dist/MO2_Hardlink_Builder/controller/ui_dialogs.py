"""Native-styled preview, result, report, and filter dialogs."""

from dataclasses import fields
from pathlib import Path

from ..qt_compat import (
    ALIGN_RIGHT,
    DECORATION_ROLE,
    DISPLAY_ROLE,
    EDIT_ROLE,
    EDIT_TRIGGERS_SINGLE_CLICK,
    ELIDE_MIDDLE,
    EXTENDED_SELECTION,
    FORM_ALL_NON_FIXED,
    FORM_DONT_WRAP,
    HORIZONTAL,
    SELECT_ROWS,
    STYLE_CC_COMBOBOX,
    STYLE_CE_COMBOBOX,
    STYLE_PE_INDICATOR_ARROW_DOWN,
    TEXT_SELECTABLE_BY_MOUSE,
    TOOLTIP_ROLE,
    TOOL_BUTTON_TEXT_BESIDE_ICON,
    USER_ROLE,
    QAbstractTableModel,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QIcon,
    QLabel,
    QLineEdit,
    QMessageBox,
    QModelIndex,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSettings,
    QSizePolicy,
    SIZE_POLICY_EXPANDING,
    SIZE_POLICY_MINIMUM_EXPANDING,
    QSortFilterProxyModel,
    QSplitter,
    QStyle,
    QStyleOptionComboBox,
    QStyledItemDelegate,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
    Qt,
)
from .domains import DOMAINS, LOGS_EPHEMERAL
from .external_rules import format_rule_lines, load_rules, parse_rule_lines, save_rules
from .review_model import (
    ACTION_COLUMN,
    COLUMNS,
    DEFAULT_BULK_SCOPE,
    STATE_CHIPS,
    ReviewTableData,
    chip_label,
    is_editable_column,
    overview_fields,
)
from .review_state import (
    ACTION_LABELS,
    MAPPED_LABEL,
    STATUS_LABELS,
    ReviewState,
    choices_for,
)
from .ui_format import PreviewModel, ResultModel, _format_mtime, build_domain_badges

CE_ComboBox = STYLE_CE_COMBOBOX
CC_ComboBox = STYLE_CC_COMBOBOX
PE_IndicatorArrowDown = STYLE_PE_INDICATOR_ARROW_DOWN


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


class ReviewTableModel(QAbstractTableModel):
    """Flat table adapter over ReviewTableData. No per-row widgets."""

    def __init__(self, data_obj: ReviewTableData, parent=None):
        super().__init__(parent)
        self.data_obj = data_obj

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.data_obj.row_count()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=DISPLAY_ROLE):
        if role == DISPLAY_ROLE and orientation == HORIZONTAL:
            return self.data_obj.header(section)
        return None

    def data(self, index, role=DISPLAY_ROLE):
        if not index.isValid():
            return None
        row = index.row()
        column = index.column()
        if role == DISPLAY_ROLE:
            return self.data_obj.cell(row, column)
        if role == EDIT_ROLE:
            if column != ACTION_COLUMN:
                return None
            r = self.data_obj.row_for_index(row)
            return self.data_obj.action(r) if r is not None else None
        if role == TOOLTIP_ROLE:
            return self.data_obj.tooltip(row)
        if role == USER_ROLE:
            r = self.data_obj.row_for_index(row)
            return str(r.get("key")) if r is not None else None
        if role == DECORATION_ROLE and column == 2:
            r = self.data_obj.row_for_index(row) or {}
            parent = self.parent()
            if parent is not None and hasattr(parent, "style"):
                status = str(r.get("status") or "")
                if r.get("blocked") or status in ("pending_mod_collision", "blocked", "protected"):
                    name = "SP_MessageBoxCritical"
                elif status == "new_unmanaged":
                    name = "SP_FileIcon"
                elif status == "deleted_runtime":
                    name = "SP_TrashIcon"
                elif status == "ephemeral":
                    name = "SP_DialogDiscardButton"
                elif status == "srcdeleted":
                    name = "SP_DialogDiscardButton"
                elif status == "refchange":
                    name = "SP_MessageBoxWarning"
                elif status in ("runtime_modified", "both_changed"):
                    name = "SP_MessageBoxWarning"
                else:
                    name = "SP_DialogOkButton"
                return standard_icon(parent, name)
        return None

    def flags(self, index):
        base = super().flags(index)
        if index.isValid() and is_editable_column(index.column()):
            return base | _ITEM_IS_EDITABLE
        return base

    def setData(self, index, value, role=EDIT_ROLE):
        if not index.isValid() or index.column() != ACTION_COLUMN:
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
            self.dataChanged.emit(self.index(0, 0), self.index(rows - 1, len(COLUMNS) - 1))


class ReviewFilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.domains = set(DOMAINS) - {LOGS_EPHEMERAL}
        self.states = set()
        self.search_text = ""
        self.show_logs = False
        self.setDynamicSortFilter(True)

    def configure(self, domains=None, states=None, search="", show_logs=False):
        self.domains = set(domains) if domains is not None else set(DOMAINS)
        self.states = set(states or ())
        self.search_text = str(search or "")
        self.show_logs = bool(show_logs)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        if isinstance(model, ReviewTableModel):
            return model.data_obj.row_matches(
                source_row, self.domains, self.states, self.search_text, self.show_logs
            )
        return True

    def lessThan(self, left, right):
        model = self.sourceModel()
        if isinstance(model, ReviewTableModel):
            lv = model.data_obj.cell(left.row(), left.column()).casefold()
            rv = model.data_obj.cell(right.row(), right.column()).casefold()
            return lv < rv
        return super().lessThan(left, right)


class ReviewActionDelegate(QStyledItemDelegate):
    """Click/edit Action editor using native QComboBox, no persistent row widgets."""

    def __init__(self, data_obj: ReviewTableData, parent=None):
        super().__init__(parent)
        self.data_obj = data_obj

    def createEditor(self, parent, option, index):
        row = self.data_obj.row_by_key(index.data(USER_ROLE))
        choices = choices_for(row, self.data_obj.mode) if row is not None else ()
        if not choices:
            return None
        editor = QComboBox(parent)
        for action in choices:
            label = self.data_obj.option_label(row, action) if row is not None else ACTION_LABELS.get(action, action)
            editor.addItem(label, action)
        return editor

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if not index.isValid() or not is_editable_column(index.column()):
            return
        widget = getattr(option, "widget", None)
        style = widget.style() if widget is not None else None
        if style is None:
            return
        combo = QStyleOptionComboBox()
        combo.rect = option.rect.adjusted(1, 1, -1, -1)
        combo.palette = option.palette
        combo.state = option.state
        combo.currentText = str(index.data(DISPLAY_ROLE) or "")
        combo.editable = False
        try:
            if CC_ComboBox is not None and hasattr(style, "drawComplexControl"):
                style.drawComplexControl(CC_ComboBox, combo, painter, widget)
            elif CE_ComboBox is not None:
                style.drawControl(CE_ComboBox, combo, painter, widget)
            else:
                raise AttributeError("Qt combo style control unavailable")
        except Exception:
            arrow_rect = option.rect.adjusted(option.rect.width() - 18, 0, -4, 0)
            arrow = QStyleOptionComboBox()
            arrow.rect = arrow_rect
            arrow.palette = option.palette
            arrow.state = option.state
            if PE_IndicatorArrowDown is not None:
                try:
                    style.drawPrimitive(PE_IndicatorArrowDown, arrow, painter, widget)
                except Exception:
                    pass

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


class ReviewDialog(QDialog):
    """CP2077-only native Review UI: flat table, delegate action editor, inline diff."""

    def __init__(self, model: PreviewModel, parent=None, profile_key="", rows=None, mode=None):
        super().__init__(parent)
        self.model = model
        self.mode = str(mode or getattr(model, "mode", None) or "redeploy")
        self.choice = None
        self._profile_key = str(profile_key or "")
        raw_rows = list(rows) if rows is not None else self._rows_from_model(model)
        base_counts = dict(getattr(model, "restore_counts", ()) or ())
        self.data = ReviewTableData(raw_rows, mode=self.mode, base_counts=base_counts)
        self.review_state = self.data.state
        self.setWindowTitle("External Changes Review")
        if self.mode == "restore":
            self.setWindowTitle("Restore Review")
        self.resize(1040, 660)
        layout = QVBoxLayout(self)

        default_heading = (
            "Review restore exceptions before returning the game root to Clean."
            if self.mode == "restore"
            else "Review runtime drift and new unmanaged files before applying."
        )
        heading = QLabel(str(model.subtitle or default_heading))
        heading.setWordWrap(True)
        layout.addWidget(heading)
        notices = [str(item) for item in (getattr(model, "warnings", ()) or ()) if str(item).strip()]
        if notices:
            notice_label = QLabel("\n".join(notices))
            notice_label.setWordWrap(True)
            notice_label.setProperty("restoreNotice", True)
            layout.addWidget(notice_label)

        badge_row = QHBoxLayout()
        badges = list(getattr(model, "badges", ()) or ()) or list(build_domain_badges(raw_rows))
        self.badge_labels = {}
        for badge in badges:
            label = QLabel(badge.text)
            label.setToolTip(badge.tooltip)
            badge_row.addWidget(label)
            self.badge_labels[badge.domain] = label
        badge_row.addStretch(1)
        layout.addLayout(badge_row)

        chip_row = QHBoxLayout()
        self.domain_chips = {}
        for domain in DOMAINS:
            chip = QToolButton()
            chip.setText(chip_label(domain))
            chip.setCheckable(True)
            chip.setChecked(domain != LOGS_EPHEMERAL)
            chip.setToolTip(f"Filter {domain} rows")
            chip.toggled.connect(lambda checked, c=chip: self._style_chip(c, checked))
            chip.toggled.connect(self._update_filter)
            self._style_chip(chip, chip.isChecked())
            chip_row.addWidget(chip)
            self.domain_chips[domain] = chip
        self.state_chips = {}
        for state_name in STATE_CHIPS:
            chip = QToolButton()
            chip.setText(chip_label(state_name))
            chip.setCheckable(True)
            chip.setToolTip(f"Filter {state_name} rows")
            chip.toggled.connect(lambda checked, c=chip: self._style_chip(c, checked))
            chip.toggled.connect(self._update_filter)
            self._style_chip(chip, False)
            chip_row.addWidget(chip)
            self.state_chips[state_name] = chip
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search path, mod, domain, state")
        self.search_edit.textChanged.connect(self._update_filter)
        chip_row.addWidget(self.search_edit, 1)
        layout.addLayout(chip_row)

        splitter = QSplitter(Qt.Orientation.Horizontal if hasattr(Qt, "Orientation") else Qt.Horizontal, self)
        self.splitter = splitter
        self.table = QTableView(splitter)
        self.table.setSelectionBehavior(SELECT_ROWS)
        self.table.setSelectionMode(EXTENDED_SELECTION)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setEditTriggers(EDIT_TRIGGERS_SINGLE_CLICK)
        self.table.setTextElideMode(ELIDE_MIDDLE)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setItemDelegateForColumn(
            ACTION_COLUMN, ReviewActionDelegate(self.data, self.table)
        )
        self.table.horizontalHeader().setSectionResizeMode(_HEADER_INTERACTIVE)
        self.proxy = ReviewFilterProxy(self)
        self.qt_model = ReviewTableModel(self.data, self)
        self.proxy.setSourceModel(self.qt_model)
        self.table.setModel(self.proxy)
        self.table.horizontalHeader().setStretchLastSection(True)
        self._configure_columns()
        self.table.selectionModel().currentRowChanged.connect(self._update_details)
        self.table.selectionModel().selectionChanged.connect(self._refresh_footer)

        detail_pane = QWidget(splitter)
        detail_layout = QVBoxLayout(detail_pane)
        self.detail_labels = {}
        form = QFormLayout()
        form.setLabelAlignment(ALIGN_RIGHT)
        for key in (
            "Path", "Domain", "State", "Owner", "Baseline", "Backup",
            "Method", "st_ino", "st_dev", "Deploy nlink", "Live nlink", "Hardlink rule", "Rule",
            "Source", "Overwrite target", "Incoming file", "Blocked reason", "Planned effect",
        ):
            value = QLabel("-")
            value.setWordWrap(True)
            value.setTextInteractionFlags(TEXT_SELECTABLE_BY_MOUSE)
            form.addRow(QLabel(key), value)
            self.detail_labels[key] = value
        detail_layout.addLayout(form)
        self.diff_view = QPlainTextEdit()
        self.diff_view.setReadOnly(True)
        self.diff_view.setPlaceholderText("Unified text diff for readable configs and scripts.")
        detail_layout.addWidget(self.diff_view, 1)
        splitter.addWidget(self.table)
        splitter.addWidget(detail_pane)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        self._settings = QSettings("MO2_Hardlink_Builder", "ReviewDialog")
        settings_key = f"splitter/{self._profile_key}" if self._profile_key else "splitter"
        self._settings_key = settings_key
        saved = self._settings.value(settings_key)
        if saved is not None:
            try:
                self.splitter.restoreState(saved)
            except Exception:
                pass

        bulk = QHBoxLayout()
        bulk.addWidget(QLabel("Scope:"))
        self.scope_combo = QComboBox()
        for label, value in (
            ("Selected rows", "selected"),
            ("Visible filtered rows", "visible"),
            ("All rows", "all"),
        ):
            self.scope_combo.addItem(label, value)
        self.scope_combo.setCurrentIndex(max(0, self.scope_combo.findData(DEFAULT_BULK_SCOPE)))
        bulk.addWidget(self.scope_combo)
        self.bulk_buttons = {}
        if self.mode == "restore":
            bulk_specs = (
                ("Move to Overwrite", "move_overwrite", False),
                ("Ignore", "ignore", False),
                ("Delete...", "delete", True),
                ("Clean...", "delete_logs", True),
            )
        else:
            bulk_specs = (
                ("Set Overwrite", "overwrite", False),
                ("Set Reuse Staged File", "reuse", False),
                ("Set Keep Deleted", "keep", False),
                ("Move to Overwrite", "move_overwrite", False),
                ("Ignore", "ignore", False),
                ("Delete...", "delete", True),
                ("Clean...", "delete_logs", True),
            )
        for label, action, confirm in bulk_specs:
            button = QPushButton(label)
            button.clicked.connect(
                lambda checked=False, a=action, c=confirm: self._bulk(a, c)
            )
            bulk.addWidget(button)
            self.bulk_buttons[action] = button
        bulk.addStretch(1)
        layout.addLayout(bulk)

        self.footer_label = QLabel(self.data.footer_text())
        self.footer_label.setWordWrap(True)
        layout.addWidget(self.footer_label)

        self._matches_label = QLabel("")
        layout.addWidget(self._matches_label)
        self.empty_label = QLabel(
            "No exceptions or conflicts found. Ready to restore game root to Clean."
            if self.mode == "restore"
            else "No external changes found."
        )
        self.empty_label.setWordWrap(True)
        self.empty_label.setVisible(len(raw_rows) == 0)
        layout.addWidget(self.empty_label)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        button_row.addWidget(self.cancel_button)
        self.preview_button = QPushButton("Preview Changes")
        self.preview_button.clicked.connect(self._refresh_all)
        button_row.addWidget(self.preview_button)
        self.apply_button = QPushButton(str(model.confirm_label or ("Restore" if self.mode == "restore" else "Apply")))
        self.apply_button.clicked.connect(self._apply)
        button_row.addWidget(self.apply_button)
        layout.addLayout(button_row)

        self._update_filter()
        self._refresh_footer()
        self._select_first_row()

    def _style_chip(self, chip, checked):
        chip.setToolButtonStyle(TOOL_BUTTON_TEXT_BESIDE_ICON)
        chip.setIcon(standard_icon(chip, "SP_DialogApplyButton") if checked else QIcon())

    def _configure_columns(self):
        header = self.table.horizontalHeader()
        metrics = self.table.fontMetrics()

        def measure(text):
            text = str(text or "")
            advance = getattr(metrics, "horizontalAdvance", None)
            return advance(text) if advance is not None else metrics.width(text)

        def width(samples, minimum):
            return max([minimum] + [measure(sample) + 34 for sample in samples])

        rows = self.data.rows
        self.table.setColumnWidth(0, 430)
        self.table.setColumnWidth(1, width(DOMAINS, 190))
        self.table.setColumnWidth(2, width(list(STATUS_LABELS.values()), 150))
        self.table.setColumnWidth(3, width([str(row.get("owner") or row.get("mod") or "") for row in rows], 130))
        self.table.setColumnWidth(4, width([str(row.get("proof") or "") for row in rows], 120))
        self.table.setColumnWidth(5, width(list(ACTION_LABELS.values()) + ["Blocked"], 165))
        self.table.setColumnWidth(6, 210)
        header.setStretchLastSection(True)

    @staticmethod
    def _rows_from_model(model):
        review = getattr(model, "review", None)
        if review is None:
            return []
        raw_rows = []
        for row in review.rows:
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

    def _update_filter(self, *_args):
        domains = {d for d, chip in self.domain_chips.items() if chip.isChecked()}
        states = {s for s, chip in self.state_chips.items() if chip.isChecked()}
        show_logs = LOGS_EPHEMERAL in domains
        self.proxy.configure(domains, states, self.search_edit.text(), show_logs)
        visible = self.proxy.rowCount()
        self._matches_label.setText(f"{visible} matching row(s)")

    def _selected_source_rows(self):
        rows = []
        sel = self.table.selectionModel()
        if sel is None:
            return rows
        for index in sel.selectedRows():
            rows.append(self.proxy.mapToSource(index).row())
        return sorted(set(rows))

    def _visible_source_rows(self):
        rows = []
        for proxy_row in range(self.proxy.rowCount()):
            rows.append(self.proxy.mapToSource(self.proxy.index(proxy_row, 0)).row())
        return rows

    def _scope_rows(self):
        scope = self.scope_combo.currentData() or DEFAULT_BULK_SCOPE
        return self.data.scope_indices(
            scope, selected=self._selected_source_rows(), visible=self._visible_source_rows()
        )

    def _bulk(self, action, confirm=False):
        if action == "delete_logs":
            rows = [
                idx for idx in self._scope_rows()
                if self.data.row_for_index(idx).get("domain") == LOGS_EPHEMERAL
            ]
            action = "delete"
        else:
            rows = self._scope_rows()
        if not rows:
            return
        if confirm:
            try:
                yes = QMessageBox.StandardButton.Yes
                buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            except AttributeError:
                yes = QMessageBox.Yes
                buttons = QMessageBox.Yes | QMessageBox.No
            label = "Clean..." if action == "delete" and self.mode == "restore" and any(
                self.data.row_for_index(idx).get("domain") == LOGS_EPHEMERAL for idx in rows
            ) else ACTION_LABELS.get(action, action)
            if QMessageBox.question(
                self, "Confirm destructive action",
                f"Apply {label} to {len(rows)} row(s)?",
                buttons,
            ) != yes:
                return
        self.data.apply_bulk(rows, action)
        self.qt_model.refresh()
        self._refresh_footer()
        self._update_details()

    def _update_details(self, *_args):
        index = self.table.currentIndex()
        if not index.isValid():
            return
        source_row = self.proxy.mapToSource(index).row()
        row = self.data.row_for_index(source_row)
        if row is None:
            return
        overview = overview_fields(row)
        info = {
            "Path": row.get("path") or row.get("key") or "-",
            "Domain": row.get("domain") or "-",
            "State": STATUS_LABELS.get(str(row.get("status")), str(row.get("status") or "-")),
            "Owner": row.get("owner") or row.get("mod") or "Unmanaged",
            "Baseline": overview["Baseline"],
            "Backup": overview["Backup"],
            "Method": row.get("method") or "hardlink",
            "st_ino": str(row.get("st_ino", row.get("inode", "unknown"))),
            "st_dev": str(row.get("st_dev", row.get("dev", "unknown"))),
            "Deploy nlink": overview["Deploy nlink"],
            "Live nlink": overview["Live nlink"],
            "Hardlink rule": (
                "Restore does not relink captured files after capture."
                if self.mode == "restore"
                else (
                    "In-place edits reflect directly in staging and are not flagged as drift."
                    if str(row.get("method") or "hardlink") != "copy"
                    else "Copy mode; independent target."
                )
            ),
            "Rule": row.get("mutableRule") or row.get("mutable_rule") or "none",
            "Source": row.get("stagingPath") or row.get("source") or "unknown",
            "Overwrite target": row.get("overwritePath") or row.get("overwrite_path") or "-",
            "Incoming file": row.get("incomingPath") or row.get("incoming_path") or "-",
            "Blocked reason": row.get("blockedReason") or row.get("blocked_reason") or "-",
            "Planned effect": self.data.consequence_detail(row),
        }
        for key, label in self.detail_labels.items():
            label.setText(str(info.get(key, "-")))
            label.setToolTip(str(row.get("tooltip") or ""))
        diff = str(row.get("diff") or "")
        note = str(row.get("diffNote") or "")
        self.diff_view.setPlainText(diff if diff else note)

    def _select_first_row(self):
        if self.proxy.rowCount() > 0:
            self.table.selectRow(0)
            self._update_details()

    def _refresh_footer(self, *_args):
        self.footer_label.setText(self.data.footer_text())
        self.apply_button.setEnabled(bool(self.data.apply_enabled))
        self._update_filter()

    def _refresh_all(self):
        self.qt_model.beginResetModel()
        self.qt_model.endResetModel()
        self._update_filter()
        self._refresh_footer()
        self._select_first_row()

    def _apply(self):
        if not self.data.apply_enabled:
            return
        self.choice = "confirm"
        self.accept()

    def done(self, result):
        try:
            if self._settings is not None:
                self._settings.setValue(self._settings_key, self.splitter.saveState())
        except Exception:
            pass
        super().done(result)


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
