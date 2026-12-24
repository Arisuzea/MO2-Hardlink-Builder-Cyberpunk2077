"""End-to-end deploy -> redeploy -> restore safety net for the shipped engine.

Runs on temporary folders only and asserts the game folder and mod sources
come back byte-identical after a full lifecycle, including a vanilla override,
a mod removed between deploy and redeploy, and a runtime-created file.
"""

import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture, tree_dirs, tree_hash  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"
VANILLA_REL = "bin/x64/vanilla.dll"


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_deploy_redeploy_restore_roundtrip_leaves_game_and_mods_identical(self):
        self.f.write_game(VANILLA_REL, "vanilla")
        self.f.write_mod("ModA", VANILLA_REL, "modded")
        self.f.write_mod("ModC", "r6/config/from_c.txt", "from C")
        game_before = tree_hash(self.f.game)
        game_dirs_before = tree_dirs(self.f.game)
        mods_before = tree_hash(self.f.mods)
        mods_dirs_before = tree_dirs(self.f.mods)

        first = self.f.engine(active=["ModA", "ModB", "ModC", "--- Section_separator"])
        self.assertEqual(first.deploy()["state"], "Deployed")
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 5}')
        self.assertEqual((self.f.game / VANILLA_REL).read_text(encoding="utf-8"), "modded")
        self.assertEqual((self.f.state / "backups" / VANILLA_REL).read_text(encoding="utf-8"), "vanilla")
        self.assertTrue((self.f.game / "r6/config/from_c.txt").is_file())
        self.assertNotEqual(tree_hash(self.f.game), game_before)

        # Reorder swaps the RCF winner; removing ModC drops its deployed file.
        (self.f.mods / "ModC/r6/config/from_c.txt").unlink()
        mods_after_removal = tree_hash(self.f.mods)
        mods_dirs_after_removal = tree_dirs(self.f.mods)
        reordered = self.f.engine(active=["ModB", "ModA", "--- Section_separator"])
        result = reordered.reconcile(resolutions={"r6/config/from_c.txt": "move_overwrite"})
        self.assertGreaterEqual(result["replaces"], 1)
        self.assertEqual(result["conflicts"], [])
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 4}')
        self.assertEqual((self.f.game / RCF_REL).stat().st_ino,
                         (self.f.mods / "ModA" / RCF_REL).stat().st_ino)
        self.assertFalse((self.f.game / "r6/config/from_c.txt").exists())
        self.assertEqual((self.f.overwrite / "r6/config/from_c.txt").read_text(encoding="utf-8"), "from C")
        self.assertEqual(reordered.status()["state"], "Deployed")

        runtime_rel = "r6/storages/RedscriptConfigFramework/Runtime.json"
        self.f.write_game(runtime_rel, '{"runtime": 1}')
        restored = reordered.restore()
        self.assertEqual(restored["state"], "Clean")
        self.assertEqual(tree_hash(self.f.game), game_before)
        self.assertEqual(tree_dirs(self.f.game), game_dirs_before)
        self.assertEqual(tree_hash(self.f.mods), mods_after_removal)
        self.assertEqual(tree_dirs(self.f.mods), mods_dirs_after_removal)
        self.assertEqual(tree_hash(self.f.mods), {k: v for k, v in mods_before.items()
                                                  if not k.startswith("ModC/")})
        self.assertEqual((self.f.game / VANILLA_REL).read_text(encoding="utf-8"), "vanilla")
        self.assertEqual((self.f.overwrite / runtime_rel).read_text(encoding="utf-8"), '{"runtime": 1}')
        self.assertEqual(reordered.status()["state"], "Clean")


if __name__ == "__main__":
    unittest.main()
