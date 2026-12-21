"""Read-only profile scanner for the Cyberpunk 2077 game root."""

import os
import stat as stat_module
from pathlib import Path

from ..state import now_iso
from .path_utils import ensure_long_path, long_is_dir, long_is_file, normalize_key

ALLOWED_TOP_LEVEL = frozenset({"archive", "bin", "engine", "mods", "r6", "red4ext", "tools"})
GENERATED_MODLIST = "archive/pc/mod/modlist.txt"

_ROOT_DOC_NAMES = frozenset({
    "readme.md", "readme.txt", "license", "license.txt", "license.md",
    "changelog.md", "changelog.txt", "cleaner.bat", "cleanerhelper.ps1",
})


def is_separator_name(name: str) -> bool:
    return name.lower().endswith("_separator") or name.startswith("---")


def _skip_reason(parts, file_name, harvest_filter):
    if len(parts) == 1 and file_name.lower() in ("meta.ini", "mo2_separator.txt"):
        return "metadata"
    if len(parts) == 1 and (file_name.lower() in _ROOT_DOC_NAMES or file_name.lower().endswith((".bat", ".ps1"))):
        return "root_docs"
    return None


def _map_parts(parts):
    parts = list(parts)
    if parts and parts[0].lower() == "root" and len(parts) > 1:
        parts = parts[1:]
    if len(parts) == 1 and Path(parts[0]).suffix.lower() in (".archive", ".xl"):
        return ("archive", "pc", "mod", parts[0]), None
    top = parts[0].lower() if parts else ""
    if top not in ALLOWED_TOP_LEVEL:
        return None, "unknown_top_level"
    if (len(parts) >= 3 and top == "archive"
            and parts[1].lower() == "pc" and parts[2].lower() == "patch"):
        parts = ["archive", "pc", "mod", *parts[3:]]
    return tuple(parts), None


_MUTABLE_EXTENSIONS = (".ini", ".cfg", ".toml", ".sqlite", ".sqlite3", ".db")


def classify_mutable(rel_lower: str):
    if rel_lower.startswith("r6/storages/"):
        return "rcf_storage"
    if rel_lower.startswith("bin/x64/plugins/cyber_engine_tweaks/"):
        return "cet_state"
    if rel_lower.startswith("red4ext/"):
        return "red4ext"
    if rel_lower.startswith("r6/cache/"):
        return "r6_cache"
    if rel_lower.endswith(".exe"):
        return "executables"
    if rel_lower.endswith(_MUTABLE_EXTENSIONS):
        return "config_state"
    return None


def link_method_for_key(key: str) -> str:
    """Hardlink all mod-deployed files; OSError fallback copies live in _place_entry."""
    return "hardlink"


def map_relative(parts, file_name, harvest_filter):
    """Map one mod-relative file to (preferredPath, key, skip_reason)."""
    parts = list(parts)
    reason = _skip_reason(parts, file_name, harvest_filter)
    if reason:
        return None, None, reason
    mapped_parts, reason = _map_parts(parts)
    if mapped_parts is None:
        return None, None, reason
    target = "/".join(mapped_parts)
    key = normalize_key(target)
    if key == GENERATED_MODLIST:
        return None, None, "generated_source"
    if harvest_filter.is_path_excluded(key):
        return None, None, "noise"
    return target, key, None


def iter_mod_target_keys(mod_dir, harvest_filter):
    """Yield normalized target keys for files inside one mod folder."""
    mod_dir = Path(mod_dir)
    for root, dirs, files in os.walk(mod_dir, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(ensure_long_path(os.path.join(root, d)))]
        for file_name in files:
            rel = (Path(root) / file_name).relative_to(mod_dir)
            _target, key, _reason = map_relative(rel.parts, file_name, harvest_filter)
            if key:
                yield key


def collect_mod_keys(mods_dir, mod_name, harvest_filter) -> set:
    folder = Path(mods_dir) / mod_name
    if not long_is_dir(folder):
        return set()
    return set(iter_mod_target_keys(folder, harvest_filter))


def manifest_keys_for_mod(manifest, mod_name) -> set:
    entries = (manifest or {}).get("entries") or {}
    return {
        key for key, info in entries.items()
        if isinstance(info, dict) and info.get("mod") == mod_name
    }


def scan_profile(mods_dir, overwrite_dir, profile_dir, active_mods, harvest_filter):
    mods_dir = Path(mods_dir)
    overwrite_dir = Path(overwrite_dir)
    profile_dir = Path(profile_dir)

    entries = {}
    conflicts = set()
    filtered = {}
    mutable = {}
    load_order = []
    separators = 0
    real_mods = 0
    missing_mods = 0
    scan_failures = {}
    skipped_generated_sources = 0

    def skip(reason):
        filtered[reason] = filtered.get(reason, 0) + 1

    def scan_folder(folder: Path, mod_name: str, priority: int):
        nonlocal skipped_generated_sources
        try:
            walker = os.walk(folder, followlinks=False)
            for root, dirs, files in walker:
                dirs[:] = [d for d in dirs if not os.path.islink(ensure_long_path(os.path.join(root, d)))]
                for file_name in files:
                    full = Path(root) / file_name
                    rel = full.relative_to(folder)
                    target, key, reason = map_relative(rel.parts, file_name, harvest_filter)
                    if reason:
                        if reason == "generated_source":
                            skipped_generated_sources += 1
                        skip(reason)
                        continue
                    try:
                        st = os.stat(ensure_long_path(full))
                    except OSError as e:
                        scan_failures.setdefault(mod_name, []).append(f"{file_name}: {e}")
                        continue
                    if not stat_module.S_ISREG(st.st_mode):
                        continue
                    if key in entries and entries[key]["source"] != str(full):
                        conflicts.add(key)
                    entries[key] = {
                        "source": str(full),
                        "mod": mod_name,
                        "preferredPath": target,
                        "size": st.st_size,
                        "mtime_ns": st.st_mtime_ns,
                        "priority": priority,
                    }
        except OSError as e:
            scan_failures.setdefault(mod_name, []).append(str(e))

    for i, mod_name in enumerate(active_mods):
        load_order.append(mod_name)
        folder = mods_dir / mod_name
        if not long_is_dir(folder):
            if is_separator_name(mod_name):
                separators += 1
            else:
                missing_mods += 1
            continue
        if is_separator_name(mod_name) or long_is_file(folder / "mo2_separator.txt"):
            separators += 1
            continue
        real_mods += 1
        scan_folder(folder, mod_name, i)

    load_order.append("Overwrite")
    if long_is_dir(overwrite_dir):
        scan_folder(overwrite_dir, "Overwrite", len(active_mods))

    total_bytes = sum(info["size"] for info in entries.values())
    for key, info in entries.items():
        cls = classify_mutable(key)
        if cls:
            bucket = mutable.setdefault(cls, {"count": 0, "bytes": 0})
            bucket["count"] += 1
            bucket["bytes"] += info["size"]

    return {
        "entries": entries,
        "load_order": load_order,
        "stats": {
            "active_mods": len(active_mods),
            "real_mods": real_mods,
            "separators": separators,
            "missing_mods": missing_mods,
            "winning_paths": len(entries),
            "total_bytes": total_bytes,
            "conflicts": len(conflicts),
            "filtered": filtered,
            "mutable": mutable,
            "skipped_generated_sources": skipped_generated_sources,
            "scan_failures": scan_failures,
            "scannedAt": now_iso(),
        },
    }
