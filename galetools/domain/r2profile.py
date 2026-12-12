"""r2modman / Gale profile files (.r2z). Pure functions.

A .r2z is a zip with an `export.r2x` YAML manifest at its root (plus optional config files). Gale opens one
passed as its first command-line argument and imports it into the active game (Gale 1.24 does it without
asking), so a whole profile is created and installed in one step.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from typing import Callable, Iterable

from .errors import GaleToolsError
from .models import PackageRef

_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def version_key(version: str) -> tuple[int, int, int]:
    m = _VERSION.fullmatch(version or "")
    if not m:
        raise GaleToolsError(f"Versión no válida: '{version}'")
    return int(m[1]), int(m[2]), int(m[3])


def resolve_closure(wanted: Iterable[PackageRef],
                    dependencies_of: Callable[[PackageRef], list[PackageRef]]) -> list[PackageRef]:
    """The wanted packages plus everything they depend on, transitively, one version per package (the highest
    any of them asks for; Thunderstore dependencies are minimum versions). Wanted packages come first, in the
    given order, then dependencies in the order they were found."""
    chosen: dict[str, PackageRef] = {}
    order: list[str] = []

    def offer(ref: PackageRef) -> bool:
        if not ref.version:
            raise GaleToolsError(f"Falta la versión de {ref.full_name}.")
        key = ref.full_name.lower()
        current = chosen.get(key)
        if current is None:
            order.append(key)
        elif version_key(current.version) >= version_key(ref.version):
            return False
        chosen[key] = ref
        return True

    pending = [r for r in wanted if offer(r)]
    while pending:
        ref = pending.pop(0)
        if chosen[ref.full_name.lower()] != ref:  # superseded by a higher version meanwhile
            continue
        for dep in dependencies_of(ref):
            if offer(dep):
                pending.append(dep)
    return [chosen[k] for k in order]


def render_r2x(profile_name: str, game_slug: str, mods: Iterable[PackageRef]) -> str:
    """The export.r2x manifest. Strings are JSON-quoted, which is valid YAML."""
    if not profile_name.strip():
        raise GaleToolsError("El perfil necesita un nombre.")
    lines = [f"profileName: {json.dumps(profile_name.strip(), ensure_ascii=False)}",
             f"community: {json.dumps(game_slug)}",
             "mods:"]
    for ref in mods:
        major, minor, patch = version_key(ref.version or "")
        lines += [f"  - name: {json.dumps(ref.full_name)}",
                  "    version:",
                  f"      major: {major}",
                  f"      minor: {minor}",
                  f"      patch: {patch}",
                  "    enabled: true"]
    return "\n".join(lines) + "\n"


def build_r2z(profile_name: str, game_slug: str, mods: Iterable[PackageRef]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("export.r2x", render_r2x(profile_name, game_slug, mods))
    return buf.getvalue()


def safe_file_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.strip()).rstrip(". ")
    return cleaned or "perfil"
