"""Phase 2.5 domain, review default, indicator, and proof tests."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from controller import ui_format  # noqa: E402
from controller.domains import (  # noqa: E402
    FRAMEWORKS_PLUGINS,
    LOAD_ORDER_REGISTRY,
    LOGS_EPHEMERAL,
    PROTECTED_BASEGAME,
    USER_CONFIGS,
    classify_row,
    domain_for_path,
    framework_tag,
)
from controller.external_rules import apply_rules, load_rules, parse_rule_lines  # noqa: E402
from controller.review_state import (  # noqa: E402
    MAPPED_LABEL,
    ReviewState,
    choices_for,
    default_action,
)
from tests.test_phase1 import Fixture, tree_hash  # noqa: E402


class Phase2UiTests(unittest.TestCase):
    def test_domain_classification_cp2077_paths(self):
        self.assertEqual(domain_for_path("bin/x64/Cyberpunk2077.exe", baseline=True), PROTECTED_BASEGAME)
        self.assertEqual(domain_for_path("archive/pc/content/base.archive", baseline=True), PROTECTED_BASEGAME)
        self.assertEqual(domain_for_path("r6/cache/tweakdb.bin", baseline=True), PROTECTED_BASEGAME)
        self.assertEqual(domain_for_path("archive/pc/mod/modlist.txt"), LOAD_ORDER_REGISTRY)
        self.assertEqual(domain_for_path("r6/cache/final.redscripts"), LOAD_ORDER_REGISTRY)
        self.assertEqual(domain_for_path("r6/storages/RedscriptConfigFramework/State.json"), USER_CONFIGS)
        self.assertEqual(domain_for_path("r6/config/settings.ini"), USER_CONFIGS)
        self.assertEqual(domain_for_path("r6/logs/run.log"), LOGS_EPHEMERAL)
        self.assertEqual(domain_for_path("red4ext/plugins/Test/config.ini"), USER_CONFIGS)
        self.assertEqual(domain_for_path("red4ext/plugins/Test/Test.dll"), FRAMEWORKS_PLUGINS)
        self.assertEqual(framework_tag("red4ext/plugins/Test/Test.dll"), "RED4ext")
        self.assertEqual(framework_tag("bin/x64/plugins/cyber_engine_tweaks/mods/X/init.lua"), "CET")
        self.assertEqual(framework_tag("r6/scripts/foo.reds"), "Redscript")
        self.assertEqual(framework_tag("r6/tweaks/foo.yaml"), "TweakXL")
        self.assertEqual(framework_tag("archive/pc/mod/foo.archive"), "ArchiveXL")
        self.assertEqual(domain_for_path("r6/tweaks/foo.yaml"), FRAMEWORKS_PLUGINS)
        row = classify_row({"path": "archive/pc/content/base.archive", "baseline": True})
        self.assertEqual(row["domain"], PROTECTED_BASEGAME)

    def test_modified_non_deleted_defaults_to_overwrite(self):
        rows = [
            {"key": "a.ini", "path": "r6/config/a.ini", "status": "runtime_modified"},
            {"key": "b.json", "path": "r6/storages/b.json", "status": "both_changed"},
        ]
        state = ReviewState(rows)
        self.assertTrue(state.can_apply)
        self.assertEqual(state.unresolved_keys(), [])
        self.assertEqual(state.effective("a.ini"), "overwrite")
        self.assertEqual(state.effective("b.json"), "overwrite")
        self.assertEqual(default_action(rows[0]), "overwrite")

    def test_keep_deleted_hidden_on_non_deleted_rows(self):
        modified = {"key": "a.ini", "path": "r6/config/a.ini", "status": "runtime_modified"}
        both = {"key": "b.json", "path": "r6/storages/b.json", "status": "both_changed"}
        deleted = {"key": "c.json", "path": "r6/storages/c.json", "status": "deleted_runtime"}
        self.assertEqual(choices_for(modified), ("overwrite", "reuse"))
        self.assertEqual(choices_for(both), ("overwrite", "reuse"))
        self.assertEqual(choices_for(deleted), ("reuse", "keep"))
        state = ReviewState([modified, both, deleted])
        self.assertFalse(state.click("a.ini", "keep"))
        self.assertEqual(state.effective("a.ini"), "overwrite")
        self.assertEqual(state.effective("c.json"), "reuse")

    def test_legacy_keep_rule_maps_to_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "external_rules.json"
            path.write_text(json.dumps({"rules": [
                {"status": "runtime_modified", "action": "keep", "pattern": "*.ini", "label": "legacy-keep"}
            ]}), encoding="utf-8")
            rules = load_rules(path)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["action"], "overwrite")
        self.assertTrue(rules[0]["legacyKeepMapped"])
        rows = [{"key": "a.ini", "path": "r6/config/a.ini", "status": "runtime_modified"}]
        state = ReviewState(rows, rules)
        self.assertEqual(state.effective("a.ini"), "overwrite")
        self.assertEqual(state.mapped_count(), 1)
        self.assertIn(MAPPED_LABEL, state.summary_text())
        parsed = parse_rule_lines("runtime_modified|keep|*.ini|legacy-keep")
        self.assertTrue(parsed[0]["legacyKeepMapped"])
        applied = apply_rules(rows, rules)
        self.assertTrue(applied[0]["legacyKeepMapped"])
        self.assertEqual(applied[0]["ruleDefaultAction"], "overwrite")

    def test_new_unmanaged_defaults_move_to_overwrite(self):
        new_row = {"key": "new.ini", "path": "r6/config/new.ini", "status": "new_unmanaged",
                   "domain": USER_CONFIGS}
        self.assertEqual(default_action(new_row), "move_overwrite")
        self.assertEqual(choices_for(new_row), ("move_overwrite", "ignore", "delete"))
        noise = {"key": "run.log", "path": "r6/logs/run.log", "status": "new_unmanaged",
                 "domain": LOGS_EPHEMERAL}
        self.assertEqual(default_action(noise), "ignore")
        self.assertEqual(default_action({"key": "x", "path": "r6/config/x.ini",
                                         "status": "pending_mod_collision"}), None)
        state = ReviewState([new_row, noise])
        self.assertEqual(state.effective("new.ini"), "move_overwrite")
        self.assertEqual(state.effective("run.log"), "ignore")
        self.assertTrue(state.can_apply)

    def test_indicator_texts_and_domain_badges(self):
        clean = ui_format.build_toolbar_state("Clean", "Main", r"D:\Game", 0)
        self.assertEqual(clean.status_text, "Cyberpunk 2077: Clean")
        deployed = ui_format.build_toolbar_state("Deployed", "Main", r"D:\Game", 1234, pending_count=3)
        self.assertEqual(deployed.status_text, "Cyberpunk 2077: Deployed (1,234 files) · 3 pending mod changes")
        drift = ui_format.build_toolbar_state("Deployed", "Main", r"D:\Game", 100, drift_count=2, new_count=1)
        self.assertIn("2 desynced, 1 new", drift.status_text)
        self.assertIn("Review", drift.status_text)
        self.assertTrue(drift.review_visible)
        dirty = ui_format.build_toolbar_state("Dirty", "Main", r"D:\Game", 0, drift_count=1, blocked_count=2)
        self.assertEqual(dirty.status_text, "Cyberpunk 2077: Unmanaged files on game root")
        rows = [
            {"key": "bin/x64/cyberpunk2077.exe", "path": "bin/x64/Cyberpunk2077.exe",
             "status": "runtime_modified", "baseline": True, "blocked": True},
            {"key": "archive/pc/mod/modlist.txt", "path": "archive/pc/mod/modlist.txt",
             "status": "runtime_modified"},
            {"key": "r6/logs/run.log", "path": "r6/logs/run.log",
             "status": "ephemeral", "ephemeral": True},
            {"key": "r6/config/a.ini", "path": "r6/config/a.ini", "status": "new_unmanaged"},
            {"key": "red4ext/x.dll", "path": "red4ext/x.dll", "status": "runtime_modified"},
        ]
        badges = {badge.domain: badge for badge in ui_format.build_domain_badges(rows)}
        self.assertEqual(badges[PROTECTED_BASEGAME].text, "Basegame: 1 blocked")
        self.assertEqual(badges[LOAD_ORDER_REGISTRY].text, "Registry: 1 desynced")
        self.assertEqual(badges[LOGS_EPHEMERAL].text, "Logs: 1 to overwrite")
        self.assertIn("Move to Overwrite", badges[LOGS_EPHEMERAL].tooltip)
        self.assertEqual(badges[USER_CONFIGS].text, "Configs: 1 desynced")
        self.assertEqual(badges[FRAMEWORKS_PLUGINS].text, "Frameworks: 1 desynced")
        self.assertTrue(badges[PROTECTED_BASEGAME].blocked)

    def test_status_pill_states(self):
        clean = ui_format.build_status_strip("Clean", "Main", r"D:\Game")
        self.assertEqual(clean.pill_text, "Cyberpunk 2077: Clean")
        deployed = ui_format.build_status_strip("Deployed", "Main", r"D:\Game", 100, drift_count=2)
        self.assertIn("Deployed (100 files)", deployed.pill_text)
        self.assertIn("2 desynced", deployed.pill_text)
        dirty = ui_format.build_status_strip("Dirty", "Main", r"D:\Game", 0, blocked_count=1)
        self.assertEqual(dirty.pill_text, "Cyberpunk 2077: Unmanaged files on game root")
        stale = ui_format.build_status_strip(
            "Deployed", "Main", r"D:\Game", 100, baseline_warning="Baseline stale - Refresh Baseline"
        )
        self.assertIn("Blocked", stale.pill_text)
        self.assertIn("Baseline stale", stale.pill_text)
        stale_clean = ui_format.build_status_strip(
            "Clean", "Main", r"D:\Game", 0, baseline_warning="Baseline stale - Refresh Baseline"
        )
        self.assertIn("Blocked", stale_clean.pill_text)
        self.assertTrue(stale_clean.warning)
        interrupted = ui_format.build_status_strip("Interrupted", "Main", r"D:\Game")
        self.assertEqual(interrupted.pill_text, "Cyberpunk 2077: Interrupted")

    def test_review_button_only_when_actionable(self):
        idle = ui_format.build_status_strip("Deployed", "Main", r"D:\Game", 10)
        self.assertFalse(idle.review_visible)
        self.assertEqual(idle.review_label, "Review")
        drift = ui_format.build_status_strip("Deployed", "Main", r"D:\Game", 10, drift_count=2, new_count=1)
        self.assertTrue(drift.review_visible)
        self.assertEqual(drift.review_label, "Review (3)")
        blocked = ui_format.build_status_strip("Dirty", "Main", r"D:\Game", 0, blocked_count=2)
        self.assertTrue(blocked.review_visible)
        self.assertEqual(blocked.review_label, "Review (2)")
        self.assertEqual(
            ui_format.review_tooltip_text(43),
            "43 desynced files on disk.",
        )
        self.assertEqual(
            ui_format.review_tooltip_text(1),
            "1 desynced file on disk.",
        )

    def test_undo_deploy_and_restore_to_clean_labels(self):
        clean_deploy = ui_format.build_status_strip(
            "Deployed", "Main", r"D:\Game", 10, last_operation="deploy_clean"
        )
        self.assertEqual(clean_deploy.restore_action_label, "Undo Deploy")
        redeploy = ui_format.build_status_strip(
            "Deployed", "Main", r"D:\Game", 10, last_operation="reconcile"
        )
        self.assertEqual(redeploy.restore_action_label, "Restore to Clean")
        deploy_dirty = ui_format.build_status_strip(
            "Deployed", "Main", r"D:\Game", 10, last_operation="deploy"
        )
        self.assertEqual(deploy_dirty.restore_action_label, "Restore to Clean")
        clean = ui_format.build_status_strip("Clean", "Main", r"D:\Game", 0, last_operation="restore")
        self.assertIsNone(clean.restore_action_label)

    def test_status_button_opens_review_not_write(self):
        f = Fixture()
        self.addCleanup(f.cleanup)
        engine = f.engine()
        engine.deploy()
        f.write_game("r6/config/review_only.ini", "runtime")
        before = tree_hash(f.game)
        plan = engine.reconcile_preview()
        badges = ui_format.build_domain_badges(plan.get("external", []) + plan.get("unmanaged", []))
        self.assertTrue(isinstance(badges, tuple))
        self.assertEqual(tree_hash(f.game), before)
        self.assertFalse((f.overwrite / "r6/config/review_only.ini").exists())

    def test_compact_proof_tokens_and_full_tooltip(self):
        hardlink = {
            "key": "r6/a.bin", "path": "r6/a.bin", "status": "runtime_modified",
            "method": "hardlink", "st_nlink": 2, "st_ino": 123, "st_dev": 1,
            "source": r"D:\Mods\ModA\r6\a.bin", "mod": "ModA", "owner": "ModA",
            "baseline": False, "backup": "missing", "domain": FRAMEWORKS_PLUGINS,
            "what_happened": "runtime_modified",
        }
        tokens = ui_format.proof_tokens(hardlink)
        self.assertIn("HL · nlink 2", tokens)
        self.assertEqual(ui_format.proof_token(hardlink), "HL · nlink 2")
        copy_modified = {
            "path": "r6/config/a.ini", "status": "runtime_modified", "method": "copy",
            "backup": "ok", "mutableRule": "config_state", "st_ino": 9, "st_dev": 1,
            "st_nlink": 1, "source": "x",
        }
        tokens = ui_format.proof_tokens(copy_modified)
        self.assertIn("CP · modified", tokens)
        self.assertIn("MUT · copy", tokens)
        self.assertIn("BK · ok", tokens)
        copy_ok = {"path": "r6/config/a.ini", "status": "verified", "method": "copy",
                   "modified": False}
        self.assertIn("CP · SHA ok", ui_format.proof_tokens(copy_ok))
        no_backup = {"path": "archive/pc/content/base.archive", "status": "runtime_modified",
                     "method": "hardlink", "baseline": True, "backup": "missing", "st_nlink": 1}
        self.assertIn("RO · no backup", ui_format.proof_tokens(no_backup))
        new_row = {"path": "r6/config/new.ini", "status": "new_unmanaged"}
        self.assertEqual(ui_format.proof_token(new_row), "NEW · untracked")
        deleted = {"path": "r6/config/old.ini", "status": "deleted_runtime"}
        self.assertEqual(ui_format.proof_token(deleted), "DEL · missing")
        tooltip = ui_format.row_tooltip(hardlink)
        for needle in ("Class:", "What happened:", "Owner:", "Baseline:", "Backup:",
                       "Method:", "st_ino=123", "st_dev=1", "Deploy nlink: 2", "Live nlink: 2",
                       "Rule:", "Source:", "Next:"):
            self.assertIn(needle, tooltip)


if __name__ == "__main__":
    unittest.main()
