"""Apply built-in and custom exclusions when harvesting or redeploying generated files."""
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

FILTER_FILE_NAME = "harvest_filters.txt"
DEFAULT_FILTER_PATH = Path(__file__).resolve().parents[2] / FILTER_FILE_NAME

# Protect build state and keep the harvest from recursing into its own output.
CORE_RULES = (
    "/standalone_generated_files/",
    "/standalone_metadata/",
    "/standalone_bridge/",
    ".deployment_state",
    "_wrapper_state.json",
    "_wrapper_state.json.tmp",
)

# Exclude files created by the plugin and diagnostics from the game and its tools.
DEFAULT_RULES = (
    "how to launch.txt",
    "steam_appid.txt",
    "wrapper_log.txt",
    "crash_log_*.txt",
    "_*_original.exe",
    "*_launcher_src.cs",
    "*.bat",
    "*.pdb",
    "*.log",
    "*.dmp",
)

CUSTOM_SECTION_HEADER = "# --- Custom rules (managed by the Harvest Filter tab) ---"

# Reject wildcard-only rules that could disable harvesting for the entire folder.
_TOO_BROAD = re.compile(r"[*/]+")

DEFAULT_FILTER_TEXT = """\
# Harvest filters
#
# Matching files and folders are skipped during harvest and redeployment.
# Add one case-insensitive pattern per line here or in the Harvest Filter tab.
# Lines beginning with "#" are comments.
#
#   *.tmp            matches a file or folder name at any depth
#   backup/          matches a folder and everything inside it
#   Data/SKSE/*.tmp  matches a path relative to the standalone root
#   /notes.txt       matches only at the standalone root
#   "*" and "?" stay within a path segment, while "**" can cross folders.
#
# Built-in exclusions always apply:
#   standalone_generated_files/, standalone_metadata/, standalone_bridge/,
#   .deployment_state, _wrapper_state.json, _wrapper_state.json.tmp,
#   how to launch.txt, steam_appid.txt, wrapper_log.txt, crash_log_*.txt, _*_original.exe,
#   *_launcher_src.cs, *.bat, *.pdb, *.log, *.dmp

""" + CUSTOM_SECTION_HEADER + """
# Examples (remove the leading "#" to enable):
# Data/backup/
# Data/SKSE/Plugins/StorageUtilData/
"""


def _glob_to_regex(glob: str) -> str:
    """Translate a lowercase harvest pattern into a regular expression."""
    out = []
    i, n = 0, len(glob)
    while i < n:
        c = glob[i]
        if c == "*":
            if glob.startswith("**/", i):
                out.append("(?:.*/)?")  # zero or more directories
                i += 3
                continue
            if glob.startswith("**", i):
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


class _Rule:
    __slots__ = ("regex", "dir_only", "match_name")

    def __init__(self, regex, dir_only, match_name):
        self.regex = regex
        self.dir_only = dir_only
        self.match_name = match_name  # True: match the entry name only; False: the full path


def _compile_rule(line: str):
    """Returns a _Rule for one pattern line, or None (with a warning) if it is unusable."""
    if line.startswith("!"):
        logger.warning("Harvest filter: negation is not supported, ignored: %s", line)
        return None
    if _TOO_BROAD.fullmatch(line):
        logger.warning("Harvest filter: wildcard-only pattern ignored: %s", line)
        return None
    dir_only = line.endswith("/")
    anchored = line.startswith("/")
    body = line.strip("/").lower()
    if not body:
        logger.warning("Harvest filter: empty pattern ignored: %r", line)
        return None
    match_name = "/" not in body and not anchored
    try:
        regex = re.compile(_glob_to_regex(body))
    except re.error as e:
        logger.warning("Harvest filter: invalid pattern ignored: %s (%s)", line, e)
        return None
    return _Rule(regex, dir_only, match_name)


class HarvestFilter:
    def __init__(self, rule_lines):
        self._rules = []
        seen = set()

        def _add(raw):
            line = raw.strip()
            if not line or line.startswith("#") or line.lower() in seen:
                return False
            rule = _compile_rule(line)
            if rule is None:
                return False
            seen.add(line.lower())
            self._rules.append(rule)
            return True

        # Built-in rules are always applied, even if the file no longer lists them.
        for raw in list(CORE_RULES) + list(DEFAULT_RULES):
            _add(raw)
        self.builtin_rule_count = len(self._rules)

        # A file line that repeats a built-in rule is skipped, so only real extras are counted.
        self.user_rule_count = sum(1 for raw in rule_lines if _add(raw))

    @classmethod
    def load(cls, path=None, create_if_missing: bool = True) -> "HarvestFilter":
        """
        Loads the filter from path (default: harvest_filters.txt in the plugin root).
        Never raises: an unreadable file falls back to the built-in defaults.
        """
        path = Path(path) if path else DEFAULT_FILTER_PATH

        if not path.exists() and create_if_missing:
            try:
                path.write_text(DEFAULT_FILTER_TEXT, encoding="utf-8")
                logger.info("Harvest filter: default config created at %s", path)
            except OSError as e:
                logger.warning("Harvest filter: could not create %s: %s", path, e)

        try:
            text = path.read_text(encoding="utf-8-sig")
            source = str(path)
        except (OSError, UnicodeError) as e:
            logger.warning("Harvest filter: could not read %s (%s) — using built-in defaults.", path, e)
            text = DEFAULT_FILTER_TEXT
            source = "built-in defaults"

        instance = cls(text.splitlines())
        logger.info(
            "Harvest filter: %d rule(s) loaded from %s (+%d built-in).",
            instance.user_rule_count, source, instance.builtin_rule_count,
        )
        return instance

    @staticmethod
    def _normalize(rel_path) -> str:
        return str(rel_path).replace("\\", "/").strip("/").lower()

    def is_excluded(self, rel_path, is_dir: bool) -> bool:
        """
        True if this single entry matches a rule. rel_path is relative to the standalone
        root. Parent folders are not checked: the harvest walk prunes excluded folders.
        """
        rel = self._normalize(rel_path)
        if not rel:
            return False
        name = rel.rsplit("/", 1)[-1]
        for rule in self._rules:
            if rule.dir_only and not is_dir:
                continue
            if rule.regex.fullmatch(name if rule.match_name else rel):
                return True
        return False

    def is_path_excluded(self, rel_path) -> bool:
        """True if the file at rel_path, or any folder above it, matches a rule."""
        parts = self._normalize(rel_path).split("/")
        for depth in range(1, len(parts)):
            if self.is_excluded("/".join(parts[:depth]), True):
                return True
        return self.is_excluded("/".join(parts), False)


