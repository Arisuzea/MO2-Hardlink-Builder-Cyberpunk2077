"""External Changes review, one-click actions, and safety guard tests."""

import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from controller import ui_format  # noqa: E402
from controller.external_rules import (  # noqa: E402
    apply_rules, format_rule_lines, load_rules, parse_rule_lines, save_rules,
)
from controller.review_state import MAPPED_LABEL, ReviewState, choices_for  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"
DB_KEY = "bin/x64/plugins/cyber_engine_tweaks/mods/testmod/db.sqlite3"
DB_REL = "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/db.sqlite3"


def atomic_text(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class ExternalChangeEngineTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def _deployed(self):
        engine = self.f.engine()
        engine.deploy()
        return engine

    def test_unresolved_rows_block_apply_and_preview_is_read_only(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        game_db = self.f.game / DB_REL
        atomic_text(game_rcf, '{"statementDay": 7}')
        atomic_text(game_db, "changed db")
        preview = engine.reconcile_preview()
        by_key = {row["key"]: row for row in preview["external"]}
        self.assertEqual(by_key[RCF_KEY]["status"], "refchange")
        self.assertEqual(by_key[DB_KEY]["status"], "refchange")
        self.assertEqual(preview["externalCounts"]["refchange"], 2)
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), '{"statementDay": 7}')
        self.assertFalse((self.f.state / "reports").exists())
        with self.assertRaises(RuntimeError):
            engine.reconcile()
        with self.assertRaises(RuntimeError):
            engine.reconcile(resolutions={RCF_KEY: "reuse"})
        result = engine.reconcile(resolutions={RCF_KEY: "reuse", DB_KEY: "reuse"})
        self.assertEqual(result["runtimeReused"], 2)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(game_db.read_text(encoding="utf-8"), "db")
        self.assertEqual(game_rcf.stat().st_ino,
                         (self.f.mods / "ModB" / RCF_REL).stat().st_ino)

    def test_overwrite_updates_staging_backups_and_keeps_runtime_state(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        game_db = self.f.game / DB_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        source_db = self.f.mods / "ModA" / DB_REL
        atomic_text(game_rcf, '{"statementDay": 7}')
        atomic_text(game_db, "changed db")
        result = engine.reconcile(resolutions={RCF_KEY: "overwrite", DB_KEY: "overwrite"})
        self.assertEqual(result["runtimeOverwrites"], 2)
        self.assertEqual(result["runtimeReplaced"], 2)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), '{"statementDay": 7}')
        self.assertEqual(source_db.read_text(encoding="utf-8"), "changed db")
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), '{"statementDay": 7}')
        self.assertEqual(game_db.read_text(encoding="utf-8"), "changed db")
        self.assertEqual(game_rcf.stat().st_ino, source_rcf.stat().st_ino)
        self.assertEqual(game_db.stat().st_ino, source_db.stat().st_ino)
        self.assertFalse(list((self.f.state / "reports").glob("reconcile-recovery-*")))
        backups = list((self.f.state / "reports").glob("runtime-replaced-*/" + RCF_REL))
        self.assertTrue(backups)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), '{"statementDay": 5}')
        manifest = engine.read_manifest()
        self.assertEqual(manifest["entries"][RCF_KEY]["method"], "hardlink")
        self.assertEqual(manifest["entries"][RCF_KEY]["size"], len('{"statementDay": 7}'))
        self.assertEqual(engine.reconcile_preview()["external"], [])
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_reuse_restores_staged_file_and_backs_up_game_copy(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        atomic_text(game_rcf, '{"statementDay": 7}')
        result = engine.reconcile(resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(result["runtimeBackups"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(game_rcf.stat().st_ino, source_rcf.stat().st_ino)
        backups = list((self.f.state / "reports").glob("runtime-backup-*/" + RCF_REL))
        self.assertTrue(backups)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), '{"statementDay": 7}')
        self.assertFalse(list((self.f.state / "reports").glob("reconcile-recovery-*")))
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_legacy_hardlink_entry_migrates_to_copy_without_mutating_source(self):
        engine = self._deployed()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        preview = engine.reconcile_preview()
        self.assertEqual(preview["external"], [])
        result = engine.reconcile()
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(target.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        self.assertEqual(source.read_text(encoding="utf-8"), '{"statementDay": 5}')
        entry = engine.read_manifest()["entries"][RCF_KEY]
        self.assertEqual(entry["method"], "hardlink")
        self.assertNotIn("targetSha256", entry)

    def test_legacy_hardlink_replaced_atomically_reuses_without_samefile_error(self):
        engine = self._deployed()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        atomic_text(target, "replacement")
        preview = engine.reconcile_preview()
        self.assertEqual(preview["external"][0]["status"], "refchange")
        result = engine.reconcile(resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(source.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(target.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        backups = list((self.f.state / "reports").glob("runtime-backup-*/" + RCF_REL))
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "replacement")

    def test_both_changed_and_keep_maps_to_overwrite(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        atomic_text(game_rcf, "runtime wins")
        atomic_text(source_rcf, "mod updated")
        preview = engine.reconcile_preview()
        row = [r for r in preview["external"] if r["key"] == RCF_KEY][0]
        self.assertEqual(row["status"], "both_changed")
        self.assertTrue(row["sourceChanged"])
        result = engine.reconcile(resolutions={RCF_KEY: "keep"})
        self.assertEqual(result["runtimeKeepMapped"], 1)
        self.assertIn(RCF_KEY, result["mappedKeys"])
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), "runtime wins")
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), "runtime wins")
        self.assertEqual(game_rcf.stat().st_ino, source_rcf.stat().st_ino)
        backups = list((self.f.state / "reports").glob("runtime-replaced-*/" + RCF_REL))
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "mod updated")
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_deleted_at_runtime_keep_warns_and_recreated_file_is_swept_later(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        game_rcf.unlink()
        backup = self.f.state / "backups" / RCF_KEY
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text("vanilla", encoding="utf-8")
        preview = engine.reconcile_preview()
        row = [r for r in preview["external"] if r["key"] == RCF_KEY][0]
        self.assertEqual(row["status"], "deleted_runtime")
        self.assertTrue(any("ModA" in warning for warning in row["fallbackWarnings"]))
        self.assertTrue(any("Vanilla backup" in warning for warning in row["fallbackWarnings"]))
        with self.assertRaises(RuntimeError):
            engine.reconcile(resolutions={RCF_KEY: "overwrite"})
        result = engine.reconcile(resolutions={RCF_KEY: "keep"})
        self.assertEqual(result["runtimeKept"], 1)
        self.assertFalse(game_rcf.exists())
        self.assertFalse(source_rcf.exists())
        deleted = list((self.f.state / "reports").glob("runtime-deleted-*/" + RCF_REL))
        self.assertTrue(deleted)
        self.assertEqual(deleted[0].read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertNotIn(RCF_KEY, engine.read_manifest()["entries"])
        self.assertGreaterEqual(len(result["deletedFallbackWarnings"]), 2)
        self.assertFalse((self.f.game / RCF_REL).exists())
        game_rcf.write_text("recreated", encoding="utf-8")
        swept = engine.sweep_runtime_files()
        self.assertEqual(swept["captured"], 0)
        self.assertIn(RCF_KEY, swept["blocked"])
        self.assertTrue(any(
            item["key"] == RCF_KEY and item["mod"] in ("ModA", "ModB")
            for item in swept["pendingModCollisions"]
        ))
        manifest = engine.read_manifest()
        self.assertNotIn(RCF_KEY, manifest["entries"])
        self.assertTrue(game_rcf.is_file())
        self.assertFalse((self.f.overwrite / RCF_REL).exists())

    def test_deleted_at_runtime_reuse_restores_staged_file(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        game_rcf.unlink()
        result = engine.reconcile(resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_restore_overwrite_owned_copy_uses_runtime_replaced(self):
        engine = self._deployed()
        rel = "r6/storages/RedscriptConfigFramework/RuntimeState.json"
        key = rel.lower()
        self.f.write_game(rel, '{"v": 1}')
        swept = engine.sweep_runtime_files()
        self.assertEqual(swept["captured"], 1)
        game_copy = self.f.game / rel
        over_copy = self.f.overwrite / rel
        self.assertEqual(game_copy.stat().st_ino, over_copy.stat().st_ino)
        self.assertEqual(engine.read_manifest()["entries"][key]["method"], "hardlink")
        self.assertEqual(over_copy.read_text(encoding="utf-8"), '{"v": 1}')
        game_copy.write_text('{"v": 2}', encoding="utf-8")
        self.assertEqual(over_copy.read_text(encoding="utf-8"), '{"v": 2}')
        result = engine.restore()
        self.assertNotIn(key, result["runtime_replaced"])
        self.assertFalse(game_copy.exists())
        self.assertEqual(over_copy.read_text(encoding="utf-8"), '{"v": 2}')
        self.assertFalse(list((self.f.state / "reports").glob("runtime-replaced-*/" + rel)))

    def test_restore_overwrite_owned_copy_replaces_without_backup(self):
        engine = self.f.engine()
        engine.deploy()
        rel = "r6/config/owcopy.txt"
        game = self.f.game / rel
        over = self.f.overwrite / rel
        self.f.write_game(rel, "runtime1")
        real_link = os.link

        def flaky_link(src, dst, *args, **kwargs):
            if str(dst).lower().endswith("owcopy.txt"):
                raise OSError("simulated hardlink failure")
            return real_link(src, dst, *args, **kwargs)

        with mock.patch("os.link", side_effect=flaky_link):
            swept = engine.sweep_runtime_files()
        self.assertEqual(swept["captured"], 1)
        self.assertEqual(engine.read_manifest()["entries"][rel]["method"], "copy")
        self.assertNotEqual(game.stat().st_ino, over.stat().st_ino)
        tmp = game.with_name("game.tmp")
        tmp.write_text("runtime2", encoding="utf-8")
        os.replace(tmp, game)
        result = engine.restore()
        self.assertIn(rel, result["runtime_replaced"])
        self.assertEqual(over.read_text(encoding="utf-8"), "runtime2")
        self.assertFalse(game.exists())
        self.assertFalse(list((self.f.state / "reports").glob("runtime-replaced-*")))

    def test_restore_mod_sourced_copy_collision_overwrites_existing(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        atomic_text(game_rcf, "runtime")
        existing = self.f.overwrite / RCF_REL
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_text("existing", encoding="utf-8")
        result = engine.restore()
        self.assertEqual(result["overwrite_conflicts"], [])
        self.assertEqual(existing.read_text(encoding="utf-8"), "runtime")
        self.assertFalse(game_rcf.exists())
        self.assertFalse(list((self.f.state / "reports").glob("overwrite-conflicts-*")))

    def test_toctou_mismatch_reflags_row_without_overwriting_newer_data(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        atomic_text(game_rcf, "runtime-v1")
        real_plan = engine._plan_reconcile

        def racing_plan(manifest, desired, target_paths):
            plan = real_plan(manifest, desired, target_paths)
            atomic_text(game_rcf, "runtime-v2")
            return plan

        with mock.patch.object(engine, "_plan_reconcile", side_effect=racing_plan):
            result = engine.reconcile(resolutions={RCF_KEY: "reuse"})
        self.assertIn(RCF_KEY, result["reflagged"])
        self.assertIn(RCF_KEY, result["conflicts"])
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), "runtime-v2")
        self.assertEqual(engine.status()["state"], "Dirty")

    def test_locked_file_failure_leaves_staging_intact_and_cleans_temp(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        atomic_text(game_rcf, "runtime")
        with mock.patch.object(engine, "_atomic_copy_file", side_effect=PermissionError("locked")):
            result = engine.reconcile(resolutions={RCF_KEY: "overwrite"})
        self.assertIn(RCF_KEY, result["conflicts"])
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), "runtime")
        self.assertEqual(engine.status()["state"], "Dirty")

        src = self.f.root / "atomic_src.txt"
        dst = self.f.root / "atomic_dst.txt"
        src.write_text("new", encoding="utf-8")
        dst.write_text("old", encoding="utf-8")
        with mock.patch("os.replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                engine._atomic_copy_file(src, dst)
        self.assertEqual(dst.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(dst.parent.glob(dst.name + ".tmp-*")), [])

    def test_zero_byte_read_only_and_diff_skips(self):
        self.f.write_mod("ModA", "r6/storages/RedscriptConfigFramework/Zero.json", "")
        engine = self._deployed()
        zero_rel = "r6/storages/RedscriptConfigFramework/Zero.json"
        zero_key = zero_rel.lower()
        game_zero = self.f.game / zero_rel
        source_zero = self.f.mods / "ModA" / zero_rel
        self.assertEqual(game_zero.stat().st_size, 0)
        self.assertEqual(game_zero.stat().st_ino, source_zero.stat().st_ino)
        game_zero.write_text("changed", encoding="utf-8")
        self.assertEqual(source_zero.read_text(encoding="utf-8"), "changed")
        game_rcf = self.f.game / RCF_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        game_rcf.write_text("runtime", encoding="utf-8")
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), "runtime")
        os.chmod(game_rcf, stat.S_IREAD)
        result = engine.reconcile(resolutions={zero_key: "reuse", RCF_KEY: "reuse"})
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["runtimeReused"], 0)
        self.assertEqual(source_zero.read_text(encoding="utf-8"), "changed")
        self.assertEqual(source_rcf.read_text(encoding="utf-8"), "runtime")
        os.chmod(game_rcf, stat.S_IREAD | stat.S_IWRITE)

        large = self.f.root / "large.txt"
        large.write_bytes(b"a" * (1024 * 1024 + 1))
        binary = self.f.root / "binary.txt"
        binary.write_bytes(b"a\x00b")
        utf = self.f.root / "latin.txt"
        utf.write_bytes(b"\xff\xfe\xfd")
        other = self.f.root / "other.txt"
        other.write_text("same", encoding="utf-8")
        same = self.f.root / "same.txt"
        same.write_text("same", encoding="utf-8")
        self.assertIn("Large file", engine._diff_preview(large, other)[1])
        self.assertIn("Binary file", engine._diff_preview(binary, other)[1])
        self.assertIn("Non-UTF-8", engine._diff_preview(utf, other)[1])
        self.assertEqual(engine._diff_preview(same, other), ("", ""))

    def test_case_insensitive_scope_matches_lowercase_key(self):
        engine = self._deployed()
        game_rcf = self.f.game / RCF_REL
        source_rcf = self.f.mods / "ModB" / RCF_REL
        atomic_text(game_rcf, "runtime")
        result = engine.reconcile([RCF_KEY.upper()], resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(game_rcf.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(game_rcf.stat().st_ino, source_rcf.stat().st_ino)


class ExternalReviewModelTests(unittest.TestCase):
    def _row(self, key, status, path):
        return {
            "key": key, "path": path, "mod": "ModA", "status": status,
            "stagingPath": f"D:\\Mods\\ModA\\{path}",
            "stagingMod": "ModA", "stagingSize": 10, "stagingMtimeNs": 1,
            "gameSize": 12 if status != "deleted_runtime" else None,
            "gameMtimeNs": 2 if status != "deleted_runtime" else None,
            "stagingInModFolder": True, "diff": "", "diffNote": "",
            "fallbackWarnings": [], "sourceChanged": status == "both_changed",
        }

    def test_review_state_unresolved_batch_group_mapping(self):
        rows = [
            self._row("a.sqlite3", "runtime_modified", "a.sqlite3"),
            self._row("b.sqlite3", "runtime_modified", "b.sqlite3"),
            self._row("c.json", "deleted_runtime", "c.json"),
            self._row("d.json", "both_changed", "d.json"),
        ]
        state = ReviewState(rows)
        self.assertTrue(state.can_apply)
        self.assertEqual(state.unresolved_keys(), [])
        self.assertEqual(state.effective("a.sqlite3"), "overwrite")
        self.assertEqual(state.effective("d.json"), "overwrite")
        self.assertEqual(state.effective("c.json"), "reuse")
        self.assertNotIn("keep", choices_for(rows[0]))
        self.assertFalse(state.click("d.json", "keep"))
        self.assertEqual(state.effective("d.json"), "overwrite")
        state.click("a.sqlite3", "reuse")
        self.assertEqual(state.effective("a.sqlite3"), "reuse")
        state.click("c.json", "keep")
        self.assertEqual(state.effective("c.json"), "keep")
        self.assertIn("Resolved: 4 / 4", state.summary_text())

    def test_sticky_rules_empty_by_default_status_scoped_and_removable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "external_rules.json"
            self.assertEqual(load_rules(path), [])
            rules = [
                {"status": "runtime_modified", "action": "reuse", "pattern": "*.sqlite3", "label": "sql-rule"},
                {"status": "both_changed", "action": "overwrite", "pattern": "*.sqlite3", "label": "both-rule"},
                {"status": "deleted_runtime", "action": "overwrite", "pattern": "*.json", "label": "bad"},
            ]
            save_rules(path, rules)
            loaded = load_rules(path)
            self.assertEqual(len(loaded), 2)
            self.assertEqual(format_rule_lines(loaded).count("\n"), 1)
            self.assertEqual(parse_rule_lines(format_rule_lines(loaded)), loaded)
            rows = [
                self._row("mod.sqlite3", "runtime_modified", "mod.sqlite3"),
                self._row("mod2.sqlite3", "both_changed", "mod2.sqlite3"),
                self._row("cfg.json", "runtime_modified", "cfg.json"),
                self._row("gone.sqlite3", "deleted_runtime", "gone.sqlite3"),
            ]
            applied = apply_rules(rows, loaded)
            self.assertEqual(applied[0]["matchedRule"], "sql-rule")
            self.assertEqual(applied[1]["matchedRule"], "both-rule")
            self.assertIsNone(applied[2]["matchedRule"])
            self.assertIsNone(applied[3]["matchedRule"])
            state = ReviewState(rows, loaded)
            self.assertTrue(state.is_resolved("mod.sqlite3"))
            self.assertTrue(state.is_resolved("mod2.sqlite3"))
            self.assertTrue(state.is_resolved("cfg.json"))
            self.assertTrue(state.is_resolved("gone.sqlite3"))
            self.assertEqual(state.effective("mod.sqlite3"), "reuse")
            self.assertEqual(state.effective("cfg.json"), "overwrite")
            state.click("mod.sqlite3", "overwrite")
            self.assertEqual(state.effective("mod.sqlite3"), "overwrite")
            save_rules(path, [])
            self.assertEqual(load_rules(path), [])

    def test_build_reconcile_preview_groups_and_badges(self):
        rows = [
            self._row("a.sqlite3", "runtime_modified", "a.sqlite3"),
            self._row("b.sqlite3", "runtime_modified", "b.sqlite3"),
            self._row("c.json", "runtime_modified", "c.json"),
            self._row("gone.json", "deleted_runtime", "gone.json"),
        ]
        plan = {
            "state": "Deployed",
            "counts": {"adds": 1, "replaces": 2, "repairs": 0, "removes": 1, "noops": 5, "migrations": 0},
            "external": rows,
            "externalCounts": {"runtime_modified": 3, "both_changed": 0, "deleted_runtime": 1},
            "modlist": {"display": "mod: LoadOrder", "origin": "mod", "warnings": [], "missingArchives": [], "staleArchives": []},
            "generatedChanged": False,
        }
        rules = [{"status": "runtime_modified", "action": "reuse", "pattern": "*.sqlite3", "label": "sql-rule"}]
        model = ui_format.build_reconcile_preview(plan, "Main", r"D:\Game", "Deployed", rules)
        self.assertEqual(model.title, "Redeploy Review")
        self.assertEqual(model.confirm_label, "Apply / Redeploy")
        self.assertTrue(model.can_confirm)
        self.assertEqual(model.review.rows[0].matched_rule, "sql-rule")
        self.assertEqual(model.review.rows[0].default_action, "reuse")
        self.assertTrue(model.review.rows[0].in_mod_folder)
        labels = [group.label for group in model.review.groups]
        self.assertIn("2 x *.sqlite3 - Runtime modified", labels)
        self.assertTrue(any("prefilled defaults" in w for w in model.warnings))
        self.assertIn("Runtime modified", model.details)
        self.assertNotIn("{'", model.details)
        rows_dict = dict(model.rows)
        self.assertEqual(rows_dict["Archive modlist source"], "mod: LoadOrder")
        self.assertEqual(rows_dict["External changes"],
                         "4 (3 Runtime modified, 0 Broken hardlink, 0 Both changed, 1 Deleted at runtime, 0 Staging source missing)")


if __name__ == "__main__":
    unittest.main()
