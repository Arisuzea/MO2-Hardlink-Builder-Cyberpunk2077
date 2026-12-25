"""Native MO2 main-window integration: toolbar control, menu, status, dialogs."""

import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .qt_compat import (
    QAction,
    QIcon,
    QLabel,
    QMenu,
    QMessageBox,
    QTimer,
    QToolBar,
    QToolButton,
    TOOL_BUTTON_MENU_BUTTON_POPUP,
)
from .controller.external_rules import load_rules
from .controller.game_integration import (
    PLUGIN_ROOT,
    build_engine,
    launch_game,
    read_game_settings,
    state_dir_for,
)
from .controller.ui_dialogs import (
    ExternalRulesDialog,
    HarvestFilterDialog,
    OperationResultDialog,
    PreviewDialog,
    ReviewDialog,
    SettingsDialog,
    TextReportDialog,
    load_ui_settings,
    standard_icon,
)
from .controller.ui_format import (
    build_cleanup_preview,
    build_deploy_preview,
    build_dry_run_preview,
    build_reconcile_preview,
    build_report_payload,
    build_restore_preview,
    build_result_summary,
    build_status_strip,
    build_toolbar_state,
    clean_error_message,
    format_report_payload,
)
from .controller.ui_progress import OperationProgress, OperationWorker
from .controller.ui_progress_trackers import (
    BusyProgressTracker,
    DeployProgressTracker,
    RestoreProgressTracker,
)
from .model.engines.baseline import baseline_stale_reason, load_baseline
from .model.engines.scanner import collect_mod_keys, manifest_keys_for_mod
from .model.state import (  # noqa: E402
    atomic_write_json,
    atomic_write_text,
    other_active_profile,
    other_profile_block_message,
    pid_running,
    read_json,
)
from .theme_icons import ThemeWatcher, theme_icon

_TOOLBAR_ACTIVE = True
_CONTROLLERS: Dict[int, "HardlinkController"] = {}
PRIMARY_BUTTON_NAME = "cyberpunkHardlinkPrimaryButton"
STATUS_LABEL_NAME = "cyberpunkHardlinkStatusLabel"


@dataclass(frozen=True)
class Context:
    profile_name: str
    game_root: Path
    state_dir: Path
    state: str


def set_toolbar_active(active: bool) -> None:
    global _TOOLBAR_ACTIVE
    _TOOLBAR_ACTIVE = bool(active)


def fallback_tools_enabled() -> bool:
    return not _TOOLBAR_ACTIVE


def get_controller(organizer, parent=None) -> "HardlinkController":
    key = id(organizer)
    controller = _CONTROLLERS.get(key)
    if controller is None:
        controller = HardlinkController(organizer, parent)
        _CONTROLLERS[key] = controller
    elif parent is not None and controller.main_window is None:
        controller.main_window = parent
    return controller


def show_fallback_action(organizer, parent, action: str) -> None:
    controller = get_controller(organizer, parent)
    if action == "deploy":
        controller.open_deploy_preview()
    elif action == "restore":
        controller.open_restore_preview()
    elif action == "settings":
        controller.open_settings_dialog()


