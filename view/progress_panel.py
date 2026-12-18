"""Show registered standalones and their build metadata."""
from ..qt_compat import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QListWidget, QTextBrowser,
)
from . import theme


class ManagerTab(QWidget):
    """Tab 2: Standalone Manager — list of registered builds with metadata display."""

    def __init__(self):
        super().__init__()
        self._build_ui()

    def _build_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(15)

        # Left panel: build list
        left_panel = QVBoxLayout()
        left_panel.setSpacing(8)
        left_panel.addWidget(QLabel("<b>Registered Standalone Builds:</b>"))

        self.standalone_list = QListWidget()
        self.standalone_list.setStyleSheet(theme.list_style(self, item_padding=8))
        left_panel.addWidget(self.standalone_list)

        btn_row = QHBoxLayout()
        self.btn_refresh_list = QPushButton("Refresh List")
        self.btn_refresh_list.setStyleSheet(
            theme.button_style(self, "#1565C0", "#1976D2", height=32, padding_x=12, bold=False)
        )
        self.btn_open_folder = QPushButton("Open Folder")
        self.btn_open_folder.setEnabled(False)
        self.btn_open_folder.setStyleSheet(
            theme.button_style(self, "#2E7D32", "#388E3C", height=32, padding_x=12, bold=False)
        )
        btn_row.addWidget(self.btn_refresh_list)
        btn_row.addWidget(self.btn_open_folder)
        left_panel.addLayout(btn_row)

        left_widget = QWidget()
        left_widget.setLayout(left_panel)
        left_widget.setMinimumWidth(300)
        left_widget.setMaximumWidth(400)

        # Right panel: metadata display
        right_panel = QVBoxLayout()
        right_panel.setSpacing(8)
        right_panel.addWidget(QLabel("<b>Build Information:</b>"))

        self.metadata_display = QTextBrowser()
        self.metadata_display.setReadOnly(True)
        self.metadata_display.setOpenExternalLinks(True)
        self.metadata_display.setStyleSheet(theme.console_style(padding=10))
        self.metadata_display.setPlaceholderText("Select a standalone build to view details...")
        right_panel.addWidget(self.metadata_display)

        right_widget = QWidget()
        right_widget.setLayout(right_panel)

        layout.addWidget(left_widget)
        layout.addWidget(right_widget)
