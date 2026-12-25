import unittest
from dataclasses import fields
from pathlib import Path
import sys

PROJECT_DIR = Path(__file__).resolve().parents[1]
PLUGIN_DIR = PROJECT_DIR / "MO2_Hardlink_Builder"
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PLUGIN_DIR))

from controller import ui_format
from controller.review_model import ReviewTableData
from controller.review_state import choices_for, default_action
from model.engines.path_utils import normalize_key
from tests.test_phase1 import Fixture


MANIFEST = {
    "entries": {
        "archive/pc/mod/healthy.archive": {
            "preferredPath": "archive/pc/mod/healthy.archive",
            "source": r"D:\Mods\ModA\healthy.archive",
            "method": "hardlink",
            "mod": "ModA",
            "size": 512,
        },
        "r6/config/diverged.ini": {
            "preferredPath": "r6/config/diverged.ini",
            "source": r"D:\Mods\ModA\diverged.ini",
            "method": "copy",
            "mod": "ModA",
            "targetSha256": "old",
            "targetSize": 2048,
        },
        "r6/gone.ini": {
            "preferredPath": "r6/gone.ini",
            "source": r"D:\Mods\ModA\gone.ini",
            "method": "hardlink",
            "mod": "ModA",
            "targetSize": 17,
        },
    },
    "generated": {
        "archive/pc/mod/modlist.txt": {
            "preferredPath": "archive/pc/mod/modlist.txt",
            "sha256": "expected",
            "size": 4096,
        },
    },
    "backups": {
        "bin/x64/vanilla.dll": {"preferredPath": "bin/x64/vanilla.dll", "size": 256},
    },
}

PLAN = {
    "state": "Preview",
    "planned_remove": ["archive/pc/mod/healthy.archive"],
    "planned_restore": ["bin/x64/vanilla.dll"],
    "planned_capture": [
        "r6/config/diverged.ini",
        "archive/pc/mod/modlist.txt",
        "r6/config/new.ini",
        "r6/config/conflict.ini",
    ],
    "protected_blocked": ["r6/cache/tweakdb.bin"],
    "identity_conflicts": ["r6/cache/tweakdb.bin", "r6/storages/mystery.json"],
    "overwrite_conflicts": ["r6/config/conflict.ini"],
    "sweep_skipped": "baseline-stale",
    "baselineStale": "Game executable version changed",
    "ignored_noise": ["r6/logs/runtime.log"],
    "missing_entries": ["r6/gone.ini"],
    "protected_basegame_deletions": 0,
}


def to_rows(review):
    return [
        {field.name: getattr(row, field.name) for field in fields(row)}
        for row in review.rows
    ]


