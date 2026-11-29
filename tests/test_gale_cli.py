"""GaleCli only sends --game / --profile when Gale does not already have them active."""
import sqlite3

from galetools.adapters.gale_cli import GaleCli
from galetools.config import Settings


def _gale_db(appdata, game="riskofrain2", profile="Vanilla+ QoL"):
    folder = appdata / "com.kesomannen.gale"
    folder.mkdir(parents=True)
    con = sqlite3.connect(folder / "data.sqlite3")
    con.executescript("""
        create table manager (id integer primary key, active_game_slug text, hidden_mods json not null default '[]');
        create table managed_games (id integer primary key, slug text, favorite boolean, active_profile_id int);
        create table profiles (id integer primary key, name text, path text, game_slug text);
    """)
    con.execute("insert into manager (id, active_game_slug) values (1, ?)", (game,))
    con.execute("insert into profiles values (1, 'Default', 'p1', 'riskofrain2'), (2, ?, 'p2', 'riskofrain2')", (profile,))
    con.execute("insert into managed_games values (1, 'riskofrain2', 1, 2)")
    con.commit()
    con.close()


def _cli_args(monkeypatch, tmp_path, profile):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    cli = GaleCli(Settings())
    sent = []
    monkeypatch.setattr(cli, "_run", lambda args, wait: sent.append(args))
    cli.install_local(tmp_path / "mod.zip", profile)
    return sent[0]


def test_skips_game_and_profile_when_already_active(monkeypatch, tmp_path):
    _gale_db(tmp_path)
    assert _cli_args(monkeypatch, tmp_path, "Vanilla+ QoL") == ["--install", str(tmp_path / "mod.zip")]


def test_sends_them_when_another_profile_is_active(monkeypatch, tmp_path):
    _gale_db(tmp_path, profile="Otro")
    args = _cli_args(monkeypatch, tmp_path, "Vanilla+ QoL")
    assert args[:4] == ["--game", "riskofrain2", "--profile", "Vanilla+ QoL"]


def test_sends_them_when_gale_has_no_database(monkeypatch, tmp_path):
    args = _cli_args(monkeypatch, tmp_path, "Vanilla+ QoL")
    assert args[:2] == ["--game", "riskofrain2"]
