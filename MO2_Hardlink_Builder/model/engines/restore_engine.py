"""Restore engine: remove deployed paths, restore vanilla backups, sweep to overwrite."""

import errno
import hashlib
import os
import shutil
import stat as stat_module
import time
from datetime import datetime
from pathlib import Path

from .baseline import (
    baseline_stale_reason,
    is_link_or_junction,
    load_baseline,
    load_kept_keys,
    move_collision_safe,
    prune_empty_dirs,
    scan_game_tree,
)
from .path_utils import ensure_long_path, is_same_file, long_exists, long_is_dir, long_is_file, normalize_key
from .scanner import link_method_for_key

GENERATED_MODLIST = "archive/pc/mod/modlist.txt"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(ensure_long_path(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_writable(path: Path) -> None:
    try:
        st = os.stat(ensure_long_path(path))
        os.chmod(ensure_long_path(path), st.st_mode | stat_module.S_IWRITE)
    except OSError:
        pass


def move_path(src: Path, dst: Path) -> None:
    src = Path(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(ensure_long_path(src), ensure_long_path(dst))
    except OSError as exc:
        cross_volume = getattr(exc, "errno", None) == errno.EXDEV or getattr(exc, "winerror", None) == 17
        if not cross_volume:
            raise
        tmp = dst.with_name(dst.name + f".tmp-{os.getpid()}-{time.time_ns()}")
        try:
            with open(ensure_long_path(src), "rb") as source, open(ensure_long_path(tmp), "wb") as target:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            try:
                shutil.copystat(ensure_long_path(src), ensure_long_path(tmp))
            except OSError:
                pass
            make_writable(dst)
            os.replace(ensure_long_path(tmp), ensure_long_path(dst))
            os.unlink(ensure_long_path(src))
        finally:
            try:
                if os.path.exists(ensure_long_path(tmp)):
                    os.unlink(ensure_long_path(tmp))
            except OSError:
                pass


def remove_file(path: Path) -> None:
    try:
        os.unlink(ensure_long_path(path))
    except FileNotFoundError:
        pass


def identity_matches(target: Path, info: dict) -> bool:
    try:
        st = os.stat(ensure_long_path(target))
    except OSError:
        return False
    if not stat_module.S_ISREG(st.st_mode) or getattr(st, "st_nlink", 0) < 1:
        return False
    inode = info.get("inode")
    if inode:
        if int(st.st_ino) != int(inode):
            return False
        dev = info.get("dev")
        if dev is not None and int(st.st_dev) != int(dev):
            return False
        return True
    source = Path(info.get("source", ""))
    try:
        src_st = os.stat(ensure_long_path(source))
    except OSError:
        return False
    if st.st_ino == src_st.st_ino and st.st_dev == src_st.st_dev:
        return True
    if is_same_file(target, source):
        return True
    try:
        return st.st_size == info.get("size") and sha256_file(target) == sha256_file(source)
    except OSError:
        return False


def copy_identity_matches(target: Path, info: dict) -> bool:
    try:
        st = os.stat(ensure_long_path(target))
    except OSError:
        return False
    if not stat_module.S_ISREG(st.st_mode) or getattr(st, "st_nlink", 0) < 1:
        return False
    stored_sha = info.get("targetSha256")
    if stored_sha:
        try:
            if st.st_size != int(info.get("targetSize", st.st_size)):
                return False
            return sha256_file(target) == stored_sha
        except OSError:
            return False
    source = Path(info.get("source", ""))
    try:
        if is_same_file(target, source):
            return True
        src_st = os.stat(ensure_long_path(source))
    except OSError:
        return False
    if st.st_size != src_st.st_size:
        return False
    try:
        return sha256_file(target) == sha256_file(source)
    except OSError:
        return False


def verify_backup_file(path: Path, binfo: dict):
    """Return (ok, reason) for a recorded backup file."""
    path = Path(path)
    if not isinstance(binfo, dict):
        return False, "no-backup-record"
    try:
        st = os.stat(ensure_long_path(path))
    except OSError:
        return False, "missing"
    if not stat_module.S_ISREG(st.st_mode):
        return False, "not-regular"
    expected = binfo.get("sha256")
    if not expected:
        return False, "missing-sha"
    try:
        actual = sha256_file(path)
    except OSError:
        return False, "unreadable"
    if actual != expected:
        return False, "sha-mismatch"
    if "size" in binfo and int(st.st_size) != int(binfo.get("size")):
        return False, "size-mismatch"
    return True, "ok"


def remove_redundant_game_link(game_link: Path, overwrite_file: Path) -> bool:
    """Unlink the game link only when it still shares overwrite's file identity."""
    if not long_is_file(overwrite_file) or not is_same_file(game_link, overwrite_file):
        return False
    remove_file(game_link)
    return True


def copy_target_modified(target: Path, info: dict) -> bool:
    """True when a deployed copy's target bytes differ from its manifest record."""
    try:
        st = os.stat(ensure_long_path(target))
    except OSError:
        return False
    stored_sha = info.get("targetSha256")
    if stored_sha:
        stored_size = info.get("targetSize", info.get("size"))
        stored_mtime = info.get("targetMtimeNs", info.get("mtime_ns"))
        if st.st_size == stored_size and st.st_mtime_ns == stored_mtime:
            return False
        try:
            return sha256_file(target) != stored_sha
        except OSError:
            return True
    source = Path(info.get("source", ""))
    try:
        if is_same_file(target, source):
            return False
        return sha256_file(target) != sha256_file(source)
    except OSError:
        return True


def _within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


class RestoreEngine:
    def __init__(self, game_root, overwrite_dir, state_dir, harvest_filter, log_fn=None):
        self.game_root = Path(game_root)
        self.overwrite_dir = Path(overwrite_dir)
        self.state_dir = Path(state_dir)
        self.harvest_filter = harvest_filter
        self.log = log_fn or (lambda _msg: None)

    def _identity_matches(self, target: Path, info: dict) -> bool:
        return identity_matches(target, info)

    def _has_restorable_backup(self, key, backups) -> bool:
        ok, _reason = self._verify_backup(key, backups)
        return ok

    def _verify_backup(self, key, backups):
        binfo = (backups or {}).get(key)
        if not isinstance(binfo, dict):
            return False, "missing"
        backup_rel = binfo.get("backupPath") or f"backups/{key}"
        return verify_backup_file(self.state_dir / backup_rel, binfo)

    def _entry_method(self, key, info):
        return info.get("method") or link_method_for_key(key)

    def _restore_copy_target(self, key, info, target, result, recovery_root, reports_dir, stamp, remember_parents):
        rel_target = info.get("preferredPath", key)
        ow_dest = self.overwrite_dir / rel_target
        source = Path(info.get("source", ""))
        overwrite_owned = info.get("mod") == "Overwrite" or _within(source, self.overwrite_dir)
        if copy_target_modified(target, info):
            if overwrite_owned:
                backup = reports_dir / f"runtime-replaced-{stamp}" / rel_target
                backup.parent.mkdir(parents=True, exist_ok=True)
                if long_exists(ow_dest) and not is_same_file(target, ow_dest):
                    make_writable(ow_dest)
                    shutil.copy2(ensure_long_path(ow_dest), ensure_long_path(backup))
                if long_exists(ow_dest) and is_same_file(target, ow_dest):
                    remove_file(target)
                else:
                    make_writable(target)
                    make_writable(ow_dest)
                    move_path(target, ow_dest)
                result["runtime_replaced"].append(key)
                result["captured_runtime"].append(key)
            else:
                action = move_collision_safe(target, ow_dest, recovery_root, rel_target)
                if action == "samefile":
                    if remove_redundant_game_link(target, ow_dest):
                        result["samefile_removed"].append(key)
                    else:
                        result["samefile_skipped"].append(key)
                else:
                    result["captured_runtime"].append(key)
                    result["harvested"] += 1
                    if action == "conflict":
                        result["overwrite_conflicts"].append(rel_target)
            remember_parents(target)
            result["removed"] += 1
            return
        remove_file(target)
        remember_parents(target)
        result["removed"] += 1

    def preview(self, data: dict) -> dict:
        """Read-only Restore plan. Never creates, moves, or deletes files."""
        entries = data.get("entries", {})
        generated = data.get("generated", {})
        backups = data.get("backups", {})
        result = {
            "state": "Preview",
            "planned_remove": [],
            "planned_restore": [],
            "planned_capture": [],
            "protected_blocked": [],
            "protected_basegame_deletions": 0,
            "overwrite_conflicts": [],
            "identity_conflicts": [],
            "sweep_skipped": None,
            "baselineStale": None,
            "ignored_noise": [],
            "missing_entries": [],
        }
        baseline = load_baseline(self.state_dir)
        baseline_keys = set((baseline or {}).get("files") or {})
        for key, info in entries.items():
            target = self.game_root / info.get("preferredPath", info.get("preferred_path", key))
            if not long_exists(target):
                result["missing_entries"].append(key)
                continue
            if not long_is_file(target):
                result["identity_conflicts"].append(key)
                continue
            if normalize_key(key) in baseline_keys and not self._has_restorable_backup(key, backups):
                result["protected_blocked"].append(key)
                result["identity_conflicts"].append(key)
                continue
            method = self._entry_method(key, info)
            if method == "copy":
                if copy_target_modified(target, info):
                    result["planned_capture"].append(key)
                elif copy_identity_matches(target, info):
                    result["planned_remove"].append(key)
                else:
                    result["identity_conflicts"].append(key)
            elif self._identity_matches(target, info):
                result["planned_remove"].append(key)
            else:
                result["planned_capture"].append(key)
        for rel, gen in generated.items():
            target = self.game_root / gen.get("preferredPath", rel)
            if not long_exists(target):
                result["missing_entries"].append(rel)
                continue
            if not long_is_file(target):
                result["identity_conflicts"].append(rel)
                continue
            expected = gen.get("sha256")
            if not expected:
                result["protected_blocked"].append(rel)
                result["identity_conflicts"].append(rel)
                continue
            try:
                actual = sha256_file(target)
            except OSError:
                result["identity_conflicts"].append(rel)
                continue
            if actual == expected:
                result["planned_remove"].append(rel)
            else:
                result["planned_capture"].append(rel)
        verified_backups = set()
        for key, binfo in backups.items():
            backup_rel = binfo.get("backupPath") or f"backups/{key}"
            backup_file = self.state_dir / backup_rel
            ok, _reason = verify_backup_file(backup_file, binfo)
            if not ok:
                continue
            verified_backups.add(key)
            target = self.game_root / binfo.get("preferredPath", key)
            if not long_exists(target):
                result["planned_restore"].append(key)
        if baseline is None:
            result["sweep_skipped"] = "baseline-missing"
        else:
            stale = baseline_stale_reason(baseline, self.game_root, baseline.get("gameExecutable"))
            if stale:
                result["sweep_skipped"] = "baseline-stale"
                result["baselineStale"] = stale
            else:
                noise = []
                untracked, _all_dirs = scan_game_tree(
                    self.game_root, baseline, data, self.harvest_filter, noise_out=noise,
                    kept_keys=load_kept_keys(self.state_dir),
                )
                result["ignored_noise"] = sorted(str(rel) for rel, _key in noise)
                for rel, key in untracked:
                    src = self.game_root / rel
                    dst = self.overwrite_dir / rel
                    if long_exists(dst):
                        if is_same_file(src, dst):
                            result["planned_remove"].append(key)
                        else:
                            result["overwrite_conflicts"].append(rel)
                            result["planned_capture"].append(key)
                    else:
                        result["planned_capture"].append(key)
        result["protected_basegame_deletions"] = sum(
            1 for key in result["planned_remove"]
            if normalize_key(key) in baseline_keys
            and normalize_key(key) not in verified_backups
            and key not in result["planned_restore"]
        )
        return result

    def execute(self, data: dict, relink_after_capture: bool = False, resolutions=None) -> dict:
        entries = data.get("entries", {})
        generated = data.get("generated", {})
        backups = data.get("backups", {})
        result = {
            "removed": 0,
            "restored": 0,
            "harvested": 0,
            "ignored": 0,
            "whitelisted": 0,
            "identity_conflicts": [],
            "overwrite_conflicts": [],
            "retained_backups": [],
            "removed_dirs": 0,
            "generated_removed": 0,
            "generated_saved": 0,
            "harvest_skipped": False,
            "captured_runtime": [],
            "runtime_replaced": [],
            "samefile_skipped": [],
            "samefile_removed": [],
            "sweep_skipped": None,
            "baselineStale": None,
            "sweep_failures": [],
            "moved_to_overwrite": 0,
            "protected_blocked": [],
            "protected_basegame_deletions": 0,
            "deleted_unmanaged": 0,
            "cleaned_noise": 0,
            "removed_dirs": 0,
            "remaining_dirs": 0,
            "folder_cleanup_skipped": None,
            "relink_after_capture": bool(relink_after_capture),
        }
        result["runtimeCapture"] = result["captured_runtime"]
        reports_dir = self.state_dir / "reports"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        recovery_root = reports_dir / f"overwrite-conflicts-{stamp}"
        deploy_parent_dirs = set()
        runtime_parent_dirs = set()
        baseline = load_baseline(self.state_dir)
        baseline_keys = set((baseline or {}).get("files") or {})
        actions = {normalize_key(k): v for k, v in (resolutions or {}).items()}

        def remember_parents(target: Path):
            try:
                rel_parent = target.parent.relative_to(self.game_root)
            except ValueError:
                return
            parts = rel_parent.parts
            for i in range(1, len(parts) + 1):
                deploy_parent_dirs.add("/".join(parts[:i]))

        def remember_runtime_parent(target: Path):
            try:
                rel_parent = target.parent.relative_to(self.game_root)
            except ValueError:
                return
            parts = rel_parent.parts
            for i in range(1, len(parts) + 1):
                runtime_parent_dirs.add("/".join(parts[:i]))

        # 1. Remove deployed entries when their identity still matches.
        for key, info in entries.items():
            target = self.game_root / info.get("preferredPath", info.get("preferred_path", key))
            if not long_exists(target):
                continue
            if not long_is_file(target):
                result["identity_conflicts"].append(key)
                continue
            action = actions.get(normalize_key(key))
            if action == "ignore":
                result["ignored"] += 1
                if normalize_key(key) in baseline_keys or key in backups:
                    result["retained_backups"].append(key)
                continue
            if normalize_key(key) in baseline_keys and not self._has_restorable_backup(key, backups):
                # Baseline file without a verified backup is not ours to unlink.
                result["protected_blocked"].append(key)
                result["identity_conflicts"].append(key)
                continue
            method = self._entry_method(key, info)
            if method == "copy":
                if not copy_target_modified(target, info) and not copy_identity_matches(target, info):
                    result["identity_conflicts"].append(key)
                    continue
                try:
                    self._restore_copy_target(
                        key, info, target, result, recovery_root,
                        reports_dir, stamp, remember_parents,
                    )
                except OSError as exc:
                    result["identity_conflicts"].append(key)
                    result["sweep_failures"].append({"key": key, "error": str(exc)})
                continue
            if self._identity_matches(target, info):
                remember_parents(target)
                remove_file(target)
                result["removed"] += 1
            else:
                rel_target = info.get("preferredPath", key)
                try:
                    action = move_collision_safe(
                        target, self.overwrite_dir / rel_target, recovery_root, rel_target
                    )
                    if action == "samefile":
                        if remove_redundant_game_link(target, self.overwrite_dir / rel_target):
                            result["samefile_removed"].append(key)
                            remember_parents(target)
                        else:
                            result["samefile_skipped"].append(key)
                    else:
                        result["captured_runtime"].append(key)
                        remember_parents(target)
                        if action == "conflict":
                            result["overwrite_conflicts"].append(rel_target)
                except OSError as exc:
                    result["identity_conflicts"].append(key)
                    result["sweep_failures"].append({"key": key, "error": str(exc)})

        # 2. Remove or preserve the generated archive modlist.
        for rel, gen in generated.items():
            action = actions.get(normalize_key(rel))
            if action == "ignore":
                result["ignored"] += 1
                continue
            target = self.game_root / gen.get("preferredPath", rel)
            expected = gen.get("sha256")
            if long_is_file(target):
                if not expected:
                    result["protected_blocked"].append(rel)
                    result["identity_conflicts"].append(rel)
                    continue
                actual = sha256_file(target)
                if actual != expected:
                    ow_dest = self.overwrite_dir / rel
                    ow_dest.parent.mkdir(parents=True, exist_ok=True)
                    if action == "keep_both" or (long_exists(ow_dest) and sha256_file(ow_dest) != actual):
                        conflict = recovery_root / rel
                        conflict.parent.mkdir(parents=True, exist_ok=True)
                        move_path(target, conflict)
                        result["overwrite_conflicts"].append(rel)
                        result["generated_removed"] += 1
                        remember_parents(target)
                        continue
                    shutil.copy2(ensure_long_path(target), ensure_long_path(ow_dest))
                    result["generated_saved"] += 1
                remove_file(target)
                result["generated_removed"] += 1
                remember_parents(target)
            ow_dest = self.overwrite_dir / rel
            if long_is_file(ow_dest) and expected and sha256_file(ow_dest) == expected:
                remove_file(ow_dest)
                result.setdefault("generated_overwrite_removed", 0)
                result["generated_overwrite_removed"] += 1
            recovery = gen.get("overwriteRecovery")
            if recovery:
                saved = self.state_dir / recovery
                if long_is_file(saved):
                    ow_dest.parent.mkdir(parents=True, exist_ok=True)
                    move_path(saved, ow_dest)

        # 3. Restore vanilla backups where the target is free.
        backups_dir = self.state_dir / "backups"
        for key, binfo in backups.items():
            target_rel = binfo.get("preferredPath", key)
            target = self.game_root / target_rel
            backup_rel = binfo.get("backupPath") or f"backups/{key}"
            backup_file = self.state_dir / backup_rel
            if not long_is_file(backup_file):
                continue
            if long_exists(target):
                result["retained_backups"].append(key)
                continue
            move_path(backup_file, target)
            result["restored"] += 1

        # 4. Clean-baseline sweep: move every untracked game file to overwrite.
        if baseline is None:
            result["sweep_skipped"] = "baseline-missing"
            result["harvest_skipped"] = True
            result["folder_cleanup_skipped"] = "baseline-missing"
            return result
        stale = baseline_stale_reason(baseline, self.game_root, baseline.get("gameExecutable"))
        if stale:
            result["sweep_skipped"] = "baseline-stale"
            result["baselineStale"] = stale
            result["harvest_skipped"] = True
            result["folder_cleanup_skipped"] = "baseline-stale"
            return result
        noise = []
        untracked, all_dirs = scan_game_tree(
            self.game_root, baseline, data, self.harvest_filter, noise_out=noise,
            kept_keys=load_kept_keys(self.state_dir),
        )
        for rel, key in untracked:
            requested = actions.get(normalize_key(key))
            if requested == "ignore":
                result["ignored"] += 1
                continue
            src = self.game_root / rel
            if requested == "delete":
                if normalize_key(key) in baseline_keys:
                    result["protected_blocked"].append(key)
                    continue
                try:
                    remove_file(src)
                    result["deleted_unmanaged"] += 1
                    remember_runtime_parent(src)
                except OSError as exc:
                    result["sweep_failures"].append({"key": key, "error": str(exc)})
                continue
            dst = self.overwrite_dir / rel
            try:
                action = move_collision_safe(src, dst, recovery_root, rel)
            except OSError as exc:
                result["sweep_failures"].append({"key": key, "error": str(exc)})
                continue
            if action == "moved":
                result["harvested"] += 1
                result["moved_to_overwrite"] += 1
                remember_runtime_parent(src)
            elif action == "samefile":
                if remove_redundant_game_link(src, dst):
                    result["samefile_removed"].append(key)
                    remember_runtime_parent(src)
                else:
                    result["samefile_skipped"].append(key)
            else:
                result["overwrite_conflicts"].append(rel)
                if not long_exists(src):
                    remember_runtime_parent(src)

        for rel, key in noise:
            if actions.get(normalize_key(key)) != "delete":
                continue
            if normalize_key(key) in baseline_keys:
                result["protected_blocked"].append(key)
                continue
            src = self.game_root / rel
            try:
                remove_file(src)
                result["cleaned_noise"] += 1
                remember_runtime_parent(src)
            except OSError as exc:
                result["sweep_failures"].append({"key": key, "error": str(exc)})

        # 5. After the sweep, prune every empty non-baseline folder seen by the scan.
        baseline_dirs = set(baseline.get("dirs") or [])
        result["removed_dirs"] = prune_empty_dirs(
            self.game_root, all_dirs, baseline_dirs
        )
        remaining = 0
        for rel_dir in all_dirs:
            if normalize_key(rel_dir) + "/" in baseline_dirs:
                continue
            target = Path(ensure_long_path(self.game_root / rel_dir))
            if long_is_dir(target) and not is_link_or_junction(target):
                try:
                    if any(target.iterdir()):
                        remaining += 1
                except OSError:
                    pass
        result["remaining_dirs"] = remaining
        return result
