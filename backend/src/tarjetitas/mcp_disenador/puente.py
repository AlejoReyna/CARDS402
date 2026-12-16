"""Puente loopback MCP ↔ backend de staging (misma memoria que el panel)."""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .. import diseno as dmod
from ..activos import ActivoInvalido, validar_activo
from ..repo import nuevo_id

_DOMINIO_TIENDA = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")
_IPS_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})

_BORRADORES_LOTE: dict[str, dict] = {}


@dataclass(frozen=True)
class ConfigPuente:
    backend_url: str
    token: str
    tienda: str
    tiendas: tuple[str, ...] = ()

    @property
    def tiendas_permitidas(self) -> tuple[str, ...]:
        if self.tiendas:
            return self.tiendas
        return (self.tienda,) if self.tienda else ()


def token_puente_configurado() -> str:
    directo = os.environ.get("TARJETITAS_MCP_BRIDGE_TOKEN", "").strip()
    if directo:
        return directo
    ruta = os.environ.get("TARJETITAS_MCP_BRIDGE_TOKEN_FILE", "").strip()
    if ruta:
        p = Path(ruta)
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    return ""


def tienda_puente_configurada() -> str:
    return os.environ.get("TARJETITAS_MCP_BRIDGE_TIENDA", "").strip().lower()


def _es_loopback(ip: str | None) -> bool:
    if not ip:
        return False
    host = str(ip).strip().lower()
    if host in _IPS_LOOPBACK:
        return True
    if host.startswith("::ffff:"):
        return host.split(":", 2)[-1] in _IPS_LOOPBACK
    return False


def _extraer_bearer(headers: dict[str, str]) -> str:
    auth = ""
    for k, v in headers.items():
        if k.lower() == "authorization":
            auth = v
            break
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def autorizar_puente(headers: dict[str, str], cliente_ip: str | None) -> tuple[bool, str]:
    esperado = token_puente_configurado()
    if not esperado:
        return False, "Puente MCP no configurado en el servidor de staging."
    if not _es_loopback(cliente_ip):
        return False, "El puente MCP solo acepta conexiones desde loopback."
    recibido = _extraer_bearer(headers)
    if not recibido or not secrets.compare_digest(recibido, esperado):
        return False, "Token del puente MCP inválido."
    return True, ""


def cargar_config_puente() -> ConfigPuente | None:
    """Config del cliente MCP (archivo escrito por monetta-connect o variables)."""
    archivo = os.environ.get("TARJETITAS_MCP_BRIDGE_FILE", "").strip()
    datos: dict[str, Any] = {}
    if archivo:
        p = Path(archivo).expanduser()
        if p.is_file():
            try:
                datos = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return None
    if not datos:
        url = os.environ.get("TARJETITAS_MCP_BACKEND_URL", "").strip().rstrip("/")
        token = os.environ.get("TARJETITAS_MCP_BRIDGE_TOKEN", "").strip()
        raw_tiendas = [
            t.strip().lower()
            for t in (os.environ.get("TARJETITAS_MCP_TIENDAS_AUTORIZADAS", "") + "," + os.environ.get("TARJETITAS_MCP_BRIDGE_TIENDA", "")).split(",")
            if t.strip()
        ]
        tiendas_unicas = list(dict.fromkeys(raw_tiendas))
        if url and token and tiendas_unicas:
            datos = {"backend_url": url, "token": token, "tienda": tiendas_unicas[0], "tiendas": tiendas_unicas}
    if not datos:
        return None
    url = str(datos.get("backend_url") or "").strip().rstrip("/")
    token = str(datos.get("token") or "").strip()
    tiendas_raw = datos.get("tiendas") or ([datos.get("tienda")] if datos.get("tienda") else [])
    tiendas = tuple(
        t for t in dict.fromkeys(str(x or "").strip().lower() for x in tiendas_raw)
        if t and _DOMINIO_TIENDA.match(t)
    )
    tienda = str(datos.get("tienda") or (tiendas[0] if tiendas else "")).strip().lower()
    if not url or not token or not tienda or not _DOMINIO_TIENDA.match(tienda):
        return None
    if tienda not in tiendas:
        tiendas = (tienda, *tiendas)
    if not url.startswith("http://127.0.0.1:") and not url.startswith("http://localhost:"):
        return None
    return ConfigPuente(backend_url=url, token=token, tienda=tienda, tiendas=tiendas)


