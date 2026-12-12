"""PlayerDataGuard adapter: snapshot and restore of everything a test session could write outside its profile.

Mods do not all respect the game's save settings (some build paths to %USERPROFILE%\\AppData\\LocalLow by hand), so a
test session is isolated by snapshotting the player's data before it starts and putting it back afterwards
(paths come from the game's GameInfo):
  - LocalLow\\<company>\\<game>     (Risk of Rain 2: ProperSave saves, mod data; *.log files are ignored)
  - Steam\\userdata\\<id>\\<app id>   (user profiles, cloud config)
  - folders inside the game folder (Risk of Rain 2: RunReports and Config; Muck: Saves of MuckSaveGame)
  - HKCU\\Software\\<company>\\<game>  (Unity PlayerPrefs: window size / mode; Muck keeps every setting there)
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
        game = self.settings.game
        dirs = [home / "AppData" / "LocalLow" / game.unity_company / game.name] if game.unity_company else []
        try:
            for user in (windows.steam_dir() / "userdata").iterdir():
                if (user / str(self.settings.steam_app_id)).is_dir():
                    dirs.append(user / str(self.settings.steam_app_id))
        except OSError:
            pass
        if self._game_dir:
            dirs += [self._game_dir / rel for rel in game.game_data_dirs]
        return dirs

    @staticmethod
    def _ignored(path: Path) -> bool:
        return path.suffix.lower() == ".log"

    def _files(self, dirs: list[Path] | None = None) -> list[Path]:
        out = []
        for d in self.watched_dirs() if dirs is None else dirs:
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
        key = self.settings.game.registry_key
        if self.use_registry and key and self._key_exists(key):
            result = subprocess.run(["reg", "export", key, str(dest / "registry.reg"), "/y"],
                                    capture_output=True, check=False)
            if result.returncode != 0:
                raise GaleToolsError("No se pudo guardar la configuración de ventana del juego (registro).")
        return len(manifest)

    @staticmethod
    def _key_exists(key: str) -> bool:
        """A game never started yet has no key; there is then nothing to back up (and nothing to restore)."""
        return subprocess.run(["reg", "query", key], capture_output=True, check=False).returncode == 0

    def restore(self, src: Path) -> list[str]:
        try:
            data = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise GaleToolsError(f"Copia de seguridad incompleta en {src}; no se restaura nada.")
        saved: dict[str, dict] = data["files"]
        actions: list[str] = []
        # Only the folders this backup covered: files elsewhere were never snapshotted and must not be deleted.
        for f in self._files([Path(d) for d in data.get("dirs", [])]):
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
