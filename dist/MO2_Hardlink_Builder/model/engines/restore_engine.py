"""Restore engine: remove deployed paths, restore vanilla backups, sweep to overwrite."""

import hashlib
import os
import shutil
import stat as stat_module
from datetime import datetime
from pathlib import Path

from .baseline import (
    baseline_stale_reason,
    load_baseline,
    move_collision_safe,
    prune_empty_dirs,
    scan_game_tree,
)
from .path_utils import ensure_long_path, is_same_file, normalize_key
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
    except OSError:
        tmp = dst.with_name(dst.name + f".tmp-{os.getpid()}")
        shutil.copy2(ensure_long_path(src), ensure_long_path(tmp))
        os.replace(ensure_long_path(tmp), ensure_long_path(dst))
        try:
            os.unlink(ensure_long_path(src))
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
    if st.st_ino == src_st.st_ino or is_same_file(target, source):
        return True
    try:
        return st.st_size == info.get("size") and sha256_file(target) == sha256_file(source)
    except OSError:
        return False


def remove_redundant_game_link(game_link: Path, overwrite_file: Path) -> bool:
    """Unlink the game link only when it still shares overwrite's file identity."""
    if not overwrite_file.is_file() or not is_same_file(game_link, overwrite_file):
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
        binfo = (backups or {}).get(key)
        if not isinstance(binfo, dict):
            return False
        backup_rel = binfo.get("backupPath") or f"backups/{key}"
        return (self.state_dir / backup_rel).is_file()

    def _restore_copy_target(self, key, info, target, result, recovery_root, reports_dir, stamp, remember_parents):
        rel_target = info.get("preferredPath", key)
        ow_dest = self.overwrite_dir / rel_target
        source = Path(info.get("source", ""))
        overwrite_owned = info.get("mod") == "Overwrite" or _within(source, self.overwrite_dir)
        if copy_target_modified(target, info):
            if overwrite_owned:
                backup = reports_dir / f"runtime-replaced-{stamp}" / rel_target
                backup.parent.mkdir(parents=True, exist_ok=True)
                if ow_dest.exists() and not is_same_file(target, ow_dest):
                    make_writable(ow_dest)
                    shutil.copy2(ensure_long_path(ow_dest), ensure_long_path(backup))
                if ow_dest.exists() and is_same_file(target, ow_dest):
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

    def execute(self, data: dict) -> dict:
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
        }
        reports_dir = self.state_dir / "reports"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        recovery_root = reports_dir / f"overwrite-conflicts-{stamp}"
        deploy_parent_dirs = set()
        baseline = load_baseline(self.state_dir)
        baseline_keys = set((baseline or {}).get("files") or {})

        def remember_parents(target: Path):
            try:
                rel_parent = target.parent.relative_to(self.game_root)
            except ValueError:
                return
            parts = rel_parent.parts
            for i in range(1, len(parts) + 1):
                deploy_parent_dirs.add("/".join(parts[:i]))

        # 1. Remove deployed entries when their identity still matches.
        for key, info in entries.items():
            target = self.game_root / info.get("preferredPath", info.get("preferred_path", key))
            if not target.exists():
                continue
            if not target.is_file():
                result["identity_conflicts"].append(key)
                continue
            if normalize_key(key) in baseline_keys and not self._has_restorable_backup(key, backups):
                # Baseline file with no backup is not ours to unlink.
                result["identity_conflicts"].append(key)
                continue
            if link_method_for_key(key) == "copy":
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
            target = self.game_root / gen.get("preferredPath", rel)
            expected = gen.get("sha256")
            if target.is_file():
                actual = sha256_file(target)
                if expected and actual != expected:
                    ow_dest = self.overwrite_dir / rel
                    ow_dest.parent.mkdir(parents=True, exist_ok=True)
                    if ow_dest.exists() and sha256_file(ow_dest) != actual:
                        conflict = recovery_root / rel
                        conflict.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(ensure_long_path(target), ensure_long_path(conflict))
                        result["overwrite_conflicts"].append(rel)
                    shutil.copy2(ensure_long_path(target), ensure_long_path(ow_dest))
                    result["generated_saved"] += 1
                remove_file(target)
                result["generated_removed"] += 1
                remember_parents(target)
            ow_dest = self.overwrite_dir / rel
            if ow_dest.is_file() and expected and sha256_file(ow_dest) == expected:
                remove_file(ow_dest)
                result.setdefault("generated_overwrite_removed", 0)
                result["generated_overwrite_removed"] += 1
            recovery = gen.get("overwriteRecovery")
            if recovery:
                saved = self.state_dir / recovery
                if saved.is_file():
                    ow_dest.parent.mkdir(parents=True, exist_ok=True)
                    move_path(saved, ow_dest)

        # 3. Restore vanilla backups where the target is free.
        backups_dir = self.state_dir / "backups"
        for key, binfo in backups.items():
            target_rel = binfo.get("preferredPath", key)
            target = self.game_root / target_rel
            backup_rel = binfo.get("backupPath") or f"backups/{key}"
            backup_file = self.state_dir / backup_rel
            if not backup_file.is_file():
                continue
            if target.exists():
                result["retained_backups"].append(key)
                continue
            move_path(backup_file, target)
            result["restored"] += 1

        # 4. Clean-baseline sweep: move every untracked game file to overwrite.
        if baseline is None:
            result["sweep_skipped"] = "baseline-missing"
            result["harvest_skipped"] = True
            return result
        stale = baseline_stale_reason(baseline, self.game_root, baseline.get("gameExecutable"))
        if stale:
            result["sweep_skipped"] = "baseline-stale"
            result["baselineStale"] = stale
            result["harvest_skipped"] = True
            return result
        untracked, all_dirs = scan_game_tree(
            self.game_root, baseline, data, self.harvest_filter
        )
        for rel, key in untracked:
            src = self.game_root / rel
            dst = self.overwrite_dir / rel
            try:
                action = move_collision_safe(src, dst, recovery_root, rel)
            except OSError as exc:
                result["sweep_failures"].append({"key": key, "error": str(exc)})
                continue
            if action == "moved":
                result["harvested"] += 1
                result["moved_to_overwrite"] += 1
            elif action == "samefile":
                if remove_redundant_game_link(src, dst):
                    result["samefile_removed"].append(key)
                else:
                    result["samefile_skipped"].append(key)
            else:
                result["overwrite_conflicts"].append(rel)

        # 5. Remove empty directories created by deploy or runtime, never baseline dirs.
        candidate_dirs = set(deploy_parent_dirs) | set(all_dirs)
        result["removed_dirs"] = prune_empty_dirs(
            self.game_root, candidate_dirs, baseline.get("dirs") or []
        )
        return result