def generar_material_puente(*, backend_url: str, tienda: str) -> dict[str, str]:
    """Metadatos para `.monetta-staging/mcp-bridge.json` (sin secretos en git)."""
    if not _DOMINIO_TIENDA.match(tienda):
        raise ValueError("Tienda inválida para el puente MCP")
    return {
        "backend_url": backend_url.rstrip("/"),
        "token": secrets.token_urlsafe(32),
        "tienda": tienda,
    }


def _json_resp(status: int, cuerpo: dict | list) -> tuple[int, dict[str, str], bytes]:
    payload = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
    return status, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}, payload


def _tienda_fija(ctx) -> str:
    fija = tienda_puente_configurada()
    if fija:
        return fija
    if ctx.cfg.tiendas_autorizadas:
        return str(next(iter(ctx.cfg.tiendas_autorizadas))).lower()
    if hasattr(ctx.repo, "listar_comercios"):
        for c in ctx.repo.listar_comercios():
            if c.get("estado") == "activo" and _DOMINIO_TIENDA.match(str(c.get("tienda") or "").lower()):
                return str(c["tienda"]).lower()
    return ""


def _resolver_tienda_puente(ctx, qs: dict[str, str], datos: dict[str, Any]) -> tuple[str | None, str | None]:
    solicitada = str((qs or {}).get("tienda") or datos.get("tienda") or "").strip().lower()
    if not solicitada:
        fija = _tienda_fija(ctx)
        if not fija or not _DOMINIO_TIENDA.match(fija):
            return None, "Falta TARJETITAS_MCP_BRIDGE_TIENDA en el servidor de staging."
        return fija, None
    if not _DOMINIO_TIENDA.match(solicitada):
        return None, "Tienda inválida para el puente MCP."
    fija = tienda_puente_configurada()
    if fija and solicitada != fija:
        return None, f"Con el puente de staging activo solo está autorizada {fija}."
    comercio = ctx.repo.comercio(solicitada) if hasattr(ctx.repo, "comercio") else None
    if comercio is not None:
        if comercio.get("estado") != "activo":
            return None, f"El comercio {solicitada} no está activo."
        return solicitada, None
    if ctx.cfg.tiendas_autorizadas and solicitada in ctx.cfg.tiendas_autorizadas:
        return solicitada, None
    if not fija and not ctx.cfg.tiendas_autorizadas:
        return None, "La tienda no está autorizada en este puente MCP."
    return None, "La tienda no está autorizada en este puente MCP."


