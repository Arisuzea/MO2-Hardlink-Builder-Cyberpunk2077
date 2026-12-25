"""Shared table Clean-up Baseline preview and action-map tests (Stage 2)."""

import unittest

from tests.test_phase1 import Fixture

class CleanupUiTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def clean_engine(self):
        engine = self.f.engine()
        engine.deploy()
        engine.restore()
        return engine

    def preview_rows(self, model):
        return [
            {
                "key": row.key, "path": row.path, "mod": row.mod, "owner": row.mod,
                "status": row.status, "size": row.size, "reason": row.reason,
                "informational": row.status == "verify",
            }
            for row in model.review.rows
        ]

    def test_cleanup_preview_defaults_keep_and_move_then_cleanup_applies(self):
        from controller.review_state import ReviewState
        from controller.ui_format import build_cleanup_preview
        from model.engines.deploy_engine import load_kept_keys

        engine = self.clean_engine()
        kept_rel = "r6/config/kept.txt"
        junk_rel = "r6/config/junk.txt"
        self.f.write_game(kept_rel, "kept-value")
        self.assertEqual(engine.cleanup({kept_rel: "keep"})["kept"], [kept_rel])
        self.f.write_game(junk_rel, "junk-value")

        check = engine.unclean_check()
        model = build_cleanup_preview(check, "Main", self.f.game, "Clean")
        self.assertEqual(model.mode, "cleanup")
        self.assertEqual(model.confirm_label, "Clean Up")
        self.assertTrue(model.can_confirm)
        self.assertEqual([row.status for row in model.review.rows], ["unclean", "kept"])

        state = ReviewState(self.preview_rows(model), mode="cleanup")
        self.assertEqual(state.resolutions[kept_rel], "keep")
        self.assertEqual(state.resolutions[junk_rel], "move")
        actions = state.apply_resolutions()
        self.assertEqual(actions, {kept_rel: "keep", junk_rel: "move"})

        result = engine.cleanup(actions)
        self.assertEqual(result["kept"], [kept_rel])
        self.assertEqual(result["moved"], [junk_rel])
        self.assertEqual((self.f.game / kept_rel).read_text(encoding="utf-8"), "kept-value")
        self.assertEqual(
            (self.f.overwrite / junk_rel).read_text(encoding="utf-8"), "junk-value"
        )
        self.assertFalse((self.f.game / junk_rel).exists())
        self.assertIn(kept_rel, load_kept_keys(self.f.state))
        self.assertEqual(engine.unclean_check()["unclean"], [])

    def test_cleanup_preview_verify_only_does_not_confirm(self):
        from controller.ui_format import build_cleanup_preview
        from model.engines.baseline import capture_baseline, write_baseline

        engine = self.f.engine()
        self.f.write_game("r6/config/vanilla.json", "v1")
        data = capture_baseline(self.f.game, "bin/x64/Cyberpunk2077.exe")
        write_baseline(self.f.state, data)
        self.f.write_game("r6/config/vanilla.json", "v2")
        check = engine.unclean_check()
        model = build_cleanup_preview(check, "Main", self.f.game, "Clean")
        self.assertEqual([row.status for row in model.review.rows], ["verify"])
        self.assertFalse(model.can_confirm)
        self.assertTrue(any("verify" in warning.lower() for warning in model.warnings))

    def test_cleanup_stale_baseline_disables_confirm_and_result_summary(self):
        from controller.ui_format import build_cleanup_preview, build_result_summary

        check = {
            "unclean": [{"key": "r6/a.txt", "path": "r6/a.txt", "size": 3}],
            "kept": [{"key": "r6/b.txt", "path": "r6/b.txt", "size": 4}],
            "verify": [],
            "stale": "exe changed",
            "cleanupEnabled": False,
        }
        model = build_cleanup_preview(check, "Main", r"D:\Game", "Clean")
        self.assertFalse(model.can_confirm)
        self.assertIn("Baseline stale", model.warnings[0])
        summary = build_result_summary(
            "cleanup",
            {
                "moved": ["r6/a.txt"], "replaced": [], "identicalRemoved": [],
                "deleted": ["r6/c.txt"], "kept": ["r6/b.txt"], "blocked": [],
                "failures": [], "baselineRemoved": 2, "prunedDirs": 1,
            },
            profile_name="Main", game_root=r"D:\Game", state_before="Clean",
            state_after="Clean", elapsed_seconds=1.2,
        )
        self.assertEqual(summary.title, "Clean-up Baseline Complete")
        rows = dict(summary.rows)
        self.assertEqual(rows["Moved to Overwrite"], "1")
        self.assertEqual(rows["Deleted permanently"], "1")
        self.assertEqual(rows["Kept"], "1")
        self.assertEqual(rows["Baseline entries removed"], "2")
        self.assertNotIn("report", summary.details.lower())
        self.assertIn("deleted permanently", summary.subtitle.lower())

    def test_ui_integration_exposes_cleanup_dropdown_and_worker(self):
        from pathlib import Path

        plugin = Path(__file__).resolve().parents[1] / "MO2_Hardlink_Builder"
        integration = (plugin / "ui_integration.py").read_text(encoding="utf-8")
        self.assertIn('("cleanup_baseline", "Clean-up Baseline...", self.open_cleanup_baseline)', integration)
        self.assertIn('operation="cleanup"', integration)
        self.assertIn('if key in ("refresh_baseline", "cleanup_baseline"):', integration)
        self.assertIn(".cleanup(actions)", integration)
        architecture = (plugin / "UI_ARCHITECTURE.md").read_text(encoding="utf-8")
        self.assertIn("Clean-up Baseline...", architecture)
        self.assertIn("palette()", architecture)
        self.assertIn("Kept", architecture)
        dialogs = (plugin / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn("Delete is permanent and cannot be undone.", dialogs)
        self.assertIn("permanently? This cannot be undone.", dialogs)
        self.assertIn("an existing file there is replaced without a backup", dialogs)
        self.assertIn("without a separate confirmation", dialogs)
        self.assertIn("rows no longer in the scan are refused.", dialogs)
        self.assertNotIn("cleanup report", dialogs)
        ui_format = (plugin / "controller" / "ui_format.py").read_text(encoding="utf-8")
        self.assertIn("no deleted or replaced file is copied to reports.", ui_format)
        self.assertNotIn("nothing is saved to reports", ui_format)
        self.assertNotIn("cleanup report", ui_format)


if __name__ == "__main__":
    unittest.main()