def builtin_rules() -> dict:
    """The locked rules, for display: {'core': [...], 'default': [...]}."""
    return {"core": list(CORE_RULES), "default": list(DEFAULT_RULES)}


def _builtin_keys() -> set:
    return {r.lower() for r in CORE_RULES} | {r.lower() for r in DEFAULT_RULES}


def _is_rule_line(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("#")


def _read_raw(path: Path) -> str:
    """File text with its original line endings; '' if the file does not exist yet."""
    if not path.exists():
        return ""
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        return f.read()


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def read_user_rules(path=None) -> list:
    """Active rule lines of the file that are not built in, in file order, without repeats."""
    path = Path(path) if path else DEFAULT_FILTER_PATH
    try:
        text = _read_raw(path)
    except OSError as e:
        logger.warning("Harvest filter: could not read %s: %s", path, e)
        return []
    builtin = _builtin_keys()
    seen, rules = set(), []
    for line in text.splitlines():
        if not _is_rule_line(line):
            continue
        rule = line.strip()
        key = rule.lower()
        if key in builtin or key in seen:
            continue
        seen.add(key)
        rules.append(rule)
    return rules


def validate_rule(text, existing_user_rules=()) -> tuple:
    """Returns (ok, message). message is the cleaned rule when ok, otherwise the reason."""
    rule = (text or "").strip()
    if not rule:
        return False, "Enter a rule."
    if any(ord(c) < 32 for c in rule):
        return False, "Rule must be a single line without control characters."
    if rule.startswith("#"):
        return False, 'A rule cannot start with "#" (that would be a comment).'
    if rule.startswith("!"):
        return False, 'Negation ("!") is not supported.'
    if _TOO_BROAD.fullmatch(rule):
        return False, "This rule matches everything. Add a name or extension."
    if _compile_rule(rule) is None:
        return False, "Invalid pattern."
    key = rule.lower()
    if key in _builtin_keys():
        return False, f'"{rule}" is already a built-in rule.'
    if key in {r.lower() for r in existing_user_rules}:
        return False, f'"{rule}" is already in the list.'
    return True, rule


def add_user_rule(text, path=None) -> tuple:
    """Validates and appends a rule to the custom section. Returns (ok, message)."""
    path = Path(path) if path else DEFAULT_FILTER_PATH
    try:
        raw = _read_raw(path) if path.exists() else DEFAULT_FILTER_TEXT
    except OSError as e:
        return False, f"Could not read {path.name}: {e}"

    ok, msg = validate_rule(text, read_user_rules(path) if path.exists() else [])
    if not ok:
        return False, msg
    rule = msg

    eol = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.splitlines(keepends=True)

    header_idx = next((i for i, l in enumerate(lines) if l.strip() == CUSTOM_SECTION_HEADER), None)
    if header_idx is None:
        # No managed section yet: start one at the end of the file.
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += eol
        if lines and lines[-1].strip():
            lines.append(eol)
        lines.append(CUSTOM_SECTION_HEADER + eol)
        insert_at = len(lines)
    else:
        # End of the managed section: the next "# ---" section header, or end of file.
        insert_at = next((i for i in range(header_idx + 1, len(lines))
                          if lines[i].strip().startswith("# ---")), len(lines))
        while insert_at - 1 > header_idx and not lines[insert_at - 1].strip():
            insert_at -= 1
        if not lines[insert_at - 1].endswith(("\n", "\r")):
            lines[insert_at - 1] += eol

    lines.insert(insert_at, rule + eol)
    try:
        _write_atomic(path, "".join(lines))
    except OSError as e:
        return False, f"Could not save {path.name}: {e}"
    logger.info("Harvest filter: rule added from UI: %s", rule)
    return True, rule


def remove_user_rule(text, path=None) -> tuple:
    """Removes every active line equal to the rule (case-insensitive). Returns (ok, message)."""
    path = Path(path) if path else DEFAULT_FILTER_PATH
    rule = (text or "").strip()
    key = rule.lower()
    if key in _builtin_keys():
        return False, f'"{rule}" is a built-in rule and cannot be removed.'
    try:
        raw = _read_raw(path)
    except OSError as e:
        return False, f"Could not read {path.name}: {e}"

    lines = raw.splitlines(keepends=True)
    kept = [l for l in lines if not (_is_rule_line(l) and l.strip().lower() == key)]
    if len(kept) == len(lines):
        return False, f'"{rule}" was not found in {path.name}.'
    try:
        _write_atomic(path, "".join(kept))
    except OSError as e:
        return False, f"Could not save {path.name}: {e}"
    logger.info("Harvest filter: rule removed from UI: %s", rule)
    return True, rule
