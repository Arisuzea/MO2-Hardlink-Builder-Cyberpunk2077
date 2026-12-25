"""Deploy and Restore engine for direct-to-game-root Cyberpunk 2077 deployment."""

import difflib
import hashlib
import itertools
import os
import shutil
import stat as stat_module
import time
import uuid
from datetime import datetime
from pathlib import Path

from ..state import (
    InstanceLock,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    load_state,
    now_iso,
    other_active_profile,
    other_profile_block_message,
    pid_running,
    read_json,
    save_state,
)
from .baseline import (
    BASELINE_FILE,
    baseline_exists,
    baseline_stale_reason,
    capture_baseline,
    exe_fingerprint,
    is_mod_only_key,
    is_protected_key,
    load_baseline,
    load_kept_keys,
    move_to_overwrite,
    prune_empty_dirs,
    scan_game_tree,
    scan_unclean_tree,
    write_baseline,
    write_kept_keys,
)
from .diagnostics import filesystem_name, free_bytes, running_processes, same_volume
from .harvest_filter import DEFAULT_FILTER_PATH, HarvestFilter
from .path_utils import (
    ensure_long_path,
    is_same_file,
    long_exists,
    long_is_dir,
    long_is_file,
    normalize_key,
)
from .restore_engine import (
    RestoreEngine,
    copy_target_modified,
    identity_matches,
    make_writable,
    move_path,
    remove_file,
    remove_redundant_game_link,
    sha256_file,
)
from .scanner import (
    GENERATED_MODLIST,
    classify_mutable,
    collect_mod_keys,
    is_separator_name,
    link_method_for_key,
    scan_profile,
)

from ..version import PLUGIN_VERSION_TEXT

SCHEMA_VERSION = 1
RUN_SESSION_FILE = "run_session.json"
LAST_SWEEP_FILE = "last_sweep.json"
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


