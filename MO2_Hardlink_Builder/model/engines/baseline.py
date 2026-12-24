"""Clean baseline snapshot, exe fingerprinting, and untracked-file helpers."""

import ctypes
import os
import stat
from ctypes import wintypes
from pathlib import Path

from ..state import atomic_write_json, now_iso, read_json
from .path_utils import ensure_long_path, is_same_file, long_exists, long_is_dir, normalize_key

BASELINE_FILE = "clean_baseline.json"
KEPT_FILE = "kept_files.json"
SCHEMA_VERSION = 2
DEFAULT_GAME_EXE = "bin/x64/Cyberpunk2077.exe"
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
PROTECTED_RULES = (
    "bin/x64/cyberpunk2077.exe",
    "archive/pc/content/",
    "r6/cache/",
)
# Locations that never exist in a vanilla Cyberpunk 2077 install.
MOD_ONLY_PREFIXES = (
    "archive/pc/mod/",
    "mods/",
    "red4ext/",
    "r6/scripts/",
    "r6/tweaks/",
    "bin/x64/plugins/",
)
MOD_ONLY_FILES = (
    "bin/x64/version.dll",
    "bin/x64/winmm.dll",
)
# Created by the game/REDmod in an otherwise empty mods folder.
GAME_PROVIDED_FILES = ("mods/.stub",)
_VERSION_API = None


def _version_api():
    global _VERSION_API
    if _VERSION_API is None:
        if os.name != "nt":
            _VERSION_API = False
            return False
        try:
            version = ctypes.WinDLL("version", use_last_error=True)
            version.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
            version.GetFileVersionInfoSizeW.argtypes = [
                ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)
            ]
            version.GetFileVersionInfoW.restype = wintypes.BOOL
            version.GetFileVersionInfoW.argtypes = [
                ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p
            ]
            version.VerQueryValueW.restype = wintypes.BOOL
            version.VerQueryValueW.argtypes = [
                ctypes.c_void_p, ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
            ]
            _VERSION_API = version
        except Exception:
            _VERSION_API = False
    return _VERSION_API


class _VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", ctypes.c_uint32),
        ("dwStrucVersion", ctypes.c_uint32),
        ("dwFileVersionMS", ctypes.c_uint32),
        ("dwFileVersionLS", ctypes.c_uint32),
        ("dwProductVersionMS", ctypes.c_uint32),
        ("dwProductVersionLS", ctypes.c_uint32),
    ]


def _read_file_version(path):
    version = _version_api()
    if not version:
        return None
    try:
        handle = ctypes.c_uint32()
        full = str(Path(path).resolve())
        size = version.GetFileVersionInfoSizeW(full, ctypes.byref(handle))
        if not size:
            return None
        buffer = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(full, 0, size, buffer):
            return None
        pointer = ctypes.c_void_p()
        length = ctypes.c_uint32()
        if not version.VerQueryValueW(buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)):
            return None
        if not pointer.value or length.value < ctypes.sizeof(_VS_FIXEDFILEINFO):
            return None
        info = ctypes.cast(pointer, ctypes.POINTER(_VS_FIXEDFILEINFO)).contents
        parts = (
            info.dwFileVersionMS >> 16, info.dwFileVersionMS & 0xFFFF,
            info.dwFileVersionLS >> 16, info.dwFileVersionLS & 0xFFFF,
        )
        return ".".join(str(part) for part in parts)
    except Exception:
        return None


def exe_fingerprint(game_root, game_executable):
    exe = Path(game_executable)
    if not exe.is_absolute():
        exe = Path(game_root) / exe
    fingerprint = {"fileVersion": None, "size": 0, "mtimeNs": 0}
    try:
        st = os.stat(ensure_long_path(exe))
    except OSError:
        return fingerprint
    fingerprint["size"] = int(st.st_size)
    fingerprint["mtimeNs"] = int(st.st_mtime_ns)
    version = _read_file_version(exe)
    if version:
        fingerprint["fileVersion"] = version
    return fingerprint


def is_link_or_junction(path) -> bool:
    try:
        if os.path.islink(ensure_long_path(path)):
            return True
        if os.name == "nt":
            st = os.lstat(ensure_long_path(path))
            return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return False
    return False


def is_protected_key(key) -> bool:
    key = normalize_key(key)
    return any(key.startswith(rule) if rule.endswith("/") else key == rule for rule in PROTECTED_RULES)


def is_game_provided_key(key) -> bool:
    return normalize_key(key) in GAME_PROVIDED_FILES


def is_mod_only_key(key) -> bool:
    key = normalize_key(key)
    if key in GAME_PROVIDED_FILES:
        return False
    if key in MOD_ONLY_FILES:
        return True
    return any(key == prefix.rstrip("/") or key.startswith(prefix) for prefix in MOD_ONLY_PREFIXES)


