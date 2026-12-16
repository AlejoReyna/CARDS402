"""Cliente HTTP del puente MCP (solo loopback)."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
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

    @property
    def tiendas(self) -> tuple[str, ...]:
        return self._cfg.tiendas_permitidas

    def _ruta_con_tienda(self, ruta: str, tienda: str | None) -> str:
        t = str(tienda or self._cfg.tienda).strip().lower()
        if not t:
            return ruta
        sep = "&" if "?" in ruta else "?"
        return f"{ruta}{sep}tienda={urllib.parse.quote(t, safe='')}"

    def salud(self, tienda: str | None = None) -> dict[str, Any]:
        return self._peticion("GET", self._ruta_con_tienda("/api/mcp/salud", tienda))

    def marca_tienda(self, tienda: str | None = None) -> dict[str, Any]:
        res = self._peticion("GET", self._ruta_con_tienda("/api/mcp/marca", tienda))
        reg = res.get("tienda")
        if not isinstance(reg, dict):
            raise ErrorPuente("Respuesta de marca inválida")
        return reg

    def borrador(self, tienda: str | None = None) -> dict | None:
        res = self._peticion("GET", self._ruta_con_tienda("/api/mcp/borrador", tienda))
        b = res.get("borrador")
        return b if isinstance(b, dict) else None

    def guardar_borrador(self, diseno: dict, tienda: str | None = None, meta: dict | None = None) -> dict:
        t = str(tienda or self._cfg.tienda).strip().lower()
        cuerpo = {"tienda": t, "diseno": diseno}
        if meta:
            if meta.get("titulo"):
                cuerpo["titulo"] = str(meta["titulo"])
            if meta.get("origen"):
                cuerpo["origen"] = str(meta["origen"])
        res = self._peticion("POST", self._ruta_con_tienda("/api/mcp/borrador", t), cuerpo)
        b = res.get("borrador")
        if not isinstance(b, dict):
            raise ErrorPuente("No se guardó el borrador")
        return b

    def activo(self, activo_id: str, tienda: str | None = None) -> dict | None:
        t = str(tienda or self._cfg.tienda).strip().lower()
        try:
            res = self._peticion("GET", self._ruta_con_tienda(f"/api/mcp/activo/{activo_id.strip().lower()}", t))
        except ErrorPuente as exc:
            if "404" in str(exc) or "no encontrado" in str(exc).lower():
                return None
            raise
        b64 = res.get("datos_base64") or ""
        binario = base64.b64decode(b64) if b64 else b""
        return {
            "activo_id": res.get("activo_id"),
            "tienda": t,
            "tipo": res.get("tipo"),
            "content_type": res.get("content_type"),
            "ancho": res.get("ancho"),
            "alto": res.get("alto"),
            "binario": binario,
        }

    def guardar_activo(self, tipo: str, png: bytes, mime: str, ancho: int, alto: int, tienda: str | None = None) -> str:
        t = str(tienda or self._cfg.tienda).strip().lower()
        res = self._peticion(
            "POST",
            self._ruta_con_tienda("/api/mcp/activo", t),
            {
                "tienda": t,
                "tipo": tipo,
                "datos": base64.b64encode(png).decode("ascii"),
            },
        )
        activo_id = str(res.get("activo_id") or "")
        if not activo_id:
            raise ErrorPuente("No se recibió activo_id")
        return activo_id