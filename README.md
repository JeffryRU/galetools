# galetools

CLI y servidor **MCP** para [Gale](https://github.com/Kesomannen/gale), pensados para **Risk of Rain 2** y
también para **Muck**: instala, escanea, verifica y **prueba** mods y crea perfiles enteros desde la terminal
o desde un asistente como Claude.

- Habla con Gale a través de **su propio CLI, sus enlaces `ror2mm://` y archivos de perfil `.r2z`**; nunca edita su base de datos.
- Las pruebas de carga usan **perfiles temporales**; tus perfiles y configuraciones no se tocan.
- Solo Windows (Gale + Steam + Windows Defender).

## Instalación

Requiere Python 3.10+ y, para `scan`, el SDK de .NET (`dotnet`).

```powershell
uv venv "$env:LOCALAPPDATA\galetools\venv"
uv pip install --python "$env:LOCALAPPDATA\galetools\venv\Scripts\python.exe" "galetools[mcp] @ git+https://github.com/JeffryRU/galetools"
```

> Usa una ruta corta para el entorno virtual: Windows limita las rutas a 260 caracteres.

Variables de entorno opcionales:

| Variable | Para qué |
|---|---|
| `GALETOOLS_GAME` | Juego por defecto: `riskofrain2` (si no se indica) o `muck` |
| `GALETOOLS_PROFILE` | Perfil por defecto del juego por defecto (si no, `Default`) |
| `GALE_EXE` | Ruta a `gale.exe` si no está en `Program Files\Gale` |
| `GALETOOLS_GAME_DIR` | Carpeta del juego si no está en una biblioteca de Steam (`ROR2_DIR` sigue valiendo para RoR2) |
| `GALETOOLS_PROFILE_DIR` | Dónde se guardan los `.r2z` de `import-profile` (por defecto `Documentos\galetools\profiles`, fuera de AppData para que Gale los vea aunque galetools corra dentro de una app empaquetada) |
| `GALETOOLS_HOME` | Carpeta de caché, descargas y perfiles de prueba (por defecto `%LOCALAPPDATA%\galetools`) |

## CLI: `galectl`

```text
galectl status                       estado de Gale, del juego y perfiles
galectl mods                         mods del perfil (cambia el perfil con -p "Nombre")
galectl search command pause         busca en Thunderstore (más descargados primero)
galectl info LookingGlass            carpetas, versión y dependencias de un mod
galectl scan Autor-Mod[-1.2.3]       escaneo de seguridad: decompila (ILSpy), busca APIs de riesgo,
                                     detecta código nativo y pasa Windows Defender
galectl install Autor-Mod            escanea y, si el antivirus no detecta nada, instala con Gale
galectl install-local mod.zip        importa un zip local en Gale (sin diálogo)
galectl import-profile "Nombre" A-Mod B-Mod-1.2.3 [-f lista.txt]
                                     crea un perfil NUEVO con esos mods y todas sus dependencias: escanea
                                     cada paquete y, si el antivirus no marca ninguno, Gale lo crea
                                     en ese juego y descarga los mods
galectl verify [--fix]               compara cada mod con su paquete oficial; --fix restaura lo que falte
galectl log                          resumen del último LogOutput.log: errores agrupados y mods que no cargaron
galectl launch [--vanilla]           lanza el juego con el perfil
galectl test Mod1 Mod2 ...           lanza el juego SOLO con esos mods (+dependencias), espera a que cargue,
                                     lo cierra y reporta los errores que no salen en el juego base
galectl test-each                    prueba cada mod por separado
galectl bisect "texto del error"     búsqueda binaria del mod que provoca un error
```

Las pruebas **no empiezan si el juego ya está abierto** y solo cierran el proceso que ellas abrieron.

### Otros juegos

`-g muck` (o `GALETOOLS_GAME=muck`) cambia de juego: Thunderstore, perfiles de Gale, carpeta y proceso del
juego pasan a ser los de Muck. Todo funciona igual salvo el DevKit, que solo existe para Risk of Rain 2.

```powershell
galectl -g muck import-profile "Muck Solo" MichMcb-MuckSaveGame Bigbaby-RetainItemsOnDeath
galectl -g muck -p "Muck Solo" mods
```

### Sesiones controladas (DevKit)

Con el plugin **Vanilla+ DevKit** (en `%LOCALAPPDATA%\galetools\devkit\VanillaPlusDevKit.dll`, o la ruta de
`GALETOOLS_DEVKIT`) se puede manejar el juego desde fuera para probar mods en partida:

```text
galectl devkit start [Mod ...] [--size 640x360]   copia del perfil + DevKit, ventana pequeña, sin sonido y detrás
galectl devkit cmd help                           lista de comandos (start_run, stage, give, tp, screenshot,
                                                  tab, walk, interact, ui_watch, console...)
galectl devkit cmd stage '{"scene":"bazaar"}'     cada comando recibe sus argumentos en JSON
galectl devkit log                                errores con traza y contexto, FPS por escena, tirones,
                                                  sonidos fallidos, muertes, zonas fuera del mapa
galectl devkit stop                               cierra el juego y restaura los datos del jugador
```

Aislamiento: el DevKit solo funciona dentro de `test-profiles\`; bloquea logros (incluida la llamada a Steam),
el guardado del perfil y de los ajustes y el historial de partidas, y cierra el juego si no puede hacerlo o si
ProperSave guardaría fuera de la copia. Además, galetools copia antes de cada sesión los datos del jugador
(LocalLow, `Steam\userdata\<id>\632360`, `RunReports`, `Config` y la clave del registro con la ventana) y al
cerrar devuelve lo que cambió y borra lo nuevo, también lo que escriban mods por su cuenta.

## Servidor MCP

```powershell
claude mcp add --scope user gale-ror2 -e GALETOOLS_PROFILE="Default" -- "$env:LOCALAPPDATA\galetools\venv\Scripts\galetools-mcp.exe"
```

Herramientas: `gale_status`, `list_mods`, `search_mods`, `mod_info`, `scan_package`, `install_mod`,
`install_local_mod`, `import_profile`, `verify_profile`, `read_game_log`, `launch_game`, `test_mod_load`,
`test_each_mod`, `bisect_error`, `devkit_start`, `devkit_command`, `devkit_log`, `devkit_stop`.
Todas aceptan `game` (`riskofrain2`, `muck`; vacío = el juego por defecto) salvo las `devkit_*`.

## Arquitectura

Puertos y adaptadores (hexagonal), en versión ligera:

```text
galetools/
├── domain/          Reglas puras, sin E/S: modelos, parser del log, reglas de seguridad,
│                    estructura de carpetas de Gale, resolución de dependencias
├── ports.py         Interfaces (Protocol) que la aplicación necesita del exterior
├── application/     Casos de uso: catálogo, escaneo, instalación, verificación,
│                    diagnóstico, pruebas de carga y sesiones DevKit. Solo dependen de domain + ports
├── adapters/        Implementaciones reales: Gale (CLI y enlaces), Thunderstore (HTTP),
│                    perfiles en disco, Steam/juego, ILSpy, Windows Defender, caché JSON,
│                    canal TCP del DevKit, copia/restauración de los datos del jugador
├── entrypoints/     CLI (argparse) y servidor MCP: traducen entrada/salida, sin lógica
├── container.py     Raíz de composición: el único sitio que conecta puertos con adaptadores
└── config.py        Configuración desde variables de entorno
```

Las dependencias apuntan hacia dentro: `entrypoints → application → domain`, y `adapters` implementan
`ports`. Por eso los casos de uso se prueban con adaptadores falsos (`tests/fakes.py`), incluida una prueba
de carga completa con un reloj simulado, sin lanzar el juego.

```powershell
uv pip install --python <venv>\Scripts\python.exe -e ".[mcp,dev]"
<venv>\Scripts\python.exe -m pytest
```

## Licencia

MIT. No incluye código de Gale (GPL-3.0); solo usa su CLI y sus enlaces públicos.