def load_kept_keys(state_dir) -> set:
    try:
        data = read_json(Path(state_dir) / KEPT_FILE, default=None)
    except (OSError, ValueError):
        return set()
    keys = data.get("files") if isinstance(data, dict) else data
    if not isinstance(keys, list):
        return set()
    return {normalize_key(key) for key in keys if isinstance(key, str) and key}


def write_kept_keys(state_dir, keys) -> None:
    atomic_write_json(Path(state_dir) / KEPT_FILE, {"files": sorted(set(keys))})


def capture_baseline(game_root, game_executable, harvest_filter=None, mod_inodes=None, exclude_keys=None):
    from .harvest_filter import FILTER_VERSION

    game_root = Path(game_root)
    files = {}
    dirs = set()
    skipped_linked = []
    inodes = set(mod_inodes or ())
    excluded = {normalize_key(key) for key in (exclude_keys or ())}
    for root, dir_names, file_names in os.walk(str(game_root), followlinks=False):
        kept = []
        for dir_name in dir_names:
            full = Path(root) / dir_name
            if is_link_or_junction(full):
                continue
            kept.append(dir_name)
            rel = full.relative_to(game_root).as_posix()
            dir_key = normalize_key(rel)
            if not is_mod_only_key(dir_key):
                dirs.add(dir_key + "/")
        dir_names[:] = kept
        for file_name in file_names:
            full = Path(root) / file_name
            if is_link_or_junction(full):
                continue
            rel = full.relative_to(game_root).as_posix()
            key = normalize_key(rel)
            if (
                key in excluded
                or is_game_provided_key(key)
                or is_mod_only_key(key)
                or (harvest_filter is not None and harvest_filter.is_path_excluded(key))
            ):
                continue
            try:
                st = os.stat(ensure_long_path(full))
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if getattr(st, "st_nlink", 1) > 1 or (int(st.st_dev), int(st.st_ino)) in inodes:
                skipped_linked.append(key)
                continue
            files[key] = {
                "size": int(st.st_size),
                "mtimeNs": int(st.st_mtime_ns),
            }
    rules = harvest_filter.lines() if harvest_filter is not None else []
    filter_hash = harvest_filter.fingerprint() if harvest_filter is not None else None
    return {
        "schemaVersion": SCHEMA_VERSION,
        "filterVersion": FILTER_VERSION,
        "filterHash": filter_hash,
        "ephemeralRules": rules,
        "protectedRules": list(PROTECTED_RULES),
        "createdAt": now_iso(),
        "gameRoot": str(game_root),
        "gameExecutable": str(game_executable).replace("\\", "/"),
        "exeFingerprint": exe_fingerprint(game_root, game_executable),
        "files": dict(sorted(files.items())),
        "dirs": sorted(dirs),
        "skippedLinked": sorted(set(skipped_linked)),
    }


def load_baseline(state_dir):
    try:
        data = read_json(Path(state_dir) / BASELINE_FILE, default=None)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("files"), dict) or not isinstance(data.get("dirs"), list):
        return None
    if data.get("schemaVersion") not in (1, 2):
        return None
    return data


def baseline_exists(state_dir) -> bool:
    return load_baseline(state_dir) is not None


def write_baseline(state_dir, data) -> None:
    atomic_write_json(Path(state_dir) / BASELINE_FILE, data)


def baseline_stale_reason(baseline, game_root, game_executable=None):
    if not isinstance(baseline, dict):
        return "Clean baseline is missing."
    exe = game_executable or baseline.get("gameExecutable") or DEFAULT_GAME_EXE
    current = exe_fingerprint(game_root, exe)
    if not current.get("size") and not current.get("mtimeNs"):
        return "Game executable is missing; cannot verify the clean baseline."
    expected = baseline.get("exeFingerprint") or {}
    if expected.get("fileVersion") != current.get("fileVersion"):
        return (
            f"Game executable version changed "
            f"({expected.get('fileVersion')} -> {current.get('fileVersion')})."
        )
    if expected.get("size") != current.get("size") or expected.get("mtimeNs") != current.get("mtimeNs"):
        return "Game executable size or modification time changed since the clean baseline."
    return None


def manifest_tracked_keys(manifest) -> set:
    tracked = set()
    if not isinstance(manifest, dict):
        return tracked
    for section in ("entries", "generated"):
        block = manifest.get(section) or {}
        if isinstance(block, dict):
            tracked.update(normalize_key(key) for key in block.keys())
    return tracked


