"""Pure, Qt-free review table model, filtering, bulk actions, and footer math."""

from .domains import DOMAINS, LOGS_EPHEMERAL, classify_row
from .review_state import (
    ACTION_LABELS,
    MAPPED_LABEL,
    STATUS_LABELS,
    ReviewState,
    choices_for,
    effective_action,
    initial_default,
    is_blocked,
)

COLUMNS = ("File", "Domain", "State", "Owner", "Proof", "Action", "Consequence")
ACTION_COLUMN = 5
STATE_CHIPS = ("Drift", "New unmanaged", "Blocked", "Modified copy", "Deleted")
DEFAULT_BULK_SCOPE = "selected"
EDITABLE_COLUMNS = (ACTION_COLUMN,)


def chip_label(text) -> str:
    return str(text).replace("&", "&&")


def is_editable_column(column) -> bool:
    return column in EDITABLE_COLUMNS


def overview_fields(row) -> dict:
    baseline = bool(row.get("baseline"))
    status = str(row.get("status") or "")
    backup = str(row.get("backup") or "missing")
    if not baseline:
        backup = "n/a (not baseline)"
    deploy_nlink = row.get("deploy_nlink")
    if deploy_nlink is None:
        deploy_nlink = row.get("nlinkAfterDeploy")
    live_nlink = row.get("live_nlink")
    if status == "deleted_runtime":
        live_text = "0 (missing)"
    else:
        live_text = str(live_nlink if live_nlink is not None else row.get("st_nlink", "unknown"))
    return {
        "Baseline": "yes" if baseline else "no",
        "Backup": backup,
        "Deploy nlink": str(deploy_nlink if deploy_nlink is not None else "unknown"),
        "Live nlink": live_text,
    }


def _backup_value(value):
    if value in (True, "ok", "present", "verified"):
        return "ok"
    if value in ("corrupt", "sha-mismatch"):
        return "corrupt"
    return "missing"


def _chips_for(row):
    status = row.get("status")
    chips = set()
    if status in ("runtime_modified", "refchange", "both_changed", "srcdeleted", "overwrite_conflict"):
        chips.add("Drift")
    if status == "new_unmanaged":
        chips.add("New unmanaged")
    if status in ("pending_mod_collision", "blocked", "protected") or is_blocked(row):
        chips.add("Blocked")
    if row.get("method") == "copy" and status in ("runtime_modified", "both_changed"):
        chips.add("Modified copy")
    if status in ("deleted_runtime", "srcdeleted"):
        chips.add("Deleted")
    return chips


