"""Clean baseline snapshot and runtime sweep tests."""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from model.engines.path_utils import is_same_file  # noqa: E402
from model.engines.auto_deploy import AutoDeployCoordinator  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def baseline_path(self):
        return self.f.state / "clean_baseline.json"

    def read_baseline(self):
        return json.loads(self.baseline_path().read_text(encoding="utf-8"))

    def test_first_deploy_captures_baseline_once(self):
        engine = self.f.engine()
        engine.deploy()
        path = self.baseline_path()
        self.assertTrue(path.is_file())
        data = self.read_baseline()
        self.assertIn("bin/x64/cyberpunk2077.exe", data["files"])
        self.assertIn("bin/", data["dirs"])
        self.assertNotIn("archive/pc/mod/a.archive", data["files"])
        self.assertIn("size", data["exeFingerprint"])
        self.assertIn("mtimeNs", data["exeFingerprint"])
        before = path.read_bytes()
        engine.reconcile()
        engine.deploy()
        self.assertEqual(path.read_bytes(), before)

    def test_existing_manifest_without_baseline_never_auto_snapshots(self):
        engine = self.f.engine()
        engine.deploy()
        self.baseline_path().unlink()
        result = engine.deploy()
        self.assertFalse(self.baseline_path().exists())
        self.assertTrue(result.get("baselineMissing"))
        engine.reconcile()
        self.assertFalse(self.baseline_path().exists())

    def test_refresh_baseline_blocked_while_deployed_then_works_clean(self):
        engine = self.f.engine()
        engine.deploy()
        with self.assertRaises(RuntimeError):
            engine.refresh_baseline()
        engine.restore()
        result = engine.refresh_baseline()
        self.assertTrue(self.baseline_path().is_file())
        self.assertGreater(result["files"], 0)

    def test_restore_moves_logs_dumps_and_configs_to_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        runtime = {
            "r6/logs/run.log": "log",
            "bin/x64/crash.dmp": "dump",
            "r6/config/runtime.txt": "config",
            "red4ext/logs/runtime.txt": "red4ext log",
        }
        for rel, text in runtime.items():
            self.f.write_game(rel, text)
        result = engine.restore()
        self.assertEqual(result.get("sweep_skipped"), None)
        for rel, text in runtime.items():
            self.assertFalse((self.f.game / rel).exists(), rel)
            self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), text)
        self.assertGreaterEqual(result["harvested"], len(runtime))

    def test_restore_keeps_baseline_dirs_and_prunes_runtime_dirs(self):
        vanilla_dir = self.f.game / "VanillaEmpty"
        vanilla_dir.mkdir(parents=True, exist_ok=True)
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/runtime_only/file.log", "x")
        engine.restore()
        self.assertTrue(vanilla_dir.is_dir())
        self.assertFalse((self.f.game / "r6/runtime_only").exists())
        self.assertTrue((self.f.overwrite / "r6/runtime_only/file.log").is_file())

    def test_exit_sweep_captures_to_overwrite_links_back_and_updates_manifest(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/logs/run.log", "log")
        self.f.write_game("r6/config/gen.txt", "gen")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 2)
        manifest = engine.read_manifest()
        for rel in ("r6/logs/run.log", "r6/config/gen.txt"):
            game_file = self.f.game / rel
            over_file = self.f.overwrite / rel
            self.assertTrue(game_file.is_file(), rel)
            self.assertTrue(over_file.is_file(), rel)
            self.assertTrue(is_same_file(game_file, over_file), rel)
            entry = manifest["entries"][rel.lower()]
            self.assertEqual(entry["mod"], "Overwrite")
            self.assertEqual(Path(entry["source"]), over_file)
        self.assertEqual(engine.status()["state"], "Deployed")
        engine.restore()
        self.assertFalse((self.f.game / "r6/logs/run.log").exists())
        self.assertTrue((self.f.overwrite / "r6/logs/run.log").is_file())
        self.assertTrue(self.baseline_path().is_file())

    def test_exit_sweep_gate_and_stale_baseline(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/logs/run.log", "log")
        with mock.patch.object(engine, "_running", return_value=["Cyberpunk2077.exe"]):
            result = engine.sweep_runtime_files()
        self.assertEqual(result["skipped"], "process-running")
        self.assertTrue((self.f.game / "r6/logs/run.log").exists())
        self.assertFalse((self.f.overwrite / "r6/logs/run.log").exists())

        exe = self.f.game / "bin/x64/Cyberpunk2077.exe"
        exe.write_text("exe changed size", encoding="utf-8")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["skipped"], "baseline-stale")
        self.assertTrue((self.f.game / "r6/logs/run.log").exists())

    def test_restore_skips_sweep_when_baseline_stale_or_missing(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/logs/run.log", "log")
        exe = self.f.game / "bin/x64/Cyberpunk2077.exe"
        exe.write_text("patch changed exe", encoding="utf-8")
        result = engine.restore()
        self.assertTrue(result.get("sweep_skipped"))
        self.assertTrue((self.f.game / "r6/logs/run.log").is_file())
        self.assertFalse((self.f.overwrite / "r6/logs/run.log").exists())

        engine = self.f.engine()
        engine.deploy()
        self.baseline_path().unlink()
        self.f.write_game("r6/logs/missing-baseline.log", "log")
        result = engine.restore()
        self.assertTrue(result.get("sweep_skipped"))
        self.assertTrue((self.f.game / "r6/logs/missing-baseline.log").is_file())

    def test_broken_hardlink_target_is_captured_to_overwrite_on_restore(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        tmp = target.with_name("atomic.tmp")
        tmp.write_text("replacement", encoding="utf-8")
        os.replace(tmp, target)
        result = engine.restore()
        self.assertIn(RCF_KEY, result["captured_runtime"])
        self.assertFalse(target.exists())
        self.assertEqual((self.f.overwrite / RCF_REL).read_text(encoding="utf-8"), "replacement")

    def test_overwrite_collision_never_clobbers_existing(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write(self.f.overwrite / "r6/conflict.txt", "existing")
        self.f.write_game("r6/conflict.txt", "incoming")
        result = engine.restore()
        self.assertEqual((self.f.overwrite / "r6/conflict.txt").read_text(encoding="utf-8"), "existing")
        conflicts = result["overwrite_conflicts"]
        self.assertIn("r6/conflict.txt", conflicts)
        recovered = list((self.f.state / "reports").glob("overwrite-conflicts-*/r6/conflict.txt"))
        self.assertTrue(recovered)
        self.assertEqual(recovered[0].read_text(encoding="utf-8"), "incoming")
        self.assertFalse((self.f.game / "r6/conflict.txt").exists())

    def test_exit_sweep_collision_never_clobbers_existing(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write(self.f.overwrite / "r6/conflict.txt", "existing")
        self.f.write_game("r6/conflict.txt", "incoming")
        result = engine.sweep_runtime_files()
        self.assertEqual((self.f.overwrite / "r6/conflict.txt").read_text(encoding="utf-8"), "existing")
        self.assertIn("r6/conflict.txt", result["conflicts"])
        conflicts = list((self.f.state / "reports").glob("overwrite-conflicts-*/r6/conflict.txt"))
        self.assertTrue(conflicts)
        self.assertEqual(conflicts[0].read_text(encoding="utf-8"), "incoming")
        self.assertFalse((self.f.game / "r6/conflict.txt").exists())

    def test_manual_overwrite_delete_then_redeploy_unlinks_game_copy(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/logs/runtime.log", "log")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 1)
        (self.f.overwrite / "r6/logs/runtime.log").unlink()
        self.assertTrue((self.f.game / "r6/logs/runtime.log").is_file())
        result = engine.reconcile(["r6/logs/runtime.log"])
        self.assertEqual(result["removes"], 1)
        self.assertFalse((self.f.game / "r6/logs/runtime.log").exists())
        self.assertNotIn("r6/logs/runtime.log", engine.read_manifest()["entries"])

    def test_restore_samefile_removes_redundant_game_link_and_keeps_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        game_file = self.f.game / "r6/same.txt"
        over_file = self.f.overwrite / "r6/same.txt"
        self.f.write_game("r6/same.txt", "same")
        over_file.parent.mkdir(parents=True, exist_ok=True)
        os.link(game_file, over_file)
        result = engine.restore()
        self.assertIn("r6/same.txt", result["samefile_removed"])
        self.assertNotIn("r6/same.txt", result["samefile_skipped"])
        self.assertFalse(game_file.exists())
        self.assertTrue(over_file.is_file())
        self.assertEqual(over_file.read_text(encoding="utf-8"), "same")

    def test_samefile_collision_skips_without_destroying_links(self):
        engine = self.f.engine()
        engine.deploy()
        game_file = self.f.game / "r6/same.txt"
        over_file = self.f.overwrite / "r6/same.txt"
        self.f.write_game("r6/same.txt", "same")
        over_file.parent.mkdir(parents=True, exist_ok=True)
        os.link(game_file, over_file)
        result = engine.sweep_runtime_files()
        self.assertIn("r6/same.txt", result["samefile"])
        self.assertTrue(game_file.is_file())
        self.assertTrue(over_file.is_file())
        self.assertTrue(is_same_file(game_file, over_file))
        self.assertIn("r6/same.txt", engine.read_manifest()["entries"])

    def test_exit_sweep_partial_failure_persists_successes_and_marks_dirty(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/logs/a.log", "a")
        self.f.write_game("r6/logs/b.log", "b")
        real_place = engine._place_entry
        calls = {"n": 0}

        def flaky_place(info):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("locked")
            return real_place(info)

        with mock.patch.object(engine, "_place_entry", side_effect=flaky_place):
            result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 1)
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["state"], "Dirty")
        self.assertEqual(engine.status()["state"], "Dirty")
        failed = self.f.game / "r6/logs/a.log"
        self.assertTrue(failed.is_file())
        self.assertFalse((self.f.overwrite / "r6/logs/a.log").exists())
        captured = self.f.game / "r6/logs/b.log"
        self.assertTrue(captured.is_file())
        self.assertTrue((self.f.overwrite / "r6/logs/b.log").is_file())
        manifest = engine.read_manifest()
        self.assertIn("r6/logs/b.log", manifest["entries"])
        self.assertNotIn("r6/logs/a.log", manifest["entries"])

    def test_auto_deploy_suppression_blocks_captured_keys(self):
        engine = self.f.engine()
        engine.deploy()
        coord = AutoDeployCoordinator(engine, enable_watcher=False, stability_wait=0.0,
                                      process_checker=lambda: [], stability_checker=lambda path: True)
        coord.suppress_keys(["r6/config/runtime.txt"])
        coord.handle_events(["ModA/r6/config/runtime.txt"])
        self.assertEqual(coord.pending_count, 0)
        coord.clear_suppressed()
        coord.handle_events(["ModA/r6/config/runtime.txt"])
        self.assertEqual(coord.pending_count, 1)


if __name__ == "__main__":
    unittest.main()
