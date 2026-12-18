"""Coordinate the Builder interface, deployment workers, and update checks."""
import datetime
import json
import logging
import os
import urllib.request
from html import escape
from itertools import zip_longest
from pathlib import Path

import mobase

from .. import PLUGIN_VERSION_TEXT
from ..qt_compat import (
    QT_NAME, Qt, QDialog, QVBoxLayout, QLabel,
    QTabWidget, QMessageBox, QFileDialog,
    QThread, pyqtSignal, QObject, QWaitCondition, QMutex,
)
from ..view.config_panel import BuilderTab
from ..view.progress_panel import ManagerTab
from ..view.harvest_filter_panel import HarvestFilterTab
from ..view import theme
from ..model.engines import harvest_filter as harvest_filter_store
from ..model.config import SaveSyncConfig, get_profile_for_game
from ..model.engines.path_utils import ensure_long_path, clean_path_for_display
from ..model.engines.crash_logger import crash_safe
from ..model.engines.report_generator import ReportGenerator
from ..model.state import check_update_eligibility, format_update_refusal

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("hardlink_audit")

VERSION_FILE_URL = "https://raw.githubusercontent.com/dikoharyadhanto/MO2_Hardlink_Builder/refs/heads/main/version.txt"
NEXUS_MOD_URL = "https://www.nexusmods.com/skyrimspecialedition/mods/172014"
_REGISTRY_FILE = Path(__file__).parent.parent / "standalone_registry.json"


def _configure_logging():
    """Configure rotating log files once.

    The audit logger writes directly to disk so a large deployment cannot flood
    MO2's GUI log with one message per file.
    """
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    # Keep audit messages out of the MO2 UI even if file logging fails.
    audit = logging.getLogger("hardlink_audit")
    audit.propagate = False
    audit.setLevel(logging.INFO)
    if not audit.handlers:
        audit.addHandler(logging.NullHandler())
        try:
            log_dir = Path(os.environ.get("LOCALAPPDATA", ".")) / "MO2_Hardlink_Builder" / "Logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            audit_handler = logging.handlers.RotatingFileHandler(
                log_dir / "deployment_audit.log",
                maxBytes=50 * 1024 * 1024, backupCount=2, encoding="utf-8",
            )
            audit_handler.setFormatter(fmt)
            audit.addHandler(audit_handler)
        except OSError:
            pass  # audit file unavailable — NullHandler keeps audit lines out of MO2's log

    root = logging.getLogger()
    if root.handlers:
        return

    log_dir = Path(os.environ.get("LOCALAPPDATA", ".")) / "MO2_Hardlink_Builder" / "Logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "hardlink_builder.log"

    handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(fmt)
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)


try:
    import logging.handlers
    _configure_logging()
except Exception:
    pass


def _flat_manifest_from_layered(layered_manifest, output_path):
    """Write the winning files in the flat format used by reports and harvesting."""
    from ..model.engines.scanner_engine import MANIFEST_VERSION

    mapping = {}
    for path_key, entry in layered_manifest._active_map.items():
        mapping[path_key] = {
            "source":         entry["source"],
            "mod_origin":     entry.get("mod_origin", ""),
            "is_root":        entry.get("is_root", False),
            "size_bytes":     entry.get("size_bytes", 0),
            "mtime":          entry.get("mtime", 0),
            "preferred_path": entry.get("preferred_path", path_key),
        }
    payload = {
        "version":       MANIFEST_VERSION,
        "mapping":       mapping,
        "scan_failures": {},
        "folder_states": {},
    }
    output_path = Path(output_path)
    tmp = output_path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=4)
    os.replace(str(tmp), str(output_path))
    logger.info(
        "_flat_manifest_from_layered: %d entries derived → %s",
        len(mapping), output_path,
    )


# SynchronousMessenger: thread-safe Qt dialog prompts from worker threads
class SynchronousMessenger(QObject):
    request_confirm = pyqtSignal(str, str)

    def __init__(self):
        super().__init__()
        self.result = False
        self.cond = QWaitCondition()
        self.mutex = QMutex()

    def ask(self, title: str, message: str) -> bool:
        self.mutex.lock()
        self.request_confirm.emit(title, message)
        self.cond.wait(self.mutex)
        res = self.result
        self.mutex.unlock()
        return res

    def set_result(self, res: bool):
        self.mutex.lock()
        self.result = res
        self.cond.wakeAll()
        self.mutex.unlock()


class UpdateCheckWorker(QThread):
    update_signal = pyqtSignal(str, str)  # (new_version, nexus_url)

    def __init__(self, current_version: str):
        super().__init__()
        self._current = current_version

    def run(self):
        try:
            with urllib.request.urlopen(VERSION_FILE_URL, timeout=5) as response:
                remote = response.read().decode("utf-8").strip()
            if self._is_newer(remote, self._current):
                self.update_signal.emit(remote, NEXUS_MOD_URL)
        except (OSError, UnicodeError):
            logger.debug("Could not check for a plugin update.", exc_info=True)

    @staticmethod
    def _is_newer(remote: str, local: str) -> bool:
        try:
            remote_parts = [int(part) for part in remote.lower().removeprefix("v").split(".")]
            local_parts = [int(part) for part in local.split(".")]
        except ValueError:
            return False
        for remote_part, local_part in zip_longest(remote_parts, local_parts, fillvalue=0):
            if remote_part != local_part:
                return remote_part > local_part
        return False


