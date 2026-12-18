"""MO2 API glue and direct launch helpers."""

import os
import subprocess
from pathlib import Path

from ..model.engines.deploy_engine import DeploymentEngine
from ..model.state import load_state

GAME_PLUGIN_NAME = "Cyberpunk 2077 Support Plugin"
PLUGIN_NAME = "Cyberpunk Hardlink Deploy"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def _as_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    return default


def read_game_settings(organizer):
    def get(key, default):
        try:
            return _as_bool(organizer.pluginSetting(GAME_PLUGIN_NAME, key), default)
        except Exception:
            return default

    return {
        "enforce_archive_load_order": get("enforce_archive_load_order", True),
        "reverse_archive_load_order": get("reverse_archive_load_order", True),
        "skipStartScreen": get("skipStartScreen", False),
    }


def collect_active_mods(organizer):
    mod_list = organizer.modList()
    try:
        all_mods = mod_list.allModsByProfilePriority()
    except TypeError:
        all_mods = mod_list.allModsByProfilePriority(organizer.profile())
    try:
        active_flag = 0x02
    except Exception:
        active_flag = 0x02
    result = []
    for name in all_mods:
        if str(name).strip().lower() == "overwrite":
            continue
        try:
            if mod_list.state(name) & active_flag:
                result.append(name)
        except Exception:
            continue
    return result


def state_dir_for(organizer, profile_name=None):
    base = Path(organizer.pluginDataPath())
    if profile_name is None:
        profile_name = organizer.profile().name()
    return base / "MO2_Hardlink_Builder" / profile_name


def build_engine(organizer, log=None):
    mods_dir = Path(organizer.modsPath())
    overwrite_dir = Path(organizer.overwritePath())
    profile = organizer.profile()
    profile_name = profile.name()
    profile_dir = Path(profile.absolutePath())
    game = organizer.managedGame()
    game_root = Path(game.gameDirectory().absolutePath())
    game_exe = game.binaryName()
    return DeploymentEngine(
        mods_dir=mods_dir,
        overwrite_dir=overwrite_dir,
        profile_dir=profile_dir,
        profile_name=profile_name,
        game_root=game_root,
        game_executable=game_exe,
        state_dir=state_dir_for(organizer, profile_name),
        active_mods=collect_active_mods(organizer),
        settings=read_game_settings(organizer),
        harvest_filter_path=PLUGIN_ROOT / "harvest_filters.txt",
        log=log,
    )


def target_exe_paths(organizer):
    game = organizer.managedGame()
    root = Path(game.gameDirectory().absolutePath())
    exe = Path(game.binaryName())
    exe_path = exe if exe.is_absolute() else root / exe
    return {
        os.path.normcase(os.path.abspath(str(exe_path))),
        os.path.normcase(os.path.abspath(str(root / "REDprelauncher.exe"))),
        os.path.normcase(os.path.abspath(str(root / "tools" / "redmod" / "bin" / "redMod.exe"))),
    }


def should_block_launch(organizer, app_path_str):
    if os.path.normcase(os.path.abspath(str(app_path_str))) not in target_exe_paths(organizer):
        return False
    try:
        state = load_state(state_dir_for(organizer)).get("state", "Clean")
    except ValueError:
        return True
    return state not in ("Clean",)


def launch_game(organizer, settings=None):
    game = organizer.managedGame()
    root = Path(game.gameDirectory().absolutePath())
    exe = Path(game.binaryName())
    exe_path = exe if exe.is_absolute() else root / exe
    args = [str(exe_path), "--launcher-skip", "-modded"]
    if settings and settings.get("skipStartScreen"):
        args.append("-skipStartScreen")
    return subprocess.Popen(args, cwd=str(exe_path.parent)).pid
