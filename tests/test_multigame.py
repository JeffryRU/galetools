"""Other games besides Risk of Rain 2, and whole-profile imports through a .r2z file."""
import io
import zipfile

import pytest

from galetools.adapters.gale_cli import GaleCli
from galetools.application.catalog import CatalogService
from galetools.application.profileimport import ProfileImportService
from galetools.application.scanning import ScanService
from galetools.config import Settings, game_info
from galetools.domain import r2profile
from galetools.domain.errors import GaleToolsError
from galetools.domain.models import PackageInfo, PackageRef
from tests.fakes import FakeManager, FakeProfiles, FakeRegistry, make_zip
from tests.test_gale_cli import _gale_db


def R(text):
    return PackageRef.parse(text)


# ---------------------------------------------------------------------------- settings

def test_settings_for_another_game(monkeypatch):
    monkeypatch.delenv("GALETOOLS_GAME", raising=False)
    monkeypatch.setenv("GALETOOLS_PROFILE", "Vanilla+ QoL")
    s = Settings.from_env()
    assert s.game_slug == "riskofrain2" and s.default_profile == "Vanilla+ QoL"
    muck = s.for_game("Muck")
    assert muck.game_slug == "muck" and muck.steam_app_id == 1625450
    assert muck.profiles_dir.parts[-2:] == ("muck", "profiles")
    assert muck.default_profile == "Default"  # the RoR2 profile name means nothing for Muck
    assert muck.game.data_dir == "Muck_Data"
    assert s.for_game(None) is s and s.for_game("riskofrain2") is s


def test_game_from_env_and_unknown_game(monkeypatch):
    monkeypatch.setenv("GALETOOLS_GAME", "muck")
    assert Settings.from_env().game.name == "Muck"
    with pytest.raises(GaleToolsError, match="Juegos soportados"):
        game_info("hollowknight")


# ---------------------------------------------------------------------------- r2z

def test_closure_picks_highest_version_and_follows_dependencies():
    deps = {
        "A-Mod-1.0.0": [R("BepInEx-Pack-5.4.1100"), R("Lib-Helper-1.0.0")],
        "B-Mod-2.0.0": [R("BepInEx-Pack-5.4.1101")],
        "Lib-Helper-1.0.0": [R("Lib-Core-0.1.0")],
    }
    out = r2profile.resolve_closure([R("A-Mod-1.0.0"), R("B-Mod-2.0.0")], lambda r: deps.get(str(r), []))
    assert [str(r) for r in out] == ["A-Mod-1.0.0", "B-Mod-2.0.0", "BepInEx-Pack-5.4.1101",
                                     "Lib-Helper-1.0.0", "Lib-Core-0.1.0"]


def test_closure_requires_versions():
    with pytest.raises(GaleToolsError):
        r2profile.resolve_closure([R("A-Mod")], lambda r: [])


def test_r2x_manifest_and_zip():
    text = r2profile.render_r2x('Muck "Multi"', "muck", [R("A-Mod-1.2.3")])
    assert text.splitlines()[:3] == ['profileName: "Muck \\"Multi\\""', 'community: "muck"', "mods:"]
    assert '  - name: "A-Mod"' in text and "      patch: 3" in text and "    enabled: true" in text
    with zipfile.ZipFile(io.BytesIO(r2profile.build_r2z("P", "muck", [R("A-Mod-1.2.3")]))) as z:
        assert z.namelist() == ["export.r2x"]
    assert r2profile.safe_file_name('Muck: Solo?') == "Muck_ Solo_"


# ---------------------------------------------------------------------------- import service

class _Dec:
    def is_managed(self, path):
        return path.suffix == ".dll"

    def decompile(self, dll, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "P.cs").write_text("class P {}")
        return None


class _Av:
    def __init__(self, bad=()):
        self.bad = bad

    def scan(self, path):
        return "Threat found" if any(b in str(path) for b in self.bad) else "Scanning found no threats."


def _import_service(tmp_path, bad=(), profiles=("Default",)):
    packages = [PackageInfo(R("A-Mod"), "1.0.0"), PackageInfo(R("BepInEx-Pack"), "5.4.1101")]
    zips = {str(R(f"{p.ref.full_name}-{p.latest_version}")): make_zip(
        tmp_path / "dl" / f"{p.ref.full_name}" / "package.zip", {"plugins/x.dll": b"MZ"}) for p in packages}
    reg = FakeRegistry(packages, zips)
    reg.deps = {"A-Mod-1.0.0": ["BepInEx-Pack-5.4.1101"]}
    catalog = CatalogService(reg)
    manager = FakeManager()
    svc = ProfileImportService(catalog, reg, manager, ScanService(catalog, reg, _Dec(), _Av(bad)),
                               FakeProfiles({p: [] for p in profiles}), tmp_path / "out", "muck")
    return svc, manager


def test_import_scans_everything_then_sends_one_file(tmp_path):
    svc, manager = _import_service(tmp_path)
    out = svc.import_profile("Muck Solo", [R("a-mod")])
    assert [str(r) for r in out.mods] == ["A-Mod-1.0.0", "BepInEx-Pack-5.4.1101"]
    assert len(out.scans) == 2 and out.sent and manager.calls == [("import", "Muck Solo.r2z")]
    with zipfile.ZipFile(out.file) as z:
        manifest = z.read("export.r2x").decode()
    assert 'profileName: "Muck Solo"' in manifest and '"BepInEx-Pack"' in manifest


