"""End-to-end deploy -> redeploy -> restore safety net for the shipped engine.

Runs on temporary folders only and asserts the game folder and mod sources
come back byte-identical after a full lifecycle.
"""

import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture, tree_hash  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_deploy_redeploy_restore_roundtrip_leaves_game_and_mods_identical(self):
        game_before = tree_hash(self.f.game)
        mods_before = tree_hash(self.f.mods)

        first = self.f.engine(active=["ModA", "ModB", "--- Section_separator"])
        self.assertEqual(first.deploy()["state"], "Deployed")
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertNotEqual(tree_hash(self.f.game), game_before)

        reordered = self.f.engine(active=["ModB", "ModA", "--- Section_separator"])
        result = reordered.reconcile()
        self.assertGreaterEqual(result["replaces"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 4}')
        self.assertEqual((self.f.game / RCF_REL).stat().st_ino,
                         (self.f.mods / "ModA" / RCF_REL).stat().st_ino)
        self.assertEqual(reordered.status()["state"], "Deployed")

        restored = reordered.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertEqual(tree_hash(self.f.mods), mods_before)
        self.assertEqual(reordered.status()["state"], "Clean")


if __name__ == "__main__":
    unittest.main()
