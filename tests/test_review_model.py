"""Pure review table model tests (no Qt widgets)."""

import builtins
import symtable
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from controller.review_model import (  # noqa: E402
    COLUMNS, ACTION_COLUMN, ReviewTableData, review_settings_key,
)


def synthetic_rows(total=600):
    rows = []
    for i in range(total):
        if i % 6 == 0:
            rows.append({"key": f"r6/logs/run{i}.log", "path": f"r6/logs/run{i}.log",
                         "status": "ephemeral", "method": "hardlink", "domain": "Logs & Temp"})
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
    def test_500_plus_rows_filter_sort_and_searches(self):
        data = ReviewTableData(synthetic_rows(600))
        self.assertEqual(data.row_count(), 600)
        self.assertEqual(data.column_count(), 5)
        self.assertEqual(data.header(0), "File")
        visible = data.filtered_indices()
        self.assertEqual(len(visible), 600)
        searched = data.filtered_indices(search="new2.json")
        self.assertTrue(searched)
        self.assertTrue(all("new2.json" in data.cell(i, 0) for i in searched))
        sorted_rows = data.filtered_indices(sort_column=0, descending=False)
        paths = [data.cell(i, 0) for i in sorted_rows]
        self.assertEqual(paths, sorted(paths))
        self.assertEqual(data.header(ACTION_COLUMN), "Action")

    def test_bulk_scope_and_defaults(self):
        data = ReviewTableData(synthetic_rows(30))
        visible = [
            i for i in range(data.row_count())
            if data.row_for_index(i)["status"] != "ephemeral"
        ]
        changed = data.apply_bulk(visible[:5], "overwrite")
        self.assertEqual(changed, 3)
        self.assertEqual(data.apply_bulk(visible[:5], "ignore"), 1)
        self.assertEqual(data.apply_bulk([0], "delete"), 1)
        self.assertEqual(data.apply_bulk([4], "delete"), 0)
        self.assertEqual(data.scope_indices("selected", selected=[1, 2, 99]), [1, 2])
        self.assertEqual(data.scope_indices("visible", visible=visible), visible)
        self.assertEqual(len(data.scope_indices("all")), 30)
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
        self.assertEqual(blocked.cell(0, 2), "Blocked")

    def test_restore_defaults_cover_all_changed_statuses_and_copy(self):
        from controller.review_state import choices_for, default_action

        rows = [
            {"key": f"r6/config/{status}.ini", "path": f"r6/config/{status}.ini",
             "status": status, "method": "copy"}
            for status in ("runtime_modified", "refchange", "both_changed", "srcdeleted")
        ]
        rows.append({"key": "r6/logs/run.log", "path": "r6/logs/run.log",
                     "status": "ephemeral", "ephemeral": True})
        data = ReviewTableData(rows, mode="restore")
        for index in range(4):
            row = data.rows[index]
            self.assertEqual(choices_for(row, "restore"), ("move_overwrite", "ignore"))
            self.assertEqual(default_action(row, "restore"), "move_overwrite")
            self.assertEqual(data.action_label(row), "Move to Overwrite")
            self.assertEqual(data.consequence(row), "Capture to overwrite")
            self.assertIn("overwrite/", data.consequence_detail(row))
        log = data.rows[-1]
        self.assertEqual(choices_for(log, "restore"), ("move_overwrite", "ignore", "delete"))
        self.assertEqual(default_action(log, "restore"), "move_overwrite")
        self.assertEqual(data.consequence(log), "Capture to overwrite")
        self.assertIn("overwrite/", data.consequence_detail(log))
        self.assertIn("capture to overwrite", data.tooltip(len(rows) - 1).lower())

    def test_tooltip_is_one_plain_sentence_and_no_consequence_column(self):
        data = ReviewTableData([
            {"key": "r6/config/a.ini", "path": "r6/config/a.ini", "status": "runtime_modified",
             "method": "copy", "mutableRule": "config_state"},
            {"key": "r6/config/new.ini", "path": "r6/config/new.ini", "status": "new_unmanaged"},
            {"key": "r6/config/legacy.ini", "path": "r6/config/legacy.ini",
             "status": "runtime_modified", "method": "copy", "legacyKeepMapped": True,
             "ruleDefaultAction": "overwrite"},
        ])
        self.assertEqual(data.column_count(), 5)
        self.assertEqual(data.cell(0, 4), "Overwrite")
        self.assertIn("runtime modified", data.tooltip(0).lower())
        self.assertNotIn("r6/config/a.ini", data.tooltip(0))
        self.assertTrue(data.tooltip(0).endswith("."))
        self.assertNotIn("What happened:", data.tooltip(0))
        detail = data.consequence_detail(data.row_for_index(2))
        self.assertIn("Legacy rule:", detail)
        self.assertIn("Keep Deleted -> Overwrite (modified)", detail)
        self.assertIn("capture to overwrite", data.tooltip(1).lower())

    def test_tooltips_do_not_repeat_button_or_option_names(self):
        import ast
        from controller import review_model, ui_format

        for name, tip in review_model.HEADER_TOOLTIPS.items():
            self.assertNotIn(name.lower(), tip.lower(), (name, tip))
        for name, tip in review_model.CHIP_TOOLTIPS.items():
            self.assertNotIn(name.lower(), tip.lower(), (name, tip))
        for key, tip in review_model.DEPLOY_ACTION_TOOLTIPS.items():
            self.assertNotIn(key, tip.lower(), (key, tip))
            self.assertNotIn("deploy will", tip.lower())
        for mode, tip in review_model.APPLY_TOOLTIPS.items():
            self.assertFalse(
                tip.lower().startswith(("apply", "deploy", "restore", "clean", "redeploy")),
                (mode, tip),
            )
        self.assertNotIn("cancel", review_model.CANCEL_TOOLTIP.lower())
        self.assertNotIn("clean", review_model.CLEANUP_TOOLTIP.lower())

        source = (PLUGIN / "controller/ui_dialogs.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        node = next(
            item for item in tree.body
            if isinstance(item, ast.FunctionDef) and item.name == "action_tooltip"
        )
        namespace = {}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "<action_tooltip>", "exec"), namespace)
        tip_for = namespace["action_tooltip"]
        cases = (
            ("overwrite", "redeploy", "Set Overwrite"),
            ("reuse", "redeploy", "Set Reuse Staged File"),
            ("keep", "redeploy", "Set Keep Deleted"),
            ("keep", "cleanup", "Keep"),
            ("move", "cleanup", "Move to Overwrite"),
            ("move_overwrite", "restore", "Move to Overwrite"),
            ("ignore", "redeploy", "Ignore"),
            ("delete", "redeploy", "Delete"),
            ("delete", "cleanup", "Delete"),
            ("delete", "restore", "Delete"),
            ("delete_logs", "redeploy", "Clean"),
            ("keep_both", "redeploy", "Keep Both"),
        )
        for action, mode, label in cases:
            tip = tip_for(action, mode)
            self.assertTrue(tip.endswith("."), (action, mode, tip))
            self.assertFalse(tip.lower().startswith(label.lower()), (action, mode, tip))
            self.assertNotIn(":", tip, (action, mode, tip))
        for state, label in (
            ("Clean", "Deploy"), ("Deployed", "Restore"), ("Dirty", "Restore"),
            ("Interrupted", "Restore"),
        ):
            toolbar = ui_format.build_toolbar_state(state, "Main", r"D:\Game", 2)
            self.assertEqual(toolbar.primary_label, label)
            self.assertFalse(toolbar.primary_tooltip.lower().startswith(label.lower() + " "))
        integration = (PLUGIN / "ui_integration.py").read_text(encoding="utf-8")
        self.assertNotIn("Open review.", integration)
        self.assertNotIn("Open Restore Review.", integration)

    def test_preview_tooltips_cover_headers_chips_cells_and_buttons_without_paths(self):
        from controller import review_model

        samples = {
            "restore": [
                {"key": "r6/config/edit.ini", "path": "r6/config/edit.ini",
                 "status": "runtime_modified", "method": "copy"},
                {"key": "r6/config/new.ini", "path": "r6/config/new.ini",
                 "status": "new_unmanaged"},
                {"key": "r6/cache/base.bin", "path": "r6/cache/base.bin",
                 "status": "blocked", "blocked": True, "blockedReason": "Protected game file"},
            ],
            "redeploy": [
                {"key": "r6/config/edit.ini", "path": "r6/config/edit.ini",
                 "status": "runtime_modified", "method": "copy"},
                {"key": "r6/config/new.ini", "path": "r6/config/new.ini",
                 "status": "new_unmanaged"},
                {"key": "archive/pc/mod/a.archive", "path": "archive/pc/mod/a.archive",
                 "status": "pending_mod_collision", "blocked": True},
            ],
            "cleanup": [
                {"key": "r6/config/kept.ini", "path": "r6/config/kept.ini",
                 "status": "kept", "size": 3},
                {"key": "r6/config/unclean.ini", "path": "r6/config/unclean.ini",
                 "status": "unclean", "size": 7},
                {"key": "r6/config/check.ini", "path": "r6/config/check.ini",
                 "status": "verify", "size": 1},
            ],
            "deploy": [
                {"key": "r6/config/link.ini", "path": "r6/config/link.ini",
                 "mod": "ModA", "deploy_action": "Hardlink"},
                {"key": "r6/config/copy.ini", "path": "r6/config/copy.ini",
                 "mod": "ModA", "deploy_action": "Copy"},
                {"key": "bin/x64/vanilla.dll", "path": "bin/x64/vanilla.dll",
                 "mod": "Vanilla", "deploy_action": "Back up"},
                {"key": "archive/pc/mod/modlist.txt", "path": "archive/pc/mod/modlist.txt",
                 "mod": "Generated", "deploy_action": "Generate"},
            ],
        }
        for mode, rows in samples.items():
            data = ReviewTableData(rows, mode=mode)
            paths = [row["path"] for row in rows]
            for column in range(data.column_count()):
                header = data.header_tooltip(column)
                self.assertTrue(header.endswith("."), (mode, column, header))
                self.assertNotIn(";", header)
                for path in paths:
                    self.assertNotIn(path, header)
            self.assertTrue(data.apply_tooltip().endswith("."))
            self.assertNotIn(";", data.apply_tooltip())
            for index, path in enumerate(paths):
                if mode == "deploy":
                    status_tip = ""
                else:
                    status_tip = data.tooltip(index, 2)
                    self.assertTrue(status_tip.endswith("."), (mode, index, status_tip))
                    self.assertNotIn(path, status_tip)
                    self.assertNotIn(";", status_tip)
                action_tip = data.tooltip(index, data.action_column)
                self.assertTrue(action_tip.endswith("."), (mode, index, action_tip))
                self.assertNotIn(path, action_tip)
                self.assertNotIn(";", action_tip)
                for column in range(data.column_count()):
                    if column in (2, data.action_column):
                        continue
                    self.assertEqual(data.tooltip(index, column), "")
            if mode != "deploy":
                self.assertTrue(data.tooltip(0).endswith("."))
                self.assertNotIn(paths[0], data.tooltip(0))
        for name in ("All",) + tuple(review_model.STATE_CHIPS):
            tip = review_model.chip_tooltip(name)
            self.assertTrue(tip.endswith("."), (name, tip))
            self.assertNotIn(";", tip)
        for tip in (review_model.CANCEL_TOOLTIP, review_model.CLEANUP_TOOLTIP):
            self.assertTrue(tip.endswith("."))
            self.assertNotIn(";", tip)

    def test_cleanup_kept_rows_default_keep_filter_and_delete_is_never_default(self):
        from controller.review_state import choices_for, default_action, initial_default

        rows = [
            {"key": "r6/a.bin", "path": "r6/a.bin", "status": "kept", "size": 3},
            {"key": "r6/b.bin", "path": "r6/b.bin", "status": "unclean", "size": 10},
            {"key": "r6/c.bin", "path": "r6/c.bin", "status": "verify", "size": 1},
        ]
        data = ReviewTableData(rows, mode="cleanup")
        self.assertEqual(data.cell(0, 2), "Kept")
        self.assertEqual(data.cell(1, 2), "Unclean")
        self.assertEqual(data.cell(2, 2), "Verify game files")
        self.assertEqual(data.cell(2, 4), "Info")
        self.assertEqual(data.action(data.rows[0]), "keep")
        self.assertEqual(data.action_label(data.rows[0]), "Keep")
        self.assertEqual(data.action(data.rows[1]), "move")
        self.assertEqual(data.action_label(data.rows[1]), "Move to Overwrite")
        self.assertEqual(choices_for(data.rows[0], "cleanup"), ("keep", "move", "delete"))
        self.assertEqual(choices_for(data.rows[2], "cleanup"), ())
        self.assertEqual(data.filtered_indices(states={"Kept"}), [0])
        self.assertEqual(data.filtered_indices(states={"To fix"}), [1])
        self.assertIn("Plan: 1 move to overwrite, 1 keep, 0 delete, 0 blocked.", data.footer_text())
        for mode in ("redeploy", "restore", "cleanup"):
            for row in rows:
                self.assertNotEqual(default_action(row, mode), "delete")
                self.assertNotEqual(initial_default(row, mode), "delete")
                self.assertEqual(default_action(row, mode), default_action(row, mode))
        delete_row = {"key": "r6/d.bin", "path": "r6/d.bin", "status": "unclean", "size": 2}
        cleanup = ReviewTableData([delete_row], mode="cleanup")
        cleanup.apply_bulk([0], "delete")
        self.assertIn("permanently", cleanup.consequence(cleanup.rows[0]).lower())
        self.assertIn("permanently", cleanup.tooltip(0).lower())
        cleanup.apply_bulk([0], "move")
        self.assertIn("without a backup", cleanup.tooltip(0).lower())

    def test_cleanup_bulk_delete_kept_and_move(self):
        data = ReviewTableData([
            {"key": "r6/a.bin", "path": "r6/a.bin", "status": "kept"},
            {"key": "r6/b.bin", "path": "r6/b.bin", "status": "unclean"},
        ], mode="cleanup")
        self.assertEqual(data.apply_bulk([0], "keep"), 1)
        self.assertEqual(data.action(data.rows[0]), "keep")
        self.assertEqual(data.apply_bulk([0], "move"), 1)
        self.assertEqual(data.action(data.rows[0]), "move")
        self.assertEqual(data.apply_bulk([0], "delete"), 1)
        self.assertEqual(data.action(data.rows[0]), "delete")
        self.assertEqual(data.apply_bulk([1], "keep"), 1)
        self.assertEqual(data.action(data.rows[1]), "keep")
        self.assertEqual(data.apply_bulk([1], "delete"), 1)
        self.assertEqual(data.action(data.rows[1]), "delete")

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
        self.assertIn('self.data_obj.mode != "deploy"', source)
        self.assertIn("index.column() == self.data_obj.action_column", source)

    def test_bulk_scope_defaults_to_selected_rows(self):
        from controller.review_model import DEFAULT_BULK_SCOPE

        self.assertEqual(DEFAULT_BULK_SCOPE, "selected")
        data = ReviewTableData([{"key": "a", "path": "r6/a.ini", "status": "runtime_modified"}])
        self.assertEqual(data.scope_indices(DEFAULT_BULK_SCOPE, selected=[0], visible=[]), [0])
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("def _selected_source_rows", source)
        self.assertIn("self.data.apply_bulk(rows, action)", source)
        self.assertNotIn("self.scope_combo", source)

    def test_filter_chip_labels_escape_ampersands(self):
        from controller.domains import DOMAINS, LOGS_EPHEMERAL
        from controller.review_model import STATE_CHIPS, chip_label
        from controller.review_state import STATUS_LABELS

        self.assertEqual(LOGS_EPHEMERAL, "Logs & Temp")
        self.assertEqual(STATUS_LABELS["ephemeral"], "Logs & Temp")
        self.assertEqual(chip_label(LOGS_EPHEMERAL), "Logs && Temp")
        for domain in DOMAINS:
            self.assertNotIn(" & ", chip_label(domain))
            if "&" in domain:
                self.assertIn("&&", chip_label(domain))
        self.assertIn("Kept", STATE_CHIPS)
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("for name in STATE_CHIPS:", source)
        self.assertIn("chip = QPushButton(str(name), self)", source)
        self.assertNotIn("chip.setText(chip_label(domain))", source)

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
        self.assertIn("Baseline: no. Backup: n/a (not baseline)", tooltip)
        self.assertIn("Deploy nlink: 2", tooltip)
        self.assertIn("Live nlink: 0 (missing)", tooltip)

    def test_ui_dialogs_exports_every_symbol_imported_by_integration(self):
        import ast

        integration = (PLUGIN / "ui_integration.py").read_text(encoding="utf-8")
        dialogs = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        imported = set()
        for node in ast.parse(integration).body:
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("ui_dialogs"):
                imported.update(alias.name for alias in node.names)
        defined = {
            node.name
            for node in ast.parse(dialogs).body
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertTrue(
            {"ExternalRulesDialog", "HarvestFilterDialog", "TextReportDialog", "standard_icon"}
            <= imported
        )
        self.assertEqual(imported - defined, set())
        self.assertIn("self.text_view.setPlainText(str(text))", dialogs)
        for class_name, save_call in (
            ("ExternalRulesDialog", "save_rules(self.rules_path"),
            ("HarvestFilterDialog", "self.filter_path.write_text"),
        ):
            cls = next(
                node for node in ast.parse(dialogs).body
                if isinstance(node, ast.ClassDef) and node.name == class_name
            )
            methods = {node.name for node in cls.body if isinstance(node, ast.FunctionDef)}
            self.assertTrue({"__init__", "_save"} <= methods)
            self.assertIn(save_call, dialogs)

    def test_review_dialog_contract_source(self):
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("class ReviewDialog(QDialog):", source)
        self.assertIn("class DiffDialog(QDialog):", source)
        self.assertIn("setEditTriggers(EDIT_TRIGGERS_SINGLE_CLICK)", source)
        self.assertIn("setAlternatingRowColors(True)", source)
        self.assertIn("self.mode == \"cleanup\"", source)
        self.assertIn("(\"Keep\", \"keep\", False)", source)
        self.assertIn("(\"Move to Overwrite\", \"move\", False)", source)
        self.assertIn("(\"Delete\", \"delete\", True)", source)
        self.assertNotIn("Delete...", source)
        self.assertNotIn("self.setStyleSheet(", source)
        self.assertNotIn("_apply_palette_style", source)
        self.assertNotIn("QToolButton", source)
        self.assertIn("class SettingsDialog(QDialog):", source)
        self.assertIn("class OperationResultDialog(QDialog):", source)
        self.assertIn("self.setWindowState(self.windowState() | WINDOW_MAXIMIZED)", source)
        self.assertIn('ReviewActionDelegate(self.data, self._ui_settings["actionMenuMinWidth"], self)', source)
        self.assertIn("self.table.clicked.connect(self._on_cell_clicked)", source)
        self.assertIn("self.data_obj.header_tooltip(section)", source)
        self.assertIn("self.data_obj.tooltip(row, column)", source)
        self.assertIn('self.cleanup_button.setToolTip(CLEANUP_TOOLTIP)', source)
        self.assertIn('self.all_chip.setToolTip(chip_tooltip("All"))', source)
        self.assertIn("chip.setToolTip(chip_tooltip(name))", source)
        self.assertIn("self.cancel_button.setToolTip(CANCEL_TOOLTIP)", source)
        self.assertIn("self.apply_button.setToolTip(self.data.apply_tooltip())", source)
        self.assertIn("self.table.edit(index)", source)
        self.assertIn("editors[-1].showPopup()", source)
        self.assertIn("editor.setMaxVisibleItems(max(1, len(choices)))", source)
        self.assertIn("QPushButton(label, self)", source)
        self.assertIn("def _layout_bulk_buttons(self, width):", source)
        self.assertIn("def resizeEvent(self, event):", source)
        self.assertNotIn("QFormLayout", source.split("class ReviewDialog(QDialog):")[1].split("class FormattedDialog(QDialog):")[0])
        self.assertNotIn("QSplitter", source.split("class ReviewDialog(QDialog):")[1].split("class FormattedDialog(QDialog):")[0])
        for legacy in ("Consequence", "Proof", "Domain", "scope_combo"):
            self.assertNotIn(legacy, source)

    def test_restore_review_is_read_only_with_only_cancel_and_restore(self):
        source = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        block = source.split("class ReviewDialog(QDialog):")[1].split("class FormattedDialog", 1)[0]
        qt_source = (PLUGIN / "qt_compat.py").read_text(encoding="utf-8")
        for token in ("NO_EDIT_TRIGGERS", "NO_SELECTION"):
            self.assertIn(token, qt_source)
        self.assertIn('self.read_only = self.mode in ("restore", "deploy")', block)
        self.assertIn("self.filter_bar.setVisible(not self.read_only)", block)
        self.assertIn("self.bulk_widget.setVisible(not self.read_only)", block)
        self.assertIn("bulk_specs = ()", block)
        self.assertNotIn('elif self.mode == "restore":', block)
        self.assertIn("self.table.setSelectionMode(NO_SELECTION)", block)
        self.assertIn("self.table.setEditTriggers(NO_EDIT_TRIGGERS)", block)
        self.assertIn("self.table.setSortingEnabled(True)", block)
        self.assertIn("header.setSectionsClickable(True)", block)
        self.assertNotIn("header.setSectionsClickable(False)", block)
        self.assertNotIn("setColumnHidden", block)
        self.assertIn("self.read_only = self.mode in (\"restore\", \"deploy\")", block)
        self.assertIn(
            "if self.read_only or not index.isValid() or index.column() != ACTION_COLUMN:",
            block,
        )
        self.assertIn(
            "if self.read_only or not index.isValid() or index.column() == ACTION_COLUMN:",
            block,
        )
        footer = block.split("footer_row = QHBoxLayout()", 1)[1].split(
            "layout.addLayout(footer_row)", 1
        )[0]
        self.assertEqual(footer.count("QPushButton("), 2)
        self.assertIn('QPushButton("Cancel", self)', footer)
        self.assertIn("self.apply_button = QPushButton", footer)

    def test_ui_followup_wiring_contract_source(self):
        integration = (PLUGIN / "ui_integration.py").read_text(encoding="utf-8")
        dialogs = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        review_dialog = dialogs.split("class ReviewDialog(QDialog):", 1)[1].split("class FormattedDialog", 1)[0]
        operation_result = dialogs.split("class OperationResultDialog(QDialog):", 1)[1]
        fallback = (PLUGIN / "fallback_tools.py").read_text(encoding="utf-8")
        self.assertIn('("settings", "Settings...", self.open_settings_dialog)', integration)
        self.assertIn("SettingsDialog(self.main_window)", integration)
        self.assertIn("OperationResultDialog(", integration)
        self.assertNotIn("self.title_label", review_dialog)
        self.assertIn("self.subtitle_label", review_dialog)
        self.assertNotIn('_section_label(model.title, self)', operation_result)
        self.assertIn('if not settings["popupEnabled"]:', integration)
        self.assertIn("self._show_result_popup(model)", integration)
        self.assertIn("self._close_result_popup()", integration)
        self.assertIn("controller.open_settings_dialog()", integration)
        self.assertNotIn("controller.open_filter_dialog()", integration.split("def show_fallback_action")[1].split("class HardlinkController")[0])
        self.assertIn('_label = "Settings"', fallback)

    def test_plugin_modules_have_no_undefined_globals(self):
        missing = {}
        builtin_names = set(dir(builtins)) | {
            "__file__",
            "__name__",
            "__package__",
            "__doc__",
            "__conditional_annotations__",
        }
        for path in sorted(PLUGIN.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            root = symtable.symtable(source, str(path), "exec")
            defined = {
                symbol.get_name()
                for symbol in root.get_symbols()
                if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()
            }
            unknown = set()

            def walk(table):
                for symbol in table.get_symbols():
                    if symbol.is_referenced() and symbol.is_global():
                        name = symbol.get_name()
                        if name not in defined and name not in builtin_names:
                            unknown.add(name)
                for child in table.get_children():
                    walk(child)

            walk(root)
            if unknown:
                missing[str(path.relative_to(PLUGIN))] = sorted(unknown)
        self.assertEqual(missing, {})

    def test_normalize_ui_settings_defaults_and_clamps(self):
        from controller.ui_format import UI_SETTING_DEFAULTS, normalize_ui_settings

        self.assertEqual(normalize_ui_settings(), UI_SETTING_DEFAULTS)
        parsed = normalize_ui_settings({
            "popupEnabled": "false",
            "autoCloseSeconds": "500",
            "reviewMaximized": "0",
            "actionMenuMinWidth": "20",
        })
        self.assertEqual(parsed, {
            "popupEnabled": False,
            "autoCloseSeconds": 300,
            "reviewMaximized": False,
            "actionMenuMinWidth": 160,
        })
        bad = normalize_ui_settings({"autoCloseSeconds": "nope", "actionMenuMinWidth": 99999})
        self.assertEqual(bad["autoCloseSeconds"], 8)
        self.assertEqual(bad["actionMenuMinWidth"], 1600)
        self.assertTrue(normalize_ui_settings({"popupEnabled": "on"})["popupEnabled"])

    def test_redeploy_delete_confirmation_counts_deleted_and_restored(self):
        rows = [
            {"key": "r6/new.ini", "path": "r6/new.ini", "status": "new_unmanaged", "method": "hardlink"},
            {"key": "archive/pc/content/base.archive", "path": "archive/pc/content/base.archive",
             "status": "srcdeleted", "method": "hardlink", "baseline": True, "backup": "ok"},
        ]
        data = ReviewTableData(rows, mode="reconcile")
        self.assertIsNone(data.delete_confirmation_text())
        self.assertTrue(data.set_action_by_key("r6/new.ini", "delete"))
        self.assertEqual(
            data.delete_confirmation_text(),
            "Confirm Redeploy: 1 file(s) set to Delete. 1 will be deleted permanently.",
        )
        self.assertTrue(data.set_action_by_key("archive/pc/content/base.archive", "delete"))
        self.assertEqual(
            data.delete_confirmation_text(),
            "Confirm Redeploy: 2 file(s) set to Delete. 1 will be deleted permanently. "
            "1 baseline file(s) will be restored from a vanilla backup instead: "
            "archive/pc/content/base.archive.",
        )

    def test_redeploy_bulk_delete_confirmation_matches_per_row(self):
        rows = [
            {"key": "r6/new.ini", "path": "r6/new.ini", "status": "new_unmanaged", "method": "hardlink"},
            {"key": "archive/pc/content/base.archive", "path": "archive/pc/content/base.archive",
             "status": "srcdeleted", "method": "hardlink", "baseline": True, "backup": "ok"},
        ]
        bulk = ReviewTableData(rows, mode="reconcile")
        self.assertEqual(bulk.apply_bulk([0, 1], "delete"), 2)
        per_row = ReviewTableData(rows, mode="reconcile")
        per_row.set_action_by_key("r6/new.ini", "delete")
        per_row.set_action_by_key("archive/pc/content/base.archive", "delete")
        self.assertEqual(bulk.delete_confirmation_text(), per_row.delete_confirmation_text())

    def test_sorting_sorts_size_by_bytes_in_every_mode_and_stays_fast(self):
        import time

        sizes = (131072000, 9830, 1048576)
        for mode in ("deploy", "restore", "redeploy", "cleanup"):
            rows = [
                {"key": f"r6/config/f{index}.ini", "path": f"r6/config/f{index}.ini",
                 "status": "new_unmanaged", "size": size}
                for index, size in enumerate(sizes)
            ]
            data = ReviewTableData(rows, mode=mode)
            ordered = data.filtered_indices(sort_column=3)
            self.assertEqual([data.cell(index, 3) for index in ordered],
                             ["9.6 KiB", "1.0 MiB", "125.0 MiB"], mode)
            self.assertEqual(data.filtered_indices(sort_column=3, descending=True),
                             list(reversed(ordered)), mode)
            self.assertEqual(data.sort_value(0, 3), 131072000, mode)
        rows = [
            {"key": f"r6/config/many{index}.ini", "path": f"r6/config/many{index}.ini",
             "status": "runtime_modified", "size": (index * 7919) % 1048576}
            for index in range(13000)
        ]
        data = ReviewTableData(rows, mode="restore")
        started = time.perf_counter()
        ordered = data.filtered_indices(sort_column=3)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(ordered), 13000)
        self.assertLess(elapsed, 3.0)
        dialog = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("model.data_obj.sort_value(left.row(), left.column())", dialog)
        self.assertIn("model.data_obj.sort_value(right.row(), right.column())", dialog)

    def test_name_cells_show_tooltip_only_when_elided(self):
        data = ReviewTableData(synthetic_rows(20), mode="redeploy")
        self.assertEqual(data.tooltip(1, 0), "")
        self.assertEqual(data.tooltip(1, 1), "")
        source = (PLUGIN / "controller/ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("class ReviewNameDelegate(QStyledItemDelegate):", source)
        self.assertIn("for column in (0, 1):", source)
        self.assertIn(
            "self.table.setItemDelegateForColumn(column, ReviewNameDelegate(self))", source
        )
        self.assertIn("option.fontMetrics.elidedText(text, view.textElideMode(), width)", source)
        self.assertIn("if elided != text:", source)
        self.assertIn("QToolTip.showText(event.globalPos(), text, view)", source)

    def test_review_header_settings_are_saved_per_window_type(self):
        self.assertEqual(review_settings_key("header", "deploy", "Main"),
                         "header/Main/deploy")
        self.assertNotEqual(review_settings_key("header", "deploy", "Main"),
                            review_settings_key("header", "restore", "Main"))
        self.assertNotEqual(review_settings_key("header", "reconcile", "Main"),
                            review_settings_key("header", "cleanup", "Main"))
        source = (PLUGIN / "controller/ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn('self._settings.value(self._settings_key("header"))', source)
        self.assertIn('self._settings.value(self._settings_key("geometry"))', source)
        self.assertIn('self._settings_key("header"), self.table.horizontalHeader().saveState()', source)
        self.assertIn('self._settings.setValue(self._settings_key("geometry")', source)
        self.assertIn("def _settings_key(self, kind):", source)
        self.assertNotIn("header/{suffix}", source)

    def test_redeploy_and_cleanup_rows_surface_sizes(self):
        redeploy_rows = [{
            "key": "r6/config/redeploy.ini", "path": "r6/config/redeploy.ini",
            "status": "runtime_modified", "size": None,
            "staging_size": 2048, "game_size": 4096,
        }]
        cleanup_rows = [{
            "key": "r6/config/junk.txt", "path": "r6/config/junk.txt",
            "status": "unclean", "size": 3072,
        }]
        self.assertEqual(ReviewTableData(redeploy_rows, mode="redeploy").cell(0, 3), "2.0 KiB")
        self.assertEqual(ReviewTableData(cleanup_rows, mode="cleanup").cell(0, 3), "3.0 KiB")

    def test_redeploy_apply_confirms_delete_before_accepting(self):
        source = (PLUGIN / "controller/ui_dialogs.py").read_text(encoding="utf-8")
        apply_block = source.split("def _apply(self):")[1].split("\n    def ")[0]
        self.assertIn("self.mode in (\"reconcile\", \"redeploy\")", apply_block)
        self.assertIn("self.data.delete_confirmation_text()", apply_block)
        self.assertIn('_confirm(self, "Confirm Redeploy", text)', apply_block)
        self.assertIn('("Delete", "delete", False)', source)
        self.assertIn('("Clean", "delete_logs", False)', source)


if __name__ == "__main__":
    unittest.main()
