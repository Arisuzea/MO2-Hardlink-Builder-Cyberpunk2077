"""Run session marker, startup recovery, and sweep capture tests."""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from model.engines.path_utils import is_same_file  # noqa: E402


class RuntimeSessionTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def test_stale_session_after_missing_onFinishedRun(self):
        engine = self.f.engine()
        engine.deploy()
        session = engine.begin_run_session("mo2")
        self.assertFalse(session["exitSeen"])
        self.assertEqual(session["stateAtLaunch"], "Deployed")
        self.f.write_game("r6/config/new_runtime.json", "created runtime")
        result = engine.recover_startup_sweep()
        self.assertEqual(result.get("skipped"), None)
        self.assertEqual(result["captured"], 1)
        self.assertIn("r6/config/new_runtime.json", result["capturedKeys"])
        overwrite = self.f.overwrite / "r6/config/new_runtime.json"
        game_file = self.f.game / "r6/config/new_runtime.json"
        self.assertTrue(overwrite.is_file())
        self.assertTrue(game_file.is_file())
        self.assertTrue(is_same_file(game_file, overwrite))
        entry = engine.read_manifest()["entries"]["r6/config/new_runtime.json"]
        self.assertEqual(entry["mod"], "Overwrite")
        saved = json.loads((self.f.state / "run_session.json").read_text(encoding="utf-8"))
        self.assertTrue(saved["exitSeen"])
        last = json.loads((self.f.state / "last_sweep.json").read_text(encoding="utf-8"))
        self.assertEqual(last["captured"], 1)
        self.assertEqual(last["sessionId"], session["sessionId"])

    def test_sweep_without_relink_moves_file_once(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/config/new_runtime.json", "created runtime")
        result = engine.sweep_runtime_files(relink_after_capture=False)
        self.assertEqual(result["captured"], 1)
        self.assertEqual(result["relinked"], 0)
        self.assertEqual(result["moved_to_overwrite"], 1)
        self.assertFalse((self.f.game / "r6/config/new_runtime.json").exists())
        self.assertTrue((self.f.overwrite / "r6/config/new_runtime.json").is_file())
        self.assertIn("r6/config/new_runtime.json", engine.read_manifest()["entries"])

    def test_restore_sweep_skips_relink(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/config/restore_runtime.json", "runtime")
        result = engine.restore()
        self.assertFalse(result["relink_after_capture"])
        self.assertEqual(result.get("sweep_skipped"), None)
        self.assertFalse((self.f.game / "r6/config/restore_runtime.json").exists())
        self.assertTrue((self.f.overwrite / "r6/config/restore_runtime.json").is_file())
        self.assertEqual(result.get("moved_to_overwrite"), 1)
        last = json.loads((self.f.state / "last_sweep.json").read_text(encoding="utf-8"))
        self.assertFalse(last["relinkAfterCapture"])

    def test_sweep_collision_preserves_both_files(self):
        engine = self.f.engine()
        engine.deploy()
        existing = self.f.overwrite / "r6/config/collide.json"
        self.f.write(existing, "existing")
        self.f.write_game("r6/config/collide.json", "incoming")
        result = engine.sweep_runtime_files()
        self.assertIn("r6/config/collide.json", result["conflicts"])
        self.assertEqual(existing.read_text(encoding="utf-8"), "existing")
        self.assertFalse((self.f.game / "r6/config/collide.json").exists())
        recovered = list((self.f.state / "reports").glob("overwrite-conflicts-*/r6/config/collide.json"))
        self.assertTrue(recovered)
        self.assertEqual(recovered[0].read_text(encoding="utf-8"), "incoming")

    def test_enabled_mod_collision_not_moved_to_overwrite(self):
        engine = self.f.engine()
        engine.deploy()
        key = "archive/pc/mod/a.archive"
        manifest = engine.read_manifest()
        manifest["entries"].pop(key, None)
        (self.f.state / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 0)
        self.assertIn(key, result["blocked"])
        self.assertTrue(any(
            item["key"] == key and item["mod"] == "ModA"
            for item in result["pendingModCollisions"]
        ))
        self.assertTrue((self.f.game / "archive/pc/mod/a.archive").is_file())
        self.assertFalse((self.f.overwrite / "archive/pc/mod/a.archive").exists())
        self.assertEqual(engine.status()["state"], "Dirty")

    def test_disabled_mod_collision_becomes_new_unmanaged(self):
        self.f.write_mod("OffMod", "r6/config/off.json", "disabled mod content")
        engine = self.f.engine()
        engine.deploy()
        self.f.write_game("r6/config/off.json", "runtime content")
        result = engine.sweep_runtime_files()
        self.assertEqual(result["captured"], 1)
        self.assertEqual(result["blocked"], [])
        self.assertTrue((self.f.overwrite / "r6/config/off.json").is_file())
        entry = engine.read_manifest()["entries"]["r6/config/off.json"]
        self.assertEqual(entry["mod"], "Overwrite")

    def test_direct_launch_poll_captures_file(self):
        engine = self.f.engine()
        engine.deploy()
        with mock.patch("model.engines.deploy_engine.pid_running", return_value=False):
            session = engine.begin_run_session("direct", pid=424242)
            self.assertEqual(session["launchSource"], "direct")
            self.assertEqual(session["pid"], 424242)
            self.f.write_game("r6/config/direct_runtime.json", "direct")
            result = engine.recover_startup_sweep()
        self.assertEqual(result["captured"], 1)
        self.assertTrue((self.f.overwrite / "r6/config/direct_runtime.json").is_file())
        saved = json.loads((self.f.state / "run_session.json").read_text(encoding="utf-8"))
        self.assertTrue(saved["exitSeen"])

    def test_startup_sweep_once_per_session(self):
        engine = self.f.engine()
        engine.deploy()
        engine.begin_run_session("mo2")
        self.f.write_game("r6/config/once.ini", "runtime")
        first = engine.recover_startup_sweep()
        self.assertEqual(first["captured"], 1)
        second = engine.recover_startup_sweep()
        self.assertEqual(second["captured"], 0)
        self.assertTrue((self.f.overwrite / "r6/config/once.ini").is_file())

    def test_retry_io_retries_three_times_then_succeeds(self):
        engine = self.f.engine()
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 4:
                raise PermissionError("locked")
            return "ok"

        with mock.patch("model.engines.deploy_engine.time.sleep") as sleep:
            self.assertEqual(engine._retry_io(flaky), "ok")
        self.assertEqual(calls["n"], 4)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.15, 0.3, 0.6])


if __name__ == "__main__":
    unittest.main()
