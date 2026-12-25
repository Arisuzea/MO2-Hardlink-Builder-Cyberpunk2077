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

COLUMNS = ("File", "Mod", "Status", "Size", "Action")
DEPLOY_COLUMNS = ("File", "Mod", "Action", "Size")
ACTION_COLUMN = 4
STATE_CHIPS = ("To fix", "New", "Conflicts", "Kept", "Blocked")
DEFAULT_BULK_SCOPE = "selected"
EDITABLE_COLUMNS = (ACTION_COLUMN,)
HEADER_TOOLTIPS = {
    "File": "Game-root path of the file.",
    "Mod": "Mod or owner that supplies the file.",
    "Status": "What the scan found for the file.",
    "Size": "Size of the file.",
}
ACTION_HEADER_TOOLTIPS = {
    "deploy": "What Deploy plans to do with the file.",
    "restore": "What Restore will do with the file.",
    "cleanup": "What Clean-up will do with the file.",
    "redeploy": "What Redeploy will do with the file.",
    "reconcile": "What Redeploy will do with the file.",
}
CHIP_TOOLTIPS = {
    "All": "Show every row.",
    "To fix": "Show rows that need a decision or repair.",
    "New": "Show new files found in the game folder.",
    "Conflicts": "Show rows with conflicting files.",
    "Kept": "Show files marked kept in Clean-up.",
    "Blocked": "Show rows that cannot be changed.",
}
CANCEL_TOOLTIP = "Close this window without changing any files."
CLEANUP_TOOLTIP = "Open Clean-up to review and remove unclean files."
APPLY_TOOLTIPS = {
    "deploy": "Deploy the planned files into the game root.",
    "restore": "Apply the selected actions and restore the game root to Clean.",
    "cleanup": "Apply the selected Clean-up actions after confirmation.",
    "redeploy": "Apply the selected actions and redeploy the changed files.",
    "reconcile": "Apply the selected actions and redeploy the changed files.",
    "dry_run": "Continue with the previewed deployment plan.",
}
DEPLOY_ACTION_TOOLTIPS = {
    "hardlink": "Deploy will hardlink this file into the game root.",
    "copy": "Deploy will copy this file into the game root.",
    "back up": "Deploy will back up the vanilla file before changing it.",
    "generate": "Deploy will generate this file in overwrite/ and copy it to the game root.",
}


def review_settings_key(kind, mode, profile_key):
    return f"{kind}/{str(profile_key or 'default')}/{str(mode or 'redeploy')}"


def chip_label(text) -> str:
    return str(text).replace("&", "&&")


def chip_tooltip(name) -> str:
    return CHIP_TOOLTIPS.get(str(name), "")


def _sentence(text) -> str:
    text = str(text or "").strip()
    return text if text.endswith(".") else text + "."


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
    if status in ("runtime_modified", "refchange", "both_changed", "srcdeleted",
                  "overwrite_conflict", "unclean"):
        chips.add("To fix")
    if status == "new_unmanaged":
        chips.add("New")
    if status in ("overwrite_conflict", "pending_mod_collision", "both_changed"):
        chips.add("Conflicts")
    if status == "kept":
        chips.add("Kept")
    if status in ("blocked", "protected") or is_blocked(row):
        chips.add("Blocked")
    return chips


def _plain_status(row):
    if row.get("blocked") or is_blocked(row):
        return STATUS_LABELS["blocked"]
    status = str(row.get("status") or "")
    return STATUS_LABELS.get(status, status or "Unknown")


