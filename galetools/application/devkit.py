"""Use cases: remote-controlled test sessions with a game's DevKit mod (Vanilla+ DevKit for Risk of Rain 2,
Muck DevKit for Muck; both speak the same protocol and write the same logs).

A session is a throw-away copy of a Gale profile (by default every enabled mod) plus the DevKit plugin, started
windowed. The DevKit blocks achievements, Steam stats and the player's saves/settings; in Risk of Rain 2 ProperSave
is pointed at a folder inside the copy, in Muck the DevKit itself redirects MuckSaveGame. The player's data
outside the profile is also snapshotted before and restored after. Commands go through DevKitChannel.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..domain.deps import dependency_closure
from ..domain.devkitlog import SessionSummary, summarize_session
from ..domain.errors import GaleToolsError
from ..ports import Clock, DevKitChannel, GameRunner, PlayerDataGuard, ProfileRepository

SESSION_NAME = "devkit"
PROPERSAVE_CFG = "com.KingEnderBrine.ProperSave.cfg"


@dataclass
class DevKitSession:
    test_dir: Path
    mods: list[str]
    pids: set[int]
    status: dict

    @property
    def info_file(self) -> Path:
        return self.test_dir / "devkit" / "server.json"


class DevKitService:
    def __init__(self, profiles: ProfileRepository, game: GameRunner, channel: DevKitChannel, clock: Clock,
                 settings: Settings, guard: PlayerDataGuard):
        self.profiles = profiles
        self.game = game
        self.guard = guard
        self.channel = channel
        self.clock = clock
        self.settings = settings

    # ------------------------------------------------------------------ paths / state

    @property
    def _suffix(self) -> str:
        """Each game has its own test profile, state and backup (Risk of Rain 2 keeps the original names)."""
        return "" if self.settings.game_slug == "riskofrain2" else "-" + self.settings.game_slug

    @property
    def _state_file(self) -> Path:
        return self.settings.tools_home / "devkit" / f"session{self._suffix}.json"

    @property
    def _test_dir(self) -> Path:
        return self.settings.tools_home / "test-profiles" / (SESSION_NAME + self._suffix)

    def _info_file(self) -> Path:
        return self._test_dir / "devkit" / "server.json"

    @property
    def _player_backup(self) -> Path:
        return self.settings.tools_home / "devkit" / f"player-backup{self._suffix}"

    def _restore_player_data(self) -> list[str]:
        """Puts the player's data back exactly as before the session (only with the game closed)."""
        backup = self._player_backup
        if not (backup / "manifest.json").is_file() or self.game.running_pids():
            return []
        actions = self.guard.restore(backup)
        (backup / "manifest.json").unlink()
        return actions

    def _save_state(self, pids: set[int]) -> None:
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state_file.write_text(json.dumps({"pids": sorted(pids)}), encoding="utf-8")

    def _load_pids(self) -> set[int]:
        try:
            return set(json.loads(self._state_file.read_text(encoding="utf-8")).get("pids", []))
        except (OSError, json.JSONDecodeError):
            return set()

    # ------------------------------------------------------------------ lifecycle

    def start(self, profile: str, mods: list[str] | None = None, width: int = 640, height: int = 360,
              timeout: float = 300, keep: bool = False) -> DevKitSession:
        """keep=True reuses the previous test profile as it was left (its configs and files), e.g. to check that
        something a mod saved in one session is still there after restarting the game."""
        game = self.settings.game
        if not game.devkit:
            raise GaleToolsError(f"No hay DevKit para {game.name}.")
        if self.game.running_pids():
            raise GaleToolsError(f"{game.name} ya está abierto. Ciérralo antes de iniciar una sesión de prueba.")
        # A previous session that crashed or was killed may not have restored the player's settings yet.
        self.last_restore = self._restore_player_data()
        dll = self.settings.devkit_path
        if not dll.is_file():
            raise GaleToolsError(f"No encuentro el DevKit en {dll}. Compílalo y cópialo ahí (o define GALETOOLS_DEVKIT).")

        enabled = [m for m in self.profiles.installed_mods(profile) if m.enabled]
        if mods:
            known = {m.full_name.lower() for m in enabled}
            unknown = [w for w in mods if w.lower() not in known]
            if unknown:
                raise GaleToolsError("No están (o están desactivados) en el perfil: " + ", ".join(unknown))
            chosen = dependency_closure(enabled, mods)
        else:
            chosen = enabled
        reuse = keep and (self._test_dir / "BepInEx").is_dir()
        test_dir = self._test_dir if reuse else self.profiles.build_test_profile(profile, chosen, SESSION_NAME + self._suffix)
        self.profiles.add_plugin(test_dir, dll, game.devkit_plugin)
        if game.slug == "riskofrain2":
            saves = test_dir / "devkit" / "propersave"
            saves.mkdir(parents=True, exist_ok=True)
            self.profiles.set_config(test_dir, PROPERSAVE_CFG, "Main", "SavesDirectory", str(saves))
            self.profiles.set_config(test_dir, PROPERSAVE_CFG, "Main", "UseCloudStorage", "false")
        self.guard.backup(self._player_backup)

        before = self.game.running_pids()
        self.game.start_with_profile(test_dir, ["-screen-fullscreen", "0", "-screen-width", str(width),
                                                "-screen-height", str(height)])
        info = test_dir / "devkit" / "server.json"
        start = self.clock.now()
        started: set[int] = set()
        while self.clock.now() - start < timeout:
            self.clock.sleep(2.0)
            if not started:
                started = self.game.running_pids() - before
                continue
            if not (self.game.running_pids() & started):
                self._restore_player_data()
                raise GaleToolsError("El juego se cerró durante el arranque. Revisa el log del perfil de prueba "
                                     f"({test_dir / 'BepInEx' / 'LogOutput.log'}); el DevKit cierra el juego si no "
                                     "puede bloquear el progreso.")
            if info.is_file() and self.channel.is_ready(info):
                self._save_state(started)
                status = self.channel.request(info, "status", None, 10)
                return DevKitSession(test_dir, [m.full_name for m in chosen], started, status)
        if started:
            self.game.kill(started)
            self._wait_gone(started)
        self._restore_player_data()
        raise GaleToolsError(f"El DevKit no respondió en {int(timeout)} s.")

    def command(self, cmd: str, args: dict | None = None, timeout: float = 180) -> dict:
        return self.channel.request(self._info_file(), cmd, args, timeout)

    def stop(self) -> str:
        pids = self._load_pids() & self.game.running_pids()
        if not pids:
            return "No hay ninguna sesión de prueba abierta."
        try:
            self.channel.request(self._info_file(), "quit", None, 10)
        except GaleToolsError:
            pass
        start = self.clock.now()
        while self.game.running_pids() & pids and self.clock.now() - start < 30:
            self.clock.sleep(1.0)
        forced = bool(self.game.running_pids() & pids)
        if forced:
            self.game.kill(pids)
            self._wait_gone(pids)
        actions = self._restore_player_data()
        files = [a for a in actions if not a.startswith("registro")]
        head = ("Sesión cerrada (forzada)" if forced else "Sesión cerrada") + "; datos del jugador restaurados"
        if not files:
            return head + " (no había cambios en sus archivos)."
        return head + f" ({len(files)} archivo(s) que la prueba había tocado):\n  " + "\n  ".join(files)

    def _wait_gone(self, pids: set[int], limit: float = 30.0) -> None:
        start = self.clock.now()
        while self.game.running_pids() & pids and self.clock.now() - start < limit:
            self.clock.sleep(1.0)

    # ------------------------------------------------------------------ logs

    def session_dir(self) -> Path:
        pointer = self._test_dir / "devkit" / "current-session.txt"
        text = self.profiles.read_text(pointer)
        if not text:
            raise GaleToolsError("No hay ninguna sesión del DevKit registrada todavía.")
        return Path(text.strip())

    def summary(self) -> tuple[Path, SessionSummary]:
        d = self.session_dir()
        events = (self.profiles.read_text(d / "events.jsonl") or "").splitlines()
        frames = (self.profiles.read_text(d / "frames.jsonl") or "").splitlines()
        return d, summarize_session(events, frames)
