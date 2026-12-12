"""Use case: create a whole Gale profile from a list of Thunderstore mods, with one confirmation in Gale.

galetools writes an r2modman-style .r2z (the mods plus all their dependencies, exact versions) and hands it to
Gale, which opens its own import dialog. Every package is security-scanned first; nothing is sent if the
antivirus flags any of them. Gale's database is never touched.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..domain import r2profile, scanrules
from ..domain.errors import GaleToolsError
from ..domain.models import PackageRef, ScanReport
from ..ports import ModManager, PackageRegistry, ProfileRepository
from .catalog import CatalogService
from .scanning import ScanService


@dataclass
class ProfileImportOutcome:
    name: str
    game: str
    mods: list[PackageRef]                 # everything the profile will hold: requested mods + dependencies
    requested: list[PackageRef]
    scans: list[ScanReport] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)  # packages the antivirus flagged
    file: Path | None = None
    sent: bool = False


class ProfileImportService:
    def __init__(self, catalog: CatalogService, registry: PackageRegistry, manager: ModManager,
                 scanner: ScanService, profiles: ProfileRepository, out_dir: Path, game_slug: str):
        self.catalog = catalog
        self.registry = registry
        self.manager = manager
        self.scanner = scanner
        self.profiles = profiles
        self.out_dir = out_dir
        self.game_slug = game_slug

    def import_profile(self, name: str, packages: list[PackageRef], scan_first: bool = True,
                       run_malware_scan: bool = True) -> ProfileImportOutcome:
        name = name.strip()
        if not name:
            raise GaleToolsError("El perfil necesita un nombre.")
        if not packages:
            raise GaleToolsError("Indica al menos un mod.")
        existing = {p.lower() for p in self.profiles.list_profiles()}
        if name.lower() in existing:
            raise GaleToolsError(f"Ya existe un perfil '{name}'. Elige otro nombre (galetools no sobrescribe perfiles).")

        requested = [self.catalog.resolve(ref)[0] for ref in packages]
        mods = r2profile.resolve_closure(requested, self.registry.dependencies)
        outcome = ProfileImportOutcome(name, self.game_slug, mods, requested)

        if scan_first:
            for ref in mods:
                report = self.scanner.scan(ref, run_malware_scan=run_malware_scan)
                outcome.scans.append(report)
                if scanrules.malware_detected(report.malware_scan):
                    outcome.blocked.append(str(ref))
        if outcome.blocked:
            return outcome

        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.out_dir / f"{r2profile.safe_file_name(name)}.r2z"
        path.write_bytes(r2profile.build_r2z(name, self.game_slug, mods))
        self.manager.import_profile(path)
        outcome.file, outcome.sent = path, True
        return outcome