def despachar_puente_staging(
    ctx,
    metodo: str,
    ruta: str,
    cuerpo: bytes,
    headers: dict[str, str],
    cliente_ip: str | None,
    *,
    qs: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes] | None:
    if not ruta.startswith("/api/mcp"):
        return None
    ok, msg = autorizar_puente(headers, cliente_ip)
    if not ok:
        return _json_resp(403, {"error": msg})

    try:
        datos = json.loads(cuerpo.decode("utf-8") or "{}") if cuerpo else {}
    except json.JSONDecodeError:
        return _json_resp(400, {"error": "JSON inválido"})

    tienda, err_tienda = _resolver_tienda_puente(ctx, qs or {}, datos if isinstance(datos, dict) else {})
    if not tienda:
        status = 503 if (err_tienda or "").startswith("Falta ") else 403
        return _json_resp(status, {"error": err_tienda or "Tienda no autorizada"})

    if metodo == "GET" and ruta == "/api/mcp/salud":
        reg = ctx.repo.tienda(tienda)
        return _json_resp(200, {
            "ok": True,
            "puente": True,
            "tienda": tienda,
            "entorno": ctx.cfg.entorno,
            "staging_solo_lectura": ctx.cfg.staging_solo_lectura,
            "marca_version": int((reg or {}).get("marca_version") or 0),
            "instalada": bool(reg),
        })

    if metodo == "GET" and ruta == "/api/mcp/marca":
        registro = ctx.repo.tienda(tienda) or {"tienda": tienda}
        from ..handlers.app import _vista_tienda  # import local evita ciclos al arranque

        return _json_resp(200, {"tienda": _vista_tienda(registro)})

    if metodo == "GET" and ruta == "/api/mcp/borrador":
        borrador = _BORRADORES_LOTE.get(tienda)
        return _json_resp(200, {"borrador": borrador})

    if metodo == "POST" and ruta == "/api/mcp/borrador":
        diseno_crudo = datos.get("diseno")
        if not isinstance(diseno_crudo, dict):
            return _json_resp(400, {"error": "Falta objeto diseno"})
        registro = ctx.repo.tienda(tienda) or {"tienda": tienda}
        base = dmod.diseno_desde_tienda(registro)
        try:
            normalizado = dmod.normalizar_diseno(diseno_crudo, base=base)
            normalizado = dmod.referencias_activos_validas(normalizado, ctx.repo, tienda)
        except ValueError as exc:
            return _json_resp(400, {"error": str(exc)})
        _BORRADORES_LOTE[tienda] = normalizado
        if hasattr(ctx.repo, "guardar_mcp_borrador"):
            meta = {
                "titulo": str(datos.get("titulo") or normalizado.get("nombre_visible") or "Diseño MCP")[:80],
                "origen": str(datos.get("origen") or "Asistente MCP")[:60],
            }
            try:
                ctx.repo.guardar_mcp_borrador(tienda, normalizado, meta)
            except TypeError:
                ctx.repo.guardar_mcp_borrador(tienda, normalizado)
        return _json_resp(200, {"ok": True, "borrador": normalizado})

    if metodo == "GET" and ruta.startswith("/api/mcp/activo/"):
        activo_id = ruta.rsplit("/", 1)[-1].strip().lower()
        activo = ctx.repo.activo(activo_id)
        if not activo or str(activo.get("tienda") or "") != tienda:
            return _json_resp(404, {"error": "Activo no encontrado"})
        binario = activo.get("binario") or b""
        if isinstance(binario, str):
            binario = base64.b64decode(binario)
        return _json_resp(200, {
            "activo_id": activo_id,
            "tipo": activo.get("tipo"),
            "content_type": activo.get("content_type"),
            "ancho": activo.get("ancho"),
            "alto": activo.get("alto"),
            "datos_base64": base64.b64encode(bytes(binario)).decode("ascii"),
        })

    if metodo == "POST" and ruta == "/api/mcp/activo":
        crudo = datos.get("datos") or datos.get("data") or datos.get("base64") or ""
        tipo = str(datos.get("tipo") or "fondo").strip().lower()
        try:
            validado = validar_activo(crudo, tipo)
        except ActivoInvalido as exc:
            return _json_resp(400, {"error": str(exc)})
        reg = ctx.repo.tienda(tienda) or {}
        mv = int(reg.get("marca_version") or 0)
        activo_id = f"{nuevo_id()}{secrets.token_hex(4)}"
        ctx.repo.guardar_activo(
            activo_id,
            tienda,
            validado["tipo"],
            validado["contenido"],
            validado["content_type"],
            validado["ancho"],
            validado["alto"],
            marca_version=mv,
        )
        return _json_resp(201, {
            "activo_id": activo_id,
            "tipo": validado["tipo"],
            "content_type": validado["content_type"],
            "ancho": validado["ancho"],
            "alto": validado["alto"],
            "bytes": validado["bytes"],
        })

    return _json_resp(404, {"error": "Ruta MCP desconocida"})