class CleanWorker(QThread):
    progress_signal = pyqtSignal(str)
    bar_signal = pyqtSignal(int)
    finished_signal = pyqtSignal(bool, str)

    def __init__(self, sa_path, mo2_path, game_path, mods_path, overwrite_path,
                 game_name, profile_name):
        super().__init__()
        self.sa_path = Path(sa_path)
        self.mo2_path = Path(mo2_path)
        self.game_path = Path(game_path)
        self.mods_path = Path(mods_path)
        self.overwrite_path = Path(overwrite_path)
        self.game_name = game_name
        self._sa_path_str = str(sa_path)
        self._profile_name_str = profile_name

    def _crash_logger_kwargs(self) -> dict:
        return {
            "standalone_path": self._sa_path_str,
            "profile_name": self._profile_name_str,
            "build_config": {"operation": "clean"},
        }

    @crash_safe
    def run(self):
        from ..model.engines.cleaner_engine import CleanerEngine

        game_profile = get_profile_for_game(self.game_name)
        docs_name = game_profile.docs_name
        appdata_name = game_profile.appdata_name

        cleaner = CleanerEngine(
            self.sa_path, self.mo2_path, self.game_path,
            docs_name, appdata_name,
            mods_path=self.mods_path, overwrite_path=self.overwrite_path,
        )

        is_safe, msg = cleaner.check_safety()
        if not is_safe:
            self.finished_signal.emit(False, msg)
            return

        self.progress_signal.emit("Cleaning destination…")
        result = cleaner.total_cleanup(progress_callback=self.bar_signal.emit)
        status = result["status"]

        if status == "BLOCKED":
            self.finished_signal.emit(False, cleaner.format_pending_recovery(result["errors"]))
        elif status == "SKIPPED":
            self.finished_signal.emit(True, "Destination is already empty.")
        elif status == "FINISHED":
            self.finished_signal.emit(True, "Destination cleaned.")
        else:
            errors_str = "\n".join(f"- {e}" for e in result["errors"][:5])
            if len(result["errors"]) > 5:
                errors_str += f"\n... and {len(result['errors']) - 5} more."
            self.finished_signal.emit(False, f"Some files could not be deleted. Close any apps using the folder and retry.\n\n{errors_str}")


