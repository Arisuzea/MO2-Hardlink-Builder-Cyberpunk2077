"""Deploy and Restore engine for direct-to-game-root Cyberpunk 2077 deployment."""

import difflib
import hashlib
import itertools
import os
import shutil
import stat as stat_module
from datetime import datetime
from pathlib import Path

from ..state import (
    InstanceLock,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    load_state,
    now_iso,
    read_json,
    save_state,
)
from .baseline import (
    BASELINE_FILE,
    baseline_exists,
    baseline_stale_reason,
    capture_baseline,
    load_baseline,
    move_collision_safe,
    scan_game_tree,
    write_baseline,
)
from .diagnostics import filesystem_name, free_bytes, running_processes, same_volume
from .harvest_filter import DEFAULT_FILTER_PATH, HarvestFilter
from .path_utils import ensure_long_path, is_same_file, normalize_key
from .restore_engine import (
    RestoreEngine,
    copy_target_modified,
    identity_matches,
    make_writable,
    move_path,
    remove_file,
    sha256_file,
)
from .scanner import GENERATED_MODLIST, is_separator_name, link_method_for_key, scan_profile

PLUGIN_VERSION = "6.5.0"
SCHEMA_VERSION = 1
ONE_GIB = 1024 * 1024 * 1024
MAX_DIFF_BYTES = 1024 * 1024
MAX_DIFF_CHARS = 6000
_TMP_COUNTER = itertools.count(1)


def _stat_sig(path):
    try:
        st = os.stat(ensure_long_path(path))
        return (int(st.st_size), int(st.st_mtime_ns))
    except OSError:
        return None


def _within(path, parent) -> bool:
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except (OSError, ValueError):
        return False


