"""Cliente HTTP del puente MCP (solo loopback)."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Any

from .puente import ConfigPuente


class ErrorPuente(RuntimeError):
    pass


class ClientePuente:
    def __init__(self, cfg: ConfigPuente) -> None:
        self._cfg = cfg

    @property
    def tienda(self) -> str:
        return self._cfg.tienda

    def _peticion(self, metodo: str, ruta: str, cuerpo: dict | None = None) -> dict[str, Any]:
        datos = None
        headers = {
            "Authorization": f"Bearer {self._cfg.token}",
            "Accept": "application/json",
        }
        if cuerpo is not None:
            headers["Content-Type"] = "application/json"
            datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
        url = f"{self._cfg.backend_url}{ruta}"
        req = urllib.request.Request(url, method=metodo, headers=headers, data=datos)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8") or "{}"
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            try:
                err = json.loads(exc.read().decode("utf-8") or "{}")
            except json.JSONDecodeError:
                err = {"error": exc.reason}
            msg = str(err.get("error") or f"HTTP {exc.code}")
            raise ErrorPuente(msg) from exc
        except urllib.error.URLError as exc:
            raise ErrorPuente(
                f"No se pudo conectar al backend de staging en {self._cfg.backend_url}. "
                "¿Está activo `make monetta-connect`?"
            ) from exc

    def salud(self) -> dict[str, Any]:
        return self._peticion("GET", "/api/mcp/salud")

    def marca_tienda(self) -> dict[str, Any]:
        res = self._peticion("GET", "/api/mcp/marca")
        tienda = res.get("tienda")
        if not isinstance(tienda, dict):
            raise ErrorPuente("Respuesta de marca inválida")
        return tienda

    def borrador(self) -> dict | None:
        res = self._peticion("GET", "/api/mcp/borrador")
        b = res.get("borrador")
        return b if isinstance(b, dict) else None

    def guardar_borrador(self, diseno: dict) -> dict:
        res = self._peticion("POST", "/api/mcp/borrador", {"diseno": diseno})
        b = res.get("borrador")
        if not isinstance(b, dict):
            raise ErrorPuente("No se guardó el borrador")
        return b

    def activo(self, activo_id: str) -> dict | None:
        try:
            res = self._peticion("GET", f"/api/mcp/activo/{activo_id.strip().lower()}")
        except ErrorPuente as exc:
            if "404" in str(exc) or "no encontrado" in str(exc).lower():
                return None
            raise
        b64 = res.get("datos_base64") or ""
        binario = base64.b64decode(b64) if b64 else b""
        return {
            "activo_id": res.get("activo_id"),
            "tienda": self._cfg.tienda,
            "tipo": res.get("tipo"),
            "content_type": res.get("content_type"),
            "ancho": res.get("ancho"),
            "alto": res.get("alto"),
            "binario": binario,
        }

    def guardar_activo(self, tipo: str, png: bytes, mime: str, ancho: int, alto: int) -> str:
        res = self._peticion(
            "POST",
            "/api/mcp/activo",
            {
                "tipo": tipo,
                "datos": base64.b64encode(png).decode("ascii"),
            },
        )
        activo_id = str(res.get("activo_id") or "")
        if not activo_id:
            raise ErrorPuente("No se recibió activo_id")
        return activo_id