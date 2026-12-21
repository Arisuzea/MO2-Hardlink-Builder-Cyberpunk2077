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

    def test_restore_ignores_noise_and_moves_runtime_configs_to_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        noise = {
            "r6/logs/run.log": "log",
            "bin/x64/crash.dmp": "dump",
            "red4ext/logs/runtime.txt": "red4ext log",
            "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3-journal": "journal",
        }
        runtime = {
            "r6/config/runtime.txt": "config",
            "r6/storages/RedscriptConfigFramework/Runtime.json": "state",
        }
        for rel, text in {**noise, **runtime}.items():
            self.f.write_game(rel, text)
        result = engine.restore()
        self.assertEqual(result.get("sweep_skipped"), None)
        for rel, text in runtime.items():
            self.assertFalse((self.f.game / rel).exists(), rel)
            self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), text)
        for rel, text in noise.items():
            self.assertEqual((self.f.game / rel).read_text(encoding="utf-8"), text, rel)
            self.assertFalse((self.f.overwrite / rel).exists(), rel)
        self.assertGreaterEqual(result["harvested"], len(runtime))

    def test_baseline_capture_ignores_noise_files(self):
        self.f.write_game("r6/logs/pre-existing.log", "log")
        self.f.write_game("r6/config/vanilla.txt", "vanilla")
        engine = self.f.engine()
        engine.deploy()
        baseline = self.read_baseline()
        self.assertIn("r6/config/vanilla.txt", baseline["files"])
        self.assertNotIn("r6/logs/pre-existing.log", baseline["files"])

    def test_restore_keeps_baseline_dirs_and_prunes_runtime_dirs(self):
        vanilla_dir = self.f.game / "VanillaEmpty"
        vanilla_dir.mkdir(parents=True, exist_ok=True)
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/runtime_only/file.txt", "x")
        engine.restore()
        self.assertTrue(vanilla_dir.is_dir())
        self.assertFalse((self.f.game / "r6/runtime_only").exists())
        self.assertTrue((self.f.overwrite / "r6/runtime_only/file.txt").is_file())

    def test_exit_sweep_ignores_noise_files_untouched_in_game_root(self):
        engine = self.f.engine()
        engine.deploy()
        noise = {
            "r6/logs/run.log": "log",
            "bin/x64/crash.dmp": "dump",
            "bin/x64/plugins/advancedcrashreporter/reports/report.txt": "report",
            "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3-wal": "wal",
            "r6/config/scratch.tmp": "tmp",
        }
        for rel, text in noise.items():
            self.f.write_game(rel, text)
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 0)
        self.assertEqual(result["conflicts"], [])
        manifest = engine.read_manifest()
        for rel, text in noise.items():
            self.assertEqual((self.f.game / rel).read_text(encoding="utf-8"), text, rel)
            self.assertFalse((self.f.overwrite / rel).exists(), rel)
            self.assertNotIn(rel.lower(), manifest["entries"])

    def test_exit_sweep_captures_to_overwrite_links_back_and_updates_manifest(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/config/gen.txt", "gen")
        self.f.write_game("r6/config/gen2.txt", "gen2")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 2)
        manifest = engine.read_manifest()
        for rel in ("r6/config/gen.txt", "r6/config/gen2.txt"):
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
        self.assertFalse((self.f.game / "r6/config/gen.txt").exists())
        self.assertTrue((self.f.overwrite / "r6/config/gen.txt").is_file())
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
        self.f.write_game("r6/config/runtime.txt", "runtime")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 1)
        (self.f.overwrite / "r6/config/runtime.txt").unlink()
        self.assertTrue((self.f.game / "r6/config/runtime.txt").is_file())
        self.assertFalse((self.f.overwrite / "r6/config/runtime.txt").exists())
        rows = engine.reconcile_preview(["r6/config/runtime.txt"])["external"]
        self.assertEqual(rows[0]["status"], "srcdeleted")
        result = engine.reconcile(
            ["r6/config/runtime.txt"], resolutions={"r6/config/runtime.txt": "move_overwrite"}
        )
        self.assertEqual(result["removes"], 1)
        self.assertFalse((self.f.game / "r6/config/runtime.txt").exists())
        self.assertEqual((self.f.overwrite / "r6/config/runtime.txt").read_text(encoding="utf-8"), "runtime")
        self.assertNotIn("r6/config/runtime.txt", engine.read_manifest()["entries"])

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
        self.f.write_game("r6/config/a.txt", "a")
        self.f.write_game("r6/config/b.txt", "b")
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
        failed = self.f.game / "r6/config/a.txt"
        self.assertTrue(failed.is_file())
        self.assertFalse((self.f.overwrite / "r6/config/a.txt").exists())
        captured = self.f.game / "r6/config/b.txt"
        self.assertTrue(captured.is_file())
        self.assertTrue((self.f.overwrite / "r6/config/b.txt").is_file())
        manifest = engine.read_manifest()
        self.assertIn("r6/config/b.txt", manifest["entries"])
        self.assertNotIn("r6/config/a.txt", manifest["entries"])

    def test_baseline_capture_excludes_ephemeral_and_rotated_logs(self):
        ephemeral = {
            "red4ext/plugins/redscope/redscope-internal.log.1": "rotated",
            "r6/logs/run.log.2": "rotated log",
            "bin/x64/plugins/AdvancedCrashReporter/reports/report.txt": "report",
            "red4ext/plugins/redscope/crashes/crash.dmp": "dump",
            "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3-wal": "wal",
            "r6/config/scratch.tmp": "tmp",
        }
        for rel, text in ephemeral.items():
            self.f.write_game(rel, text)
        self.f.write_game("r6/config/vanilla.json", "{}")
        engine = self.f.engine()
        engine.deploy()
        baseline = self.read_baseline()
        self.assertEqual(baseline["schemaVersion"], 2)
        self.assertTrue(baseline["filterHash"])
        self.assertEqual(baseline["filterVersion"], "2")
        self.assertTrue(baseline["ephemeralRules"])
        self.assertIn("bin/x64/cyberpunk2077.exe", baseline["protectedRules"])
        self.assertIn("r6/config/vanilla.json", baseline["files"])
        for rel in ephemeral:
            self.assertNotIn(rel, baseline["files"])

    def test_refresh_baseline_refuses_when_dirty_or_linked(self):
        engine = self.f.engine()
        engine.deploy()
        with self.assertRaises(RuntimeError):
            engine.refresh_baseline()
        engine.restore()
        game_file = self.f.game / "bin/x64/linked.dll"
        mod_file = self.f.mods / "ModA/bin/x64/linked.dll"
        self.f.write_game("bin/x64/linked.dll", "linked")
        mod_file.parent.mkdir(parents=True, exist_ok=True)
        os.link(game_file, mod_file)
        before = self.baseline_path().read_bytes()
        with self.assertRaises(RuntimeError):
            engine.refresh_baseline()
        self.assertEqual(self.baseline_path().read_bytes(), before)
        os.unlink(game_file)
        os.unlink(mod_file)
        result = engine.refresh_baseline()
        self.assertEqual(result["skippedLinked"], [])

    def test_refresh_baseline_refuses_known_runtime_artifacts(self):
        engine = self.f.engine()
        engine.deploy()
        engine.restore()
        self.f.write_game("r6/storages/RedscriptConfigFramework/combatevolved.cached.json", "{}")
        self.f.write_game("red4ext/plugins/redscope/redscope-internal.log.1", "log")
        with self.assertRaises(RuntimeError) as ctx:
            engine.refresh_baseline()
        self.assertIn("combatevolved.cached.json", str(ctx.exception))
        self.f.write_game("r6/storages/RedscriptConfigFramework/combatevolved.cached.json", "")
        (self.f.game / "r6/storages/RedscriptConfigFramework/combatevolved.cached.json").unlink()
        self.f.write_game("r6/storages/RedscriptConfigFramework/combatevolved.cached.json", "{}")
        # The rotated redscope log is excluded by the filter, but the cached JSON must be removed.
        with self.assertRaises(RuntimeError):
            engine.refresh_baseline()
        (self.f.game / "r6/storages/RedscriptConfigFramework/combatevolved.cached.json").unlink()
        result = engine.refresh_baseline()
        self.assertGreater(result["files"], 0)

    def test_stale_baseline_blocks_protected_unlink(self):
        engine = self.f.engine()
        engine.deploy()
        exe = self.f.game / "bin/x64/Cyberpunk2077.exe"
        original = exe.read_bytes()
        exe.write_bytes(original + b"-patched")
        self.f.write_game("r6/config/after-patch.json", "{}")
        result = engine.restore()
        self.assertEqual(result.get("sweep_skipped"), "baseline-stale")
        self.assertEqual(exe.read_bytes(), original + b"-patched")
        self.assertTrue((self.f.game / "r6/config/after-patch.json").is_file())
        self.assertFalse((self.f.overwrite / "r6/config/after-patch.json").exists())

if __name__ == "__main__":
    unittest.main()
