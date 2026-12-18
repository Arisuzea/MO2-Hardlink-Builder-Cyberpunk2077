import mobase

from .qt_compat import QMessageBox
from .fallback_tools import (
    FallbackDeployTool,
    FallbackRestoreTool,
    FallbackSettingsTool,
)

PLUGIN_VERSION = (6, 3, 0)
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
        organizer.onFinishedRun(self._on_finished_run)
        organizer.onUserInterfaceInitialized(self._on_ui_initialized)
        if hasattr(organizer, "onProfileChanged"):
            try:
                organizer.onProfileChanged(self._on_profile_changed)
            except Exception:
                pass
        try:
            mod_list = organizer.modList()
            mod_list.onModStateChanged(self._on_mod_state_changed)
            mod_list.onModMoved(self._on_mod_moved)
            mod_list.onModRemoved(self._on_mod_removed)
            mod_list.onModInstalled(self._on_mod_installed)
        except Exception:
            pass
        try:
            organizer.onPluginSettingChanged(self._on_plugin_setting_changed)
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
        try:
            return [mobase.PluginSetting(
                "autoDeployFiles",
                "Watch mods/ and auto-deploy individual changed winning files",
                False,
            )]
        except Exception:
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

    def _on_mod_state_changed(self, states):
        if self.__ui is None:
            return
        try:
            for name in (states or {}).keys():
                self.__ui.on_modlist_event("state", str(name))
        except Exception:
            pass

    def _on_mod_moved(self, name, old_priority, new_priority):
        if self.__ui is not None:
            try:
                self.__ui.on_modlist_event("moved", str(name))
            except Exception:
                pass

    def _on_mod_removed(self, name):
        if self.__ui is not None:
            try:
                self.__ui.on_modlist_event("removed", str(name))
            except Exception:
                pass

    def _on_mod_installed(self, mod):
        if self.__ui is None:
            return
        try:
            name = mod.name() if hasattr(mod, "name") else str(mod)
            self.__ui.on_modlist_event("installed", str(name))
        except Exception:
            pass

    def _on_plugin_setting_changed(self, plugin_name, key, old_value, new_value):
        if str(plugin_name) != self.name() or str(key) != "autoDeployFiles":
            return
        if self.__ui is not None:
            try:
                self.__ui.apply_auto_setting(new_value)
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
        if self.__ui is not None:
            try:
                self.__ui.notify_tool_session(True)
            except Exception:
                pass
        return True

    def _on_finished_run(self, app_path_str, exit_code):
        if self.__ui is not None:
            try:
                self.__ui.notify_tool_session(False)
            except Exception:
                pass


def createPlugins() -> list:
    return [
        HardlinkBuilderPlugin(),
        FallbackDeployTool(),
        FallbackRestoreTool(),
        FallbackSettingsTool(),
    ]
