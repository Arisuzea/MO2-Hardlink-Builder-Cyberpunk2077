"""Pure review table model tests (no Qt widgets)."""

import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from controller.review_model import COLUMNS, ACTION_COLUMN, ReviewTableData  # noqa: E402


def synthetic_rows(total=600):
    rows = []
    for i in range(total):
        if i % 6 == 0:
            rows.append({"key": f"r6/logs/run{i}.log", "path": f"r6/logs/run{i}.log",
                         "status": "ephemeral", "method": "hardlink", "domain": "Logs & Ephemeral"})
        elif i % 6 == 1:
            rows.append({"key": f"r6/config/a{i}.ini", "path": f"r6/config/a{i}.ini",
                         "status": "runtime_modified", "method": "copy",
                         "mutableRule": "config_state"})
        elif i % 6 == 2:
            rows.append({"key": f"r6/config/new{i}.json", "path": f"r6/config/new{i}.json",
                         "status": "new_unmanaged", "method": "hardlink"})
        elif i % 6 == 3:
            rows.append({"key": f"r6/storages/b{i}.json", "path": f"r6/storages/b{i}.json",
                         "status": "both_changed", "method": "copy"})
        elif i % 6 == 4:
            rows.append({"key": f"archive/pc/content/c{i}.archive", "path": f"archive/pc/content/c{i}.archive",
                         "status": "runtime_modified", "method": "hardlink", "baseline": True,
                         "backup": "missing"})
        else:
            rows.append({"key": f"red4ext/plugins/X/d{i}.dll", "path": f"red4ext/plugins/X/d{i}.dll",
                         "status": "deleted_runtime", "method": "hardlink"})
    return rows


