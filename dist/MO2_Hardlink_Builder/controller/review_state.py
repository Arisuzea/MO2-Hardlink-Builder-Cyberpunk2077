"""Pure staging state for the External Changes review (no disk writes)."""

from .domains import LOGS_EPHEMERAL

STATUS_LABELS = {
    "runtime_modified": "Runtime modified",
    "refchange": "Broken hardlink",
    "both_changed": "Both changed",
    "deleted_runtime": "Deleted at runtime",
    "srcdeleted": "Staging source missing",
    "new_unmanaged": "New unmanaged",
    "pending_mod_collision": "Pending mod collision",
    "ephemeral": "Logs & ephemeral",
    "blocked": "Blocked",
    "protected": "Protected",
}

ACTION_LABELS = {
    "overwrite": "Overwrite",
    "reuse": "Reuse Staged File",
    "keep": "Keep Deleted",
    "move_overwrite": "Move to Overwrite",
    "ignore": "Ignore",
    "delete": "Delete",
}

MAPPED_LABEL = "Keep Deleted -> Overwrite (modified)"

_BLOCKED_STATUSES = ("pending_mod_collision", "blocked", "protected")


def is_blocked(row) -> bool:
    status = row.get("status")
    if status in _BLOCKED_STATUSES:
        return True
    return bool(row.get("blocked") or row.get("protectedBlocked"))


def choices_for(row) -> tuple:
    if is_blocked(row):
        return ()
    status = row.get("status")
    if status == "deleted_runtime":
        return ("reuse", "keep")
    if status == "srcdeleted":
        if row.get("deleteBlocked") or (row.get("baseline") and row.get("backup") != "ok"):
            return ("move_overwrite",)
        return ("move_overwrite", "delete")
    if status in ("new_unmanaged", "ephemeral"):
        if row.get("baseline") or row.get("protected") or row.get("readOnly"):
            return ("ignore",)
        return ("move_overwrite", "ignore", "delete")
    return ("overwrite", "reuse")


def default_action(row):
    if is_blocked(row):
        return None
    status = row.get("status")
    if status == "deleted_runtime":
        return "reuse"
    if status == "srcdeleted":
        return "move_overwrite"
    if status in ("new_unmanaged", "ephemeral"):
        if (row.get("domain") == LOGS_EPHEMERAL or status == "ephemeral"
                or row.get("ephemeral") or row.get("baseline")
                or row.get("protected") or row.get("readOnly")):
            return "ignore"
        return "move_overwrite"
    return "overwrite"


def initial_default(row):
    rule_action = row.get("ruleDefaultAction") if row.get("matchedRule") else None
    if rule_action and rule_action in choices_for(row):
        return rule_action
    return default_action(row)


def effective_action(row, clicked):
    if clicked is None:
        return None
    if row.get("status") == "deleted_runtime":
        return clicked
    if clicked == "keep":
        return "overwrite"
    return clicked


def is_mapped(row, clicked) -> bool:
    return clicked == "keep" and row.get("status") != "deleted_runtime"


class ReviewState:
    def __init__(self, rows, rules=None):
        from .external_rules import apply_rules

        if rules is None:
            self.rows = [dict(row) for row in (rows or [])]
        else:
            self.rows = apply_rules(rows, rules)
        self._by_key = {str(row.get("key")): row for row in self.rows}
        self.resolutions = {}
        for row in self.rows:
            key = str(row.get("key"))
            default = initial_default(row)
            if default and default in choices_for(row):
                self.resolutions[key] = default

    def row(self, key):
        return self._by_key.get(str(key))

    def click(self, key, action) -> bool:
        row = self.row(key)
        if row is None:
            return False
        if action not in choices_for(row):
            return False
        self.resolutions[str(key)] = action
        return True

    def click_group(self, keys, action) -> int:
        changed = 0
        for key in keys:
            if self.click(key, action):
                changed += 1
        return changed

    def click_batch(self, action) -> int:
        return self.click_group([str(r.get("key")) for r in self.rows], action)

    def resolve_all_defaults(self) -> int:
        changed = 0
        for row in self.rows:
            key = str(row.get("key"))
            default = initial_default(row)
            if default and default in choices_for(row) and key not in self.resolutions:
                self.resolutions[key] = default
                changed += 1
        return changed

    def blocked_keys(self) -> list:
        return [str(row.get("key")) for row in self.rows if is_blocked(row)]

    def unresolved_keys(self) -> list:
        unresolved = []
        for row in self.rows:
            key = str(row.get("key"))
            choices = choices_for(row)
            if not choices:
                continue
            if key not in self.resolutions or self.resolutions[key] not in choices:
                unresolved.append(key)
        return unresolved

    def is_resolved(self, key) -> bool:
        return str(key) in self.resolutions

    def effective(self, key):
        row = self.row(key)
        if row is None:
            return None
        return effective_action(row, self.resolutions.get(str(key)))

    def mapped_count(self) -> int:
        return sum(
            1 for row in self.rows
            if row.get("legacyKeepMapped")
            or is_mapped(row, self.resolutions.get(str(row.get("key"))))
        )

    def resolved_count(self) -> int:
        return len(self.rows) - len(self.unresolved_keys()) - len(self.blocked_keys())

    @property
    def can_apply(self) -> bool:
        return not self.unresolved_keys() and not self.blocked_keys()

    def apply_resolutions(self) -> dict:
        return {
            str(row.get("key")): self.resolutions[str(row.get("key"))]
            for row in self.rows
            if str(row.get("key")) in self.resolutions
        }

    def summary_text(self) -> str:
        parts = [
            f"Resolved: {self.resolved_count()} / {len(self.rows)}",
            f"Unresolved: {len(self.unresolved_keys())}",
        ]
        blocked = len(self.blocked_keys())
        if blocked:
            parts.append(f"Blocked: {blocked}")
        if self.mapped_count():
            parts.append(f"{MAPPED_LABEL}: {self.mapped_count()}")
        return "  |  ".join(parts)
