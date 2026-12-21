"""Noise filter used by Deploy scanning and Restore harvesting."""

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

FILTER_FILE_NAME = "harvest_filters.txt"
DEFAULT_FILTER_PATH = Path(__file__).resolve().parents[2] / FILTER_FILE_NAME
FILTER_VERSION = "2"

# Patterns are matched against a lowercase game-root-relative path.
# A pattern without "/" matches the entry basename at any depth.
DEFAULT_RULES = (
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
    "r6/logs/",
    "red4ext/logs/",
    "engine/cache/",
    "bin/x64/plugins/cyber_engine_tweaks/logs/",
    "bin/x64/plugins/advancedcrashreporter/reports/",
    "red4ext/plugins/redscope/crashes/",
    "red4ext/plugins/redscope/redscope-internal.log*",
)

DEFAULT_FILTER_TEXT = """# Harvest and deploy noise filter
# One case-insensitive glob per line. Blank lines and # comments are ignored.
# A pattern without / matches a file name at any depth.
# A trailing / matches a directory and everything below it.
# Built-in Cyberpunk noise rules are always applied:
#   *.log, *.log.*, *.previous.log, *.dmp, crash_log_*, *.tmp,
#   *.sqlite3-journal, *.sqlite3-wal, *.sqlite3-shm,
#   desktop.ini, thumbs.db, r6/logs/, red4ext/logs/, engine/cache/,
#   bin/x64/plugins/cyber_engine_tweaks/logs/,
#   bin/x64/plugins/advancedcrashreporter/reports/,
#   red4ext/plugins/redscope/crashes/, red4ext/plugins/redscope/redscope-internal.log*
"""


def _glob_to_regex(pattern: str) -> str:
    out = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "*":
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
                continue
            if pattern.startswith("**", i):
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


class HarvestFilter:
    def __init__(self, rule_lines=()):
        self._rules = []
        self._lines = []
        seen = set()

        def add(raw):
            line = raw.strip().lower()
            if not line or line.startswith("#") or line in seen:
                return
            seen.add(line)
            dir_only = line.endswith("/")
            body = line.strip("/")
            if not body:
                return
            basename_only = "/" not in body
            self._rules.append((re.compile(_glob_to_regex(body)), dir_only, basename_only))
            self._lines.append(line)

        for rule in DEFAULT_RULES:
            add(rule)
        for rule in rule_lines:
            add(rule)

    def lines(self):
        return list(self._lines)

    def fingerprint(self) -> str:
        import hashlib

        return hashlib.sha256("\n".join(self._lines).encode("utf-8")).hexdigest()

    @classmethod
    def load(cls, path=None):
        path = Path(path) if path else DEFAULT_FILTER_PATH
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError):
            lines = []
        return cls(lines)

    @staticmethod
    def normalize(rel_path) -> str:
        return str(rel_path).replace("\\", "/").strip("/").lower()

    def is_excluded(self, rel_path, is_dir: bool) -> bool:
        rel = self.normalize(rel_path)
        if not rel:
            return False
        name = rel.rsplit("/", 1)[-1]
        for regex, dir_only, basename_only in self._rules:
            if dir_only and not is_dir:
                continue
            if regex.fullmatch(name if basename_only else rel):
                return True
        return False

    def is_path_excluded(self, rel_path) -> bool:
        parts = self.normalize(rel_path).split("/")
        for depth in range(1, len(parts)):
            if self.is_excluded("/".join(parts[:depth]), True):
                return True
        return self.is_excluded("/".join(parts), False)
