"""MCP server (stdio) exposing the same use cases as galectl, for every game galetools knows (see config.GAMES).

Run: galetools-mcp   or   python -m galetools.entrypoints.mcp_server
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

try:  # MCP Python SDK v2
    from mcp.server import MCPServer as _Server
except ImportError:  # v1
    from mcp.server.fastmcp import FastMCP as _Server

from ..application.loadtest import LoadTestSettings
from ..config import Settings
from ..container import App, build_app
from ..domain.errors import GaleToolsError
from ..domain.models import PackageRef
from . import presenters as view

_settings = Settings.from_env()
_apps: dict[str, App] = {}
mcp = _Server("gale-ror2")


def _a(game: str = "") -> App:
    """The app for a game slug ('' = GALETOOLS_GAME, Risk of Rain 2 by default), built once per game."""
    settings = _settings.for_game(game or None)
    if settings.game_slug not in _apps:
        _apps[settings.game_slug] = build_app(settings)
    return _apps[settings.game_slug]


def _safe(fn: Callable[[], str]) -> str:
    try:
        return fn()
    except GaleToolsError as e:
        return "Error: " + str(e)


def _p(profile: str, game: str = "") -> str:
    return profile or _a(game).settings.default_profile



@mcp.tool()
def gale_status(game: str = "") -> str:
    """Whether Gale and the game are running, the game folder, and the game's Gale profiles.
    Every tool takes `game`: the Gale/Thunderstore slug (riskofrain2, muck); empty = GALETOOLS_GAME or
    riskofrain2. The devkit_* tools work for riskofrain2 (Vanilla+ DevKit) and muck (Muck DevKit)."""
    return _safe(lambda: view.status(_a(game).profiles.status()))


@mcp.tool()
def list_mods(profile: str = "", game: str = "") -> str:
    """Lists the mods of a Gale profile (default profile if empty) with version and enabled state."""
    return _safe(lambda: view.mods(_p(profile, game), _a(game).profiles.mods(_p(profile, game))))


@mcp.tool()
def search_mods(query: str, limit: int = 15, game: str = "") -> str:
    """Searches the game's mods on Thunderstore by name and description, most downloaded first."""
    return _safe(lambda: view.search(query, *_a(game).catalog.search(query, limit)))


@mcp.tool()
def mod_info(name: str, profile: str = "", game: str = "") -> str:
    """Folders, version and dependencies of one installed mod (partial names allowed)."""
    return _safe(lambda: view.mod_info(_a(game).profiles.find(_p(profile, game), name)))


@mcp.tool()
def scan_package(package: str, antivirus: bool = True, game: str = "") -> str:
    """Security-scans a Thunderstore package (Owner-Name or Owner-Name-1.2.3): decompiles it, flags risky
    APIs and native code, and runs Windows Defender. Only downloads; never runs the mod."""
    return _safe(lambda: view.scan(_a(game).scanner.scan(PackageRef.parse(package), run_malware_scan=antivirus)))


@mcp.tool()
def install_mod(package: str, profile: str = "", scan_first: bool = True, game: str = "") -> str:
    """Installs a Thunderstore mod (with dependencies) into a Gale profile through Gale itself.
    Scans it first by default and refuses if the antivirus flags it."""
    return _safe(lambda: view.install(_a(game).installer.install(PackageRef.parse(package), _p(profile, game), scan_first)))


@mcp.tool()
def install_local_mod(path: str, profile: str = "", game: str = "") -> str:
    """Imports a local Thunderstore-style .zip into a Gale profile through Gale (no dialog)."""
    return _safe(lambda: "Enviado a Gale: importar " + _a(game).installer.install_local(Path(path), _p(profile, game)).name)


@mcp.tool()
def import_profile(name: str, mods: list[str], game: str = "", scan_first: bool = True, antivirus: bool = True) -> str:
    """Creates a NEW Gale profile holding these Thunderstore mods (Owner-Name or Owner-Name-1.2.3) plus all their
    dependencies. Security-scans every package first and sends nothing if the antivirus flags one. Gale then
    creates the profile in that game and downloads everything itself (progress shows in Gale's window).
    Refuses if a profile with that name already exists."""
    return _safe(lambda: view.profile_import(_a(game).profile_import.import_profile(
        name, [PackageRef.parse(m) for m in mods], scan_first=scan_first, run_malware_scan=antivirus)))


@mcp.tool()
def verify_profile(profile: str = "", fix: bool = False, only: str = "", game: str = "") -> str:
    """Compares every installed mod with its official package and lists missing files.
    fix=True restores them from the official package."""
    return _safe(lambda: view.verify(_a(game).verifier.verify_profile(_p(profile, game), fix, only or None)))


