"""Unclean-baseline check and cleanup(actions) tests (Stage 1)."""

import json
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture, tree_hash  # noqa: E402

MOD_ONLY = (
    "archive/pc/mod/leftover.archive",
    "mods/leftover.bin",
    "red4ext/plugins/Test/plugin.dll",
    "r6/scripts/leftover.reds",
    "r6/tweaks/leftover.yaml",
    "bin/x64/plugins/leftover.dll",
    "bin/x64/version.dll",
    "bin/x64/winmm.dll",
)


class UncleanBaselineTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def clean_engine(self):
        engine = self.f.engine()
        engine.deploy()
        engine.restore()
        return engine

    def read_baseline(self):
        return json.loads((self.f.state / "clean_baseline.json").read_text(encoding="utf-8"))

    def write_dirty_baseline(self, extra_files):
        """Simulate an old build whose first Deploy captured leftovers as vanilla."""
        from model.engines.baseline import capture_baseline, write_baseline
        from model.engines.path_utils import normalize_key
        for rel in extra_files:
            self.f.write_game(rel, f"leftover:{rel}")
        data = capture_baseline(self.f.game, "bin/x64/Cyberpunk2077.exe")
        for rel in extra_files:
            key = normalize_key(rel)
            st = (self.f.game / rel).stat()
            data["files"][key] = {"size": st.st_size, "mtimeNs": st.st_mtime_ns}
            parts = key.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                data["dirs"].append("/".join(parts[:i]) + "/")
        data["dirs"] = sorted(set(data["dirs"]))
        write_baseline(self.f.state, data)
        return data

    def test_missing_baseline_checks_only_mod_only_locations(self):
        engine = self.f.engine()
        self.f.write_game("r6/config/vanilla.json", "{}")
        self.f.write_game("mods/old/leftover.dll", "left")
        check = engine.unclean_check()
        self.assertFalse(check["baselinePresent"])
        self.assertIsNone(check["stale"])
        self.assertTrue(check["cleanupEnabled"])
        self.assertEqual([row["key"] for row in check["unclean"]], ["mods/old/leftover.dll"])
        self.assertFalse(check["unclean"][0]["inBaseline"])
        self.assertEqual(check["verify"], [])
        self.assertFalse(self.f.state.exists())

    def test_check_flags_untracked_and_ignores_noise(self):
        engine = self.clean_engine()
        self.f.write_game("r6/config/leftover.json", "x")
        self.f.write_game("r6/logs/game.log", "noise")
        before = tree_hash(self.f.game)
        baseline_before = (self.f.state / "clean_baseline.json").read_bytes()
        check = engine.unclean_check()
        self.assertTrue(check["cleanupEnabled"])
        self.assertIsNone(check["stale"])
        self.assertEqual([row["key"] for row in check["unclean"]], ["r6/config/leftover.json"])
        row = check["unclean"][0]
        self.assertEqual(row["path"], "r6/config/leftover.json")
        self.assertEqual(row["reason"], "untracked")
        self.assertFalse(row["modOnly"])
        self.assertFalse(row["inBaseline"])
        self.assertEqual(row["size"], 1)
        self.assertEqual(check["verify"], [])
        self.assertEqual(tree_hash(self.f.game), before)
        self.assertEqual((self.f.state / "clean_baseline.json").read_bytes(), baseline_before)

    def test_mod_only_locations_are_unclean_even_when_baseline_lists_them(self):
        engine = self.clean_engine()
        self.write_dirty_baseline(MOD_ONLY)
        check = engine.unclean_check()
        self.assertIsNone(check["stale"])
        self.assertTrue(check["cleanupEnabled"])
        by_key = {row["key"]: row for row in check["unclean"]}
        expected = {key.lower() for key in MOD_ONLY}
        self.assertEqual(set(by_key), expected)
        for key in expected:
            self.assertEqual(by_key[key]["reason"], "modOnly")
            self.assertTrue(by_key[key]["modOnly"])
            self.assertTrue(by_key[key]["inBaseline"])
        self.assertEqual(check["verify"], [])

    def test_changed_missing_and_protected_files_are_report_only(self):
        self.f.write_game("r6/config/vanilla.json", "v1")
        self.f.write_game("bin/x64/vanilla.dll", "vdll")
        self.f.write_game("archive/pc/content/base.archive", "base")
        engine = self.clean_engine()
        self.f.write_game("r6/config/vanilla.json", "v2-changed")
        (self.f.game / "bin/x64/vanilla.dll").unlink()
        self.f.write_game("archive/pc/content/leftover.archive", "left")
        self.f.write_game("r6/config/untracked.txt", "left")
        check = engine.unclean_check()
        verify = {row["key"]: row["reason"] for row in check["verify"]}
        self.assertEqual(verify["r6/config/vanilla.json"], "changed")
        self.assertEqual(verify["bin/x64/vanilla.dll"], "missing")
        self.assertEqual(verify["archive/pc/content/leftover.archive"], "protected")
        self.assertEqual([row["key"] for row in check["unclean"]], ["r6/config/untracked.txt"])

    def test_cleanup_blocks_protected_and_vanilla_paths(self):
        self.f.write_game("archive/pc/content/base.archive", "base")
        self.f.write_game("r6/config/vanilla.json", "v")
        engine = self.clean_engine()
        self.f.write_game("archive/pc/content/leftover.archive", "left")
        self.f.write_game("r6/config/untracked.json", "left")
        blocked = (
            "bin/x64/Cyberpunk2077.exe",
            "archive/pc/content/base.archive",
            "archive/pc/content/leftover.archive",
            "r6/config/vanilla.json",
        )
        before = {rel: (self.f.game / rel).read_bytes() for rel in blocked}
        baseline_before = (self.f.state / "clean_baseline.json").read_bytes()
        result = engine.cleanup({rel: "delete" for rel in blocked})
        self.assertEqual(result["deleted"], [])
        self.assertEqual(set(result["blocked"]), {rel.lower() for rel in blocked})
        self.assertEqual(result["baselineRemoved"], 0)
        for rel, content in before.items():
            self.assertEqual((self.f.game / rel).read_bytes(), content)
        self.assertEqual((self.f.state / "clean_baseline.json").read_bytes(), baseline_before)
        ok = engine.cleanup({"r6/config/untracked.json": "delete"})
        self.assertEqual(ok["deleted"], ["r6/config/untracked.json"])

    def test_cleanup_action_validation_and_clean_state_requirement(self):
        engine = self.clean_engine()
        self.f.write_game("r6/config/x.txt", "x")
        with self.assertRaises(ValueError):
            engine.cleanup({"r6/config/x.txt": "burn"})
        engine.cleanup({"r6/config/x.txt": "delete"})
        deployed = self.f.engine()
        deployed.deploy()
        with self.assertRaises(RuntimeError):
            deployed.cleanup({})
        check = deployed.unclean_check()
        self.assertFalse(check["cleanupEnabled"])
        self.assertEqual(check["unclean"], [])

    def test_cleanup_moves_to_overwrite_and_prunes_empty_dirs(self):
        engine = self.clean_engine()
        rel = "r6/runtime_only/file.txt"
        self.f.write_game(rel, "runtime")
        result = engine.cleanup({rel: "move"})
        self.assertEqual(result["moved"], [rel])
        self.assertIsNone(result["reportDir"])
        self.assertGreaterEqual(result["prunedDirs"], 1)
        self.assertFalse((self.f.game / rel).exists())
        self.assertFalse((self.f.game / "r6/runtime_only").exists())
        self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), "runtime")

    def test_cleanup_removes_game_copy_when_overwrite_identical(self):
        engine = self.clean_engine()
        rel = "r6/config/same.txt"
        self.f.write_game(rel, "same")
        self.f.write(self.f.overwrite / rel, "same")
        result = engine.cleanup({rel: "move"})
        self.assertEqual(result["identicalRemoved"], [rel])
        self.assertEqual(result["moved"], [])
        self.assertIsNone(result["reportDir"])
        self.assertFalse((self.f.game / rel).exists())
        self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), "same")

    def test_cleanup_replaces_different_overwrite_and_saves_old(self):
        engine = self.clean_engine()
        rel = "r6/config/conflict.txt"
        self.f.write_game(rel, "new-leftover")
        self.f.write(self.f.overwrite / rel, "old-overwrite")
        result = engine.cleanup({rel: "move"})
        self.assertEqual(result["replaced"], [rel])
        self.assertIsNotNone(result["reportDir"])
        self.assertFalse((self.f.game / rel).exists())
        self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), "new-leftover")
        saved = self.f.state / result["reportDir"] / "replaced" / rel
        self.assertEqual(saved.read_text(encoding="utf-8"), "old-overwrite")

    def test_cleanup_delete_saves_copy_under_reports(self):
        engine = self.clean_engine()
        rel = "archive/pc/mod/old.archive"
        self.f.write_game(rel, "old-archive")
        result = engine.cleanup({rel: "delete"})
        self.assertEqual(result["deleted"], [rel])
        self.assertIsNotNone(result["reportDir"])
        self.assertFalse((self.f.game / rel).exists())
        self.assertFalse((self.f.game / "archive/pc/mod").exists())
        saved = self.f.state / result["reportDir"] / "deleted" / rel
        self.assertEqual(saved.read_text(encoding="utf-8"), "old-archive")

    def test_cleanup_keep_leaves_file_alone(self):
        engine = self.clean_engine()
        rel = "r6/config/kept.txt"
        self.f.write_game(rel, "keep")
        before = tree_hash(self.f.game)
        result = engine.cleanup({rel: "keep"})
        self.assertEqual(result["kept"], [rel])
        self.assertEqual(result["moved"] + result["deleted"], [])
        self.assertEqual(result["baselineRemoved"], 0)
        self.assertEqual(tree_hash(self.f.game), before)
        self.assertIn(rel, json.loads((self.f.state / "kept_files.json").read_text())["files"])
        check = engine.unclean_check()
        self.assertEqual(check["unclean"], [])
        self.assertEqual([row["key"] for row in check["kept"]], [rel])
        self.assertEqual(check["kept"][0]["reason"], "kept")

    def test_kept_file_stops_blocking_survives_deploy_restore_and_stays_out_of_baseline(self):
        engine = self.clean_engine()
        rel = "archive/pc/mod/keep.bin"
        self.write_dirty_baseline([rel])
        dirty = self.read_baseline()
        self.assertIn(rel, dirty["files"])
        self.assertIn("archive/pc/mod/", dirty["dirs"])
        result = engine.cleanup({rel: "keep"})
        self.assertEqual(result["kept"], [rel])
        self.assertEqual(result["baselineRemoved"], 1)
        self.assertTrue((self.f.game / rel).is_file())
        baseline = self.read_baseline()
        self.assertNotIn(rel, baseline["files"])
        self.assertNotIn("archive/pc/mod/", baseline["dirs"])
        check = engine.unclean_check()
        self.assertEqual(check["unclean"], [])
        self.assertEqual([row["key"] for row in check["kept"]], [rel])
        self.assertEqual(engine.dry_run()["blockers"], [])
        engine.deploy()
        self.assertEqual((self.f.game / rel).read_text(encoding="utf-8"), f"leftover:{rel}")
        self.assertNotIn(rel, engine.unmanaged_preview())
        engine.restore()
        self.assertEqual((self.f.game / rel).read_text(encoding="utf-8"), f"leftover:{rel}")
        self.assertFalse((self.f.overwrite / rel).exists())
        refreshed = engine.refresh_baseline()
        self.assertNotIn(rel, self.read_baseline()["files"])
        self.assertGreater(refreshed["files"], 0)
        self.assertEqual([row["key"] for row in engine.unclean_check()["kept"]], [rel])

    def test_enabled_mod_at_kept_path_survives_deploy_and_restore(self):
        engine = self.clean_engine()
        rel = "r6/config/shared.txt"
        self.f.write_game(rel, "kept-original")
        engine.cleanup({rel: "keep"})
        self.f.write_mod("ModB", rel, "from-mod")
        source = self.f.mods / "ModB" / rel
        source_before = source.read_bytes()
        engine.deploy()
        result = engine.restore()
        self.assertEqual(result["state"], "Clean")
        self.assertEqual((self.f.game / rel).read_text(encoding="utf-8"), "kept-original")
        self.assertEqual(source.read_bytes(), source_before)
        self.assertEqual([row["key"] for row in engine.unclean_check()["kept"]], [rel])
        self.assertTrue((self.f.state / "kept_files.json").is_file())

    def test_refresh_baseline_refuses_mod_only_files_except_kept_and_exempt_stub(self):
        engine = self.clean_engine()
        self.f.write_game("mods/old/leftover.dll", "left")
        self.f.write_game("mods/.stub", "")
        before = (self.f.state / "clean_baseline.json").read_bytes()
        with self.assertRaises(RuntimeError) as ctx:
            engine.refresh_baseline()
        self.assertIn("mod-only", str(ctx.exception))
        self.assertIn("mods/old/leftover.dll", str(ctx.exception))
        self.assertEqual((self.f.state / "clean_baseline.json").read_bytes(), before)
        engine.cleanup({"mods/old/leftover.dll": "keep"})
        refreshed = engine.refresh_baseline()
        self.assertGreater(refreshed["files"], 0)
        baseline = self.read_baseline()
        self.assertNotIn("mods/old/leftover.dll", baseline["files"])
        self.assertNotIn("mods/.stub", baseline["files"])
        self.assertNotIn("mods/", baseline["dirs"])
        self.assertTrue((self.f.game / "mods/old/leftover.dll").is_file())
        self.assertTrue((self.f.game / "mods/.stub").is_file())

    def test_stale_baseline_shows_refresh_baseline_and_refresh_works(self):
        from controller import ui_format
        engine = self.clean_engine()
        exe = self.f.game / "bin/x64/Cyberpunk2077.exe"
        exe.write_bytes(exe.read_bytes() + b"-patched")
        check = engine.unclean_check()
        self.assertTrue(check["stale"])
        self.assertEqual(check["unclean"], [])
        self.assertFalse(any("Unclean baseline" in b for b in engine.dry_run()["blockers"]))
        toolbar = ui_format.build_toolbar_state(
            "Clean", "Main", r"D:\Game", baseline_warning="Baseline stale - Refresh Baseline",
        )
        self.assertIn("Refresh Baseline", toolbar.status_text)
        self.assertNotIn("Unclean", toolbar.status_text)
        self.assertIn("Refresh Clean Baseline", toolbar.primary_tooltip)
        refreshed = engine.refresh_baseline()
        self.assertIsNone(engine.unclean_check()["stale"])
        self.assertGreater(refreshed["files"], 0)

    def test_mods_stub_is_game_provided_and_never_unclean(self):
        self.f.write_game("mods/.stub", "")
        engine = self.f.engine()
        check = engine.unclean_check()
        self.assertEqual(check["unclean"], [])
        self.assertEqual(check["kept"], [])
        engine.deploy()
        baseline = self.read_baseline()
        self.assertNotIn("mods/.stub", baseline["files"])
        baseline_before = (self.f.state / "clean_baseline.json").read_bytes()
        with self.assertRaises(RuntimeError):
            engine.refresh_baseline()
        self.assertEqual((self.f.state / "clean_baseline.json").read_bytes(), baseline_before)
        engine.restore()
        engine.refresh_baseline()
        baseline = self.read_baseline()
        self.assertNotIn("mods/.stub", baseline["files"])
        self.assertTrue((self.f.game / "mods/.stub").is_file())

    def test_cleanup_moves_baseline_listed_mod_only_file_and_drops_it(self):
        self.f.write_game("archive/pc/content/base.archive", "base")
        engine = self.clean_engine()
        self.write_dirty_baseline(["archive/pc/mod/keep.bin"])
        dirty = self.read_baseline()
        self.assertIn("archive/pc/mod/keep.bin", dirty["files"])
        self.assertIn("archive/pc/mod/", dirty["dirs"])
        result = engine.cleanup({"archive/pc/mod/keep.bin": "move"})
        self.assertEqual(result["moved"], ["archive/pc/mod/keep.bin"])
        self.assertEqual(result["baselineRemoved"], 1)
        self.assertGreaterEqual(result["prunedDirs"], 1)
        self.assertFalse((self.f.game / "archive/pc/mod").exists())
        self.assertEqual(
            (self.f.overwrite / "archive/pc/mod/keep.bin").read_text(encoding="utf-8"),
            "leftover:archive/pc/mod/keep.bin",
        )
        self.assertTrue((self.f.game / "archive/pc/content/base.archive").is_file())
        updated = self.read_baseline()
        self.assertNotIn("archive/pc/mod/keep.bin", updated["files"])
        self.assertNotIn("archive/pc/mod/", updated["dirs"])
        self.assertIn("archive/pc/content/base.archive", updated["files"])
        after = engine.unclean_check()
        self.assertEqual(after["unclean"], [])
        self.assertEqual(after["verify"], [])

    def test_stale_baseline_disables_cleanup(self):
        engine = self.clean_engine()
        self.f.write_game("archive/pc/mod/leftover.bin", "x")
        exe = self.f.game / "bin/x64/Cyberpunk2077.exe"
        exe.write_bytes(exe.read_bytes() + b"-patched")
        before = tree_hash(self.f.game)
        baseline_before = (self.f.state / "clean_baseline.json").read_bytes()
        check = engine.unclean_check()
        self.assertTrue(check["stale"])
        self.assertFalse(check["cleanupEnabled"])
        self.assertEqual(check["unclean"], [])
        with self.assertRaises(RuntimeError):
            engine.cleanup({"archive/pc/mod/leftover.bin": "delete"})
        self.assertEqual(tree_hash(self.f.game), before)
        self.assertEqual((self.f.state / "clean_baseline.json").read_bytes(), baseline_before)

    def test_first_deploy_stops_on_mod_only_leftovers_before_capture(self):
        self.f.write_game("mods/old/leftover.dll", "left")
        engine = self.f.engine()
        check = engine.unclean_check()
        self.assertFalse(check["baselinePresent"])
        self.assertIsNone(check["stale"])
        self.assertTrue(check["cleanupEnabled"])
        self.assertEqual([row["key"] for row in check["unclean"]], ["mods/old/leftover.dll"])
        with self.assertRaises(RuntimeError) as ctx:
            engine.deploy()
        self.assertIn("Unclean baseline", str(ctx.exception))
        self.assertFalse((self.f.state / "clean_baseline.json").exists())
        self.assertTrue((self.f.game / "mods/old/leftover.dll").is_file())
        result = engine.cleanup({"mods/old/leftover.dll": "delete"})
        self.assertEqual(result["deleted"], ["mods/old/leftover.dll"])
        self.assertGreaterEqual(result["prunedDirs"], 2)
        self.assertFalse((self.f.game / "mods").exists())
        saved = list((self.f.state / "reports").glob("cleanup-*/deleted/mods/old/leftover.dll"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_text(encoding="utf-8"), "left")
        deployed = engine.deploy()
        self.assertEqual(deployed["state"], "Deployed")
        self.assertTrue(deployed["baselineCaptured"])
        self.assertNotIn("mods/old/leftover.dll", self.read_baseline()["files"])

    def test_untracked_file_blocks_deploy_until_cleaned(self):
        engine = self.clean_engine()
        self.f.write_game("r6/config/leftover.json", "left")
        with self.assertRaises(RuntimeError) as ctx:
            engine.deploy()
        self.assertIn("Unclean baseline", str(ctx.exception))
        plan = engine.dry_run()
        self.assertTrue(any("Unclean baseline" in blocker for blocker in plan["blockers"]))
        engine.cleanup({"r6/config/leftover.json": "move"})
        result = engine.deploy()
        self.assertEqual(result["state"], "Deployed")


if __name__ == "__main__":
    unittest.main()
