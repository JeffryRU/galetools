import json
from pathlib import Path

import pytest

from galetools.adapters.gale_profiles import GaleProfileRepository
from galetools.adapters.player_data import FilePlayerDataGuard
from galetools.application.devkit import DevKitService
from galetools.config import Settings
from galetools.domain.devkitlog import summarize_session
from galetools.domain.errors import GaleToolsError
from tests.fakes import FakeClock, FakeDevKitChannel, FakeGame, FakeGuard, FakeProfiles, mod


# --------------------------------------------------------------------------------------------- domain

def test_summary_groups_errors_and_frames():
    events = [
        json.dumps({"kind": "error", "source": "Unity Log", "message": "NullReferenceException: x", "stack": "at A.B()",
                    "occurrence": 1, "scene": "bazaar", "last_command": "stage"}),
        json.dumps({"kind": "error", "source": "Unity Log", "message": "NullReferenceException: x", "occurrence": 2}),
        json.dumps({"kind": "error_counts", "Unity Log|NullReferenceException: x": 40}),
        json.dumps({"kind": "spike", "ms": 120.5, "scene": "bazaar"}),
        json.dumps({"kind": "death", "victim": "CommandoBody", "attacker": "LemurianBody", "scene": "golemplains"}),
        json.dumps({"kind": "cmd_done", "cmd": "stage", "ok": True}),
        '{"kind": "error", "trunc',  # half-written last line
    ]
    frames = [
        json.dumps({"scene": "bazaar", "fps": 120, "low1": 80, "worst_ms": 20, "gc0": 1, "mem_mb": 900, "enemies": 0}),
        json.dumps({"scene": "bazaar", "fps": 100, "low1": 30, "worst_ms": 60, "gc0": 0, "mem_mb": 950, "enemies": 0,
                    "player": {"pos": [1, 2, 3]}}),
    ]
    s = summarize_session(events, frames)
    assert len(s.errors) == 1 and s.errors[0].count == 40 and s.errors[0].stack == "at A.B()"
    assert s.errors[0].last_command == "stage"
    assert s.bad_lines == 1
    bazaar = s.scenes[0]
    assert (bazaar.fps_avg, bazaar.fps_min, bazaar.low1_min, bazaar.worst_ms, bazaar.gc_per_min) == (110.0, 100.0, 30.0, 60.0, 30.0)
    assert s.spikes == [("bazaar", 120.5)] and s.deaths and s.commands == ["stage: ok"]
    assert s.last_player == {"pos": [1, 2, 3]}


# --------------------------------------------------------------------------------------------- adapter

def test_set_config_only_touches_test_profiles(tmp_path):
    repo = GaleProfileRepository(Settings(gale_data=tmp_path / "gale", tools_home=tmp_path / "tools"))
    test_dir = tmp_path / "tools" / "test-profiles" / "devkit"
    cfg = test_dir / "BepInEx" / "config" / "a.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("[Main]\n## comment\nSavesDirectory =\nOther = 1\n\n[Next]\nX = 2\n", encoding="utf-8")
    repo.set_config(test_dir, "a.cfg", "Main", "SavesDirectory", "C:/x")
    repo.set_config(test_dir, "a.cfg", "Next", "Y", "3")
    repo.set_config(test_dir, "a.cfg", "New", "Z", "4")
    text = cfg.read_text(encoding="utf-8")
    assert "SavesDirectory = C:/x" in text and "Other = 1" in text
    assert text.index("Y = 3") > text.index("[Next]") and "[New]\nZ = 4" in text

    real = tmp_path / "gale" / "riskofrain2" / "profiles" / "Mine"
    with pytest.raises(GaleToolsError):
        repo.set_config(real, "a.cfg", "Main", "SavesDirectory", "C:/x")
    with pytest.raises(GaleToolsError):
        repo.add_plugin(real, cfg, "X")


# --------------------------------------------------------------------------------------------- service

