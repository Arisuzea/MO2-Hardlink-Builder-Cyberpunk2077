"""Optional opt-in sticky rules for External Changes rows (empty by default)."""

import fnmatch
import json
from pathlib import Path

RULES_FILE = "external_rules.json"
STATUSES = ("runtime_modified", "refchange", "both_changed", "deleted_runtime", "srcdeleted")
ACTIONS = ("overwrite", "reuse", "keep", "move_overwrite", "delete")


def _normalize_rule(rule):
    if not isinstance(rule, dict):
        return None
    status = str(rule.get("status", "")).strip()
    action = str(rule.get("action", "")).strip().lower()
    pattern = str(rule.get("pattern", "")).strip()
    if status not in STATUSES or action not in ACTIONS or not pattern:
        return None
    if status == "deleted_runtime" and action in ("overwrite", "move_overwrite", "delete"):
        return None
    if status == "srcdeleted" and action in ("overwrite", "reuse", "keep"):
        return None
    legacy_mapped = False
    if status in ("runtime_modified", "refchange", "both_changed") and action == "keep":
        action = "overwrite"
        legacy_mapped = True
    normalized = {
        "status": status,
        "action": action,
        "pattern": pattern,
        "label": str(rule.get("label") or "").strip(),
    }
    if legacy_mapped:
        normalized["legacyKeepMapped"] = True
    return normalized


def load_rules(path) -> list:
    path = Path(path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = data.get("rules") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return []
    rules = []
    for item in raw:
        rule = _normalize_rule(item)
        if rule:
            rules.append(rule)
    return rules


def save_rules(path, rules) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = [rule for rule in (_normalize_rule(r) for r in rules) if rule]
    text = json.dumps({"schemaVersion": 1, "rules": clean}, indent=2) + "\n"
    path.write_text(text, encoding="utf-8")


def parse_rule_lines(text: str) -> list:
    """One rule per line: status|action|pattern|label."""
    rules = []
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) < 3:
            continue
        rule = _normalize_rule({
            "status": parts[0], "action": parts[1], "pattern": parts[2],
            "label": parts[3] if len(parts) > 3 else "",
        })
        if rule:
            rules.append(rule)
    return rules


def format_rule_lines(rules) -> str:
    lines = []
    for rule in rules or []:
        item = _normalize_rule(rule)
        if not item:
            continue
        lines.append("|".join((item["status"], item["action"], item["pattern"], item["label"])))
    return "\n".join(lines)


def rule_label(rule: dict) -> str:
    if rule.get("label"):
        return str(rule["label"])
    return f"{rule['status']}:{rule['action']}:{rule['pattern']}"


def rule_matches(rule: dict, row: dict) -> bool:
    if rule.get("status") != row.get("status"):
        return False
    pattern = str(rule.get("pattern", "")).casefold()
    rel = str(row.get("path", "")).replace("\\", "/").casefold()
    if not pattern:
        return False
    if "/" not in pattern:
        return fnmatch.fnmatchcase(rel.rsplit("/", 1)[-1], pattern)
    return fnmatch.fnmatchcase(rel, pattern)


def apply_rules(rows, rules) -> list:
    result = []
    for row in rows or []:
        item = dict(row)
        item["matchedRule"] = None
        item["ruleDefaultAction"] = None
        item["legacyKeepMapped"] = False
        for rule in rules or []:
            if rule_matches(rule, item):
                item["matchedRule"] = rule_label(rule)
                item["ruleDefaultAction"] = rule["action"]
                item["legacyKeepMapped"] = bool(rule.get("legacyKeepMapped"))
                break
        result.append(item)
    return result