def scan_game_tree(game_root, baseline, manifest, harvest_filter=None, noise_out=None, kept_keys=None):
    """Return (untracked [(rel, key)], all_dirs) skipping links/junctions and noise."""
    game_root = Path(game_root)
    known = set((baseline or {}).get("files") or {}) | manifest_tracked_keys(manifest)
    known |= {normalize_key(key) for key in (kept_keys or ())}
    untracked = []
    all_dirs = []
    for root, dir_names, file_names in os.walk(str(game_root), followlinks=False):
        kept = []
        for dir_name in dir_names:
            full = Path(root) / dir_name
            if is_link_or_junction(full):
                continue
            kept.append(dir_name)
            all_dirs.append(full.relative_to(game_root).as_posix())
        dir_names[:] = kept
        for file_name in file_names:
            full = Path(root) / file_name
            if is_link_or_junction(full):
                continue
            rel = full.relative_to(game_root).as_posix()
            key = normalize_key(rel)
            if is_game_provided_key(key):
                continue
            if harvest_filter is not None and harvest_filter.is_path_excluded(key):
                if noise_out is not None and key not in known:
                    noise_out.append((rel, key))
                continue
            if key not in known:
                untracked.append((rel, key))
    untracked.sort(key=lambda item: item[1])
    if noise_out is not None:
        noise_out.sort(key=lambda item: item[1])
    return untracked, all_dirs


def scan_unclean_tree(game_root, baseline, harvest_filter=None, kept_keys=None):
    """Classify game-root files for a Clean state (read-only).

    Returns (unclean, verify, kept). An unclean row is a file absent from the
    baseline or sitting in a mod-only location (even when the baseline lists
    it). Kept rows are remembered files left in place. Verify rows are
    report-only: changed, missing, or protected paths. Noise is ignored
    outside mod-only locations; a missing baseline skips check (a) and reports
    nothing as verify.
    """
    game_root = Path(game_root)
    kept = {normalize_key(key) for key in (kept_keys or ())}
    found = {}
    for root, dir_names, file_names in os.walk(str(game_root), followlinks=False):
        dir_names[:] = [name for name in dir_names if not is_link_or_junction(Path(root) / name)]
        for file_name in file_names:
            full = Path(root) / file_name
            if is_link_or_junction(full):
                continue
            try:
                st = os.stat(ensure_long_path(full))
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            rel = full.relative_to(game_root).as_posix()
            found[normalize_key(rel)] = (rel, int(st.st_size), int(st.st_mtime_ns))
    known = baseline.get("files") if isinstance(baseline, dict) and isinstance(baseline.get("files"), dict) else None
    unclean = []
    verify = []
    kept_rows = []
    for key in sorted(found):
        rel, size, mtime_ns = found[key]
        if is_game_provided_key(key):
            continue
        mod_only = is_mod_only_key(key)
        protected = is_protected_key(key)
        record = known.get(key) if known is not None else None
        in_baseline = isinstance(record, dict)
        if key in kept and not protected:
            kept_rows.append({
                "key": key, "path": rel, "size": size, "reason": "kept",
                "modOnly": mod_only, "inBaseline": in_baseline,
            })
            continue
        if mod_only and not protected:
            unclean.append({
                "key": key, "path": rel, "size": size, "reason": "modOnly",
                "modOnly": True, "inBaseline": in_baseline,
            })
            continue
        if known is None:
            continue
        if in_baseline:
            changed = ("size" in record and size != int(record.get("size", -1))) or (
                "mtimeNs" in record and mtime_ns != int(record.get("mtimeNs", -1)))
            if changed:
                verify.append({"key": key, "path": rel, "size": size, "reason": "changed"})
            continue
        if protected:
            verify.append({"key": key, "path": rel, "size": size, "reason": "protected"})
            continue
        if harvest_filter is not None and harvest_filter.is_path_excluded(key):
            continue
        unclean.append({
            "key": key, "path": rel, "size": size, "reason": "untracked",
            "modOnly": False, "inBaseline": False,
        })
    if known is not None:
        for key in sorted(known):
            if key in found or key in kept or is_mod_only_key(key):
                continue
            verify.append({"key": key, "path": key, "size": None, "reason": "missing"})
    verify.sort(key=lambda row: row["key"])
    return unclean, verify, kept_rows


def move_collision_safe(src, dst, conflict_root, rel):
    """Move without clobbering; returns 'moved', 'samefile', or 'conflict'."""
    from .restore_engine import move_path

    src = Path(src)
    dst = Path(dst)
    if not long_exists(dst):
        move_path(src, dst)
        return "moved"
    if is_same_file(src, dst):
        return "samefile"
    conflict = Path(conflict_root) / rel
    conflict.parent.mkdir(parents=True, exist_ok=True)
    move_path(src, conflict)
    return "conflict"


def prune_empty_dirs(game_root, candidate_dirs, baseline_dirs) -> int:
    game_root = Path(game_root)
    protected = set(baseline_dirs or [])
    removed = 0
    for rel_dir in sorted(set(candidate_dirs), key=lambda p: p.count("/"), reverse=True):
        if normalize_key(rel_dir) + "/" in protected:
            continue
        try:
            target = Path(ensure_long_path(game_root / rel_dir))
            if is_link_or_junction(target):
                continue
            if long_is_dir(target) and not any(target.iterdir()):
                target.rmdir()
                removed += 1
        except OSError:
            pass
    return removed
