"""Hardlink-by-default policy and Overwrite-owned quiet behavior tests."""

import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from model.engines.scanner import classify_mutable, link_method_for_key  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"
OVER_KEY = "r6/storages/redscriptconfigframework/over.json"
OVER_REL = "r6/storages/RedscriptConfigFramework/Over.json"


class MutableRuleTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_mutable_extensions_use_hardlink_mode(self):
        rels = [
            "r6/config/a.ini",
            "r6/config/b.cfg",
            "r6/config/c.toml",
            "r6/config/d.sqlite",
            "r6/config/e.sqlite3",
            "r6/config/f.db",
        ]
        for idx, rel in enumerate(rels):
            self.f.write_mod("ModA", rel, f"state-{idx}")
            self.assertEqual(classify_mutable(rel.lower()), "config_state")
            self.assertEqual(link_method_for_key(rel.lower()), "hardlink")
        engine = self.f.engine()
        engine.deploy()
        manifest = engine.read_manifest()
        for rel in rels:
            info = manifest["entries"][rel]
            self.assertEqual(info["method"], "hardlink", rel)
            target = self.f.game / rel
            source = self.f.mods / "ModA" / rel
            self.assertEqual(target.stat().st_ino, source.stat().st_ino, rel)

    def test_static_json_yaml_assets_stay_hardlinked(self):
        for rel, text in (("r6/config/static.json", "{}"), ("r6/config/static.yaml", "a: 1")):
            self.f.write_mod("ModA", rel, text)
            self.assertIsNone(classify_mutable(rel.lower()))
            self.assertEqual(link_method_for_key(rel.lower()), "hardlink")
        engine = self.f.engine()
        engine.deploy()
        manifest = engine.read_manifest()
        for rel in ("r6/config/static.json", "r6/config/static.yaml"):
            info = manifest["entries"][rel]
            self.assertEqual(info["method"], "hardlink", rel)
            self.assertEqual(
                (self.f.game / rel).stat().st_ino,
                (self.f.mods / "ModA" / rel).stat().st_ino,
                rel,
            )

    def test_active_mod_in_place_edit_mutates_staging_without_drift(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        target.write_text('{"statementDay": 9}', encoding="utf-8")
        self.assertEqual(source.read_text(encoding="utf-8"), '{"statementDay": 9}')
        preview = engine.reconcile_preview()
        self.assertEqual(preview["external"], [])
        self.assertEqual(preview["counts"]["noops"] >= 1, True)
        self.assertEqual(engine.status()["state"], "Deployed")

    def test_overwrite_owned_hardlink_edits_stay_in_overwrite_quietly(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / OVER_REL
        overwrite = self.f.overwrite / OVER_REL
        self.assertEqual(engine.read_manifest()["entries"][OVER_KEY]["method"], "hardlink")
        self.assertEqual(target.stat().st_ino, overwrite.stat().st_ino)
        target.write_text('{"o": 2}', encoding="utf-8")
        self.assertEqual(overwrite.read_text(encoding="utf-8"), '{"o": 2}')
        preview = engine.reconcile_preview()
        self.assertNotIn(OVER_KEY, [row["key"] for row in preview["external"]])
        self.assertEqual(preview["counts"]["overwriteSyncs"], 0)
        result = engine.reconcile()
        self.assertEqual(result.get("runtimeOverwriteSynced", 0), 0)
        self.assertEqual(engine.read_manifest()["entries"][OVER_KEY]["method"], "hardlink")
        swept = engine.sweep_runtime_files()
        self.assertNotIn(OVER_KEY, swept.get("overwriteSynced", []))
        self.assertEqual(swept["captured"], 0)


if __name__ == "__main__":
    unittest.main()