def _service(tmp_path, game=None):
    dll = tmp_path / "VanillaPlusDevKit.dll"
    dll.write_bytes(b"dll")
    settings = Settings(tools_home=tmp_path / "tools", devkit_dll=dll)
    profiles = FakeProfiles({"P": [mod("A-Mod"), mod("B-Off", enabled=False), mod("C-Dep")]}, tmp=tmp_path / "tools" / "test-profiles")
    game = game or FakeGame()
    channel = FakeDevKitChannel()
    guard = FakeGuard()
    svc = DevKitService(profiles, game, channel, FakeClock(), settings, guard)
    svc.test_guard = guard
    return svc, profiles, game, channel


def test_start_builds_isolated_session(tmp_path):
    svc, profiles, game, channel = _service(tmp_path)

    def launched():
        game.pids = {42}
        info = tmp_path / "tools" / "test-profiles" / "devkit" / "devkit" / "server.json"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text('{"port": 1, "token": "t"}', encoding="utf-8")
    game.on_start = launched

    session = svc.start("P", width=800, height=600)
    assert profiles.last_test == ("devkit", ["A-Mod", "C-Dep"])         # only enabled mods
    assert profiles.plugins[0][1:] == ("VanillaPlusDevKit.dll", "VanillaPlusDevKit")
    assert ("com.KingEnderBrine.ProperSave.cfg", "Main", "UseCloudStorage", "false") in profiles.configs
    assert svc.test_guard.backups == 1
    file, section, key, value = profiles.configs[0]
    assert (file, section, key) == ("com.KingEnderBrine.ProperSave.cfg", "Main", "SavesDirectory")
    assert Path(value).is_relative_to(tmp_path / "tools" / "test-profiles" / "devkit")  # saves stay in the copy
    assert game.extra_args == ["-screen-fullscreen", "0", "-screen-width", "800", "-screen-height", "600"]
    assert session.pids == {42} and session.status["lock_hooks"] == 12


def test_keep_reuses_previous_test_profile(tmp_path):
    svc, profiles, game, _ = _service(tmp_path)
    test_dir = tmp_path / "tools" / "test-profiles" / "devkit"
    (test_dir / "BepInEx").mkdir(parents=True)

    def launched():
        game.pids = {7}
        info = test_dir / "devkit" / "server.json"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text('{}', encoding="utf-8")
    game.on_start = launched
    svc.start("P", keep=True)
    assert not hasattr(profiles, "last_test")      # not rebuilt
    assert profiles.plugins and profiles.configs     # DevKit and ProperSave isolation still applied


def test_start_refuses_when_game_open_or_devkit_missing(tmp_path):
    svc, _, game, _ = _service(tmp_path)
    game.pids = {1}
    with pytest.raises(GaleToolsError):
        svc.start("P")
    game.pids = set()
    svc.settings.devkit_path.unlink()
    with pytest.raises(GaleToolsError):
        svc.start("P")


def test_stop_without_session(tmp_path):
    svc, _, _, _ = _service(tmp_path)
    assert "No hay" in svc.stop()


def test_leftover_settings_backup_is_restored_before_next_session(tmp_path):
    svc, _, game, _ = _service(tmp_path)
    backup = tmp_path / "tools" / "devkit" / "player-backup" / "manifest.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text("{}", encoding="utf-8")
    svc.settings.devkit_path.unlink()          # start fails early, after restoring
    with pytest.raises(GaleToolsError):
        svc.start("P")
    assert svc.test_guard.restored == 1 and not backup.exists()


