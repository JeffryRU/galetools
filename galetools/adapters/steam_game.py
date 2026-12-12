"""GameRunner adapter: starts the game (Risk of Rain 2, Muck...) through Steam with BepInEx pointed at a given profile.

Uses the same doorstop 4 arguments Gale uses, so no files of the game folder are modified.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from ..config import Settings
from ..domain.errors import GaleToolsError
from . import windows


class SteamGameRunner:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.game = settings.game

    @property
    def name(self) -> str:
        return self.game.name

    def game_dir(self) -> Path:
        exe = self.game.exe
        if self.settings.game_dir and (self.settings.game_dir / exe).is_file():
            return self.settings.game_dir
        for lib in windows.steam_libraries():
            d = lib / "steamapps" / "common" / self.game.folder
            if (d / exe).is_file():
                return d
        raise GaleToolsError(f"No encuentro {self.game.name}. Define GALETOOLS_GAME_DIR con la carpeta del juego.")

    def build_id(self) -> str:
        dll = self.game_dir() / self.game.data_dir / "Managed" / self.game.main_assembly
        try:
            st = dll.stat()
            return f"{st.st_size}-{int(st.st_mtime)}"
        except OSError:
            return "desconocido"

    def running_pids(self) -> set[int]:
        return windows.pids_of(self.game.exe)

    def start_with_profile(self, profile_dir: Path, extra_args: list[str] | None = None) -> None:
        if not (self.game_dir() / "winhttp.dll").is_file():
            raise GaleToolsError("Falta winhttp.dll (doorstop) en la carpeta del juego. Lanza el juego una vez con mods desde Gale.")
        preloader = profile_dir / "BepInEx" / "core" / "BepInEx.Preloader.dll"
        steam = windows.steam_dir() / "steam.exe"
        subprocess.Popen([str(steam), "-applaunch", str(self.settings.steam_app_id),
                          "--doorstop-enabled", "true", "--doorstop-target-assembly", str(preloader),
                          *(extra_args or [])])

    def kill(self, pids: set[int]) -> None:
        windows.kill(pids)
