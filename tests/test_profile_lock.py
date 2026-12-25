"""Cross-profile deployment ownership tests."""

import json
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from controller import ui_format  # noqa: E402
from model.engines.deploy_engine import DeploymentEngine  # noqa: E402
from tests.test_phase1 import Fixture, tree_hash  # noqa: E402


class CrossProfileLockTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)
        self.state_root = self.f.root / "state_root"
        self.main_state = self.state_root / "Main"
        self.b_state = self.state_root / "B"
        self.b_profile = self.f.root / "profiles" / "B"
        self.f.write(self.b_profile / "modlist.txt", "+ModB\n+ModA\n-OffMod\n")

    def engine(self, name, state_dir, profile_dir):
        return DeploymentEngine(
            mods_dir=self.f.mods,
            overwrite_dir=self.f.overwrite,
            profile_dir=profile_dir,
            profile_name=name,
            game_root=self.f.game,
            game_executable="bin/x64/Cyberpunk2077.exe",
            state_dir=state_dir,
            active_mods=self.f.active,
            settings=self.f.settings,
        )

    def test_other_profile_blocks_operations_then_restore_releases(self):
        main = self.engine("Main", self.main_state, self.f.profile)
        other = self.engine("B", self.b_state, self.b_profile)
        main.deploy()
        message = "Profile Main is still deployed. Switch to it and click Restore first."
        before = tree_hash(self.f.root)

        for operation in (other.deploy, other.reconcile, other.cleanup, other.refresh_baseline):
            with self.subTest(operation=operation.__name__):
                with self.assertRaises(RuntimeError) as ctx:
                    operation()
                self.assertEqual(str(ctx.exception), message)
                self.assertEqual(tree_hash(self.f.root), before)
                self.assertFalse(self.b_state.exists())

        main.restore()
        other.deploy()
        self.assertEqual(json.loads((self.b_state / "state.json").read_text(encoding="utf-8"))["state"], "Deployed")

    def test_deleted_profile_message_explains_recovery(self):
        main = self.engine("Main", self.main_state, self.f.profile)
        other = self.engine("B", self.b_state, self.b_profile)
        main.deploy()
        expected = (
            "Profile Main is still deployed, but that profile was renamed or deleted. "
            "Rename or recreate a profile named Main, switch to it, and click Restore."
        )
        renamed = self.f.root / "profiles" / "Renamed"
        self.f.profile.rename(renamed)
        before = tree_hash(self.f.root)
        with self.assertRaises(RuntimeError) as ctx:
            other.deploy()
        self.assertEqual(str(ctx.exception), expected)
        self.assertEqual(tree_hash(self.f.root), before)
        renamed.rename(self.f.profile)
        main.restore()
        other.deploy()
        self.assertEqual(json.loads((self.b_state / "state.json").read_text(encoding="utf-8"))["state"], "Deployed")

    def test_each_blocking_state_refuses_other_profile(self):
        other = self.engine("B", self.b_state, self.b_profile)
        expected = "Profile Main is still deployed. Switch to it and click Restore first."
        self.main_state.mkdir(parents=True)
        for name in ("Deployed", "Dirty", "Restoring", "Interrupted"):
            with self.subTest(state=name):
                (self.main_state / "state.json").write_text(
                    json.dumps({"state": name}), encoding="utf-8"
                )
                with self.assertRaises(RuntimeError) as ctx:
                    other.deploy()
                self.assertEqual(str(ctx.exception), expected)
                self.assertFalse(self.b_state.exists())

    def test_toolbar_and_status_show_other_profile_deployed(self):
        warning = "Profile Main is still deployed. Switch to it and click Restore first."
        toolbar = ui_format.build_toolbar_state(
            "Clean", "B", r"D:\Game", 0, profile_warning=warning
        )
        self.assertEqual(toolbar.status_text, f"Cyberpunk 2077: Blocked · {warning}")
        self.assertTrue(toolbar.warning)
        self.assertFalse(toolbar.launch_enabled)
        strip = ui_format.build_status_strip(
            "Clean", "B", r"D:\Game", 0, profile_warning=warning
        )
        self.assertEqual(strip.pill_text, f"Cyberpunk 2077: Blocked · {warning}")
        self.assertTrue(strip.warning)


if __name__ == "__main__":
    unittest.main()
