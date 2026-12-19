"""Phase 1 reconcile tests: diff-based redeploy on a staging fixture."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from tests.test_phase1 import Fixture  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"


class ReconcileTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_root_readme_ignored_and_nested_txt_follows_conflict_rules(self):
        self.f.write_mod("ModA", "README.txt", "root doc")
        self.f.write_mod("ModA", "r6/config/notes.txt", "from A")
        self.f.write_mod("ModB", "r6/config/notes.txt", "from B")
        engine = self.f.engine()
        engine.deploy()
        self.assertFalse((self.f.game / "README.txt").exists())
        notes = self.f.game / "r6/config/notes.txt"
        self.assertEqual(notes.read_text(encoding="utf-8"), "from B")
        manifest = engine.read_manifest()
        self.assertEqual(manifest["entries"]["r6/config/notes.txt"]["mod"], "ModB")
        result = engine.reconcile()
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["adds"] + result["replaces"] + result["repairs"] + result["removes"], 0)

    def test_in_place_edit_is_runtime_modified_external_change(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
        target.write_text('{"statementDay": 7}', encoding="utf-8")
        preview = engine.reconcile_preview([RCF_KEY])
        self.assertEqual(len(preview["external"]), 1)
        row = preview["external"][0]
        self.assertEqual(row["status"], "runtime_modified")
        self.assertEqual(row["stagingInModFolder"], True)
        with self.assertRaises(RuntimeError):
            engine.reconcile([RCF_KEY])
        result = engine.reconcile([RCF_KEY], resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(source.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertFalse(list((self.f.state / "reports").glob("reconcile-recovery-*")))
        self.assertEqual(engine.status()["state"], "Deployed")

        tmp = target.with_name("atomic.tmp")
        tmp.write_text("atomic-game-edit", encoding="utf-8")
        os.replace(tmp, target)
        result = engine.reconcile([RCF_KEY], resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(result["recovered"], [])
        self.assertEqual(target.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertFalse(list((self.f.state / "reports").glob("reconcile-recovery-*")))

    def test_atomic_source_replace_replaces_target_copy_without_recovery(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        tmp = source.with_name("source.tmp")
        tmp.write_text("new source", encoding="utf-8")
        os.replace(tmp, source)
        self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
        result = engine.reconcile([RCF_KEY])
        self.assertEqual(result["replaces"], 1)
        self.assertEqual(result["recovered"], [])
        self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
        self.assertEqual(target.read_text(encoding="utf-8"), "new source")

    def test_losing_and_disabled_mod_edits_are_noop(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        losing = self.f.mods / "ModA" / RCF_REL
        losing.write_text('{"statementDay": 1}', encoding="utf-8")
        result = engine.reconcile([RCF_KEY])
        self.assertEqual(result["replaces"] + result["repairs"] + result["adds"], 0)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"statementDay": 5}')

        self.f.write_mod("OffMod", "r6/newfile.txt", "disabled")
        result = engine.reconcile(["r6/newfile.txt"])
        self.assertEqual(result["adds"], 0)
        self.assertFalse((self.f.game / "r6/newfile.txt").exists())

    def test_winner_deleted_promotes_next_and_restores_backup(self):
        self.f.write_mod("ModA", "bin/x64/vanilla.dll", "modded")
        self.f.write_game("bin/x64/vanilla.dll", "vanilla")
        engine = self.f.engine()
        engine.deploy()
        self.assertEqual((self.f.game / "bin/x64/vanilla.dll").read_text(encoding="utf-8"), "modded")
        (self.f.mods / "ModB" / RCF_REL).unlink()
        result = engine.reconcile([RCF_KEY])
        self.assertEqual(result["replaces"], 1)
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 4}')
        manifest = engine.read_manifest()
        self.assertEqual(manifest["entries"][RCF_KEY]["mod"], "ModA")

        (self.f.mods / "ModA" / "bin/x64/vanilla.dll").unlink()
        result = engine.reconcile(["bin/x64/vanilla.dll"])
        self.assertEqual(result["removes"], 1)
        self.assertEqual((self.f.game / "bin/x64/vanilla.dll").read_text(encoding="utf-8"), "vanilla")
        self.assertFalse((self.f.state / "backups/bin/x64/vanilla.dll").exists())

        (self.f.mods / "ModA" / "red4ext/plugins/Test/config.ini").unlink()
        result = engine.reconcile(["red4ext/plugins/test/config.ini"])
        self.assertEqual(result["removes"], 1)
        self.assertFalse((self.f.game / "red4ext/plugins/Test/config.ini").exists())

    def test_reorder_replaces_winner_and_keeps_backup(self):
        self.f.write_game("r6/storages/RedscriptConfigFramework/1stNCBank.json", "vanilla")
        engine_a = self.f.engine(active=["ModA", "ModB", "--- Section_separator"])
        engine_a.deploy()
        backup = self.f.state / "backups" / RCF_KEY
        self.assertEqual(backup.read_text(encoding="utf-8"), "vanilla")
        engine_b = self.f.engine(active=["ModB", "ModA", "--- Section_separator"])
        result = engine_b.reconcile()
        self.assertGreaterEqual(result["replaces"], 1)
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 4}')
        self.assertEqual(backup.read_text(encoding="utf-8"), "vanilla")
        self.assertEqual(engine_b.status()["state"], "Deployed")

    def test_generated_modlist_tracks_archive_add_and_remove(self):
        engine = self.f.engine()
        engine.deploy()
        modlist_target = self.f.game / "archive/pc/mod/modlist.txt"
        self.assertEqual(modlist_target.read_bytes(), b"b.archive\r\na.archive\r\np.archive\r\n")
        self.f.write_mod("ModA", "archive/pc/mod/c.archive", "C")
        result = engine.reconcile(["archive/pc/mod/c.archive"])
        self.assertEqual(result["generated"], 1)
        self.assertEqual(modlist_target.read_bytes(), b"b.archive\r\na.archive\r\nc.archive\r\np.archive\r\n")
        self.assertEqual((self.f.overwrite / "archive/pc/mod/modlist.txt").read_bytes(),
                         b"b.archive\r\na.archive\r\nc.archive\r\np.archive\r\n")
        (self.f.mods / "ModA/archive/pc/mod/c.archive").unlink()
        result = engine.reconcile(["archive/pc/mod/c.archive"])
        self.assertEqual(result["generated"], 1)
        self.assertEqual(modlist_target.read_bytes(), b"b.archive\r\na.archive\r\np.archive\r\n")
        manifest = engine.read_manifest()
        self.assertEqual(manifest["generated"]["archive/pc/mod/modlist.txt"]["method"], "copy")

    def test_mid_batch_failure_marks_dirty_and_retry_repairs(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_mod("ModA", "r6/new1.txt", "n1")
        self.f.write_mod("ModA", "r6/new2.txt", "n2")
        real_place = engine._place_entry
        calls = {"n": 0}

        def flaky_place(info):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("simulated mid-batch failure")
            return real_place(info)

        with mock.patch.object(engine, "_place_entry", side_effect=flaky_place):
            with self.assertRaises(RuntimeError):
                engine.reconcile()
        self.assertEqual(engine.status()["state"], "Dirty")
        self.assertTrue((self.f.state / "reconcile-journal.json").is_file())
        result = engine.reconcile()
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(engine.status()["state"], "Deployed")
        self.assertFalse((self.f.state / "reconcile-journal.json").exists())

    def test_failed_add_after_backup_keeps_vanilla_restorable(self):
        self.f.write_game("r6/a.txt", "vanilla-a")
        engine = self.f.engine()
        engine.deploy()
        self.f.write_mod("ModA", "r6/a.txt", "mod-a")
        self.f.write_mod("ModA", "r6/z.txt", "mod-z")
        real_place = engine._place_entry
        calls = {"n": 0}

        def flaky_place(info):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated placement failure after backup")
            return real_place(info)

        with mock.patch.object(engine, "_place_entry", side_effect=flaky_place):
            with self.assertRaises(RuntimeError):
                engine.reconcile()
        self.assertEqual(engine.status()["state"], "Dirty")
        engine.restore()
        self.assertEqual((self.f.game / "r6/a.txt").read_text(encoding="utf-8"), "vanilla-a")
        self.assertFalse((self.f.state / "backups/r6/a.txt").exists())
        self.assertEqual(engine.status()["state"], "Clean")

    def test_generated_modlist_diverged_target_is_preserved(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / "archive/pc/mod/modlist.txt"
        target.write_text("user edited modlist", encoding="utf-8")
        self.f.write_mod("ModA", "archive/pc/mod/c.archive", "C")
        result = engine.reconcile(["archive/pc/mod/c.archive"])
        self.assertEqual(result["generated"], 1)
        self.assertIn("archive/pc/mod/modlist.txt", result["recovered"])
        recovery = list((self.f.state / "reports").glob("reconcile-recovery-*/archive/pc/mod/modlist.txt"))
        self.assertTrue(recovery)
        self.assertEqual(recovery[0].read_text(encoding="utf-8"), "user edited modlist")
        self.assertIn("c.archive", target.read_text(encoding="utf-8"))

    def test_scoped_reconcile_does_not_clear_modlist_dirty_state(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write(self.f.profile / "modlist.txt", "+ModB\n+ModA\n+OffMod\n")
        result = engine.reconcile([RCF_KEY])
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(engine.status()["state"], "Dirty")
        result = engine.reconcile()
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_reconcile_requires_deployment_and_restore_still_works(self):
        engine = self.f.engine()
        with self.assertRaises(RuntimeError):
            engine.reconcile()
        engine.deploy()
        engine.reconcile()
        self.assertEqual(engine.status()["state"], "Deployed")
        restored = engine.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(engine.status()["state"], "Clean")
        self.assertFalse((self.f.game / RCF_REL).exists())
        self.assertFalse((self.f.game / "archive/pc/mod/modlist.txt").exists())
        self.assertTrue((self.f.game / "bin/x64/Cyberpunk2077.exe").is_file())


if __name__ == "__main__":
    unittest.main()
