"""Toolbar theme icon assets, selection, tinting, and live sync tests."""

import importlib.util
import shutil
import struct
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
PLUGIN = PROJECT / "MO2_Hardlink_Builder"
for entry in (str(PLUGIN), str(PROJECT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import package_release  # noqa: E402

ACTIONS = ("deploy", "redeploy", "restore")
SIZES = (24, 32, 48, 256)
FOLDERS = ("cyberpunk", "mono")

_THEME_MODULE = None
_FAKE_QT = None


def _load_theme_icons():
    global _THEME_MODULE, _FAKE_QT
    if _THEME_MODULE is not None:
        return _THEME_MODULE, _FAKE_QT
    module_path = PLUGIN / "theme_icons.py"
    if not module_path.is_file():
        raise AssertionError("theme_icons.py is missing")

    class FakeColor:
        def __init__(self, value=""):
            self.value = value

    class FakePalette:
        def __init__(self, color, active_color=None):
            self.color_value = color
            self.active_color = color if active_color is None else active_color
            self.role = None
            self.group = None

        def color(self, *args):
            if len(args) == 2:
                self.group, self.role = args
                if self.group == "Active":
                    return FakeColor(self.active_color)
                return FakeColor(self.color_value)
            self.role = args[0]
            return FakeColor(self.color_value)

    class FakeWidget:
        def __init__(self, color, active_color=None):
            self.color_value = color
            self.active_color = active_color
            self.role = "WindowText"

        def palette(self):
            return FakePalette(self.color_value, self.active_color)

        def foregroundRole(self):
            return self.role

        def ensurePolished(self):
            self.polished = True

    class FakeToolButton(FakeWidget):
        probe_color = "ProbeText"
        created = 0

        def __init__(self):
            super().__init__(self.probe_color)
            FakeToolButton.created += 1

    class FakeStyle:
        def polish(self, widget):
            widget.polished = True

    class FakeApplication:
        current = None

        def __init__(self, stylesheet="", color="AppText"):
            self.stylesheet = stylesheet
            self.color_value = color

        @classmethod
        def instance(cls):
            return cls.current

        def styleSheet(self):
            return self.stylesheet

        def palette(self):
            return FakePalette(self.color_value)

        def style(self):
            return FakeStyle()

    class FakeSize:
        def __init__(self, width, height):
            self.width = width
            self.height = height

    class FakeIcon:
        def __init__(self):
            self.files = []
            self.pixmaps = []

        def addFile(self, path, size=None):
            self.files.append((str(path), size))

        def addPixmap(self, pixmap):
            self.pixmaps.append(pixmap)

        def isNull(self):
            return not self.files and not self.pixmaps

    class FakePainter:
        def __init__(self, target):
            self.target = target
            self.mode = None
            self.fills = []
            self.ended = False
            target.painter = self

        def setCompositionMode(self, mode):
            self.mode = mode

        def fillRect(self, rect, color):
            self.fills.append(color)

        def end(self):
            self.ended = True

    class FakePixmap:
        def __init__(self, source):
            if isinstance(source, FakePixmap):
                self.path = source.path
                self.null = source.null
            else:
                self.path = str(source)
                self.null = not Path(self.path).is_file()
            self.painter = None

        def isNull(self):
            return self.null

        def rect(self):
            return "rect"

    class FakeTimer:
        pending = []

        @classmethod
        def singleShot(cls, delay, callback):
            cls.pending.append((delay, callback))

        @classmethod
        def flush(cls):
            pending = list(cls.pending)
            cls.pending.clear()
            for _, callback in pending:
                callback()

    class FakeQObject:
        def __init__(self, parent=None):
            self.parent = parent

    class FakeEvent:
        def __init__(self, event_type):
            self.event_type = event_type

        def type(self):
            return self.event_type

    fake = types.SimpleNamespace(
        QApplication=FakeApplication,
        QColor=FakeColor,
        QIcon=FakeIcon,
        QPainter=FakePainter,
        QPixmap=FakePixmap,
        QSize=FakeSize,
        QTimer=FakeTimer,
        QObject=FakeQObject,
        QToolButton=FakeToolButton,
        Event=FakeEvent,
        Widget=FakeWidget,
        COMPOSITION_SOURCE_IN="SourceIn",
        EVENT_STYLE_CHANGE="StyleChange",
        PALETTE_ACTIVE_GROUP="Active",
        PALETTE_WINDOW_TEXT="WindowText",
    )

    package_name = "_mo2_theme_icons_test"
    package = types.ModuleType(package_name)
    package.__path__ = [str(PLUGIN)]
    sys.modules[package_name] = package

    qt_module = types.ModuleType(f"{package_name}.qt_compat")
    for name in (
        "QApplication", "QColor", "QIcon", "QPainter", "QPixmap", "QSize",
        "QTimer", "QObject", "QToolButton", "COMPOSITION_SOURCE_IN", "EVENT_STYLE_CHANGE",
        "PALETTE_ACTIVE_GROUP", "PALETTE_WINDOW_TEXT",
    ):
        setattr(qt_module, name, getattr(fake, name))
    sys.modules[f"{package_name}.qt_compat"] = qt_module

    spec = importlib.util.spec_from_file_location(
        f"{package_name}.theme_icons", module_path
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    _THEME_MODULE, _FAKE_QT = module, fake
    return module, fake


class ThemeIconAssetTests(unittest.TestCase):
    def test_icon_assets_are_complete_and_legacy_icons_removed(self):
        icons = PLUGIN / "icons"
        for folder in FOLDERS:
            for action in ACTIONS:
                for size in SIZES:
                    path = icons / folder / f"{action}_{size}.png"
                    self.assertTrue(path.is_file(), str(path))
                    header = path.read_bytes()[:24]
                    self.assertEqual(header[:8], b"\x89PNG\r\n\x1a\n", str(path))
                    width, height = struct.unpack(">II", header[16:24])
                    self.assertEqual((width, height), (size, size), str(path))
        self.assertTrue((icons / "settings.png").is_file())
        for legacy in ("deploy.png", "restore.png", "dry_run.png"):
            self.assertFalse((icons / legacy).exists(), legacy)
        self.assertFalse((icons / "Previews").exists())
        self.assertEqual(list(icons.rglob("*.svg")), [])
        self.assertEqual(list(icons.rglob("*_1024.png")), [])
        for path in PLUGIN.rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            for legacy in ("deploy.png", "restore.png", "dry_run.png"):
                self.assertNotIn(legacy, source, str(path))


class ThemeIconBehaviorTests(unittest.TestCase):
    def setUp(self):
        self.module, self.fake = _load_theme_icons()
        self.fake.QApplication.current = None
        self.fake.QTimer.pending = []

    def test_stylesheet_name_and_cyberpunk_family_matching(self):
        self.assertEqual(
            self.module.stylesheet_file_name(
                "file:///D:/Modding/CP2077/Modlists/PunkCity/stylesheets/Cyberpunk-2077-small.qss"
            ),
            "Cyberpunk-2077-small.qss",
        )
        self.assertEqual(
            self.module.stylesheet_file_name(
                r"D:\Modding\CP2077\Modlists\PunkCity\stylesheets\Netrunner.qss"
            ),
            "Netrunner.qss",
        )
        self.assertEqual(
            self.module.stylesheet_file_name("file:///D:/Themes/Dark%20Mode.qss"),
            "Dark Mode.qss",
        )
        self.assertEqual(self.module.stylesheet_file_name(""), "")
        for value in (
            "file:///stylesheets/Cyberpunk-2077.qss",
            "file:///stylesheets/Cyberpunk-2077-small.qss",
            r"D:\stylesheets\Cyberpunk-2077.qss",
        ):
            self.assertTrue(self.module.is_cyberpunk_stylesheet(value), value)
        for value in (
            "file:///stylesheets/Netrunner.qss",
            "file:///stylesheets/Netrunner-Small.qss",
            "file:///stylesheets/Dark Mode.qss",
            "",
        ):
            self.assertFalse(self.module.is_cyberpunk_stylesheet(value), value)

    def test_cyberpunk_theme_uses_untouched_cyberpunk_files(self):
        self.fake.QApplication.current = self.fake.QApplication(
            "file:///D:/Modding/CP2077/Modlists/PunkCity/stylesheets/Cyberpunk-2077-small.qss",
            "#FFFFFF",
        )
        widget = self.fake.Widget("#24FDFB")
        for action in ACTIONS:
            icon = self.module.theme_icon(action, widget)
            self.assertEqual(icon.pixmaps, [])
            self.assertEqual(len(icon.files), len(SIZES))
            for size, (path, requested) in zip(SIZES, icon.files):
                self.assertTrue(Path(path).as_posix().endswith(f"cyberpunk/{action}_{size}.png"), path)
                self.assertEqual(requested.width, size)
                self.assertEqual(requested.height, size)

    def test_other_themes_tint_mono_files_with_widget_text_color(self):
        self.fake.QApplication.current = self.fake.QApplication(
            "file:///D:/Modding/CP2077/Modlists/PunkCity/stylesheets/Netrunner.qss",
            "#FFFFFF",
        )
        widget = self.fake.Widget("#FF0909")
        for action in ACTIONS:
            icon = self.module.theme_icon(action, widget)
            self.assertEqual(icon.files, [])
            self.assertEqual(len(icon.pixmaps), len(SIZES))
            for size, pixmap in zip(SIZES, icon.pixmaps):
                self.assertTrue(
                    Path(pixmap.path).as_posix().endswith(f"mono/{action}_{size}.png"),
                    pixmap.path,
                )
                self.assertEqual(pixmap.painter.mode, "SourceIn")
                self.assertEqual([color.value for color in pixmap.painter.fills], ["#FF0909"])
                self.assertTrue(pixmap.painter.ended)

    def test_other_themes_tint_with_enabled_text_color_when_widget_is_disabled_or_inactive(self):
        self.fake.QApplication.current = self.fake.QApplication(
            "file:///D:/Modding/CP2077/Modlists/PunkCity/stylesheets/Netrunner.qss",
            "#FFFFFF",
        )
        widget = self.fake.Widget("#707070", active_color="#FF0909")
        icon = self.module.theme_icon("deploy", widget)
        self.assertEqual(len(icon.pixmaps), len(SIZES))
        for pixmap in icon.pixmaps:
            self.assertEqual([color.value for color in pixmap.painter.fills], ["#FF0909"])

    def test_missing_widget_uses_styled_probe_and_default_is_mono(self):
        self.fake.QApplication.current = self.fake.QApplication("", "#EAEAEA")
        self.fake.QToolButton.probe_color = "#FF0909"
        self.fake.QToolButton.created = 0
        icon = self.module.theme_icon("deploy", None)
        self.assertEqual(icon.files, [])
        self.assertEqual(len(icon.pixmaps), len(SIZES))
        self.assertEqual(self.fake.QToolButton.created, 1)
        for size, pixmap in zip(SIZES, icon.pixmaps):
            self.assertTrue(
                Path(pixmap.path).as_posix().endswith(f"mono/deploy_{size}.png"),
                pixmap.path,
            )
            self.assertEqual([color.value for color in pixmap.painter.fills], ["#FF0909"])

    def test_unknown_action_returns_empty_icon(self):
        self.fake.QApplication.current = self.fake.QApplication("", "#FFFFFF")
        icon = self.module.theme_icon("settings", self.fake.Widget("#FFFFFF"))
        self.assertTrue(icon.isNull())

    def test_theme_watcher_debounces_style_change_refresh(self):
        refreshes = []
        watcher = self.module.ThemeWatcher(lambda: refreshes.append("refresh"))
        event = self.fake.Event("StyleChange")
        self.assertFalse(watcher.eventFilter(None, event))
        self.assertFalse(watcher.eventFilter(None, event))
        self.assertEqual(len(self.fake.QTimer.pending), 1)
        self.fake.QTimer.flush()
        self.assertEqual(refreshes, ["refresh"])


class ThemeIconWiringTests(unittest.TestCase):
    def test_ui_uses_theme_icon_everywhere_and_tracks_toolbar_changes(self):
        integration = (PLUGIN / "ui_integration.py").read_text(encoding="utf-8")
        fallback = (PLUGIN / "fallback_tools.py").read_text(encoding="utf-8")
        self.assertIn('theme_icon("deploy", self._toolbar_button)', integration)
        self.assertIn('theme_icon("restore", self._toolbar_button)', integration)
        self.assertIn('theme_icon("redeploy", self._redeploy_button)', integration)
        self.assertIn('self._toolbar_button.setText(model.primary_label)', integration)
        self.assertIn('redeploy.setText("Redeploy")', integration)
        self.assertIn('standard_icon(self._toolbar_button, "SP_MessageBoxWarning")', integration)
        self.assertIn("toolbar.toolButtonStyle()", integration)
        self.assertIn("toolbar.iconSize()", integration)
        self.assertIn("toolButtonStyleChanged.connect", integration)
        self.assertIn("iconSizeChanged.connect", integration)
        self.assertIn("ThemeWatcher", integration)
        self.assertIn("installEventFilter", integration)
        self.assertIn("theme_icon(self._action, self._parent)", fallback)
        self.assertIn("settings.png", fallback)

    def test_release_zip_includes_icon_subfolders_and_excludes_unshipped_assets(self):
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
            with zipfile.ZipFile(archive_path) as archive:
                names = set(archive.namelist())
            for folder in FOLDERS:
                for action in ACTIONS:
                    for size in SIZES:
                        self.assertIn(
                            f"MO2_Hardlink_Builder/icons/{folder}/{action}_{size}.png",
                            names,
                        )
            self.assertIn("MO2_Hardlink_Builder/icons/settings.png", names)
            self.assertFalse(any("Previews" in name for name in names))
            self.assertFalse(any(name.endswith(".svg") for name in names))
            self.assertFalse(any("_1024.png" in name for name in names))
            for legacy in ("deploy.png", "restore.png", "dry_run.png"):
                self.assertNotIn(f"MO2_Hardlink_Builder/icons/{legacy}", names)


if __name__ == "__main__":
    unittest.main()