class HardlinkController:
    """Own MO2 integration widgets and all dialogs for one organizer."""

    def __init__(self, organizer, main_window=None):
        self.organizer = organizer
        self.main_window = main_window
        self._installed = False
        self._toolbar_installed = False
        self._toolbar_button = None
        self._redeploy_button = None
        self._toolbar = None
        self._theme_watcher = None
        self._menu = None
        self._actions: Dict[str, QAction] = {}
        self._status_label = None
        self._review_button = None
        self._restore_action_button = None
        self._last_operation = None
        self._result_popup = None
        self._drift_count = 0
        self._new_count = 0
        self._blocked_count = 0
        self._busy = False
        self._progress = None
        self._active_operation = None
        self._pending_success = None
        self._context_at_start = None
        self._start_time = 0.0
        self._profile_name = ""
        self._game_root = Path(".")
        self._state_dir = Path(".")
        self._state = "Clean"
        self._deployed_count = 0
        self._pending_count = 0
        self._modlist_events = []
        self._pending_worker = None
        self._modlist_timer = QTimer()
        self._modlist_timer.setSingleShot(True)
        self._modlist_timer.setInterval(500)
        self._modlist_timer.timeout.connect(self._on_modlist_timer)
        self._baseline_warning = ""
        self._profile_warning = ""
        self._game_pid = None
        self._game_poll_timer = QTimer()
        self._game_poll_timer.setInterval(1000)
        self._game_poll_timer.timeout.connect(self._on_game_poll)
        self._sweep_worker = None
        self._tool_session_active = False
        self._startup_sweep_done = False
        self._toolbar_state = build_toolbar_state("Clean", "", self._game_root, 0)
        self._status_strip = build_status_strip("Clean", "", self._game_root, 0)

    # ---------- context and state ----------

    def _context(self) -> Context:
        profile = self.organizer.profile()
        profile_name = profile.name()
        game = self.organizer.managedGame()
        game_root = Path(game.gameDirectory().absolutePath())
        state_dir = state_dir_for(self.organizer, profile_name)
        state, _, _ = self._read_state(state_dir)
        return Context(profile_name, game_root, state_dir, state)

    def _current_context(self) -> Optional[Context]:
        try:
            return self._context()
        except Exception as exc:
            QMessageBox.warning(
                self.main_window,
                "MO2 Hardlinker [Cyberpunk 2077]",
                f"Could not read the active profile or game root: {clean_error_message(exc)}",
            )
            return None

    def _deployed_file_count(self, state_dir: Path) -> int:
        try:
            data = read_json(Path(state_dir) / "manifest.json", default=None)
        except (OSError, ValueError):
            return 0
        if not isinstance(data, dict):
            return 0
        entries = data.get("entries")
        generated = data.get("generated")
        return len(entries if isinstance(entries, dict) else {}) + len(
            generated if isinstance(generated, dict) else {}
        )

    def _read_state(self, state_dir: Path) -> tuple:
        status = build_engine(self.organizer).status()
        state = str(status.get("state", "Clean") or "Clean")
        reason = str(status.get("dirtyReason") or "")
        count = self._deployed_file_count(state_dir) if state == "Deployed" else 0
        return state, count, reason

    def _last_report_text(self) -> Optional[str]:
        context = self._current_context()
        if context is None:
            return None
        reports = context.state_dir / "reports"
        text_path = reports / "last-operation.txt"
        if text_path.is_file():
            try:
                return text_path.read_text(encoding="utf-8")
            except OSError:
                pass
        raw_path = reports / "last-operation.json"
        if raw_path.is_file():
            try:
                data = read_json(raw_path, default=None)
                if isinstance(data, dict):
                    return format_report_payload(data)
            except (OSError, ValueError):
                pass
        return None

    def _status_message(self, text: str, timeout: int = 5000) -> None:
        if self.main_window is None:
            return
        try:
            bar = self.main_window.statusBar()
            if bar is not None:
                bar.showMessage(str(text), int(timeout))
        except Exception:
            pass

    # ---------- install ----------

    def install(self, main_window) -> bool:
        if self._installed:
            return self._toolbar_installed
        self.main_window = main_window
        self._installed = True
        self._install_status_bar(main_window)
        try:
            self.refresh()
        except Exception:
            pass
        try:
            installed = self._install_toolbar(main_window)
        except Exception:
            installed = False
        self._toolbar_installed = bool(installed)
        set_toolbar_active(self._toolbar_installed)
        self._watch_theme(main_window)
        self._apply_toolbar_state()
        QTimer.singleShot(600, self._run_startup_sweep)
        return self._toolbar_installed

    def _install_status_bar(self, main_window) -> None:
        try:
            bar = main_window.statusBar()
            if bar is None:
                return
            existing = bar.findChild(QLabel, STATUS_LABEL_NAME)
            if existing is None:
                existing = QLabel(bar)
                existing.setObjectName(STATUS_LABEL_NAME)
                bar.addPermanentWidget(existing)
            self._status_label = existing
            review = bar.findChild(QToolButton, "cyberpunkHardlinkReviewButton")
            if review is None:
                review = QToolButton(bar)
                review.setObjectName("cyberpunkHardlinkReviewButton")
                review.setAutoRaise(True)
                review.setText("Review")
                review.clicked.connect(self._on_status_review_clicked)
                bar.addPermanentWidget(review)
            self._review_button = review
            restore = bar.findChild(QToolButton, "cyberpunkHardlinkRestoreActionButton")
            if restore is None:
                restore = QToolButton(bar)
                restore.setObjectName("cyberpunkHardlinkRestoreActionButton")
                restore.setAutoRaise(True)
                restore.clicked.connect(self._on_status_restore_action_clicked)
                bar.addPermanentWidget(restore)
            self._restore_action_button = restore
        except Exception:
            self._status_label = None
            self._review_button = None
            self._restore_action_button = None

    def _on_status_review_clicked(self) -> None:
        self.open_review()

    def _on_status_restore_action_clicked(self) -> None:
        self.open_restore_preview()

    def _find_toolbar(self, main_window):
        toolbar = main_window.findChild(QToolBar, "toolBar")
        if toolbar is not None:
            return toolbar
        bars = main_window.findChildren(QToolBar)
        return bars[0] if bars else None

    def _install_toolbar(self, main_window) -> bool:
        toolbar = self._find_toolbar(main_window)
        if toolbar is None:
            return False

        existing = toolbar.findChild(QToolButton, PRIMARY_BUTTON_NAME)
        if existing is not None:
            existing.deleteLater()

        button = QToolButton(toolbar)
        button.setObjectName(PRIMARY_BUTTON_NAME)
        button.setAutoRaise(True)
        button.setPopupMode(TOOL_BUTTON_MENU_BUTTON_POPUP)

        menu = QMenu(button)
        menu.setObjectName("cyberpunkHardlinkMenu")
        specs = (
            ("redeploy", "Redeploy Changed Files", self._on_redeploy_clicked),
            ("refresh_baseline", "Refresh Clean Baseline...", self.open_refresh_baseline),
            ("cleanup_baseline", "Clean-up Baseline...", self.open_cleanup_baseline),
            ("dry_run", "Dry Run Preview", self.open_dry_run_preview),
            ("open_state", "Open State Folder", self.open_state_folder),
            ("open_game", "Open Game Root", self.open_game_root),
            ("filter", "Harvest Filter...", self.open_filter_dialog),
            ("rules", "External Rules...", self.open_external_rules),
            ("settings", "Settings...", self.open_settings_dialog),
            ("report", "Last Operation Report...", self.open_last_report),
            ("launch", "Launch Directly", self.launch_direct),
        )
        for key, label, callback in specs:
            action = QAction(label, menu)
            action.setObjectName(f"cyberpunkHardlinkMenu_{key}")
            action.triggered.connect(lambda checked=False, h=callback: h())
            menu.addAction(action)
            self._actions[key] = action

        button.setMenu(menu)
        button.clicked.connect(self._on_primary_clicked)

        redeploy = QToolButton(toolbar)
        redeploy.setObjectName("cyberpunkHardlinkRedeployButton")
        redeploy.setAutoRaise(True)
        redeploy.setText("Redeploy")
        redeploy.setIcon(theme_icon("redeploy", redeploy))
        redeploy.setToolTip("Apply only the changed files to the current deployment")
        redeploy.clicked.connect(self._on_redeploy_clicked)

        anchor = None
        for action in toolbar.actions():
            if action.objectName() == "actionSettings":
                anchor = action
                break
        if anchor is None:
            for action in toolbar.actions():
                if action.objectName() == "actionTool":
                    anchor = action
                    break
        if anchor is not None:
            toolbar.insertWidget(anchor, button)
            toolbar.insertWidget(anchor, redeploy)
        else:
            toolbar.addWidget(button)
            toolbar.addWidget(redeploy)

        self._toolbar = toolbar
        self._toolbar_button = button
        self._redeploy_button = redeploy
        self._menu = menu
        self._sync_toolbar_buttons()
        try:
            toolbar.toolButtonStyleChanged.connect(self._sync_toolbar_buttons)
            toolbar.iconSizeChanged.connect(self._sync_toolbar_buttons)
        except Exception:
            pass
        return True

    def _sync_toolbar_buttons(self, *_args) -> None:
        toolbar = self._toolbar
        if toolbar is None:
            return
        try:
            style = toolbar.toolButtonStyle()
        except Exception:
            return
        try:
            size = toolbar.iconSize()
        except Exception:
            size = None
        for button in (self._toolbar_button, self._redeploy_button):
            if button is None:
                continue
            try:
                button.setToolButtonStyle(style)
                if size is not None:
                    button.setIconSize(size)
            except Exception:
                pass

    def _watch_theme(self, main_window) -> None:
        try:
            if self._theme_watcher is None:
                self._theme_watcher = ThemeWatcher(self._reapply_theme_icons, main_window)
            for widget in (
                main_window, self._toolbar, self._toolbar_button, self._redeploy_button
            ):
                if widget is not None:
                    widget.installEventFilter(self._theme_watcher)
        except Exception:
            pass

    def _reapply_theme_icons(self) -> None:
        self._sync_toolbar_buttons()
        self._apply_toolbar_state()

    # ---------- toolbar state ----------

    def refresh(self) -> None:
        try:
            profile = self.organizer.profile()
            profile_name = str(profile.name())
            game = self.organizer.managedGame()
            game_root = Path(game.gameDirectory().absolutePath())
            state_dir = state_dir_for(self.organizer, profile_name)
            state, count, dirty_reason = self._read_state(state_dir)
        except Exception:
            self._baseline_warning = ""
            self._profile_warning = ""
            self._toolbar_state = build_toolbar_state("Error", self._profile_name, self._game_root, 0)
            self._apply_toolbar_state()
            return

        if profile_name != self._profile_name:
            self._pending_count = 0
        self._profile_name = profile_name
        self._game_root = game_root
        self._state_dir = state_dir
        self._state = state
        self._deployed_count = count
        self._baseline_warning = self._compute_baseline_warning(state_dir, game_root, state)
        self._profile_warning = self._compute_profile_warning(state_dir, profile)
        counts = {"drift": 0, "new": 0, "blocked": 0}
        if state in ("Deployed", "Dirty"):
            try:
                counts = build_engine(self.organizer).indicator_counts()
            except Exception:
                counts = {"drift": 0, "new": 0, "blocked": 0}
        self._drift_count = int(counts.get("drift", 0) or 0)
        self._new_count = int(counts.get("new", 0) or 0)
        self._blocked_count = int(counts.get("blocked", 0) or 0)
        self._toolbar_state = build_toolbar_state(
            state, profile_name, game_root, count, self._pending_count,
            self._drift_count, self._new_count, self._blocked_count,
            self._baseline_warning, dirty_reason,
            profile_warning=self._profile_warning,
        )
        self._status_strip = build_status_strip(
            state, profile_name, game_root, count, self._pending_count,
            self._drift_count, self._new_count, self._blocked_count,
            self._baseline_warning, last_operation=self._last_operation,
            dirty_reason=dirty_reason, profile_warning=self._profile_warning,
        )
        self._apply_toolbar_state()

    def _compute_baseline_warning(self, state_dir: Path, game_root: Path, state: str) -> str:
        baseline = load_baseline(state_dir)
        manifest = Path(state_dir) / "manifest.json"
        if baseline is None:
            if state in ("Deployed", "Dirty") or manifest.is_file():
                return "Baseline missing - Restore, then Refresh Baseline"
            return ""
        if baseline_stale_reason(baseline, game_root):
            return "Baseline stale - Refresh Baseline"
        return ""

    @staticmethod
    def _compute_profile_warning(state_dir: Path, profile: Any) -> str:
        try:
            profiles_root = Path(profile.absolutePath()).parent
        except Exception:
            profiles_root = None
        other = other_active_profile(state_dir, profiles_root)
        return other_profile_block_message(other) if other else ""

    def _refuse_other_profile_ui(self) -> bool:
        if not self._profile_warning:
            return False
        QMessageBox.warning(
            self.main_window, "Profile Still Deployed", self._profile_warning
        )
        return True

    def _apply_toolbar_state(self) -> None:
        model = self._toolbar_state
        if self._toolbar_button is not None:
            self._toolbar_button.setText(model.primary_label)
            icon = QIcon()
            if model.warning:
                icon = standard_icon(self._toolbar_button, "SP_MessageBoxWarning")
            elif model.state == "Clean":
                icon = theme_icon("deploy", self._toolbar_button)
            elif model.state in ("Deployed", "Dirty", "Interrupted"):
                icon = theme_icon("restore", self._toolbar_button)
            if icon.isNull() and model.state in ("Deployed", "Dirty", "Interrupted"):
                icon = standard_icon(self._toolbar_button, "SP_MessageBoxWarning")
            self._toolbar_button.setIcon(icon)
            self._toolbar_button.setToolTip(model.primary_tooltip)
            enabled = (not self._busy) and model.primary_action != "none"
            self._toolbar_button.setEnabled(enabled)
            if self._menu is not None:
                self._menu.setEnabled(not self._busy)

        if self._redeploy_button is not None:
            self._redeploy_button.setIcon(theme_icon("redeploy", self._redeploy_button))
            self._redeploy_button.setEnabled((not self._busy) and model.redeploy_enabled)

        for key, action in self._actions.items():
            enabled = not self._busy
            if key == "launch":
                enabled = enabled and model.launch_enabled
            if key in ("refresh_baseline", "cleanup_baseline"):
                enabled = enabled and model.state == "Clean"
            action.setEnabled(enabled)

        if self._status_label is not None:
            if self._busy:
                self._status_label.setText("Cyberpunk 2077: Working")
            else:
                self._status_label.setText(self._status_strip.pill_text)
                self._status_label.setToolTip(self._status_strip.pill_tooltip)
        if self._review_button is not None:
            self._review_button.setText(self._status_strip.review_label)
            self._review_button.setVisible(bool(self._status_strip.review_visible))
            self._review_button.setEnabled(not self._busy and bool(self._status_strip.review_visible))
            self._review_button.setToolTip(
                f"{self._status_strip.review_count} actionable drift, new, or blocked file(s)."
            )
        if self._restore_action_button is not None:
            label = self._status_strip.restore_action_label
            self._restore_action_button.setText(label or "")
            self._restore_action_button.setVisible(bool(label))
            self._restore_action_button.setEnabled(not self._busy and bool(label))
            if label:
                self._restore_action_button.setToolTip(
                    "Review before any file is removed. Nothing changes until you confirm."
                )

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy:
            self._apply_toolbar_state()
            if self._status_label is not None:
                self._status_label.setText("Cyberpunk 2077: Working")
        else:
            self.refresh()

    def notify_tool_session(self, running: bool) -> None:
        self._tool_session_active = bool(running)
        try:
            engine = build_engine(self.organizer)
            if running:
                engine.begin_run_session("mo2")
            else:
                engine.mark_run_session_exited()
        except Exception:
            pass
        if not running:
            self._schedule_exit_sweep()

    def _run_startup_sweep(self) -> None:
        if self._startup_sweep_done or self._sweep_worker is not None:
            return
        if self._busy:
            QTimer.singleShot(1000, self._run_startup_sweep)
            return
        context = self._current_context()
        if context is None or context.state not in ("Deployed", "Dirty"):
            self._startup_sweep_done = True
            return
        if self._game_pid and pid_running(self._game_pid):
            QTimer.singleShot(2000, self._run_startup_sweep)
            return
        try:
            engine = build_engine(self.organizer)
        except Exception:
            self._startup_sweep_done = True
            return
        self._startup_sweep_done = True
        self._busy = True
        self._apply_toolbar_state()
        worker = OperationWorker(lambda: engine.recover_startup_sweep())
        self._sweep_worker = worker
        worker.done.connect(self._on_startup_sweep_done)
        worker.start()

    def _on_startup_sweep_done(self, success: bool, message: str, result) -> None:
        self._sweep_worker = None
        self._busy = False
        if isinstance(result, dict) and result.get("skipped") == "process-running":
            self._startup_sweep_done = False
            QTimer.singleShot(2000, self._run_startup_sweep)
        else:
            self._handle_sweep_result(success, message, result)

    def _on_game_poll(self) -> None:
        if not self._game_pid:
            self._game_poll_timer.stop()
            return
        try:
            if pid_running(self._game_pid):
                return
        except Exception:
            pass
        self._game_pid = None
        self._game_poll_timer.stop()
        try:
            build_engine(self.organizer).mark_run_session_exited()
        except Exception:
            pass
        self._schedule_exit_sweep()

    def _schedule_exit_sweep(self) -> None:
        if self.main_window is None:
            return
        QTimer.singleShot(300, self._run_exit_sweep_if_deployed)

    def _run_exit_sweep_if_deployed(self) -> None:
        if self._sweep_worker is not None:
            return
        if self._busy:
            QTimer.singleShot(1000, self._run_exit_sweep_if_deployed)
            return
        if self._game_pid and pid_running(self._game_pid):
            return
        if self._tool_session_active:
            return
        context = self._current_context()
        if context is None or context.state not in ("Deployed", "Dirty"):
            return
        try:
            engine = build_engine(self.organizer)
        except Exception:
            return
        self._busy = True
        self._apply_toolbar_state()
        worker = OperationWorker(lambda: engine.sweep_runtime_files())
        self._sweep_worker = worker
        worker.done.connect(self._on_exit_sweep_done)
        worker.start()

    def _on_exit_sweep_done(self, success: bool, message: str, result) -> None:
        self._sweep_worker = None
        self._busy = False
        self._handle_sweep_result(success, message, result)

    def _handle_sweep_result(self, success: bool, message: str, result) -> None:
        if success and isinstance(result, dict):
            skipped = result.get("skipped")
            if skipped == "baseline-stale":
                self._baseline_warning = "Baseline stale - Refresh Baseline"
            elif skipped == "baseline-missing":
                self._baseline_warning = "Baseline missing - Restore, then Refresh Baseline"
        elif not success:
            if "already running" in str(message).lower():
                QTimer.singleShot(1500, self._run_exit_sweep_if_deployed)
            else:
                self._status_message(f"Runtime sweep failed: {clean_error_message(message)}", 10000)
        self.refresh()
        if success and isinstance(result, dict):
            if result.get("failures"):
                self._status_message(
                    f"Runtime sweep failed for {len(result['failures'])} file(s). State is {result.get('state', self._state)}.",
                    10000,
                )
            elif result.get("conflicts"):
                self._status_message(
                    f"Captured {result['captured']} runtime file(s). {len(result['conflicts'])} conflict(s) in reports.",
                    10000,
                )
            elif result.get("pendingModCollisions"):
                self._status_message(
                    f"{len(result['pendingModCollisions'])} runtime file(s) collide with enabled mods and were not moved.",
                    10000,
                )
            elif result.get("captured") or result.get("overwriteSynced"):
                self._status_message(
                    f"Captured {result.get('captured', 0)} runtime file(s) to Overwrite.",
                    8000,
                )

    def open_refresh_baseline(self) -> None:
        if self._busy:
            return
        if self._refuse_other_profile_ui():
            return
        context = self._current_context()
        if context is None:
            return
        if context.state != "Clean" or (Path(context.state_dir) / "manifest.json").is_file():
            self._baseline_warning = "Restore before Refresh Baseline"
            self._apply_toolbar_state()
            QMessageBox.warning(
                self.main_window,
                "Refresh Clean Baseline",
                "Restore the deployment first. The clean baseline can only be captured while the game folder is clean.",
            )
            return
        question = (
            "Capture the current game folder as the clean baseline?\n\n"
            "Before refreshing, confirm no leftover mod or framework files remain "
            "in the game folder."
        )
        try:
            buttons = QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            yes = QMessageBox.StandardButton.Yes
        except AttributeError:
            buttons = QMessageBox.Yes | QMessageBox.No
            yes = QMessageBox.Yes
        if QMessageBox.question(
            self.main_window, "Refresh Clean Baseline", question, buttons
        ) != yes:
            return
        def fn():
            return build_engine(self.organizer).refresh_baseline()
        self._run_progress(
            "Refreshing Clean Baseline",
            fn,
            BusyProgressTracker("Scanning game folder"),
            on_success=self._on_baseline_refreshed,
            operation="baseline",
            context=context,
        )

    def open_cleanup_baseline(self) -> None:
        if self._busy:
            return
        if self._refuse_other_profile_ui():
            return
        context = self._current_context()
        if context is None:
            return
        if context.state != "Clean":
            QMessageBox.warning(
                self.main_window,
                "Clean-up Baseline",
                "Clean-up Baseline is available only in Clean state. Restore first.",
            )
            return
        engine = build_engine(self.organizer)

        def scan():
            return engine.unclean_check()

        def show(check):
            model = build_cleanup_preview(
                check, context.profile_name, context.game_root, context.state
            )
            dialog = ReviewDialog(
                model, self.main_window, profile_key=context.profile_name, mode="cleanup"
            )
            dialog.exec()
            if dialog.choice != "confirm" or not model.can_confirm:
                return
            actions = dialog.review_state.apply_resolutions() if dialog.review_state else {}
            if not actions:
                return

            def run():
                return build_engine(self.organizer).cleanup(actions)

            self._run_progress(
                "Cleaning Baseline",
                run,
                BusyProgressTracker("Cleaning baseline files"),
                operation="cleanup",
                context=context,
            )

        self._run_progress(
            "Preparing Clean-up Baseline",
            scan,
            BusyProgressTracker("Scanning game folder"),
            on_success=show,
            context=context,
        )

    def _on_baseline_refreshed(self, result) -> None:
        self._baseline_warning = ""
        count = result.get("files", 0) if isinstance(result, dict) else 0
        self._status_message(f"Clean baseline refreshed ({int(count):,} files).", 8000)
        self._apply_toolbar_state()

    # ---------- primary and menu actions ----------

    def _on_primary_clicked(self) -> None:
        if self._busy:
            return
        action = self._toolbar_state.primary_action
        if action == "deploy":
            self.open_deploy_preview()
        elif action == "restore":
            self.open_restore_preview()
        elif action == "inspect":
            self.open_last_report()

    def _on_redeploy_clicked(self) -> None:
        if self._busy:
            return
        if self._toolbar_state.state not in ("Deployed", "Dirty"):
            return
        self._start_reconcile_review()

    def schedule_refresh(self) -> None:
        if self.main_window is None:
            return
        QTimer.singleShot(0, self._refresh_if_idle)

    def on_modlist_event(self, kind: str, name: str) -> None:
        self._modlist_events.append((str(kind), str(name)))
        self._modlist_timer.start()

    def _on_modlist_timer(self) -> None:
        if not self._modlist_events:
            return
        if self._busy or self._pending_worker is not None:
            self._modlist_timer.start()
            return
        events = self._modlist_events
        self._modlist_events = []
        try:
            engine = build_engine(self.organizer)
        except Exception:
            return

        def fn():
            hf = engine._harvest_filter()
            keys = set()
            for kind, name in events:
                if kind == "removed":
                    keys.update(manifest_keys_for_mod(engine.read_manifest(), name))
                else:
                    keys.update(collect_mod_keys(engine.mods_dir, name, hf))
            return engine.pending_diff(None if not keys else keys)

        worker = OperationWorker(fn)
        self._pending_worker = worker
        worker.done.connect(self._on_pending_done)
        worker.start()

    def _on_pending_done(self, success: bool, message: str, result) -> None:
        self._pending_worker = None
        if success and isinstance(result, list):
            self._pending_count = len(result)
            self._toolbar_state = build_toolbar_state(
                self._state, self._profile_name, self._game_root,
                self._deployed_count, self._pending_count,
                self._drift_count, self._new_count, self._blocked_count,
                self._baseline_warning,
                profile_warning=self._profile_warning,
            )
            self._status_strip = build_status_strip(
                self._state, self._profile_name, self._game_root,
                self._deployed_count, self._pending_count,
                self._drift_count, self._new_count, self._blocked_count,
                self._baseline_warning, last_operation=self._last_operation,
                profile_warning=self._profile_warning,
            )
            self._apply_toolbar_state()

    def _refresh_if_idle(self) -> None:
        if not self._busy:
            self.refresh()

    # ---------- preview and operation flow ----------

    def _scan_profile_preview(self, mode: str) -> None:
        if self._busy:
            return
        if self._refuse_other_profile_ui():
            return
        context = self._current_context()
        if context is None:
            return

        def fn():
            return build_engine(self.organizer).dry_run()

        def done(plan):
            if mode == "dry_run":
                model = build_dry_run_preview(
                    plan, context.profile_name, context.game_root, context.state
                )
                dialog = PreviewDialog(model, self.main_window)
            else:
                model = build_deploy_preview(
                    plan, context.profile_name, context.game_root, context.state
                )
                dialog = ReviewDialog(
                    model, self.main_window, profile_key=context.profile_name, mode="deploy"
                )
            dialog.exec()
            if dialog.choice == "cleanup":
                self.open_cleanup_baseline()
                return
            if dialog.choice == "confirm" and model.can_confirm:
                self._start_deploy(plan)

        self._run_progress(
            "Scanning Profile",
            fn,
            BusyProgressTracker("Scanning mods"),
            on_success=done,
        )

    def open_deploy_preview(self) -> None:
        self._scan_profile_preview("deploy")

    def open_dry_run_preview(self) -> None:
        self._scan_profile_preview("dry_run")

    @staticmethod
    def _load_restore_data(state_dir: Path):
        for name in ("manifest.json", "journal.txt"):
            path = Path(state_dir) / name
            if path.is_file():
                try:
                    data = read_json(path, default=None)
                except (OSError, ValueError):
                    continue
                if isinstance(data, dict):
                    return data
        return None

    def open_restore_preview(self) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return

        def fn():
            data = self._load_restore_data(context.state_dir)
            if not data:
                return None
            return data, build_engine(self.organizer).restore_preview()

        def done(payload):
            if not payload:
                QMessageBox.information(
                    self.main_window,
                    "Restore Preview",
                    "Nothing is deployed for this profile.",
                )
                return
            data, plan = payload
            model = build_restore_preview(
                plan,
                context.profile_name,
                context.game_root,
                context.state,
                manifest=data,
            )
            dialog = ReviewDialog(
                model, self.main_window, profile_key=context.profile_name, mode="restore"
            )
            dialog.exec()
            if dialog.choice == "confirm" and model.can_confirm:
                resolutions = dialog.review_state.apply_resolutions() if dialog.review_state else {}
                self._start_restore(data, resolutions)

        self._run_progress(
            "Preparing Restore Preview",
            fn,
            BusyProgressTracker("Reading deployment manifest"),
            on_success=done,
        )

    def _start_deploy(self, plan) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        tracker = DeployProgressTracker(plan, context.game_root, context.state_dir)

        def fn():
            return build_engine(self.organizer).deploy()

        self._run_progress(
            "Deploy in Progress",
            fn,
            tracker,
            on_success=None,
            operation="deploy",
            context=context,
        )

    def _start_restore(self, data, resolutions=None):
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        tracker = RestoreProgressTracker(data, context.game_root, context.state_dir)
        chosen = dict(resolutions or {})

        def fn():
            return build_engine(self.organizer).restore(resolutions=chosen)

        self._run_progress(
            "Restore in Progress",
            fn,
            tracker,
            on_success=None,
            operation="restore",
            context=context,
        )

    def open_review(self) -> None:
        if self._busy:
            return
        if self._refuse_other_profile_ui():
            return
        context = self._current_context()
        if context is None:
            return

        def fn():
            return build_engine(self.organizer).reconcile_preview()

        def done(plan):
            rules = load_rules(Path(context.state_dir) / "external_rules.json")
            model = build_reconcile_preview(
                plan, context.profile_name, context.game_root, context.state, rules
            )
            if not model.review or not model.review.rows:
                self._status_message("No actionable drift or new files to review.", 5000)
                return
            dialog = ReviewDialog(model, self.main_window, profile_key=context.profile_name)
            dialog.exec()
            if dialog.choice != "confirm":
                return
            resolutions = dialog.review_state.apply_resolutions() if dialog.review_state else {}
            self._start_reconcile(resolutions)

        self._run_progress(
            "Preparing Redeploy Review",
            fn,
            BusyProgressTracker("Scanning deployment changes"),
            on_success=done,
        )

    def _start_reconcile_review(self) -> None:
        self.open_review()

    def _start_reconcile(self, resolutions=None) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        tracker = BusyProgressTracker("Reconciling changed files")
        choices = dict(resolutions or {})

        def fn():
            return build_engine(self.organizer).reconcile(resolutions=choices)

        self._run_progress(
            "Redeploy in Progress",
            fn,
            tracker,
            on_success=None,
            operation="reconcile",
            context=context,
        )

    def _run_progress(
        self,
        title: str,
        fn: Callable[[], Any],
        tracker,
        on_success: Optional[Callable[[Any], None]] = None,
        operation: Optional[str] = None,
        context: Optional[Context] = None,
    ) -> None:
        if self._busy:
            return
        self._close_result_popup()
        if context is None:
            context = self._current_context()
            if context is None:
                return
        self._set_busy(True)
        self._active_operation = operation
        self._pending_success = on_success
        self._context_at_start = context
        self._start_time = time.monotonic()
        try:
            progress = OperationProgress(self.main_window, title, tracker)
            progress.finished.connect(self._on_progress_finished)
            self._progress = progress
            progress.start(fn)
        except Exception as exc:
            self._progress = None
            self._active_operation = None
            self._pending_success = None
            self._context_at_start = None
            self._busy = False
            self.refresh()
            QMessageBox.critical(
                self.main_window,
                "MO2 Hardlinker [Cyberpunk 2077]",
                clean_error_message(exc),
            )

    def _persist_report(
        self,
        operation: str,
        success: bool,
        elapsed: float,
        context: Context,
        state_after: str,
        result: Any,
        error_message: Optional[str],
    ) -> None:
        try:
            reports = Path(context.state_dir) / "reports"
            reports.mkdir(parents=True, exist_ok=True)
            payload = build_report_payload(
                operation=operation,
                success=success,
                elapsed_seconds=elapsed,
                profile_name=context.profile_name,
                game_root=context.game_root,
                state_before=context.state,
                state_after=state_after,
                result=result,
                error_message=error_message,
                timestamp=datetime.now().astimezone().isoformat(timespec="seconds"),
            )
            atomic_write_json(reports / "last-operation.json", payload)
            atomic_write_text(reports / "last-operation.txt", format_report_payload(payload))
        except OSError:
            pass

    def _on_progress_finished(self, success: bool, message: str, result: Any) -> None:
        elapsed = time.monotonic() - self._start_time
        operation = self._active_operation
        callback = self._pending_success
        context = self._context_at_start
        self._progress = None
        self._active_operation = None
        self._pending_success = None
        self._context_at_start = None
        self._busy = False

        if operation in ("deploy", "restore", "reconcile", "cleanup") and context is not None:
            if success:
                if operation == "reconcile" and isinstance(result, dict):
                    self._pending_count = len(result.get("conflicts") or [])
                else:
                    self._pending_count = 0
                if operation == "deploy":
                    self._last_operation = "deploy_clean" if context.state == "Clean" else "deploy"
                elif operation == "reconcile":
                    self._last_operation = "reconcile"
                elif operation == "restore":
                    self._last_operation = "restore"
                elif operation == "cleanup":
                    self._last_operation = "cleanup"
            state_after = ""
            try:
                state_after, _, _ = self._read_state(context.state_dir)
            except Exception:
                state_after = ""
            self._persist_report(
                operation,
                bool(success),
                elapsed,
                context,
                state_after,
                result if success else None,
                None if success else message,
            )
            self.refresh()
            if success:
                model = build_result_summary(
                    operation,
                    result,
                    elapsed,
                    context.profile_name,
                    context.game_root,
                    context.state,
                    state_after,
                )
                actionable = self._drift_count + self._new_count + self._blocked_count
                if actionable > 0:
                    self.open_review()
                else:
                    self._show_result_popup(model)
            else:
                title = {"reconcile": "Redeploy", "cleanup": "Clean-up Baseline"}.get(
                    operation, operation.title()
                )
                QMessageBox.critical(
                    self.main_window,
                    f"{title} Failed",
                    f"{clean_error_message(message)}\n\n"
                    "The operation report was saved in the state folder.",
                )
            return

        self.refresh()
        if not success:
            QMessageBox.critical(
                self.main_window,
                "MO2 Hardlinker [Cyberpunk 2077]",
                clean_error_message(message),
            )
            return
        if callback is not None:
            callback(result)

    # ---------- menu utilities ----------

    def open_state_folder(self) -> None:
        context = self._current_context()
        if context is None:
            return
        try:
            context.state_dir.mkdir(parents=True, exist_ok=True)
            self._open_folder(context.state_dir)
        except OSError as exc:
            QMessageBox.warning(self.main_window, "Open State Folder", clean_error_message(exc))

    def open_game_root(self) -> None:
        context = self._current_context()
        if context is None:
            return
        try:
            self._open_folder(context.game_root)
        except OSError as exc:
            QMessageBox.warning(self.main_window, "Open Game Root", clean_error_message(exc))

    @staticmethod
    def _open_folder(path: Path) -> None:
        if os.name == "nt":
            os.startfile(str(path))
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def open_filter_dialog(self) -> None:
        if self._busy:
            return
        dialog = HarvestFilterDialog(PLUGIN_ROOT / "harvest_filters.txt", self.main_window)
        dialog.exec()

    def open_settings_dialog(self) -> None:
        if self._busy:
            return
        dialog = SettingsDialog(self.main_window)
        dialog.exec()

    def _show_result_popup(self, model) -> None:
        settings = load_ui_settings()
        if not settings["popupEnabled"]:
            parts = ", ".join(f"{key}: {value}" for key, value in model.rows[:5])
            text = ". ".join([f"{model.title}: {parts}", *model.warnings])
            self._status_message(text, 9000)
            return
        self._close_result_popup()
        dialog = OperationResultDialog(
            model, self.main_window, auto_close_seconds=settings["autoCloseSeconds"]
        )
        self._result_popup = dialog
        dialog.finished.connect(lambda _result=0, d=dialog: self._forget_result_popup(d))
        dialog.show()

    def _close_result_popup(self) -> None:
        dialog = self._result_popup
        self._result_popup = None
        if dialog is None:
            return
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _forget_result_popup(self, dialog) -> None:
        if self._result_popup is dialog:
            self._result_popup = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def open_external_rules(self) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        dialog = ExternalRulesDialog(Path(context.state_dir) / "external_rules.json", self.main_window)
        dialog.exec()

    def open_last_report(self) -> None:
        text = self._last_report_text()
        if not text:
            QMessageBox.information(
                self.main_window,
                "Operation Report",
                "No operation report is available yet.",
            )
            return
        dialog = TextReportDialog(
            "Operation Report",
            "The most recent operation report.",
            text,
            self.main_window,
        )
        dialog.exec()

    def launch_direct(self) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        try:
            state = str(build_engine(self.organizer).status().get("state", "Clean"))
        except Exception as exc:
            QMessageBox.critical(self.main_window, "Launch Failed", clean_error_message(exc))
            return
        if state != "Deployed":
            QMessageBox.warning(
                self.main_window,
                "Launch Directly",
                "Deploy the profile first, then use Launch Directly.",
            )
            return
        try:
            settings = read_game_settings(self.organizer)
            pid = launch_game(self.organizer, settings)
            try:
                build_engine(self.organizer).begin_run_session("direct", pid=pid)
            except Exception:
                pass
            self._game_pid = pid
            self._game_poll_timer.start()
            self._status_message("Launched Cyberpunk 2077 directly.")
        except Exception as exc:
            QMessageBox.critical(self.main_window, "Launch Failed", clean_error_message(exc))
