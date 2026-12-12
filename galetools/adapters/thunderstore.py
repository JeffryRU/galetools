"""PackageRegistry adapter: Thunderstore HTTP API with an on-disk cache."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from ..config import Settings
from ..domain.errors import GaleToolsError
from ..domain.models import PackageInfo, PackageRef

BASE = "https://thunderstore.io"
CDN = "https://gcdn.thunderstore.io/live/repository/packages"  # same zips; up when the download view is not
RETRY_DELAYS = (2.0, 6.0)  # seconds before the 2nd and 3rd attempt on a temporary server error


class ThunderstoreRegistry:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._index: list[PackageInfo] | None = None
        self._raw: dict[str, dict] = {}

    def _get(self, url: str, timeout: int = 120) -> bytes:
        """GET with a couple of retries on temporary errors (429, 5xx, network); any failure becomes a
        GaleToolsError with a readable message."""
        req = urllib.request.Request(url, headers={"User-Agent": self.settings.user_agent})
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return resp.read()
            except urllib.error.HTTPError as e:
                temporary = e.code == 429 or e.code >= 500
                if not temporary or attempt == len(RETRY_DELAYS):
                    hint = " Thunderstore no responde; suele ser temporal, prueba en unos minutos." if temporary else ""
                    raise GaleToolsError(f"Thunderstore respondió {e.code} a {url}.{hint}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == len(RETRY_DELAYS):
                    raise GaleToolsError(f"No pude conectar con Thunderstore ({url}): {e}")
            time.sleep(RETRY_DELAYS[attempt])
        raise AssertionError("unreachable")

    def info(self, ref: PackageRef) -> PackageInfo:
        try:
            data = json.loads(self._get(f"{BASE}/api/experimental/package/{ref.owner}/{ref.name}/"))
        except GaleToolsError as e:
            raise GaleToolsError(f"No encuentro {ref.full_name} en Thunderstore ({e}).")
        except ValueError as e:
            raise GaleToolsError(f"Respuesta no válida de Thunderstore para {ref.full_name} ({e}).")
        latest = data["latest"]
        return PackageInfo(
            ref=PackageRef(data["namespace"], data["name"]),
            latest_version=latest["version_number"],
            description=latest.get("description", ""),
            categories=_categories(data),
            downloads=data.get("total_downloads", 0) or 0,
            date_updated=data.get("date_updated", ""),
            deprecated=bool(data.get("is_deprecated")),
        )

    def all_packages(self) -> list[PackageInfo]:
        if self._index is None:
            path = self.settings.tools_home / "cache" / f"{self.settings.game_slug}_packages.json"
            if not path.is_file() or time.time() - path.stat().st_mtime > self.settings.index_max_age:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(self._get(f"{BASE}/c/{self.settings.game_slug}/api/v1/package/", timeout=600))
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._raw = {p["full_name"].lower(): p for p in raw if p.get("versions") and p.get("full_name")}
            self._index = [_from_listing(p) for p in raw if p.get("versions")]
        return self._index

    def dependencies(self, ref: PackageRef) -> list[PackageRef]:
        self.all_packages()
        listing = self._raw.get(ref.full_name.lower())
        if listing is None:
            raise GaleToolsError(f"{ref.full_name} no está en Thunderstore para {self.settings.game.name}.")
        version = next((v for v in listing["versions"] if v.get("version_number") == ref.version), None)
        if version is None:
            raise GaleToolsError(f"{ref.full_name} no tiene la versión {ref.version}.")
        return [PackageRef.parse(d) for d in version.get("dependencies") or []]

    def download(self, ref: PackageRef) -> Path:
        if not ref.version:
            raise GaleToolsError(f"Hace falta una versión para descargar {ref.full_name}.")
        dest = self.settings.tools_home / "downloads" / str(ref) / "package.zip"
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                data = self._get(f"{BASE}/package/download/{ref.owner}/{ref.name}/{ref.version}/", timeout=600)
            except GaleToolsError as first:
                try:
                    data = self._get(f"{CDN}/{ref.full_name}-{ref.version}.zip", timeout=600)
                except GaleToolsError:
                    raise first
            tmp = dest.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(dest)
        if not zipfile.is_zipfile(dest):
            dest.unlink(missing_ok=True)
            raise GaleToolsError(f"La descarga de {ref} no es un zip válido.")
        return dest


def _categories(data: dict) -> list[str]:
    """Categories as the experimental API exposes them (shape varies), or an empty list."""
    try:
        found: list[str] = []
        for listing in data.get("community_listings") or []:
            for c in listing.get("categories") or []:
                found.append(c if isinstance(c, str) else str(c.get("name", "")))
        return [c for c in found if c]
    except (AttributeError, TypeError):
        return []


def _from_listing(p: dict) -> PackageInfo:
    latest = p["versions"][0]
    return PackageInfo(
        ref=PackageRef(p["owner"], p["name"]),
        latest_version=latest["version_number"],
        description=latest.get("description", ""),
        categories=list(p.get("categories") or []),
        downloads=sum(v.get("downloads", 0) for v in p["versions"]),
        date_updated=p.get("date_updated", ""),
        deprecated=bool(p.get("is_deprecated")),
    )