def test_player_data_guard_restores_everything(tmp_path):
    data = tmp_path / "LocalLow"
    (data / "ProperSave" / "Saves").mkdir(parents=True)
    keep = data / "profile.xml"
    keep.write_text("progress", encoding="utf-8")
    changed = data / "ProperSave" / "Saves" / "WQoL_P.csv"
    changed.write_text("real", encoding="utf-8")
    deleted = data / "history.xml"
    deleted.write_text("run 1", encoding="utf-8")
    guard = FilePlayerDataGuard(Settings(), dirs=[data], use_registry=False)
    backup = tmp_path / "backup"
    assert guard.backup(backup) == 3

    # what a test session might do
    changed.write_text("test run", encoding="utf-8")
    deleted.unlink()
    (data / "ProperSave" / "Saves" / "new-save.json").write_text("x", encoding="utf-8")
    (data / "Player.log").write_text("log", encoding="utf-8")       # logs are not player data

    actions = guard.restore(backup)
    assert changed.read_text(encoding="utf-8") == "real"
    assert deleted.read_text(encoding="utf-8") == "run 1"
    assert keep.read_text(encoding="utf-8") == "progress"
    assert not (data / "ProperSave" / "Saves" / "new-save.json").exists()
    assert (data / "Player.log").exists()
    assert len(actions) == 3


# --------------------------------------------------------------------------------------------- Muck

def _muck_service(tmp_path):
    from galetools.config import GAMES
    dll = tmp_path / "MuckDevKit.dll"
    dll.write_bytes(b"dll")
    settings = Settings(game=GAMES["muck"], tools_home=tmp_path / "tools", devkit_dll=dll)
    profiles = FakeProfiles({"Muck Multi": [mod("A-Mod")]}, tmp=tmp_path / "tools" / "test-profiles")
    game = FakeGame()
    svc = DevKitService(profiles, game, FakeDevKitChannel(), FakeClock(), settings, FakeGuard())
    return svc, profiles, game


def test_muck_session_uses_its_own_plugin_profile_and_backup(tmp_path):
    svc, profiles, game = _muck_service(tmp_path)
    test_dir = tmp_path / "tools" / "test-profiles" / "devkit-muck"

    def launched():
        game.pids = {9}
        info = test_dir / "devkit" / "server.json"
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text('{}', encoding="utf-8")
    game.on_start = launched
    svc.start("Muck Multi")
    assert profiles.last_test == ("devkit-muck", ["A-Mod"])       # never shares Risk of Rain 2's test profile
    assert profiles.plugins[0][1:] == ("MuckDevKit.dll", "MuckDevKit")
    assert not getattr(profiles, "configs", [])                    # no ProperSave in Muck
    assert svc._player_backup.name == "player-backup-muck"
    assert svc._state_file.name == "session-muck.json"


def test_game_info_devkit_paths():
    from galetools.config import GAMES
    muck, ror2 = GAMES["muck"], GAMES["riskofrain2"]
    assert muck.devkit and ror2.devkit
    assert muck.registry_key == r"HKCU\Software\Dani\Muck"
    assert ror2.registry_key == r"HKCU\Software\Hopoo Games, LLC\Risk of Rain 2"
    assert Settings(game=muck, tools_home=Path("T")).devkit_path == Path("T") / "devkit" / "MuckDevKit.dll"
    assert Settings(tools_home=Path("T")).devkit_path == Path("T") / "devkit" / "VanillaPlusDevKit.dll"


def test_guard_watches_the_games_own_folders(tmp_path, monkeypatch):
    from galetools.config import GAMES
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    guard = FilePlayerDataGuard(Settings(game=GAMES["muck"]), game_dir=tmp_path / "Muck", use_registry=False)
    dirs = guard.watched_dirs()
    assert tmp_path / "AppData" / "LocalLow" / "Dani" / "Muck" in dirs
    assert tmp_path / "Muck" / "Saves" in dirs
    assert not any("Risk of Rain 2" in str(d) for d in dirs)


def test_restore_never_deletes_outside_the_backed_up_folders(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (b / "other-game-save.dat").write_text("keep me", encoding="utf-8")
    backup = tmp_path / "backup"
    FilePlayerDataGuard(Settings(), dirs=[a], use_registry=False).backup(backup)
    # restoring with a guard that watches more folders (e.g. another game's) must not touch them
    FilePlayerDataGuard(Settings(), dirs=[a, b], use_registry=False).restore(backup)
    assert (b / "other-game-save.dat").read_text(encoding="utf-8") == "keep me"
