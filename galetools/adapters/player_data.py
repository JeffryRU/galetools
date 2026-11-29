"""PlayerDataGuard adapter: snapshot and restore of everything a test session could write outside its profile.

Mods do not all respect the game's save settings (some build paths to %USERPROFILE%\\AppData\\LocalLow by hand), so a
test session is isolated by snapshotting the player's data before it starts and putting it back afterwards:
  - LocalLow\\Hopoo Games, LLC\\Risk of Rain 2   (ProperSave saves, mod data; *.log files are ignored)
  - Steam\\userdata\\<id>\\632360                  (user profiles, cloud config)
  - <game>\\Risk of Rain 2_Data\\RunReports and \\Config (run history, config.cfg)
  - HKCU\\Software\\Hopoo Games, LLC\\Risk of Rain 2 (Unity window size / mode)
On restore, changed or deleted files are copied back and files that did not exist before are removed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from ..config import Settings
from ..domain.errors import GaleToolsError
from . import windows

REGISTRY_KEY = r"HKCU\Software\Hopoo Games, LLC\Risk of Rain 2"


def _hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class FilePlayerDataGuard:
    def __init__(self, settings: Settings, game_dir: Path | None = None, dirs: list[Path] | None = None,
                 use_registry: bool = True):
        self.settings = settings
        self._game_dir = game_dir
        self._dirs = dirs
        self.use_registry = use_registry and os.name == "nt"

    def watched_dirs(self) -> list[Path]:
        if self._dirs is not None:
            return self._dirs
        home = Path(os.environ.get("USERPROFILE", Path.home()))
        dirs = [home / "AppData" / "LocalLow" / "Hopoo Games, LLC" / "Risk of Rain 2"]
        try:
            for user in (windows.steam_dir() / "userdata").iterdir():
                if (user / str(self.settings.steam_app_id)).is_dir():
                    dirs.append(user / str(self.settings.steam_app_id))
        except OSError:
            pass
        if self._game_dir:
            data = self._game_dir / "Risk of Rain 2_Data"
            dirs += [data / "RunReports", data / "Config"]
        return dirs

    @staticmethod
    def _ignored(path: Path) -> bool:
        return path.suffix.lower() == ".log"

    def _files(self) -> list[Path]:
        out = []
        for d in self.watched_dirs():
            if d.is_dir():
                out += [f for f in d.rglob("*") if f.is_file() and not self._ignored(f)]
        return out

    # ------------------------------------------------------------------ backup / restore

    def backup(self, dest: Path) -> int:
        if dest.exists():
            shutil.rmtree(dest)
        (dest / "files").mkdir(parents=True)
        manifest: dict[str, dict] = {}
        for i, f in enumerate(self._files()):
            rel = f"{i}{f.suffix}"
            shutil.copy2(f, dest / "files" / rel)
            manifest[str(f)] = {"copy": rel, "sha256": _hash(f)}
        (dest / "manifest.json").write_text(json.dumps({"dirs": [str(d) for d in self.watched_dirs()],
                                                        "files": manifest}, indent=1), encoding="utf-8")
        if self.use_registry:
            result = subprocess.run(["reg", "export", REGISTRY_KEY, str(dest / "registry.reg"), "/y"],
                                    capture_output=True, check=False)
            if result.returncode != 0:
                raise GaleToolsError("No se pudo guardar la configuración de ventana del juego (registro).")
        return len(manifest)

    def restore(self, src: Path) -> list[str]:
        try:
            data = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise GaleToolsError(f"Copia de seguridad incompleta en {src}; no se restaura nada.")
        saved: dict[str, dict] = data["files"]
        actions: list[str] = []
        for f in self._files():
            if str(f) not in saved:
                f.unlink()
                actions.append(f"borrado (nuevo): {f}")
        for path, info in saved.items():
            target = Path(path)
            if target.is_file() and _hash(target) == info["sha256"]:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / "files" / info["copy"], target)
            actions.append(f"restaurado: {target}")
        reg = src / "registry.reg"
        if self.use_registry and reg.is_file():
            result = subprocess.run(["reg", "import", str(reg)], capture_output=True, check=False)
            if result.returncode != 0:
                raise GaleToolsError(f"No se pudo restaurar la configuración de ventana del juego desde {reg}.")
            actions.append("registro: configuración de ventana restaurada")
        return actions