class ReviewTableModelTests(unittest.TestCase):
    def test_500_plus_rows_filter_sort_and_collapsed_logs(self):
        data = ReviewTableData(synthetic_rows(600))
        self.assertEqual(data.row_count(), 600)
        self.assertEqual(data.column_count(), len(COLUMNS))
        self.assertEqual(data.header(0), "File")
        visible = data.filtered_indices()
        self.assertEqual(len(visible), 500)
        self.assertFalse(any(data.row_for_index(i)["domain"] == "Logs & Ephemeral" for i in visible))
        shown_logs = data.filtered_indices(show_logs=True)
        self.assertEqual(len(shown_logs), 600)
        searched = data.filtered_indices(search="new2.json")
        self.assertTrue(searched)
        self.assertTrue(all("new2.json" in data.cell(i, 0) for i in searched))
        sorted_rows = data.filtered_indices(sort_column=0, descending=False)
        paths = [data.cell(i, 0) for i in sorted_rows]
        self.assertEqual(paths, sorted(paths))
        self.assertEqual(data.header(ACTION_COLUMN), "Action")

    def test_bulk_scope_and_defaults(self):
        data = ReviewTableData(synthetic_rows(30))
        visible = data.filtered_indices()
        changed = data.apply_bulk(visible[:5], "overwrite")
        self.assertEqual(changed, 3)
        self.assertEqual(data.apply_bulk(visible[:5], "ignore"), 1)
        self.assertEqual(data.apply_bulk([0], "delete"), 1)
        self.assertEqual(data.apply_bulk([4], "delete"), 0)
        self.assertEqual(data.scope_indices("selected", selected=[1, 2, 99]), [1, 2])
        self.assertEqual(data.scope_indices("visible", visible=visible), visible)
        self.assertEqual(len(data.scope_indices("all")), 30)
        # New unmanaged defaults to Move to Overwrite, logs to Ignore.
        fresh = ReviewTableData(synthetic_rows(30))
        new_index = next(i for i in range(30) if fresh.row_for_index(i)["status"] == "new_unmanaged")
        self.assertEqual(fresh.action_label(fresh.row_for_index(new_index)), "Move to Overwrite")
        log_index = next(i for i in range(30) if fresh.row_for_index(i)["status"] == "ephemeral")
        self.assertEqual(fresh.action_label(fresh.row_for_index(log_index)), "Ignore")

    def test_footer_math_and_blocked_disables_apply(self):
        data = ReviewTableData(synthetic_rows(12))
        counts = data.summary_counts()
        self.assertEqual(counts["protected_basegame_deletions"], 0)
        footer = data.footer_text()
        self.assertIn("Protected basegame deletions: 0.", footer)
        self.assertTrue(data.apply_enabled)
        blocked = ReviewTableData([
            {"key": "archive/pc/mod/a.archive", "path": "archive/pc/mod/a.archive",
             "status": "pending_mod_collision", "mod": "ModA", "blocked": True},
        ])
        self.assertFalse(blocked.apply_enabled)
        self.assertEqual(blocked.cell(0, 5), "Blocked")

    def test_consequence_and_tooltip_are_populated(self):
        data = ReviewTableData([
            {"key": "r6/config/a.ini", "path": "r6/config/a.ini", "status": "runtime_modified",
             "method": "copy", "mutableRule": "config_state"},
            {"key": "r6/config/new.ini", "path": "r6/config/new.ini", "status": "new_unmanaged"},
            {"key": "r6/config/legacy.ini", "path": "r6/config/legacy.ini",
             "status": "runtime_modified", "method": "copy", "legacyKeepMapped": True,
             "ruleDefaultAction": "overwrite"},
        ])
        self.assertIn("Overwrite staging", data.cell(0, 6))
        self.assertIn("Capture to overwrite", data.cell(1, 6))
        self.assertIn("(legacy rule)", data.cell(2, 6))
        detail = data.consequence_detail(data.row_for_index(2))
        self.assertIn("Legacy rule:", detail)
        self.assertIn("Keep Deleted -> Overwrite (modified)", detail)
        self.assertIn("What happened:", data.tooltip(0))
        self.assertIn("NEW · untracked", data.cell(1, 4))

    def test_deleted_runtime_rows_default_to_reuse_not_keep(self):
        row = {"key": "r6/x.ini", "path": "r6/x.ini", "status": "deleted_runtime",
               "matchedRule": None, "ruleDefaultAction": "keep"}
        data = ReviewTableData([row])
        self.assertEqual(data.action(data.rows[0]), "reuse")
        self.assertEqual(data.action_label(data.rows[0]), "Reuse Staged File")
        sticky = {"key": "r6/y.ini", "path": "r6/y.ini", "status": "deleted_runtime",
                  "matchedRule": "keep-deleted", "ruleDefaultAction": "keep"}
        sticky_data = ReviewTableData([sticky])
        self.assertEqual(sticky_data.action(sticky_data.rows[0]), "keep")
        self.assertEqual(sticky_data.action_label(sticky_data.rows[0]), "Keep Deleted")

    def test_flags_editable_action_column_only(self):
        from controller.review_model import ACTION_COLUMN, COLUMNS, is_editable_column

        editable = [column for column in range(len(COLUMNS)) if is_editable_column(column)]
        self.assertEqual(editable, [ACTION_COLUMN])
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("if index.isValid() and is_editable_column(index.column())", source)

    def test_bulk_scope_defaults_to_selected_rows(self):
        from controller.review_model import DEFAULT_BULK_SCOPE

        self.assertEqual(DEFAULT_BULK_SCOPE, "selected")
        data = ReviewTableData([{"key": "a", "path": "r6/a.ini", "status": "runtime_modified"}])
        self.assertEqual(data.scope_indices(DEFAULT_BULK_SCOPE, selected=[0], visible=[]), [0])
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("self.scope_combo.setCurrentIndex(max(0, self.scope_combo.findData(DEFAULT_BULK_SCOPE)))", source)

    def test_filter_chip_labels_escape_ampersands(self):
        from controller.domains import DOMAINS, LOGS_EPHEMERAL
        from controller.review_model import chip_label

        self.assertEqual(chip_label(LOGS_EPHEMERAL), "Logs && Ephemeral")
        for domain in DOMAINS:
            self.assertNotIn(" & ", chip_label(domain))
            if "&" in domain:
                self.assertIn("&&", chip_label(domain))
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("chip.setText(chip_label(domain))", source)
        self.assertIn("chip.setText(chip_label(state_name))", source)

    def test_overview_backup_and_nlink_fields(self):
        from controller.review_model import overview_fields
        from controller.ui_format import row_tooltip

        row = {"key": "r6/deleted.ini", "path": "r6/deleted.ini", "status": "deleted_runtime",
               "baseline": False, "backup": "missing", "st_nlink": 2, "nlinkAfterDeploy": 2,
               "deploy_nlink": 2, "live_nlink": 0}
        fields = overview_fields(row)
        self.assertEqual(fields["Backup"], "n/a (not baseline)")
        self.assertEqual(fields["Deploy nlink"], "2")
        self.assertEqual(fields["Live nlink"], "0 (missing)")
        tooltip = row_tooltip(row)
        self.assertIn("Baseline: no; Backup: n/a (not baseline)", tooltip)
        self.assertIn("Deploy nlink: 2", tooltip)
        self.assertIn("Live nlink: 0 (missing)", tooltip)

    def test_review_dialog_contract_source(self):
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn('setWindowTitle("External Changes Review")', source)
        self.assertIn("setEditTriggers(EDIT_TRIGGERS_SINGLE_CLICK)", source)
        self.assertIn("setTextElideMode(ELIDE_MIDDLE)", source)
        self.assertIn("drawComplexControl(CC_ComboBox", source)
        self.assertIn("PE_IndicatorArrowDown", source)


if __name__ == "__main__":
    unittest.main()
