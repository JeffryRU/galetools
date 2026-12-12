"""Settings, read from environment variables with sensible defaults."""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass
from pathlib import Path

from .domain.errors import GaleToolsError


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


@dataclass(frozen=True)
class GameInfo:
    """A Thunderstore community that Gale manages. `slug` is both Gale's and Thunderstore's identifier."""

    slug: str
    name: str
    steam_app_id: int
    folder: str          # steamapps/common/<folder>
    exe: str
    main_assembly: str   # <exe name>_Data/Managed/<main_assembly>, used to notice game updates
    devkit: bool = False  # the Vanilla+ DevKit test harness only exists for Risk of Rain 2

    @property
    def data_dir(self) -> str:
        return self.exe.removesuffix(".exe") + "_Data"


GAMES: dict[str, GameInfo] = {
    g.slug: g for g in (
        GameInfo("riskofrain2", "Risk of Rain 2", 632360, "Risk of Rain 2", "Risk of Rain 2.exe", "RoR2.dll", devkit=True),
        GameInfo("muck", "Muck", 1625450, "Muck", "Muck.exe", "Assembly-CSharp.dll"),
    )
}
DEFAULT_GAME = "riskofrain2"


def game_info(slug: str) -> GameInfo:
    try:
        return GAMES[slug.strip().lower()]
    except KeyError:
        raise GaleToolsError(f"Juego desconocido: '{slug}'. Juegos soportados: " + ", ".join(sorted(GAMES)))


@dataclass(frozen=True)
class Settings:
    game: GameInfo = GAMES[DEFAULT_GAME]
    default_profile: str = "Default"
    gale_data: Path = Path()
    tools_home: Path = Path()
    gale_exe: Path | None = None
    game_dir: Path | None = None
    devkit_dll: Path | None = None
    user_agent: str = "galetools/2.1 (https://github.com/JeffryRU/galetools)"
    index_max_age: int = 6 * 3600

    @classmethod
    def from_env(cls) -> "Settings":
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        localappdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        game = game_info(os.environ.get("GALETOOLS_GAME", DEFAULT_GAME))
        return cls(
            game=game,
            default_profile=os.environ.get("GALETOOLS_PROFILE", "Default"),
            gale_data=_env_path("GALE_DATA") or appdata / "com.kesomannen.gale",
            # Kept short on purpose: Windows paths are limited to 260 characters.
            tools_home=_env_path("GALETOOLS_HOME") or localappdata / "galetools",
            gale_exe=_env_path("GALE_EXE"),
            game_dir=_game_dir_from_env(game),
            devkit_dll=_env_path("GALETOOLS_DEVKIT"),
        )

    def for_game(self, slug: str | None) -> "Settings":
        """The same settings for another game. The game folder override and the default profile only applied
        to the previous game, so they are dropped (the default profile goes back to Gale's 'Default')."""
        if not slug:
            return self
        game = game_info(slug)
        if game == self.game:
            return self
        return dataclasses.replace(self, game=game, game_dir=_game_dir_from_env(game), default_profile="Default")

    @property
    def game_slug(self) -> str:
        return self.game.slug

    @property
    def steam_app_id(self) -> int:
        return self.game.steam_app_id

    @property
    def devkit_path(self) -> Path:
        """The Vanilla+ DevKit plugin DLL (GALETOOLS_DEVKIT, or <tools_home>/devkit/VanillaPlusDevKit.dll)."""
        return self.devkit_dll or self.tools_home / "devkit" / "VanillaPlusDevKit.dll"

    @property
    def profile_export_dir(self) -> Path:
        """Where .r2z files for Gale are written (GALETOOLS_PROFILE_DIR, or Documents/galetools/profiles).
        Not under AppData: packaged apps (such as the Claude desktop app, which runs the MCP server) get a
        private copy of new AppData folders, and Gale could not open the file there."""
        return _env_path("GALETOOLS_PROFILE_DIR") or Path.home() / "Documents" / "galetools" / "profiles"

    @property
    def profiles_dir(self) -> Path:
        return self.gale_data / self.game_slug / "profiles"


def _game_dir_from_env(game: GameInfo) -> Path | None:
    """GALETOOLS_GAME_DIR for any game; ROR2_DIR is still honoured for Risk of Rain 2."""
    return _env_path("GALETOOLS_GAME_DIR") or (_env_path("ROR2_DIR") if game.slug == "riskofrain2" else None)
