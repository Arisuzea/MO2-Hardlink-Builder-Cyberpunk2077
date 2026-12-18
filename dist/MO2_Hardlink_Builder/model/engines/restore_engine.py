"""Restore engine: remove deployed paths, restore vanilla backups, harvest new files."""

import hashlib
import os
import shutil
from datetime import datetime
from pathlib import Path

from .path_utils import ensure_long_path, is_same_file

GENERATED_MODLIST = "archive/pc/mod/modlist.txt"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(ensure_long_path(path), "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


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


def is_whitelisted(rel_lower: str) -> bool:
    rel = rel_lower.lower()
    return (
        rel in ("r6/cache/tweakdb.bin", "r6/cache/tweakdb_ep1.bin")
        or rel.startswith("archive/pc/content/")
        or rel.startswith("archive/pc/ep1/")
    )


class RestoreEngine:
    def __init__(self, game_root, overwrite_dir, state_dir, harvest_filter, log_fn=None):
        self.game_root = Path(game_root)
        self.overwrite_dir = Path(overwrite_dir)
        self.state_dir = Path(state_dir)
        self.harvest_filter = harvest_filter
        self.log = log_fn or (lambda _msg: None)

    def _identity_matches(self, target: Path, info: dict) -> bool:
        return identity_matches(target, info)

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
        }
        reports_dir = self.state_dir / "reports"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        recovery_root = reports_dir / f"recovery-{stamp}"
        deploy_parent_dirs = set()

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
            if self._identity_matches(target, info):
                remember_parents(target)
                remove_file(target)
                result["removed"] += 1
            else:
                result["identity_conflicts"].append(key)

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

        # 4. Snapshot path diff harvest.
        snapshot_file = self.state_dir / "snapshot.txt"
        if not snapshot_file.is_file():
            result["harvest_skipped"] = True
            return result
        known = set()
        known_dirs = set()
        try:
            for line in snapshot_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                low = line.replace("\\", "/").lower()
                if low.endswith("/"):
                    known_dirs.add(low.rstrip("/"))
                else:
                    known.add(low)
        except OSError:
            result["harvest_skipped"] = True
            return result

        matched_known = 0
        candidate_rels = []
        all_dirs = []
        root_str = str(self.game_root)
        for root, dirs, files in os.walk(root_str, followlinks=False):
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
            for d in dirs:
                rel_dir = os.path.relpath(os.path.join(root, d), root_str).replace("\\", "/")
                all_dirs.append(rel_dir)
            for file_name in files:
                full = Path(root) / file_name
                rel = os.path.relpath(str(full), root_str).replace("\\", "/")
                low = rel.lower()
                if low in known:
                    matched_known += 1
                    continue
                if is_whitelisted(low):
                    result["whitelisted"] += 1
                    continue
                if self.harvest_filter.is_path_excluded(low):
                    result["ignored"] += 1
                    continue
                candidate_rels.append(rel)

        total_files = matched_known + len(candidate_rels)
        if total_files >= 20 and matched_known / total_files < 0.10:
            result["harvest_skipped"] = True
            self.log(
                f"Snapshot overlap too low ({matched_known}/{total_files}); skipping harvest."
            )
            return result

        for rel in candidate_rels:
            src = self.game_root / rel
            dst = self.overwrite_dir / rel
            if dst.exists():
                if dst.is_file():
                    try:
                        equal = sha256_file(dst) == sha256_file(src)
                    except OSError:
                        equal = False
                    if equal:
                        remove_file(src)
                        continue
                conflict = recovery_root / rel
                conflict.parent.mkdir(parents=True, exist_ok=True)
                move_path(src, conflict)
                result["overwrite_conflicts"].append(rel)
            else:
                move_path(src, dst)
                result["harvested"] += 1

        # 5. Remove empty directories left by deployed paths or created at runtime.
        prune_dirs = set(deploy_parent_dirs)
        for rel_dir in all_dirs:
            if rel_dir.lower() not in known_dirs:
                prune_dirs.add(rel_dir)
        for rel_dir in sorted(prune_dirs, key=lambda p: p.count("/"), reverse=True):
            path = self.game_root / rel_dir
            try:
                if path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
                    result["removed_dirs"] += 1
            except OSError:
                pass
        return result
