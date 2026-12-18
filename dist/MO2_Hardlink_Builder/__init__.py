import mobase

from .qt_compat import QMessageBox
from .fallback_tools import (
    FallbackDeployTool,
    FallbackRestoreTool,
    FallbackSettingsTool,
)

PLUGIN_VERSION = (6, 2, 0)
PLUGIN_VERSION_TEXT = ".".join(map(str, PLUGIN_VERSION))


class HardlinkBuilderPlugin(mobase.IPlugin):
    def __init__(self):
        super().__init__()
        self.__organizer = None
        self.__main_window = None
        self.__ui = None

    def init(self, organizer: mobase.IOrganizer):
        self.__organizer = organizer
        organizer.onAboutToRun(self._on_about_to_run)
        organizer.onUserInterfaceInitialized(self._on_ui_initialized)
        if hasattr(organizer, "onProfileChanged"):
            try:
                organizer.onProfileChanged(self._on_profile_changed)
            except Exception:
                pass
        return True

    def name(self):
        return "Cyberpunk Hardlink Deploy"

    def localizedName(self) -> str:
        return self.name()

    def master(self) -> str:
        return ""

    def author(self):
        return "Vladmir74; Cyberpunk adaptation"

    def description(self):
        return "Deploys the active MO2 profile into the Cyberpunk 2077 game folder with NTFS hardlinks."

    def version(self):
        return mobase.VersionInfo(*PLUGIN_VERSION, mobase.ReleaseType.FINAL)

    def isActive(self) -> bool:
        return True

    def requirements(self) -> list:
        return []

    def settings(self):
        return []

    def _on_ui_initialized(self, main_window):
        self.__main_window = main_window
        try:
            from .ui_integration import get_controller, set_toolbar_active
            controller = get_controller(self.__organizer, main_window)
            self.__ui = controller
            controller.install(main_window)
        except Exception:
            self.__ui = None
            try:
                from .ui_integration import set_toolbar_active
                set_toolbar_active(False)
            except Exception:
                pass

    def _on_profile_changed(self, *args):
        if self.__ui is not None:
            try:
                self.__ui.schedule_refresh()
            except Exception:
                pass

    def _on_about_to_run(self, app_path_str, wd, args):
        try:
            from .controller.game_integration import should_block_launch
            if should_block_launch(self.__organizer, app_path_str):
                QMessageBox.warning(
                    self.__main_window,
                    "Cyberpunk Hardlink Deploy",
                    "The profile is currently deployed with hardlinks.\n"
                    "Restore first before launching through MO2. Use the toolbar Restore button, "
                    "or Launch Directly from the toolbar menu while deployed.",
                )
                return False
        except Exception:
            pass
        return True


def createPlugins() -> list:
    return [
        HardlinkBuilderPlugin(),
        FallbackDeployTool(),
        FallbackRestoreTool(),
        FallbackSettingsTool(),
    ]