@mcp.tool()
def read_game_log(profile: str = "", game: str = "") -> str:
    """Summarises the profile's last BepInEx log: loaded plugins, grouped errors, enabled mods that did not load."""
    return _safe(lambda: view.diagnosis(_a(game).diagnostics.diagnose(_p(profile, game))))


@mcp.tool()
def launch_game(profile: str = "", vanilla: bool = False, game: str = "") -> str:
    """Starts the game through Gale with a profile (or without mods if vanilla=True)."""
    def go() -> str:
        _a(game).installer.launch(_p(profile, game), vanilla)
        return "Lanzando " + _a(game).settings.game.name
    return _safe(go)


@mcp.tool()
def test_mod_load(mods: list[str], profile: str = "", settle_seconds: int = 45, game: str = "") -> str:
    """Starts the game with ONLY these mods (+ dependencies + core libraries) from a temporary copy of the
    profile, waits for loading, closes the game and reports errors not present in the base game.
    Refuses if the game is already open. Empty list = only core libraries."""
    return _safe(lambda: view.load_test(_a(game).loadtests.run_vs_baseline(_p(profile, game), mods, LoadTestSettings(settle_seconds))))


@mcp.tool()
def test_each_mod(profile: str = "", settle_seconds: int = 30, game: str = "") -> str:
    """Loads every enabled mod on its own and reports which ones log errors. ~1 minute per mod;
    opens and closes the game repeatedly."""
    return _safe(lambda: view.load_tests(_a(game).loadtests.test_each(_p(profile, game), LoadTestSettings(settle_seconds))))


@mcp.tool()
def bisect_error(error_text: str, profile: str = "", settle_seconds: int = 45, game: str = "") -> str:
    """Binary-searches which single mod makes `error_text` appear in the log (opens/closes the game several times)."""
    return _safe(lambda: view.bisect(*_a(game).loadtests.bisect(_p(profile, game), error_text, LoadTestSettings(settle_seconds))))


@mcp.tool()
def devkit_start(mods: list[str] | None = None, profile: str = "", width: int = 640, height: int = 360,
                 keep: bool = False, game: str = "riskofrain2") -> str:
    """Opens a remote-controlled TEST session: a throw-away copy of the profile (all enabled mods, or only
    `mods` + dependencies) plus the game's DevKit, in a small muted window behind the others. Achievements,
    Steam stats, settings and saves are blocked or redirected into the copy, so the player's progress is never
    touched; the player's data outside the profile is backed up and restored by devkit_stop. Refuses if the game
    is already open. keep=True reuses the previous test profile as it was left (to test persistence across
    restarts). game: riskofrain2 or muck (Muck lobbies created by the DevKit are always private)."""
    return _safe(lambda: view.devkit_started(_a(game).devkit.start(_p(profile, game), mods or None, width, height, keep=keep)))


@mcp.tool()
def devkit_command(cmd: str, args: dict | None = None, timeout: float = 180, game: str = "riskofrain2") -> str:
    """Sends a command to the running DevKit session and returns its JSON result. `help` lists them all.
    Muck: status, mods, list {what:items|powerups|mobs, filter}, start_game {difficulty:Easy|Normal|Gamer,
    gamemode:Survival|Versus|Creative, friendly_fire, seed}, give {item,amount}, powerup {name,count}, god {on},
    heal, tp {x,y,z|dx,dy,dz}, kill_mobs {radius}, spawn_mob {name,count,distance}, timescale {value}, players,
    die, revive, screenshot {name}, ui_buttons, ui_click {text}, chat {text}, wait {seconds}, quit.
    Risk of Rain 2: help, status, mods,
    start_run {survivor,difficulty,artifacts}, stage {scene}, give {item,count}, equip {equipment}, money {amount},
    god {on}, tp {x,y,z|to:'teleporter'}, kill_enemies, timescale {value}, tab {on}, screenshot {name} (returns a
    .png path you can read), console {cmd}, walk {forward,right,seconds,jump,sprint}, interactables {radius},
    interact {name}, wait {seconds}, quit."""
    return _safe(lambda: json.dumps(_a(game).devkit.command(cmd, args or {}, timeout), ensure_ascii=False, indent=2))


@mcp.tool()
def devkit_log(game: str = "riskofrain2") -> str:
    """Summary of the current/last DevKit session: grouped errors with stack traces and context, FPS / 1% low /
    worst frame / GC per scene, frame spikes, deaths, out-of-bounds zones, commands and the last player state."""
    return _safe(lambda: view.devkit_summary(*_a(game).devkit.summary()))


@mcp.tool()
def devkit_stop(game: str = "riskofrain2") -> str:
    """Closes the DevKit test session (asks the game to quit, kills it after 30 s) and restores the player's data."""
    return _safe(_a(game).devkit.stop)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
