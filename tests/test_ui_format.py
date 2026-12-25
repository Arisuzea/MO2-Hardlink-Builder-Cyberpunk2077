import json
import tempfile
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "MO2_Hardlink_Builder"
import sys
sys.path.insert(0, str(PLUGIN_DIR))

from controller import ui_format
from controller.ui_progress_trackers import (
    BusyProgressTracker,
    DeployProgressTracker,
    RestoreProgressTracker,
)


class UiFormatTests(unittest.TestCase):
    def setUp(self):
        self.plan = {
            "entries": {
                "r6/a.bin": {
                    "preferredPath": "r6/a.bin",
                    "source": r"D:\Mods\ModA\r6\a.bin",
                    "size": 10,
                },
                "archive/pc/mod/a.archive": {
                    "preferredPath": "archive/pc/mod/a.archive",
                    "source": r"D:\Mods\ModA\a.archive",
                    "size": 20,
                },
            },
            "backups": {
                "bin/x64/vanilla.dll": {
                    "preferredPath": "bin/x64/vanilla.dll",
                    "backupPath": "backups/bin/x64/vanilla.dll",
                    "size": 30,
                }
            },
            "generated": {
                "archive/pc/mod/modlist.txt": {
                    "preferredPath": "archive/pc/mod/modlist.txt",
                    "size": 40,
                    "sha256": "abcdef1234567890",
                }
            },
            "skipped_identical": ["r6/cache/tweakdb.bin"],
            "blockers": [],
            "stats": {
                "active_mods": 3,
                "real_mods": 2,
                "separators": 1,
                "winning_paths": 4,
                "total_bytes": 100,
                "conflicts": 2,
                "hardlinks": 2,
                "computed_copies": 1,
                "backups": 1,
                "backup_bytes": 30,
                "collisions_identical": 1,
                "collisions_backup": 1,
                "skipped_identical": 1,
                "already_linked": 0,
                "generated_count": 1,
                "generated_bytes": 40,
                "missing_mods": 0,
                "filtered": {"metadata": 4, "noise": 2},
                "mutable": {"rcf_storage": {"count": 1, "bytes": 10}},
                "scan_failures": {},
            },
        }

    def test_deploy_preview_is_clean_and_has_key_rows(self):
        model = ui_format.build_deploy_preview(
            self.plan, "Main", r"D:\Game", "Clean", dry_run=False
        )
        rows = dict(model.rows)
        self.assertEqual(model.title, "Deploy Preview")
        self.assertEqual(rows["Profile"], "Main")
        self.assertEqual(rows["Hardlinks to create"], "2")
        self.assertEqual(rows["Copies to create"], "1")
        self.assertEqual(rows["Vanilla files to back up"], "1 (30 B)")
        self.assertIn("2 overlapping paths", rows["Conflict summary"])
        self.assertEqual(model.confirm_label, "Deploy")
        self.assertTrue(model.can_confirm)
        self.assertIn("r6/a.bin <- D:\\Mods\\ModA\\r6\\a.bin", model.details)
        self.assertNotIn("{'", model.details)
        self.assertNotIn("preferredPath", model.details)
        self.assertNotIn("\u2014", " ".join([model.title, model.subtitle, model.details] + [str(x) for x in model.warnings]))

    def test_dry_run_preview_and_blockers(self):
        dry = ui_format.build_dry_run_preview(self.plan, "Main", r"D:\Game", "Clean")
        self.assertEqual(dry.title, "Dry Run Preview")
        self.assertEqual(dry.confirm_label, "Proceed to Deploy")
        self.assertTrue(dry.can_confirm)
        blocked_plan = dict(self.plan)
        blocked_plan["blockers"] = ["Running process blocks deployment: Cyberpunk2077.exe"]
        blocked = ui_format.build_deploy_preview(blocked_plan, "Main", r"D:\Game", "Clean")
        self.assertFalse(blocked.can_confirm)
        self.assertIn("Blocked: Running process blocks deployment: Cyberpunk2077.exe", blocked.warnings)
        self.assertFalse(blocked.offer_cleanup)

    def test_deploy_preview_uses_shared_four_column_table_and_footer_counts(self):
        from dataclasses import fields
        from controller.review_model import ReviewTableData

        plan = dict(self.plan)
        plan["entries"] = {
            key: {**info, "mod": "ModA"} for key, info in self.plan["entries"].items()
        }
        model = ui_format.build_deploy_preview(plan, "Main", r"D:\Game", "Clean")
        self.assertEqual([row.path for row in model.deploy_rows],
                         ["archive/pc/mod/a.archive", "r6/a.bin",
                          "bin/x64/vanilla.dll", "archive/pc/mod/modlist.txt"])
        by_path = {row.path: row for row in model.deploy_rows}
        self.assertEqual(by_path["r6/a.bin"].mod, "ModA")
        self.assertEqual(by_path["r6/a.bin"].deploy_action, "Hardlink")
        self.assertEqual(by_path["r6/a.bin"].size, 10)
        self.assertEqual(by_path["bin/x64/vanilla.dll"].deploy_action, "Back up")
        self.assertEqual(by_path["archive/pc/mod/modlist.txt"].deploy_action, "Generate")
        self.assertEqual(dict(model.deploy_counts)["files"], 2)
        self.assertEqual(dict(model.deploy_counts)["hardlinks"], 2)
        self.assertEqual(dict(model.deploy_counts)["backups"], 1)
        self.assertEqual(dict(model.deploy_counts)["generated"], 1)

        raw = [{f.name: getattr(row, f.name) for f in fields(row)} for row in model.deploy_rows]
        data = ReviewTableData(raw, mode="deploy", base_counts=dict(model.deploy_counts))
        self.assertEqual(data.column_count(), 4)
        self.assertEqual([data.header(i) for i in range(4)],
                         ["File", "Mod", "Action", "Size"])
        self.assertEqual(data.cell(1, 2), "Hardlink")
        self.assertEqual(data.cell(1, 3), "10 B")
        self.assertEqual(data.footer_text(),
                         "Plan: 2 files, 2 hardlinks, 1 copies, 1 backup, 1 generated, 0 blocked.")
        self.assertEqual(data.action_choices(1), ())
        self.assertEqual(data.apply_bulk([0, 1, 2, 3], "delete"), 0)

    def test_deploy_preview_unclean_disables_deploy_and_offers_clean_up(self):
        plan = dict(self.plan)
        plan["blockers"] = [
            "Unclean baseline: 2 file(s) are not part of the vanilla game. "
            "Open Clean-up Baseline before deploying."
        ]
        model = ui_format.build_deploy_preview(plan, "Main", r"D:\Game", "Clean")
        self.assertFalse(model.can_confirm)
        self.assertTrue(model.offer_cleanup)
        dry = ui_format.build_dry_run_preview(plan, "Main", r"D:\Game", "Clean")
        self.assertFalse(dry.offer_cleanup)
        dialogs = (PLUGIN_DIR / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        integration = (PLUGIN_DIR / "ui_integration.py").read_text(encoding="utf-8")
        self.assertIn('QPushButton("Clean up...", self)', dialogs)
        self.assertIn('self.choice = "cleanup"', dialogs)
        self.assertIn("ReviewDialog(", integration)
        self.assertIn('mode="deploy"', integration)
        self.assertIn("dialog = ReviewDialog(", integration)
        self.assertIn('if dialog.choice == "cleanup":', integration)
        self.assertIn("self.open_cleanup_baseline()", integration)

    def test_restore_preview_counts_and_empty_state(self):
        data = {
            "entries": {"r6/a.bin": {"preferredPath": "r6/a.bin"}},
            "backups": {"r6/cache/tweakdb.bin": {"preferredPath": "r6/cache/tweakdb.bin"}},
            "generated": {"archive/pc/mod/modlist.txt": {"preferredPath": "archive/pc/mod/modlist.txt"}},
        }
        model = ui_format.build_restore_preview(
            data, "Main", r"D:\Game", "Deployed"
        )
        rows = dict(model.rows)
        self.assertNotIn("Skipped and filtered", rows)
        self.assertIn("Move to Overwrite", rows["Identity check"])
        self.assertNotIn("Harvest filter file", model.details)
        self.assertEqual(rows["Deployed files to remove"], "1")
        self.assertEqual(rows["Vanilla backups to restore"], "1")
        self.assertEqual(rows["Generated files to remove"], "1")
        self.assertEqual(model.confirm_label, "Restore")
        self.assertTrue(model.can_confirm)
        self.assertIn("r6/a.bin", model.details)
        self.assertNotIn("{'", model.details)
        empty = ui_format.build_restore_preview(None, "Main", r"D:\Game", "Clean")
        self.assertIsNone(empty.confirm_label)
        self.assertFalse(empty.can_confirm)

    def test_result_summaries_are_human_readable(self):
        deploy = ui_format.build_result_summary(
            "deploy",
            {"state": "Deployed", "placed": 4, "hardlinks": 2, "copies": 1, "fallback_copies": 1, "backups": 1, "generated": 1},
            7.4,
            "Main",
            r"D:\Game",
            "Clean",
            "Deployed",
        )
        rows = dict(deploy.rows)
        self.assertEqual(deploy.title, "Deploy Complete")
        self.assertEqual(rows["Hardlinked"], "2")
        self.assertEqual(rows["Copied"], "1")
        self.assertEqual(rows["Fallback copies"], "1")
        self.assertEqual(rows["Elapsed"], "7.4s")
        self.assertNotIn("{'", deploy.details)

        restore = ui_format.build_result_summary(
            "restore",
            {
                "state": "Clean",
                "removed": 10,
                "restored": 1,
                "harvested": 2,
                "generated_removed": 1,
                "removed_dirs": 4,
                "ignored": 6,
                "whitelisted": 1,
                "identity_conflicts": ["r6/a.bin"],
                "overwrite_conflicts": ["r6/storages/new.json"],
                "retained_backups": [],
                "harvest_skipped": False,
            },
            3.2,
            "Main",
            r"D:\Game",
            "Deployed",
            "Clean",
        )
        rows = dict(restore.rows)
        self.assertEqual(rows["Removed deployed files"], "10")
        self.assertEqual(rows["Identity conflicts"], "1")
        self.assertIn("1 changed file(s) were left in place.", restore.warnings)
        self.assertIn("r6/a.bin", restore.details)
        self.assertNotIn("{'", restore.details)

    def test_toolbar_state_text(self):
        clean = ui_format.build_toolbar_state("Clean", "Main", r"D:\Game", 0)
        self.assertEqual((clean.primary_label, clean.status_text, clean.launch_enabled), ("Deploy", "Cyberpunk 2077: Clean", False))
        self.assertEqual(clean.primary_tooltip, "Deploys the active profile 'Main' to the managed game's root.")
        deployed = ui_format.build_toolbar_state("Deployed", "Main", r"D:\Game", 1234)
        self.assertEqual((deployed.primary_label, deployed.status_text, deployed.launch_enabled), ("Restore", "Cyberpunk 2077: Deployed (1,234 files)", True))
        self.assertIn("'Main'", deployed.primary_tooltip)
        dirty = ui_format.build_toolbar_state("Dirty", "Main", r"D:\Game", 0)
        self.assertTrue(dirty.warning)
        self.assertEqual(dirty.status_text, "Cyberpunk 2077: Dirty (0 drift, 0 new, 0 blocked)")
        self.assertEqual(
            dirty.primary_tooltip,
            "They are unresolved files that do not belong to the clean baseline or the created hardlinks. "
            "Reviewing and resolving them is necessary before restoring to a clean state.",
        )
        interrupted = ui_format.build_toolbar_state("Interrupted", "Main", r"D:\Game", 0)
        self.assertTrue(interrupted.warning)
        error = ui_format.build_toolbar_state("Error", "Main", r"D:\Game", 0)
        self.assertEqual(error.primary_action, "inspect")
        self.assertEqual(error.status_text, "Cyberpunk 2077: State unreadable")

    def test_redeploy_toolbar_and_summary(self):
        deployed = ui_format.build_toolbar_state("Deployed", "Main", r"D:\Game", 12)
        self.assertTrue(deployed.redeploy_enabled)
        dirty = ui_format.build_toolbar_state("Dirty", "Main", r"D:\Game", 12)
        self.assertTrue(dirty.redeploy_enabled)
        clean = ui_format.build_toolbar_state("Clean", "Main", r"D:\Game", 0)
        self.assertFalse(clean.redeploy_enabled)
        pending = ui_format.build_toolbar_state("Deployed", "Main", r"D:\Game", 12, pending_count=3)
        self.assertEqual(pending.status_text, "Cyberpunk 2077: Deployed (12 files) · 3 pending mod changes")
        summary = ui_format.build_result_summary(
            "reconcile",
            {"state": "Deployed", "adds": 1, "replaces": 2, "repairs": 3, "removes": 4, "noops": 5,
             "backups": 1, "generated": 1, "conflicts": [], "recovered": ["r6/a.reds"],
             "unmanagedMoved": 1, "unmanagedDeleted": 2, "unmanagedIgnored": 3,
             "unmanagedFailures": [{"key": "r6/fail.bin", "error": "busy"}]},
            1.5, "Main", r"D:\Game", "Dirty", "Deployed",
        )
        rows = dict(summary.rows)
        self.assertEqual(summary.title, "Redeploy Complete")
        self.assertEqual(rows["Added"], "1")
        self.assertEqual(rows["Repaired links"], "3")
        self.assertEqual(rows["No-op"], "5")
        self.assertEqual(rows["Unmanaged moved to Overwrite"], "1")
        self.assertEqual(rows["Unmanaged deleted"], "2")
        self.assertEqual(rows["Unmanaged ignored"], "3")
        self.assertIn("r6/a.reds", summary.details)
        self.assertIn("r6/fail.bin: busy", summary.details)
        self.assertIn("1 unmanaged file(s) could not be resolved", " ".join(summary.warnings))
        self.assertNotIn("{'", summary.details)

    def test_report_payload_and_error_cleaning(self):
        payload = ui_format.build_report_payload(
            "deploy", True, 1.25, "Main", r"D:\Game", "Clean", "Deployed",
            {"state": "Deployed", "placed": 1, "hardlinks": 1, "fallback_copies": 0, "backups": 0, "generated": 0},
            timestamp="2026-12-18T00:00:00+08:00",
        )
        text = ui_format.format_report_payload(payload)
        self.assertIn("Status: Complete", text)
        self.assertIn("Hardlinked: 1", text)
        self.assertNotIn("{'", text)
        self.assertNotIn("preferredPath", text)
        self.assertEqual(
            ui_format.clean_error_message("{'state': 'Dirty'}"),
            "The operation reported an internal error. Open Last Operation Report for details.",
        )


class ProgressTrackerTests(unittest.TestCase):
    def test_deploy_tracker_phases(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "game"
            state = Path(temp) / "state"
            root.mkdir(); (state / "backups").mkdir(parents=True)
            (state / "state.json").write_text(json.dumps({"state": "Clean"}), encoding="utf-8")
            plan = {
                "entries": {
                    "a.bin": {"preferredPath": "r6/a.bin"},
                    "b.bin": {"preferredPath": "r6/b.bin"},
                },
                "backups": {"v.dll": {"preferredPath": "bin/v.dll", "backupPath": "backups/bin/v.dll"}},
                "generated": {"archive/pc/mod/modlist.txt": {"preferredPath": "archive/pc/mod/modlist.txt"}},
            }
            tracker = DeployProgressTracker(plan, root, state)
            snap = tracker.poll()
            self.assertEqual((snap.value, snap.total), (0, 5))
            self.assertTrue(snap.label.startswith("Scanning mods"))
            (state / "state.json").write_text(json.dumps({"state": "Deploying"}), encoding="utf-8")
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Backing up vanilla files"))
            backup = state / "backups/bin/v.dll"; backup.parent.mkdir(parents=True); backup.write_bytes(b"x")
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Placing files"))
            self.assertIn("hardlinks 2, copies 0", snap.label)
            (root / "r6").mkdir(); (root / "r6/a.bin").write_bytes(b"a")
            snap = tracker.poll()
            self.assertEqual(snap.value, 2)
            self.assertIn("1 / 2 files", snap.label)
            (root / "r6/b.bin").write_bytes(b"b")
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Generating modlist.txt"))
            gen = root / "archive/pc/mod/modlist.txt"; gen.parent.mkdir(parents=True); gen.write_bytes(b"m")
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Writing snapshot"))
            (state / "snapshot.txt").write_text("x\n", encoding="utf-8")
            snap = tracker.poll()
            self.assertEqual(snap.value, 5)
            self.assertTrue(snap.label.startswith("Finalizing deployment"))

    def test_restore_tracker_phases(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "game"; root.mkdir()
            state = Path(temp) / "state"; state.mkdir()
            (root / "r6").mkdir()
            (root / "r6/a.bin").write_bytes(b"a")
            (root / "r6/b.bin").write_bytes(b"b")
            gen = root / "archive/pc/mod/modlist.txt"; gen.parent.mkdir(parents=True); gen.write_bytes(b"m")
            backup = root / "r6/cache/vanilla.bin"; backup.parent.mkdir(parents=True)
            (state / "state.json").write_text(json.dumps({"state": "Deployed"}), encoding="utf-8")
            data = {
                "entries": {"a": {"preferredPath": "r6/a.bin"}, "b": {"preferredPath": "r6/b.bin"}},
                "generated": {"modlist": {"preferredPath": "archive/pc/mod/modlist.txt"}},
                "backups": {"v": {"preferredPath": "r6/cache/vanilla.bin"}},
            }
            tracker = RestoreProgressTracker(data, root, state)
            snap = tracker.poll()
            self.assertEqual((snap.value, snap.total), (0, 5))
            self.assertTrue(snap.label.startswith("Preparing restore"))
            (state / "state.json").write_text(json.dumps({"state": "Restoring"}), encoding="utf-8")
            (root / "r6/a.bin").unlink()
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Removing deployed files"))
            self.assertIn("1 / 2 files", snap.label)
            (root / "r6/b.bin").unlink()
            gen.unlink()
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Restoring vanilla backups"))
            backup.write_bytes(b"v")
            snap = tracker.poll()
            self.assertTrue(snap.label.startswith("Harvesting overwrite"))
            self.assertEqual(snap.value, 4)
            (state / "state.json").write_text(json.dumps({"state": "Clean"}), encoding="utf-8")
            snap = tracker.poll()
            self.assertEqual(snap.value, snap.total)
            self.assertTrue(snap.label.startswith("Finalizing restore"))


if __name__ == "__main__":
    unittest.main()
