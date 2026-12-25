"""Release metadata and packaging tests."""

import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import package_release  # noqa: E402
from model.version import PLUGIN_VERSION, PLUGIN_VERSION_TEXT  # noqa: E402


class ReleaseTests(unittest.TestCase):
    def test_plugin_version_is_reset_to_1_0_0(self):
        self.assertEqual(PLUGIN_VERSION, (1, 0, 0))
        self.assertEqual(PLUGIN_VERSION_TEXT, "1.0.0")

    def test_release_zip_is_named_1_0_0_and_contains_license_and_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(
                PLUGIN, root / "MO2_Hardlink_Builder",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )
            old_root, old_plugin = package_release.ROOT, package_release.PLUGIN
            try:
                package_release.ROOT = root
                package_release.PLUGIN = root / "MO2_Hardlink_Builder"
                package_release.main()
            finally:
                package_release.ROOT, package_release.PLUGIN = old_root, old_plugin
            archive_path = root / "dist" / "MO2_Hardlink_Builder-1.0.0.zip"
            self.assertTrue(archive_path.is_file())
            with zipfile.ZipFile(archive_path) as archive:
                names = set(archive.namelist())
            self.assertIn("MO2_Hardlink_Builder/LICENSE", names)
            self.assertIn("MO2_Hardlink_Builder/README.md", names)
            self.assertIn("MO2_Hardlink_Builder/__init__.py", names)

    def test_readmes_are_identical(self):
        self.assertEqual(
            (PROJECT / "README.md").read_bytes(),
            (PLUGIN / "README.md").read_bytes(),
        )


if __name__ == "__main__":
    unittest.main()
