"""Show editable custom harvest rules alongside locked built-in rules."""
from ..qt_compat import (
    Qt, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QListWidget, QListWidgetItem,
)
from . import theme


def _no_item_flags():
    """Qt6 moved the enum under Qt.ItemFlag; Qt5 keeps it on Qt directly."""
    try:
        return Qt.ItemFlag.NoItemFlags
    except AttributeError:
        return Qt.NoItemFlags


class HarvestFilterTab(QWidget):
    """Tab 3: Harvest Filter — add / remove the exclusion rules of the harvest step."""

    def __init__(self):
        super().__init__()
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(8)

        intro = QLabel(
            "<b>Harvest Filter</b><br>"
            "Files and folders that match a rule below are <b>not</b> harvested into "
            "<i>standalone_generated_files</i> and are not re-deployed from it. "
            "Changes are saved immediately and apply from the next build."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.file_label = QLabel("")
        self.file_label.setWordWrap(True)
        try:
            self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        except AttributeError:
            self.file_label.setTextFormat(Qt.PlainText)
        self.file_label.setStyleSheet(f"color: {theme.accent(self, 'muted')}; font-size: 11px;")
        layout.addWidget(self.file_label)

        # Add row
        add_row = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("Type a rule, e.g.  *.tmp   or   Data/backup/   or   /readme.txt")
        self.btn_add = QPushButton("Add")
        self.btn_add.setStyleSheet(
            theme.button_style(self, "#1565C0", "#1976D2", height=28, padding_x=18)
        )
        add_row.addWidget(self.input_edit)
        add_row.addWidget(self.btn_add)
        layout.addLayout(add_row)

        help_label = QLabel(
            "Syntax: <code>*.log</code> any file or folder with that name &nbsp;|&nbsp; "
            "<code>backup/</code> folders only &nbsp;|&nbsp; "
            "<code>Data/SKSE/*.log</code> path from the standalone root &nbsp;|&nbsp; "
            "<code>/steam_appid.txt</code> anchored to the root. "
            "Wildcards: <code>*</code> <code>?</code> <code>**</code>. Not case-sensitive."
        )
        help_label.setWordWrap(True)
        help_label.setStyleSheet(f"color: {theme.accent(self, 'muted')}; font-size: 11px;")
        layout.addWidget(help_label)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        # Messages echo user-typed text: never interpret it as rich text / HTML.
        try:
            self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        except AttributeError:
            self.status_label.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status_label)

        # Custom rules
        self.custom_title = QLabel("<b>Custom rules</b>")
        layout.addWidget(self.custom_title)

        self.user_list = QListWidget()
        self.user_list.setStyleSheet(theme.list_style(self, item_padding=5))
        layout.addWidget(self.user_list, 1)

        remove_row = QHBoxLayout()
        self.btn_remove = QPushButton("Remove Selected")
        self.btn_remove.setEnabled(False)
        self.btn_remove.setStyleSheet(
            theme.button_style(self, "#C62828", "#D32F2F", height=28, padding_x=18)
        )
        remove_row.addWidget(self.btn_remove)
        remove_row.addStretch(1)
        layout.addLayout(remove_row)

        # Built-in rules (locked)
        self.builtin_title = QLabel("<b>Built-in rules</b> (locked, cannot be edited or removed)")
        layout.addWidget(self.builtin_title)

        self.builtin_list = QListWidget()
        self.builtin_list.setStyleSheet(
            theme.list_style(self, item_padding=5, item_text=theme.accent(self, "muted"))
        )
        layout.addWidget(self.builtin_list, 1)

    # Setters / getters used by the controller
    def set_file_path(self, path_text: str):
        self.file_label.setText(f"Rules file: {path_text}")

    def set_user_rules(self, rules):
        self.user_list.clear()
        for rule in rules:
            self.user_list.addItem(rule)
        self.custom_title.setText(f"<b>Custom rules</b> ({len(rules)})")
        self.btn_remove.setEnabled(False)

    def set_builtin_rules(self, core_rules, default_rules):
        self.builtin_list.clear()
        for label, rules in (("core", core_rules), ("default", default_rules)):
            for rule in rules:
                item = QListWidgetItem(f"\U0001F512  {rule}    ({label})")
                item.setFlags(_no_item_flags())  # not enabled, not selectable
                self.builtin_list.addItem(item)
        self.builtin_title.setText(
            f"<b>Built-in rules</b> ({len(core_rules) + len(default_rules)}) "
            "— locked, cannot be edited or removed"
        )

    def input_text(self) -> str:
        return self.input_edit.text()

    def clear_input(self):
        self.input_edit.clear()

    def selected_user_rule(self):
        item = self.user_list.currentItem()
        return item.text() if item is not None and item.isSelected() else None

    def show_status(self, message: str, ok: bool = True):
        color = theme.accent(self, "success" if ok else "error")
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.setText(message)