class BuildWorker(QThread):
    progress_signal = pyqtSignal(str)
    finished_signal = pyqtSignal(bool, str)
    clean_bar_signal = pyqtSignal(int)
    scan_bar_signal = pyqtSignal(int)
    link_bar_signal = pyqtSignal(int)
    verify_bar_signal = pyqtSignal(int)

    def __init__(self, organizer, sa_path, use_hardlinks, profile_path, profile_name,
                 messenger, mode="BUILD", save_sync_config=None):
        super().__init__()
        # BUILD:  clean the destination (if not empty), then build everything from scratch.
        # UPDATE: incremental build on top of a valid previous build; refuses otherwise.
        self.mode = "UPDATE" if mode == "UPDATE" else "BUILD"
        self.organizer = organizer
        self.sa_path = Path(sa_path)
        self.use_hardlinks = use_hardlinks
        self.profile_path = Path(profile_path)
        self.profile_name = profile_name
        self.messenger = messenger
        self.save_sync_config = save_sync_config or SaveSyncConfig(enabled=self.mode == "BUILD")
        self._sa_path_str = str(sa_path)

    def _crash_logger_kwargs(self) -> dict:
        return {
            "standalone_path": self._sa_path_str,
            "profile_name": self.profile_name,
            "build_config": {
                "use_hardlinks": self.use_hardlinks,
                "qt_framework": QT_NAME,
                "mode": self.mode,
            },
        }

    @crash_safe
    def run(self):
        from ..model.engines.scanner_engine import ScannerEngine
        from ..model.engines.linker_executor import LinkerExecutor
        from ..model.engines.cleaner_engine import CleanerEngine
        from ..model.engines.harvest_filter import HarvestFilter
        from ..model.engines.verification_engine import TieredVerificationEngine
        from ..model.engines.diagnostics import EnvironmentSensor
        from ..model.engines.feature_generator import (
            write_launch_instructions, write_steam_appid, wrap_loaders,
        )
        from ..model.state import (
            DeploymentTransactionManager,
            check_update_eligibility, format_update_refusal,
        )

        _label = "Update" if self.mode == "UPDATE" else "Build"
        self.progress_signal.emit(f"{_label} started.")

        # Gather MO2 API info
        mo2_path = Path(self.organizer.basePath())
        mods_path = Path(self.organizer.modsPath())
        overwrite_path = Path(self.organizer.overwritePath())
        game = self.organizer.managedGame()
        game_path = Path(game.gameDirectory().absolutePath())
        game_name = game.gameName()
        game_exe = game.binaryName()

        self.progress_signal.emit(f"{game_name} · {self.profile_name}")

        game_profile = get_profile_for_game(game_name)
        docs_name = game_profile.docs_name
        appdata_name = game_profile.appdata_name
        ini_prefix = game_profile.ini_prefix
        steam_appid = game_profile.steam_appid
        known_loaders = game_profile.known_loaders

        metadata_file = self.sa_path / "standalone_metadata" / "standalone_metadata.json"
        saved_launcher_type = None
        supports_save_sync_limit = False
        if metadata_file.is_file():
            try:
                saved = json.loads(metadata_file.read_text(encoding="utf-8"))
                saved_game = saved.get("game_info", {}).get("game_name")
                saved_profile = saved.get("mo2_info", {}).get("mo2_profile_name")
                saved_launcher = saved.get("standalone_info", {})
                saved_launcher_type = saved_launcher.get("wrapper_type")
                supports_save_sync_limit = saved_launcher.get("supports_save_sync_limit") is True
                if saved_game and saved_profile and (saved_game, saved_profile) != (game_name, self.profile_name):
                    self.finished_signal.emit(False,
                        f"This folder is for {saved_game} · {saved_profile}.\n"
                        "Choose another folder or clean this one first.")
                    return
            except (OSError, ValueError, AttributeError) as e:
                logger.warning("Could not read standalone metadata: %s", e)
                self.progress_signal.emit("Build metadata could not be read.")

        # Validate and load the previous manifest before making changes to the destination.
        _preloaded_layered = None
        if self.mode == "UPDATE":
            _ok, _reason, _preloaded_layered = check_update_eligibility(
                self.sa_path, load_manifest=True
            )
            if not _ok:
                self.finished_signal.emit(False, format_update_refusal(_reason))
                return

        sensor = EnvironmentSensor(str(self.sa_path), str(game_path))
        sensor_result = sensor.run_all()
        if sensor_result.has_conflicts:
            issues = "\n".join(f"• {conflict.description}" for conflict in sensor_result.conflicts)
            for conflict in sensor_result.conflicts:
                logger.warning("%s: %s", conflict.description, conflict.retry_suggestion)
            if not self.messenger.ask("Check Destination", f"{issues}\n\nContinue?"):
                self.finished_signal.emit(False, f"{_label} cancelled.")
                return

        self.clean_bar_signal.emit(5)

        metadata_dir = self.sa_path / "standalone_metadata"
        current_manifest = metadata_dir / "mapping_manifest.json"

        # Loaded once from harvest_filters.txt; shared by the harvest step and the override pass.
        harvest_filter = HarvestFilter.load()

        cleaner = CleanerEngine(
            self.sa_path, mo2_path, game_path,
            docs_name, appdata_name,
            mods_path=mods_path, overwrite_path=overwrite_path,
            harvest_filter=harvest_filter,
        )
        is_safe, msg = cleaner.check_safety()
        if not is_safe:
            self.finished_signal.emit(False, msg)
            return

        # Build starts from scratch, while Update requires an existing build.
        standalone_has_files = self.sa_path.exists() and any(self.sa_path.iterdir())

        updating = self.mode == "UPDATE"
        build_strategy = "INCREMENTAL" if updating else ("FULL_REBUILD" if standalone_has_files else "FRESH")

        # Check launcher recovery before harvesting files or clearing the destination.
        if build_strategy == "FULL_REBUILD":
            pending = cleaner.pending_wrapper_recovery()
            if pending:
                self.finished_signal.emit(False, cleaner.format_pending_recovery(pending))
                return

        tx_manager = DeploymentTransactionManager(str(self.sa_path))
        if updating:
            # Claim the destination before harvesting or replacing its manifests.
            try:
                tx_manager.begin(str(current_manifest), exclusive=True)
            except FileExistsError:
                self.finished_signal.emit(False, "Another deployment already has this folder. Try again later.")
                return
            except OSError as e:
                logger.warning("Could not create Update state: %s", e)
                self.finished_signal.emit(False, "Cannot write to the destination. Check folder permissions.")
                return

        base_mapping = ScannerEngine.scan_base_game(game_path)

        # Harvest only from folders previously built by the plugin.
        if standalone_has_files and metadata_dir.is_dir():
            harvested = cleaner.harvest_generated_files(str(current_manifest), base_paths=base_mapping)["harvested"]
            if harvested:
                self.progress_signal.emit(f"Saved {harvested:,} generated files.")

        self.clean_bar_signal.emit(30)

        linker = LinkerExecutor(self.sa_path, output_dir=metadata_dir)
        if build_strategy == "FULL_REBUILD":
            self.progress_signal.emit("Cleaning destination…")
            result = cleaner.total_cleanup(progress_callback=self.clean_bar_signal.emit)
            if result["status"] == "BLOCKED":
                self.finished_signal.emit(False, cleaner.format_pending_recovery(result["errors"]))
                return
            if result["status"] == "PARTIAL_FAILURE":
                errors = "\n".join(f"• {error}" for error in result["errors"][:5])
                if not self.messenger.ask("Cleanup Incomplete",
                                          f"Some files could not be deleted.\n\n{errors}\n\nBuild anyway?"):
                    self.finished_signal.emit(False, "Build cancelled. Close apps using the folder and retry.")
                    return

        self.clean_bar_signal.emit(100)

        # Scan files and prepare the deployment actions.
        self.progress_signal.emit("Scanning mods…")
        self.scan_bar_signal.emit(5)
        metadata_dir.mkdir(parents=True, exist_ok=True)

        scanner = ScannerEngine(mods_path, overwrite_path, self.profile_path, output_dir=metadata_dir)
        layered_manifest_file = metadata_dir / "layered_manifest.json"
        _action_queue = None

        if updating:
            try:
                _layered_manifest_new = scanner.build_layered_manifest(
                    organizer=self.organizer,
                    prev_manifest=_preloaded_layered,
                    progress_callback=self.scan_bar_signal.emit,
                )
                _action_queue = _layered_manifest_new.compute_action_queue(_preloaded_layered)
                _layered_manifest_new.save(str(layered_manifest_file))
                _flat_manifest_from_layered(_layered_manifest_new, scanner.output_manifest)

            except Exception:
                logger.exception("Could not prepare the incremental deployment.")
                self.finished_signal.emit(False, format_update_refusal("Could not prepare the update"))
                return

            self.scan_bar_signal.emit(100)

        else:
            scanner.build_mapping(organizer=self.organizer, progress_callback=self.scan_bar_signal.emit)

            # Record file ownership for future Updates.
            # Delete stale layered manifest before full/fresh rebuild
            if layered_manifest_file.exists():
                try:
                    layered_manifest_file.unlink()
                    logger.info("S3b: Stale layered_manifest.json deleted (full/fresh rebuild).")
                except Exception as _ue:
                    pass

            try:
                _layered_manifest_new = scanner.build_layered_manifest(
                    organizer=self.organizer,
                    prev_manifest=None,  # full scan — all mods treated as dirty
                    progress_callback=self.scan_bar_signal.emit,
                )
                _layered_manifest_new.save(str(layered_manifest_file))
                _action_queue = _layered_manifest_new.compute_action_queue(None)

            except Exception as e:
                logger.error("S3b layered manifest build failed: %s", e)
                self.progress_signal.emit("Using a basic build. Run Build again before using Update.")
                _action_queue = None

        # Deploy mods, fill missing base files, and apply generated overrides.
        self.progress_signal.emit("Deploying files…")
        self.link_bar_signal.emit(5)

        failed_update_files = 0
        if _action_queue is not None:
            # Phased execution: all DELETEs first, then all LINKs.
            if not updating:
                tx_manager.begin(str(scanner.output_manifest))

            aq_result = linker.execute_action_queue(
                action_queue=_action_queue,
                progress_callback=lambda pct: self.link_bar_signal.emit(pct),
                tick_callback=tx_manager.tick,
            )
            if updating:
                failed_update_files += aq_result['failed']

            self.progress_signal.emit(
                f"Mods: {aq_result['linked']:,} deployed, {aq_result['deleted']:,} removed, {aq_result['failed']:,} failed."
            )
            if aq_result['failed']:
                self.progress_signal.emit("See the build report for failed files.")
        else:
            # Full Build fallback when the layered scan fails.
            incomplete = tx_manager.get_incomplete_state()
            _start_index = 0
            if incomplete:
                resume = self.messenger.ask(
                    "Resume Deployment?",
                    "The previous deployment was interrupted. Choose No to start over.",
                )
                if resume:
                    _start_index = incomplete.get("checkpoint_index", 0)
                    self.progress_signal.emit("Resuming deployment…")

            tx_manager.begin(str(scanner.output_manifest))

            linker.execute_mapping(
                progress_callback=lambda pct: self.link_bar_signal.emit(pct),
                tick_callback=tx_manager.tick,
                start_index=_start_index,
            )

        self.link_bar_signal.emit(95)

        # Fill missing base files after mod deployment so a removed mod can reveal the original.
        base_result = linker.deploy_base_game(base_mapping, use_hardlinks=self.use_hardlinks)
        base_failures = base_result["failures"]
        self.progress_signal.emit(f"Base game: {base_result['deployed']:,} deployed, {len(base_failures):,} failed.")

        # Override pass — standalone_generated_files (runs after main pass so overrides win)
        generated_files_path = mods_path / "standalone_generated_files"
        override_result = linker.deploy_generated_overrides(
            generated_files_path=generated_files_path,
            output_root=self.sa_path,
            exclude_filter=harvest_filter,
        )
        if updating:
            failed_update_files += len(base_failures) + override_result["failed"]
        if any(override_result[key] for key in ("deployed", "filtered", "failed")):
            self.progress_signal.emit(
                f"Generated files: {override_result['deployed']:,} restored, "
                f"{override_result['filtered']:,} filtered, {override_result['failed']:,} failed."
            )
        self.link_bar_signal.emit(100)

        if not write_steam_appid(str(self.sa_path), steam_appid):
            self.progress_signal.emit("Could not write Steam settings.")

        if updating:
            launcher_type = saved_launcher_type
        else:
            wrap_result = wrap_loaders(
                str(self.sa_path), known_loaders, game_exe,
                mo2_profile_path=str(self.profile_path), docs_name=docs_name,
                appdata_name=appdata_name, ini_prefix=ini_prefix,
                uses_plugins_txt=game_profile.uses_plugins_txt,
                uses_bethesda_ini=game_profile.uses_bethesda_ini,
            )
            if wrap_result["exe_wrappers"]:
                launcher_type = "EXE"
            elif wrap_result["bat_wrappers"]:
                launcher_type = "BAT"
            else:
                launcher_type = "None"
            supports_save_sync_limit = launcher_type == "EXE"

        if not write_launch_instructions(self.sa_path, self.profile_name, game_name,
                                         known_loaders, game_exe, launcher_type):
            self.progress_signal.emit("Could not write launch instructions.")

        # Write standalone metadata JSON
        metadata = {
            "standalone_info": {
                "standalone_name": self.sa_path.name,
                "standalone_path": str(Path(ensure_long_path(self.sa_path))),
                "build_timestamp": datetime.datetime.now().isoformat(),
                "qt_framework": QT_NAME,
                "wrapper_type": launcher_type or "Unknown",
                "supports_save_sync_limit": supports_save_sync_limit,
            },
            "game_info": {
                "game_name": game_name,
                "game_path": str(Path(ensure_long_path(game_path))),
                "game_executable": game_exe,
            },
            "mo2_info": {
                "mo2_profile_name": self.profile_name,
                "mo2_profile_path": str(Path(ensure_long_path(self.profile_path))),
                "mo2_base_path": str(Path(ensure_long_path(mo2_path))),
                "mo2_mods_path": str(Path(ensure_long_path(mods_path))),
                "mo2_overwrite_path": str(Path(ensure_long_path(overwrite_path))),
            },
            "build_config": {
                "mode": "MO2_Sync",
                "use_hardlinks": self.use_hardlinks,
                "use_stealth": True,
            },
            "source_paths": {
                "save_source": str(Path(ensure_long_path(self.profile_path / "saves"))),
                "config_source": str(Path(ensure_long_path(self.profile_path))),
                "plugins_source": str(Path(ensure_long_path(self.profile_path))),
            },
        }
        with open(metadata_dir / "standalone_metadata.json", "w", encoding="utf-8") as f:
            json.dump(metadata, f, indent=4)

        verification = {}
        if not updating:
            self.progress_signal.emit("Checking deployed files…")
            self.verify_bar_signal.emit(5)
            try:
                engine = TieredVerificationEngine(str(scanner.output_manifest), str(self.sa_path))
                results = engine.run_post_build(progress_callback=self.verify_bar_signal.emit)
                quick, sampled = results["quick"], results["sampled"]
                verification = {
                    "missing": list(dict.fromkeys(quick["missing"] + sampled["missing"])),
                    "size": [item["file"] for item in quick["mismatches"]],
                    "hash": [item["file"] for item in sampled["hash_mismatches"]],
                }
                if any(verification.values()):
                    self.progress_signal.emit("Some files failed verification. See the build report.")
            except Exception:
                logger.exception("File verification failed.")
                self.progress_signal.emit("Could not verify deployed files.")

        try:
            output_html = metadata_dir / "build_report.html"
            ReportGenerator(scanner.output_manifest, metadata_dir / "execution_report.json", output_html).generate(
                verification_results=verification,
                override_results=override_result,
                build_strategy=build_strategy,
                launcher_type=launcher_type,
                base_failures=base_failures,
            )
            self._last_report_html = str(output_html)
        except Exception:
            logger.exception("Could not generate the build report.")
            self.progress_signal.emit("Could not create the build report.")

        self.verify_bar_signal.emit(100)

        if failed_update_files:
            operation = "operation" if failed_update_files == 1 else "operations"
            self.finished_signal.emit(False, format_update_refusal(
                f"{failed_update_files:,} file {operation} failed"
            ))
            return
        if base_failures:
            self.finished_signal.emit(False, "Some base game files could not be deployed. See the build report.")
            return
        try:
            self.save_sync_config.save(metadata_dir)
        except (OSError, ValueError) as error:
            logger.warning("Could not save standalone config: %s", error)
            tx_manager.complete()
            self.finished_signal.emit(False, f"{_label} deployed files, but could not save config.ini. "
                                      "Use Save Config to retry.")
            return
        if self.save_sync_config.enabled and not supports_save_sync_limit:
            self.progress_signal.emit("Config saved. The current launcher cannot apply the save limit.")
        tx_manager.complete()

        self.finished_signal.emit(True, f"{_label} complete.")