class ReviewTableData:
    COLUMNS = COLUMNS
    ACTION_COLUMN = ACTION_COLUMN
    STATE_CHIPS = STATE_CHIPS

    def __init__(self, rows, rules=None, mode="redeploy", base_counts=None):
        from . import ui_format
        from .external_rules import apply_rules

        self.mode = mode
        self.base_counts = dict(base_counts or {})
        if rules:
            raw = apply_rules(list(rows or []), list(rules))
        else:
            raw = []
            for item in rows or []:
                row = dict(item)
                matched = item.get("matchedRule") or item.get("matched_rule")
                row["matchedRule"] = matched
                row["ruleDefaultAction"] = item.get("ruleDefaultAction") if matched else None
                row.setdefault("legacyKeepMapped", bool(item.get("legacyKeepMapped")))
                raw.append(row)
        normalized = []
        for item in raw:
            row = dict(item)
            info = classify_row(row)
            method = str(row.get("method") or "").lower()
            if not method:
                mutable = row.get("mutableRule") or row.get("mutableClass")
                method = "copy" if mutable else "hardlink"
            backup = _backup_value(row.get("backup"))
            row.update({
                "domain": row.get("domain") or info["domain"],
                "frameworkTag": row.get("frameworkTag") or info["frameworkTag"],
                "baseline": bool(row.get("baseline")) or bool(info["baseline"]),
                "method": method,
                "backup": backup,
                "owner": row.get("owner") or row.get("mod") or "Unmanaged",
            })
            if not row.get("proof"):
                row["proof"] = ui_format.proof_token(row)
            if not row.get("tooltip"):
                row["tooltip"] = ui_format.row_tooltip(row, mode=self.mode)
            normalized.append(row)
        self.rows = normalized
        self.state = ReviewState(self.rows, mode=self.mode)

    def row_count(self):
        return len(self.rows)

    def column_count(self):
        return len(self.COLUMNS)

    def header(self, column):
        if 0 <= column < len(self.COLUMNS):
            return self.COLUMNS[column]
        return ""

    def row_by_key(self, key):
        key = str(key)
        for row in self.rows:
            if str(row.get("key")) == key:
                return row
        return None

    def row_for_index(self, index):
        if 0 <= index < len(self.rows):
            return self.rows[index]
        return None

    def action(self, row):
        key = str(row.get("key"))
        if not choices_for(row, self.mode):
            return None
        return self.state.resolutions.get(key)

    def option_label(self, row, action):
        if (self.mode == "restore" and action == "delete"
                and row.get("domain") == LOGS_EPHEMERAL):
            return "Clean..."
        if (self.mode == "restore" and action == "ignore"
                and row.get("status") in ("runtime_modified", "refchange", "both_changed", "srcdeleted")):
            return "Leave on disk"
        return ACTION_LABELS.get(action, str(action))

    def action_label(self, row):
        action = self.action(row)
        if action is None:
            if is_blocked(row):
                return "Blocked"
            if row.get("informational") or row.get("readOnly"):
                return "Info"
            return "Unresolved"
        return self.option_label(row, action)

    def consequence(self, row):
        label = self._short_consequence(row)
        if row.get("legacyKeepMapped"):
            return f"{label} (legacy rule)"
        return label

    def consequence_detail(self, row):
        note = f"Legacy rule: {MAPPED_LABEL}; " if row.get("legacyKeepMapped") else ""
        return note + self._consequence_text(row)

    def _short_consequence_restore(self, row, status, action):
        if row.get("informational") or status == "deleted_runtime":
            return "Drop manifest entry"
        if status == "overwrite_conflict":
            return "Keep both"
        if status == "new_unmanaged":
            return {
                "move_overwrite": "Capture to overwrite",
                "ignore": "Ignore",
                "delete": "Delete",
            }.get(action, "Review action")
        if (status == "ephemeral" or row.get("domain") == LOGS_EPHEMERAL
                or row.get("ephemeral")):
            return {"ignore": "Ignore", "delete": "Clean..."}.get(action, "Review action")
        if status in ("runtime_modified", "refchange", "both_changed", "srcdeleted"):
            return {
                "ignore": "Leave on disk",
                "move_overwrite": "Capture to overwrite",
            }.get(action, "Review action")
        return "Review action"

    def _restore_consequence_text(self, row, status, action):
        if row.get("informational") or status == "deleted_runtime":
            return "Restore drops this manifest entry; no relink or restore from staging is needed"
        if status == "overwrite_conflict":
            return ("Keep both: incoming game file is saved under reports; "
                    "existing overwrite/ file is kept unchanged")
        if status == "new_unmanaged":
            if action == "move_overwrite":
                return "Move to overwrite/ once when Restore cleans the game root; relink_after_capture stays off"
            if action == "ignore":
                return "Leave the file on disk; Restore drops no manifest entry for it"
            if action == "delete":
                return "Delete after confirmation; basegame files are refused"
        if status == "ephemeral" or row.get("domain") == LOGS_EPHEMERAL or row.get("ephemeral"):
            if action == "delete":
                return "Clean logs after confirmation; basegame files are refused"
            return "Leave the log or ephemeral file in place in the game root"
        if status in ("runtime_modified", "refchange", "both_changed", "srcdeleted"):
            if action == "move_overwrite":
                return "Move the changed game file to overwrite/ once; Restore does not relink"
            return "Leave the file on disk; Restore drops the manifest entry without touching the file"
        return "Restore will apply the selected action"

    def _short_consequence(self, row):
        status = row.get("status")
        action = effective_action(row, self.action(row))
        if is_blocked(row):
            return "Blocked"
        if self.mode == "restore":
            return self._short_consequence_restore(row, status, action)
        if status == "new_unmanaged":
            return {
                "move_overwrite": "Capture to overwrite",
                "ignore": "Ignore",
                "delete": "Delete",
            }.get(action, "Review action")
        if status == "pending_mod_collision":
            return "Blocked: mod-owned"
        if status == "deleted_runtime":
            return {
                "reuse": "Restore from staging",
                "keep": "Keep deleted",
            }.get(action, "Review action")
        if status in ("refchange", "both_changed"):
            return {
                "overwrite": "Overwrite staging",
                "reuse": "Restore from staging",
            }.get(action, "Review action")
        if status == "srcdeleted":
            return {
                "move_overwrite": "Move staged to reports",
                "delete": "Delete game copy",
            }.get(action, "Review action")
        if action == "overwrite":
            return "Overwrite staging"
        if action == "reuse":
            return "Restore from staging"
        if row.get("baseline") and row.get("backup") == "missing":
            return "Blocked: no backup"
        return "Apply action"

    def _consequence_text(self, row):
        status = row.get("status")
        action = effective_action(row, self.action(row))
        if is_blocked(row):
            reason = row.get("blockedReason")
            if self.mode == "restore" and reason:
                return f"Restore will not move or delete this file: {reason}"
            return "Deploy/Restore will not move or delete this file"
        if self.mode == "restore":
            return self._restore_consequence_text(row, status, action)
        if status == "new_unmanaged":
            if action == "move_overwrite":
                return "Capture to overwrite and link when appropriate"
            if action == "ignore":
                return "Leave unmanaged and hide from this review"
            if action == "delete":
                return "Delete after confirmation; basegame files are refused"
        if status == "pending_mod_collision":
            return "Enabled mod owns this path; Redeploy before capture"
        if status == "deleted_runtime":
            if action == "reuse":
                return "Redeploy will restore the staged file"
            if action == "keep":
                return "Keep the runtime deletion; staged copy moves to reports"
        if status in ("refchange", "both_changed"):
            if action == "overwrite":
                return "Redeploy overwrites staging, backs up staging, and relinks the game file"
            if action == "reuse":
                return "Redeploy backs up the replaced game file and relinks staging"
        if status == "srcdeleted":
            if action == "move_overwrite":
                return "Move deployed game copy to overwrite and release the entry"
            if action == "delete":
                return "Delete game copy; refused for unbacked baseline files"
        if action == "overwrite":
            return "Redeploy will overwrite staging and back up the replaced file"
        if action == "reuse":
            return "Redeploy will restore staging and back up the game copy"
        if row.get("baseline") and row.get("backup") == "missing":
            return "Restore will refuse: baseline file has no verified backup"
        return "Redeploy will apply the selected action"

    def cell(self, row_index, column):
        row = self.row_for_index(row_index)
        if row is None:
            return ""
        if column == 0:
            return str(row.get("path") or row.get("key") or "")
        if column == 1:
            return str(row.get("domain") or "")
        if column == 2:
            return STATUS_LABELS.get(str(row.get("status")), str(row.get("status") or ""))
        if column == 3:
            return str(row.get("owner") or row.get("mod") or "Unmanaged")
        if column == 4:
            return str(row.get("proof") or "")
        if column == 5:
            return self.action_label(row)
        if column == 6:
            return self.consequence(row)
        return ""

    def tooltip(self, row_index):
        row = self.row_for_index(row_index)
        if row is None:
            return ""
        return str(row.get("tooltip") or "")

    def action_choices(self, row_index):
        row = self.row_for_index(row_index)
        return choices_for(row, self.mode) if row is not None else ()

    def set_action(self, row_index, action):
        row = self.row_for_index(row_index)
        if row is None:
            return False
        return self.state.click(str(row.get("key")), action)

    def set_action_by_key(self, key, action):
        return self.state.click(str(key), action)

    def row_matches(self, row_index, domains=None, states=None, search="", show_logs=False):
        row = self.row_for_index(row_index)
        if row is None:
            return False
        active_domains = set(domains) if domains is not None else set(DOMAINS)
        if not show_logs:
            active_domains.discard(LOGS_EPHEMERAL)
        if row.get("domain") not in active_domains:
            return False
        if states:
            wanted = set(states)
            if not (wanted & _chips_for(row)):
                return False
        needle = str(search or "").strip().casefold()
        if needle:
            haystack = " ".join((
                str(row.get("path") or ""), str(row.get("key") or ""),
                str(row.get("domain") or ""), str(row.get("owner") or ""),
                str(row.get("status") or ""), str(row.get("proof") or ""),
            )).casefold()
            if needle not in haystack:
                return False
        return True

    def filtered_indices(self, domains=None, states=None, search="", show_logs=False,
                         sort_column=None, descending=False):
        indices = [
            index for index in range(len(self.rows))
            if self.row_matches(index, domains, states, search, show_logs)
        ]
        if sort_column is not None:
            indices.sort(key=lambda idx: (self.cell(idx, sort_column).casefold(), idx),
                         reverse=bool(descending))
        return indices

    def scope_indices(self, scope, selected=None, visible=None):
        if scope == "selected":
            return [idx for idx in (selected or []) if 0 <= idx < len(self.rows)]
        if scope == "visible":
            return list(visible or [])
        return list(range(len(self.rows)))

    def apply_bulk(self, indices, action):
        changed = 0
        for idx in indices or []:
            if self.set_action(idx, action):
                changed += 1
        return changed

    def domain_counts(self, indices=None):
        counts = {domain: 0 for domain in DOMAINS}
        source = range(len(self.rows)) if indices is None else indices
        for idx in source:
            row = self.row_for_index(idx)
            if row is None:
                continue
            domain = row.get("domain")
            if domain in counts:
                counts[domain] += 1
        return counts

    def summary_counts(self, indices=None):
        source = [self.row_for_index(idx) for idx in (range(len(self.rows)) if indices is None else indices)]
        rows = [row for row in source if row is not None]
        counts = {
            "overwrite": 0, "reuse": 0, "keep_deleted": 0,
            "move_overwrite": 0, "ignore": 0, "delete": 0, "keep_both": 0,
            "blocked": len(self.state.blocked_keys()),
            "unresolved": len(self.state.unresolved_keys()),
            "links": 0, "copies": 0, "backups": 0,
            "protected_basegame_deletions": 0,
        }
        for row in rows:
            action = effective_action(row, self.state.resolutions.get(str(row.get("key"))))
            if action == "overwrite":
                counts["overwrite"] += 1
            elif action == "reuse":
                counts["reuse"] += 1
            elif action == "keep":
                counts["keep_deleted"] += 1
            elif action == "move_overwrite":
                counts["move_overwrite"] += 1
            elif action == "ignore":
                counts["ignore"] += 1
            elif action == "delete":
                counts["delete"] += 1
            elif action == "keep_both":
                counts["keep_both"] += 1
            if row.get("method") == "copy":
                counts["copies"] += 1
            else:
                counts["links"] += 1
            if row.get("baseline") and row.get("backup") != "ok":
                counts["backups"] += 1
            if row.get("baseline") and action == "delete":
                counts["protected_basegame_deletions"] += 1
        return counts

    def footer_text(self, indices=None):
        counts = self.summary_counts(indices)
        if self.mode == "restore":
            remove = counts["delete"] + int(self.base_counts.get("remove", 0))
            restore_backups = int(self.base_counts.get("restore", 0))
            protected = (counts["protected_basegame_deletions"]
                         + int(self.base_counts.get("protected", 0)))
            return (
                f"Plan: {remove} remove, {restore_backups} restore backups, "
                f"{counts['move_overwrite']} move to overwrite, {counts['keep_both']} conflicts, "
                f"{counts['ignore']} ignored, {counts['blocked']} blocked. "
                f"Protected basegame deletions: {protected}."
            )
        return (
            f"Plan: {counts['overwrite']} overwrite, {counts['reuse']} reuse, "
            f"{counts['keep_deleted']} keep deleted, {counts['move_overwrite']} new to overwrite, "
            f"{counts['ignore']} ignored, {counts['blocked']} blocked. "
            f"Links {counts['links']}, copies {counts['copies']}, backups {counts['backups']}. "
            f"Protected basegame deletions: {counts['protected_basegame_deletions']}."
        )

    @property
    def apply_enabled(self):
        if not self.state.can_apply:
            return False
        counts = self.summary_counts()
        if self.mode == "restore" and int(self.base_counts.get("protected", 0)):
            return False
        return counts["protected_basegame_deletions"] == 0
