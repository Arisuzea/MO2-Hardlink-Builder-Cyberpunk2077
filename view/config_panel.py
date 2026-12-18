"""Build the profile, destination, and progress controls for the Builder tab."""
from pathlib import Path

from .. import PLUGIN_VERSION_TEXT
from ..model.config import DEFAULT_MAX_SAVES, MAX_SAVE_LIMIT
from ..qt_compat import (
    QT_NAME, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QCheckBox, QComboBox, QProgressBar, QSpinBox,
    QPlainTextEdit, QDragEnterEvent, QDropEvent,
)
from . import theme


class DropLineEdit(QLineEdit):
    """QLineEdit that accepts folder drag-and-drop with path safety validation."""

    def __init__(self, parent=None, organizer=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.organizer = organizer

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if urls:
                path = Path(urls[0].toLocalFile())
                if path.is_dir():
                    if self.organizer and not self._is_path_safe(path):
                        event.ignore()
                        return
                    self.setText(str(path))
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def _is_path_safe(self, selected_path: Path) -> bool:
        try:
            selected_path = selected_path.resolve()
            game_path = Path(self.organizer.managedGame().gameDirectory().absolutePath()).resolve()
            mo2_path = Path(self.organizer.basePath()).resolve()
            steam_path = (
                game_path.parent.parent
                if "steamapps" in str(game_path).lower()
                else None
            )
            forbidden_paths = [
                game_path, mo2_path,
                Path(self.organizer.modsPath()).resolve(),
                Path(self.organizer.overwritePath()).resolve(),
            ]
            if steam_path:
                forbidden_paths.append(steam_path)
            for forbidden in forbidden_paths:
                if selected_path == forbidden:
                    return False
                try:
                    selected_path.relative_to(forbidden)
                    return False
                except ValueError:
                    pass
                try:
                    forbidden.relative_to(selected_path)
                    return False
                except ValueError:
                    pass
            return True
        except Exception:
            return True


class BuilderTab(QWidget):
    """Display the Builder form, deployment progress, and log."""

    def __init__(self, organizer=None):
        super().__init__()
        self._build_ui(organizer)

    def _build_ui(self, organizer):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Profile Selection
        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel("<b>MO2 Profile:</b>"))
        self.profile_box = QComboBox()
        self.profile_box.setMinimumWidth(200)
        profile_row.addWidget(self.profile_box)
        self.btn_browse_prof = QPushButton("Browse...")
        profile_row.addWidget(self.btn_browse_prof)
        layout.addLayout(profile_row)

        # Game + path info labels
        self.lbl_game = QLabel()
        self.lbl_game.setStyleSheet(f"font-size: 13px; color: {theme.accent(self, 'success')};")
        layout.addWidget(self.lbl_game)

        self.lbl_prof_path = QLabel()
        self.lbl_prof_path.setStyleSheet(f"color: {theme.accent(self, 'muted')}; font-size: 11px;")
        layout.addWidget(self.lbl_prof_path)

        self.lbl_prof_status = QLabel()
        self.lbl_prof_status.setWordWrap(True)
        self.lbl_prof_status.setStyleSheet("font-size: 11px; padding: 5px; border-radius: 4px;")
        self.lbl_prof_status.hide()
        layout.addWidget(self.lbl_prof_status)

        # Destination
        layout.addWidget(QLabel("<b>Standalone Destination Folder:</b>"))
        dest_row = QHBoxLayout()
        self.dest_edit = DropLineEdit(organizer=organizer)
        self.dest_edit.setPlaceholderText("Choose or drop a folder")
        dest_row.addWidget(self.dest_edit)
        self.btn_browse_dest = QPushButton("Browse")
        self.btn_browse_dest.setStyleSheet("height: 30px; padding: 5px;")
        dest_row.addWidget(self.btn_browse_dest)
        layout.addLayout(dest_row)

        self.drive_warning = QLabel()
        self.drive_warning.setWordWrap(True)
        _warn = theme.accent(self, 'warning')
        self.drive_warning.setStyleSheet(
            f"font-size: 11px; color: {_warn}; "
            f"border: 1px solid {_warn}; padding: 5px; border-radius: 4px;"
        )
        self.drive_warning.hide()
        layout.addWidget(self.drive_warning)

        # Options row
        options_row = QHBoxLayout()
        self.cb_hardlinks = QCheckBox("Use Hardlinks for Vanilla Files (Recommended)")
        self.cb_hardlinks.setToolTip("Uncheck to copy base game files.")
        self.cb_hardlinks.setChecked(True)
        options_row.addWidget(self.cb_hardlinks)
        options_row.addStretch()

        self.btn_clean_standalone = QPushButton("Clean Destination Folder")
        self.btn_clean_standalone.setToolTip(
            "Delete all files in the destination."
        )
        self.btn_clean_standalone.setStyleSheet(
            theme.button_style(self, "#D32F2F", "#E53935", padding_x=12, padding_y=4)
        )
        options_row.addWidget(self.btn_clean_standalone)
        layout.addLayout(options_row)

        save_sync_row = QHBoxLayout()
        self.cb_limit_saves = QCheckBox("Limit Saves Synced at Launch")
        self.cb_limit_saves.setChecked(True)
        self.cb_limit_saves.setToolTip("When unchecked, the launcher syncs all profile saves at launch.")
        self.max_saves = QSpinBox()
        self.max_saves.setRange(1, MAX_SAVE_LIMIT)
        self.max_saves.setValue(DEFAULT_MAX_SAVES)
        self.max_saves.setAccessibleName("Maximum saves synced at launch")
        self.cb_limit_saves.toggled.connect(self.max_saves.setEnabled)
        save_sync_row.addWidget(self.cb_limit_saves)
        save_sync_row.addWidget(self.max_saves)
        save_sync_row.addStretch()
        self.btn_save_config = QPushButton("Save Config")
        self.btn_save_config.setEnabled(False)
        self.btn_save_config.setToolTip("Save the selected standalone's launcher settings.")
        save_sync_row.addWidget(self.btn_save_config)
        layout.addLayout(save_sync_row)

        self.lbl_save_config = QLabel()
        self.lbl_save_config.setWordWrap(True)
        self.lbl_save_config.hide()
        layout.addWidget(self.lbl_save_config)

        # Progress bars
        bar_style = theme.progress_style()

        self.lbl_clean = QLabel("Cleanup")
        self.bar_clean = QProgressBar()
        self.bar_clean.setStyleSheet(bar_style)
        layout.addWidget(self.lbl_clean)
        layout.addWidget(self.bar_clean)

        self.lbl_scan = QLabel("Scanning")
        self.bar_scan = QProgressBar()
        self.bar_scan.setStyleSheet(bar_style)
        layout.addWidget(self.lbl_scan)
        layout.addWidget(self.bar_scan)

        self.lbl_link = QLabel("Deployment")
        self.bar_link = QProgressBar()
        self.bar_link.setStyleSheet(bar_style)
        layout.addWidget(self.lbl_link)
        layout.addWidget(self.bar_link)

        self.lbl_verify = QLabel("Verification")
        self.bar_verify = QProgressBar()
        self.bar_verify.setStyleSheet(bar_style)
        layout.addWidget(self.lbl_verify)
        layout.addWidget(self.bar_verify)

        # Log area
        self.log_area = QPlainTextEdit()
        self.log_area.setReadOnly(True)
        self.log_area.setStyleSheet(theme.console_style())
        layout.addWidget(self.log_area)

        # Build / Update buttons
        action_row = QHBoxLayout()
        action_row.setSpacing(10)

        self.btn_build = QPushButton("Build")
        self.btn_build.setToolTip(
            "Clear the destination and build from scratch."
        )
        self.btn_build.setStyleSheet(
            theme.button_style(self, "#388E3C", "#43A047", height=50, padding_x=12, font_px=16, radius=5)
        )

        self.btn_update = QPushButton("Update")
        self.btn_update.setToolTip(
            "Apply changes to an existing build."
        )
        self.btn_update.setStyleSheet(
            theme.button_style(self, "#1565C0", "#1976D2", height=50, padding_x=12, font_px=16, radius=5)
        )

        action_row.addWidget(self.btn_build, 1)
        action_row.addWidget(self.btn_update, 1)
        layout.addLayout(action_row)

        report_row = QHBoxLayout()
        self.btn_show_report = QPushButton("Show Build Report")
        self.btn_show_report.setStyleSheet(
            theme.button_style(self, "#1565C0", "#1976D2", padding_x=14, padding_y=6,
                               font_px=13, bold=False)
        )
        self.btn_show_report.setEnabled(False)  # Enabled after a successful build
        report_row.addWidget(self.btn_show_report)
        report_row.addStretch()

        self.cb_show_report_prompt = QCheckBox("Offer to open the report")
        self.cb_show_report_prompt.setChecked(True)
        self.cb_show_report_prompt.setStyleSheet(
            f"font-size: 12px; color: {theme.accent(self, 'muted')};"
        )
        report_row.addWidget(self.cb_show_report_prompt)
        layout.addLayout(report_row)

        footer_row = QHBoxLayout()
        self.lbl_footer = QLabel(
            f"<small>Framework: {QT_NAME} | MO2 Hardlink Builder {PLUGIN_VERSION_TEXT}</small>"
        )
        self.lbl_footer.setStyleSheet(f"color: {theme.accent(self, 'muted')};")
        footer_row.addStretch()
        footer_row.addWidget(self.lbl_footer)
        layout.addLayout(footer_row)
