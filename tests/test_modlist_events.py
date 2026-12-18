"""Phase 2 tests: scoped pending diff and modlist affected-key helpers."""

import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from model.engines.scanner import collect_mod_keys, manifest_keys_for_mod  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"


class ModlistEventTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_collect_mod_keys_uses_shared_path_rules(self):
        self.f.write_mod("ModA", "README.txt", "root doc")
        self.f.write_mod("ModA", "r6/config/notes.txt", "notes")
        self.f.write_mod("ModA", "loose.archive", "archive")
        engine = self.f.engine()
        keys = collect_mod_keys(self.f.mods, "ModA", engine._harvest_filter())
        self.assertIn("r6/config/notes.txt", keys)
        self.assertIn("archive/pc/mod/loose.archive", keys)
        self.assertNotIn("readme.txt", keys)
        self.assertNotIn("archive/pc/mod/modlist.txt", keys)

    def test_manifest_keys_for_removed_mod(self):
        engine = self.f.engine()
        engine.deploy()
        manifest = engine.read_manifest()
        keys = manifest_keys_for_mod(manifest, "ModB")
        self.assertIn(RCF_KEY, keys)
        self.assertIn("archive/pc/mod/b.archive", keys)
        self.assertEqual(manifest_keys_for_mod(manifest, "MissingMod"), set())

    def test_pending_diff_is_scoped_and_read_only(self):
        engine = self.f.engine()
        engine.deploy()
        self.assertEqual(engine.pending_diff([RCF_KEY]), [])
        (self.f.mods / "ModB" / RCF_REL).unlink()
        pending = engine.pending_diff([RCF_KEY])
        self.assertEqual(pending, [RCF_KEY])
        self.assertEqual(engine.pending_diff(["r6/config/unrelated.txt"]), [])
        self.assertEqual(engine.status()["state"], "Dirty")


if __name__ == "__main__":
    unittest.main()
