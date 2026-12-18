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
    TOOL_BUTTON_TEXT_BESIDE_ICON,
)
from .controller.game_integration import (
    PLUGIN_NAME,
    PLUGIN_ROOT,
    build_engine,
    launch_game,
    read_game_settings,
    state_dir_for,
)
from .controller.ui_dialogs import (
    HarvestFilterDialog,
    PreviewDialog,
    ResultDialog,
    TextReportDialog,
    standard_icon,
)
from .controller.ui_format import (
    build_deploy_preview,
    build_dry_run_preview,
    build_report_payload,
    build_restore_preview,
    build_result_summary,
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
from .model.engines.auto_deploy import AutoDeployCoordinator
from .model.engines.scanner import collect_mod_keys, manifest_keys_for_mod
from .model.state import atomic_write_json, atomic_write_text, pid_running, read_json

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
        controller.open_filter_dialog()


class HardlinkController:
    """Own MO2 integration widgets and all dialogs for one organizer."""

    def __init__(self, organizer, main_window=None):
        self.organizer = organizer
        self.main_window = main_window
        self._installed = False
        self._toolbar_installed = False
        self._toolbar_button = None
        self._redeploy_button = None
        self._menu = None
        self._actions: Dict[str, QAction] = {}
        self._status_label = None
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
        self._auto = None
        self._auto_enabled = False
        self._auto_seen_version = 0
        self._auto_ui_timer = QTimer()
        self._auto_ui_timer.setInterval(500)
        self._auto_ui_timer.timeout.connect(self._on_auto_tick)
        self._baseline_warning = ""
        self._game_pid = None
        self._game_poll_timer = QTimer()
        self._game_poll_timer.setInterval(1000)
        self._game_poll_timer.timeout.connect(self._on_game_poll)
        self._sweep_worker = None
        self._tool_session_active = False
        self._toolbar_state = build_toolbar_state("Clean", "", self._game_root, 0)

    # ---------- context and state ----------

    @staticmethod
    def _icons_dir() -> Path:
        return PLUGIN_ROOT / "icons"

    def _context(self) -> Context:
        profile = self.organizer.profile()
        profile_name = profile.name()
        game = self.organizer.managedGame()
        game_root = Path(game.gameDirectory().absolutePath())
        state_dir = state_dir_for(self.organizer, profile_name)
        state, _ = self._read_state(state_dir)
        return Context(profile_name, game_root, state_dir, state)

    def _current_context(self) -> Optional[Context]:
        try:
            return self._context()
        except Exception as exc:
            QMessageBox.warning(
                self.main_window,
                "Hardlink Deploy",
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
        count = self._deployed_file_count(state_dir) if state == "Deployed" else 0
        return state, count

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
        self._read_auto_setting()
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
        self._apply_toolbar_state()
        self._auto_ui_timer.start()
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
        except Exception:
            self._status_label = None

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
        button.setToolButtonStyle(TOOL_BUTTON_TEXT_BESIDE_ICON)
        button.setPopupMode(TOOL_BUTTON_MENU_BUTTON_POPUP)
        button.setIconSize(toolbar.iconSize())

        menu = QMenu(button)
        menu.setObjectName("cyberpunkHardlinkMenu")
        specs = (
            ("redeploy", "Redeploy Changed Files", self._on_redeploy_clicked),
            ("refresh_baseline", "Refresh Clean Baseline...", self.open_refresh_baseline),
            ("dry_run", "Dry Run Preview", self.open_dry_run_preview),
            ("open_state", "Open State Folder", self.open_state_folder),
            ("open_game", "Open Game Root", self.open_game_root),
            ("filter", "Harvest Filter...", self.open_filter_dialog),
            ("report", "Last Operation Report...", self.open_last_report),
            ("launch", "Launch Directly", self.launch_direct),
        )
        for key, label, callback in specs:
            action = QAction(label, menu)
            action.setObjectName(f"cyberpunkHardlinkMenu_{key}")
            action.triggered.connect(lambda checked=False, h=callback: h())
            menu.addAction(action)
            self._actions[key] = action

        auto_action = QAction("Auto-Deploy File Changes", menu)
        auto_action.setObjectName("cyberpunkHardlinkMenu_auto_deploy")
        auto_action.setCheckable(True)
        auto_action.setChecked(self._auto_enabled)
        auto_action.triggered.connect(self._on_auto_toggle)
        menu.addAction(auto_action)
        self._actions["auto_deploy"] = auto_action

        button.setMenu(menu)
        button.clicked.connect(self._on_primary_clicked)

        redeploy = QToolButton(toolbar)
        redeploy.setObjectName("cyberpunkHardlinkRedeployButton")
        redeploy.setAutoRaise(True)
        redeploy.setToolButtonStyle(TOOL_BUTTON_TEXT_BESIDE_ICON)
        redeploy.setIconSize(toolbar.iconSize())
        redeploy.setText("Redeploy")
        redeploy.setIcon(QIcon(str(self._icons_dir() / "deploy.png")))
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

        self._toolbar_button = button
        self._redeploy_button = redeploy
        self._menu = menu
        return True

    # ---------- toolbar state ----------

    def refresh(self) -> None:
        try:
            profile = self.organizer.profile()
            profile_name = str(profile.name())
            game = self.organizer.managedGame()
            game_root = Path(game.gameDirectory().absolutePath())
            state_dir = state_dir_for(self.organizer, profile_name)
            state, count = self._read_state(state_dir)
        except Exception:
            self._baseline_warning = ""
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
        self._toolbar_state = build_toolbar_state(state, profile_name, game_root, count, self._pending_count)
        self._apply_toolbar_state()
        self._sync_auto_state()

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

    def _apply_toolbar_state(self) -> None:
        model = self._toolbar_state
        if self._toolbar_button is not None:
            self._toolbar_button.setText(model.primary_label)
            icon = QIcon()
            if model.warning:
                icon = standard_icon(self._toolbar_button, "SP_MessageBoxWarning")
            elif model.state == "Clean":
                icon = QIcon(str(self._icons_dir() / "deploy.png"))
            elif model.state in ("Deployed", "Dirty", "Interrupted"):
                icon = QIcon(str(self._icons_dir() / "restore.png"))
            if icon.isNull() and model.state == "Clean":
                icon = QIcon(str(self._icons_dir() / "deploy.png"))
            if icon.isNull() and model.state in ("Deployed", "Dirty", "Interrupted"):
                icon = standard_icon(self._toolbar_button, "SP_MessageBoxWarning")
            self._toolbar_button.setIcon(icon)
            self._toolbar_button.setToolTip(model.primary_tooltip)
            enabled = (not self._busy) and model.primary_action != "none"
            self._toolbar_button.setEnabled(enabled)
            if self._menu is not None:
                self._menu.setEnabled(not self._busy)

        if self._redeploy_button is not None:
            self._redeploy_button.setEnabled((not self._busy) and model.redeploy_enabled)

        for key, action in self._actions.items():
            enabled = not self._busy
            if key == "launch":
                enabled = enabled and model.launch_enabled
            action.setEnabled(enabled)

        if self._status_label is not None:
            if self._busy:
                self._status_label.setText("Hardlink: Working")
            else:
                text = model.status_text
                if self._auto is not None:
                    auto = self._auto.status()
                    if auto["running"]:
                        text = "Hardlink: Auto-deploying"
                    elif auto["pending"]:
                        text = f"Hardlink: {int(auto['pending']):,} changes pending - Redeploy"
                if self._baseline_warning and text == model.status_text:
                    text = f"Hardlink: {self._baseline_warning}"
                self._status_label.setText(text)

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if busy:
            self._apply_toolbar_state()
            if self._status_label is not None:
                self._status_label.setText("Hardlink: Working")
        else:
            self.refresh()

    # ---------- opt-in auto-deploy ----------

    def _read_auto_setting(self) -> None:
        try:
            value = self.organizer.pluginSetting(PLUGIN_NAME, "autoDeployFiles", False)
            if isinstance(value, bool):
                self._auto_enabled = value
            else:
                self._auto_enabled = str(value).strip().lower() in ("true", "1", "yes", "on")
        except Exception:
            self._auto_enabled = False

    def _start_auto(self) -> None:
        if self._auto is not None:
            return
        try:
            engine = build_engine(self.organizer)
        except Exception:
            return
        self._auto = AutoDeployCoordinator(engine)
        self._auto_seen_version = 0
        try:
            self._auto.start()
        except Exception:
            self._auto = None

    def _stop_auto(self) -> None:
        if self._auto is not None:
            try:
                self._auto.stop()
            except Exception:
                pass
            self._auto = None

    def _sync_auto_state(self) -> None:
        if self._auto_enabled and self._state in ("Deployed", "Dirty"):
            if self._auto is None:
                self._start_auto()
            else:
                try:
                    self._auto.set_engine(build_engine(self.organizer))
                except Exception:
                    pass
        elif self._auto is not None:
            self._stop_auto()

    def _apply_auto_enabled(self, value) -> None:
        if isinstance(value, bool):
            self._auto_enabled = value
        else:
            self._auto_enabled = str(value).strip().lower() in ("true", "1", "yes", "on")
        action = self._actions.get("auto_deploy")
        if action is not None:
            action.setChecked(self._auto_enabled)

    def apply_auto_setting(self, value) -> None:
        self._apply_auto_enabled(value)
        self._sync_auto_state()
        self._apply_toolbar_state()

    def _on_auto_toggle(self, checked) -> None:
        self._apply_auto_enabled(bool(checked))
        try:
            self.organizer.setPluginSetting(PLUGIN_NAME, "autoDeployFiles", self._auto_enabled)
        except Exception:
            pass
        self._sync_auto_state()
        self._apply_toolbar_state()

    def _on_auto_tick(self) -> None:
        if self._busy or self._auto is None:
            return
        if self._auto.version != self._auto_seen_version:
            self._auto_seen_version = self._auto.version
            self._pending_count = 0
            self.refresh()
        else:
            self._apply_toolbar_state()

    def notify_tool_session(self, running: bool) -> None:
        self._tool_session_active = bool(running)
        if self._auto is not None:
            try:
                self._auto.notify_tool_session(bool(running))
            except Exception:
                pass
        if not running:
            self._schedule_exit_sweep()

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
        if success and isinstance(result, dict):
            if self._auto is not None and result.get("capturedKeys"):
                try:
                    self._auto.suppress_keys(result["capturedKeys"])
                    QTimer.singleShot(1000, self._auto.clear_suppressed)
                except Exception:
                    pass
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
                    f"Runtime sweep failed for {len(result['failures'])} file(s); state is {result.get('state', self._state)}.",
                    10000,
                )
            elif result.get("conflicts"):
                self._status_message(
                    f"Captured {result['captured']} runtime file(s); {len(result['conflicts'])} conflict(s) in reports.",
                    10000,
                )
            elif result.get("captured"):
                self._status_message(
                    f"Captured {result['captured']} runtime file(s) to Overwrite.", 8000
                )

    def open_refresh_baseline(self) -> None:
        if self._busy:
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
        question = "Capture the current game folder as the clean baseline?"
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
        self._start_reconcile()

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
        if self._auto is not None:
            try:
                self._auto.set_engine(engine)
            except Exception:
                pass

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
            )
            self._apply_toolbar_state()

    def _refresh_if_idle(self) -> None:
        if not self._busy:
            self.refresh()

    # ---------- preview and operation flow ----------

    def _scan_profile_preview(self, mode: str) -> None:
        if self._busy:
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
            else:
                model = build_deploy_preview(
                    plan, context.profile_name, context.game_root, context.state
                )
            dialog = PreviewDialog(model, self.main_window)
            dialog.exec()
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
            return self._load_restore_data(context.state_dir)

        def done(data):
            if not data:
                QMessageBox.information(
                    self.main_window,
                    "Restore Preview",
                    "Nothing is deployed for this profile.",
                )
                return
            model = build_restore_preview(
                data,
                context.profile_name,
                context.game_root,
                context.state,
                PLUGIN_ROOT / "harvest_filters.txt",
            )
            dialog = PreviewDialog(model, self.main_window)
            dialog.exec()
            if dialog.choice == "confirm" and model.can_confirm:
                self._start_restore(data)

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

    def _start_restore(self, data) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        tracker = RestoreProgressTracker(data, context.game_root, context.state_dir)

        def fn():
            return build_engine(self.organizer).restore()

        self._run_progress(
            "Restore in Progress",
            fn,
            tracker,
            on_success=None,
            operation="restore",
            context=context,
        )

    def _start_reconcile(self) -> None:
        if self._busy:
            return
        context = self._current_context()
        if context is None:
            return
        tracker = BusyProgressTracker("Reconciling changed files")

        def fn():
            return build_engine(self.organizer).reconcile()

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
                "Hardlink Deploy",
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

        if operation in ("deploy", "restore", "reconcile") and context is not None:
            if success:
                if operation == "reconcile" and isinstance(result, dict):
                    self._pending_count = len(result.get("conflicts") or [])
                else:
                    self._pending_count = 0
                if operation == "reconcile" and self._auto is not None:
                    try:
                        self._auto.reset()
                        self._auto_seen_version = self._auto.version
                    except Exception:
                        pass
            state_after = ""
            try:
                state_after, _ = self._read_state(context.state_dir)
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
                dialog = ResultDialog(
                    model,
                    self.main_window,
                    open_state_callback=self.open_state_folder,
                )
                dialog.exec()
            else:
                title = "Redeploy" if operation == "reconcile" else operation.title()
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
                "Hardlink Deploy",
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
            "The most recent Deploy or Restore report.",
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
            self._game_pid = pid
            self._game_poll_timer.start()
            if self._auto is not None:
                try:
                    self._auto.notify_direct_launch(pid)
                except Exception:
                    pass
            self._status_message("Launched Cyberpunk 2077 directly.")
        except Exception as exc:
            QMessageBox.critical(self.main_window, "Launch Failed", clean_error_message(exc))
