"""Deploy and Restore engine for direct-to-game-root Cyberpunk 2077 deployment."""

import hashlib
import os
import shutil
from datetime import datetime
from pathlib import Path

from ..state import (
    InstanceLock,
    atomic_write_json,
    atomic_write_text,
    load_state,
    now_iso,
    read_json,
    save_state,
)
from .baseline import (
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
from .restore_engine import RestoreEngine, identity_matches, move_path, remove_file, sha256_file
from .scanner import GENERATED_MODLIST, scan_profile

PLUGIN_VERSION = "6.4.3"
SCHEMA_VERSION = 1
ONE_GIB = 1024 * 1024 * 1024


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

    def _generated_spec(self, entries: dict):
        names = self._ordered_archive_names(entries)
        if not names:
            return None
        content = self._generated_content(names)
        data = content.encode("utf-8")
        return {
            "method": "copy",
            "source": str(self.overwrite_dir / GENERATED_MODLIST),
            "preferredPath": GENERATED_MODLIST,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "names": names,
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

    def _scan_desired(self):
        hf = self._harvest_filter()
        scan = scan_profile(
            self.mods_dir, self.overwrite_dir, self.profile_dir,
            self.active_mods, hf,
        )
        entries = scan["entries"]
        generated = {}
        gen = self._generated_spec(entries)
        if gen:
            generated[GENERATED_MODLIST] = gen
        return {
            "entries": entries,
            "generated": generated,
            "load_order": scan["load_order"],
            "stats": dict(scan["stats"]),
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

        stats.update({
            "hardlinks": len(deploy_entries),
            "computed_copies": len(generated),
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
        # Remove duplicate blockers while keeping order.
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
        for info in manifest.get("entries", {}).values():
            try:
                src = Path(info["source"])
                st = os.stat(ensure_long_path(src))
                if st.st_size != info.get("size") or st.st_mtime_ns != info.get("mtime_ns"):
                    return True
            except OSError:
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

    # ---------- reconcile ----------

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

    def _collect_ops(self, manifest, desired, target_paths):
        old_entries = manifest.get("entries") or {}
        new_entries = desired["entries"]
        if target_paths is None:
            keys = set(old_entries) | set(new_entries)
        else:
            keys = self._normalize_scope(target_paths)
        keys.discard(GENERATED_MODLIST)
        ops = []
        for key in sorted(keys):
            old = old_entries.get(key)
            new = new_entries.get(key)
            if old is None and new is None:
                continue
            ops.append((key, self._classify_key(key, old, new), old, new))
        return ops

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

    def pending_diff(self, target_paths=None):
        """Read-only list of normalized keys that Redeploy would change."""
        manifest = self.read_manifest()
        if not isinstance(manifest, dict):
            return []
        desired = self._scan_desired()
        ops = self._collect_ops(manifest, desired, target_paths)
        pending = [key for key, op, _old, _new in ops if op != "noop"]
        scope = None if target_paths is None else self._normalize_scope(target_paths)
        check_generated = (
            scope is None
            or GENERATED_MODLIST in scope
            or any(k.startswith("archive/pc/mod/") for k in scope)
        )
        if check_generated and self._generated_changed(manifest, desired):
            pending.append(GENERATED_MODLIST)
        return sorted(set(pending))

    def desired_sources(self, target_paths=None):
        """Return desired winning source paths for the given keys (read-only)."""
        desired = self._scan_desired()
        if target_paths is None:
            keys = set(desired["entries"])
        else:
            keys = self._normalize_scope(target_paths)
        return [
            Path(info["source"])
            for key, info in desired["entries"].items()
            if key in keys
        ]

    def _adopt_existing(self, item, target):
        st = os.stat(ensure_long_path(target))
        item["method"] = "hardlink"
        item["fallbackReason"] = None
        item["inode"] = int(st.st_ino)
        item["dev"] = int(st.st_dev)
        item["nlinkAfterDeploy"] = int(st.st_nlink)
        item["size"] = int(st.st_size)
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

        content = self._generated_content(gen["names"])
        if overwrite.exists():
            if not overwrite.is_file():
                raise RuntimeError(f"Generated overwrite path is not a file: {overwrite}")
            if sha256_file(overwrite) != gen["sha256"]:
                recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / "overwrite-modlist.txt"
                recovery.parent.mkdir(parents=True, exist_ok=True)
                move_path(overwrite, recovery)
        atomic_write_text(overwrite, content)
        if target.exists():
            remove_file(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ensure_long_path(overwrite), ensure_long_path(target))
        st = os.stat(ensure_long_path(target))
        item = {
            "method": "copy",
            "source": str(overwrite),
            "preferredPath": rel,
            "sha256": gen["sha256"],
            "size": len(content.encode("utf-8")),
            "inode": int(st.st_ino),
            "dev": int(st.st_dev),
            "backup": rel if rel in backups else None,
        }
        if old and old.get("overwriteRecovery"):
            item["overwriteRecovery"] = old["overwriteRecovery"]
        generated[rel] = item
        result["generated"] += 1

    def reconcile(self, target_paths=None):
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

            desired = self._scan_desired()
            scope = None if target_paths is None else self._normalize_scope(target_paths)
            ops = self._collect_ops(manifest, desired, target_paths)
            check_generated = (
                scope is None
                or GENERATED_MODLIST in scope
                or any(k.startswith("archive/pc/mod/") for k in scope)
            )
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            result = {
                "state": "Deployed", "adds": 0, "replaces": 0, "repairs": 0,
                "removes": 0, "noops": 0, "backups": 0, "generated": 0,
                "conflicts": [], "recovered": [],
            }
            entries = manifest.setdefault("entries", {})
            backups = manifest.setdefault("backups", {})
            journal = self.state_dir / "reconcile-journal.json"
            atomic_write_json(journal, {
                "timestamp": now_iso(),
                "state": "Reconciling",
                "ops": [[key, op] for key, op, _old, _new in ops if op != "noop"],
                "targets": sorted(scope) if scope is not None else None,
            })
            removed_targets = []
            try:
                for key, op, old, new in ops:
                    if op == "noop":
                        item = dict(new)
                        item["backup"] = key if key in backups else None
                        item["method"] = old.get("method", "hardlink")
                        item["fallbackReason"] = old.get("fallbackReason")
                        self._adopt_existing(item, self.game_root / item["preferredPath"])
                        entries[key] = item
                        result["noops"] += 1
                        continue

                    if op == "add":
                        item = dict(new)
                        item["backup"] = key if key in backups else None
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if is_same_file(target, item["source"]):
                                self._adopt_existing(item, target)
                                entries[key] = item
                                result["adds"] += 1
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
                        item["backup"] = key if key in backups else None
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
                            if is_same_file(target, item["source"]):
                                self._adopt_existing(item, target)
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

                    if op == "repair":
                        item = dict(new)
                        item["backup"] = key if key in backups else None
                        target = self.game_root / item["preferredPath"]
                        if target.exists():
                            if not target.is_file():
                                result["conflicts"].append(key)
                                continue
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
                        if target.exists():
                            if not target.is_file() or not identity_matches(target, old):
                                result["conflicts"].append(key)
                                continue
                            remove_file(target)
                            removed_targets.append(target)
                        entries.pop(key, None)
                        self._restore_backup(key, target, backups)
                        result["removes"] += 1
                        continue

                if check_generated:
                    self._reconcile_generated(desired, manifest, backups, result, stamp)
                if removed_targets:
                    self._prune_empty_parents(removed_targets)
                if scope is None:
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
            data = capture_baseline(self.game_root, self.game_executable)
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

            untracked, _all_dirs = scan_game_tree(self.game_root, baseline, manifest)
            if not untracked:
                return result
            entries = manifest.setdefault("entries", {})
            backups = manifest.setdefault("backups", {})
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
                        }
                        self._adopt_existing(item, src)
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

    def _place_entry(self, info: dict) -> dict:
        source = Path(info["source"])
        target = self.game_root / info["preferredPath"]
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise RuntimeError(f"Target already exists before placement: {target}")
        method = "hardlink"
        fallback = None
        try:
            os.link(ensure_long_path(source), ensure_long_path(target))
            src_st = os.stat(ensure_long_path(source))
            dst_st = os.stat(ensure_long_path(target))
            if src_st.st_ino != dst_st.st_ino or src_st.st_dev != dst_st.st_dev:
                remove_file(target)
                shutil.copy2(ensure_long_path(source), ensure_long_path(target))
                method = "copy"
                fallback = "inode_mismatch"
        except OSError as e:
            if target.exists():
                try:
                    remove_file(target)
                except OSError:
                    pass
            shutil.copy2(ensure_long_path(source), ensure_long_path(target))
            method = "copy"
            fallback = f"{type(e).__name__}: {e}"
        st = os.stat(ensure_long_path(target))
        info["method"] = method
        info["fallbackReason"] = fallback
        info["inode"] = int(st.st_ino)
        info["dev"] = int(st.st_dev)
        info["nlinkAfterDeploy"] = int(st.st_nlink)
        info["size"] = int(st.st_size)
        return info

    def _write_generated_outputs(self, plan: dict):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        for rel, gen in plan["generated"].items():
            content = self._generated_content(gen["names"])
            ow_path = self.overwrite_dir / rel
            if ow_path.exists():
                if not ow_path.is_file():
                    raise RuntimeError(f"Generated overwrite path is not a file: {ow_path}")
                if sha256_file(ow_path) != gen["sha256"]:
                    recovery = self.state_dir / "reports" / f"recovery-{stamp}" / f"overwrite-{Path(rel).name}"
                    recovery.parent.mkdir(parents=True, exist_ok=True)
                    move_path(ow_path, recovery)
                    gen["overwriteRecovery"] = recovery.relative_to(self.state_dir).as_posix()
            atomic_write_text(ow_path, content)
            target = self.game_root / gen["preferredPath"]
            if target.exists():
                remove_file(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ensure_long_path(ow_path), ensure_long_path(target))
            st = os.stat(ensure_long_path(target))
            gen["inode"] = int(st.st_ino)
            gen["dev"] = int(st.st_dev)
            gen["size"] = int(st.st_size)
            gen["method"] = "copy"
            gen["source"] = str(ow_path)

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
                write_baseline(self.state_dir, capture_baseline(self.game_root, self.game_executable))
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
                # Backups first, crash-safe.
                for key, binfo in plan["backups"].items():
                    target = self.game_root / binfo["preferredPath"]
                    backup_file = self.state_dir / binfo["backupPath"]
                    backup_file.parent.mkdir(parents=True, exist_ok=True)
                    move_path(target, backup_file)

                # Place every winning mod file as a hardlink (copy fallback only on failure).
                for key, info in plan["entries"].items():
                    self._place_entry(info)
                    placed += 1

                # Generated files are the only normal copy.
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
                fallback_copies = sum(1 for e in plan["entries"].values() if e.get("method") == "copy")
                return {
                    "state": "Deployed",
                    "placed": placed,
                    "hardlinks": placed - fallback_copies,
                    "fallback_copies": fallback_copies,
                    "backups": len(plan["backups"]),
                    "generated": len(plan["generated"]),
                    "baselineCaptured": baseline_captured,
                    "baselineMissing": baseline_missing,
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
                        "generated_removed": 0, "generated_saved": 0, "harvest_skipped": False}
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
