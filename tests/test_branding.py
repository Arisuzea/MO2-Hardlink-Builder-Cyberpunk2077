"""Visible plugin name, fallback entries, dialog titles, and README branding."""

import ast
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
TARGET = "MO2 Hardlinker [Cyberpunk 2077]"


class BrandingTests(unittest.TestCase):
    def test_plugin_and_fallback_visible_names(self):
        source = (PLUGIN / "__init__.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "HardlinkBuilderPlugin"
        )
        name_fn = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "name")
        localized = next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == "localizedName")
        self.assertEqual(ast.literal_eval(name_fn.body[0].value), TARGET)
        self.assertEqual(ast.unparse(localized.body[0].value), "self.name()")
        self.assertNotIn("Cyberpunk Hardlink Deploy", source)

        fallback = (PLUGIN / "fallback_tools.py").read_text(encoding="utf-8")
        self.assertIn(f'f"{TARGET} Fallback {{self._label}}"', fallback)
        self.assertEqual(fallback.count(f'f"{TARGET}: {{self._label}}"'), 2)
        self.assertIn(f'f"Fallback Tools menu entry for {TARGET}: {{self._label}}."', fallback)
        self.assertNotIn("Cyberpunk Hardlink Deploy", fallback)

    def test_dialog_titles_and_messages_use_new_name(self):
        integration = (PLUGIN / "ui_integration.py").read_text(encoding="utf-8")
        self.assertEqual(integration.count(f'"{TARGET}"'), 3)
        self.assertNotIn('"Hardlink Deploy"', integration)

        dialogs = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn(f'self.setWindowTitle("{TARGET} Settings")', dialogs)
        self.assertNotIn('"Hardlink Builder Settings"', dialogs)

        formatting = (PLUGIN / "controller" / "ui_format.py").read_text(encoding="utf-8")
        self.assertNotIn("Hardlink Deploy", formatting)

    def test_both_readmes_use_new_name_and_keep_credits(self):
        root = (PROJECT / "README.md").read_text(encoding="utf-8")
        plugin = (PLUGIN / "README.md").read_text(encoding="utf-8")
        self.assertEqual(root, plugin)
        self.assertTrue(root.startswith(f"# {TARGET}\n"))
        self.assertIn(f"`{TARGET}` or ending `Failed`", root)
        self.assertNotIn("`Hardlink Deploy`", root)
        self.assertIn("Skyrim SE MO2 Hardlink Builder plugin by Vladmir74", root)

    def test_folder_state_settings_and_zip_names_are_unchanged(self):
        game = (PLUGIN / "controller" / "game_integration.py").read_text(encoding="utf-8")
        self.assertIn('base / "MO2_Hardlink_Builder" / profile_name', game)
        dialogs = (PLUGIN / "controller" / "ui_dialogs.py").read_text(encoding="utf-8")
        self.assertIn('QSettings("MO2_Hardlink_Builder", "UISettings")', dialogs)
        self.assertIn('QSettings("MO2_Hardlink_Builder", "ReviewDialog")', dialogs)
        release = (PROJECT / "package_release.py").read_text(encoding="utf-8")
        self.assertIn('f"MO2_Hardlink_Builder-{version}.zip"', release)


if __name__ == "__main__":
    unittest.main()
