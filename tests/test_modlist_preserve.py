"""Archive modlist.txt preservation and source precedence tests."""

import os
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from tests.test_phase1 import Fixture  # noqa: E402
from controller import ui_format  # noqa: E402

CUSTOM = b"\xef\xbb\xbf#_hashmod.archive\r\nb.archive\r\nb.archive\r\n#missing-old.archive\r\n"


class ModlistPreserveTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture()
        self.addCleanup(self.f.cleanup)

    def _with_custom(self, custom=CUSTOM):
        path = self.f.mods / "PunkCity Load Order/archive/pc/mod/modlist.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(custom)
        return self.f.engine(active=["ModA", "ModB", "PunkCity Load Order"])

    def test_custom_modlist_verbatim_source_preview_and_protection(self):
        engine = self._with_custom()
        profile_before = (self.f.profile / "modlist.txt").read_bytes()
        plan = engine.dry_run()
        self.assertEqual(plan["modlist"]["origin"], "mod")
        self.assertEqual(plan["modlist"]["originMod"], "PunkCity Load Order")
        self.assertIn("a.archive", plan["modlist"]["missingArchives"])
        self.assertIn("p.archive", plan["modlist"]["missingArchives"])
        self.assertIn("#missing-old.archive", plan["modlist"]["staleArchives"])
        self.assertEqual(plan["modlist"]["staleArchives"].count("b.archive"), 0)

        model = ui_format.build_deploy_preview(plan, "Main", str(self.f.game), "Clean")
        rows = dict(model.rows)
        self.assertIn("PunkCity Load Order", rows["Archive modlist source"])
        self.assertTrue(any("not listed" in warning for warning in model.warnings))
        self.assertTrue(any("not active/present" in warning for warning in model.warnings))
        self.assertIn("Active archives missing from list", model.details)

        source = self.f.mods / "PunkCity Load Order/archive/pc/mod/modlist.txt"
        self.assertEqual(source.read_bytes(), CUSTOM)
        engine.deploy()
        self.assertEqual((self.f.game / "archive/pc/mod/modlist.txt").read_bytes(), CUSTOM)
        self.assertEqual((self.f.overwrite / "archive/pc/mod/modlist.txt").read_bytes(), CUSTOM)
        self.assertEqual(source.read_bytes(), CUSTOM)
        self.assertEqual((self.f.profile / "modlist.txt").read_bytes(), profile_before)
        deploy_result = {"state": "Deployed", "placed": 1, "hardlinks": 0, "copies": 1,
                         "backups": 0, "generated": 1, "modlist": plan["modlist"]}
        summary = ui_format.build_result_summary(
            "deploy", deploy_result, 1.0, "Main", str(self.f.game), "Clean", "Deployed"
        )
        self.assertIn("PunkCity Load Order", dict(summary.rows)["Archive modlist source"])

        engine.reconcile()
        self.assertEqual((self.f.game / "archive/pc/mod/modlist.txt").read_bytes(), CUSTOM)
        self.assertEqual(source.read_bytes(), CUSTOM)
        self.assertEqual((self.f.profile / "modlist.txt").read_bytes(), profile_before)
        engine.restore()
        self.assertEqual(source.read_bytes(), CUSTOM)
        self.assertEqual((self.f.profile / "modlist.txt").read_bytes(), profile_before)

    def test_modlist_source_shadow_warning_and_overwrite_recovery(self):
        self.f.write(self.f.overwrite / "archive/pc/mod/modlist.txt", "old overwrite list")
        engine = self._with_custom()
        plan = engine.dry_run()
        self.assertTrue(any("shadows a differing overwrite" in w for w in plan["modlist"]["warnings"]))
        model = ui_format.build_deploy_preview(plan, "Main", str(self.f.game), "Clean")
        self.assertTrue(any("shadows a differing overwrite" in w for w in model.warnings))
        engine.deploy()
        self.assertEqual((self.f.game / "archive/pc/mod/modlist.txt").read_bytes(), CUSTOM)
        self.assertEqual((self.f.overwrite / "archive/pc/mod/modlist.txt").read_bytes(), CUSTOM)
        recovered = list((self.f.state / "reports").glob("recovery-*/overwrite-modlist.txt"))
        self.assertTrue(recovered)
        self.assertEqual(recovered[0].read_text(encoding="utf-8"), "old overwrite list")

    def test_restore_modified_modlist_overwrites_existing_overwrite(self):
        engine = self._with_custom()
        engine.deploy()
        target = self.f.game / "archive/pc/mod/modlist.txt"
        ow = self.f.overwrite / "archive/pc/mod/modlist.txt"
        ow.write_bytes(b"old overwrite")
        tmp = target.with_name("atomic.tmp")
        tmp.write_bytes(b"runtime list")
        os.replace(tmp, target)
        result = engine.restore()
        self.assertEqual(result["generated_saved"], 1)
        self.assertEqual(result["overwrite_conflicts"], [])
        self.assertEqual(ow.read_bytes(), b"runtime list")
        self.assertFalse(target.exists())
        self.assertFalse(list((self.f.state / "reports").glob("overwrite-conflicts-*")))

    def test_overwrite_source_is_authoritative_when_no_mod_ships_modlist(self):
        engine = self.f.engine()
        engine.deploy()
        ow = self.f.overwrite / "archive/pc/mod/modlist.txt"
        edited = "# comment line\r\nb.archive\r\n# keep p off\r\n"
        ow.write_bytes(edited.encode("utf-8"))
        preview = engine.reconcile_preview()
        self.assertEqual(preview["modlist"]["origin"], "overwrite")
        self.assertIn("a.archive", preview["modlist"]["missingArchives"])
        model = ui_format.build_reconcile_preview(preview, "Main", str(self.f.game), "Deployed")
        self.assertTrue(any("not listed" in w for w in model.warnings))
        engine.reconcile()
        self.assertEqual((self.f.game / "archive/pc/mod/modlist.txt").read_bytes(), edited.encode("utf-8"))
        self.assertEqual(ow.read_bytes(), edited.encode("utf-8"))
        self.assertTrue(any(row["key"] == "archive/pc/mod/modlist.txt" for row in preview["external"]) is False)

    def test_game_root_edit_is_recovered_and_not_an_external_change(self):
        engine = self._with_custom()
        profile_before = (self.f.profile / "modlist.txt").read_bytes()
        engine.deploy()
        target = self.f.game / "archive/pc/mod/modlist.txt"
        target.write_bytes(b"user game edit\r\n")
        preview = engine.reconcile_preview()
        self.assertNotIn("archive/pc/mod/modlist.txt", [row["key"] for row in preview["external"]])
        self.assertTrue(preview["generatedChanged"])
        engine.reconcile()
        self.assertEqual(target.read_bytes(), CUSTOM)
        recovered = list((self.f.state / "reports").glob("reconcile-recovery-*/archive/pc/mod/modlist.txt"))
        self.assertTrue(recovered)
        self.assertEqual(recovered[0].read_bytes(), b"user game edit\r\n")
        self.assertEqual((self.f.profile / "modlist.txt").read_bytes(), profile_before)

    def test_modlist_never_written_into_or_deleted_from_mod_folder(self):
        engine = self._with_custom()
        source = self.f.mods / "PunkCity Load Order/archive/pc/mod/modlist.txt"
        engine.deploy()
        engine.reconcile()
        engine.sweep_runtime_files()
        engine.restore()
        self.assertTrue(source.is_file())
        self.assertEqual(source.read_bytes(), CUSTOM)


if __name__ == "__main__":
    unittest.main()
