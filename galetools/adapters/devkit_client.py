"""DevKitChannel adapter: talks to the Vanilla+ DevKit mod over its local TCP JSON-lines channel."""
from __future__ import annotations

import itertools
import json
import socket
from pathlib import Path

from ..domain.errors import GaleToolsError


class TcpDevKitChannel:
    """One request per connection keeps it simple and robust (the game may restart between commands)."""

    _ids = itertools.count(1)

    def request(self, info_file: Path, cmd: str, args: dict | None, timeout: float) -> dict:
        try:
            info = json.loads(info_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise GaleToolsError("El DevKit no está listo (no hay server.json). ¿Está abierta la sesión de prueba?")
        msg = {"token": info["token"], "id": next(self._ids), "cmd": cmd, "args": args or {}}
        try:
            with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=5) as sock:
                sock.settimeout(timeout)
                sock.sendall((json.dumps(msg) + "\n").encode("utf-8"))
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
        except (OSError, socket.timeout) as e:
            raise GaleToolsError(f"No hubo respuesta del DevKit a '{cmd}': {e}")
        if not buf:
            raise GaleToolsError(f"El DevKit cerró la conexión sin responder a '{cmd}'.")
        reply = json.loads(buf.decode("utf-8"))
        if not reply.get("ok"):
            raise GaleToolsError(f"DevKit '{cmd}': {reply.get('error', 'error desconocido')}")
        return reply.get("result", {})

    def is_ready(self, info_file: Path) -> bool:
        try:
            self.request(info_file, "status", None, 5)
            return True
        except (GaleToolsError, KeyError, ValueError):
            return False
