"""Restore must prune every empty non-baseline folder, including ones left by
Keep Deleted or source-removed resolutions in Redeploy.
"""

import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from controller import ui_format  # noqa: E402
from model.engines.baseline import prune_empty_dirs  # noqa: E402
from model.engines.path_utils import normalize_key  # noqa: E402
from tests.test_phase1 import Fixture, tree_dirs  # noqa: E402

MOD_REL = "r6/config/nested/deep/data.txt"
MOD_KEY = MOD_REL
NESTED_DIR = "r6/config/nested/deep"


class RestoreFolderCleanupTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def _deploy_nested(self, with_baseline_empty=True):
        self.f.write_mod("NestedMod", MOD_REL, "payload")
        if with_baseline_empty:
            (self.f.game / "VanillaEmpty").mkdir()
        before = tree_dirs(self.f.game)
        engine = self.f.engine(active=["NestedMod"])
        self.assertEqual(engine.deploy()["state"], "Deployed")
        return engine, before

    def test_keep_deleted_then_redeploy_then_restore_removes_empty_folders(self):
        engine, before = self._deploy_nested()
        (self.f.game / MOD_REL).unlink()
        preview = engine.reconcile_preview()
        row = {r["key"]: r for r in preview["external"]}[MOD_KEY]
        self.assertEqual(row["status"], "deleted_runtime")
        result = engine.reconcile(resolutions={MOD_KEY: "keep"})
        self.assertEqual(result["runtimeKept"], 1)
        self.assertTrue((self.f.game / NESTED_DIR).is_dir())  # orphaned by Redeploy

        restored = engine.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(tree_dirs(self.f.game), before)
        self.assertTrue((self.f.game / "VanillaEmpty").is_dir())
        self.assertEqual(restored["remaining_dirs"], 0)

    def test_removed_mod_source_then_redeploy_then_restore_removes_empty_folders(self):
        engine, before = self._deploy_nested()
        shutil.rmtree(self.f.mods / "NestedMod")
        reordered = self.f.engine(active=[])
        preview = reordered.reconcile_preview()
        row = {r["key"]: r for r in preview["external"]}[MOD_KEY]
        self.assertEqual(row["status"], "srcdeleted")
        result = reordered.reconcile(resolutions={MOD_KEY: "move_overwrite"})
        self.assertEqual(result["conflicts"], [])
        self.assertTrue((self.f.game / NESTED_DIR).is_dir())  # orphaned by Redeploy
        self.assertEqual(
            (self.f.overwrite / MOD_REL).read_text(encoding="utf-8"), "payload"
        )

        restored = reordered.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(tree_dirs(self.f.game), before)
        self.assertEqual(restored["remaining_dirs"], 0)

    def test_removed_mod_delete_choice_then_restore_removes_empty_folders(self):
        engine, before = self._deploy_nested()
        shutil.rmtree(self.f.mods / "NestedMod")
        reordered = self.f.engine(active=[])
        result = reordered.reconcile(resolutions={MOD_KEY: "delete"})
        self.assertEqual(result["conflicts"], [])
        self.assertFalse((self.f.game / MOD_REL).exists())
        self.assertTrue((self.f.game / NESTED_DIR).is_dir())  # orphaned by Redeploy

        restored = reordered.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(tree_dirs(self.f.game), before)

    def test_restore_after_runtime_delete_without_redeploy_removes_empty_folders(self):
        # Restore has no Keep Deleted choice for a missing target; it leaves the
        # file absent and must still prune the folders that belonged to it.
        engine, before = self._deploy_nested()
        (self.f.game / MOD_REL).unlink()
        restored = engine.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(tree_dirs(self.f.game), before)
        self.assertFalse((self.f.game / "r6").exists())

    def test_restore_keeps_nonempty_folder_and_reports_it(self):
        engine, before = self._deploy_nested(with_baseline_empty=False)
        (self.f.game / MOD_REL).unlink()
        engine.reconcile(resolutions={MOD_KEY: "keep"})
        self.f.write_game(f"{NESTED_DIR}/runtime.log", "log")
        log_rel = f"{NESTED_DIR}/runtime.log"
        restored = engine.restore(resolutions={normalize_key(log_rel): "ignore"})
        self.assertTrue((self.f.game / log_rel).is_file())
        self.assertFalse((self.f.game / MOD_REL).exists())
        self.assertGreater(restored["remaining_dirs"], 0)
        model = ui_format.build_result_summary(
            "restore", restored, 0.1, "Main", str(self.f.game), "Deployed", "Clean"
        )
        self.assertIn("Folders left in place", dict(model.rows))
        self.assertTrue(
            any("folder" in w.lower() and "remain" in w.lower() for w in model.warnings),
            model.warnings,
        )
        self.assertEqual(
            tree_dirs(self.f.game),
            sorted(before + ["r6", "r6/config", "r6/config/nested", NESTED_DIR],
                   key=lambda p: p.casefold()),
        )

    def test_restore_reports_folder_cleanup_skipped_when_baseline_missing(self):
        engine, _ = self._deploy_nested()
        (self.f.state / "clean_baseline.json").unlink()
        restored = engine.restore()
        self.assertEqual(restored.get("folder_cleanup_skipped"), "baseline-missing")
        model = ui_format.build_result_summary(
            "restore", restored, 0.1, "Main", str(self.f.game), "Deployed", "Clean"
        )
        self.assertTrue(
            any("folder cleanup" in w.lower() and "skipped" in w.lower()
                for w in model.warnings),
            model.warnings,
        )

    def test_restore_reports_folder_cleanup_skipped_when_baseline_stale(self):
        engine, _ = self._deploy_nested()
        (self.f.game / "bin/x64/Cyberpunk2077.exe").write_text("patched", encoding="utf-8")
        restored = engine.restore()
        self.assertEqual(restored.get("folder_cleanup_skipped"), "baseline-stale")
        model = ui_format.build_result_summary(
            "restore", restored, 0.1, "Main", str(self.f.game), "Deployed", "Clean"
        )
        self.assertTrue(
            any("folder cleanup" in w.lower() and "skipped" in w.lower()
                for w in model.warnings),
            model.warnings,
        )

    def test_prune_empty_dirs_never_removes_linked_folder(self):
        linked = self.f.game / "LinkedFolder"
        linked.mkdir()
        with mock.patch(
            "model.engines.baseline.is_link_or_junction",
            side_effect=lambda path: Path(path).name == "LinkedFolder",
        ):
            removed = prune_empty_dirs(self.f.game, ["LinkedFolder"], [])
        self.assertEqual(removed, 0)
        self.assertTrue(linked.is_dir())


if __name__ == "__main__":
    unittest.main()
