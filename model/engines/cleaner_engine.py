import json
import logging
import os
import re
import shutil
import stat
from pathlib import Path

from .harvest_filter import HarvestFilter
from .path_utils import clean_path_for_display, ensure_long_path

logger = logging.getLogger(__name__)
audit_logger = logging.getLogger("hardlink_audit")

# The launcher records session state and backs up files before injection.
WRAPPER_STATE_FILE = "_wrapper_state.json"
WRAPPER_BACKUP_GLOB = "*.bak_standalone"


def _documents_dir() -> Path:
    """
    The Documents folder exactly as the launcher resolves it
    (Environment.SpecialFolder.MyDocuments). Unlike ``~/Documents`` it follows folder
    redirection (OneDrive, a relocated Documents folder).
    """
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                            ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

            folderid_documents = _GUID(
                0xFDD39AD0, 0x238F, 0x46AF,
                (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7),
            )
            out = ctypes.c_void_p()
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(folderid_documents), 0, None, ctypes.byref(out))
            try:
                if hr == 0 and out.value:
                    return Path(ctypes.wstring_at(out.value))
            finally:
                ctypes.windll.ole32.CoTaskMemFree(out)
        except Exception as e:  # fall through to the conventional location
            logger.debug("SHGetKnownFolderPath failed: %s", e)
    return Path(os.path.expanduser("~/Documents"))