class DeploymentEngine:
    def __init__(
        self,
        mods_dir,
        overwrite_dir,
        profile_dir,
        profile_name,
        game_root,
        game_executable,
        state_dir,
        active_mods=None,
        settings=None,
        harvest_filter_path=None,
        log=None,
    ):
        self.mods_dir = Path(mods_dir)
        self.overwrite_dir = Path(overwrite_dir)
        self.profile_dir = Path(profile_dir)
        self.profile_name = profile_name
        self.game_root = Path(game_root)
        self.game_executable = str(game_executable).replace("\\", "/")
        self.state_dir = Path(state_dir)
        self.active_mods = list(active_mods or [])
        self.settings = dict(settings or {})
        self.harvest_filter_path = Path(harvest_filter_path) if harvest_filter_path else DEFAULT_FILTER_PATH
        self.log = log or (lambda _message: None)
        self._process_cache = None

    # ---------- small helpers ----------

    def _harvest_filter(self):
        return HarvestFilter.load(self.harvest_filter_path)

    def _baseline_file_keys(self):
        path = self.state_dir / BASELINE_FILE
        try:
            st = path.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return set()
        cached = getattr(self, "_baseline_keys_cache", None)
        if cached and cached[0] == sig:
            return cached[1]
        data = load_baseline(self.state_dir)
        keys = set((data or {}).get("files") or {})
        self._baseline_keys_cache = (sig, keys)
        return keys

    def _has_backup(self, key, backups):
        binfo = (backups or {}).get(key)
        if not isinstance(binfo, dict):
            return False
        backup_rel = binfo.get("backupPath") or f"backups/{key}"
        return (self.state_dir / backup_rel).is_file()

    def _files_identical(self, source, target):
        source = Path(source)
        target = Path(target)
        try:
            if not source.is_file() or not target.is_file():
                return False
            if source.stat().st_size != target.stat().st_size:
                return False
            return sha256_file(source) == sha256_file(target)
        except OSError:
            return False

    def _game_exe_path(self) -> Path:
        return self.game_root / self.game_executable

    def _modlist_hash(self):
        path = self.profile_dir / "modlist.txt"
        if not path.is_file():
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _game_fingerprint(self):
        exe = self._game_exe_path()
        try:
            st = exe.stat()
            return {"exeSize": st.st_size, "exeMtimeNs": st.st_mtime_ns}
        except OSError:
            return {"exeSize": 0, "exeMtimeNs": 0}

    def _running(self):
        if self._process_cache is None:
            self._process_cache = running_processes()
        return self._process_cache

    def _redmod_mods(self):
        found = []
        for name in self.active_mods:
            folder = self.mods_dir / name
            if folder.is_dir() and (folder / "info.json").is_file():
                found.append(name)
        return found

    def _ordered_archive_names(self, entries: dict):
        reverse = bool(self.settings.get("reverse_archive_load_order", True))
        rows = [
            (int(info.get("priority", 0)), info["preferredPath"], info["mod"])
            for key, info in entries.items()
            if key.startswith("archive/pc/mod/") and key.endswith(".archive")
        ]
        overwrite_priority = len(self.active_mods)
        if reverse:
            rows.sort(key=lambda r: (-r[0], r[1].lower()))
        else:
            rows.sort(key=lambda r: (0 if r[2] == "Overwrite" else 1, r[0], r[1].lower()))
        names = []
        seen = set()
        for _priority, preferred, _mod in rows:
            name = Path(preferred).name
            low = name.lower()
            if low in seen:
                continue
            seen.add(low)
            names.append(name)
        return names

    @staticmethod
    def _generated_content(names) -> str:
        if not names:
            return ""
        return "\r\n".join(names) + "\r\n"

    def _find_modlist_mod_source(self):
        winner = None
        for name in self.active_mods:
            if is_separator_name(name):
                continue
            folder = self.mods_dir / name
            if not folder.is_dir():
                continue
            for candidate in (folder / GENERATED_MODLIST, folder / "root" / GENERATED_MODLIST):
                if candidate.is_file():
                    winner = (name, candidate)
                    break
        return winner

    def _generated_spec(self, entries: dict, manifest=None):
        overwrite_path = self.overwrite_dir / GENERATED_MODLIST
        mod_source = self._find_modlist_mod_source()
        names = None
        if mod_source:
            mod_name, path = mod_source
            try:
                data = path.read_bytes()
            except OSError as exc:
                raise RuntimeError(f"Archive modlist source is unreadable: {path}: {exc}") from exc
            origin = "mod"
            origin_path = str(path)
            origin_mod = mod_name
        elif overwrite_path.is_file():
            prev = ((manifest or {}).get("generated") or {}).get(GENERATED_MODLIST)
            try:
                ow_bytes = overwrite_path.read_bytes()
            except OSError as exc:
                raise RuntimeError(f"Overwrite archive modlist is unreadable: {overwrite_path}: {exc}") from exc
            ow_sha = hashlib.sha256(ow_bytes).hexdigest()
            plugin_mirror = bool(
                prev and prev.get("origin") == "generated" and prev.get("sha256") == ow_sha
            )
            if plugin_mirror:
                names = self._ordered_archive_names(entries)
                if not names:
                    return None
                data = self._generated_content(names).encode("utf-8")
                origin = "generated"
                origin_path = None
                origin_mod = None
            else:
                data = ow_bytes
                origin = "overwrite"
                origin_path = str(overwrite_path)
                origin_mod = "Overwrite"
        else:
            names = self._ordered_archive_names(entries)
            if not names:
                return None
            data = self._generated_content(names).encode("utf-8")
            origin = "generated"
            origin_path = None
            origin_mod = None
        spec = {
            "method": "copy",
            "origin": origin,
            "originPath": origin_path,
            "originMod": origin_mod,
            "source": str(overwrite_path),
            "preferredPath": GENERATED_MODLIST,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        }
        if names is not None:
            spec["names"] = names
        return spec

    def _generated_bytes(self, spec: dict) -> bytes:
        if spec.get("origin") == "generated" or spec.get("names") is not None:
            return self._generated_content(spec.get("names") or []).encode("utf-8")
        path = Path(spec.get("originPath") or spec.get("source"))
        return path.read_bytes()

    def _modlist_metadata(self, spec, entries) -> dict:
        if not spec:
            return {
                "origin": "none", "source": "none", "display": "none",
                "warnings": [], "missingArchives": [], "staleArchives": [],
                "originMod": None, "originPath": None,
            }
        origin = spec.get("origin", "generated")
        origin_path = spec.get("originPath")
        if origin == "mod":
            display = f"mod: {spec.get('originMod') or ''} ({origin_path})"
        elif origin == "overwrite":
            display = f"overwrite: {origin_path}"
        else:
            display = "auto-generated from active archives"
        warnings = []
        try:
            data = self._generated_bytes(spec)
        except OSError:
            data = b""
        lines = [
            line.strip() for line in data.decode("utf-8", errors="replace").splitlines()
            if line.strip() and not line.strip().startswith(("//", ";"))
        ]
        listed = {Path(line).name.lower() for line in lines if line.lower().endswith(".archive")}
        active = {
            Path(key).name.lower() for key in entries
            if key.startswith("archive/pc/mod/") and key.endswith(".archive")
        }
        missing = []
        stale = []
        if origin != "generated":
            missing = sorted(active - listed)
            stale = sorted(listed - active)
        if origin == "mod":
            overwrite_path = self.overwrite_dir / GENERATED_MODLIST
            if overwrite_path.is_file():
                try:
                    if sha256_file(overwrite_path) != spec.get("sha256"):
                        warnings.append(
                            "Winning mod archive modlist shadows a differing "
                            f"overwrite archive modlist: {overwrite_path}"
                        )
                except OSError:
                    pass
        return {
            "origin": origin,
            "originMod": spec.get("originMod"),
            "originPath": origin_path,
            "source": origin_path or "generated",
            "display": display,
            "warnings": warnings,
            "missingArchives": missing,
            "staleArchives": stale,
        }

    def _preflight_blockers(self, stats=None, backups=None, generated=None):
        blockers = []
        if not self.game_root.is_dir():
            blockers.append(f"Game root does not exist: {self.game_root}")
        if not self._game_exe_path().is_file():
            blockers.append(f"Game executable not found: {self._game_exe_path()}")
        if not self.mods_dir.is_dir():
            blockers.append(f"Mods directory does not exist: {self.mods_dir}")
        if not self.profile_dir.is_dir():
            blockers.append(f"Profile directory does not exist: {self.profile_dir}")
        if self.mods_dir.is_dir() and self.game_root.is_dir() and not same_volume([self.mods_dir, self.game_root]):
            blockers.append("Mods and game root are not on the same volume; NTFS hardlinks are impossible.")
        fs = filesystem_name(self.game_root) if self.game_root.is_dir() else ""
        if fs and fs.lower() != "ntfs":
            blockers.append(f"Game volume filesystem is {fs}; NTFS is required for hardlinks.")
        procs = self._running()
        if procs:
            blockers.append("Running process blocks deployment: " + ", ".join(procs))
        redmods = self._redmod_mods()
        if redmods:
            blockers.append(f"Active REDmod mods are not supported in Phase 1: {len(redmods)} found.")
        if stats is not None:
            backup_bytes = sum(int(b.get("size", 0)) for b in (backups or {}).values())
            generated_bytes = sum(int(g.get("size", 0)) for g in (generated or {}).values())
            free = free_bytes(self.game_root) if self.game_root.is_dir() else 0
            need = backup_bytes + generated_bytes + ONE_GIB
            if free and free < need:
                blockers.append(f"Insufficient free space: need {need} bytes, have {free}.")
        return blockers

    def _journal_data(self, plan):
        return {
            "schemaVersion": SCHEMA_VERSION,
            "state": "Deploying",
            "profile": self.profile_name,
            "profilePath": str(self.profile_dir),
            "gameRoot": str(self.game_root),
            "gameExecutable": self.game_executable,
            "modlistHash": self._modlist_hash(),
            "loadOrder": plan["load_order"],
            "entries": plan["entries"],
            "backups": plan["backups"],
            "generated": plan["generated"],
        }

    def read_manifest(self):
        return read_json(self.state_dir / "manifest.json", default=None)

    # ---------- plan ----------

    def _scan_desired(self, manifest=None):
        hf = self._harvest_filter()
        scan = scan_profile(
            self.mods_dir, self.overwrite_dir, self.profile_dir,
            self.active_mods, hf,
        )
        entries = scan["entries"]
        generated = {}
        gen = self._generated_spec(entries, manifest)
        if gen:
            generated[GENERATED_MODLIST] = gen
        modlist = self._modlist_metadata(gen, entries)
        return {
            "entries": entries,
            "generated": generated,
            "load_order": scan["load_order"],
            "stats": dict(scan["stats"]),
            "modlist": modlist,
        }

    def _build_plan(self):
        blockers = self._preflight_blockers()
        status = self.status()
        if status.get("state") == "Interrupted":
            blockers.append("An interrupted operation exists; run Restore first.")
        if status.get("state") == "Restoring":
            blockers.append("Restore is currently in progress.")

        desired = self._scan_desired()
        entries = desired["entries"]
        generated = desired["generated"]
        gen = generated.get(GENERATED_MODLIST)
        stats = dict(desired["stats"])

        deploy_entries = {}
        backups = {}
        skipped_identical = []
        backup_bytes = 0
        collisions_backup = 0
        collisions_identical = 0
        already_linked = 0

        for key, info in entries.items():
            item = dict(info)
            method = link_method_for_key(key)
            item["method"] = method
            item["backup"] = None
            target = self.game_root / item["preferredPath"]
            if target.exists():
                if not target.is_file():
                    blockers.append(f"Target path is occupied by a directory: {item['preferredPath']}")
                    continue
                try:
                    same_file = target.stat().st_ino == Path(item["source"]).stat().st_ino
                except OSError:
                    same_file = False
                if same_file:
                    if method == "copy":
                        # Migrate an existing hardlink to an independent copy safely.
                        deploy_entries[key] = item
                        continue
                    already_linked += 1
                    continue
                target_hash = sha256_file(target)
                source_hash = sha256_file(Path(item["source"]))
                if target_hash == source_hash:
                    collisions_identical += 1
                    skipped_identical.append(key)
                    continue
                collisions_backup += 1
                item["backup"] = key
                backups[key] = {
                    "preferredPath": item["preferredPath"],
                    "size": target.stat().st_size,
                    "mtimeNs": target.stat().st_mtime_ns,
                    "sha256": target_hash,
                    "backupPath": f"backups/{key}",
                }
                backup_bytes += target.stat().st_size
            deploy_entries[key] = item

        if gen:
            gkey = GENERATED_MODLIST
            g = generated[gkey]
            g["backup"] = None
            gtarget = self.game_root / GENERATED_MODLIST
            if gtarget.exists():
                if not gtarget.is_file():
                    blockers.append("Generated modlist target is a directory.")
                else:
                    existing_hash = sha256_file(gtarget)
                    if existing_hash != g["sha256"]:
                        backups[gkey] = {
                            "preferredPath": GENERATED_MODLIST,
                            "size": gtarget.stat().st_size,
                            "mtimeNs": gtarget.stat().st_mtime_ns,
                            "sha256": existing_hash,
                            "backupPath": f"backups/{gkey}",
                        }
                        g["backup"] = gkey
                        backup_bytes += gtarget.stat().st_size

        hardlink_count = sum(1 for info in deploy_entries.values() if info.get("method") == "hardlink")
        copy_count = len(deploy_entries) - hardlink_count
        stats.update({
            "hardlinks": hardlink_count,
            "computed_copies": copy_count,
            "fallback_copies": 0,
            "backups": len(backups),
            "backup_bytes": backup_bytes,
            "collisions_backup": collisions_backup,
            "collisions_identical": collisions_identical,
            "skipped_identical": len(skipped_identical),
            "already_linked": already_linked,
            "generated_count": len(generated),
            "generated_bytes": sum(int(x.get("size", 0)) for x in generated.values()),
        })
        blockers.extend(self._preflight_blockers(stats=stats, backups=backups, generated=generated))
        seen = set()
        blockers = [b for b in blockers if not (b in seen or seen.add(b))]
        return {
            "entries": deploy_entries,
            "backups": backups,
            "generated": generated,
            "skipped_identical": skipped_identical,
            "load_order": desired["load_order"],
            "stats": stats,
            "blockers": blockers,
            "modlist": desired["modlist"],
        }

    def dry_run(self):
        return self._build_plan()

    # ---------- status ----------

    def _is_dirty(self, manifest: dict) -> bool:
        if self._modlist_hash() != manifest.get("modlistHash"):
            return True
        fingerprint = manifest.get("gameFingerprint", {})
        current = self._game_fingerprint()
        if (current.get("exeSize") != fingerprint.get("exeSize")
                or current.get("exeMtimeNs") != fingerprint.get("exeMtimeNs")):
            return True
        for key, info in (manifest.get("entries") or {}).items():
            src = Path(info.get("source", ""))
            try:
                st = os.stat(ensure_long_path(src))
            except OSError:
                return True
            if st.st_size != info.get("size") or st.st_mtime_ns != info.get("mtime_ns"):
                expected = info.get("sourceSha256") or info.get("sha256")
                if link_method_for_key(key) == "copy" and expected:
                    try:
                        if sha256_file(src) == expected:
                            continue
                    except OSError:
                        return True
                return True
        return False

    def status(self):
        try:
            state = load_state(self.state_dir)
        except ValueError as e:
            return {"state": "Error", "error": str(e)}
        current = state.get("state", "Clean")
        if current == "Deployed":
            manifest = self.read_manifest()
            if manifest and self._is_dirty(manifest):
                return {"state": "Dirty", "persisted": current, "updatedAt": state.get("updatedAt")}
        return {
            "state": current,
            "persisted": current,
            "updatedAt": state.get("updatedAt"),
        }

    # ---------- reconcile planning ----------

    def _normalize_scope(self, target_paths):
        scope = set()
        for value in target_paths:
            text = str(value)
            path = Path(text)
            if path.is_absolute():
                try:
                    text = path.relative_to(self.game_root).as_posix()
                except ValueError:
                    pass
            scope.add(normalize_key(text))
        return scope

    def _classify_key(self, key, old, new):
        if old is None and new is not None:
            return "add"
        if old is not None and new is None:
            return "remove"
        if old is not None and new is not None:
            if str(old.get("source", "")).casefold() != str(new.get("source", "")).casefold():
                return "replace"
            target = self.game_root / new["preferredPath"]
            if is_same_file(new["source"], target):
                return "noop"
            return "repair"
        return "noop"

    def _source_changed(self, old):
        src = Path(old.get("source", ""))
        if not src.is_file():
            return True, None
        try:
            st = src.stat()
        except OSError:
            return True, None
        expected = old.get("sourceSha256") or old.get("sha256")
        if st.st_size == old.get("size") and st.st_mtime_ns == old.get("mtime_ns"):
            return False, expected
        try:
            actual = sha256_file(src)
        except OSError:
            return True, None
        if expected:
            return actual != expected, actual
        return True, actual

    def _target_diverged(self, old, target):
        try:
            st = target.stat()
        except OSError:
            return True, None
        stored_sha = old.get("targetSha256")
        stored_size = old.get("targetSize", old.get("size"))
        stored_mtime = old.get("targetMtimeNs", old.get("mtime_ns"))
        if stored_sha:
            if st.st_size == stored_size and st.st_mtime_ns == stored_mtime:
                return False, stored_sha
            try:
                actual = sha256_file(target)
            except OSError:
                return True, None
            return actual != stored_sha, actual
        source = Path(old.get("source", ""))
        try:
            if is_same_file(target, source):
                return False, None
            actual = sha256_file(target)
            if source.is_file() and sha256_file(source) == actual:
                return False, actual
            return True, actual
        except OSError:
            return True, None

    def _diff_preview(self, staging, game):
        try:
            if not staging.is_file() or not game.is_file():
                return "", "Missing file for diff."
            if staging.stat().st_size > MAX_DIFF_BYTES or game.stat().st_size > MAX_DIFF_BYTES:
                return "", "Large file; diff skipped (> 1 MiB)."
            a = staging.read_bytes()
            b = game.read_bytes()
            if b"\x00" in a or b"\x00" in b:
                return "", "Binary file; diff skipped."
            try:
                at = a.decode("utf-8")
                bt = b.decode("utf-8")
            except UnicodeDecodeError:
                return "", "Non-UTF-8 file; diff skipped."
            lines = list(difflib.unified_diff(
                at.splitlines(True), bt.splitlines(True),
                fromfile="staged", tofile="game", n=1,
            ))
            text = "".join(lines)
            if len(text) > MAX_DIFF_CHARS:
                text = text[:MAX_DIFF_CHARS] + "\n... (truncated)"
            return text, ""
        except OSError as exc:
            return "", f"Diff unavailable: {exc}"

    def _fallback_warnings(self, key, new):
        warnings = []
        winner = new.get("mod")
        rel = new.get("preferredPath", key)
        lower = []
        for name in self.active_mods:
            if name == winner:
                continue
            folder = self.mods_dir / name
            if folder.is_dir() and (folder / rel).is_file():
                lower.append(name)
        if winner == "Overwrite":
            lower = [n for n in self.active_mods if (self.mods_dir / n / rel).is_file()]
        if lower:
            warnings.append("Lower-priority mod file exists: " + ", ".join(lower[:5]))
        if (self.state_dir / "backups" / key).is_file():
            warnings.append("Vanilla backup exists for this path.")
        return warnings

    def _external_row(self, key, status, old, new, target, target_sha=None, source_changed=False):
        staging = Path(new["source"])
        staging_sig = _stat_sig(staging)
        game_sig = _stat_sig(target) if target is not None else None
        game_stat = target.stat() if (target is not None and target.is_file()) else None
        staging_stat = staging.stat() if staging.is_file() else None
        if status == "deleted_runtime":
            diff, diff_note = "", "File is absent in the game root."
        else:
            diff, diff_note = self._diff_preview(staging, target)
        fallbacks = self._fallback_warnings(key, new) if status == "deleted_runtime" else []
        return {
            "key": key,
            "path": new.get("preferredPath", key),
            "mod": new.get("mod") or "Overwrite",
            "stagingMod": new.get("mod"),
            "oldMod": old.get("mod"),
            "status": status,
            "stagingPath": str(staging),
            "stagingSize": staging_sig[0] if staging_sig else None,
            "stagingMtimeNs": staging_sig[1] if staging_sig else None,
            "gameSize": game_sig[0] if game_sig else None,
            "gameMtimeNs": game_sig[1] if game_sig else None,
            "stagingInModFolder": _within(staging, self.mods_dir),
            "diff": diff,
            "diffNote": diff_note,
            "fallbackWarnings": fallbacks,
            "sourceChanged": bool(source_changed),
            "targetSha256": target_sha,
            "oldSize": old.get("size"),
            "oldMtimeNs": old.get("mtime_ns"),
            "newSize": new.get("size"),
            "newMtimeNs": new.get("mtime_ns"),
            "_oldEntry": old,
            "_newEntry": new,
        }

    def _plan_reconcile(self, manifest, desired, target_paths):
        old_entries = manifest.get("entries") or {}
        new_entries = desired["entries"]
        if target_paths is None:
            keys = set(old_entries) | set(new_entries)
        else:
            keys = self._normalize_scope(target_paths)
        scope = None if target_paths is None else self._normalize_scope(target_paths)
        keys.discard(GENERATED_MODLIST)
        ops = []
        external = []
        new_by_key = {}
        baseline_keys = self._baseline_file_keys()
        backups = manifest.get("backups") or {}
        for key in sorted(keys):
            old = old_entries.get(key)
            new = new_entries.get(key)
            if old is None and new is None:
                continue
            if old is None:
                item = dict(new)
                item["method"] = link_method_for_key(key)
                target = self.game_root / item["preferredPath"]
                if target.exists():
                    if not target.is_file():
                        ops.append((key, "conflict", None, item, None))
                        continue
                    if self._files_identical(Path(item["source"]), target):
                        # Identical existing file stays unmanaged so Restore cannot own a baseline path.
                        ops.append((key, "skip", None, item, None))
                        continue
                new_by_key[key] = item
                ops.append((key, "add", None, item, None))
                continue
            if key in baseline_keys and not self._has_backup(key, backups):
                target = self.game_root / old.get("preferredPath", key)
                if new is None or (target.is_file() and self._files_identical(Path(new["source"]), target)):
                    # Legacy baseline entry without a backup: release ownership before Restore touches it.
                    ops.append((key, "skip", old, new, None))
                    continue
            if new is None:
                extra = None
                if link_method_for_key(key) == "copy":
                    target = self.game_root / old.get("preferredPath", key)
                    if target.is_file():
                        extra = {"runtime_modified": copy_target_modified(target, old)}
                ops.append((key, "remove", old, None, extra))
                continue
            if link_method_for_key(key) == "copy":
                new_item = dict(new)
                new_item["method"] = "copy"
                new_by_key[key] = new_item
                same_source = str(old.get("source", "")).casefold() == str(new_item.get("source", "")).casefold()
                if same_source:
                    src_changed, src_sha = self._source_changed(old)
                else:
                    try:
                        src_sha = sha256_file(Path(new_item["source"]))
                    except OSError:
                        src_sha = None
                    old_sha = old.get("sourceSha256") or old.get("sha256")
                    src_changed = (old_sha != src_sha) if (old_sha and src_sha) else True
                target = self.game_root / new_item["preferredPath"]
                if not target.exists():
                    external.append(self._external_row(
                        key, "deleted_runtime", old, new_item, target, None, src_changed
                    ))
                    continue
                if not target.is_file():
                    ops.append((key, "conflict", old, new_item, None))
                    continue
                diverged, target_sha = self._target_diverged(old, target)
                if diverged and src_sha and target_sha and target_sha == src_sha:
                    diverged = False
                if diverged:
                    status = "both_changed" if src_changed else "runtime_modified"
                    external.append(self._external_row(
                        key, status, old, new_item, target, target_sha, src_changed
                    ))
                    continue
                if old.get("method") != "copy":
                    ops.append((key, "migrate", old, new_item, None))
                elif src_changed:
                    ops.append((key, "replace", old, new_item, None))
                else:
                    ops.append((key, "noop", old, new_item, None))
                continue
            new_by_key[key] = new
            ops.append((key, self._classify_key(key, old, new), old, new, None))

        check_generated = (
            scope is None
            or GENERATED_MODLIST in scope
            or any(k.startswith("archive/pc/mod/") for k in scope)
        )
        gen_old = (manifest.get("generated") or {}).get(GENERATED_MODLIST)
        gen_new = desired["generated"].get(GENERATED_MODLIST)
        generated_changed = self._generated_changed(manifest, desired)
        return {
            "ops": ops,
            "external": external,
            "newEntries": new_by_key,
            "scope": scope,
            "check_generated": check_generated,
            "generated_changed": generated_changed,
            "modlist": desired.get("modlist") or {},
            "oldEntries": old_entries,
            "gen_old": gen_old,
            "gen_new": gen_new,
        }

    def _generated_changed(self, manifest, desired):
        rel = GENERATED_MODLIST
        old = (manifest.get("generated") or {}).get(rel)
        gen = desired["generated"].get(rel)
        if old is None and gen is None:
            return False
        if old is None or gen is None:
            return True
        if old.get("sha256") != gen["sha256"]:
            return True
        target = self.game_root / rel
        overwrite = self.overwrite_dir / rel
        if not target.is_file() or not overwrite.is_file():
            return True
        return sha256_file(target) != gen["sha256"] or sha256_file(overwrite) != gen["sha256"]

    def reconcile_preview(self, target_paths=None):
        """Read-only Redeploy review: normal ops plus unresolved External Changes."""
        state = load_state(self.state_dir).get("state", "Clean")
        if state not in ("Deployed", "Dirty"):
            raise RuntimeError("No deployment is active. Run Deploy before Redeploy.")
        manifest = self.read_manifest()
        if not isinstance(manifest, dict):
            raise RuntimeError("No deployment manifest found to reconcile.")
        desired = self._scan_desired(manifest)
        plan = self._plan_reconcile(manifest, desired, target_paths)
        counts = {
            "adds": 0, "replaces": 0, "repairs": 0, "removes": 0, "noops": 0,
            "migrations": 0,
        }
        for _key, op, _old, _new, _extra in plan["ops"]:
            if op == "add":
                counts["adds"] += 1
            elif op == "replace":
                counts["replaces"] += 1
            elif op == "repair":
                counts["repairs"] += 1
            elif op == "remove":
                counts["removes"] += 1
            elif op == "migrate":
                counts["migrations"] += 1
            elif op == "noop" or op == "skip":
                counts["noops"] += 1
            elif op == "conflict":
                counts["replaces"] += 0
        status_counts = {"runtime_modified": 0, "both_changed": 0, "deleted_runtime": 0}
        for row in plan["external"]:
            status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
        public_rows = []
        for row in plan["external"]:
            public_rows.append({k: v for k, v in row.items() if not k.startswith("_")})
        return {
            "state": state,
            "profile": self.profile_name,
            "gameRoot": str(self.game_root),
            "counts": counts,
            "external": public_rows,
            "externalCounts": status_counts,
            "modlist": plan["modlist"],
            "generatedChanged": plan["generated_changed"],
        }

    def pending_diff(self, target_paths=None):
        """Read-only list of normalized keys that Redeploy would change."""
        manifest = self.read_manifest()
        if not isinstance(manifest, dict):
            return []
        desired = self._scan_desired(manifest)
        plan = self._plan_reconcile(manifest, desired, target_paths)
        pending = [key for key, op, _old, _new, _extra in plan["ops"] if op not in ("noop", "skip")]
        pending.extend(row["key"] for row in plan["external"] if row.get("sourceChanged"))
        if plan["check_generated"] and plan["generated_changed"]:
            pending.append(GENERATED_MODLIST)
        return sorted(set(pending))

    def desired_sources(self, target_paths=None):
        """Return desired winning source paths for the given keys (read-only)."""
        desired = self._scan_desired(self.read_manifest())
        if target_paths is None:
            keys = set(desired["entries"])
        else:
            keys = self._normalize_scope(target_paths)
        return [
            Path(info["source"])
            for key, info in desired["entries"].items()
            if key in keys
        ]

    def _adopt_existing(self, item, target, method=None, baseline_keys=None, backups=None):
        st = os.stat(ensure_long_path(target))
        key = normalize_key(item.get("preferredPath", ""))
        if baseline_keys is None:
            baseline_keys = self._baseline_file_keys()
        if key in baseline_keys and not self._has_backup(key, backups):
            # Without a real backup, adoption would let Restore unlink a baseline-owned file.
            raise RuntimeError(f"Refusing to adopt baseline file without a backup: {item.get('preferredPath')}")
        desired_method = method or item.get("method") or link_method_for_key(item.get("preferredPath", ""))
        if desired_method == "copy":
            source = Path(item["source"])
            try:
                src_st = source.stat()
                src_sha = sha256_file(source)
            except OSError:
                src_st = None
                src_sha = None
            item["method"] = "copy"
            item["fallbackReason"] = None
            item["inode"] = int(st.st_ino)
            item["dev"] = int(st.st_dev)
            item["nlinkAfterDeploy"] = int(st.st_nlink)
            item["size"] = int(src_st.st_size) if src_st else int(st.st_size)
            item["mtime_ns"] = int(src_st.st_mtime_ns) if src_st else int(st.st_mtime_ns)
            if src_sha:
                item["sourceSha256"] = src_sha
            item["targetSize"] = int(st.st_size)
            item["targetMtimeNs"] = int(st.st_mtime_ns)
            try:
                item["targetSha256"] = sha256_file(target)
            except OSError:
                pass
            return item
        item["method"] = "hardlink"
        item["fallbackReason"] = None
        item["inode"] = int(st.st_ino)
        item["dev"] = int(st.st_dev)
        item["nlinkAfterDeploy"] = int(st.st_nlink)
        item["size"] = int(st.st_size)
        item["targetSize"] = int(st.st_size)
        item["targetMtimeNs"] = int(st.st_mtime_ns)
        return item

    def _backup_existing(self, key, target, backups, result):
        st = target.stat()
        digest = sha256_file(target)
        backup_rel = f"backups/{key}"
        move_path(target, self.state_dir / backup_rel)
        backups[key] = {
            "preferredPath": key,
            "size": st.st_size,
            "mtimeNs": st.st_mtime_ns,
            "sha256": digest,
            "backupPath": backup_rel,
        }
        result["backups"] += 1

    def _restore_backup(self, key, target, backups):
        binfo = backups.get(key)
        if not binfo:
            return False
        backup_rel = binfo.get("backupPath") or f"backups/{key}"
        backup_file = self.state_dir / backup_rel
        if not backup_file.is_file() or target.exists():
            return False
        move_path(backup_file, target)
        backups.pop(key, None)
        return True

    def _snapshot_dirs(self):
        baseline = load_baseline(self.state_dir)
        if baseline is not None:
            return set(baseline.get("dirs") or [])
        snapshot = self.state_dir / "snapshot.txt"
        if not snapshot.is_file():
            return None
        dirs = set()
        try:
            for line in snapshot.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.endswith("/"):
                    dirs.add(line.lower())
        except OSError:
            return None
        return dirs

    def _prune_empty_parents(self, targets):
        known_dirs = self._snapshot_dirs()
        if known_dirs is None:
            return
        for target in targets:
            parent = Path(target).parent
            while parent != self.game_root and self.game_root in parent.parents:
                rel = parent.relative_to(self.game_root).as_posix().lower() + "/"
                if rel in known_dirs:
                    break
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent

    def _reconcile_generated(self, desired, manifest, backups, result, stamp):
        rel = GENERATED_MODLIST
        gen = desired["generated"].get(rel)
        generated = manifest.setdefault("generated", {})
        old = generated.get(rel)
        target = self.game_root / rel
        overwrite = self.overwrite_dir / rel

        if gen is None:
            if not old:
                return
            if target.is_file():
                expected = old.get("sha256")
                actual = sha256_file(target)
                if expected and actual != expected:
                    overwrite.parent.mkdir(parents=True, exist_ok=True)
                    if overwrite.is_file() and sha256_file(overwrite) != actual:
                        recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / rel
                        recovery.parent.mkdir(parents=True, exist_ok=True)
                        move_path(overwrite, recovery)
                    shutil.copy2(ensure_long_path(target), ensure_long_path(overwrite))
                remove_file(target)
            if overwrite.is_file() and old.get("sha256") and sha256_file(overwrite) == old.get("sha256"):
                remove_file(overwrite)
            recovery = old.get("overwriteRecovery")
            if recovery and (self.state_dir / recovery).is_file():
                move_path(self.state_dir / recovery, overwrite)
            if rel in backups:
                self._restore_backup(rel, target, backups)
            generated.pop(rel, None)
            result["removes"] += 1
            return

        data = self._generated_bytes(gen)
        gen["sha256"] = hashlib.sha256(data).hexdigest()
        gen["size"] = len(data)
        unchanged = (
            old is not None
            and old.get("sha256") == gen["sha256"]
            and target.is_file()
            and sha256_file(target) == gen["sha256"]
            and overwrite.is_file()
            and sha256_file(overwrite) == gen["sha256"]
        )
        if unchanged:
            old["preferredPath"] = gen["preferredPath"]
            return

        if target.is_file():
            old_sha = old.get("sha256") if old else None
            current_sha = sha256_file(target)
            if (old_sha and current_sha == old_sha) or gen["sha256"] == current_sha:
                pass
            elif old_sha is None and rel not in backups:
                st = target.stat()
                backup_rel = f"backups/{rel}"
                move_path(target, self.state_dir / backup_rel)
                backups[rel] = {
                    "preferredPath": rel,
                    "size": st.st_size,
                    "mtimeNs": st.st_mtime_ns,
                    "sha256": current_sha,
                    "backupPath": backup_rel,
                }
                result["backups"] += 1
            else:
                recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / rel
                recovery.parent.mkdir(parents=True, exist_ok=True)
                move_path(target, recovery)
                result["recovered"].append(rel)

        if overwrite.exists():
            if not overwrite.is_file():
                raise RuntimeError(f"Generated overwrite path is not a file: {overwrite}")
            if sha256_file(overwrite) != gen["sha256"]:
                recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / "overwrite-modlist.txt"
                recovery.parent.mkdir(parents=True, exist_ok=True)
                move_path(overwrite, recovery)
        atomic_write_bytes(overwrite, data)
        if target.exists():
            remove_file(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        self._atomic_copy_file(overwrite, target)
        st = os.stat(ensure_long_path(target))
        item = {
            "method": "copy",
            "origin": gen.get("origin"),
            "originPath": gen.get("originPath"),
            "originMod": gen.get("originMod"),
            "source": str(overwrite),
            "preferredPath": rel,
            "sha256": gen["sha256"],
            "size": len(data),
            "inode": int(st.st_ino),
            "dev": int(st.st_dev),
            "targetSize": int(st.st_size),
            "targetMtimeNs": int(st.st_mtime_ns),
            "targetSha256": gen["sha256"],
        }
        if old and old.get("overwriteRecovery"):
            item["overwriteRecovery"] = old["overwriteRecovery"]
        generated[rel] = item
        result["generated"] += 1

    # ---------- reconcile apply ----------

    def _apply_external_row(self, row, old, new, choice, manifest, result, stamp):
        state_dir = self.state_dir
        key = row["key"]
        rel = row["path"]
        status = row["status"]
        game = self.game_root / rel
        staging = Path(row["stagingPath"])
        expected_game = None if status == "deleted_runtime" else (row.get("gameSize"), row.get("gameMtimeNs"))
        expected_staging = (row.get("stagingSize"), row.get("stagingMtimeNs"))
        if _stat_sig(game) != expected_game or _stat_sig(staging) != expected_staging:
            result["conflicts"].append(key)
            result["reflagged"].append(key)
            return
        if status != "deleted_runtime" and choice == "keep":
            choice = "overwrite"
            result["runtimeKeepMapped"] += 1
            result["mappedKeys"].append(key)
        entries = manifest.setdefault("entries", {})
        if status == "deleted_runtime":
            if choice == "reuse":
                self._atomic_copy_file(staging, game)
                st_g = os.stat(ensure_long_path(game))
                item = dict(new)
                item["method"] = "copy"
                item["source"] = str(staging)
                sha = sha256_file(staging)
                st_s = staging.stat()
                item.update({
                    "sourceSha256": sha,
                    "size": int(st_s.st_size),
                    "mtime_ns": int(st_s.st_mtime_ns),
                    "targetSize": int(st_g.st_size),
                    "targetMtimeNs": int(st_g.st_mtime_ns),
                    "targetSha256": sha,
                    "inode": int(st_g.st_ino),
                    "dev": int(st_g.st_dev),
                    "nlinkAfterDeploy": int(st_g.st_nlink),
                    "backup": key if key in (manifest.get("backups") or {}) else None,
                })
                entries[key] = item
                result["runtimeReused"] += 1
            else:
                backup = state_dir / "reports" / f"runtime-deleted-{stamp}" / rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                move_path(staging, backup)
                entries.pop(key, None)
                result["runtimeKept"] += 1
                result["runtimeDeleted"] += 1
                for warning in row.get("fallbackWarnings") or []:
                    result["deletedFallbackWarnings"].append({"key": key, "warning": warning})
            return

        if choice == "overwrite":
            backup = state_dir / "reports" / f"runtime-replaced-{stamp}" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            make_writable(staging)
            shutil.copy2(ensure_long_path(staging), ensure_long_path(backup))
            self._atomic_copy_file(game, staging)
            sha = sha256_file(staging)
            st_s = staging.stat()
            st_g = game.stat()
            item = dict(old or {})
            item.update({
                "method": "copy",
                "source": str(staging),
                "sourceSha256": sha,
                "size": int(st_s.st_size),
                "mtime_ns": int(st_s.st_mtime_ns),
                "targetSize": int(st_g.st_size),
                "targetMtimeNs": int(st_g.st_mtime_ns),
                "targetSha256": sha,
                "inode": int(st_g.st_ino),
                "dev": int(st_g.st_dev),
                "nlinkAfterDeploy": int(st_g.st_nlink),
            })
            entries[key] = item
            result["runtimeOverwrites"] += 1
            result["runtimeReplaced"] += 1
            return

        # reuse staged file
        if game.exists():
            backup = state_dir / "reports" / f"runtime-backup-{stamp}" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            make_writable(game)
            shutil.copy2(ensure_long_path(game), ensure_long_path(backup))
            result["runtimeBackups"] += 1
        self._atomic_copy_file(staging, game)
        sha = sha256_file(staging)
        st_s = staging.stat()
        st_g = game.stat()
        item = dict(new)
        item["method"] = "copy"
        item["source"] = str(staging)
        item.update({
            "sourceSha256": sha,
            "size": int(st_s.st_size),
            "mtime_ns": int(st_s.st_mtime_ns),
            "targetSize": int(st_g.st_size),
            "targetMtimeNs": int(st_g.st_mtime_ns),
            "targetSha256": sha,
            "inode": int(st_g.st_ino),
            "dev": int(st_g.st_dev),
            "nlinkAfterDeploy": int(st_g.st_nlink),
            "backup": key if key in (manifest.get("backups") or {}) else None,
        })
        entries[key] = item
        result["runtimeReused"] += 1

    def reconcile(self, target_paths=None, resolutions=None):
        """Apply the diff between manifest and desired state; no full restore."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            if state == "Clean":
                raise RuntimeError("No deployment is active. Run Deploy before Redeploy.")
            if state not in ("Deployed", "Dirty"):
                raise RuntimeError("Previous operation is incomplete. Run Restore before redeploying.")
            manifest = self.read_manifest()
            if not isinstance(manifest, dict):
                raise RuntimeError("No deployment manifest found to reconcile.")
            blockers = self._preflight_blockers()
            if blockers:
                raise RuntimeError("Redeploy blocked: " + "; ".join(blockers))

            desired = self._scan_desired(manifest)
            plan = self._plan_reconcile(manifest, desired, target_paths)
            resolved = dict(resolutions or {})
            unresolved = []
            effective = {}
            for row in plan["external"]:
                key = row["key"]
                choice = resolved.get(key)
                if row["status"] == "deleted_runtime":
                    if choice not in ("reuse", "keep"):
                        unresolved.append(key)
                        continue
                elif choice not in ("overwrite", "reuse", "keep"):
                    unresolved.append(key)
                    continue
                effective[key] = choice
            if unresolved:
                raise RuntimeError(
                    f"Unresolved external changes: {len(unresolved)} file(s) require an explicit choice."
                )

            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            result = {
                "state": "Deployed", "adds": 0, "replaces": 0, "repairs": 0,
                "removes": 0, "noops": 0, "backups": 0, "generated": 0,
                "conflicts": [], "recovered": [],
                "runtimeOverwrites": 0, "runtimeReused": 0, "runtimeKept": 0,
                "runtimeKeepMapped": 0, "runtimeBackups": 0, "runtimeDeleted": 0,
                "runtimeReplaced": 0, "mappedKeys": [], "reflagged": [],
                "deletedFallbackWarnings": [],
                "skippedIdentical": 0, "releasedBaseline": [],
                "modlist": desired.get("modlist") or {},
            }
            entries = manifest.setdefault("entries", {})
            backups = manifest.setdefault("backups", {})
            baseline_keys = self._baseline_file_keys()
            journal = self.state_dir / "reconcile-journal.json"
            journal_ops = [[key, op] for key, op, _old, _new, _extra in plan["ops"] if op not in ("noop", "skip")]
            journal_ops.extend([[row["key"], "external:" + row["status"]] for row in plan["external"]])
            atomic_write_json(journal, {
                "timestamp": now_iso(),
                "state": "Reconciling",
                "ops": journal_ops,
                "targets": sorted(plan["scope"]) if plan["scope"] is not None else None,
                "external": [
                    {"key": row["key"], "status": row["status"],
                     "choice": effective.get(row["key"])}
                    for row in plan["external"]
                ],
            })
            removed_targets = []
            external_by_key = {row["key"]: row for row in plan["external"]}
            op_by_key = {key: (op, old, new, extra) for key, op, old, new, extra in plan["ops"]}
            all_keys = sorted(set(op_by_key) | set(external_by_key))
            try:
                for key in all_keys:
                    if key in external_by_key:
                        row = external_by_key[key]
                        old = row.get("_oldEntry")
                        new = row.get("_newEntry")
                        try:
                            self._apply_external_row(
                                row, old, new, effective[key], manifest, result, stamp
                            )
                        except (OSError, RuntimeError) as exc:
                            result["conflicts"].append(key)
                            result["reflagged"].append(key)
                            result["externalFailures"] = result.get("externalFailures", [])
                            result["externalFailures"].append({"key": key, "error": str(exc)})
                        continue

                    op, old, new, extra = op_by_key[key]
                    if op == "skip":
                        if old is not None:
                            entries.pop(key, None)
                            result["releasedBaseline"].append(key)
                        result["skippedIdentical"] += 1
                        result["noops"] += 1
                        continue

                    if op == "noop":
                        item = dict(new)
                        item["backup"] = key if self._has_backup(key, backups) else None
                        self._adopt_existing(
                            item, self.game_root / item["preferredPath"], new.get("method"),
                            baseline_keys=baseline_keys, backups=backups,
                        )
                        entries[key] = item
                        result["noops"] += 1
                        continue

                    if op == "add":
                        item = dict(new)
                        item["backup"] = key if self._has_backup(key, backups) else None
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if self._files_identical(Path(item["source"]), target):
                                # Match Deploy identical-collision behavior instead of taking ownership.
                                result["skippedIdentical"] += 1
                                result["noops"] += 1
                                continue
                            if key in backups:
                                result["conflicts"].append(key)
                                continue
                            self._backup_existing(key, target, backups, result)
                            item["backup"] = key
                        self._place_entry(item)
                        entries[key] = item
                        result["adds"] += 1
                        continue

                    if op == "replace":
                        item = dict(new)
                        item["backup"] = key if self._has_backup(key, backups) else old.get("backup")
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if key in baseline_keys and not self._has_backup(key, backups):
                                self._backup_existing(key, target, backups, result)
                                item["backup"] = key
                        if item.get("method") == "copy":
                            if target.exists():
                                remove_file(target)
                                removed_targets.append(target)
                            self._place_entry(item)
                            entries[key] = item
                            result["replaces"] += 1
                            continue
                        if target.exists():
                            if is_same_file(target, item["source"]):
                                self._adopt_existing(
                                    item, target, item.get("method"),
                                    baseline_keys=baseline_keys, backups=backups,
                                )
                                entries[key] = item
                                result["replaces"] += 1
                                continue
                            if not identity_matches(target, old):
                                result["conflicts"].append(key)
                                continue
                            remove_file(target)
                            removed_targets.append(target)
                        self._place_entry(item)
                        entries[key] = item
                        result["replaces"] += 1
                        continue

                    if op == "migrate":
                        item = dict(new)
                        item["method"] = "copy"
                        item["backup"] = key if self._has_backup(key, backups) else old.get("backup")
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if key in baseline_keys and not self._has_backup(key, backups):
                                self._backup_existing(key, target, backups, result)
                                item["backup"] = key
                        self._place_entry(item)
                        entries[key] = item
                        result["replaces"] += 1
                        continue

                    if op == "repair":
                        item = dict(new)
                        item["backup"] = key if self._has_backup(key, backups) else old.get("backup")
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if key in baseline_keys and not self._has_backup(key, backups):
                                self._backup_existing(key, target, backups, result)
                                item["backup"] = key
                        if target.exists():
                            if not is_same_file(target, item["source"]):
                                if identity_matches(target, old):
                                    remove_file(target)
                                    removed_targets.append(target)
                                elif sha256_file(target) == sha256_file(Path(item["source"])):
                                    remove_file(target)
                                    removed_targets.append(target)
                                else:
                                    recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / key
                                    move_path(target, recovery)
                                    result["recovered"].append(key)
                        self._place_entry(item)
                        entries[key] = item
                        result["repairs"] += 1
                        continue

                    if op == "remove":
                        target = self.game_root / old.get("preferredPath", key)
                        if key in baseline_keys and not self._has_backup(key, backups):
                            entries.pop(key, None)
                            result["releasedBaseline"].append(key)
                            result["removes"] += 1
                            continue
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if link_method_for_key(key) == "copy":
                                if extra and extra.get("runtime_modified"):
                                    ow_dest = self.overwrite_dir / old.get("preferredPath", key)
                                    recovery_root = self.state_dir / "reports" / f"runtime-removed-{stamp}"
                                    action = move_collision_safe(target, ow_dest, recovery_root, old.get("preferredPath", key))
                                    if action == "conflict":
                                        result["conflicts"].append(key)
                                        continue
                                else:
                                    remove_file(target)
                                removed_targets.append(target)
                            else:
                                if not identity_matches(target, old):
                                    result["conflicts"].append(key)
                                    continue
                                remove_file(target)
                                removed_targets.append(target)
                        entries.pop(key, None)
                        self._restore_backup(key, target, backups)
                        result["removes"] += 1
                        continue

                    if op == "conflict":
                        result["conflicts"].append(key)

                if plan["check_generated"]:
                    self._reconcile_generated(desired, manifest, backups, result, stamp)
                if removed_targets:
                    self._prune_empty_parents(removed_targets)
                if plan["scope"] is None:
                    manifest["loadOrder"] = desired["load_order"]
                    manifest["modlistHash"] = self._modlist_hash()
                fingerprint = manifest.get("gameFingerprint") or {}
                manifest["gameFingerprint"] = {
                    **self._game_fingerprint(),
                    "snapshotCount": fingerprint.get("snapshotCount", 0),
                }
                manifest["completedAt"] = now_iso()
                manifest["state"] = "Deployed" if not result["conflicts"] else "Dirty"
                atomic_write_json(self.state_dir / "manifest.json", manifest)
                manifest_hash = hashlib.sha256(
                    (self.state_dir / "manifest.json").read_bytes()
                ).hexdigest()
                if result["conflicts"]:
                    save_state(self.state_dir, {
                        "state": "Dirty",
                        "profile": self.profile_name,
                        "gameRoot": str(self.game_root),
                        "manifestHash": manifest_hash,
                        "conflicts": len(result["conflicts"]),
                    })
                    result["state"] = "Dirty"
                else:
                    save_state(self.state_dir, {
                        "state": "Deployed",
                        "profile": self.profile_name,
                        "gameRoot": str(self.game_root),
                        "manifestHash": manifest_hash,
                    })
                remove_file(journal)
                return result
            except Exception:
                try:
                    manifest["state"] = "Dirty"
                    atomic_write_json(self.state_dir / "manifest.json", manifest)
                except Exception:
                    pass
                save_state(self.state_dir, {
                    "state": "Dirty",
                    "profile": self.profile_name,
                    "gameRoot": str(self.game_root),
                    "reason": "reconcile-failed",
                })
                raise

    # ---------- baseline and runtime sweep ----------

    def refresh_baseline(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            if state != "Clean" or (self.state_dir / "manifest.json").is_file():
                raise RuntimeError("Restore the deployment and remove its manifest before refreshing the clean baseline.")
            self._process_cache = None
            procs = self._running()
            if procs:
                raise RuntimeError("Running process blocks baseline refresh: " + ", ".join(procs))
            data = capture_baseline(self.game_root, self.game_executable, self._harvest_filter())
            write_baseline(self.state_dir, data)
            return {
                "state": "Clean",
                "files": len(data["files"]),
                "dirs": len(data["dirs"]),
                "exeFingerprint": data["exeFingerprint"],
            }

    def sweep_runtime_files(self):
        """Mode 2: capture untracked runtime files to overwrite and relink them."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            result = {
                "state": state, "captured": 0, "samefile": [],
                "conflicts": [], "failures": [], "capturedKeys": [], "skipped": None,
            }
            if state not in ("Deployed", "Dirty"):
                result["skipped"] = "not-deployed"
                return result
            self._process_cache = None
            procs = self._running()
            if procs:
                result["skipped"] = "process-running"
                result["processes"] = procs
                return result
            manifest = self.read_manifest()
            if not isinstance(manifest, dict):
                result["skipped"] = "manifest-missing"
                return result
            baseline = load_baseline(self.state_dir)
            if baseline is None:
                result["skipped"] = "baseline-missing"
                return result
            stale = baseline_stale_reason(baseline, self.game_root, self.game_executable)
            if stale:
                result["skipped"] = "baseline-stale"
                result["reason"] = stale
                return result

            untracked, _all_dirs = scan_game_tree(
                self.game_root, baseline, manifest, self._harvest_filter()
            )
            if not untracked:
                return result
            entries = manifest.setdefault("entries", {})
            backups = manifest.setdefault("backups", {})
            baseline_keys = set((baseline or {}).get("files") or {})
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            conflict_root = self.state_dir / "reports" / f"overwrite-conflicts-{stamp}"
            changed = False
            for rel, key in untracked:
                src = self.game_root / rel
                dst = self.overwrite_dir / rel
                result["capturedKeys"].append(key)
                try:
                    action = move_collision_safe(src, dst, conflict_root, rel)
                    if action == "samefile":
                        item = {
                            "source": str(dst), "mod": "Overwrite", "preferredPath": rel,
                            "size": dst.stat().st_size, "mtime_ns": dst.stat().st_mtime_ns,
                            "priority": len(self.active_mods),
                            "backup": key if key in backups else None,
                            "method": link_method_for_key(key),
                        }
                        self._adopt_existing(
                            item, src, link_method_for_key(key),
                            baseline_keys=baseline_keys, backups=backups,
                        )
                        entries[key] = item
                        result["samefile"].append(key)
                        changed = True
                        continue
                    if action == "conflict":
                        result["conflicts"].append(key)
                        changed = True
                        continue
                    item = {
                        "source": str(dst), "mod": "Overwrite", "preferredPath": rel,
                        "size": dst.stat().st_size, "mtime_ns": dst.stat().st_mtime_ns,
                        "priority": len(self.active_mods),
                        "backup": key if key in backups else None,
                        "method": link_method_for_key(key),
                    }
                    try:
                        self._place_entry(item)
                    except Exception:
                        try:
                            if not src.exists() and dst.exists():
                                move_path(dst, src)
                        except OSError:
                            pass
                        raise
                    entries[key] = item
                    result["captured"] += 1
                    changed = True
                except Exception as exc:
                    result["failures"].append({"key": key, "error": str(exc)})
                    changed = True
            if changed:
                state_after = "Dirty" if (state == "Dirty" or result["conflicts"] or result["failures"]) else "Deployed"
                manifest["completedAt"] = now_iso()
                manifest["state"] = state_after
                atomic_write_json(self.state_dir / "manifest.json", manifest)
                manifest_hash = hashlib.sha256(
                    (self.state_dir / "manifest.json").read_bytes()
                ).hexdigest()
                save_state(self.state_dir, {
                    "state": state_after,
                    "profile": self.profile_name,
                    "gameRoot": str(self.game_root),
                    "manifestHash": manifest_hash,
                })
                result["state"] = state_after
            return result

    # ---------- deploy ----------

    def _atomic_copy_file(self, src, dst) -> None:
        """Copy via sibling temp + os.replace; never write onto a shared inode."""
        src = Path(src)
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f"{dst.name}.tmp-{os.getpid()}-{next(_TMP_COUNTER)}")
        try:
            shutil.copyfile(ensure_long_path(src), ensure_long_path(tmp))
            if os.path.getsize(ensure_long_path(tmp)) != os.path.getsize(ensure_long_path(src)):
                raise OSError(f"Copy size mismatch for {src} -> {dst}")
            if dst.exists():
                make_writable(dst)
            os.replace(ensure_long_path(tmp), ensure_long_path(dst))
        finally:
            try:
                if os.path.exists(ensure_long_path(tmp)):
                    os.unlink(ensure_long_path(tmp))
            except OSError:
                pass

    def _place_entry(self, info: dict) -> dict:
        source = Path(info["source"])
        target = self.game_root / info["preferredPath"]
        target.parent.mkdir(parents=True, exist_ok=True)
        key = normalize_key(info["preferredPath"])
        method = link_method_for_key(key)
        fallback = None
        if method == "copy":
            src_sha = sha256_file(source)
            self._atomic_copy_file(source, target)
            st = os.stat(ensure_long_path(target))
            src_st = source.stat()
            info["method"] = "copy"
            info["fallbackReason"] = None
            info["inode"] = int(st.st_ino)
            info["dev"] = int(st.st_dev)
            info["nlinkAfterDeploy"] = int(st.st_nlink)
            info["size"] = int(src_st.st_size)
            info["mtime_ns"] = int(src_st.st_mtime_ns)
            info["sourceSha256"] = src_sha
            info["targetSize"] = int(st.st_size)
            info["targetMtimeNs"] = int(st.st_mtime_ns)
            info["targetSha256"] = src_sha
            return info
        if target.exists():
            if not is_same_file(target, source):
                remove_file(target)
        try:
            os.link(ensure_long_path(source), ensure_long_path(target))
            src_st = os.stat(ensure_long_path(source))
            dst_st = os.stat(ensure_long_path(target))
            if src_st.st_ino != dst_st.st_ino or src_st.st_dev != dst_st.st_dev:
                remove_file(target)
                self._atomic_copy_file(source, target)
                method = "copy"
                fallback = "inode_mismatch"
        except OSError as e:
            if target.exists():
                try:
                    remove_file(target)
                except OSError:
                    pass
            self._atomic_copy_file(source, target)
            method = "copy"
            fallback = f"{type(e).__name__}: {e}"
        st = os.stat(ensure_long_path(target))
        info["method"] = method
        info["fallbackReason"] = fallback
        info["inode"] = int(st.st_ino)
        info["dev"] = int(st.st_dev)
        info["nlinkAfterDeploy"] = int(st.st_nlink)
        info["size"] = int(st.st_size)
        info["targetSize"] = int(st.st_size)
        info["targetMtimeNs"] = int(st.st_mtime_ns)
        if method == "copy":
            try:
                info["sourceSha256"] = sha256_file(source)
                info["targetSha256"] = info["sourceSha256"]
            except OSError:
                pass
        return info

    def _write_generated_outputs(self, plan: dict):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for rel, gen in plan["generated"].items():
            data = self._generated_bytes(gen)
            sha = hashlib.sha256(data).hexdigest()
            if gen.get("sha256") and gen["sha256"] != sha:
                raise RuntimeError(f"Generated modlist source changed during deploy: {gen.get('originPath')}")
            gen["sha256"] = sha
            gen["size"] = len(data)
            ow_path = self.overwrite_dir / rel
            if ow_path.exists():
                if not ow_path.is_file():
                    raise RuntimeError(f"Generated overwrite path is not a file: {ow_path}")
                if sha256_file(ow_path) != sha:
                    recovery = self.state_dir / "reports" / f"recovery-{stamp}" / f"overwrite-{Path(rel).name}"
                    recovery.parent.mkdir(parents=True, exist_ok=True)
                    move_path(ow_path, recovery)
                    gen["overwriteRecovery"] = recovery.relative_to(self.state_dir).as_posix()
            atomic_write_bytes(ow_path, data)
            target = self.game_root / gen["preferredPath"]
            if target.exists():
                if target.is_dir():
                    raise RuntimeError(f"Generated modlist target is a directory: {target}")
                remove_file(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_copy_file(ow_path, target)
            st = os.stat(ensure_long_path(target))
            ow_st = ow_path.stat()
            gen["inode"] = int(st.st_ino)
            gen["dev"] = int(st.st_dev)
            gen["size"] = int(st.st_size)
            gen["method"] = "copy"
            gen["source"] = str(ow_path)
            gen["mtime_ns"] = int(ow_st.st_mtime_ns)
            gen["targetSize"] = int(st.st_size)
            gen["targetMtimeNs"] = int(st.st_mtime_ns)
            gen["targetSha256"] = sha

    def _write_snapshot(self) -> int:
        lines = []
        file_count = 0
        for root, dirs, files in os.walk(str(self.game_root), followlinks=False):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
            for d in dirs:
                rel = os.path.relpath(os.path.join(root, d), str(self.game_root)).replace("\\", "/")
                lines.append(rel.lower() + "/")
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), str(self.game_root)).replace("\\", "/")
                lines.append(rel.lower())
                file_count += 1
        lines.sort()
        atomic_write_text(self.state_dir / "snapshot.txt", "\n".join(lines) + ("\n" if lines else ""))
        return file_count

    def _build_manifest(self, plan: dict, snapshot_count: int):
        generated = {}
        for rel, gen in plan["generated"].items():
            item = dict(gen)
            item.pop("names", None)
            item.pop("backup", None) if not item.get("backup") else None
            generated[rel] = item
        return {
            "schemaVersion": SCHEMA_VERSION,
            "pluginVersion": PLUGIN_VERSION,
            "profile": self.profile_name,
            "profilePath": str(self.profile_dir),
            "gameRoot": str(self.game_root),
            "gameExecutable": self.game_executable,
            "gameFingerprint": {
                **self._game_fingerprint(),
                "snapshotCount": snapshot_count,
            },
            "state": "Deployed",
            "createdAt": now_iso(),
            "completedAt": now_iso(),
            "modlistHash": self._modlist_hash(),
            "loadOrder": plan["load_order"],
            "entries": plan["entries"],
            "backups": plan["backups"],
            "generated": generated,
            "runtimeCapture": {
                "capturedCount": 0,
                "ignoredCount": 0,
                "overwriteConflicts": [],
                "identityConflicts": [],
            },
            "verification": {
                "quickChecked": len(plan["entries"]),
                "missing": [],
                "sizeMismatch": [],
                "hashSampled": 0,
                "hashMismatch": [],
                "linkMismatch": [],
            },
        }

    def _heal_failed_deploy(self, plan: dict, reason: str):
        self.log(f"Deploy failed: {reason}. Attempting self-heal.")
        data = self._journal_data(plan)
        try:
            restorer = RestoreEngine(
                self.game_root, self.overwrite_dir, self.state_dir,
                self._harvest_filter(), self.log,
            )
            result = restorer.execute(data)
            if result["identity_conflicts"] or result["overwrite_conflicts"] or result["retained_backups"]:
                save_state(self.state_dir, {"state": "Interrupted", "profile": self.profile_name,
                                            "gameRoot": str(self.game_root), "reason": reason})
                return False
            self._cleanup_after_restore(result)
            save_state(self.state_dir, {"state": "Clean", "profile": self.profile_name,
                                        "gameRoot": str(self.game_root)})
            return True
        except Exception as heal_error:
            self.log(f"Self-heal failed: {heal_error}")
            save_state(self.state_dir, {"state": "Interrupted", "profile": self.profile_name,
                                        "gameRoot": str(self.game_root), "reason": reason})
            return False

    def deploy(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            manifest_exists = (self.state_dir / "manifest.json").is_file()
            baseline_present = baseline_exists(self.state_dir)
            baseline_missing = manifest_exists and not baseline_present
            if state in ("Interrupted", "Restoring"):
                raise RuntimeError("Previous operation is incomplete. Run Restore before deploying.")
            if state in ("Deployed", "Dirty"):
                self.log("Existing deployment found; restoring it before the new Deploy.")
                self._restore_transaction()

            plan = self._build_plan()
            if plan["blockers"]:
                raise RuntimeError("Deploy blocked: " + "; ".join(plan["blockers"]))

            baseline_captured = False
            if not baseline_present and not baseline_missing:
                write_baseline(
                    self.state_dir,
                    capture_baseline(self.game_root, self.game_executable, self._harvest_filter()),
                )
                baseline_captured = True

            backups_dir = self.state_dir / "backups"
            if backups_dir.exists() and any(backups_dir.iterdir()):
                raise RuntimeError(f"Stale backup directory exists: {backups_dir}. Run Restore or inspect it first.")
            if backups_dir.exists():
                shutil.rmtree(backups_dir)

            save_state(self.state_dir, {
                "state": "Deploying",
                "profile": self.profile_name,
                "gameRoot": str(self.game_root),
            })
            atomic_write_json(self.state_dir / "journal.txt", self._journal_data(plan))

            placed = 0
            try:
                for key, binfo in plan["backups"].items():
                    target = self.game_root / binfo["preferredPath"]
                    backup_file = self.state_dir / binfo["backupPath"]
                    backup_file.parent.mkdir(parents=True, exist_ok=True)
                    move_path(target, backup_file)

                for key, info in plan["entries"].items():
                    self._place_entry(info)
                    placed += 1

                self._write_generated_outputs(plan)

                snapshot_count = self._write_snapshot()
                manifest = self._build_manifest(plan, snapshot_count)
                atomic_write_json(self.state_dir / "manifest.json", manifest)
                save_state(self.state_dir, {
                    "state": "Deployed",
                    "profile": self.profile_name,
                    "gameRoot": str(self.game_root),
                    "manifestHash": hashlib.sha256(
                        (self.state_dir / "manifest.json").read_bytes()
                    ).hexdigest(),
                })
                remove_file(self.state_dir / "journal.txt")
                copies = sum(1 for e in plan["entries"].values() if e.get("method") == "copy")
                return {
                    "state": "Deployed",
                    "placed": placed,
                    "hardlinks": placed - copies,
                    "copies": copies,
                    "fallback_copies": 0,
                    "backups": len(plan["backups"]),
                    "generated": len(plan["generated"]),
                    "baselineCaptured": baseline_captured,
                    "baselineMissing": baseline_missing,
                    "modlist": plan.get("modlist") or {},
                }
            except Exception as e:
                self._heal_failed_deploy(plan, str(e))
                raise

    # ---------- restore ----------

    def _load_deployment_data(self):
        manifest = self.state_dir / "manifest.json"
        if manifest.is_file():
            return read_json(manifest)
        journal = self.state_dir / "journal.txt"
        if journal.is_file():
            return read_json(journal)
        return None

    def _cleanup_after_restore(self, result: dict):
        backups_dir = self.state_dir / "backups"
        conflicts = result.get("identity_conflicts") or result.get("overwrite_conflicts") or result.get("retained_backups")
        if backups_dir.exists():
            if conflicts:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                retained = self.state_dir / "reports" / f"retained-backups-{stamp}"
                retained.parent.mkdir(parents=True, exist_ok=True)
                if retained.exists():
                    shutil.rmtree(retained)
                shutil.move(str(backups_dir), str(retained))
                result["retained_backups_path"] = retained.relative_to(self.state_dir).as_posix()
            else:
                shutil.rmtree(backups_dir, ignore_errors=True)
        for name in ("manifest.json", "snapshot.txt", "journal.txt"):
            remove_file(self.state_dir / name)

    def _restore_transaction(self):
        state = load_state(self.state_dir).get("state", "Clean")
        if state == "Clean":
            data = self._load_deployment_data()
            if data is None:
                return {"state": "Clean", "removed": 0, "restored": 0, "harvested": 0,
                        "ignored": 0, "whitelisted": 0, "identity_conflicts": [],
                        "overwrite_conflicts": [], "retained_backups": [], "removed_dirs": 0,
                        "generated_removed": 0, "generated_saved": 0, "harvest_skipped": False,
                        "captured_runtime": [], "runtime_replaced": []}
        data = self._load_deployment_data()
        if data is None:
            raise RuntimeError("No deployment manifest or journal found to restore.")
        save_state(self.state_dir, {
            "state": "Restoring",
            "profile": self.profile_name,
            "gameRoot": str(self.game_root),
        })
        try:
            restorer = RestoreEngine(
                self.game_root, self.overwrite_dir, self.state_dir,
                self._harvest_filter(), self.log,
            )
            result = restorer.execute(data)
            self._cleanup_after_restore(result)
            result["state"] = "Clean"
            save_state(self.state_dir, {
                "state": "Clean",
                "profile": self.profile_name,
                "gameRoot": str(self.game_root),
            })
            return result
        except Exception:
            save_state(self.state_dir, {
                "state": "Interrupted",
                "profile": self.profile_name,
                "gameRoot": str(self.game_root),
            })
            raise

    def restore(self):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            return self._restore_transaction()