def _ignored_unmanaged_match(manifest, key, sig):
    record = (manifest.get("ignoredUnmanaged") or {}).get(key)
    return (
        isinstance(record, dict)
        and sig is not None
        and (record.get("size"), record.get("mtimeNs")) == sig
    )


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

    def _mod_inode_set(self):
        inodes = set()
        for base in (self.mods_dir, self.overwrite_dir):
            if not long_is_dir(base):
                continue
            for root, _dirs, files in os.walk(str(base), followlinks=False):
                for name in files:
                    try:
                        st = os.stat(ensure_long_path(Path(root) / name))
                    except OSError:
                        continue
                    if st.st_nlink >= 1:
                        inodes.add((int(st.st_dev), int(st.st_ino)))
        return inodes

    def _refuse_other_profile(self):
        other = other_active_profile(self.state_dir, self.profile_dir.parent)
        if other is not None:
            raise RuntimeError(other_profile_block_message(other))

    def _active_run_session(self):
        path = self.state_dir / RUN_SESSION_FILE
        if not long_is_file(path):
            return None
        data = read_json(path, default=None)
        if isinstance(data, dict) and not data.get("exitSeen", False):
            return data
        return None

    def begin_run_session(self, launch_source="mo2", pid=None):
        self.state_dir.mkdir(parents=True, exist_ok=True)
        state = load_state(self.state_dir).get("state", "Clean")
        data = {
            "sessionId": uuid.uuid4().hex,
            "launchSource": str(launch_source),
            "pid": int(pid) if pid else None,
            "startedAt": now_iso(),
            "exitSeen": False,
            "exeFingerprint": exe_fingerprint(self.game_root, self.game_executable),
            "stateAtLaunch": state,
        }
        atomic_write_json(self.state_dir / RUN_SESSION_FILE, data)
        return data

    def mark_run_session_exited(self):
        path = self.state_dir / RUN_SESSION_FILE
        if not long_is_file(path):
            return None
        data = read_json(path, default=None)
        if not isinstance(data, dict):
            return None
        if not data.get("exitSeen", False):
            data["exitSeen"] = True
            data["endedAt"] = now_iso()
            atomic_write_json(path, data)
        return data

    def _session_still_running(self, session):
        pid = (session or {}).get("pid")
        if pid:
            return pid_running(int(pid))
        return bool(self._running())

    def recover_startup_sweep(self):
        """One-shot recovery sweep for stale sessions or runs outside MO2."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            if state not in ("Deployed", "Dirty"):
                return {"state": state, "skipped": "not-deployed", "captured": 0,
                        "conflicts": [], "failures": [], "blocked": []}
            session = self._active_run_session()
            if session is not None and self._session_still_running(session):
                return {"state": state, "skipped": "process-running", "captured": 0,
                        "conflicts": [], "failures": [], "blocked": [],
                        "sessionId": session.get("sessionId")}
            if session is not None:
                self.mark_run_session_exited()
        session_id = session.get("sessionId") if session is not None else None
        result = self.sweep_runtime_files(relink_after_capture=True, session_id=session_id)
        if session is not None:
            result["recoveredSession"] = session_id
        return result

    def _record_last_sweep(self, result, baseline=None, session_id=None):
        if not session_id:
            try:
                saved = read_json(self.state_dir / RUN_SESSION_FILE, default=None)
                if isinstance(saved, dict):
                    session_id = saved.get("sessionId")
            except ValueError:
                pass
        payload = {
            "completedAt": now_iso(),
            "state": result.get("state"),
            "captured": int(result.get("captured", 0) or 0),
            "conflicts": list(result.get("conflicts") or []),
            "failures": list(result.get("failures") or []),
            "blocked": list(result.get("blocked") or []),
            "skipped": result.get("skipped"),
            "relinkAfterCapture": bool(result.get("relink_after_capture", True)),
            "sessionId": session_id or result.get("sessionId"),
            "baselineFingerprint": (baseline or {}).get("exeFingerprint"),
        }
        try:
            atomic_write_json(self.state_dir / LAST_SWEEP_FILE, payload)
        except OSError:
            pass

    def _baseline_file_keys(self):
        path = self.state_dir / BASELINE_FILE
        try:
            st = os.stat(ensure_long_path(path))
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
        return long_is_file(self.state_dir / backup_rel)

    def _files_identical(self, source, target):
        source = Path(ensure_long_path(source))
        target = Path(ensure_long_path(target))
        try:
            if not source.is_file() or not target.is_file():
                return False
            if is_same_file(source, target):
                return True
            if source.stat().st_size != target.stat().st_size:
                return False
            return sha256_file(source) == sha256_file(target)
        except OSError:
            return False

    def _game_exe_path(self) -> Path:
        return self.game_root / self.game_executable

    def _modlist_hash(self):
        path = Path(ensure_long_path(self.profile_dir / "modlist.txt"))
        if not path.is_file():
            return None
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _game_fingerprint(self):
        exe = Path(ensure_long_path(self._game_exe_path()))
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
            if long_is_dir(folder) and long_is_file(folder / "info.json"):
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
            if not long_is_dir(folder):
                continue
            for candidate in (folder / GENERATED_MODLIST, folder / "root" / GENERATED_MODLIST):
                if long_is_file(candidate):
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
        elif long_is_file(overwrite_path):
            prev = ((manifest or {}).get("generated") or {}).get(GENERATED_MODLIST)
            try:
                ow_bytes = Path(ensure_long_path(overwrite_path)).read_bytes()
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
            if long_is_file(overwrite_path):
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
        if not long_is_dir(self.game_root):
            blockers.append(f"Game root does not exist: {self.game_root}")
        if not long_is_file(self._game_exe_path()):
            blockers.append(f"Game executable not found: {self._game_exe_path()}")
        if not long_is_dir(self.mods_dir):
            blockers.append(f"Mods directory does not exist: {self.mods_dir}")
        if not long_is_dir(self.profile_dir):
            blockers.append(f"Profile directory does not exist: {self.profile_dir}")
        if long_is_dir(self.mods_dir) and long_is_dir(self.game_root) and not same_volume([self.mods_dir, self.game_root]):
            blockers.append("Mods and game root are not on the same volume. NTFS hardlinks are impossible.")
        fs = filesystem_name(self.game_root) if long_is_dir(self.game_root) else ""
        if fs and fs.lower() != "ntfs":
            blockers.append(f"Game volume filesystem is {fs}. NTFS is required for hardlinks.")
        procs = self._running()
        if procs:
            blockers.append("Running process blocks deployment: " + ", ".join(procs))
        redmods = self._redmod_mods()
        if redmods:
            blockers.append(f"Active REDmod mods are not supported in Phase 1: {len(redmods)} found.")
        if stats is not None:
            backup_bytes = sum(int(b.get("size", 0)) for b in (backups or {}).values())
            generated_bytes = sum(int(g.get("size", 0)) for g in (generated or {}).values())
            free = free_bytes(self.game_root) if long_is_dir(self.game_root) else 0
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
            blockers.append("An interrupted operation exists. Run Restore first.")
        if status.get("state") == "Restoring":
            blockers.append("Restore is currently in progress.")
        if status.get("state") == "Clean":
            check = self.unclean_check()
            if check["unclean"]:
                blockers.append(
                    f"Unclean baseline: {len(check['unclean'])} file(s) are not part of the vanilla game. "
                    "Run Clean-up Baseline before deploying."
                )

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
            target = Path(ensure_long_path(self.game_root / item["preferredPath"]))
            if target.exists():
                if not target.is_file():
                    blockers.append(f"Target path is occupied by a directory: {item['preferredPath']}")
                    continue
                try:
                    tst = target.stat()
                    sst = os.stat(ensure_long_path(item["source"]))
                    same_file = tst.st_ino == sst.st_ino and tst.st_dev == sst.st_dev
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
                    "size": tst.st_size,
                    "mtimeNs": tst.st_mtime_ns,
                    "sha256": target_hash,
                    "backupPath": f"backups/{key}",
                }
                backup_bytes += tst.st_size
            deploy_entries[key] = item

        if gen:
            gkey = GENERATED_MODLIST
            g = generated[gkey]
            g["backup"] = None
            gtarget = self.game_root / GENERATED_MODLIST
            if long_exists(gtarget):
                if not long_is_file(gtarget):
                    blockers.append("Generated modlist target is a directory.")
                else:
                    existing_hash = sha256_file(gtarget)
                    if existing_hash != g["sha256"]:
                        gst = os.stat(ensure_long_path(gtarget))
                        backups[gkey] = {
                            "preferredPath": GENERATED_MODLIST,
                            "size": gst.st_size,
                            "mtimeNs": gst.st_mtime_ns,
                            "sha256": existing_hash,
                            "backupPath": f"backups/{gkey}",
                        }
                        g["backup"] = gkey
                        backup_bytes += gst.st_size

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

    def _dirty_reason(self, manifest: dict) -> str:
        if self._modlist_hash() != manifest.get("modlistHash"):
            return "modlist_changed"
        fingerprint = manifest.get("gameFingerprint", {})
        current = self._game_fingerprint()
        if (current.get("exeSize") != fingerprint.get("exeSize")
                or current.get("exeMtimeNs") != fingerprint.get("exeMtimeNs")):
            return "exe_changed"
        for key, info in (manifest.get("entries") or {}).items():
            method = info.get("method") or link_method_for_key(key)
            src = Path(info.get("source", ""))
            if method != "copy":
                target = self.game_root / info.get("preferredPath", key)
                try:
                    tst = os.stat(ensure_long_path(target))
                except OSError:
                    return f"target_missing: {key}"
                inode = info.get("inode")
                dev = info.get("dev")
                if not (stat_module.S_ISREG(tst.st_mode) and int(tst.st_nlink) >= 1
                        and inode is not None and int(tst.st_ino) == int(inode)
                        and (dev is None or int(tst.st_dev) == int(dev))):
                    return f"link_mismatch: {key}"
                if not Path(ensure_long_path(src)).is_file():
                    return f"source_missing: {key}"
                # Intact hardlink: in-place edits hit staging directly and are not drift.
                continue
            try:
                st = os.stat(ensure_long_path(src))
            except OSError:
                return f"source_missing: {key}"
            if st.st_size != info.get("size") or st.st_mtime_ns != info.get("mtime_ns"):
                expected = info.get("sourceSha256") or info.get("sha256")
                if expected:
                    try:
                        if sha256_file(src) == expected:
                            continue
                    except OSError:
                        return f"source_missing: {key}"
                return f"source_changed: {key}"
        return ""

    def _is_dirty(self, manifest: dict) -> bool:
        return bool(self._dirty_reason(manifest))

    def indicator_counts(self):
        """Read-only counts for status pill, badges, and Review visibility."""
        state = load_state(self.state_dir).get("state", "Clean")
        if state not in ("Deployed", "Dirty"):
            return {"drift": 0, "new": 0, "blocked": 0}
        try:
            plan = self.reconcile_preview()
        except Exception:
            return {"drift": 0, "new": 0, "blocked": 0}
        external = plan.get("external") or []
        unmanaged = plan.get("unmanaged") or []
        drift = sum(
            1 for row in external
            if row.get("status") in ("runtime_modified", "both_changed", "deleted_runtime", "refchange", "srcdeleted")
        )
        new = sum(1 for row in unmanaged if row.get("status") == "new_unmanaged")
        blocked = sum(1 for row in external if row.get("blocked")) + sum(
            1 for row in unmanaged if row.get("status") == "pending_mod_collision"
        )
        return {"drift": drift, "new": new, "blocked": blocked}

    def status(self):
        try:
            state = load_state(self.state_dir)
        except ValueError as e:
            return {"state": "Error", "error": str(e)}
        current = state.get("state", "Clean")
        if current == "Deployed":
            manifest = self.read_manifest()
            if manifest:
                reason = self._dirty_reason(manifest)
                if reason:
                    return {
                        "state": "Dirty",
                        "persisted": current,
                        "updatedAt": state.get("updatedAt"),
                        "dirtyReason": reason,
                    }
        if current == "Dirty":
            reason = str(
                state.get("reason")
                or ("reconcile_conflicts" if state.get("conflicts") else "state_dirty")
            )
            return {
                "state": current,
                "persisted": current,
                "updatedAt": state.get("updatedAt"),
                "dirtyReason": reason,
            }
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

    def _is_overwrite_owned(self, info):
        if not isinstance(info, dict):
            return False
        if info.get("mod") == "Overwrite":
            return True
        source = Path(info.get("source", ""))
        try:
            return _within(source, self.overwrite_dir)
        except OSError:
            return False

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

    def _hardlink_intact(self, target, old):
        try:
            st = os.stat(ensure_long_path(target))
        except OSError:
            return False
        if not stat_module.S_ISREG(st.st_mode) or int(st.st_nlink) < 1:
            return False
        inode = old.get("inode")
        if inode is None:
            return False
        if int(st.st_ino) != int(inode):
            return False
        dev = old.get("dev")
        return dev is None or int(st.st_dev) == int(dev)

    def _source_changed(self, old):
        src = Path(ensure_long_path(old.get("source", "")))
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
        target = Path(ensure_long_path(target))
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
        source = Path(ensure_long_path(old.get("source", "")))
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
        staging = Path(ensure_long_path(staging))
        game = Path(ensure_long_path(game))
        try:
            if not staging.is_file() or not game.is_file():
                return "", "Missing file for diff."
            if staging.stat().st_size > MAX_DIFF_BYTES or game.stat().st_size > MAX_DIFF_BYTES:
                return "", "Large file. Diff skipped (> 1 MiB)."
            a = staging.read_bytes()
            b = game.read_bytes()
            if b"\x00" in a or b"\x00" in b:
                return "", "Binary file. Diff skipped."
            try:
                at = a.decode("utf-8")
                bt = b.decode("utf-8")
            except UnicodeDecodeError:
                return "", "Non-UTF-8 file. Diff skipped."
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
            if long_is_dir(folder) and long_is_file(folder / rel):
                lower.append(name)
        if winner == "Overwrite":
            lower = [n for n in self.active_mods if long_is_file(self.mods_dir / n / rel)]
        if lower:
            warnings.append("Lower-priority mod file exists: " + ", ".join(lower[:5]))
        if long_is_file(self.state_dir / "backups" / key):
            warnings.append("Vanilla backup exists for this path.")
        return warnings

    def _external_row(self, key, status, old, new, target, target_sha=None, source_changed=False,
                      baseline_keys=None, backups=None):
        staging = Path(new["source"])
        staging_sig = _stat_sig(staging)
        game_sig = _stat_sig(target) if target is not None else None
        game_stat = os.stat(ensure_long_path(target)) if (target is not None and long_is_file(target)) else None
        staging_stat = os.stat(ensure_long_path(staging)) if long_is_file(staging) else None
        if status == "deleted_runtime":
            diff, diff_note = "", "File is absent in the game root."
        elif status == "srcdeleted":
            diff, diff_note = "", "Staging source is missing."
        else:
            diff, diff_note = self._diff_preview(staging, target)
        fallbacks = self._fallback_warnings(key, new) if status == "deleted_runtime" else []
        old_entry = old or {}
        method = old_entry.get("method") or new.get("method") or link_method_for_key(key)
        baseline_keys = self._baseline_file_keys() if baseline_keys is None else baseline_keys
        baseline = key in baseline_keys
        backup = self._has_backup(key, backups or {})
        mutable_rule = classify_mutable(key)
        st_nlink = old_entry.get("nlinkAfterDeploy")
        if game_stat is not None:
            st_nlink = int(game_stat.st_nlink)
        st_ino = old_entry.get("inode")
        if game_stat is not None:
            st_ino = int(game_stat.st_ino)
        st_dev = old_entry.get("dev")
        if game_stat is not None:
            st_dev = int(game_stat.st_dev)
        return {
            "key": key,
            "path": new.get("preferredPath", key),
            "mod": new.get("mod") or "Overwrite",
            "owner": new.get("mod") or "Overwrite",
            "stagingMod": new.get("mod"),
            "oldMod": old.get("mod"),
            "status": status,
            "stagingPath": str(staging),
            "source": str(staging),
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
            "method": method,
            "fallbackReason": old_entry.get("fallbackReason"),
            "deleteBlocked": bool(status == "srcdeleted" and baseline and not backup),
            "mutableRule": mutable_rule,
            "baseline": baseline,
            "backup": "ok" if backup else "missing",
            "st_ino": st_ino,
            "st_dev": st_dev,
            "st_nlink": st_nlink,
            "inode": st_ino,
            "dev": st_dev,
            "manifestInode": old_entry.get("inode"),
            "manifestDev": old_entry.get("dev"),
            "broken": status in ("refchange", "both_changed"),
            "srcDeleted": status == "srcdeleted",
            "nlinkAfterDeploy": st_nlink,
            "sha256": target_sha or old_entry.get("targetSha256"),
            "blocked": bool(baseline and not backup) and status != "srcdeleted",
            "domain": None,
            "_oldEntry": old,
            "_newEntry": new,
        }

    def _enabled_mod_keys(self, hf):
        enabled_keys = {}
        for mod_name in self.active_mods:
            folder = self.mods_dir / mod_name
            if is_separator_name(mod_name) or long_is_file(folder / "mo2_separator.txt"):
                continue
            for key in collect_mod_keys(self.mods_dir, mod_name, hf):
                enabled_keys[key] = mod_name
        return enabled_keys

    def unmanaged_preview(self):
        """Read-only list of untracked game-root files for the Review dialog."""
        state = load_state(self.state_dir).get("state", "Clean")
        if state not in ("Deployed", "Dirty"):
            return []
        manifest = self.read_manifest()
        if not isinstance(manifest, dict):
            return []
        baseline = load_baseline(self.state_dir)
        if baseline is None or baseline_stale_reason(baseline, self.game_root, self.game_executable):
            return []
        hf = self._harvest_filter()
        untracked, _all_dirs = scan_game_tree(
            self.game_root, baseline, manifest, hf, kept_keys=load_kept_keys(self.state_dir)
        )
        enabled_keys = self._enabled_mod_keys(hf)
        rows = []
        for rel, key in untracked:
            path = self.game_root / rel
            try:
                st = os.stat(ensure_long_path(path))
                size, mtime_ns = int(st.st_size), int(st.st_mtime_ns)
                st_ino, st_dev, st_nlink = int(st.st_ino), int(st.st_dev), int(st.st_nlink)
            except OSError:
                size = mtime_ns = st_ino = st_dev = st_nlink = None
            pending = key in enabled_keys
            if not pending and _ignored_unmanaged_match(manifest, key, (size, mtime_ns)):
                continue
            mod_name = enabled_keys.get(key, "Unmanaged")
            rows.append({
                "key": key,
                "path": rel,
                "mod": mod_name,
                "owner": mod_name,
                "status": "pending_mod_collision" if pending else "new_unmanaged",
                "stagingPath": str(path),
                "source": str(path),
                "stagingSize": size,
                "stagingMtimeNs": mtime_ns,
                "gameSize": size,
                "gameMtimeNs": mtime_ns,
                "method": link_method_for_key(key),
                "mutableRule": classify_mutable(key),
                "baseline": False,
                "protected": is_protected_key(key),
                "backup": "missing",
                "st_ino": st_ino,
                "st_dev": st_dev,
                "st_nlink": st_nlink,
                "blocked": pending,
                "diff": "",
                "diffNote": "New untracked file in the game root.",
                "fallbackWarnings": [],
                "stagingInModFolder": False,
            })
        return rows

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
                target = Path(ensure_long_path(self.game_root / item["preferredPath"]))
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
            if new is None:
                old_source = Path(ensure_long_path(old.get("source", "")))
                target = Path(ensure_long_path(self.game_root / old.get("preferredPath", key)))
                if not old_source.is_file() and target.is_file():
                    new_item = dict(old)
                    new_item["method"] = old.get("method") or "hardlink"
                    new_by_key[key] = new_item
                    external.append(self._external_row(
                        key, "srcdeleted", old, new_item, target, None, True,
                        baseline_keys=baseline_keys, backups=backups,
                    ))
                    continue
            if key in baseline_keys and not self._has_backup(key, backups):
                target = Path(ensure_long_path(self.game_root / old.get("preferredPath", key)))
                if new is None or (target.is_file() and self._files_identical(Path(new["source"]), target)):
                    # Legacy baseline entry without a backup: release ownership before Restore touches it.
                    ops.append((key, "skip", old, new, None))
                    continue
            if new is None:
                extra = None
                if link_method_for_key(key) == "copy":
                    target = Path(ensure_long_path(self.game_root / old.get("preferredPath", key)))
                    if target.is_file():
                        extra = {"runtime_modified": copy_target_modified(target, old)}
                ops.append((key, "remove", old, None, extra))
                continue
            if (old.get("method") or "").lower() == "copy":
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
                target = Path(ensure_long_path(self.game_root / new_item["preferredPath"]))
                if not target.exists():
                    external.append(self._external_row(
                        key, "deleted_runtime", old, new_item, target, None, src_changed,
                        baseline_keys=baseline_keys, backups=backups,
                    ))
                    continue
                if not target.is_file():
                    ops.append((key, "conflict", old, new_item, None))
                    continue
                diverged, target_sha = self._target_diverged(old, target)
                if diverged and src_sha and target_sha and target_sha == src_sha:
                    diverged = False
                if diverged and self._is_overwrite_owned(old):
                    ops.append((key, "sync-overwrite", old, new_item, {"targetSha": target_sha}))
                    continue
                if diverged:
                    status = "both_changed" if src_changed else "runtime_modified"
                    external.append(self._external_row(
                        key, status, old, new_item, target, target_sha, src_changed,
                        baseline_keys=baseline_keys, backups=backups,
                    ))
                    continue
                if old.get("method") != "copy":
                    ops.append((key, "migrate", old, new_item, None))
                elif src_changed:
                    ops.append((key, "replace", old, new_item, None))
                else:
                    ops.append((key, "noop", old, new_item, None))
                continue
            new_item = dict(new)
            new_item["method"] = "hardlink"
            new_by_key[key] = new_item
            source = Path(ensure_long_path(new_item["source"]))
            target = Path(ensure_long_path(self.game_root / new_item["preferredPath"]))
            if not target.exists():
                external.append(self._external_row(
                    key, "deleted_runtime", old, new_item, target, None, False,
                    baseline_keys=baseline_keys, backups=backups,
                ))
                continue
            if not target.is_file():
                ops.append((key, "conflict", old, new_item, None))
                continue
            same_source = str(old.get("source", "")).casefold() == str(new_item.get("source", "")).casefold()
            src_changed = True
            if same_source:
                try:
                    src_st = source.stat()
                    src_changed = (
                        int(src_st.st_size) != old.get("size")
                        or int(src_st.st_mtime_ns) != old.get("mtime_ns")
                    )
                except OSError:
                    src_changed = True
            if self._hardlink_intact(target, old):
                # Intact target plus staging change is a silent relink, not external drift.
                ops.append((key, self._classify_key(key, old, new_item), old, new_item, None))
                continue
            status = "both_changed" if src_changed else "refchange"
            external.append(self._external_row(
                key, status, old, new_item, target, None, src_changed,
                baseline_keys=baseline_keys, backups=backups,
            ))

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
        if not long_is_file(target) or not long_is_file(overwrite):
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
            "migrations": 0, "overwriteSyncs": 0,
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
            elif op == "sync-overwrite":
                counts["overwriteSyncs"] += 1
            elif op == "noop" or op == "skip":
                counts["noops"] += 1
            elif op == "conflict":
                counts["replaces"] += 0
        status_counts = {
            "runtime_modified": 0, "refchange": 0, "both_changed": 0,
            "deleted_runtime": 0, "srcdeleted": 0,
        }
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
            "unmanaged": self.unmanaged_preview(),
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
            source = Path(ensure_long_path(item["source"]))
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
        st = os.stat(ensure_long_path(target))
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
        if not long_is_file(backup_file) or long_exists(target):
            return False
        move_path(backup_file, target)
        backups.pop(key, None)
        return True

    def _snapshot_dirs(self):
        baseline = load_baseline(self.state_dir)
        if baseline is not None:
            return set(baseline.get("dirs") or [])
        snapshot = self.state_dir / "snapshot.txt"
        if not long_is_file(snapshot):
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
            if long_is_file(target):
                expected = old.get("sha256")
                actual = sha256_file(target)
                if expected and actual != expected:
                    overwrite.parent.mkdir(parents=True, exist_ok=True)
                    if long_is_file(overwrite) and sha256_file(overwrite) != actual:
                        recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / rel
                        recovery.parent.mkdir(parents=True, exist_ok=True)
                        move_path(overwrite, recovery)
                    shutil.copy2(ensure_long_path(target), ensure_long_path(overwrite))
                remove_file(target)
            if long_is_file(overwrite) and old.get("sha256") and sha256_file(overwrite) == old.get("sha256"):
                remove_file(overwrite)
            recovery = old.get("overwriteRecovery")
            if recovery and long_is_file(self.state_dir / recovery):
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
            and long_is_file(target)
            and sha256_file(target) == gen["sha256"]
            and long_is_file(overwrite)
            and sha256_file(overwrite) == gen["sha256"]
        )
        if unchanged:
            old["preferredPath"] = gen["preferredPath"]
            return

        if long_is_file(target):
            old_sha = old.get("sha256") if old else None
            current_sha = sha256_file(target)
            if (old_sha and current_sha == old_sha) or gen["sha256"] == current_sha:
                pass
            elif old_sha is None and rel not in backups:
                st = os.stat(ensure_long_path(target))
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

        if long_exists(overwrite):
            if not long_is_file(overwrite):
                raise RuntimeError(f"Generated overwrite path is not a file: {overwrite}")
            if sha256_file(overwrite) != gen["sha256"]:
                recovery = self.state_dir / "reports" / f"reconcile-recovery-{stamp}" / "overwrite-modlist.txt"
                recovery.parent.mkdir(parents=True, exist_ok=True)
                move_path(overwrite, recovery)
        atomic_write_bytes(overwrite, data)
        if long_exists(target):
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

    def _install_restaged(self, item, source, key, backups):
        item["source"] = str(source)
        item["method"] = "hardlink"
        item.pop("fallbackReason", None)
        self._place_entry(item)
        try:
            st_s = os.stat(ensure_long_path(source))
            item["size"] = int(st_s.st_size)
            item["mtime_ns"] = int(st_s.st_mtime_ns)
            item["targetSize"] = int(st_s.st_size)
        except OSError:
            pass
        item["backup"] = key if self._has_backup(key, backups) else item.get("backup")
        if item.get("method") == "hardlink":
            item.pop("targetSha256", None)
            item.pop("sourceSha256", None)
        return item

    def _apply_external_row(self, row, old, new, choice, manifest, result, stamp):
        state_dir = self.state_dir
        key = row["key"]
        rel = row["path"]
        status = row["status"]
        game = self.game_root / rel
        staging = Path(row["stagingPath"])
        expected_game = None if status == "deleted_runtime" else (row.get("gameSize"), row.get("gameMtimeNs"))
        expected_staging = (
            None if (row.get("stagingSize") is None and row.get("stagingMtimeNs") is None)
            else (row.get("stagingSize"), row.get("stagingMtimeNs"))
        )
        if _stat_sig(game) != expected_game or _stat_sig(staging) != expected_staging:
            result["conflicts"].append(key)
            result["reflagged"].append(key)
            return
        if status != "deleted_runtime" and choice == "keep":
            choice = "overwrite"
            result["runtimeKeepMapped"] += 1
            result["mappedKeys"].append(key)
        entries = manifest.setdefault("entries", {})
        backups = manifest.setdefault("backups", {})
        if status == "deleted_runtime":
            if choice == "reuse":
                item = dict(new or old or {})
                item.setdefault("preferredPath", rel)
                self._install_restaged(item, staging, key, backups)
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

        if status == "srcdeleted":
            if choice == "delete":
                if key in self._baseline_file_keys() and not self._has_backup(key, backups):
                    raise RuntimeError(
                        f"Refusing to delete baseline file without a verified backup: {key}"
                    )
                if not identity_matches(game, old):
                    result["conflicts"].append(key)
                    result["reflagged"].append(key)
                    return
                remove_file(game)
                if key in backups:
                    self._restore_backup(key, game, backups)
                entries.pop(key, None)
                result["runtimeDeleted"] = result.get("runtimeDeleted", 0) + 1
                result["removes"] += 1
                return
            action = move_to_overwrite(game, self.overwrite_dir / rel)
            if action == "samefile" and not remove_redundant_game_link(game, self.overwrite_dir / rel):
                result["conflicts"].append(key)
                return
            entries.pop(key, None)
            result["runtimeMovedToOverwrite"] = result.get("runtimeMovedToOverwrite", 0) + 1
            result["removes"] += 1
            return

        if choice == "overwrite":
            backup = state_dir / "reports" / f"runtime-replaced-{stamp}" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            make_writable(staging)
            shutil.copy2(ensure_long_path(staging), ensure_long_path(backup))
            self._atomic_copy_file(game, staging)
            item = dict(old or {})
            item["preferredPath"] = rel
            self._install_restaged(item, staging, key, backups)
            entries[key] = item
            result["runtimeOverwrites"] += 1
            result["runtimeReplaced"] += 1
            return

        # reuse staged file
        if long_exists(game):
            backup = state_dir / "reports" / f"runtime-backup-{stamp}" / rel
            backup.parent.mkdir(parents=True, exist_ok=True)
            make_writable(game)
            shutil.copy2(ensure_long_path(game), ensure_long_path(backup))
            result["runtimeBackups"] += 1
        item = dict(new or old or {})
        item["preferredPath"] = rel
        self._install_restaged(item, staging, key, backups)
        entries[key] = item
        result["runtimeReused"] += 1

    def reconcile(self, target_paths=None, resolutions=None):
        """Apply the diff between manifest and desired state; no full restore."""
        self._refuse_other_profile()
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
                raise RuntimeError(
                    "Redeploy blocked: "
                    + "\n".join(str(item).strip().rstrip(".") + "." for item in blockers)
                )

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
                elif row["status"] == "srcdeleted":
                    if choice == "delete" and (row.get("deleteBlocked") or row.get("blocked")):
                        raise RuntimeError(
                            f"Refusing to delete baseline file without a verified backup: {key}"
                        )
                    allowed = ("move_overwrite", "delete") if not (row.get("deleteBlocked") or row.get("blocked")) else ("move_overwrite",)
                    if choice not in allowed:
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

            scope = plan["scope"]
            unmanaged_rows = [
                row for row in self.unmanaged_preview()
                if scope is None or row["key"] in scope
            ]
            blocked_unmanaged = [
                row["key"] for row in unmanaged_rows
                if row.get("status") == "pending_mod_collision" or row.get("blocked")
            ]
            if blocked_unmanaged:
                raise RuntimeError(
                    "Redeploy blocked: enabled mod owns unmanaged file(s): "
                    + ", ".join(blocked_unmanaged)
                )
            unmanaged_unresolved = []
            for row in unmanaged_rows:
                key = row["key"]
                choice = resolved.get(key)
                if row.get("protected") and choice not in (None, "ignore"):
                    raise RuntimeError(f"Refusing to modify protected game path: {key}")
                allowed = ("ignore",) if row.get("protected") else ("move_overwrite", "ignore", "delete")
                if choice not in allowed:
                    unmanaged_unresolved.append(key)
                    continue
                effective[key] = choice
            if unmanaged_unresolved:
                raise RuntimeError(
                    f"Unresolved unmanaged files: {len(unmanaged_unresolved)} file(s) require an explicit choice."
                )

            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            result = {
                "state": "Deployed", "adds": 0, "replaces": 0, "repairs": 0,
                "removes": 0, "noops": 0, "backups": 0, "generated": 0,
                "conflicts": [], "recovered": [],
                "runtimeOverwrites": 0, "runtimeReused": 0, "runtimeKept": 0,
                "runtimeKeepMapped": 0, "runtimeBackups": 0, "runtimeDeleted": 0,
                "runtimeReplaced": 0, "runtimeMovedToOverwrite": 0,
                "unmanagedMoved": 0, "unmanagedDeleted": 0, "unmanagedIgnored": 0,
                "unmanagedFailures": [],
                "mappedKeys": [], "reflagged": [],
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
            journal_ops.extend([[row["key"], "unmanaged:" + effective[row["key"]]] for row in unmanaged_rows])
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
                "unmanaged": [
                    {"key": row["key"], "choice": effective[row["key"]]}
                    for row in unmanaged_rows
                ],
            })
            removed_targets = []
            ignored_map = dict(manifest.get("ignoredUnmanaged") or {})
            external_by_key = {row["key"]: row for row in plan["external"]}
            unmanaged_by_key = {row["key"]: row for row in unmanaged_rows}
            op_by_key = {key: (op, old, new, extra) for key, op, old, new, extra in plan["ops"]}
            all_keys = sorted(set(op_by_key) | set(external_by_key) | set(unmanaged_by_key))
            try:
                for key in all_keys:
                    if key in unmanaged_by_key:
                        row = unmanaged_by_key[key]
                        action = effective[key]
                        rel = row["path"]
                        if action == "ignore":
                            ignored_map[key] = {
                                "size": row.get("gameSize"), "mtimeNs": row.get("gameMtimeNs"),
                            }
                            result["unmanagedIgnored"] += 1
                            continue
                        if action == "delete":
                            if row.get("protected") or row.get("baseline"):
                                raise RuntimeError(f"Refusing to delete protected game path: {key}")
                            src = self.game_root / rel
                            try:
                                make_writable(src)
                                remove_file(src)
                            except Exception as exc:
                                result["conflicts"].append(key)
                                result["unmanagedFailures"].append({"key": key, "error": str(exc)})
                                continue
                            ignored_map.pop(key, None)
                            removed_targets.append(src)
                            result["unmanagedDeleted"] += 1
                            continue
                        src = self.game_root / rel
                        dst = self.overwrite_dir / rel
                        try:
                            moved = self._retry_io(lambda: move_to_overwrite(src, dst))
                            dst_st = os.stat(ensure_long_path(dst))
                            item = {
                                "source": str(dst), "mod": "Overwrite", "preferredPath": rel,
                                "size": dst_st.st_size, "mtime_ns": dst_st.st_mtime_ns,
                                "priority": len(self.active_mods),
                                "backup": key if key in backups else None,
                                "method": link_method_for_key(key),
                            }
                            if moved == "samefile":
                                self._adopt_existing(
                                    item, src, link_method_for_key(key),
                                    baseline_keys=baseline_keys, backups=backups,
                                )
                            else:
                                try:
                                    self._place_entry(item)
                                except Exception:
                                    try:
                                        if not long_exists(src) and long_exists(dst):
                                            move_path(dst, src)
                                    except OSError:
                                        pass
                                    raise
                            entries[key] = item
                            ignored_map.pop(key, None)
                            result["unmanagedMoved"] += 1
                        except Exception as exc:
                            result["conflicts"].append(key)
                            result["unmanagedFailures"].append({"key": key, "error": str(exc)})
                        continue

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

                    if op == "sync-overwrite":
                        target = self.game_root / old.get("preferredPath", key)
                        source = Path(old.get("source", ""))
                        self._atomic_copy_file(target, source)
                        st_s = os.stat(ensure_long_path(source))
                        st_t = os.stat(ensure_long_path(target))
                        sha = sha256_file(source)
                        item = dict(old)
                        item.update({
                            "method": "copy",
                            "source": str(source),
                            "sourceSha256": sha,
                            "size": int(st_s.st_size),
                            "mtime_ns": int(st_s.st_mtime_ns),
                            "targetSize": int(st_t.st_size),
                            "targetMtimeNs": int(st_t.st_mtime_ns),
                            "targetSha256": sha,
                            "inode": int(st_t.st_ino),
                            "dev": int(st_t.st_dev),
                            "nlinkAfterDeploy": int(st_t.st_nlink),
                        })
                        entries[key] = item
                        result["runtimeOverwriteSynced"] = result.get("runtimeOverwriteSynced", 0) + 1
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
                        if long_exists(target):
                            if not long_is_file(target):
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
                        if long_exists(target):
                            if not long_is_file(target):
                                result["conflicts"].append(key)
                                continue
                            if key in baseline_keys and not self._has_backup(key, backups):
                                self._backup_existing(key, target, backups, result)
                                item["backup"] = key
                        self._place_entry(item)
                        entries[key] = item
                        result["replaces"] += 1
                        continue

                    if op == "migrate":
                        item = dict(new)
                        item["method"] = "copy"
                        item["backup"] = key if self._has_backup(key, backups) else old.get("backup")
                        target = self.game_root / item["preferredPath"]
                        if long_exists(target):
                            if not long_is_file(target):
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
                        if long_exists(target):
                            if not long_is_file(target):
                                result["conflicts"].append(key)
                                continue
                            if key in baseline_keys and not self._has_backup(key, backups):
                                self._backup_existing(key, target, backups, result)
                                item["backup"] = key
                        if long_exists(target):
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
                        if long_exists(target):
                            if not long_is_file(target):
                                result["conflicts"].append(key)
                                continue
                            if link_method_for_key(key) == "copy":
                                if extra and extra.get("runtime_modified"):
                                    ow_dest = self.overwrite_dir / old.get("preferredPath", key)
                                    move_to_overwrite(target, ow_dest)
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
                if scope is None:
                    ignored_map = {
                        k: v for k, v in ignored_map.items() if long_is_file(self.game_root / k)
                    }
                else:
                    ignored_map = {
                        k: v for k, v in ignored_map.items()
                        if k not in scope or long_is_file(self.game_root / k)
                    }
                if ignored_map:
                    manifest["ignoredUnmanaged"] = ignored_map
                else:
                    manifest.pop("ignoredUnmanaged", None)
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

    def unclean_check(self):
        """Read-only baseline check; classifies files only while state is Clean."""
        state = load_state(self.state_dir).get("state", "Clean")
        baseline = load_baseline(self.state_dir)
        kept_keys = load_kept_keys(self.state_dir)
        result = {
            "state": state,
            "baselinePresent": baseline is not None,
            "stale": None,
            "cleanupEnabled": False,
            "unclean": [],
            "verify": [],
            "kept": [],
        }
        if state != "Clean":
            return result
        if baseline is not None:
            stale = baseline_stale_reason(baseline, self.game_root, self.game_executable)
            if stale:
                result["stale"] = stale
                return result
        unclean, verify, kept_rows = scan_unclean_tree(
            self.game_root, baseline, self._harvest_filter(), kept_keys=kept_keys
        )
        result["unclean"] = unclean
        result["verify"] = verify
        result["kept"] = kept_rows
        result["cleanupEnabled"] = True
        return result

    def cleanup(self, actions=None):
        """Move, delete, or keep unclean files in a Clean game tree.

        Actions map a game-relative path to 'move' | 'delete' | 'keep';
        missing entries default to keep. Every action is rechecked against a
        fresh scan inside the lock; protected/vanilla paths are blocked.
        """
        self._refuse_other_profile()
        requested = {}
        for raw_key, action in (actions or {}).items():
            if action not in ("move", "delete", "keep"):
                raise ValueError(f"Unknown cleanup action for {raw_key}: {action}")
            requested[normalize_key(raw_key)] = action
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            if state != "Clean" or long_is_file(self.state_dir / "manifest.json"):
                raise RuntimeError("Restore the deployment and remove its manifest before cleaning the baseline.")
            if long_is_file(self.state_dir / "journal.txt"):
                raise RuntimeError("Finish or clear the deployment journal before cleaning the baseline.")
            if self._active_run_session() is not None:
                raise RuntimeError("A game run session is still active. Finish the run before cleaning the baseline.")
            self._process_cache = None
            procs = self._running()
            if procs:
                raise RuntimeError("Running process blocks baseline cleanup: " + ", ".join(procs))
            baseline = load_baseline(self.state_dir)
            if baseline is not None:
                stale = baseline_stale_reason(baseline, self.game_root, self.game_executable)
                if stale:
                    raise RuntimeError("Cleanup disabled: " + stale)
            kept_keys = load_kept_keys(self.state_dir)
            unclean_rows, _verify, kept_rows = scan_unclean_tree(
                self.game_root, baseline, self._harvest_filter(), kept_keys=kept_keys
            )
            rows = {row["key"]: row for row in kept_rows}
            rows.update({row["key"]: row for row in unclean_rows})
            kept_changed = False
            result = {
                "state": state,
                "moved": [],
                "replaced": [],
                "identicalRemoved": [],
                "deleted": [],
                "kept": [],
                "blocked": [],
                "failures": [],
                "baselineRemoved": 0,
                "prunedDirs": 0,
            }
            cleaned_paths = []
            for key, action in requested.items():
                row = rows.get(key)
                if action == "keep":
                    if row is None or is_protected_key(key):
                        result["blocked"].append(key)
                        continue
                    result["kept"].append(key)
                    if key not in kept_keys:
                        kept_keys.add(key)
                        kept_changed = True
                    if baseline is not None and key in (baseline.get("files") or {}):
                        del baseline["files"][key]
                        result["baselineRemoved"] += 1
                    continue
                if row is None or is_protected_key(key):
                    result["blocked"].append(key)
                    continue
                rel = row["path"]
                src = self.game_root / rel
                try:
                    if not long_is_file(src):
                        raise RuntimeError("Source file is missing or not a regular file.")
                    if action == "move":
                        dst = self.overwrite_dir / rel
                        if long_exists(dst):
                            if not long_is_file(dst):
                                raise RuntimeError("Overwrite target is not a file.")
                            if self._files_identical(dst, src):
                                remove_file(src)
                                result["identicalRemoved"].append(key)
                            else:
                                make_writable(dst)
                                move_path(src, dst)
                                result["replaced"].append(key)
                        else:
                            move_path(src, dst)
                            result["moved"].append(key)
                    else:
                        make_writable(src)
                        remove_file(src)
                        result["deleted"].append(key)
                    if key in kept_keys:
                        kept_keys.discard(key)
                        kept_changed = True
                    cleaned_paths.append((key, rel))
                except (OSError, RuntimeError) as exc:
                    result["failures"].append({"key": key, "error": str(exc)})
            candidate_dirs = set()
            for _key, rel in cleaned_paths:
                parent = Path(rel).parent
                while parent.as_posix() not in ("", "."):
                    candidate_dirs.add(parent.as_posix())
                    parent = parent.parent
            if baseline is None:
                result["prunedDirs"] = prune_empty_dirs(self.game_root, candidate_dirs, [])
            else:
                files = baseline.get("files") or {}
                for key, _rel in cleaned_paths:
                    if key in files:
                        del files[key]
                        result["baselineRemoved"] += 1
                baseline_dirs = baseline.get("dirs") or []
                protected_dirs = [d for d in baseline_dirs if not is_mod_only_key(d)]
                result["prunedDirs"] = prune_empty_dirs(self.game_root, candidate_dirs, protected_dirs)
                gone_dirs = {normalize_key(d) + "/" for d in candidate_dirs if not long_is_dir(self.game_root / d)}
                kept_dirs = [d for d in baseline_dirs if d not in gone_dirs and not is_mod_only_key(d)]
                if kept_dirs != baseline_dirs or result["baselineRemoved"]:
                    baseline["dirs"] = kept_dirs
                    write_baseline(self.state_dir, baseline)
                    if hasattr(self, "_baseline_keys_cache"):
                        delattr(self, "_baseline_keys_cache")
            if kept_changed:
                write_kept_keys(self.state_dir, kept_keys)
            return result

    def refresh_baseline(self):
        self._refuse_other_profile()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            if state != "Clean" or long_is_file(self.state_dir / "manifest.json"):
                raise RuntimeError("Restore the deployment and remove its manifest before refreshing the clean baseline.")
            if long_is_file(self.state_dir / "journal.txt"):
                raise RuntimeError("Finish or clear the deployment journal before refreshing the clean baseline.")
            if self._active_run_session() is not None:
                raise RuntimeError("A game run session is still active. Finish the run before refreshing the clean baseline.")
            self._process_cache = None
            procs = self._running()
            if procs:
                raise RuntimeError("Running process blocks baseline refresh: " + ", ".join(procs))
            kept_keys = load_kept_keys(self.state_dir)
            unclean, _verify, _kept = scan_unclean_tree(
                self.game_root, None, self._harvest_filter(), kept_keys=kept_keys
            )
            if unclean:
                raise RuntimeError(
                    "Refresh refused: mod-only locations contain file(s) that are not kept: "
                    + ", ".join(row["path"] for row in unclean)
                )
            data = capture_baseline(
                self.game_root, self.game_executable, self._harvest_filter(),
                mod_inodes=self._mod_inode_set(), exclude_keys=kept_keys,
            )
            if data.get("skippedLinked"):
                raise RuntimeError(
                    "Game root contains linked files. Cannot refresh clean baseline: "
                    + ", ".join(data["skippedLinked"])
                )
            write_baseline(self.state_dir, data)
            return {
                "state": "Clean",
                "files": len(data["files"]),
                "dirs": len(data["dirs"]),
                "exeFingerprint": data["exeFingerprint"],
                "filterVersion": data.get("filterVersion"),
                "filterHash": data.get("filterHash"),
                "skippedLinked": data.get("skippedLinked") or [],
            }

    def _retry_io(self, fn, delays=(0.15, 0.3, 0.6)):
        last = None
        for delay in (*delays, None):
            try:
                return fn()
            except OSError as exc:
                last = exc
                if delay is None:
                    raise
                time.sleep(delay)
        raise last

    def sweep_runtime_files(self, relink_after_capture=True, session_id=None):
        """Capture untracked runtime files to overwrite, optionally relinking them."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            session = self._active_run_session()
            resolved_session_id = session_id or (session or {}).get("sessionId")
            result = {
                "state": state, "captured": 0, "samefile": [],
                "conflicts": [], "failures": [], "capturedKeys": [], "skipped": None,
                "overwriteSynced": [], "pendingModCollisions": [], "blocked": [],
                "moved_to_overwrite": 0, "relinked": 0, "prunedDirs": 0,
                "relink_after_capture": bool(relink_after_capture),
                "sessionId": resolved_session_id,
            }

            def finish(res, baseline=None):
                self._record_last_sweep(res, baseline, resolved_session_id)
                return res

            if state not in ("Deployed", "Dirty"):
                result["skipped"] = "not-deployed"
                return finish(result, None)
            self._process_cache = None
            procs = self._running()
            if procs:
                result["skipped"] = "process-running"
                result["processes"] = procs
                return finish(result, None)
            manifest = self.read_manifest()
            if not isinstance(manifest, dict):
                result["skipped"] = "manifest-missing"
                return finish(result, None)
            baseline = load_baseline(self.state_dir)
            if baseline is None:
                result["skipped"] = "baseline-missing"
                return finish(result, None)
            stale = baseline_stale_reason(baseline, self.game_root, self.game_executable)
            if stale:
                result["skipped"] = "baseline-stale"
                result["reason"] = stale
                return finish(result, baseline)

            entries = manifest.setdefault("entries", {})
            backups = manifest.setdefault("backups", {})
            baseline_keys = set((baseline or {}).get("files") or {})
            changed = False
            for key, info in list(entries.items()):
                if info.get("method") != "copy" or not self._is_overwrite_owned(info):
                    continue
                target = self.game_root / info.get("preferredPath", key)
                source = Path(info.get("source", ""))
                try:
                    if not long_is_file(target) or not long_is_file(source) or not copy_target_modified(target, info):
                        continue
                    self._atomic_copy_file(target, source)
                    st_s = os.stat(ensure_long_path(source))
                    st_t = os.stat(ensure_long_path(target))
                    sha = sha256_file(source)
                    info.update({
                        "sourceSha256": sha,
                        "size": int(st_s.st_size),
                        "mtime_ns": int(st_s.st_mtime_ns),
                        "targetSize": int(st_t.st_size),
                        "targetMtimeNs": int(st_t.st_mtime_ns),
                        "targetSha256": sha,
                        "inode": int(st_t.st_ino),
                        "dev": int(st_t.st_dev),
                        "nlinkAfterDeploy": int(st_t.st_nlink),
                    })
                    result["overwriteSynced"].append(key)
                    changed = True
                except OSError as exc:
                    result["failures"].append({"key": key, "error": str(exc)})
                    changed = True

            hf = self._harvest_filter()
            untracked, _all_dirs = scan_game_tree(
                self.game_root, baseline, manifest, hf, kept_keys=load_kept_keys(self.state_dir)
            )
            enabled_keys = self._enabled_mod_keys(hf)
            runtime_parent_dirs = set()

            def remember_parent(target: Path):
                try:
                    rel_parent = target.parent.relative_to(self.game_root)
                except ValueError:
                    return
                parts = rel_parent.parts
                for i in range(1, len(parts) + 1):
                    runtime_parent_dirs.add("/".join(parts[:i]))

            for rel, key in untracked:
                src = self.game_root / rel
                dst = self.overwrite_dir / rel
                if key in enabled_keys:
                    mod_name = enabled_keys[key]
                    result["pendingModCollisions"].append({"key": key, "mod": mod_name, "path": rel})
                    result["blocked"].append(key)
                    changed = True
                    continue
                if _ignored_unmanaged_match(manifest, key, _stat_sig(src)):
                    continue
                result["capturedKeys"].append(key)
                try:
                    action = self._retry_io(lambda: move_to_overwrite(src, dst))
                    if action == "samefile":
                        dst_st = os.stat(ensure_long_path(dst))
                        item = {
                            "source": str(dst), "mod": "Overwrite", "preferredPath": rel,
                            "size": dst_st.st_size, "mtime_ns": dst_st.st_mtime_ns,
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
                    dst_st = os.stat(ensure_long_path(dst))
                    item = {
                        "source": str(dst), "mod": "Overwrite", "preferredPath": rel,
                        "size": dst_st.st_size, "mtime_ns": dst_st.st_mtime_ns,
                        "priority": len(self.active_mods),
                        "backup": key if key in backups else None,
                        "method": link_method_for_key(key),
                    }
                    if relink_after_capture:
                        try:
                            self._place_entry(item)
                        except Exception:
                            try:
                                if not long_exists(src) and long_exists(dst):
                                    move_path(dst, src)
                            except OSError:
                                pass
                            raise
                        result["relinked"] += 1
                    else:
                        st = os.stat(ensure_long_path(dst))
                        sha = sha256_file(dst)
                        item.update({
                            "method": link_method_for_key(key),
                            "fallbackReason": None,
                            "sourceSha256": sha,
                            "size": int(st.st_size),
                            "mtime_ns": int(st.st_mtime_ns),
                            "targetSize": int(st.st_size),
                            "targetMtimeNs": int(st.st_mtime_ns),
                            "targetSha256": sha,
                            "inode": int(st.st_ino),
                            "dev": int(st.st_dev),
                            "nlinkAfterDeploy": int(st.st_nlink),
                        })
                    entries[key] = item
                    result["captured"] += 1
                    result["moved_to_overwrite"] += 1
                    if not relink_after_capture:
                        remember_parent(src)
                    changed = True
                except Exception as exc:
                    result["failures"].append({"key": key, "error": str(exc)})
                    changed = True
            if runtime_parent_dirs:
                result["prunedDirs"] = prune_empty_dirs(
                    self.game_root, runtime_parent_dirs, baseline.get("dirs") or []
                )
            if changed:
                self._save_sweep_state(manifest, state, result)
            return finish(result, baseline)

    def _save_sweep_state(self, manifest, state, result):
        state_after = "Dirty" if (
            state == "Dirty" or result["conflicts"] or result["failures"] or result.get("blocked")
        ) else "Deployed"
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

    # ---------- deploy ----------

    def _atomic_copy_file(self, src, dst) -> None:
        """Copy via sibling temp + fsync + os.replace; never write onto a shared inode."""
        src = Path(src)
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(f"{dst.name}.tmp-{os.getpid()}-{next(_TMP_COUNTER)}")
        try:
            with open(ensure_long_path(src), "rb") as source, open(ensure_long_path(tmp), "wb") as target:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())
            if os.path.getsize(ensure_long_path(tmp)) != os.path.getsize(ensure_long_path(src)):
                raise OSError(f"Copy size mismatch for {src} -> {dst}")
            if long_exists(dst):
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
            src_st = os.stat(ensure_long_path(source))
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
        if long_exists(target):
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
            if long_exists(target):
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
            if long_exists(ow_path):
                if not long_is_file(ow_path):
                    raise RuntimeError(f"Generated overwrite path is not a file: {ow_path}")
                if sha256_file(ow_path) != sha:
                    recovery = self.state_dir / "reports" / f"recovery-{stamp}" / f"overwrite-{Path(rel).name}"
                    recovery.parent.mkdir(parents=True, exist_ok=True)
                    move_path(ow_path, recovery)
                    gen["overwriteRecovery"] = recovery.relative_to(self.state_dir).as_posix()
            atomic_write_bytes(ow_path, data)
            target = self.game_root / gen["preferredPath"]
            if long_exists(target):
                if long_is_dir(target):
                    raise RuntimeError(f"Generated modlist target is a directory: {target}")
                remove_file(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_copy_file(ow_path, target)
            st = os.stat(ensure_long_path(target))
            ow_st = os.stat(ensure_long_path(ow_path))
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
            dirs[:] = [d for d in dirs if not os.path.islink(ensure_long_path(os.path.join(root, d)))]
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
            "pluginVersion": PLUGIN_VERSION_TEXT,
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

    def _refuse_if_running_restore(self):
        self._process_cache = None
        running = self._running()
        if running:
            raise RuntimeError("Running process blocks restore: " + ", ".join(running))

    def _heal_failed_deploy(self, plan: dict, reason: str):
        self.log(f"Deploy failed: {reason}. Attempting self-heal.")
        data = self._journal_data(plan)
        try:
            self._refuse_if_running_restore()
            restorer = RestoreEngine(
                self.game_root, self.overwrite_dir, self.state_dir,
                self._harvest_filter(), self.log,
            )
            result = restorer.execute(data, filter_sweep=True)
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
        self._refuse_other_profile()
        if (
            long_is_file(self.state_dir / "state.json")
            and load_state(self.state_dir).get("state") in ("Deployed", "Dirty")
        ):
            self._refuse_if_running_restore()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            state = load_state(self.state_dir).get("state", "Clean")
            manifest_exists = long_is_file(self.state_dir / "manifest.json")
            baseline_present = baseline_exists(self.state_dir)
            baseline_missing = manifest_exists and not baseline_present
            if state in ("Interrupted", "Restoring"):
                raise RuntimeError("Previous operation is incomplete. Run Restore before deploying.")
            if state in ("Deployed", "Dirty"):
                self.log("Existing deployment found. Restoring it before the new Deploy.")
                self._restore_transaction(filter_sweep=True)

            plan = self._build_plan()
            if plan["blockers"]:
                raise RuntimeError(
                    "Deploy blocked: "
                    + "\n".join(str(item).strip().rstrip(".") + "." for item in plan["blockers"])
                )

            baseline_captured = False
            if not baseline_present and not baseline_missing:
                baseline_data = capture_baseline(
                    self.game_root, self.game_executable, self._harvest_filter(),
                    mod_inodes=self._mod_inode_set(), exclude_keys=load_kept_keys(self.state_dir),
                )
                if baseline_data.get("skippedLinked"):
                    raise RuntimeError(
                        "Game root contains linked files. Cannot capture clean baseline: "
                        + ", ".join(baseline_data["skippedLinked"])
                    )
                write_baseline(self.state_dir, baseline_data)
                baseline_captured = True

            backups_dir = self.state_dir / "backups"
            if long_exists(backups_dir) and any(backups_dir.iterdir()):
                raise RuntimeError(f"Stale backup directory exists: {backups_dir}. Run Restore or inspect it first.")
            if long_exists(backups_dir):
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
                        "fallback_copies": sum(
                            1 for e in plan["entries"].values()
                            if e.get("method") == "copy" and e.get("fallbackReason")
                        ),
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
        if long_is_file(manifest):
            return read_json(manifest)
        journal = self.state_dir / "journal.txt"
        if long_is_file(journal):
            return read_json(journal)
        return None

    def _cleanup_after_restore(self, result: dict):
        backups_dir = self.state_dir / "backups"
        conflicts = result.get("identity_conflicts") or result.get("overwrite_conflicts") or result.get("retained_backups")
        if long_exists(backups_dir):
            if conflicts:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                retained = self.state_dir / "reports" / f"retained-backups-{stamp}"
                retained.parent.mkdir(parents=True, exist_ok=True)
                if long_exists(retained):
                    shutil.rmtree(retained)
                shutil.move(str(backups_dir), str(retained))
                result["retained_backups_path"] = retained.relative_to(self.state_dir).as_posix()
            else:
                shutil.rmtree(backups_dir, ignore_errors=True)
        for name in ("manifest.json", "snapshot.txt", "journal.txt"):
            remove_file(self.state_dir / name)

    def _restore_transaction(self, resolutions=None, filter_sweep=False):
        self._refuse_if_running_restore()
        state = load_state(self.state_dir).get("state", "Clean")
        if state == "Clean":
            data = self._load_deployment_data()
            if data is None:
                return {"state": "Clean", "removed": 0, "restored": 0, "harvested": 0,
                        "ignored": 0, "whitelisted": 0, "identity_conflicts": [],
                        "overwrite_conflicts": [], "retained_backups": [], "removed_dirs": 0,
                        "generated_removed": 0, "generated_saved": 0, "harvest_skipped": False,
                        "captured_runtime": [], "runtime_replaced": [],
                        "protected_blocked": [], "protected_basegame_deletions": 0}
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
            result = restorer.execute(data, relink_after_capture=False, resolutions=resolutions, filter_sweep=filter_sweep)
            result["runtimeCapture"] = result.get("captured_runtime", [])
            try:
                self._record_last_sweep({
                    "state": "Clean", "captured": result.get("harvested", 0),
                    "conflicts": result.get("overwrite_conflicts") or [],
                    "failures": result.get("sweep_failures") or [],
                    "blocked": result.get("protected_blocked") or [],
                    "skipped": result.get("sweep_skipped"),
                    "relink_after_capture": False,
                }, load_baseline(self.state_dir))
            except Exception:
                pass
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

    def restore_preview(self):
        """Read-only Restore plan with protected basegame deletion count."""
        data = self._load_deployment_data()
        if data is None:
            return {
                "state": "Clean",
                "planned_remove": [],
                "planned_restore": [],
                "planned_capture": [],
                "protected_blocked": [],
                "protected_basegame_deletions": 0,
                "overwrite_conflicts": [],
                "identity_conflicts": [],
                "sweep_skipped": "not-deployed",
                "baselineStale": None,
            }
        restorer = RestoreEngine(
            self.game_root, self.overwrite_dir, self.state_dir,
            self._harvest_filter(), self.log,
        )
        result = restorer.preview(data)
        result["state"] = load_state(self.state_dir).get("state", "Clean")
        return result

    def restore(self, resolutions=None):
        self._refuse_if_running_restore()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with InstanceLock(self.state_dir):
            return self._restore_transaction(resolutions)