class CleanerEngine:
    def __init__(self, sa_path, mo2_path, steam_path=None,
                 docs_name="Skyrim Special Edition", appdata_name="Skyrim Special Edition",
                 mods_path=None, overwrite_path=None,
                 harvest_filter=None):
        # Exclusion rules for the harvest pass; loaded from harvest_filters.txt on first use
        # when not supplied by the caller.
        self._harvest_filter = harvest_filter
        self.sa_path =Path(ensure_long_path(Path(sa_path).resolve()))
        self.mo2_path = Path(ensure_long_path(Path(mo2_path).resolve()))
        self.steam_path = Path(ensure_long_path(Path(steam_path).resolve())) if steam_path else None
        self.mods_path = Path(ensure_long_path(Path(mods_path).resolve())) if mods_path else None
        self.overwrite_path = Path(ensure_long_path(Path(overwrite_path).resolve())) if overwrite_path else None
        self.win_docs = _documents_dir() / "My Games" / docs_name
        self.win_appdata = Path(ensure_long_path(os.environ["LOCALAPPDATA"])) / appdata_name

    def is_inside(self, child, parent) -> bool:
        try:
            child_p = Path(child).resolve()
            parent_p = Path(parent).resolve()
            return parent_p in child_p.parents or child_p == parent_p
        except Exception:
            return False

    def check_safety(self) -> tuple:
        """Returns (bool, message). False = blocked."""
        if self.is_inside(self.sa_path, self.mo2_path):
            return False, "Choose a destination outside the MO2 folder."
        if self.is_inside(self.mo2_path, self.sa_path):
            return False, "Choose a folder that does not contain MO2."

        if self.mods_path and self.is_inside(self.sa_path, self.mods_path):
            return False, "Choose a destination outside the Mods folder."
        if self.mods_path and self.is_inside(self.mods_path, self.sa_path):
            return False, "Choose a folder that does not contain Mods."
        if self.overwrite_path and self.is_inside(self.sa_path, self.overwrite_path):
            return False, "Choose a destination outside Overwrite."
        if self.overwrite_path and self.is_inside(self.overwrite_path, self.sa_path):
            return False, "Choose a folder that does not contain Overwrite."

        if self.steam_path:
            if self.is_inside(self.sa_path, self.steam_path):
                return False, "Choose a destination outside the original game folder."
            if self.is_inside(self.steam_path, self.sa_path):
                return False, "Choose a folder that does not contain the original game."

        standalone_markers = ["standalone_metadata"]
        is_standalone = any((self.sa_path / m).exists() for m in standalone_markers)

        if (self.sa_path / ".mo2_protected").exists():
            return False, "Unlink this protected folder in the Updater first."

        if not is_standalone:
            steam_indicators = ["steam.exe", "Steam.dll", "steam_api64.dll"]
            if any((self.sa_path / s).exists() for s in steam_indicators):
                return False, "This folder contains Steam files. Choose another destination."

        return True, "Safe"

    def pending_wrapper_recovery(self) -> list:
        """
        Returns what proves that the launcher has an unfinished session (empty list = none):
          - the recovery state file in the standalone root (a session is running, was killed,
            or a save failed to sync), and
          - .bak_standalone backups left in Documents / Documents\\Saves / AppData.
        Wiping the standalone folder while any of these exists deletes the state that the
        launcher needs to restore settings and sync saves, and orphans what it refers to.
        """
        items = []
        state = self.sa_path / WRAPPER_STATE_FILE
        try:
            if state.is_file():
                items.append(f"{clean_path_for_display(state)}  ({self._wrapper_state_label(state)})")
        except OSError as e:
            logger.warning("Could not inspect %s: %s", state, e)

        scans = (
            (self.win_docs, False),
            (self.win_docs / "Saves", True),
            (self.win_appdata, False),
        )
        for base, recursive in scans:
            try:
                if base.is_dir():
                    found = base.rglob(WRAPPER_BACKUP_GLOB) if recursive else base.glob(WRAPPER_BACKUP_GLOB)
                    items.extend(clean_path_for_display(p) for p in sorted(found))
            except OSError as e:
                logger.warning("Could not scan %s for launcher backups: %s", base, e)
        return items

    @staticmethod
    def _wrapper_state_label(state_file: Path) -> str:
        try:
            text = state_file.read_text(encoding="utf-8-sig", errors="ignore")
        except OSError:
            return "state unreadable"
        m = re.search(r'"state"\s*:\s*"([^"]*)"', text)
        return f"state: {m.group(1)}" if m else "state unreadable"

    @staticmethod
    def format_pending_recovery(items) -> str:
        """User-facing explanation for a refused clean / full rebuild."""
        logger.warning("Launcher recovery is pending: %s", " | ".join(items))
        return ("The last game session needs recovery.\n\n"
                "Close the game, run the standalone launcher once, then try again. "
                "If it cannot start, check wrapper.log.")

    def total_cleanup(self, progress_callback=None) -> dict:
        """
        Full cleanup of standalone directory.
        Returns {"status": "SKIPPED"|"FINISHED"|"PARTIAL_FAILURE"|"BLOCKED", "errors": []}.
        BLOCKED means nothing was deleted because the launcher has an unfinished session;
        "errors" then lists the state/backup files that prove it.
        Every deletion is logged; errors are never silently swallowed.
        """
        pending = self.pending_wrapper_recovery()
        if pending:
            logger.warning("Cleanup refused: unfinished launcher session (%d item(s)).", len(pending))
            return {"status": "BLOCKED", "errors": pending}

        logger.info("Cleaning standalone directory: %s", self.sa_path)
        errors = []

        try:
            items = list(self.sa_path.iterdir())
        except Exception as e:
            logger.error("Could not list directory: %s", e)
            return {"status": "PARTIAL_FAILURE", "errors": [f"Root Directory: {e}"]}

        total = len(items)
        if total == 0:
            logger.info("Folder already empty — skipping cleanup.")
            if progress_callback:
                progress_callback(100)
            return {"status": "SKIPPED", "errors": []}

        for i, item in enumerate(items):
            try:
                if item.is_symlink() or os.path.islink(item) or self._is_junction(item):
                    item.unlink()
                    logger.debug("Removed junction/symlink: %s", item.name)
                elif item.is_dir():
                    shutil.rmtree(item, onerror=self._handle_remove_readonly)
                    logger.debug("Removed directory: %s", item.name)
                else:
                    try:
                        item.unlink()
                    except PermissionError:
                        os.chmod(item, stat.S_IWRITE)
                        item.unlink()
                    logger.debug("Removed file: %s", item.name)
            except Exception as e:
                err_msg = f"{item.name}: {e}"
                logger.error("Cleanup failed: %s", err_msg)
                errors.append(err_msg)

            if progress_callback:
                progress_callback(int(((i + 1) / total) * 85))

        # Remove hidden bridge folder if leftover
        bridge_folder = self.sa_path / "standalone_bridge"
        if bridge_folder.exists() and bridge_folder.is_dir():
            logger.info("Removing legacy bridge folder: %s", bridge_folder.name)
            try:
                shutil.rmtree(bridge_folder, onerror=self._handle_remove_readonly)
            except Exception as e:
                logger.error("Could not remove standalone_bridge: %s", e)
                errors.append(f"standalone_bridge: {e}")

        if progress_callback:
            progress_callback(100)

        if errors:
            logger.warning("Cleanup finished with %d locked/inaccessible items.", len(errors))
            return {"status": "PARTIAL_FAILURE", "errors": errors}

        logger.info("Cleanup complete.")
        return {"status": "FINISHED", "errors": []}

    def harvest_generated_files(self, manifest_path, *, base_paths=()) -> dict:
        """Merge game-generated files into the MO2 generated-files mod before cleanup.

        Skip hardlinks, known base and mod paths, and entries excluded by the harvest filter.
        Base and manifest paths also identify deployed files that were copied.
        """
        if self.mods_path is None or not self.mods_path.exists():
            logger.warning(
                "harvest_generated_files: mods_path absent (%s) — skipping harvest.",
                self.mods_path,
            )
            return {"harvested": 0}

        # Exclude deployed files by path because copies have no shared inode.
        manifest_paths = {str(path).lower().replace("\\", "/") for path in base_paths}
        manifest_path_obj = Path(manifest_path)
        if manifest_path_obj.exists():
            try:
                with open(manifest_path_obj, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                mapping = raw.get("mapping", raw) if isinstance(raw, dict) else raw
                for rel_key in mapping.keys():
                    manifest_paths.add(rel_key.lower().replace("\\", "/"))
            except Exception as e:
                logger.warning("harvest_generated_files: failed to load manifest: %s", e)
        else:
            logger.info(
                "harvest_generated_files: manifest not found — link count gate only (no secondary gate)."
            )

        harvest_filter = self._harvest_filter
        if harvest_filter is None:
            harvest_filter = HarvestFilter.load()
        filtered_files = 0
        pruned_dirs = 0

        # Walk standalone and classify files
        harvest_list = []  # list of (full_path: Path, rel_path: Path)
        for root, dirs, files in os.walk(self.sa_path):
            root_path = Path(root)
            try:
                root_rel = root_path.relative_to(self.sa_path)
            except ValueError:
                continue

            root_rel_str = "/".join(root_rel.parts)  # "" at the standalone root

            # Prune excluded folders before recursion
            kept_dirs = []
            for d in dirs:
                if harvest_filter.is_excluded(f"{root_rel_str}/{d}" if root_rel_str else d, is_dir=True):
                    pruned_dirs += 1
                else:
                    kept_dirs.append(d)
            dirs[:] = kept_dirs

            for file_name in files:
                rel_str = f"{root_rel_str}/{file_name}" if root_rel_str else file_name
                if harvest_filter.is_excluded(rel_str, is_dir=False):
                    filtered_files += 1
                    continue

                full_path = root_path / file_name
                try:
                    rel_path = full_path.relative_to(self.sa_path)
                except ValueError:
                    continue

                # A link count above one identifies a hardlinked file.
                try:
                    if full_path.stat().st_nlink > 1:
                        continue  # builder-deployed hardlink — never harvest
                except OSError:
                    pass  # stat failed — fall through to secondary check

                rel_key = str(rel_path).lower().replace("\\", "/")
                if rel_key in manifest_paths:
                    continue  # builder-deployed via copy — skip

                harvest_list.append((full_path, rel_path))

        logger.info(
            "harvest_generated_files: filter excluded %d file(s) and %d folder(s).",
            filtered_files, pruned_dirs,
        )

        if not harvest_list:
            logger.info("harvest_generated_files: no generated files detected.")
            return {"harvested": 0, "filtered": filtered_files}

        mod_root = self.mods_path / "standalone_generated_files"
        harvested = 0

        for full_path, rel_path in harvest_list:
            parts = rel_path.parts
            if parts and parts[0].lower() == "data":
                # Data/ subdir → strip "Data/" prefix (MO2 mod root convention)
                dest_rel = Path(*parts[1:]) if len(parts) > 1 else Path(full_path.name)
                dest = mod_root / dest_rel
            else:
                # Standalone root or non-Data subdir → under root/
                dest = mod_root / "root" / rel_path

            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(
                    str(ensure_long_path(full_path)),
                    str(ensure_long_path(dest)),
                )
                audit_logger.info(
                    "HARVEST | %s → %s", rel_path, dest.relative_to(self.mods_path)
                )
                harvested += 1
            except Exception as e:
                logger.warning(
                    "harvest_generated_files: copy failed for %s: %s", rel_path, e
                )

        logger.info(
            "Harvest complete: %d file(s) → standalone_generated_files.", harvested
        )
        return {"harvested": harvested, "filtered": filtered_files}

    def _is_junction(self, path) -> bool:
        try:
            if os.name != "nt":
                return False
            return bool(os.path.islink(path) or (os.stat(path).st_file_attributes & 0x400))
        except Exception:
            return False

    def _handle_remove_readonly(self, func, path, excinfo):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except Exception as e:
            if os.path.isdir(path):
                try:
                    os.rmdir(path)
                except Exception:
                    raise e
            else:
                raise e
