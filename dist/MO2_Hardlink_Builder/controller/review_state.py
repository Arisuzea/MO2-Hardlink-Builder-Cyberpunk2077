"""Pure staging state for the External Changes review (no disk writes)."""

STATUS_LABELS = {
    "runtime_modified": "Runtime modified",
    "both_changed": "Both changed",
    "deleted_runtime": "Deleted at runtime",
}

ACTION_LABELS = {
    "overwrite": "Overwrite",
    "reuse": "Reuse Staged File",
    "keep": "Keep Deleted",
}

MAPPED_LABEL = "Keep Deleted -> Overwrite (modified)"


def choices_for(row) -> tuple:
    if row.get("status") == "deleted_runtime":
        return ("reuse", "keep")
    return ("overwrite", "reuse", "keep")


def effective_action(row, clicked):
    if clicked is None:
        return None
    if row.get("status") != "deleted_runtime" and clicked == "keep":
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
            default = row.get("ruleDefaultAction")
            if default:
                self.resolutions[str(row.get("key"))] = default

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
        return 0

    def unresolved_keys(self) -> list:
        return [str(row.get("key")) for row in self.rows
                if str(row.get("key")) not in self.resolutions]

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
            if is_mapped(row, self.resolutions.get(str(row.get("key"))))
        )

    def resolved_count(self) -> int:
        return len(self.rows) - len(self.unresolved_keys())

    @property
    def can_apply(self) -> bool:
        return not self.unresolved_keys()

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
        if self.mapped_count():
            parts.append(f"{MAPPED_LABEL}: {self.mapped_count()}")
        return "  |  ".join(parts)