def test_import_sends_nothing_when_antivirus_flags_a_dependency(tmp_path):
    svc, manager = _import_service(tmp_path, bad=("BepInEx-Pack",))
    out = svc.import_profile("Muck Solo", [R("A-Mod")])
    assert out.blocked == ["BepInEx-Pack-5.4.1101"] and not out.sent and manager.calls == []


def test_import_refuses_existing_profile_name(tmp_path):
    svc, manager = _import_service(tmp_path, profiles=("Default", "Muck Solo"))
    with pytest.raises(GaleToolsError, match="Ya existe"):
        svc.import_profile("muck solo", [R("A-Mod")])
    assert manager.calls == []


# ---------------------------------------------------------------------------- Gale command line

def _sent(monkeypatch, tmp_path, settings):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    cli = GaleCli(settings)
    sent = []
    monkeypatch.setattr(cli, "_run", lambda args, wait, focus_gale=False: sent.append((args, focus_gale)))
    monkeypatch.setattr(cli, "is_running", lambda: True)
    cli.import_profile(tmp_path / "Muck Solo.r2z")
    return sent


def test_import_switches_game_first_then_passes_the_file_alone(monkeypatch, tmp_path):
    _gale_db(tmp_path)  # Risk of Rain 2 active
    sent = _sent(monkeypatch, tmp_path, Settings().for_game("muck"))
    assert sent == [(["--game", "muck"], False), ([str(tmp_path / "Muck Solo.r2z")], True)]


def test_import_switches_game_even_when_the_database_says_it_is_active(monkeypatch, tmp_path):
    _gale_db(tmp_path, game="muck")  # the database can lag behind Gale's window
    sent = _sent(monkeypatch, tmp_path, Settings().for_game("muck"))
    assert sent == [(["--game", "muck"], False), ([str(tmp_path / "Muck Solo.r2z")], True)]


def test_profile_files_are_written_outside_appdata(monkeypatch):
    monkeypatch.delenv("GALETOOLS_PROFILE_DIR", raising=False)
    assert "AppData" not in str(Settings().profile_export_dir)


# ---------------------------------------------------------------------------- Thunderstore errors

def _http_error(code):
    import urllib.error
    return urllib.error.HTTPError("https://thunderstore.io/x", code, "err", {}, None)


class _Resp:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.data


def test_thunderstore_retries_temporary_errors_then_succeeds(monkeypatch):
    from galetools.adapters import thunderstore
    answers = [_http_error(503), _http_error(502), b"ok"]

    def fake_urlopen(req, timeout):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return _Resp(a)

    monkeypatch.setattr(thunderstore.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(thunderstore.time, "sleep", lambda s: None)
    assert thunderstore.ThunderstoreRegistry(Settings())._get("https://thunderstore.io/x") == b"ok"


def test_thunderstore_gives_a_readable_error(monkeypatch):
    from galetools.adapters import thunderstore
    calls = []

    def fake_urlopen(req, timeout):
        calls.append(1)
        raise _http_error(503)

    monkeypatch.setattr(thunderstore.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(thunderstore.time, "sleep", lambda s: None)
    with pytest.raises(GaleToolsError, match="503.*temporal"):
        thunderstore.ThunderstoreRegistry(Settings())._get("https://thunderstore.io/x")
    assert len(calls) == 3
    calls.clear()

    def not_found(req, timeout):
        calls.append(1)
        raise _http_error(404)

    monkeypatch.setattr(thunderstore.urllib.request, "urlopen", not_found)
    with pytest.raises(GaleToolsError, match="404"):
        thunderstore.ThunderstoreRegistry(Settings())._get("https://thunderstore.io/x")
    assert len(calls) == 1  # not retried


def test_download_falls_back_to_the_cdn(monkeypatch, tmp_path):
    from galetools.adapters import thunderstore
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", "{}")
    asked = []

    def fake_get(self, url, timeout=120):
        asked.append(url)
        if url.startswith(thunderstore.CDN):
            return buf.getvalue()
        raise GaleToolsError("Thunderstore respondió 503")

    monkeypatch.setattr(thunderstore.ThunderstoreRegistry, "_get", fake_get)
    reg = thunderstore.ThunderstoreRegistry(Settings(tools_home=tmp_path))
    path = reg.download(R("MichMcb-MuckSaveGame-0.9.1"))
    assert zipfile.is_zipfile(path)
    assert asked[-1] == f"{thunderstore.CDN}/MichMcb-MuckSaveGame-0.9.1.zip"


def test_doorstop_arguments_follow_the_pack_version(tmp_path):
    from galetools.adapters.steam_game import doorstop_args
    pre = tmp_path / "BepInEx" / "core" / "BepInEx.Preloader.dll"
    v4 = tmp_path / "ror2"
    v4.mkdir()
    (v4 / ".doorstop_version").write_text("4.0.0", encoding="utf-8")
    assert doorstop_args(v4, pre)[:3] == ["--doorstop-enabled", "true", "--doorstop-target-assembly"]
    muck = tmp_path / "muck"          # BepInExPack_Muck: doorstop 3, only the start script is copied
    muck.mkdir()
    (muck / "start_game_bepinex.sh").write_text('        --doorstop-target)\n', encoding="utf-8")
    assert doorstop_args(muck, pre)[:3] == ["--doorstop-enable", "true", "--doorstop-target"]
    ini = tmp_path / "ini"
    ini.mkdir()
    (ini / "doorstop_config.ini").write_text("[UnityDoorstop]\nenabled=true\n", encoding="utf-8")
    assert doorstop_args(ini, pre)[0] == "--doorstop-enable"
    assert doorstop_args(tmp_path / "none", pre)[0] == "--doorstop-enabled"
