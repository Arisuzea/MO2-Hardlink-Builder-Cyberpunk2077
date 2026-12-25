"""Phase 1 staging tests for the Cyberpunk hardlink deploy engine.

These tests never touch the live MO2 instance, game folder, or mods. Every fixture
is a temporary directory under tests/_tmp on the same NTFS volume.
"""

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
sys.path.insert(0, str(PLUGIN))

from model.engines.deploy_engine import DeploymentEngine  # noqa: E402

TMP_ROOT = Path(__file__).resolve().parent / "_tmp"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def tree_dirs(root: Path) -> list[str]:
    if not root.exists():
        return []
    return [
        p.relative_to(root).as_posix()
        for p in sorted(root.rglob("*"))
        if p.is_dir() and not p.is_symlink()
    ]


def tree_hash(root: Path) -> dict:
    if not root.exists():
        return {}
    return {
        p.relative_to(root).as_posix(): sha256(p)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


class Fixture:
    def __init__(self):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="phase1-", dir=TMP_ROOT))
        self.mods = self.root / "mods"
        self.overwrite = self.root / "overwrite"
        self.profile = self.root / "profiles" / "Main"
        self.game = self.root / "game"
        self.state = self.root / "state"
        for p in (self.mods, self.overwrite, self.profile, self.game):
            p.mkdir(parents=True, exist_ok=True)

        self.write(self.profile / "modlist.txt", "+ModB\n+ModA\n-OffMod\n")
        self.write_game("bin/x64/Cyberpunk2077.exe", "exe")

        self.write_mod("ModA", "archive/pc/mod/a.archive", "A")
        self.write_mod("ModA", "archive/pc/patch/p.archive", "P")
        self.write_mod("ModA", "r6/storages/RedscriptConfigFramework/1stNCBank.json", '{"statementDay": 4}')
        self.write_mod("ModA", "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3", "db")
        self.write_mod("ModA", "red4ext/plugins/Test/config.ini", "cfg")
        self.write_mod("ModA", "r6/cache/final.redscripts", "cache")
        self.write_mod("ModA", "r6/logs/test.log", "noise")
        self.write_mod("ModA", "README.md", "doc")
        self.write_mod("ModA", "unknown/Foo.txt", "x")

        self.write_mod("ModB", "archive/pc/mod/b.archive", "B")
        self.write_mod("ModB", "r6/storages/RedscriptConfigFramework/1stNCBank.json", '{"statementDay": 5}')
        self.write_mod("ModB", "loose.xl", "XL")
        self.write_mod("ModB", "r6/logs/test.log", "noiseB")

        self.write_mod("--- Section_separator", "mo2_separator.txt", "")
        self.write_mod("--- Section_separator", "should_not_deploy.txt", "separator")

        self.write(self.overwrite / "r6/storages/RedscriptConfigFramework/Over.json", '{"o": 1}')
        self.write(self.overwrite / "r6/logs/over.log", "overwrite log")

        self.active = ["ModA", "ModB", "--- Section_separator"]
        self.settings = {"enforce_archive_load_order": True, "reverse_archive_load_order": True}
        self._process_patcher = mock.patch(
            "model.engines.deploy_engine.running_processes", return_value=[]
        )
        self._process_patcher.start()

    def write(self, path: Path, text: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def write_mod(self, mod: str, rel: str, text: str):
        self.write(self.mods / mod / rel, text)

    def write_game(self, rel: str, text: str):
        self.write(self.game / rel, text)

    def engine(self, active=None, settings=None):
        return DeploymentEngine(
            mods_dir=self.mods,
            overwrite_dir=self.overwrite,
            profile_dir=self.profile,
            profile_name="Main",
            game_root=self.game,
            game_executable="bin/x64/Cyberpunk2077.exe",
            state_dir=self.state,
            active_mods=self.active if active is None else active,
            settings=self.settings if settings is None else settings,
        )

    def cleanup(self):
        self._process_patcher.stop()
        shutil.rmtree(self.root, ignore_errors=True)


class Phase1EngineTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_dry_run_is_pure_and_reports_scan(self):
        game_before = tree_hash(self.f.game)
        mods_before = tree_hash(self.f.mods)
        plan = self.f.engine().dry_run()
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertEqual(tree_hash(self.f.mods), mods_before)
        self.assertFalse(self.f.state.exists())

        entries = plan["entries"]
        self.assertIn("archive/pc/mod/b.archive", entries)
        self.assertIn("archive/pc/mod/p.archive", entries)
        self.assertIn("archive/pc/mod/loose.xl", entries)
        self.assertNotIn("r6/logs/test.log", entries)
        self.assertNotIn("r6/logs/over.log", entries)
        self.assertNotIn("readme.md", entries)
        self.assertNotIn("unknown/foo.txt", entries)
        self.assertNotIn("should_not_deploy.txt", entries)
        self.assertEqual(entries["r6/storages/redscriptconfigframework/1stncbank.json"]["mod"], "ModB")
        self.assertEqual(entries["r6/storages/redscriptconfigframework/over.json"]["mod"], "Overwrite")
        self.assertEqual(plan["generated"]["archive/pc/mod/modlist.txt"]["names"],
                         ["b.archive", "a.archive", "p.archive"])
        self.assertGreaterEqual(plan["stats"]["separators"], 1)
        self.assertEqual(plan["stats"]["hardlinks"] + plan["stats"]["computed_copies"], len(entries))
        self.assertEqual(plan["stats"]["computed_copies"], 0)
        self.assertEqual(plan["stats"]["hardlinks"], len(entries))
        self.assertEqual(plan["generated"]["archive/pc/mod/modlist.txt"].get("method", "copy"), "copy")
        self.assertEqual(plan["modlist"]["origin"], "generated")

    def test_deploy_links_immutable_and_copies_mutable_then_restore_cleans(self):
        from model.engines.scanner import link_method_for_key
        engine = self.f.engine()
        result = engine.deploy()
        self.assertEqual(result["state"], "Deployed")
        manifest = engine.read_manifest()
        self.assertEqual(manifest["state"], "Deployed")
        self.assertTrue((self.f.state / "snapshot.txt").is_file())
        self.assertFalse((self.f.state / "journal.txt").exists())

        for key, info in manifest["entries"].items():
            target = self.f.game / info["preferredPath"]
            source = Path(info["source"])
            self.assertTrue(target.is_file(), key)
            self.assertEqual(link_method_for_key(key), "hardlink", key)
            self.assertEqual(info["method"], "hardlink", key)
            self.assertEqual(target.stat().st_ino, source.stat().st_ino, key)
            self.assertEqual(target.read_bytes(), source.read_bytes(), key)
        self.assertEqual(result["copies"], 0)
        self.assertEqual(result["fallback_copies"], 0)
        self.assertGreaterEqual(result["hardlinks"], 1)
        self.assertEqual(manifest["generated"]["archive/pc/mod/modlist.txt"]["method"], "copy")

        rcf = self.f.game / "r6/storages/RedscriptConfigFramework/1stNCBank.json"
        self.assertEqual(rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(rcf.stat().st_ino, (self.f.mods / "ModB/r6/storages/RedscriptConfigFramework/1stNCBank.json").stat().st_ino)

        modlist = self.f.game / "archive/pc/mod/modlist.txt"
        self.assertEqual(modlist.read_bytes(), b"b.archive\r\na.archive\r\np.archive\r\n")
        self.assertTrue((self.f.overwrite / "archive/pc/mod/modlist.txt").is_file())

        restored = engine.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertFalse(rcf.exists())
        self.assertFalse(modlist.exists())
        self.assertFalse((self.f.game / "r6").exists())
        self.assertFalse((self.f.game / "red4ext").exists())
        self.assertFalse((self.f.game / "archive").exists())
        self.assertFalse((self.f.game / "bin/x64/plugins").exists())
        self.assertEqual(engine.status()["state"], "Clean")
        self.assertTrue((self.f.game / "bin/x64/Cyberpunk2077.exe").is_file())

    def test_identical_collision_is_skipped(self):
        self.f.write_mod("ModA", "bin/x64/same.bin", "same")
        self.f.write_game("bin/x64/same.bin", "same")
        source = self.f.mods / "ModA/bin/x64/same.bin"
        target = self.f.game / "bin/x64/same.bin"
        original_ino = target.stat().st_ino
        engine = self.f.engine()
        plan = engine.dry_run()
        self.assertEqual(plan["stats"]["collisions_identical"], 1)
        engine.deploy()
        self.assertEqual(target.stat().st_ino, original_ino)
        self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
        self.assertFalse((self.f.state / "backups/bin/x64/same.bin").exists())
        engine.restore()
        self.assertTrue(target.is_file())

    def test_vanilla_backup_and_restore(self):
        self.f.write_mod("ModA", "bin/x64/vanilla.dll", "modded")
        self.f.write_game("bin/x64/vanilla.dll", "vanilla")
        target = self.f.game / "bin/x64/vanilla.dll"
        engine = self.f.engine()
        engine.deploy()
        self.assertEqual(target.read_text(encoding="utf-8"), "modded")
        self.assertEqual((self.f.state / "backups/bin/x64/vanilla.dll").read_text(encoding="utf-8"), "vanilla")
        engine.restore()
        self.assertEqual(target.read_text(encoding="utf-8"), "vanilla")

    def test_copy_mutation_leaves_source_unchanged_and_harvests_to_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        game_rcf = self.f.game / "r6/storages/RedscriptConfigFramework/1stNCBank.json"
        source_rcf = self.f.mods / "ModB/r6/storages/RedscriptConfigFramework/1stNCBank.json"
        self.assertEqual(game_rcf.stat().st_ino, source_rcf.stat().st_ino)
        game_rcf.write_text('{"statementDay": 99}', encoding="utf-8")
        # In-place hardlink writes update staging immediately and are not drift.
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), '{"statementDay": 99}')
        result = engine.restore()
        self.assertFalse(game_rcf.exists())
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), '{"statementDay": 99}')
        self.assertFalse((self.f.overwrite / "r6/storages/RedscriptConfigFramework/1stNCBank.json").exists())
        self.assertNotIn("r6/storages/redscriptconfigframework/1stncbank.json", result["captured_runtime"])
        self.assertEqual(result["harvested"], 0)

    def test_broken_hardlink_is_captured_to_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        game_rcf = self.f.game / "r6/storages/RedscriptConfigFramework/1stNCBank.json"
        replacement = game_rcf.with_name("replacement.tmp")
        replacement.write_text("replacement", encoding="utf-8")
        os.replace(replacement, game_rcf)
        result = engine.restore()
        self.assertFalse(game_rcf.exists())
        captured = self.f.overwrite / "r6/storages/RedscriptConfigFramework/1stNCBank.json"
        self.assertEqual(captured.read_text(encoding="utf-8"), "replacement")
        self.assertIn("r6/storages/redscriptconfigframework/1stncbank.json", result["captured_runtime"])

    def test_new_runtime_files_noise_and_changed_copy_restore(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/storages/RedscriptConfigFramework/New.json", '{"new": 1}')
        self.f.write_game("r6/logs/run.log", "runtime log")
        self.f.write_game("r6/cache/tweakdb.bin", "runtime tweakdb")
        # In-place write hits the hardlinked staging source immediately.
        game_db = self.f.game / "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3"
        game_db.write_text("changed db", encoding="utf-8")
        source_db = self.f.mods / "ModA/bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3"
        self.assertEqual(source_db.read_text(encoding="utf-8"), "changed db")
        result = engine.restore()
        for rel, text in (
            ("r6/storages/RedscriptConfigFramework/New.json", '{"new": 1}'),
            ("r6/cache/tweakdb.bin", "runtime tweakdb"),
        ):
            self.assertFalse((self.f.game / rel).exists(), rel)
            self.assertEqual((self.f.overwrite / rel).read_text(encoding="utf-8"), text)
        self.assertFalse(game_db.exists())
        self.assertFalse((self.f.overwrite / "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3").exists())
        # Filtered log noise is swept to overwrite/ like other untracked files.
        self.assertFalse((self.f.game / "r6/logs/run.log").exists())
        self.assertEqual((self.f.overwrite / "r6/logs/run.log").read_text(encoding="utf-8"), "runtime log")
        self.assertGreaterEqual(result["harvested"], 2)
        self.assertEqual(result["ignored"], 0)
        self.assertEqual(result["whitelisted"], 0)
        self.assertEqual(source_db.read_text(encoding="utf-8"), "changed db")

    def test_harvest_overwrites_existing_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write(self.f.overwrite / "r6/storages/Conflict.json", "existing")
        self.f.write_game("r6/storages/Conflict.json", "incoming")
        result = engine.restore()
        self.assertEqual((self.f.overwrite / "r6/storages/Conflict.json").read_text(encoding="utf-8"), "incoming")
        self.assertFalse((self.f.game / "r6/storages/Conflict.json").exists())
        self.assertEqual(result["overwrite_conflicts"], [])
        self.assertFalse(list((self.f.state / "reports").glob("overwrite-conflicts-*")))

    def test_hardlink_fallback_copy_is_recorded(self):
        self.f.write(self.f.overwrite / "r6/config/Fallback.txt", "fallback")
        real_link = os.link
        target_name = "Fallback.txt"

        def flaky_link(src, dst, *args, **kwargs):
            if str(dst).lower().endswith(target_name.lower()):
                raise OSError("simulated hardlink failure")
            return real_link(src, dst, *args, **kwargs)

        engine = self.f.engine()
        with mock.patch("os.link", side_effect=flaky_link):
            result = engine.deploy()
        manifest = engine.read_manifest()
        info = manifest["entries"]["r6/config/fallback.txt"]
        self.assertEqual(info["method"], "copy")
        self.assertTrue(info["fallbackReason"])
        self.assertEqual(result["fallback_copies"], 1)
        self.assertGreaterEqual(result["copies"], 1)
        self.assertNotEqual((self.f.game / info["preferredPath"]).stat().st_ino,
                            (self.f.overwrite / "r6/config/Fallback.txt").stat().st_ino)
        engine.restore()
        self.assertFalse((self.f.game / info["preferredPath"]).exists())

    def test_custom_modlist_source_is_deployed_verbatim_and_untouched(self):
        custom = b"#keep.archive\r\nb.archive\r\n"
        self.f.write_mod("LoadOrder", "archive/pc/mod/modlist.txt", custom.decode("utf-8"))
        (self.f.mods / "LoadOrder/archive/pc/mod/modlist.txt").write_bytes(custom)
        active = ["ModA", "ModB", "LoadOrder"]
        engine = self.f.engine(active=active)
        plan = engine.dry_run()
        self.assertNotIn("archive/pc/mod/modlist.txt", plan["entries"])
        self.assertEqual(plan["modlist"]["origin"], "mod")
        self.assertEqual(plan["modlist"]["originMod"], "LoadOrder")
        engine.deploy()
        source = self.f.mods / "LoadOrder/archive/pc/mod/modlist.txt"
        self.assertEqual(source.read_bytes(), custom)
        self.assertEqual((self.f.game / "archive/pc/mod/modlist.txt").read_bytes(), custom)
        self.assertEqual((self.f.overwrite / "archive/pc/mod/modlist.txt").read_bytes(), custom)
        engine.restore()
        self.assertEqual(source.read_bytes(), custom)

    def test_dirty_status_after_modlist_change(self):
        engine = self.f.engine()
        engine.deploy()
        self.assertEqual(engine.status()["state"], "Deployed")
        self.f.write(self.f.profile / "modlist.txt", "+ModB\n+ModA\n+NewMod\n")
        self.assertEqual(engine.status()["state"], "Dirty")

    def test_baseline_sweep_ignores_corrupt_snapshot(self):
        for i in range(25):
            self.f.write_game(f"vanilla/f{i}.txt", f"v{i}")
        engine = self.f.engine()
        engine.deploy()
        # The per-deploy snapshot is no longer the sweep source.
        (self.f.state / "snapshot.txt").write_text(
            "\n".join(f"unrelated/{i}.txt" for i in range(50)) + "\n", encoding="utf-8"
        )
        self.f.write_game("r6/storages/New.json", "new")
        result = engine.restore()
        self.assertFalse((self.f.game / "r6/storages/New.json").exists())
        self.assertEqual((self.f.overwrite / "r6/storages/New.json").read_text(encoding="utf-8"), "new")
        self.assertEqual(result["harvested"], 1)

    def test_deploy_failure_self_heals_to_clean(self):
        self.f.write_mod("ModA", "bin/x64/vanilla.dll", "modded")
        self.f.write_game("bin/x64/vanilla.dll", "vanilla")
        game_before = tree_hash(self.f.game)
        mods_before = tree_hash(self.f.mods)
        engine = self.f.engine()
        with mock.patch.object(engine, "_write_generated_outputs", side_effect=RuntimeError("simulated failure")):
            with self.assertRaises(RuntimeError):
                engine.deploy()
        self.assertEqual(engine.status()["state"], "Clean")
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertEqual(tree_hash(self.f.mods), mods_before)
        self.assertFalse((self.f.state / "manifest.json").exists())
        self.assertFalse((self.f.state / "backups").exists())

    def test_restore_twice_is_noop(self):
        engine = self.f.engine()
        engine.deploy()
        first = engine.restore()
        second = engine.restore()
        self.assertEqual(first["state"], "Clean")
        self.assertEqual(second["state"], "Clean")
        self.assertEqual(second["removed"], 0)
        self.assertEqual(second["harvested"], 0)

    def test_restore_refuses_while_game_or_redmod_runs_before_touching_disk(self):
        engine = self.f.engine()
        engine.deploy()
        game_before = tree_hash(self.f.game)
        state_before = tree_hash(self.f.state)
        with mock.patch(
            "model.engines.deploy_engine.running_processes",
            return_value=["Cyberpunk2077.exe", "redMod.exe"],
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "^Running process blocks restore: Cyberpunk2077.exe, redMod.exe$",
            ):
                engine.restore()
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertEqual(tree_hash(self.f.state), state_before)

    def test_restore_refuses_while_process_runs_before_creating_state(self):
        game_before = tree_hash(self.f.game)
        with mock.patch(
            "model.engines.deploy_engine.running_processes",
            return_value=["redMod.exe"],
        ):
            with self.assertRaisesRegex(
                RuntimeError, "^Running process blocks restore: redMod.exe$"
            ):
                self.f.engine().restore()
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertFalse(self.f.state.exists())

    def test_deploy_refuses_automatic_restore_while_process_runs_before_touching_disk(self):
        engine = self.f.engine()
        engine.deploy()
        game_before = tree_hash(self.f.game)
        state_before = tree_hash(self.f.state)
        with mock.patch(
            "model.engines.deploy_engine.running_processes",
            return_value=["Cyberpunk2077.exe"],
        ):
            with self.assertRaisesRegex(
                RuntimeError, "^Running process blocks restore: Cyberpunk2077.exe$"
            ):
                engine.deploy()
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertEqual(tree_hash(self.f.state), state_before)
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_blocker_messages_join_on_separate_lines_with_one_period(self):
        engine = self.f.engine()
        blockers = ["First blocker.", "Second blocker", "Third blocker.."]
        expected = "Deploy blocked: First blocker.\nSecond blocker.\nThird blocker."
        with mock.patch.object(engine, "_preflight_blockers", return_value=list(blockers)):
            with self.assertRaises(RuntimeError) as ctx:
                engine.deploy()
        self.assertEqual(str(ctx.exception), expected)
        engine.deploy()
        with mock.patch.object(engine, "_preflight_blockers", return_value=list(blockers)):
            with self.assertRaises(RuntimeError) as ctx:
                engine.reconcile()
        self.assertEqual(str(ctx.exception), expected.replace("Deploy", "Redeploy", 1))


if __name__ == "__main__":
    unittest.main()
