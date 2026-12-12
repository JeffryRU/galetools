"""galectl - command line interface."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..application.loadtest import LoadTestSettings
from ..config import GAMES, Settings
from ..container import App, build_app
from ..domain.errors import GaleToolsError
from ..domain.models import PackageRef
from . import presenters as view


def _parser(default_profile: str, game: str = "") -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="galectl", description="Herramientas para Gale (Risk of Rain 2, Muck...).")
    p.add_argument("-g", "--game", default=game, choices=sorted(GAMES),
                   help=f"juego de Gale (por defecto: {game or 'riskofrain2'}; cámbialo con GALETOOLS_GAME)")
    p.add_argument("-p", "--profile", default=default_profile,
                   help=f"perfil de Gale (por defecto: {default_profile}; cámbialo con GALETOOLS_PROFILE)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="estado de Gale, del juego y perfiles")
    sub.add_parser("mods", help="mods del perfil")
    s = sub.add_parser("search", help="busca mods en Thunderstore")
    s.add_argument("query", nargs="+")
    s.add_argument("-n", "--limit", type=int, default=15)
    s = sub.add_parser("info", help="detalle de un mod instalado")
    s.add_argument("name")
    s = sub.add_parser("scan", help="escaneo de seguridad de un paquete (Autor-Nombre[-versión])")
    s.add_argument("package")
    s.add_argument("--no-defender", action="store_true")
    s = sub.add_parser("install", help="escanea e instala un mod de Thunderstore a través de Gale")
    s.add_argument("package")
    s.add_argument("--no-scan", action="store_true")
    s = sub.add_parser("install-local", help="importa un .zip local en Gale")
    s.add_argument("path")
    s = sub.add_parser("import-profile", help="crea un perfil nuevo con esos mods (+dependencias): escanea cada "
                                              "paquete y Gale lo crea y descarga los mods")
    s.add_argument("name", help="nombre del perfil nuevo")
    s.add_argument("packages", nargs="*", help="Autor-Nombre[-versión] (sin versión: la última)")
    s.add_argument("-f", "--file", help="archivo con un paquete por línea (# para comentarios)")
    s.add_argument("--no-scan", action="store_true")
    s.add_argument("--no-defender", action="store_true")
    s = sub.add_parser("verify", help="comprueba que no falten archivos en los mods")
    s.add_argument("--fix", action="store_true", help="restaura desde el paquete oficial lo que falte")
    s.add_argument("--only")
    sub.add_parser("log", help="resumen del último LogOutput.log del perfil")
    s = sub.add_parser("launch", help="lanza el juego con el perfil a través de Gale")
    s.add_argument("--vanilla", action="store_true")
    for name, help_text in (("test", "lanza el juego solo con esos mods (+dependencias) y revisa el log"),
                            ("test-each", "prueba cada mod por separado (tarda bastante)"),
                            ("bisect", "busca qué mod provoca un error del log")):
        s = sub.add_parser(name, help=help_text)
        if name == "test":
            s.add_argument("mods", nargs="*")
        if name == "bisect":
            s.add_argument("error_text")
        s.add_argument("--settle", type=int, default=45, help="segundos sin actividad en el log antes de cerrar")
    dk = sub.add_parser("devkit", help="sesiones de prueba controladas (Vanilla+ DevKit en RoR2, Muck DevKit en Muck; sin logros ni guardado)")
    dsub = dk.add_subparsers(dest="devkit_cmd", required=True)
    s = dsub.add_parser("start", help="abre una sesión de prueba (todos los mods activos o solo los indicados)")
    s.add_argument("mods", nargs="*")
    s.add_argument("--size", default="640x360", help="tamaño de la ventana (pequeña y detrás de las demás), p. ej. 640x360")
    s.add_argument("--keep", action="store_true", help="reutiliza el perfil de prueba anterior tal como quedó")
    s = dsub.add_parser("cmd", help="envía un comando al DevKit; argumentos en JSON (usa 'help' para la lista)")
    s.add_argument("name")
    s.add_argument("args", nargs="?", default="{}", help="argumentos en JSON")
    s.add_argument("--timeout", type=float, default=180)
    dsub.add_parser("stop", help="cierra la sesión de prueba")
    dsub.add_parser("log", help="resumen de la sesión: errores con traza, FPS por escena, tirones, muertes...")
    return p


def run(app: App, argv: list[str] | None = None) -> str:
    a = _parser(app.settings.default_profile, app.settings.game_slug).parse_args(argv)
    if a.game and a.game != app.settings.game_slug:
        return run(build_app(app.settings.for_game(a.game)), argv)
    profile = a.profile
    tests = LoadTestSettings(settle_seconds=getattr(a, "settle", 45))
    match a.cmd:
        case "status":
            return view.status(app.profiles.status())
        case "mods":
            return view.mods(profile, app.profiles.mods(profile))
        case "search":
            query = " ".join(a.query)
            return view.search(query, *app.catalog.search(query, a.limit))
        case "info":
            return view.mod_info(app.profiles.find(profile, a.name))
        case "scan":
            return view.scan(app.scanner.scan(PackageRef.parse(a.package), run_malware_scan=not a.no_defender))
        case "install":
            return view.install(app.installer.install(PackageRef.parse(a.package), profile, scan_first=not a.no_scan))
        case "install-local":
            path = app.installer.install_local(Path(a.path), profile)
            return f"Enviado a Gale: importar mod local {path.name} en '{profile}' ({app.settings.game.name})"
        case "import-profile":
            refs = [PackageRef.parse(x) for x in [*a.packages, *_read_package_file(a.file)]]
            return view.profile_import(app.profile_import.import_profile(
                a.name, refs, scan_first=not a.no_scan, run_malware_scan=not a.no_defender))
        case "verify":
            return view.verify(app.verifier.verify_profile(profile, fix=a.fix, only=a.only))
        case "log":
            return view.diagnosis(app.diagnostics.diagnose(profile))
        case "launch":
            app.installer.launch(profile, a.vanilla)
            return f"Lanzando {app.settings.game.name} " + ("sin mods" if a.vanilla else f"con el perfil '{profile}'")
        case "test":
            return view.load_test(app.loadtests.run_vs_baseline(profile, a.mods, tests))
        case "test-each":
            return view.load_tests(app.loadtests.test_each(profile, tests))
        case "bisect":
            return view.bisect(*app.loadtests.bisect(profile, a.error_text, tests))
        case "devkit":
            return _devkit(app, a, profile)
    raise GaleToolsError(f"Comando desconocido: {a.cmd}")


def _read_package_file(path: str | None) -> list[str]:
    if not path:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise GaleToolsError(f"No puedo leer {path}: {e}")
    return [line.split("#", 1)[0].strip() for line in lines if line.split("#", 1)[0].strip()]


def _devkit(app: App, a: argparse.Namespace, profile: str) -> str:
    match a.devkit_cmd:
        case "start":
            w, _, h = a.size.lower().partition("x")
            return view.devkit_started(app.devkit.start(profile, a.mods or None, int(w), int(h or 360), keep=a.keep))
        case "cmd":
            try:
                args = json.loads(a.args)
            except json.JSONDecodeError as e:
                raise GaleToolsError(f"Argumentos JSON no válidos: {e}")
            return json.dumps(app.devkit.command(a.name, args, a.timeout), ensure_ascii=False, indent=2)
        case "stop":
            return app.devkit.stop()
        case "log":
            return view.devkit_summary(*app.devkit.summary())
    raise GaleToolsError(f"Subcomando desconocido: {a.devkit_cmd}")


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    try:
        settings = Settings.from_env()
        # The game decides the default profile and paths, so it is read before building the app.
        pre = argparse.ArgumentParser(add_help=False)
        pre.add_argument("-g", "--game")
        known, _ = pre.parse_known_args(argv)
        print(run(build_app(settings.for_game(known.game)), argv))
        return 0
    except GaleToolsError as e:
        print("Error: " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
