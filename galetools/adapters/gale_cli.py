"""ModManager adapter: drives Gale through its own command line, ror2mm:// deep links and .r2z profile files.

Gale is single-instance, so a second gale.exe forwards its arguments to the open window. Gale then calls
set_focus() on its window (no option against it); `KeepFocus` gives the user's window back its place.
This adapter never edits Gale's database (it only reads which game/profile is active).
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import time
from pathlib import Path

from ..config import Settings
from ..domain.errors import GaleToolsError
from ..domain.models import PackageRef
from .focus import KeepFocus
from .windows import pids_of


class GaleCli:
    def __init__(self, settings: Settings):
        self.settings = settings

    def exe(self) -> Path:
        candidates = [
            self.settings.gale_exe,
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Gale" / "gale.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Gale" / "gale.exe",
        ]
        for c in candidates:
            if c and c.is_file():
                return c
        raise GaleToolsError("No encuentro gale.exe. Define la variable de entorno GALE_EXE con su ruta.")

    def _run(self, args: list[str], wait: float, focus_gale: bool = False) -> None:
        """Runs gale.exe with `args`. Gale brings its window to the front when it gets them; unless
        GALETOOLS_FOCUS=gale or `focus_gale` (the user has to answer a dialog there), the user's window is
        given back the focus (adapters/focus.py)."""
        flags = getattr(subprocess, "DETACHED_PROCESS", 0)
        keep = not focus_gale and os.environ.get("GALETOOLS_FOCUS", "").lower() != "gale"
        with KeepFocus(pids_of("gale.exe") if keep else set()) as focus:
            subprocess.Popen([str(self.exe()), *args], close_fds=True, creationflags=flags)
            if keep:
                focus.watch(wait, refresh_pids=lambda: pids_of("gale.exe"))
            else:
                time.sleep(wait)

    def is_running(self) -> bool:
        return bool(pids_of("gale.exe"))

    def select_profile(self, profile: str) -> None:
        extra = [] if self.is_running() else ["--no-gui"]
        self._run(["--game", self.settings.game_slug, "--profile", profile, *extra], wait=2.0)

    def install_package(self, ref: PackageRef) -> None:
        if not ref.version:
            raise GaleToolsError("Hace falta una versión concreta para instalar.")
        if not self.is_running():
            self._run([], wait=8.0)  # let Gale open and fetch Thunderstore before handling the link
        self._run([f"ror2mm://v1/install/thunderstore.io/{ref.owner}/{ref.name}/{ref.version}/"], wait=3.0)

    def _already_active(self, profile: str | None) -> bool:
        """Whether Gale already has this game (and profile) active. Read-only look at Gale's database: sending
        --game / --profile makes Gale switch, save everything and refresh its screens even when nothing changes."""
        db = Path(os.environ.get("APPDATA", "")) / "com.kesomannen.gale" / "data.sqlite3"
        if not db.is_file():
            return False
        try:
            con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=1.0)
            try:
                game = con.execute("select active_game_slug from manager").fetchone()
                if not game or game[0] != self.settings.game_slug:
                    return False
                if not profile:
                    return True
                row = con.execute(
                    "select p.name from managed_games g join profiles p on p.id = g.active_profile_id where g.slug = ?",
                    (self.settings.game_slug,)).fetchone()
                return bool(row) and row[0] == profile
            finally:
                con.close()
        except sqlite3.Error:
            return False

    def install_local(self, path: Path, profile: str | None) -> None:
        args = []
        if not self._already_active(profile):
            args = ["--game", self.settings.game_slug] + (["--profile", profile] if profile else [])
        self._run(args + ["--install", str(path)], wait=4.0)

    def import_profile(self, path: Path) -> None:
        """Gale treats a first argument ending in 'r2z' as a profile file and imports it into the ACTIVE game,
        so the game is switched first (a separate call: that argument cannot be combined). The switch is always
        sent: Gale's database can lag behind the game shown in its window, and a wrong guess would put the
        profile in another game."""
        if not self.is_running():
            self._run([], wait=8.0)  # let Gale open and fetch Thunderstore before handling the file
        self._run(["--game", self.settings.game_slug], wait=3.0)
        self._run([str(path)], wait=2.0, focus_gale=True)

    def launch(self, profile: str | None, vanilla: bool) -> None:
        args = ["--game", self.settings.game_slug]
        if profile:
            args += ["--profile", profile]
        args.append("--launch")
        if vanilla:
            args.append("--vanilla")
        self._run(args, wait=2.0)
