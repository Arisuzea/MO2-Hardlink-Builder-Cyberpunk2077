"""Pure Cyberpunk 2077 domain classification for review rows and indicators."""

import fnmatch

PROTECTED_BASEGAME = "Protected Basegame"
LOGS_EPHEMERAL = "Logs & Ephemeral"
LOAD_ORDER_REGISTRY = "Load Order & Mutable Registry"
USER_CONFIGS = "User Configs & Persistent State"
FRAMEWORKS_PLUGINS = "Frameworks & Plugins"

DOMAINS = (
    PROTECTED_BASEGAME,
    LOGS_EPHEMERAL,
    LOAD_ORDER_REGISTRY,
    USER_CONFIGS,
    FRAMEWORKS_PLUGINS,
)

FRAMEWORK_CET = "CET"
FRAMEWORK_RED4EXT = "RED4ext"
FRAMEWORK_REDSCRIPT = "Redscript"
FRAMEWORK_TWEAKXL = "TweakXL"
FRAMEWORK_ARCHIVEXL = "ArchiveXL"

_EPHEMERAL_BASENAME_PATTERNS = (
    "*.log",
    "*.log.*",
    "*.previous.log",
    "*.dmp",
    "crash_log_*",
    "*.tmp",
    "*.sqlite3-journal",
    "*.sqlite3-wal",
    "*.sqlite3-shm",
    "desktop.ini",
    "thumbs.db",
    "redscope-internal.log*",
)

_EPHEMERAL_PREFIXES = (
    "r6/logs/",
    "red4ext/logs/",
    "engine/cache/",
    "bin/x64/plugins/cyber_engine_tweaks/logs/",
    "bin/x64/plugins/advancedcrashreporter/reports/",
    "red4ext/plugins/redscope/crashes/",
    "red4ext/plugins/redscope/redscope-internal.log",
)

_CONFIG_EXTENSIONS = (
    ".ini", ".cfg", ".toml", ".json",
    ".sqlite", ".sqlite3", ".db",
)

_PROTECTED_PREFIXES = (
    "archive/pc/content/",
    "r6/cache/",
)


def normalize_rel(path) -> str:
    text = str(path or "").replace("\\", "/")
    if text.startswith("./"):
        text = text[2:]
    return text.lstrip("/").lower()


def is_ephemeral(path) -> bool:
    rel = normalize_rel(path)
    if not rel:
        return False
    for prefix in _EPHEMERAL_PREFIXES:
        if rel == prefix or rel.startswith(prefix):
            return True
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in _EPHEMERAL_BASENAME_PATTERNS)


def framework_tag(path):
    rel = normalize_rel(path)
    if rel.startswith("bin/x64/plugins/cyber_engine_tweaks/"):
        return FRAMEWORK_CET
    if rel.startswith("red4ext/"):
        return FRAMEWORK_RED4EXT
    if rel.startswith(("r6/scripts/", "r6/scripts", "engine/")):
        return FRAMEWORK_REDSCRIPT
    if rel.startswith("r6/tweaks/"):
        return FRAMEWORK_TWEAKXL
    if rel.startswith("archive/pc/mod/") or rel.endswith((".xl", ".archive.xl")):
        return FRAMEWORK_ARCHIVEXL
    return None


def domain_for_path(path, baseline=False, owner="", mutable_class=None) -> str:
    rel = normalize_rel(path)
    owner_text = str(owner or "").strip()
    base_owned = bool(baseline) and owner_text.lower() in ("", "basegame", "baseline", "vanilla")
    if bool(baseline) and (
        rel == "bin/x64/cyberpunk2077.exe"
        or rel.startswith(_PROTECTED_PREFIXES)
        or base_owned
    ):
        return PROTECTED_BASEGAME
    if is_ephemeral(rel):
        return LOGS_EPHEMERAL
    if rel == "archive/pc/mod/modlist.txt":
        return LOAD_ORDER_REGISTRY
    if rel.startswith("r6/cache/"):
        return LOAD_ORDER_REGISTRY
    if rel.startswith("r6/storages/"):
        return USER_CONFIGS
    if rel.endswith(_CONFIG_EXTENSIONS):
        return USER_CONFIGS
    if framework_tag(rel) is not None or rel.startswith((
        "bin/x64/", "archive/pc/mod/", "r6/", "engine/", "red4ext/", "tools/",
    )):
        return FRAMEWORKS_PLUGINS
    return FRAMEWORKS_PLUGINS


def classify_row(row, baseline_keys=()) -> dict:
    path = str(row.get("path") or row.get("key") or "")
    key = normalize_rel(row.get("key") or path)
    baseline_keys = {normalize_rel(item) for item in baseline_keys}
    baseline = bool(row.get("baseline")) or key in baseline_keys or normalize_rel(path) in baseline_keys
    owner = row.get("mod") or row.get("owner") or ""
    domain = row.get("domain") or domain_for_path(
        path, baseline=baseline, owner=owner,
        mutable_class=row.get("mutableRule") or row.get("mutableClass"),
    )
    return {
        "domain": domain,
        "frameworkTag": row.get("frameworkTag") or framework_tag(path),
        "baseline": baseline,
    }


def domain_restore_blocked(domain: str, blocked_count: int = 0) -> bool:
    if blocked_count:
        return True
    return domain == PROTECTED_BASEGAME