class RestoreReviewProjectionTests(unittest.TestCase):
    def setUp(self):
        self.model = ui_format.build_restore_preview(
            dict(PLAN), "Main", r"D:\Game", "Deployed", manifest=MANIFEST
        )
        self.raw_rows = to_rows(self.model.review) if self.model.review else []
        self.by_key = {row["key"]: row for row in self.raw_rows}

    def test_projection_excludes_healthy_owned_hardlinks_and_summarizes_counts(self):
        self.assertNotIn("archive/pc/mod/healthy.archive", self.by_key)
        self.assertNotIn("bin/x64/vanilla.dll", self.by_key)
        self.assertEqual(len(self.raw_rows), 8)
        self.assertEqual(self.by_key["r6/config/new.ini"]["status"], "new_unmanaged")
        self.assertEqual(self.by_key["r6/config/diverged.ini"]["status"], "runtime_modified")
        self.assertEqual(self.by_key["archive/pc/mod/modlist.txt"]["status"], "runtime_modified")
        self.assertTrue(self.by_key["archive/pc/mod/modlist.txt"]["generated"])
        self.assertEqual(self.by_key["r6/config/conflict.ini"]["status"], "overwrite_conflict")
        self.assertEqual(self.by_key["r6/cache/tweakdb.bin"]["status"], "blocked")
        self.assertEqual(self.by_key["r6/storages/mystery.json"]["status"], "blocked")
        self.assertEqual(self.by_key["r6/logs/runtime.log"]["status"], "ephemeral")
        self.assertEqual(self.by_key["r6/gone.ini"]["status"], "deleted_runtime")
        self.assertTrue(self.by_key["r6/gone.ini"]["informational"])
        rows = dict(self.model.rows)
        self.assertEqual(rows["Deployed files to remove"], "1")
        self.assertEqual(rows["Vanilla backups to restore"], "1")
        self.assertEqual(rows["Generated files to remove"], "0")
        self.assertEqual(self.model.confirm_label, "Restore")
        self.assertEqual(self.model.mode, "restore")

    def test_projection_surfaces_sweep_skip_notice(self):
        self.assertIn("Runtime capture is skipped", self.model.subtitle)
        self.assertIn("Game executable version changed", self.model.subtitle)
        self.assertEqual(self.model.confirm_label, "Restore")

    def test_restore_defaults_and_footer(self):
        data = ReviewTableData(self.raw_rows, mode="restore", base_counts=dict(self.model.restore_counts))
        self.assertEqual(data.action_label(data.row_by_key("r6/config/new.ini")), "Move to Overwrite")
        self.assertEqual(data.action_label(data.row_by_key("r6/config/diverged.ini")), "Move to Overwrite")
        self.assertEqual(data.action_label(data.row_by_key("archive/pc/mod/modlist.txt")), "Move to Overwrite")
        self.assertEqual(data.action_label(data.row_by_key("r6/config/conflict.ini")), "Keep Both (save incoming to reports)")
        self.assertEqual(data.action_label(data.row_by_key("r6/logs/runtime.log")), "Move to Overwrite")
        self.assertEqual(data.action_label(data.row_by_key("r6/cache/tweakdb.bin")), "Blocked")
        self.assertEqual(data.action_label(data.row_by_key("r6/gone.ini")), "Info")
        self.assertEqual(
            data.footer_text(),
            "Plan: 1 remove, 1 restore backups, 4 move to overwrite, 1 conflicts, 0 ignored, 2 blocked. "
            "Protected basegame deletions: 0.",
        )
        self.assertIn("Protected basegame deletions: 0.", data.footer_text())
        self.assertFalse(data.apply_enabled)

        new_row = data.row_by_key("r6/config/new.ini")
        self.assertEqual(choices_for(new_row, "restore"), ("move_overwrite", "ignore", "delete"))
        self.assertEqual(default_action(new_row, "restore"), "move_overwrite")
        self.assertEqual(choices_for(data.row_by_key("r6/config/conflict.ini"), "restore"), ("keep_both",))
        self.assertEqual(choices_for(data.row_by_key("r6/cache/tweakdb.bin"), "restore"), ())
        self.assertEqual(choices_for(data.row_by_key("r6/gone.ini"), "restore"), ())
        self.assertEqual(choices_for(data.row_by_key("r6/config/diverged.ini"), "restore"), ("move_overwrite", "ignore"))
        for status in ("refchange", "both_changed", "srcdeleted"):
            row = {"key": f"r6/config/{status}.ini", "path": f"r6/config/{status}.ini", "status": status}
            self.assertEqual(default_action(row, "restore"), "move_overwrite", status)

        self.assertIn("Move to Overwrite", self.by_key["r6/logs/runtime.log"]["tooltip"])
        log_row = data.row_by_key("r6/logs/runtime.log")
        self.assertEqual(data.consequence(log_row), "Capture to overwrite")
        self.assertIn("overwrite/", data.consequence_detail(log_row))
        self.assertTrue(data.state.click(log_row["key"], "delete"))
        self.assertEqual(data.action_label(log_row), "Clean")
        self.assertEqual(data.row_by_key("r6/logs/runtime.log")["domain"], ui_format.LOGS_EPHEMERAL)

    def test_zero_exception_restore_enables_restore_button(self):
        plan = {
            "state": "Preview",
            "planned_remove": ["archive/pc/mod/healthy.archive"],
            "planned_restore": ["bin/x64/vanilla.dll"],
            "planned_capture": [],
            "protected_blocked": [],
            "identity_conflicts": [],
            "overwrite_conflicts": [],
            "sweep_skipped": None,
            "baselineStale": None,
            "ignored_noise": [],
            "missing_entries": [],
            "protected_basegame_deletions": 0,
        }
        model = ui_format.build_restore_preview(
            plan, "Main", r"D:\Game", "Deployed", manifest=MANIFEST
        )
        self.assertEqual(model.confirm_label, "Restore")
        self.assertTrue(model.can_confirm)
        self.assertEqual(model.review.rows, ())
        data = ReviewTableData([], mode="restore", base_counts=dict(model.restore_counts))
        self.assertTrue(data.apply_enabled)
        self.assertEqual(
            data.footer_text(),
            "Plan: 1 remove, 1 restore backups, 0 move to overwrite, 0 conflicts, 0 ignored, 0 blocked. "
            "Protected basegame deletions: 0.",
        )

    def test_baseline_stale_is_non_crashing_and_keeps_protected_zero(self):
        plan = dict(PLAN)
        plan.update({
            "planned_capture": [],
            "protected_blocked": [],
            "identity_conflicts": [],
            "overwrite_conflicts": [],
            "ignored_noise": [],
            "missing_entries": [],
            "sweep_skipped": "baseline-stale",
            "baselineStale": "Game executable version changed",
            "protected_basegame_deletions": 0,
        })
        model = ui_format.build_restore_preview(
            plan, "Main", r"D:\Game", "Deployed", manifest=MANIFEST
        )
        self.assertIn("baseline is stale", model.subtitle)
        data = ReviewTableData(to_rows(model.review), mode="restore", base_counts=dict(model.restore_counts))
        self.assertTrue(data.apply_enabled)
        self.assertIn("Protected basegame deletions: 0.", data.footer_text())

    def test_restore_review_shows_real_sizes_from_disk_then_manifest(self):
        self.assertEqual(self.by_key["r6/config/diverged.ini"]["size"], 2048)
        self.assertEqual(self.by_key["archive/pc/mod/modlist.txt"]["size"], 4096)
        self.assertEqual(self.by_key["r6/gone.ini"]["size"], 17)
        rows = [row for row in self.raw_rows if row.get("size") is not None]
        self.assertTrue(rows)

        self.f = Fixture()
        self.addCleanup(self.f.cleanup)
        engine = self.f.engine()
        engine.deploy()
        added = "r6/config/fresh.ini"
        self.f.write_game(added, "1234567")
        model = ui_format.build_restore_preview(
            engine.restore_preview(), "Main", str(self.f.game), "Deployed",
            manifest=engine._load_deployment_data(),
        )
        row = next(row for row in self.preview_rows(model) if row["key"] == normalize_key(added))
        self.assertEqual(row["size"], 7)
        data = ReviewTableData(to_rows(model.review), mode="restore", base_counts=dict(model.restore_counts))
        index = next(i for i, item in enumerate(data.rows) if item["key"] == normalize_key(added))
        self.assertEqual(data.cell(index, 3), "7 B")

    def preview_rows(self, model):
        return [
            {field.name: getattr(row, field.name) for field in fields(row)}
            for row in model.review.rows
        ]

    def test_restore_dialog_source_keeps_empty_message_and_mode_param(self):
        source = (PLUGIN_DIR / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn('self.mode == "restore"', source)
        self.assertIn("No exceptions or conflicts found. Ready to restore game root to Clean.", source)


class RestoreResolutionEngineTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_restore_sweeps_red4ext_and_cet_logs_so_next_deploy_succeeds(self):
        engine = self.f.engine()
        engine.deploy()
        logs = (
            "red4ext/logs/red4ext.log",
            "bin/x64/plugins/cyber_engine_tweaks/logs/cyber_engine_tweaks.log",
        )
        for rel in logs:
            self.f.write_game(rel, "runtime log")

        restored = engine.restore()

        self.assertEqual(restored["state"], "Clean")
        for rel in logs:
            self.assertFalse((self.f.game / rel).exists(), rel)
            self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), "runtime log")
        self.assertEqual(self.f.engine().deploy()["state"], "Deployed")
        self.assertFalse((self.f.game / "red4ext/logs").exists())
        self.assertFalse((self.f.game / "bin/x64/plugins/cyber_engine_tweaks/logs").exists())

    def test_deploy_over_existing_deployment_leaves_filtered_noise_in_game_root(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/logs/run.log", "runtime log")

        engine.deploy()

        self.assertEqual((self.f.game / "r6/logs/run.log").read_text(encoding="utf-8"), "runtime log")
        self.assertFalse((self.f.overwrite / "r6/logs/run.log").exists())
        engine.restore()
        self.assertFalse((self.f.game / "r6/logs/run.log").exists())
        self.assertEqual((self.f.overwrite / "r6/logs/run.log").read_text(encoding="utf-8"), "runtime log")

    def test_ui_ignore_resolution_leaves_unmanaged_file_and_keeps_invariants(self):
        engine = self.f.engine()
        engine.deploy()
        untracked_rel = "r6/config/newfile.ini"
        noise_rel = "r6/logs/runtime.log"
        self.f.write_game(untracked_rel, "user new file")
        self.f.write_game(noise_rel, "runtime log")
        plan = engine.restore_preview()
        self.assertIn(normalize_key(untracked_rel), [normalize_key(k) for k in plan["planned_capture"]])
        self.assertIn(noise_rel, [str(p).lower() for p in plan["planned_capture"]])
        self.assertEqual(plan["ignored_noise"], [])
        self.assertEqual(plan["protected_basegame_deletions"], 0)

        model = ui_format.build_restore_preview(
            plan, "Main", str(self.f.game), "Deployed", manifest=engine._load_deployment_data()
        )
        data = ReviewTableData(to_rows(model.review), mode="restore", base_counts=dict(model.restore_counts))
        key = normalize_key(untracked_rel)
        self.assertTrue(data.state.click(key, "ignore"))
        resolutions = data.state.apply_resolutions()
        result = engine.restore(resolutions=resolutions)
        self.assertFalse(result["relink_after_capture"])
        self.assertEqual(result["protected_basegame_deletions"], 0)
        self.assertTrue((self.f.game / untracked_rel).is_file())
        self.assertFalse((self.f.game / noise_rel).exists())
        self.assertEqual((self.f.overwrite / noise_rel).read_text(encoding="utf-8"), "runtime log")

    def test_ui_clean_resolution_removes_noise_only(self):
        engine = self.f.engine()
        engine.deploy()
        noise_rel = "r6/logs/runtime.log"
        self.f.write_game(noise_rel, "runtime log")
        plan = engine.restore_preview()
        model = ui_format.build_restore_preview(
            plan, "Main", str(self.f.game), "Deployed", manifest=engine._load_deployment_data()
        )
        data = ReviewTableData(to_rows(model.review), mode="restore", base_counts=dict(model.restore_counts))
        noise_key = normalize_key(noise_rel)
        self.assertTrue(data.state.click(noise_key, "delete"))
        result = engine.restore(resolutions=data.state.apply_resolutions())
        self.assertFalse(result["relink_after_capture"])
        self.assertEqual(result["protected_basegame_deletions"], 0)
        self.assertGreaterEqual(result["deleted_unmanaged"], 1)
        self.assertFalse((self.f.game / noise_rel).exists())
        self.assertFalse((self.f.overwrite / noise_rel).exists())


if __name__ == "__main__":
    unittest.main()
