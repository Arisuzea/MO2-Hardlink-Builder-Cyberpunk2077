"""
Game profile abstraction.
Loads game-specific configuration from game_profiles.json at runtime.
No game names are hardcoded in engine files.
"""
import configparser
import json
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

logger = logging.getLogger(__name__)

_PROFILES_FILE = Path(__file__).parent.parent / "game_profiles.json"
DEFAULT_MAX_SAVES = 10
MAX_SAVE_LIMIT = 2_147_483_647
_SAVE_SYNC_SECTION = "SaveSync"


@dataclass(frozen=True)
class SaveSyncConfig:
    enabled: bool = True
    max_saves: int = DEFAULT_MAX_SAVES

    @classmethod
    def load(cls, metadata_dir: Path, *, default_enabled: bool) -> "SaveSyncConfig":
        config, exists = cls._read(metadata_dir / "config.ini")
        if not exists:
            return cls(enabled=default_enabled)

        section = cls._section(config)
        enabled = config.get(section, "Enabled", fallback="false").lower() == "true"
        raw_limit = config.get(section, "MaxSaves", fallback="").lstrip("0")
        limit = DEFAULT_MAX_SAVES
        if len(raw_limit) <= 10 and raw_limit.isascii() and raw_limit.isdecimal():
            value = int(raw_limit)
            if 1 <= value <= MAX_SAVE_LIMIT:
                limit = value
        return cls(enabled=enabled, max_saves=limit)

    def save(self, metadata_dir: Path) -> None:
        if type(self.max_saves) is not int or not 1 <= self.max_saves <= MAX_SAVE_LIMIT:
            raise ValueError("MaxSaves must be a positive 32-bit integer.")

        path = metadata_dir / "config.ini"
        config, _ = self._read(path)
        section = self._section(config)
        if not config.has_section(section):
            config.add_section(section)
        config.set(section, "Enabled", "true" if self.enabled else "false")
        config.set(section, "MaxSaves", str(self.max_saves))

        pending_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=metadata_dir, prefix="config-", suffix=".tmp", delete=False,
            ) as pending:
                pending_path = Path(pending.name)
                config.write(pending)
            pending_path.replace(path)
        finally:
            if pending_path is not None:
                pending_path.unlink(missing_ok=True)

    @staticmethod
    def _read(path: Path) -> tuple[configparser.ConfigParser, bool]:
        config = configparser.ConfigParser(
            interpolation=None, delimiters=("=",), strict=False, default_section=None,
        )
        try:
            with path.open(encoding="utf-8-sig") as source:
                config.read_file(source)
        except FileNotFoundError:
            return config, False
        except configparser.Error as error:
            raise ValueError("Invalid config.ini syntax.") from error
        return config, True

    @staticmethod
    def _section(config: configparser.ConfigParser) -> str:
        return next(
            (name for name in reversed(config.sections()) if name.lower() == _SAVE_SYNC_SECTION.lower()),
            _SAVE_SYNC_SECTION,
        )


@dataclass
class GameProfile:
    game_name: str
    docs_name: str
    appdata_name: str
    ini_prefix: str
    steam_appid: str
    known_loaders: List[str] = field(default_factory=list)
    # Save path routing for non-Bethesda games:
    # save_path_mode: "MyGames" | "SavedGames" | "Documents" | "None"
    #   MyGames    → Documents\My Games\{docs_name}\Saves  (Bethesda standard)
    #   SavedGames → %USERPROFILE%\Saved Games\{save_path_custom}  (e.g. Cyberpunk)
    #   Documents  → Documents\{save_path_custom}  (e.g. Battlefront II)
    #   None       → Save sync disabled (e.g. Morrowind install-dir saves)
    save_path_mode: str = "MyGames"
    save_path_custom: str = ""           # used when save_path_mode is SavedGames or Documents
    uses_plugins_txt: bool = True        # False → skip plugins.txt / loadorder.txt injection
    uses_bethesda_ini: bool = True       # False → skip sLocalSavePath INI patching


def load_game_profiles() -> dict:
    """Returns all profiles keyed by profile ID (e.g. 'skyrim_se')."""
    if not _PROFILES_FILE.exists():
        logger.error("game_profiles.json not found at: %s", _PROFILES_FILE)
        return {}
    try:
        with open(_PROFILES_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        profiles = {}
        for key, data in raw.items():
            profiles[key] = GameProfile(
                game_name=data.get("game_name", key),
                docs_name=data.get("docs_name", key),
                appdata_name=data.get("appdata_name", key),
                ini_prefix=data.get("ini_prefix", key.split("_")[0].capitalize()),
                steam_appid=data.get("steam_appid", "0"),
                known_loaders=data.get("known_loaders", []),
                save_path_mode=data.get("save_path_mode", "MyGames"),
                save_path_custom=data.get("save_path_custom", ""),
                uses_plugins_txt=data.get("uses_plugins_txt", True),
                uses_bethesda_ini=data.get("uses_bethesda_ini", True),
            )
        logger.debug("Loaded %d game profiles.", len(profiles))
        return profiles
    except Exception as e:
        logger.error("Failed to load game_profiles.json: %s", e)
        return {}


def get_profile_for_game(game_name: str) -> GameProfile:
    """
    Returns the GameProfile matching the given MO2 game name.
    Falls back to a synthetic profile using the game name itself.
    """
    profiles = load_game_profiles()

    # Direct match by game_name field
    for profile in profiles.values():
        if profile.game_name.lower() == game_name.lower():
            return profile

    # Partial match
    for profile in profiles.values():
        if game_name.lower() in profile.game_name.lower():
            return profile

    logger.warning("No profile found for game '%s' — using generic fallback.", game_name)
    stem = game_name.split()[0]
    return GameProfile(
        game_name=game_name,
        docs_name=game_name,
        appdata_name=game_name,
        ini_prefix=stem,
        steam_appid="0",
        save_path_mode="MyGames",
        uses_plugins_txt=True,
        uses_bethesda_ini=True,
    )
