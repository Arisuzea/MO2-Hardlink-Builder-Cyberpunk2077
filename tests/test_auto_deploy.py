"""Phase 3 tests: mods watcher helpers, directory watcher, and auto-deploy guardrails."""

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "dist" / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from model.engines.auto_deploy import AutoDeployCoordinator, event_to_target_key  # noqa: E402
from model.engines.harvest_filter import HarvestFilter  # noqa: E402
from model.engines.watcher import DirectoryWatcher  # noqa: E402

RCF_KEY = "r6/storages/redscriptconfigframework/1stncbank.json"
RCF_REL = "r6/storages/RedscriptConfigFramework/1stNCBank.json"
RCF_EVENT = "ModB/" + RCF_REL


class EventMappingTests(unittest.TestCase):
    def test_event_to_target_key_apply_filters_and_mapping(self):
        hf = HarvestFilter()
        self.assertEqual(event_to_target_key("ModA/r6/config/notes.txt", hf), "r6/config/notes.txt")
        self.assertEqual(event_to_target_key("ModA/loose.archive", hf), "archive/pc/mod/loose.archive")
        self.assertIsNone(event_to_target_key("ModA/README.txt", hf))
        self.assertIsNone(event_to_target_key("ModA/meta.ini", hf))
        self.assertIsNone(event_to_target_key("ModA/fomod/info.json", hf))
        self.assertIsNone(event_to_target_key("ModA/r6/a.tmp", hf))
        self.assertIsNone(event_to_target_key("ModA/r6/a.bak", hf))
        self.assertIsNone(event_to_target_key("ModA/r6/a.swp", hf))
        self.assertIsNone(event_to_target_key("ModA/r6/~$a.txt", hf))
        self.assertIsNone(event_to_target_key("ModA/.git/config", hf))
        self.assertIsNone(event_to_target_key("JustAName.txt", hf))


class DirectoryWatcherTests(unittest.TestCase):
    def test_watcher_reports_nested_file_creation(self):
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "ModA", "r6"))
            seen = []
            done = threading.Event()

            def on_events(paths, overflow):
                for path in paths:
                    seen.append(path.replace("\\", "/"))
                    done.set()

            watcher = DirectoryWatcher(td, on_events)
            watcher.start()
            try:
                time.sleep(0.2)
                Path(td, "ModA", "r6", "new.txt").write_text("x", encoding="utf-8")
                self.assertTrue(done.wait(5), "watcher did not emit an event")
                self.assertIn("ModA/r6/new.txt", seen)
            finally:
                watcher.stop()


class AutoDeployTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def make(self, engine, **overrides):
        params = dict(
            debounce=0.05,
            max_wait=0.2,
            storm_limit=100,
            stability_wait=0.0,
            process_checker=lambda: [],
            stability_checker=lambda path: True,
            enable_watcher=False,
        )
        params.update(overrides)
        return AutoDeployCoordinator(engine, **params)

    def test_winning_edit_applies_only_that_key(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        source = self.f.mods / "ModB" / RCF_REL
        source.write_text("new content", encoding="utf-8")
        coord = self.make(engine)
        coord.handle_events([RCF_EVENT])
        self.assertEqual(coord.pending_count, 1)
        self.assertTrue(coord.flush())
        self.assertEqual(target.read_text(encoding="utf-8"), "new content")
        self.assertEqual(target.stat().st_ino, source.stat().st_ino)
        self.assertEqual(coord.pending_count, 0)

    def test_disabled_and_losing_mod_edits_are_ignored(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_mod("OffMod", "r6/off.txt", "off")
        coord = self.make(engine)
        coord.handle_events(["OffMod/r6/off.txt"])
        self.assertEqual(coord.pending_count, 0)
        losing = self.f.mods / "ModA" / RCF_REL
        losing.write_text("losing", encoding="utf-8")
        coord.handle_events(["ModA/" + RCF_REL])
        coord.flush()
        self.assertEqual((self.f.game / RCF_REL).read_text(encoding="utf-8"), '{"statementDay": 5}')

    def test_ignorelist_noise_never_queues(self):
        engine = self.f.engine()
        engine.deploy()
        coord = self.make(engine)
        coord.handle_events([
            "ModA/meta.ini", "ModA/fomod/info.json", "ModA/r6/a.tmp",
            "ModA/r6/a.bak", "ModA/r6/a.swp", "ModA/r6/~$a.txt",
            "ModA/.git/config", "ModA/README.txt",
        ])
        self.assertEqual(coord.pending_count, 0)
        self.assertFalse(coord.flush())

    def test_stop_cancels_orphaned_max_wait_timer(self):
        engine = self.f.engine()
        engine.deploy()
        called = []
        engine.reconcile = lambda paths=None: called.append(paths) or {}
        procs = {"list": ["Cyberpunk2077.exe"]}
        coord = self.make(engine, debounce=0.02, max_wait=0.25, process_checker=lambda: procs["list"])
        coord.handle_events([RCF_EVENT])
        time.sleep(0.1)
        coord.stop()
        procs["list"] = []
        time.sleep(0.35)
        self.assertEqual(called, [])
        self.assertFalse(coord.flush())

    def test_direct_launch_pid_blocks_until_process_exits(self):
        engine = self.f.engine()
        engine.deploy()
        called = []
        engine.reconcile = lambda paths=None: called.append(paths) or {}
        coord = self.make(engine)
        coord.notify_direct_launch(999999)
        with mock.patch("model.engines.auto_deploy.pid_running", return_value=True):
            coord.handle_events([RCF_EVENT])
            self.assertFalse(coord.flush())
            self.assertEqual(called, [])
        coord.notify_direct_launch(0)
        self.assertTrue(coord.flush())
        self.assertEqual(len(called), 1)

    def test_storm_breaker_pauses_and_requires_redeploy(self):
        engine = self.f.engine()
        engine.deploy()
        called = []
        engine.reconcile = lambda paths=None: called.append(paths) or {}
        coord = self.make(engine)
        coord.handle_events([f"ModA/r6/many/f{i}.txt" for i in range(101)])
        self.assertFalse(coord.flush())
        self.assertTrue(coord.paused)
        self.assertEqual(coord.pending_count, 101)
        self.assertEqual(called, [])
        coord.handle_events(["ModA/r6/single.txt"])
        self.assertFalse(coord.flush())
        self.assertEqual(called, [])

    def test_game_and_tool_gate_queue_then_flush(self):
        engine = self.f.engine()
        engine.deploy()
        target = self.f.game / RCF_REL
        tmp = target.with_name("atomic.tmp")
        tmp.write_text("atomic", encoding="utf-8")
        os.replace(tmp, target)
        procs = {"list": ["Cyberpunk2077.exe"]}
        coord = self.make(engine, process_checker=lambda: procs["list"])
        coord.handle_events([RCF_EVENT])
        self.assertFalse(coord.flush())
        self.assertEqual(coord.pending_count, 1)
        self.assertNotEqual(target.stat().st_ino, (self.f.mods / "ModB" / RCF_REL).stat().st_ino)
        procs["list"] = []
        self.assertTrue(coord.flush())
        self.assertEqual(target.stat().st_ino, (self.f.mods / "ModB" / RCF_REL).stat().st_ino)
        self.assertEqual(coord.pending_count, 0)

        coord.notify_tool_session(True)
        coord.handle_events([RCF_EVENT])
        self.assertFalse(coord.flush())
        coord.notify_tool_session(False)
        self.assertTrue(coord.flush())

    def test_unstable_source_defers_until_stable(self):
        engine = self.f.engine()
        engine.deploy()
        self.f.write_mod("ModA", "r6/newfile.txt", "stable later")
        state = {"stable": False}
        coord = self.make(engine, stability_checker=lambda path: state["stable"])
        coord.handle_events(["ModA/r6/newfile.txt"])
        self.assertFalse(coord.flush())
        self.assertEqual(coord.pending_count, 1)
        self.assertFalse((self.f.game / "r6/newfile.txt").exists())
        state["stable"] = True
        self.assertTrue(coord.flush())
        self.assertEqual((self.f.game / "r6/newfile.txt").read_text(encoding="utf-8"), "stable later")

    def test_manual_reset_clears_storm_pause(self):
        engine = self.f.engine()
        engine.deploy()
        engine.reconcile = lambda paths=None: {"state": "Deployed", "conflicts": []}
        coord = self.make(engine)
        coord.handle_events([f"ModA/r6/many/f{i}.txt" for i in range(101)])
        coord.flush()
        self.assertTrue(coord.paused)
        coord.reset()
        self.assertFalse(coord.paused)
        self.assertEqual(coord.pending_count, 0)


if __name__ == "__main__":
    unittest.main()
