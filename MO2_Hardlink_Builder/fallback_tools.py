"""IPluginTool fallback entries shown only when toolbar attachment fails."""

from pathlib import Path

import mobase

from .model.version import PLUGIN_VERSION
from .qt_compat import QIcon
from .theme_icons import theme_icon


class _FallbackTool(mobase.IPluginTool):
    _action = "deploy"
    _label = "Deploy"

    def __init__(self):
        super().__init__()
        self._organizer = None
        self._parent = None

    def init(self, organizer: mobase.IOrganizer) -> bool:
        self._organizer = organizer
        return True

    def name(self) -> str:
        return f"MO2 Hardlinker [Cyberpunk 2077] Fallback {self._label}"

    def localizedName(self) -> str:
        return self.name()

    def master(self) -> str:
        return ""

    def author(self) -> str:
        return "ReiiXz / Arisuzea"

    def description(self) -> str:
        return f"Fallback Tools menu entry for MO2 Hardlinker [Cyberpunk 2077]: {self._label}."

    def version(self) -> mobase.VersionInfo:
        return mobase.VersionInfo(*PLUGIN_VERSION, mobase.ReleaseType.FINAL)

    def enabledByDefault(self) -> bool:
        from .ui_integration import fallback_tools_enabled
        return fallback_tools_enabled()

    def isActive(self) -> bool:
        from .ui_integration import fallback_tools_enabled
        return fallback_tools_enabled()

    def requirements(self) -> list:
        return []

    def settings(self) -> list:
        return []

    def setParentWidget(self, parent) -> None:
        self._parent = parent

    def displayName(self) -> str:
        return f"MO2 Hardlinker [Cyberpunk 2077]: {self._label}"

    def tooltip(self) -> str:
        return f"MO2 Hardlinker [Cyberpunk 2077]: {self._label}"

    def icon(self) -> QIcon:
        if self._action == "settings":
            return QIcon(str(Path(__file__).resolve().parent / "icons" / "settings.png"))
        return theme_icon(self._action, self._parent)

    def display(self) -> None:
        from .ui_integration import show_fallback_action
        if self._organizer is not None:
            show_fallback_action(self._organizer, self._parent, self._action)


class FallbackDeployTool(_FallbackTool):
    _action = "deploy"
    _label = "Deploy"


class FallbackRestoreTool(_FallbackTool):
    _action = "restore"
    _label = "Restore"


class FallbackSettingsTool(_FallbackTool):
    _action = "settings"
    _label = "Settings"
