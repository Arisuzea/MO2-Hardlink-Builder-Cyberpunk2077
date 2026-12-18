import hashlib
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .path_utils import ensure_long_path
from .state_manager import hash_modlist, save_modlist_snapshot

logger = logging.getLogger(__name__)

# Schema version for the flat deployment manifest.
MANIFEST_VERSION = 3

# Overwrite is deployed at the highest priority.
OVERWRITE_MOD_NAME = "Overwrite"


class ScannerEngine:
    def __init__(self, mods_dir, overwrite_dir, profile_dir, output_dir=None):
        self.mods_dir = Path(ensure_long_path(mods_dir))
        self.overwrite_dir = Path(ensure_long_path(overwrite_dir))
        self.profile_path = Path(ensure_long_path(profile_dir))
        self.modlist_txt = self.profile_path / "modlist.txt"

        if output_dir:
            self.metadata_dir = Path(output_dir)
        else:
            raise ValueError("output_dir must be provided to ScannerEngine")

        self.metadata_dir.mkdir(parents=True, exist_ok=True)
        self.output_manifest = self.metadata_dir / "mapping_manifest.json"

        self.failed_mods: dict = {}

    def _get_active_mods(self, organizer=None):
        """
        Returns active mod names in priority order (low→high).

        If an organizer is supplied the mobase modList() API is used exclusively.
        If no organizer is supplied this raises RuntimeError("API Link Failure") —
        there is NO silent fallback to keyword guessing.
        """
        if organizer is None:
            raise RuntimeError(
                "API Link Failure: mobase organizer not provided to ScannerEngine. "
                "Cannot determine load order without the MO2 API."
            )

        try:
            mod_list = organizer.modList()
            profile = organizer.profile()
            active_mods = []

            # MO2 API uses allModsByProfilePriority to get priority ordered list
            if hasattr(mod_list, 'allModsByProfilePriority'):
                all_mods = mod_list.allModsByProfilePriority(profile)
            else:
                all_mods = mod_list.allMods()

            for name in all_mods:
                # state flag 0x02 = active
                if mod_list.state(name) & 0x02:
                    active_mods.append(name)
            logger.info("mobase API returned %d active mods.", len(active_mods))
            return active_mods
        except Exception as e:
            raise RuntimeError(f"API Link Failure: mobase modList() call failed — {e}") from e

    # Skip MO2 metadata only at the mod root, where it would collide across mods.
    _MO2_METADATA_FILES = frozenset({"meta.ini", "mo2_separator.txt"})

    def _is_mo2_metadata(self, root, folder, file_name) -> bool:
        """True if file_name is an MO2 bookkeeping file located directly in the mod root."""
        if file_name.lower() not in self._MO2_METADATA_FILES:
            return False
        return os.path.normcase(os.path.normpath(root)) == os.path.normcase(os.path.normpath(folder))

    def _scan_folder(self, folder_path, mod_name, mapping_table):
        try:
            for root, dirs, files in os.walk(folder_path):
                for file_name in files:
                    if self._is_mo2_metadata(root, folder_path, file_name):
                        continue

                    try:
                        full_source = Path(root) / file_name
                        rel_path = full_source.relative_to(folder_path)
                        target_path, is_root = self._map_target(rel_path.parts)

                        target_key = str(target_path).lower().replace("\\", "/")

                        try:
                            stat = full_source.stat()
                        except Exception:
                            stat = None

                        mapping_table[target_key] = {
                            "source": str(full_source),
                            "mod_origin": mod_name,
                            "is_root": is_root,
                            "size_bytes": stat.st_size if stat else 0,
                            "mtime": stat.st_mtime if stat else 0,
                            "preferred_path": str(target_path),
                        }
                    except (PermissionError, OSError) as e:
                        if mod_name not in self.failed_mods:
                            self.failed_mods[mod_name] = []
                        self.failed_mods[mod_name].append(f"File Access Error: {file_name} ({e})")
        except Exception as e:
            if mod_name not in self.failed_mods:
                self.failed_mods[mod_name] = []
            self.failed_mods[mod_name].append(f"Scan Error: {e}")

    def build_mapping(self, organizer=None, progress_callback=None):
        """
        Scans all active mods and writes mapping_manifest.json.
        organizer must be supplied — load order is read exclusively from the MO2 API.
        """
        active_mods = self._get_active_mods(organizer)
        mapping_table: dict = {}
        folder_states: dict = {}

        logger.info("Scanning %d mods in profile: %s", len(active_mods), self.profile_path.name)
        total = len(active_mods)

        for i, mod_name in enumerate(active_mods):
            mod_folder = self.mods_dir / mod_name
            if mod_folder.exists():
                try:
                    folder_states[mod_name] = mod_folder.stat().st_mtime
                except Exception:
                    folder_states[mod_name] = 0

                self._scan_folder(mod_folder, mod_name, mapping_table)

            if progress_callback:
                progress_callback(int(((i + 1) / total) * 100))

        if self.overwrite_dir.exists():
            logger.info("Scanning Overwrite folder (Ghost Mods)...")
            self._scan_folder(self.overwrite_dir, "Overwrite", mapping_table)

        output_data = {
            "version": MANIFEST_VERSION,
            "mapping": mapping_table,
            "scan_failures": self.failed_mods,
            "folder_states": folder_states,
        }

        with open(self.output_manifest, "w", encoding="utf-8") as f:
            json.dump(output_data, f, indent=4)

        save_modlist_snapshot(self.modlist_txt, self.metadata_dir / "modlist_reference.txt")

        logger.info("Manifest & Metadata saved to: %s", self.metadata_dir)

    @staticmethod
    def scan_base_game(game_path):
        """
        Scans the base game directory for executables, DLLs, vanilla Data/ assets,
        and root-level files. Skips mods/ and _commonredist/ subdirectories only;
        no file is filtered by name or extension.
        Returns a dict mapping rel_path -> {source, size_bytes, mtime}.
        """
        game_path = Path(ensure_long_path(game_path))
        if not game_path.exists():
            logger.warning("Base game path does not exist: %s", game_path)
            return {}

        excluded_dirs = {"mods", "_commonredist"}
        base_mapping: dict = {}

        logger.info("Scanning base game directory: %s", game_path)

        try:
            for item in game_path.iterdir():
                lower_name = item.name.lower()

                if item.is_dir() and lower_name in excluded_dirs:
                    continue

                if item.is_file():
                    try:
                        stat = item.stat()
                        base_mapping[item.name] = {
                            "source": str(item),
                            "size_bytes": stat.st_size,
                            "mtime": stat.st_mtime,
                        }
                    except (PermissionError, OSError) as e:
                        logger.warning("Cannot stat base game file %s: %s", item.name, e)

                elif item.is_dir() and lower_name not in excluded_dirs:
                    # Recurse into subdirs (e.g. Data/, DotNetRuntime)
                    for sub_item in item.rglob("*"):
                        if not sub_item.is_file():
                            continue
                        try:
                            rel = sub_item.relative_to(game_path)
                            stat = sub_item.stat()
                            base_mapping[str(rel)] = {
                                "source": str(sub_item),
                                "size_bytes": stat.st_size,
                                "mtime": stat.st_mtime,
                            }
                        except (PermissionError, OSError) as e:
                            logger.warning("Cannot stat base game file %s: %s", sub_item, e)
        except Exception as e:
            logger.error("Base game scan failed: %s", e)

        logger.info("Base game scan complete: %d files found.", len(base_mapping))
        return base_mapping

    # Compare folder and meta.ini timestamps, file counts, and fingerprints before reusing a mod's scan.

    @staticmethod
    def _map_target(parts):
        """Maps a path inside a mod folder (tuple of parts) to (target_path, is_root)."""
        first = parts[0].lower()
        if first == "root" and len(parts) > 1:
            return Path(*parts[1:]), True
        if first == "data":
            return Path(*parts), False
        return Path("Data", *parts), False

    @staticmethod
    def _folder_mtimes(mod_folder: Path) -> tuple:
        """Returns (root_mtime, meta_mtime); 0.0 for anything that cannot be read."""
        try:
            root_mtime = os.stat(mod_folder).st_mtime
        except OSError:
            root_mtime = 0.0
        try:
            meta_mtime = os.stat(mod_folder / "meta.ini").st_mtime
        except OSError:
            meta_mtime = 0.0
        return root_mtime, meta_mtime

    def _collect_mod_files(self, mod_folder: Path) -> dict:
        """
        Walks mod_folder with os.scandir and returns the Layer A files map:
            {target_key: {size_bytes, mtime, source, preferred_path, is_root}}
        MO2 bookkeeping files in the mod root are skipped. Symlinked and junction folders
        are not followed (same as os.walk). Unreadable folders are logged and skipped.
        """
        files_map: dict = {}
        stack = [(str(mod_folder), ())]
        while stack:
            dir_path, rel_parts = stack.pop()
            try:
                it = os.scandir(dir_path)
            except OSError as e:
                logger.warning("Cannot list folder %s: %s", dir_path, e)
                continue
            with it:
                for entry in it:
                    try:
                        if entry.is_dir():
                            is_link = entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()
                            if not is_link:
                                stack.append((entry.path, rel_parts + (entry.name,)))
                            continue
                    except OSError:
                        pass
                    if not rel_parts and entry.name.lower() in self._MO2_METADATA_FILES:
                        continue
                    try:
                        st = entry.stat()
                        size_b, mtime = st.st_size, st.st_mtime
                    except OSError as e:
                        logger.warning("Cannot stat %s: %s", entry.path, e)
                        size_b, mtime = 0, 0.0
                    target_path, is_root = self._map_target(rel_parts + (entry.name,))
                    files_map[str(target_path).lower().replace("\\", "/")] = {
                        "size_bytes":     size_b,
                        "mtime":          mtime,
                        "source":         entry.path,
                        "preferred_path": str(target_path),
                        "is_root":        is_root,
                    }
        return files_map

    @staticmethod
    def _fingerprint(files_map: dict) -> str:
        """SHA-256 of the sorted "target_key|mtime|size" lines of a files map."""
        entries = sorted(
            f"{k}|{v.get('mtime', 0):.3f}|{v.get('size_bytes', 0)}"
            for k, v in files_map.items()
        )
        return hashlib.sha256("\n".join(entries).encode()).hexdigest()

    def _gate2_change_reason(self, layer_a_entry: dict, files_map: dict, mtimes: tuple):
        """
        Gate 2: compares the current state of a mod with its previous Layer A entry.
        Returns a short reason string if the mod is considered changed, else None.
        """
        root_mtime, meta_mtime = mtimes
        if abs(root_mtime - layer_a_entry.get("root_mtime", 0)) > 0.01:
            return "root folder mtime"
        if abs(meta_mtime - layer_a_entry.get("meta_mtime", 0)) > 0.01:
            return "meta.ini mtime"
        if len(files_map) != layer_a_entry.get("file_count", -1):
            return "file count"
        if self._fingerprint(files_map) != layer_a_entry.get("file_fingerprint", ""):
            return "file fingerprint"
        return None

    def _gate3_scan_mod(self, mod_name: str, mod_folder: Path,
                        files_map: dict = None, mtimes: tuple = None) -> dict:
        """
        Gate 3: builds a Layer A entry for a mod:
          {files, root_mtime, meta_mtime, file_count, file_fingerprint}
        Reuses the files map and folder mtimes already collected by Gate 2 when given.
        Folder mtimes are read before the walk, so a change during the walk is caught as
        a change on the next build.
        """
        if mtimes is None:
            mtimes = self._folder_mtimes(mod_folder)
        if files_map is None:
            files_map = self._collect_mod_files(mod_folder)
        return {
            "files":            files_map,
            "root_mtime":       mtimes[0],
            "meta_mtime":       mtimes[1],
            "file_count":       len(files_map),
            "file_fingerprint": self._fingerprint(files_map),
        }

    # Keys written by older versions of the Layer A entry; dropped when an entry is reused.
    _LEGACY_ENTRY_KEYS = ("dir_index", "dir_index_version")

    def build_layered_manifest(
        self,
        organizer=None,
        prev_manifest=None,
        progress_callback=None,
        max_workers: int = 4,
    ):
        """
        Builds a LayeredManifest (Layer A + B) in RAM.

        Every active mod is checked by Gate 2 (folder mtimes + per-file fingerprint).
        Unchanged mods reuse their previous Layer A entry; changed mods get a fresh entry.
        The names of changed mods are stored in manifest.changed_mods so that
        compute_action_queue() re-hardlinks every path they win. Overwrite is always
        treated as changed. Layer B is always recomputed from Layer A in RAM.

        Does NOT write to disk — caller is responsible for calling manifest.save().

        Args:
            organizer:         MO2 IOrganizer (required for load order).
            prev_manifest:     LayeredManifest from the previous build (or None for fresh).
                               If None — every mod is treated as changed.
            progress_callback: Optional callable(pct: int).
            max_workers:       Thread count for the parallel Gate 2 walk.

        Raises:
            RuntimeError: If the load order cannot be determined from the MO2 API.
        """
        from ..state import LayeredManifest

        t_total_start = time.perf_counter()

        active_mods = self._get_active_mods(organizer)
        # Append Overwrite to the load order so it wins file conflicts.
        load_order = list(active_mods)
        overwrite_present = self.overwrite_dir.exists()
        if overwrite_present:
            load_order.append(OVERWRITE_MOD_NAME)

        # Log load-order changes using the modlist hash.
        t_gate1_start = time.perf_counter()
        current_modlist_hash = hash_modlist(self.modlist_txt)
        prev_modlist_hash = ""
        if prev_manifest is not None:
            prev_modlist_hash = prev_manifest.mod_index.get(
                "__meta__", {}
            ).get("modlist_hash", "")
        t_gate1_end = time.perf_counter()
        if current_modlist_hash != prev_modlist_hash:
            logger.info("Gate1 HIT: modlist.txt hash changed. [%.3fs]", t_gate1_end - t_gate1_start)
        else:
            logger.info("Gate1 PASS: modlist.txt unchanged. [%.3fs]", t_gate1_end - t_gate1_start)

        # Build new Layer A (mod_index)
        new_manifest = LayeredManifest()

        # Preserve meta hash in a pseudo-entry so we can compare on next run
        new_manifest.mod_index["__meta__"] = {
            "modlist_hash": current_modlist_hash,
            "files": {},
            "root_mtime": 0.0,
            "meta_mtime": 0.0,
            "file_count": 0,
        }

        mods_to_check = [
            (mod_name, self.mods_dir / mod_name)
            for mod_name in active_mods
            if (self.mods_dir / mod_name).exists()
        ]
        changed_mods: dict = {}  # mod_name -> reason
        clean_count = 0

        def _evaluate(item):
            mod_name, mod_folder = item
            mtimes = self._folder_mtimes(mod_folder)
            files_map = self._collect_mod_files(mod_folder)
            prev_entry = prev_manifest.mod_index.get(mod_name) if prev_manifest is not None else None
            if prev_entry is None:
                reason = "fresh build" if prev_manifest is None else "new mod"
            else:
                reason = self._gate2_change_reason(prev_entry, files_map, mtimes)
            if reason is None:
                clean_entry = {k: v for k, v in prev_entry.items() if k not in self._LEGACY_ENTRY_KEYS}
                return mod_name, None, clean_entry
            return mod_name, reason, self._gate3_scan_mod(mod_name, mod_folder, files_map, mtimes)

        # Scan and compare active mods in parallel.
        t_gate2_start = time.perf_counter()
        total = max(len(mods_to_check), 1)
        completed = 0
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {executor.submit(_evaluate, item): item for item in mods_to_check}
            for future in as_completed(futures):
                mod_name = futures[future][0]
                try:
                    _name, reason, entry = future.result()
                except Exception as e:
                    # Keep the previous entry so the mod's files are not mass-deleted.
                    logger.error("Gate2 scan failed for %s: %s", mod_name, e)
                    reason = None
                    entry = prev_manifest.mod_index.get(mod_name) if prev_manifest is not None else None
                if entry is not None:
                    new_manifest.mod_index[mod_name] = entry
                    if reason is None:
                        clean_count += 1
                    else:
                        changed_mods[mod_name] = reason

                completed += 1
                if progress_callback:
                    progress_callback(int((completed / total) * 80))  # 0–80% = scan
        t_gate2_end = time.perf_counter()

        # Rescan Overwrite because game tools can change it between builds.
        if overwrite_present:
            logger.info("Scanning Overwrite folder (Ghost Mods)...")
            ow_entry = self._gate3_scan_mod(OVERWRITE_MOD_NAME, self.overwrite_dir)
            new_manifest.mod_index[OVERWRITE_MOD_NAME] = ow_entry
            changed_mods[OVERWRITE_MOD_NAME] = "always rescanned"

        logger.info(
            "Gate2 complete: %d changed / %d unchanged. [%.3fs]",
            len(changed_mods), clean_count, t_gate2_end - t_gate2_start,
        )
        if prev_manifest is not None:
            for mod_name, reason in list(changed_mods.items())[:50]:
                logger.info("  changed: %s (%s)", mod_name, reason)
            if len(changed_mods) > 50:
                logger.info("  ... and %d more changed mod(s).", len(changed_mods) - 50)

        new_manifest.changed_mods = set(changed_mods)

        # Layer B: recomputed from Layer A in RAM (no filesystem access)
        t_layer_b_start = time.perf_counter()
        new_manifest.full_recompute_layer_b(load_order)
        t_layer_b_end = time.perf_counter()
        logger.info("Layer B rebuild complete. [%.3fs]", t_layer_b_end - t_layer_b_start)

        if progress_callback:
            progress_callback(95)

        # Persist modlist snapshot for reference (non-critical)
        save_modlist_snapshot(self.modlist_txt, self.metadata_dir / "modlist_reference.txt")

        if progress_callback:
            progress_callback(100)

        t_total_end = time.perf_counter()
        logger.info(
            "build_layered_manifest complete: %d mods, %d virtual paths, %d changed. "
            "Total [%.3fs] | Gate1 [%.3fs] | Gate2+3 [%.3fs] | LayerB [%.3fs]",
            len(new_manifest.mod_index) - 1,  # subtract __meta__
            len(new_manifest.path_owners),
            len(changed_mods),
            t_total_end - t_total_start,
            t_gate1_end - t_gate1_start,
            t_gate2_end - t_gate2_start,
            t_layer_b_end - t_layer_b_start,
        )
        return new_manifest
