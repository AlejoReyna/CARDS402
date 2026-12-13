"""HTTP mínimo con urllib (la Lambda no necesita dependencias). Se puede reemplazar en pruebas."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass


class ErrorRedIncierto(Exception):
    """Timeout o error de transporte donde no se sabe si el proveedor procesó la solicitud."""


@dataclass
class Respuesta:
    status: int
    cuerpo: bytes

    def json(self):
        return json.loads(self.cuerpo or b"null")


class ClienteHttp:
    def __init__(self, timeout: float = 9.0):
        self.timeout = timeout

    def get_json(self, url: str, encabezados: dict | None = None) -> Respuesta:
        req = urllib.request.Request(url, method="GET")
        req.add_header("Accept", "application/json")
        for k, v in (encabezados or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310 (URL fija)
                return Respuesta(r.status, r.read())
        except urllib.error.HTTPError as e:
            return Respuesta(e.code, e.read() or b"")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ErrorRedIncierto(str(e)) from e

    def post_json(self, url: str, datos: dict, encabezados: dict | None = None) -> Respuesta:
        cuerpo = json.dumps(datos).encode()
        req = urllib.request.Request(url, data=cuerpo, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", "application/json")
        for k, v in (encabezados or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:  # noqa: S310 (URL fija)
                return Respuesta(r.status, r.read())
        except urllib.error.HTTPError as e:
            return Respuesta(e.code, e.read() or b"")
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ErrorRedIncierto(str(e)) from e
