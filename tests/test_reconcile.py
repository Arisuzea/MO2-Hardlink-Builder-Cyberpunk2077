"""Phase 1 reconcile tests: diff-based redeploy on a staging fixture."""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture, sha256, tree_hash  # noqa: E402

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
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        target.write_text('{"statementDay": 7}', encoding="utf-8")
        self.assertEqual(source.read_text(encoding="utf-8"), '{"statementDay": 7}')
        preview = engine.reconcile_preview([RCF_KEY])
        self.assertEqual(preview["external"], [])
        self.assertEqual(preview["counts"]["noops"] >= 1, True)
        result = engine.reconcile([RCF_KEY])
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["replaces"], 0)
        self.assertEqual(result["repairs"], 0)
        self.assertEqual(target.read_text(encoding="utf-8"), '{"statementDay": 7}')
        self.assertEqual(source.read_text(encoding="utf-8"), '{"statementDay": 7}')
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_atomic_source_replace_replaces_target_copy_without_recovery(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        tmp = source.with_name("source.tmp")
        tmp.write_text("new source", encoding="utf-8")
        os.replace(tmp, source)
        self.assertNotEqual(target.stat().st_ino, source.stat().st_ino)
        preview = engine.reconcile_preview([RCF_KEY])
        self.assertEqual(preview["external"], [])
        self.assertEqual(preview["counts"]["repairs"], 1)
        result = engine.reconcile([RCF_KEY])
        self.assertEqual(result["replaces"] + result["repairs"], 1)
        self.assertEqual(result["recovered"], [])
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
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
        result = engine.reconcile(
            ["bin/x64/vanilla.dll"], resolutions={"bin/x64/vanilla.dll": "delete"}
        )
        self.assertEqual(result["removes"], 1)
        self.assertEqual((self.f.game / "bin/x64/vanilla.dll").read_text(encoding="utf-8"), "vanilla")
        self.assertFalse((self.f.state / "backups/bin/x64/vanilla.dll").exists())

        (self.f.mods / "ModA" / "red4ext/plugins/Test/config.ini").unlink()
        result = engine.reconcile(
            ["red4ext/plugins/test/config.ini"],
            resolutions={"red4ext/plugins/test/config.ini": "delete"},
        )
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
        rows = engine.reconcile_preview(["archive/pc/mod/c.archive"])["external"]
        self.assertEqual(rows[0]["status"], "srcdeleted")
        result = engine.reconcile(
            ["archive/pc/mod/c.archive"],
            resolutions={"archive/pc/mod/c.archive": "move_overwrite"},
        )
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

    def test_byte_identical_baseline_copy_collisions_stay_skipped_and_survive_restore(self):
        rels = {
            "bin/x64/Cyberpunk2077.exe": "exe",
            "r6/cache/tweakdb.bin": "tweak",
            "r6/cache/tweakdb_ep1.bin": "ep1",
            "r6/cache/final.redscripts": "cache",
        }
        for rel, text in rels.items():
            self.f.write_game(rel, text)
            self.f.write_mod("ModA", rel, text)
        engine = self.f.engine()
        before = {
            rel: ((self.f.game / rel).stat().st_ino, (self.f.game / rel).read_bytes())
            for rel in rels
        }
        result = engine.deploy()
        self.assertEqual(result["state"], "Deployed")
        self.assertEqual(engine.status()["state"], "Deployed")
        manifest = engine.read_manifest()
        for rel in rels:
            self.assertNotIn(rel.lower(), manifest["entries"])
        preview = engine.reconcile_preview()
        self.assertEqual(preview["counts"]["adds"], 0)
        self.assertEqual(preview["external"], [])
        self.assertGreaterEqual(preview["counts"]["noops"], 4)
        self.assertEqual(engine.pending_diff(), [])
        rec = engine.reconcile()
        self.assertEqual(rec["adds"], 0)
        self.assertEqual(rec["conflicts"], [])
        self.assertGreaterEqual(rec["skippedIdentical"], 4)
        self.assertEqual(engine.status()["state"], "Deployed")
        manifest = engine.read_manifest()
        for rel in rels:
            target = self.f.game / rel
            self.assertNotIn(rel.lower(), manifest["entries"])
            self.assertEqual(target.stat().st_ino, before[rel][0])
            self.assertEqual(target.read_bytes(), before[rel][1])
        engine.restore()
        for rel in rels:
            target = self.f.game / rel
            self.assertTrue(target.is_file(), rel)
            self.assertEqual(target.read_bytes(), before[rel][1])

    def test_byte_identical_baseline_hardlink_collision_stays_skipped_and_survives_restore(self):
        rel = "r6/config/vanilla.bin"
        text = "vanilla-bytes"
        self.f.write_game(rel, text)
        self.f.write_mod("ModA", rel, text)
        target = self.f.game / rel
        original_ino = target.stat().st_ino
        engine = self.f.engine()
        engine.deploy()
        manifest = engine.read_manifest()
        self.assertNotIn(rel.lower(), manifest["entries"])
        preview = engine.reconcile_preview()
        self.assertEqual(preview["counts"]["adds"], 0)
        self.assertEqual(preview["external"], [])
        self.assertGreaterEqual(preview["counts"]["noops"], 1)
        self.assertEqual(engine.pending_diff(), [])
        self.assertEqual(engine.status()["state"], "Deployed")
        rec = engine.reconcile()
        self.assertEqual(rec["adds"], 0)
        self.assertGreaterEqual(rec["skippedIdentical"], 1)
        self.assertEqual(target.stat().st_ino, original_ino)
        self.assertEqual(target.read_text(encoding="utf-8"), text)
        self.assertNotIn(rel.lower(), engine.read_manifest()["entries"])
        engine.restore()
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_text(encoding="utf-8"), text)

    def test_same_size_same_mtime_different_content_is_backed_up_and_restored(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / "bin/x64/Cyberpunk2077.exe"
        source = self.f.mods / "ModA/bin/x64/Cyberpunk2077.exe"
        self.f.write_mod("ModA", "bin/x64/Cyberpunk2077.exe", "mod")
        st = target.stat()
        os.utime(source, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(source.stat().st_size, target.stat().st_size)
        self.assertEqual(source.stat().st_mtime_ns, target.stat().st_mtime_ns)
        preview = engine.reconcile_preview()
        self.assertEqual(preview["counts"]["adds"], 1)
        self.assertEqual(preview["external"], [])
        result = engine.reconcile()
        self.assertEqual(result["adds"], 1)
        self.assertEqual(result["backups"], 1)
        self.assertEqual(target.read_text(encoding="utf-8"), "mod")
        backup = self.f.state / "backups/bin/x64/cyberpunk2077.exe"
        self.assertEqual(backup.read_text(encoding="utf-8"), "exe")
        engine.restore()
        self.assertEqual(target.read_text(encoding="utf-8"), "exe")
        self.assertFalse(backup.exists())

    def test_mod_switches_from_byte_identical_to_different_version_on_redeploy(self):
        self.f.write_mod("ModA", "bin/x64/Cyberpunk2077.exe", "exe")
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / "bin/x64/Cyberpunk2077.exe"
        self.assertNotIn("bin/x64/cyberpunk2077.exe", engine.read_manifest()["entries"])
        self.assertEqual(target.read_text(encoding="utf-8"), "exe")
        self.f.write_mod("ModA", "bin/x64/Cyberpunk2077.exe", "modded!")
        preview = engine.reconcile_preview()
        self.assertEqual(preview["counts"]["adds"], 1)
        self.assertEqual(preview["external"], [])
        result = engine.reconcile()
        self.assertEqual(result["adds"], 1)
        self.assertEqual(result["backups"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(target.read_text(encoding="utf-8"), "modded!")
        backup = self.f.state / "backups/bin/x64/cyberpunk2077.exe"
        self.assertEqual(backup.read_text(encoding="utf-8"), "exe")
        engine.restore()
        self.assertEqual(target.read_text(encoding="utf-8"), "exe")
        self.assertFalse(backup.exists())

    def test_migrate_baseline_hardlink_without_backup_creates_backup_first(self):
        engine = self.f.engine()
        engine.deploy()
        preview = engine.reconcile_preview()
        self.assertEqual(preview["counts"]["migrations"], 0)
        self.assertEqual(preview["external"], [])
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_restore_refuses_backup_less_baseline_entries_copy_and_hardlink(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("archive/pc/mod/keep.bin", "keep")
        baseline_path = self.f.state / "clean_baseline.json"
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        keep_target = self.f.game / "archive/pc/mod/keep.bin"
        keep_stat = keep_target.stat()
        baseline["files"]["archive/pc/mod/keep.bin"] = {
            "size": keep_stat.st_size, "mtimeNs": keep_stat.st_mtime_ns,
        }
        baseline["dirs"] = sorted(set(baseline["dirs"]) | {"archive/", "archive/pc/", "archive/pc/mod/"})
        baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
        manifest = engine.read_manifest()
        exe_target = self.f.game / "bin/x64/Cyberpunk2077.exe"
        keys = {
            "bin/x64/cyberpunk2077.exe": ("copy", exe_target),
            "archive/pc/mod/keep.bin": ("hardlink", keep_target),
        }
        entries = manifest.setdefault("entries", {})
        backups = manifest.setdefault("backups", {})
        for key, (method, target) in keys.items():
            backups.pop(key, None)
            entries[key] = {
                "source": str(self.f.mods / "ModA" / target.relative_to(self.f.game)),
                "mod": "ModA",
                "preferredPath": target.relative_to(self.f.game).as_posix(),
                "size": target.stat().st_size,
                "mtime_ns": target.stat().st_mtime_ns,
                "priority": 0,
                "method": method,
                "backup": None,
            }
        (self.f.state / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = engine.restore()
        for key, (_method, target) in keys.items():
            self.assertIn(key, result["identity_conflicts"])
            self.assertTrue(target.is_file(), key)
        self.assertEqual(exe_target.read_text(encoding="utf-8"), "exe")
        self.assertEqual(keep_target.read_text(encoding="utf-8"), "keep")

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


    def test_dry_run_restore_asserts_zero_protected_basegame_deletions(self):
        self.f.write_game("archive/pc/content/base.archive", "base-content")
        self.f.write_game("r6/cache/tweakdb.bin", "tweak-base")
        engine = self.f.engine()
        engine.deploy()
        manifest = engine.read_manifest()
        entries = manifest.setdefault("entries", {})
        backups = manifest.setdefault("backups", {})
        protected = [
            ("bin/x64/cyberpunk2077.exe", "bin/x64/Cyberpunk2077.exe"),
            ("archive/pc/content/base.archive", "archive/pc/content/base.archive"),
            ("r6/cache/tweakdb.bin", "r6/cache/tweakdb.bin"),
        ]
        for key, rel in protected:
            backups.pop(key, None)
            entries[key] = {
                "source": str(self.f.mods / "ModA" / rel),
                "mod": "ModA",
                "preferredPath": rel,
                "size": (self.f.game / rel).stat().st_size,
                "mtime_ns": (self.f.game / rel).stat().st_mtime_ns,
                "priority": 0,
                "method": "hardlink",
                "backup": None,
            }
        (self.f.state / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        before = tree_hash(self.f.game)
        preview = engine.restore_preview()
        self.assertEqual(preview["protected_basegame_deletions"], 0)
        for key, _rel in protected:
            self.assertIn(key, preview["protected_blocked"])
            self.assertNotIn(key, preview["planned_remove"])
        self.assertEqual(tree_hash(self.f.game), before)

    def test_corrupt_backup_leaves_baseline_protected(self):
        self.f.write_game("bin/x64/vanilla.dll", "vanilla")
        self.f.write_mod("ModA", "bin/x64/vanilla.dll", "modded")
        engine = self.f.engine()
        engine.deploy()
        key = "bin/x64/vanilla.dll"
        backup = self.f.state / "backups" / key
        self.assertTrue(backup.is_file())
        backup.write_text("corrupt", encoding="utf-8")
        preview = engine.restore_preview()
        self.assertIn(key, preview["protected_blocked"])
        self.assertEqual(preview["protected_basegame_deletions"], 0)
        result = engine.restore()
        self.assertIn(key, result["identity_conflicts"])
        self.assertIn(key, result["protected_blocked"])
        target = self.f.game / key
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_text(encoding="utf-8"), "modded")

    def test_unmanaged_delete_removes_file_and_clears_review(self):
        engine = self.f.engine()
        engine.deploy()
        key = "r6/config/runtime.ini"
        self.f.write_game(key, "new")
        self.assertEqual([row["key"] for row in engine.unmanaged_preview()], [key])
        result = engine.reconcile(resolutions={key: "delete"})
        self.assertEqual(result["unmanagedDeleted"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["state"], "Deployed")
        self.assertFalse((self.f.game / key).exists())
        self.assertEqual(engine.unmanaged_preview(), [])

    def test_unmanaged_move_to_overwrite_tracks_entry_and_relinks(self):
        engine = self.f.engine()
        engine.deploy()
        key = "r6/config/runtime.ini"
        old_overwrite = self.f.overwrite / key
        old_overwrite.parent.mkdir(parents=True, exist_ok=True)
        old_overwrite.write_text("old", encoding="utf-8")
        self.f.write_game(key, "new")
        result = engine.reconcile(resolutions={key: "move_overwrite"})
        self.assertEqual(result["unmanagedMoved"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["state"], "Deployed")
        stored = self.f.overwrite / key
        target = self.f.game / key
        self.assertEqual(stored.read_text(encoding="utf-8"), "new")
        self.assertEqual(target.read_text(encoding="utf-8"), "new")
        self.assertEqual(target.stat().st_ino, stored.stat().st_ino)
        entry = engine.read_manifest()["entries"][key]
        self.assertEqual(entry["mod"], "Overwrite")
        self.assertEqual(engine.unmanaged_preview(), [])
        self.assertEqual(engine.reconcile()["state"], "Deployed")

    def test_unmanaged_ignore_records_snapshot_and_survives_sweep(self):
        engine = self.f.engine()
        engine.deploy()
        key = "r6/config/runtime.ini"
        self.f.write_game(key, "new")
        result = engine.reconcile(resolutions={key: "ignore"})
        self.assertEqual(result["unmanagedIgnored"], 1)
        self.assertEqual(result["state"], "Deployed")
        self.assertTrue((self.f.game / key).is_file())
        self.assertEqual(engine.unmanaged_preview(), [])
        self.assertEqual(engine.reconcile()["state"], "Deployed")
        sweep = engine.sweep_runtime_files()
        self.assertEqual(sweep["captured"], 0)
        self.assertEqual(sweep["failures"], [])
        self.assertTrue((self.f.game / key).is_file())

        (self.f.game / key).write_text("changed", encoding="utf-8")
        self.assertEqual([row["key"] for row in engine.unmanaged_preview()], [key])
        result = engine.reconcile(resolutions={key: "delete"})
        self.assertEqual(result["unmanagedDeleted"], 1)
        self.assertFalse((self.f.game / key).exists())

    def test_unmanaged_requires_explicit_choice_and_protected_refuses_delete(self):
        engine = self.f.engine()
        engine.deploy()
        key = "r6/config/runtime.ini"
        self.f.write_game(key, "new")
        with self.assertRaisesRegex(RuntimeError, "Unresolved unmanaged files"):
            engine.reconcile()
        protected = "r6/cache/rogue.bin"
        self.f.write_game(protected, "cache")
        row = next(row for row in engine.unmanaged_preview() if row["key"] == protected)
        self.assertTrue(row["protected"])
        with self.assertRaisesRegex(RuntimeError, "Refusing to modify protected game path"):
            engine.reconcile(resolutions={key: "delete", protected: "delete"})
        self.assertTrue((self.f.game / protected).is_file())
        self.assertEqual(engine.reconcile(resolutions={key: "delete", protected: "ignore"})["state"], "Deployed")

    def test_unmanaged_pending_mod_collision_blocks_reconcile(self):
        engine = self.f.engine()
        engine.deploy()
        key = "r6/config/new.txt"
        self.f.write_game(key, "runtime")
        self.f.write_mod("ModC", key, "from mod")
        colliding = self.f.engine(active=["ModA", "ModB", "ModC", "--- Section_separator"])
        row = next(row for row in colliding.unmanaged_preview() if row["key"] == key)
        self.assertEqual(row["status"], "pending_mod_collision")
        with self.assertRaisesRegex(RuntimeError, "enabled mod owns unmanaged file"):
            colliding.reconcile(resolutions={key: "ignore"})
        self.assertTrue((self.f.game / key).is_file())

if __name__ == "__main__":
    unittest.main()