class ReviewTableData:
    COLUMNS = COLUMNS
    ACTION_COLUMN = ACTION_COLUMN
    STATE_CHIPS = STATE_CHIPS

    def __init__(self, rows, rules=None, mode="redeploy", base_counts=None):
        from . import ui_format
        from .external_rules import apply_rules

        self.mode = mode
        self.columns = DEPLOY_COLUMNS if self.mode == "deploy" else COLUMNS
        self.action_column = 2 if self.mode == "deploy" else ACTION_COLUMN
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
            if self.mode == "cleanup" and str(row.get("status") or "") == "verify":
                row["informational"] = True
            row.pop("tooltip", None)
            normalized.append(row)
        self.rows = normalized
        self.state = ReviewState(self.rows, mode=self.mode)

    def row_count(self):
        return len(self.rows)

    def column_count(self):
        return len(self.columns)

    def header(self, column):
        if 0 <= column < len(self.columns):
            return self.columns[column]
        return ""

    def header_tooltip(self, column):
        name = self.header(column)
        if name == "Action":
            return ACTION_HEADER_TOOLTIPS.get(
                self.mode, "What will happen to the file when you apply."
            )
        return HEADER_TOOLTIPS.get(name, "")

    def apply_tooltip(self):
        return APPLY_TOOLTIPS.get(self.mode, "Apply the selected actions to the game root.")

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
        if self.mode == "cleanup":
            return {"keep": "Keep", "move": "Move to Overwrite", "delete": "Delete"}.get(
                action, ACTION_LABELS.get(action, str(action))
            )
        if (self.mode == "restore" and action == "delete"
                and row.get("domain") == LOGS_EPHEMERAL):
            return "Clean"
        if (self.mode == "restore" and action == "ignore"
                and row.get("status") in ("runtime_modified", "refchange", "both_changed", "srcdeleted")):
            return "Leave on disk"
        return ACTION_LABELS.get(action, str(action))

    def action_label(self, row):
        if self.mode == "deploy":
            return str(row.get("deploy_action") or row.get("deployAction") or "")
        action = self.action(row)
        if action is None:
            if is_blocked(row):
                return "Blocked"
            if row.get("informational") or row.get("readOnly"):
                return "Info"
            return "Unresolved"
        return self.option_label(row, action)

    def consequence(self, row):
        if self.mode == "deploy":
            return self.action_label(row) or "Planned"
        if self.mode == "cleanup":
            status = row.get("status")
            action = effective_action(row, self.action(row))
            if status == "kept":
                return {"keep": "Stays kept", "move": "Moves to overwrite (replaces existing without a backup)", "delete": "Deletes permanently"}.get(
                    action, "No action"
                )
            if status == "unclean":
                return {"move": "Moves to overwrite (replaces existing without a backup)", "keep": "Will be remembered as kept", "delete": "Deletes permanently"}.get(
                    action, "No action"
                )
            return "Report only"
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
            return {"move_overwrite": "Capture to overwrite",
                    "ignore": "Ignore", "delete": "Clean"}.get(action, "Review action")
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
            if action == "move_overwrite":
                return "Move the log or ephemeral file to overwrite/ once; Restore does not relink"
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

    @staticmethod
    def _size_label(row):
        from .ui_format import format_bytes

        for key in ("size", "staging_size", "game_size", "stagingSize", "gameSize"):
            value = row.get(key)
            if value is not None:
                return format_bytes(value)
        return ""

    def sort_value(self, row_index, column):
        if column == 3:
            row = self.row_for_index(row_index)
            return self._size_value(row) if row is not None else -1
        return self.cell(row_index, column).casefold()

    @staticmethod
    def _size_value(row):
        for key in ("size", "staging_size", "game_size", "stagingSize", "gameSize"):
            value = row.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return -1
        return -1

    def cell(self, row_index, column):
        row = self.row_for_index(row_index)
        if row is None:
            return ""
        if self.mode == "deploy":
            if column == 0:
                return str(row.get("path") or row.get("key") or "")
            if column == 1:
                return str(row.get("mod") or row.get("owner") or "")
            if column == 2:
                return self.action_label(row)
            if column == 3:
                return self._size_label(row)
            return ""
        if column == 0:
            return str(row.get("path") or row.get("key") or "")
        if column == 1:
            return str(row.get("mod") or row.get("owner") or "Unmanaged")
        if column == 2:
            return _plain_status(row)
        if column == 3:
            return self._size_label(row)
        if column == 4:
            return self.action_label(row) if choices_for(row, self.mode) else (
                "Info" if row.get("informational") or row.get("readOnly") else self.action_label(row)
            )
        return ""

    def _status_tooltip(self, row):
        status = _plain_status(row)
        if not choices_for(row, self.mode):
            if row.get("blockedReason"):
                return _sentence(f"This file is {status.lower()}: {row.get('blockedReason')}")
            return _sentence(f"This file is {status.lower()} and needs no action")
        return _sentence(f"This file is {status.lower()}; {self.consequence(row).lower()}")

    def _action_tooltip(self, row):
        if self.mode == "deploy":
            action = self.action_label(row)
            if not action:
                return "Deploy will not change this file."
            return DEPLOY_ACTION_TOOLTIPS.get(
                action.lower(), _sentence(f"Deploy will {action.lower()} this file")
            )
        if self.mode == "cleanup":
            return _sentence(self.consequence(row))
        return _sentence(self._consequence_text(row))

    def tooltip(self, row_index, column=None):
        row = self.row_for_index(row_index)
        if row is None:
            return ""
        if column is not None:
            if column == self.action_column:
                return self._action_tooltip(row)
            if self.mode != "deploy" and column == 2:
                return self._status_tooltip(row)
            return ""
        if self.mode == "deploy":
            return self._action_tooltip(row)
        return self._status_tooltip(row)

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

    def row_matches(self, row_index, states=None, search=""):
        row = self.row_for_index(row_index)
        if row is None:
            return False
        if states:
            wanted = set(states)
            if not (wanted & _chips_for(row)):
                return False
        needle = str(search or "").strip().casefold()
        if needle:
            haystack = " ".join((
                str(row.get("path") or ""), str(row.get("key") or ""),
                str(row.get("mod") or row.get("owner") or ""),
                str(row.get("status") or ""), _plain_status(row),
                self.action_label(row), self.consequence(row),
            )).casefold()
            if needle not in haystack:
                return False
        return True

    def filtered_indices(self, states=None, search="", sort_column=None, descending=False):
        indices = [
            index for index in range(len(self.rows))
            if self.row_matches(index, states, search)
        ]
        if sort_column is not None:
            indices.sort(key=lambda idx: (self.sort_value(idx, sort_column), idx),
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

    def delete_confirmation_text(self):
        if self.mode not in ("reconcile", "redeploy"):
            return None
        total = deleted = 0
        restored = []
        for row in self.rows:
            if effective_action(row, self.state.resolutions.get(str(row.get("key")))) != "delete":
                continue
            total += 1
            if row.get("baseline") and row.get("backup") == "ok":
                restored.append(str(row.get("path") or row.get("key") or ""))
            else:
                deleted += 1
        if not total:
            return None
        text = f"Confirm Redeploy: {total} file(s) set to Delete. {deleted} will be deleted permanently."
        if restored:
            text += (f" {len(restored)} baseline file(s) will be restored from a vanilla backup instead: "
                     + ", ".join(restored) + ".")
        return text

    def summary_counts(self, indices=None):
        source = [self.row_for_index(idx) for idx in (range(len(self.rows)) if indices is None else indices)]
        rows = [row for row in source if row is not None]
        counts = {
            "overwrite": 0, "reuse": 0, "keep_deleted": 0, "keep": 0, "move": 0,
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
                counts["keep"] += 1
                if self.mode != "cleanup":
                    counts["keep_deleted"] += 1
            elif action == "move":
                counts["move"] += 1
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
        if self.mode == "deploy":
            files = int(self.base_counts.get("files", 0))
            links = int(self.base_counts.get("hardlinks", 0))
            copies = int(self.base_counts.get("copies", 0))
            backups = int(self.base_counts.get("backups", 0))
            generated = int(self.base_counts.get("generated", 0))
            blocked = int(self.base_counts.get("blocked", 0))
            backup_word = "backup" if backups == 1 else "backups"
            return (
                f"Plan: {files} files, {links} hardlinks, {copies} copies, "
                f"{backups} {backup_word}, {generated} generated, {blocked} blocked."
            )
        counts = self.summary_counts(indices)
        if self.mode == "cleanup":
            return (
                f"Plan: {counts['move']} move to overwrite, {counts['keep']} keep, "
                f"{counts['delete']} delete, {counts['blocked']} blocked."
            )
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
        if self.mode == "cleanup" and not any(
            row.get("status") in ("unclean", "kept") for row in self.rows
        ):
            return False
        counts = self.summary_counts()
        if self.mode == "restore" and int(self.base_counts.get("protected", 0)):
            return False
        return counts["protected_basegame_deletions"] == 0
