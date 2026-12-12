"""Composition root: the only place that knows which adapter implements each port."""
from __future__ import annotations

from dataclasses import dataclass

from .adapters.devkit_client import TcpDevKitChannel
from .adapters.gale_cli import GaleCli
from .adapters.gale_profiles import GaleProfileRepository
from .adapters.player_data import FilePlayerDataGuard
from .adapters.security import DefenderScanner, IlSpyDecompiler, JsonFileCache
from .adapters.steam_game import SteamGameRunner
from .adapters.thunderstore import ThunderstoreRegistry
from .adapters.windows import SystemClock
from .application.catalog import CatalogService, ProfileService
from .application.devkit import DevKitService
from .application.diagnostics import DiagnosticsService
from .application.installing import InstallService
from .application.loadtest import LoadTestService
from .application.profileimport import ProfileImportService
from .application.scanning import ScanService
from .application.verification import VerifyService
from .config import Settings


@dataclass
class App:
    settings: Settings
    catalog: CatalogService
    profiles: ProfileService
    scanner: ScanService
    installer: InstallService
    profile_import: ProfileImportService
    verifier: VerifyService
    diagnostics: DiagnosticsService
    loadtests: LoadTestService
    devkit: DevKitService


def _game_dir_or_none(game: SteamGameRunner):
    try:
        return game.game_dir()
    except Exception:  # game not found: the data guard still covers LocalLow and Steam userdata
        return None


def build_app(settings: Settings | None = None) -> App:
    settings = settings or Settings.from_env()
    profiles_repo = GaleProfileRepository(settings)
    registry = ThunderstoreRegistry(settings)
    manager = GaleCli(settings)
    game = SteamGameRunner(settings)

    catalog = CatalogService(registry)
    scanner = ScanService(catalog, registry, IlSpyDecompiler(settings), DefenderScanner())
    return App(
        settings=settings,
        catalog=catalog,
        profiles=ProfileService(profiles_repo, manager, game),
        scanner=scanner,
        installer=InstallService(catalog, manager, scanner, profiles_repo),
        profile_import=ProfileImportService(catalog, registry, manager, scanner, profiles_repo,
                                            settings.tools_home / "profiles", settings.game_slug),
        verifier=VerifyService(profiles_repo, registry),
        diagnostics=DiagnosticsService(profiles_repo),
        loadtests=LoadTestService(profiles_repo, game, JsonFileCache(settings), SystemClock()),
        devkit=DevKitService(profiles_repo, game, TcpDevKitChannel(), SystemClock(), settings,
                             FilePlayerDataGuard(settings, _game_dir_or_none(game))),
    )