class HardlinkBuilderDialog(QDialog):
    def __init__(self, organizer: mobase.IOrganizer):
        super().__init__()
        self.organizer = organizer
        self.setWindowTitle(f"MO2 Hardlink Builder {PLUGIN_VERSION_TEXT}")
        self.setMinimumSize(720, 600)

        self.messenger = SynchronousMessenger()
        self.messenger.request_confirm.connect(self._on_messenger_request)

        self._registry = self._load_registry()
        self._build_worker = None
        self._clean_worker = None
        self._deployment_busy = False

        self._init_ui()

        self._update_worker = UpdateCheckWorker(PLUGIN_VERSION_TEXT)
        self._update_worker.update_signal.connect(self._show_update_notification)
        self._update_worker.start()

        self._populate_profiles()
        self._validate_drives()
        self._check_registry_for_path()

        try:
            prof_path = Path(self.organizer.profile().absolutePath())
            self._validate_profile(prof_path)
        except Exception:
            pass

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # Update banner — hidden until an update is detected
        self.update_banner = QLabel("")
        try:
            self.update_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        except AttributeError:
            self.update_banner.setAlignment(Qt.AlignCenter)
        self.update_banner.setStyleSheet(
            "QLabel { background-color: #FFB74D; color: #000; padding: 8px; "
            "border-radius: 4px; } QLabel:hover { background-color: #FFA726; }"
        )
        try:
            self.update_banner.setCursor(Qt.CursorShape.PointingHandCursor)
        except AttributeError:
            self.update_banner.setCursor(Qt.PointingHandCursor)
        self.update_banner.mousePressEvent = lambda e: self._open_update_url()
        self.update_banner.hide()
        layout.addWidget(self.update_banner)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        self.builder_tab = BuilderTab(organizer=self.organizer)
        self.tabs.addTab(self.builder_tab, "Builder")

        self.manager_tab = ManagerTab()
        self.tabs.addTab(self.manager_tab, "Standalone Manager")

        self.harvest_tab = HarvestFilterTab()
        self.tabs.addTab(self.harvest_tab, "Harvest Filter")

        # Connect builder tab signals to controller methods
        bt = self.builder_tab
        bt.btn_browse_dest.clicked.connect(self._browse_dest)
        bt.btn_browse_prof.clicked.connect(self._browse_profile)
        bt.dest_edit.textChanged.connect(self._validate_drives)
        bt.dest_edit.textChanged.connect(self._validate_report_button)
        bt.dest_edit.textChanged.connect(self._load_save_sync_config)
        bt.btn_build.clicked.connect(self._start_build)
        bt.btn_update.clicked.connect(self._start_update)
        bt.btn_clean_standalone.clicked.connect(self._start_clean)
        bt.btn_show_report.clicked.connect(self._open_build_report)
        bt.btn_save_config.clicked.connect(self._save_launcher_config)

        # Connect manager tab signals
        mt = self.manager_tab
        mt.btn_refresh_list.clicked.connect(self._refresh_standalone_list)
        mt.btn_open_folder.clicked.connect(self._open_standalone_folder)
        mt.standalone_list.itemSelectionChanged.connect(self._on_standalone_selected)

        # Connect harvest filter tab signals
        ht = self.harvest_tab
        ht.btn_add.clicked.connect(self._hf_add_rule)
        ht.input_edit.returnPressed.connect(self._hf_add_rule)
        ht.btn_remove.clicked.connect(self._hf_remove_rule)
        ht.user_list.itemSelectionChanged.connect(self._hf_on_selection)
        self._hf_refresh()

        self._populate_standalone_list()

    # Harvest Filter tab
    def _hf_refresh(self):
        ht = self.harvest_tab
        builtin = harvest_filter_store.builtin_rules()
        ht.set_file_path(str(harvest_filter_store.DEFAULT_FILTER_PATH))
        ht.set_builtin_rules(builtin["core"], builtin["default"])
        ht.set_user_rules(harvest_filter_store.read_user_rules())

    def _hf_on_selection(self):
        ht = self.harvest_tab
        ht.btn_remove.setEnabled(ht.selected_user_rule() is not None)

    def _hf_add_rule(self):
        ht = self.harvest_tab
        ok, msg = harvest_filter_store.add_user_rule(ht.input_text())
        if ok:
            ht.clear_input()
            self._hf_refresh()
            ht.show_status(f'Added "{msg}".', True)
        else:
            ht.show_status(msg, False)

    def _hf_remove_rule(self):
        ht = self.harvest_tab
        rule = ht.selected_user_rule()
        if rule is None:
            ht.show_status("Select a custom rule to remove.", False)
            return
        ok, msg = harvest_filter_store.remove_user_rule(rule)
        self._hf_refresh()
        if ok:
            ht.show_status(f'Removed "{msg}".', True)
        else:
            ht.show_status(msg, False)

    # Profile management
    def _populate_profiles(self):
        current_prof = "Default"
        try:
            current_prof = self.organizer.profile().name()
        except Exception:
            pass

        profiles = []
        for method_name, method_func in [
            ("profileNames", lambda: self.organizer.profileNames()),
            ("profileList", lambda: [p.name() for p in self.organizer.profileList()]),
            ("currentProfileOnly", lambda: [self.organizer.profile().name()]),
        ]:
            try:
                result = method_func()
                if result:
                    profiles = result
                    break
            except Exception:
                pass

        if not profiles:
            profiles = ["Default"]

        bt = self.builder_tab
        bt.profile_box.clear()
        default_idx = 0
        for i, name in enumerate(profiles):
            bt.profile_box.addItem(name)
            if name == current_prof:
                default_idx = i
        bt.profile_box.setCurrentIndex(default_idx)
        bt.profile_box.currentIndexChanged.connect(self._on_profile_changed)

    def _on_profile_changed(self):
        name = self.builder_tab.profile_box.currentText()
        try:
            base = Path(self.organizer.basePath()) / "profiles" / name
            if name == self.organizer.profile().name():
                base = Path(self.organizer.profile().absolutePath())
            self.builder_tab.lbl_prof_path.setText(
                f"<small>Path: {clean_path_for_display(base)}</small>"
            )
            self._validate_profile(base)
        except Exception:
            pass
        self._validate_drives()
        self._check_registry_for_path()

    def _browse_profile(self):
        path = QFileDialog.getExistingDirectory(self, "Select Custom Profile Folder")
        if path:
            folder_name = Path(path).name
            bt = self.builder_tab
            bt.profile_box.addItem(folder_name, path)
            bt.profile_box.setCurrentIndex(bt.profile_box.count() - 1)
            bt.lbl_prof_path.setText(f"<small>Path: {clean_path_for_display(path)}</small>")
            self._validate_profile(Path(path))
            self._validate_drives()

    def _browse_dest(self):
        path = QFileDialog.getExistingDirectory(self, "Select Standalone Destination")
        if path:
            self.builder_tab.dest_edit.setText(path)

    def _get_profile_path(self) -> Path:
        """Resolves the current profile path from combo box."""
        bt = self.builder_tab
        name = bt.profile_box.currentText()
        data = bt.profile_box.currentData()
        if data:
            return Path(data)
        try:
            if name == self.organizer.profile().name():
                return Path(self.organizer.profile().absolutePath())
            return Path(self.organizer.basePath()) / "profiles" / name
        except Exception:
            return Path(self.organizer.basePath()) / "profiles" / name

    def _validate_profile(self, prof_path: Path):
        bt = self.builder_tab
        if not prof_path.exists():
            bt.lbl_prof_status.setText("Profile folder not found.")
            _c = theme.accent(bt, "error")
            bt.lbl_prof_status.setStyleSheet(
                f"font-size: 11px; color: {_c}; border: 1px solid {_c}; "
                "padding: 5px; border-radius: 4px;"
            )
            bt.lbl_prof_status.show()
            bt.btn_build.setEnabled(False)
            bt.btn_update.setEnabled(False)
            return

        missing = [f for f in ["modlist.txt"] if not (prof_path / f).exists()]
        if missing:
            bt.lbl_prof_status.setText(
                "modlist.txt is missing from this profile."
            )
            _c = theme.accent(bt, "warning")
            bt.lbl_prof_status.setStyleSheet(
                f"font-size: 11px; color: {_c}; border: 1px solid {_c}; "
                "padding: 5px; border-radius: 4px;"
            )
            bt.lbl_prof_status.show()
        else:
            bt.lbl_prof_status.hide()
            bt.btn_build.setEnabled(True)
            bt.btn_update.setEnabled(True)

    # Cross-drive warning
    def _validate_drives(self):
        bt = self.builder_tab
        dest = bt.dest_edit.text().strip()
        if not dest:
            bt.drive_warning.hide()
            return

        try:
            mods_drive = Path(self.organizer.modsPath()).anchor.lower()
            dest_drive = Path(dest).anchor.lower()
            if mods_drive != dest_drive:
                bt.drive_warning.setText(
                    "Mods are on another drive. Files will be copied."
                )
                bt.drive_warning.show()
            else:
                bt.drive_warning.hide()
        except Exception:
            bt.drive_warning.hide()

    def _validate_report_button(self):
        bt = self.builder_tab
        dest = bt.dest_edit.text().strip()
        if dest:
            candidate = Path(dest) / "standalone_metadata" / "build_report.html"
            bt.btn_show_report.setEnabled(candidate.exists())
        else:
            bt.btn_show_report.setEnabled(False)

    def _save_sync_destination(self) -> tuple[Path | None, str]:
        dest = self.builder_tab.dest_edit.text().strip()
        if not dest:
            return None, ""
        metadata_dir = Path(dest) / "standalone_metadata"
        try:
            metadata = json.loads((metadata_dir / "standalone_metadata.json").read_text(encoding="utf-8"))
            launcher = metadata.get("standalone_info", {})
            wrapper_type = launcher.get("wrapper_type")
            supported = launcher.get("supports_save_sync_limit") is True
        except (FileNotFoundError, NotADirectoryError):
            return None, ""
        except (OSError, ValueError, AttributeError) as error:
            logger.warning("Could not read standalone metadata for save sync: %s", error)
            return None, "Could not read standalone metadata."
        if wrapper_type == "BAT":
            return metadata_dir, "The batch launcher does not sync profile saves."
        if not supported:
            return metadata_dir, "Run Build with this version to install a launcher that applies the save limit."
        return metadata_dir, ""

    def _load_save_sync_config(self):
        bt = self.builder_tab
        metadata_dir, notice = self._save_sync_destination()
        config = SaveSyncConfig(enabled=metadata_dir is None)
        if metadata_dir is not None:
            try:
                config = SaveSyncConfig.load(metadata_dir, default_enabled=False)
            except (OSError, ValueError) as error:
                logger.warning("Could not read standalone config: %s", error)
                notice = "Could not read config.ini. " + notice
        bt.cb_limit_saves.setChecked(config.enabled)
        bt.max_saves.setValue(config.max_saves)
        bt.btn_save_config.setEnabled(metadata_dir is not None and not self._deployment_busy)
        bt.lbl_save_config.setText(notice)
        bt.lbl_save_config.setVisible(bool(notice))

    def _selected_save_sync_config(self) -> SaveSyncConfig:
        bt = self.builder_tab
        return SaveSyncConfig(enabled=bt.cb_limit_saves.isChecked(), max_saves=bt.max_saves.value())

    def _save_launcher_config(self):
        if self._deployment_busy:
            return
        bt = self.builder_tab
        metadata_dir, notice = self._save_sync_destination()
        if metadata_dir is None:
            self._load_save_sync_config()
            return
        try:
            self._selected_save_sync_config().save(metadata_dir)
        except (OSError, ValueError) as error:
            logger.warning("Could not save standalone config: %s", error)
            notice = "Could not save config.ini. Check its syntax and folder permissions."
        else:
            notice = "Config saved. " + (notice or "The launcher will read it on the next launch.")
        bt.lbl_save_config.setText(notice)
        bt.lbl_save_config.show()

    # Build & Clean actions
    def _set_action_buttons_enabled(self, enabled: bool):
        bt = self.builder_tab
        self._deployment_busy = not enabled
        bt.btn_build.setEnabled(enabled)
        bt.btn_update.setEnabled(enabled)
        bt.btn_clean_standalone.setEnabled(enabled)
        metadata_dir, _ = self._save_sync_destination() if enabled else (None, "")
        bt.btn_save_config.setEnabled(metadata_dir is not None)

    def _start_build(self):
        """Build button: clean the destination if it has content, then build from scratch."""
        self._begin_build("BUILD")

    def _start_update(self):
        """Update button: incremental build on top of a valid previous build."""
        self._begin_build("UPDATE")

    def _begin_build(self, mode: str):
        bt = self.builder_tab
        sa_path = bt.dest_edit.text().strip()
        if not sa_path:
            QMessageBox.warning(self, "Missing Destination",
                                "Choose a destination folder.")
            return

        if mode == "UPDATE":
            # Quick checks only (no manifest load on the UI thread). The worker repeats them
            # in full before it changes anything in the folder.
            ok, reason, _ = check_update_eligibility(sa_path)
            if not ok:
                QMessageBox.warning(self, "Cannot Update", format_update_refusal(reason))
                return
        else:
            try:
                has_content = Path(sa_path).is_dir() and any(Path(sa_path).iterdir())
            except OSError:
                has_content = False
            if has_content:
                recognised = (Path(sa_path) / "standalone_metadata").exists()
                prompt = f"Delete all contents and build again?\n\n{sa_path}"
                if recognised:
                    prompt += "\n\nChoose Update to apply changes without rebuilding."
                else:
                    prompt += "\n\nThis folder was not built by the plugin."
                answer = QMessageBox.question(
                    self, "Replace Destination?", prompt,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return

        profile_path = self._get_profile_path()
        profile_name = bt.profile_box.currentText()

        self._set_action_buttons_enabled(False)
        for bar in [bt.bar_clean, bt.bar_scan, bt.bar_link, bt.bar_verify]:
            bar.setValue(0)
        bt.log_area.clear()

        self._build_worker = BuildWorker(
            self.organizer, sa_path,
            use_hardlinks=bt.cb_hardlinks.isChecked(),
            profile_path=profile_path,
            profile_name=profile_name,
            messenger=self.messenger,
            mode=mode,
            save_sync_config=self._selected_save_sync_config(),
        )
        self._build_worker.progress_signal.connect(self._append_log)
        self._build_worker.clean_bar_signal.connect(bt.bar_clean.setValue)
        self._build_worker.scan_bar_signal.connect(bt.bar_scan.setValue)
        self._build_worker.link_bar_signal.connect(bt.bar_link.setValue)
        self._build_worker.verify_bar_signal.connect(bt.bar_verify.setValue)
        self._build_worker.finished_signal.connect(self._on_build_finished)
        self._build_worker.start()

    def _on_build_finished(self, success: bool, message: str):
        bt = self.builder_tab
        self._set_action_buttons_enabled(True)
        label = "Update" if getattr(self._build_worker, "mode", "BUILD") == "UPDATE" else "Build"

        # Recover last report path from build worker
        report_html = getattr(self._build_worker, '_last_report_html', '')

        self._validate_report_button()
        if success:
            if Path(bt.dest_edit.text().strip()) == self._build_worker.sa_path:
                self._load_save_sync_config()
            self._update_registry(self._build_worker.profile_name, str(self._build_worker.sa_path))
            self._refresh_standalone_list()

            if bt.cb_show_report_prompt.isChecked() and report_html:
                from ..qt_compat import QCheckBox as _QCB
                prompt = QMessageBox(self)
                prompt.setWindowTitle(f"{label} Complete")
                prompt.setText(f"{label} complete. Open the report?")
                prompt.setIcon(QMessageBox.Icon.Information)
                prompt.setStandardButtons(
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
                )
                dont_show = _QCB("Don't show again")
                prompt.setCheckBox(dont_show)
                res = prompt.exec()
                if dont_show.isChecked():
                    bt.cb_show_report_prompt.setChecked(False)
                if res == QMessageBox.StandardButton.Yes:
                    self._open_report_path(report_html)
            else:
                QMessageBox.information(self, f"{label} Complete", message)
        else:
            if "Crash log:" in message:
                QMessageBox.critical(self, f"{label} Failed — Crash", message)
            else:
                QMessageBox.warning(self, f"{label} Failed", message)
        self._append_log(message)

    def _open_build_report(self):
        dest = self.builder_tab.dest_edit.text().strip()
        path = str(Path(dest) / "standalone_metadata" / "build_report.html") if dest else ""
        self._open_report_path(path)

    def _open_report_path(self, path: str):
        if path and Path(path).exists():
            try:
                os.startfile(path)
            except Exception as e:
                logger.warning("Could not open build report: %s", e)
                QMessageBox.warning(self, "Cannot Open Report", "Open build_report.html in your browser.")
        else:
            QMessageBox.information(self, "Report Not Found",
                                   "Run a build to create a report.")


    def _start_clean(self):
        """Deletes all contents of the standalone folder without triggering a rebuild."""
        bt = self.builder_tab
        sa_path = bt.dest_edit.text().strip()
        if not sa_path:
            QMessageBox.warning(self, "Missing Destination", "Choose a destination folder.")
            return

        confirmed = QMessageBox.question(
            self,
            "Clean Destination Folder",
            f"Delete all contents of this folder?\n\n{sa_path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirmed != QMessageBox.StandardButton.Yes:
            return

        try:
            mo2_path = Path(self.organizer.basePath())
            game_path = Path(self.organizer.managedGame().gameDirectory().absolutePath())
            game_name = self.organizer.managedGame().gameName()
            mods_path = Path(self.organizer.modsPath())
            overwrite_path = Path(self.organizer.overwritePath())
        except Exception as e:
            logger.warning("Could not read MO2 information: %s", e)
            QMessageBox.critical(self, "MO2 Error", "Could not read MO2 settings. Check your instance.")
            return

        profile_name = bt.profile_box.currentText()

        self._set_action_buttons_enabled(False)
        bt.bar_clean.setValue(0)

        self._clean_worker = CleanWorker(
            sa_path, mo2_path, game_path, mods_path, overwrite_path,
            game_name, profile_name,
        )
        self._clean_worker.progress_signal.connect(self._append_log)
        self._clean_worker.bar_signal.connect(bt.bar_clean.setValue)
        self._clean_worker.finished_signal.connect(self._on_clean_finished)
        self._clean_worker.start()

    def _on_clean_finished(self, success: bool, message: str):
        self._set_action_buttons_enabled(True)
        self._validate_report_button()
        if success:
            self._load_save_sync_config()
            QMessageBox.information(self, "Clean Complete", message)
        else:
            QMessageBox.warning(self, "Clean Failed", message)
        self._append_log(message)
        self._refresh_standalone_list()

    def _append_log(self, msg: str):
        self.builder_tab.log_area.appendPlainText(msg)

    # Messenger handler (runs on UI thread)
    def _on_messenger_request(self, title: str, message: str):
        res = QMessageBox.question(
            self, title, message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        self.messenger.set_result(res == QMessageBox.StandardButton.Yes)

    # Update notification banner
    def _show_update_notification(self, new_version: str, url: str):
        self._update_url = url
        self.update_banner.setText(
            f"<b>{escape(new_version)} available</b> · Open Nexus Mods"
        )
        self.update_banner.show()

    def _open_update_url(self):
        url = getattr(self, "_update_url", NEXUS_MOD_URL)
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass

    # Registry helpers
    def _load_registry(self) -> dict:
        if _REGISTRY_FILE.exists():
            try:
                with open(_REGISTRY_FILE, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_registry(self):
        try:
            with open(_REGISTRY_FILE, "w", encoding="utf-8") as f:
                json.dump(self._registry, f, indent=4)
        except Exception as e:
            logger.warning("Registry save failed: %s", e)

    def _update_registry(self, profile_name: str, path: str):
        self._registry[profile_name] = {
            "path": str(Path(path).as_posix()),
            "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._save_registry()

    def _check_registry_for_path(self):
        name = self.builder_tab.profile_box.currentText()
        if name in self._registry:
            saved = self._registry[name].get("path", "")
            if saved:
                self.builder_tab.dest_edit.setText(saved)
                self._validate_drives()
        else:
            self.builder_tab.dest_edit.setText("")

    # Standalone Manager tab
    def _populate_standalone_list(self):
        mt = self.manager_tab
        mt.standalone_list.clear()
        for profile_name, info in self._registry.items():
            display = f"{profile_name}  [{info.get('timestamp', '')}]"
            mt.standalone_list.addItem(display)

    def _refresh_standalone_list(self):
        self._registry = self._load_registry()
        self._populate_standalone_list()

    def _on_standalone_selected(self):
        mt = self.manager_tab
        items = mt.standalone_list.selectedItems()
        if not items:
            mt.btn_open_folder.setEnabled(False)
            mt.metadata_display.clear()
            return

        mt.btn_open_folder.setEnabled(True)
        profile_name = items[0].text().split("  [")[0]
        info = self._registry.get(profile_name, {})
        path = info.get("path", "")
        metadata_file = Path(path) / "standalone_metadata" / "standalone_metadata.json" if path else None

        if metadata_file and metadata_file.exists():
            try:
                with open(metadata_file, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                html = self._render_metadata_html(meta)
                mt.metadata_display.setHtml(html)
                return
            except Exception as e:
                logger.warning("Failed to load metadata for %s: %s", profile_name, e)

        # Fallback: plain info
        mt.metadata_display.setPlainText(
            f"Profile: {profile_name}\nPath: {path}\nTimestamp: {info.get('timestamp', 'N/A')}"
        )

    def _render_metadata_html(self, meta: dict) -> str:
        """Render build metadata with clickable local file paths."""
        view = self.manager_tab.metadata_display
        c_text = theme.text_color(view)
        c_head = theme.accent(view, "success")
        c_link = theme.accent(view, "info")
        lines = [f"<html><body style='font-family:Consolas,monospace;color:{c_text};'>"]

        def _section(title, data):
            lines.append(f"<p><b style='color:{c_head}'>{escape(title)}</b></p><ul>")
            for k, v in data.items():
                value = clean_path_for_display(str(v))
                value_html = escape(value)
                value_path = Path(value)
                if value_path.is_absolute():
                    uri = escape(value_path.as_uri())
                    value_html = f"<a href='{uri}' style='color:{c_link}'>{value_html}</a>"
                lines.append(f"<li><b>{escape(k)}:</b> {value_html}</li>")
            lines.append("</ul>")

        for section_key, section_data in meta.items():
            if isinstance(section_data, dict):
                _section(section_key.replace("_", " ").title(), section_data)

        lines.append("</body></html>")
        return "".join(lines)

    def _open_standalone_folder(self):
        items = self.manager_tab.standalone_list.selectedItems()
        if not items:
            return
        profile_name = items[0].text().split("  [")[0]
        info = self._registry.get(profile_name, {})
        path = info.get("path", "")
        if path and Path(path).exists():
            try:
                os.startfile(path)
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Could not open folder: {e}")
        else:
            QMessageBox.warning(self, "Folder Not Found",
                                f"The folder '{path}' does not exist.")
