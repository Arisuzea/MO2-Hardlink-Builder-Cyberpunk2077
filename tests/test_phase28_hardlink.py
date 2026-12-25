"""Phase 2.8 hardlink-by-default, external status, and metadata tests."""

import ast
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

from tests.test_phase1 import Fixture, tree_hash  # noqa: E402
from model.engines.scanner import link_method_for_key  # noqa: E402
from model.engines.path_utils import ensure_long_path  # noqa: E402
from controller import ui_format  # noqa: E402
from controller.review_state import choices_for, default_action  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"
INI_REL = "r6/config/a.ini"


def atomic_text(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


class Phase28HardlinkTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def _deployed(self, f=None):
        f = f or self.f
        engine = f.engine()
        engine.deploy()
        return engine

    def test_all_mod_files_default_to_hardlink_zero_copies(self):
        rels = [
            "bin/x64/plugins/cyber_engine_tweaks/mods/TestMod/state.ini",
            "red4ext/plugins/TestMod/config.toml",
            "r6/storages/RedscriptConfigFramework/state.sqlite3",
            "r6/cache/tweakdb.db",
            "r6/config/a.cfg",
            "r6/config/b.sqlite",
            "r6/config/static.json",
            "r6/config/static.yaml",
            "bin/x64/tool.exe",
        ]
        for idx, rel in enumerate(rels):
            self.f.write_mod("ModA", rel, f"payload-{idx}")
            self.assertEqual(link_method_for_key(rel.lower()), "hardlink", rel)
        self.f.write_mod("ModA", "bin/x64/Cyberpunk2077.exe", "modded-exe")
        engine = self.f.engine()
        plan = engine.dry_run()
        self.assertEqual(plan["stats"]["computed_copies"], 0)
        self.assertEqual(plan["stats"]["hardlinks"], len(plan["entries"]))
        result = engine.deploy()
        self.assertEqual(result["copies"], 0)
        self.assertEqual(result["fallback_copies"], 0)
        manifest = engine.read_manifest()
        for key, info in manifest["entries"].items():
            self.assertEqual(info["method"], "hardlink", key)
            self.assertEqual((self.f.game / info["preferredPath"]).stat().st_ino,
                             Path(info["source"]).stat().st_ino, key)
        modlist = manifest["generated"]["archive/pc/mod/modlist.txt"]
        self.assertEqual(modlist["method"], "copy")
        self.assertNotEqual((self.f.game / "archive/pc/mod/modlist.txt").stat().st_ino,
                            (self.f.overwrite / "archive/pc/mod/modlist.txt").stat().st_ino)

        f2 = Fixture()
        self.addCleanup(f2.cleanup)
        f2.write_mod("ModA", "r6/config/Fallback.txt", "fallback")
        real_link = os.link

        def flaky_link(src, dst, *args, **kwargs):
            if str(dst).lower().endswith("fallback.txt"):
                raise OSError("simulated cross-volume hardlink failure")
            return real_link(src, dst, *args, **kwargs)

        engine2 = f2.engine()
        with mock.patch("os.link", side_effect=flaky_link):
            result2 = engine2.deploy()
        info2 = engine2.read_manifest()["entries"]["r6/config/fallback.txt"]
        self.assertEqual(info2["method"], "copy")
        self.assertTrue(info2["fallbackReason"])
        self.assertEqual(result2["fallback_copies"], 1)
        self.assertNotEqual((f2.game / "r6/config/Fallback.txt").stat().st_ino,
                            (f2.mods / "ModA/r6/config/Fallback.txt").stat().st_ino)

    def test_in_place_hardlink_edit_ignored_no_drift(self):
        self.f.write_mod("ModA", INI_REL, "state=1")
        self.f.write_mod("ModA", "r6/config/state.sqlite3", "sqlite-1")
        engine = self._deployed()
        ini_game = self.f.game / INI_REL
        ini_source = self.f.mods / "ModA" / INI_REL
        sql_game = self.f.game / "r6/config/state.sqlite3"
        sql_source = self.f.mods / "ModA/r6/config/state.sqlite3"
        self.assertEqual(ini_game.stat().st_ino, ini_source.stat().st_ino)
        self.assertEqual(sql_game.stat().st_ino, sql_source.stat().st_ino)
        ini_game.write_text("state=2", encoding="utf-8")
        sql_game.write_text("sqlite-2", encoding="utf-8")
        self.assertEqual(ini_source.read_text(encoding="utf-8"), "state=2")
        self.assertEqual(sql_source.read_text(encoding="utf-8"), "sqlite-2")
        preview = engine.reconcile_preview()
        self.assertEqual(preview["external"], [])
        self.assertEqual(engine.indicator_counts()["drift"], 0)
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_mo2_replace_update_relinks_silently(self):
        engine = self._deployed()
        target = self.f.game / RCF_REL
        old_source = self.f.mods / "ModB" / RCF_REL
        old_info = engine.read_manifest()["entries"][RCF_KEY]
        old_inode = target.stat().st_ino
        old_source.unlink()
        self.assertEqual(target.stat().st_nlink, 1)
        self.assertEqual(target.stat().st_ino, old_inode)
        self.assertEqual(old_inode, old_info["inode"])
        self.f.write_mod("ModC", RCF_REL, '{"statementDay": 8}')
        engine.active_mods = ["ModA", "ModB", "ModC"]
        preview = engine.reconcile_preview([RCF_KEY])
        self.assertEqual(preview["external"], [])
        self.assertGreaterEqual(preview["counts"]["replaces"], 1)
        self.assertFalse(any(row["status"] == "refchange" for row in preview["external"]))
        restored = engine.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertFalse(target.exists())

        f2 = Fixture()
        self.addCleanup(f2.cleanup)
        engine2 = self._deployed(f2)
        target2 = f2.game / RCF_REL
        source2 = f2.mods / "ModB" / RCF_REL
        atomic_text(source2, "mo2 replace updated")
        self.assertNotEqual(target2.stat().st_ino, source2.stat().st_ino)
        preview2 = engine2.reconcile_preview([RCF_KEY])
        self.assertEqual(preview2["external"], [])
        self.assertGreaterEqual(preview2["counts"]["repairs"], 1)
        result2 = engine2.reconcile([RCF_KEY])
        self.assertEqual(result2["conflicts"], [])
        self.assertEqual(target2.stat().st_ino, source2.stat().st_ino)
        self.assertEqual(target2.read_text(encoding="utf-8"), "mo2 replace updated")
        self.assertEqual(engine2.read_manifest()["entries"][RCF_KEY]["method"], "hardlink")

    def test_broken_link_refchange_flagged(self):
        engine = self._deployed()
        game = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        atomic_text(game, "runtime replacement")
        preview = engine.reconcile_preview([RCF_KEY])
        row = preview["external"][0]
        self.assertEqual(row["status"], "refchange")
        self.assertEqual(default_action(row), "overwrite")
        self.assertEqual(choices_for(row), ("overwrite", "reuse"))
        with self.assertRaises(RuntimeError):
            engine.reconcile([RCF_KEY])
        result = engine.reconcile([RCF_KEY], resolutions={RCF_KEY: "overwrite"})
        self.assertEqual(result["runtimeOverwrites"], 1)
        self.assertEqual(game.read_text(encoding="utf-8"), "runtime replacement")
        self.assertEqual(source.read_text(encoding="utf-8"), "runtime replacement")
        self.assertEqual(game.stat().st_ino, source.stat().st_ino)
        backup = list((self.f.state / "reports").glob("runtime-replaced-*/" + RCF_REL))[0]
        self.assertEqual(backup.read_text(encoding="utf-8"), '{"statementDay": 5}')

        f2 = Fixture()
        self.addCleanup(f2.cleanup)
        engine2 = self._deployed(f2)
        game2 = f2.game / RCF_REL
        source2 = f2.mods / "ModB" / RCF_REL
        atomic_text(game2, "replacement game file")
        result2 = engine2.reconcile([RCF_KEY], resolutions={RCF_KEY: "reuse"})
        self.assertEqual(result2["runtimeReused"], 1)
        self.assertEqual(game2.read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual(game2.stat().st_ino, source2.stat().st_ino)
        backup2 = list((f2.state / "reports").glob("runtime-backup-*/" + RCF_REL))[0]
        self.assertEqual(backup2.read_text(encoding="utf-8"), "replacement game file")

    def test_both_changed_flagged(self):
        engine = self._deployed()
        game = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        atomic_text(game, "runtime wins")
        atomic_text(source, "mod updated")
        preview = engine.reconcile_preview([RCF_KEY])
        row = preview["external"][0]
        self.assertEqual(row["status"], "both_changed")
        self.assertTrue(row["sourceChanged"])
        self.assertEqual(default_action(row), "overwrite")
        self.assertEqual(choices_for(row), ("overwrite", "reuse"))
        result = engine.reconcile([RCF_KEY], resolutions={RCF_KEY: "overwrite"})
        self.assertEqual(result["runtimeOverwrites"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(source.read_text(encoding="utf-8"), "runtime wins")
        self.assertEqual(game.read_text(encoding="utf-8"), "runtime wins")
        self.assertEqual(game.stat().st_ino, source.stat().st_ino)
        backup = list((self.f.state / "reports").glob("runtime-replaced-*/" + RCF_REL))[0]
        self.assertEqual(backup.read_text(encoding="utf-8"), "mod updated")

    def test_deleted_runtime_flagged_and_restorable(self):
        self.f.write_mod("ModA", INI_REL, "state=1")
        engine = self._deployed()
        game = self.f.game / INI_REL
        source = self.f.mods / "ModA" / INI_REL
        game.unlink()
        preview = engine.reconcile_preview([INI_REL])
        row = preview["external"][0]
        self.assertEqual(row["status"], "deleted_runtime")
        self.assertEqual(default_action(row), "reuse")
        self.assertEqual(choices_for(row), ("reuse", "keep"))
        result = engine.reconcile([INI_REL], resolutions={INI_REL: "reuse"})
        self.assertEqual(result["runtimeReused"], 1)
        self.assertEqual(game.read_text(encoding="utf-8"), "state=1")
        self.assertEqual(game.stat().st_ino, source.stat().st_ino)

    def test_srcdeleted_flagged(self):
        self.f.write_mod("ModA", "bin/x64/Cyberpunk2077.exe", "modded-exe")
        engine = self._deployed()
        key = "bin/x64/cyberpunk2077.exe"
        game = self.f.game / "bin/x64/Cyberpunk2077.exe"
        source = self.f.mods / "ModA/bin/x64/Cyberpunk2077.exe"
        manifest = engine.read_manifest()
        manifest.get("backups", {}).pop(key, None)
        (self.f.state / "manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )
        backup = self.f.state / "backups" / key
        if backup.exists():
            backup.unlink()
        source.unlink()
        self.assertTrue(game.is_file())
        preview = engine.reconcile_preview(["bin/x64/Cyberpunk2077.exe"])
        row = preview["external"][0]
        self.assertEqual(row["status"], "srcdeleted")
        self.assertTrue(row["baseline"])
        self.assertTrue(row["deleteBlocked"])
        self.assertEqual(choices_for(row), ("move_overwrite",))
        self.assertEqual(default_action(row), "move_overwrite")
        with self.assertRaises(RuntimeError):
            engine.reconcile(
                ["bin/x64/Cyberpunk2077.exe"],
                resolutions={"bin/x64/cyberpunk2077.exe": "delete"},
            )
        self.assertTrue(game.is_file())
        self.assertEqual(game.read_text(encoding="utf-8"), "modded-exe")

    def test_author_metadata_is_reiixz_arisuzea(self):
        expected = "ReiiXz / Arisuzea"
        for rel in ("__init__.py", "fallback_tools.py"):
            tree = ast.parse((PLUGIN / rel).read_text(encoding="utf-8"))
            values = []
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "author":
                    for child in ast.walk(node):
                        if isinstance(child, ast.Return) and isinstance(child.value, ast.Constant):
                            values.append(child.value.value)
            self.assertIn(expected, values, rel)
        readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        self.assertIn(expected, readme)
        self.assertIn("Vladmir74", readme)

    def test_proof_tokens_refchange_srcdeleted_fallback_and_modlist(self):
        self.assertEqual(ui_format.proof_tokens({"path": "r6/config/a.ini", "status": "runtime_modified",
                                                 "method": "hardlink", "st_nlink": 2}), ["HL · nlink 2"])
        self.assertEqual(ui_format.proof_tokens({"path": "r6/config/a.ini", "status": "runtime_modified",
                                                 "method": "hardlink", "st_nlink": 1}), ["HL · orphaned"])
        self.assertEqual(ui_format.proof_tokens({"path": "r6/config/a.ini", "status": "refchange",
                                                 "method": "hardlink", "st_nlink": 2}), ["HL · broken"])
        self.assertEqual(ui_format.proof_tokens({"path": "r6/config/a.ini", "status": "deleted_runtime"}),
                         ["DEL · missing"])
        self.assertEqual(ui_format.proof_tokens({"path": "r6/config/a.ini", "status": "srcdeleted"}),
                         ["SRC · missing"])
        fallback = ui_format.proof_tokens({"path": "r6/config/a.ini", "status": "runtime_modified",
                                           "method": "copy", "fallbackReason": "OSError: cross-volume"})
        self.assertIn("CP · fallback", fallback)
        modlist = ui_format.proof_tokens({"path": "archive/pc/mod/modlist.txt", "status": "runtime_modified"})
        self.assertEqual(modlist, ["GEN · modlist"])

    def test_is_dirty_handles_long_source_path(self):
        parts = ["r6", "tweaks"] + ["longsegment"] * 10 + ["payload.yaml"]
        rel = "/".join(parts)
        while len(str(self.f.mods / "ModA" / rel)) < 270:
            parts.insert(2, "longsegment")
            rel = "/".join(parts)
        src = self.f.mods / "ModA" / rel
        src.parent.mkdir(parents=True, exist_ok=True)
        Path(ensure_long_path(src)).write_text("payload", encoding="utf-8")
        self.assertGreaterEqual(len(str(src)), 260)
        engine = self.f.engine()
        result = engine.deploy()
        self.assertEqual(result["state"], "Deployed")
        manifest = engine.read_manifest()
        self.assertGreaterEqual(len(manifest["entries"][rel]["source"]), 260)
        target = self.f.game / rel
        self.assertTrue(Path(ensure_long_path(target)).is_file())

        calls = []
        real = ensure_long_path

        def record(path):
            calls.append(Path(path))
            return real(path)

        with mock.patch("model.engines.deploy_engine.ensure_long_path", side_effect=record):
            self.assertEqual(engine.status()["state"], "Deployed")
        self.assertIn(src, calls)

        restored = engine.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertFalse(Path(ensure_long_path(target)).exists())
        self.assertTrue(Path(ensure_long_path(src)).is_file())

    def test_dirty_status_reports_reason_and_toolbar_uses_unresolved_wording(self):
        engine = self._deployed()
        source = Path(engine.read_manifest()["entries"][RCF_KEY]["source"])
        source.unlink()
        status = engine.status()
        self.assertEqual(status["state"], "Dirty")
        self.assertIn("source_missing", status["dirtyReason"])
        toolbar = ui_format.build_toolbar_state(
            "Dirty", "Main", str(self.f.game), 0, 0, 0, 0, 0, "",
            status["dirtyReason"],
        )
        self.assertEqual(toolbar.status_text, "Cyberpunk 2077: Unmanaged files on game root")
        self.assertNotIn("source_missing", toolbar.status_text)
        self.assertNotIn("source_missing", toolbar.primary_tooltip)
        self.assertTrue(toolbar.primary_tooltip.startswith("There are unresolved files"))


if __name__ == "__main__":
    unittest.main()
