"""Registro de comercios en DynamoDB, alta asistida y aprobación de operadores sin DevTools."""
from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Iterable

from . import dominio as d
from .shopify import DOMINIO_TIENDA

ESTADOS_COMERCIO = ("activo", "suspendido")
TOPES_DEFECTO = {"tarjeta": 50_000, "lote": 100_000, "acumulado": 200_000}

_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")
_SUB_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def normalizar_tienda(tienda: str) -> str:
    """Valida y normaliza el dominio canónico *.myshopify.com."""
    limpio = str(tienda or "").strip().lower()
    if not DOMINIO_TIENDA.match(limpio):
        raise d.ErrorValidacion(f"Dominio canónico de Shopify inválido: {tienda!r} (esperado *.myshopify.com).")
    return limpio


def normalizar_client_id(client_id: str) -> str:
    """Valida el client_id de la app de Shopify asignada al comercio."""
    limpio = str(client_id or "").strip()
    if not _CLIENT_ID_RE.match(limpio):
        raise d.ErrorValidacion("El client_id de la app Shopify es inválido o está vacío.")
    return limpio


def normalizar_estado(estado: str) -> str:
    limpio = str(estado or "").strip().lower()
    if limpio not in ESTADOS_COMERCIO:
        raise d.ErrorValidacion(f"Estado inválido: {estado!r}; valores permitidos: {ESTADOS_COMERCIO}.")
    return limpio


def normalizar_operador_sub(sub: str) -> str:
    limpio = str(sub or "").strip()
    if not _SUB_RE.match(limpio):
        raise d.ErrorValidacion(f"Identificador de operador (sub) inválido: {sub!r}.")
    return limpio


def normalizar_operadores(operadores: Iterable[str] | None) -> list[str]:
    salida: list[str] = []
    vistos: set[str] = set()
    for raw in operadores or ():
        s = normalizar_operador_sub(raw)
        if s not in vistos:
            vistos.add(s)
            salida.append(s)
    return salida


def _entero_tope(valor: int | str, nombre: str) -> int:
    try:
        n = int(valor)
    except (TypeError, ValueError):
        raise d.ErrorValidacion(f"El tope '{nombre}' debe ser un entero en centavos.") from None
    if n < 0:
        raise d.ErrorValidacion(f"El tope '{nombre}' no puede ser negativo.")
    return n


def normalizar_topes(
    tope_tarjeta: int | None = None,
    tope_lote: int | None = None,
    tope_acumulado: int | None = None,
    *,
    base: dict | None = None,
) -> dict[str, int]:
    """Construye los topes en centavos del comercio partiendo de base o TOPES_DEFECTO."""
    ref = dict(TOPES_DEFECTO)
    if isinstance(base, dict):
        for k in ("tarjeta", "lote", "acumulado"):
            if base.get(k) is not None:
                ref[k] = _entero_tope(base[k], k)
    if tope_tarjeta is not None:
        ref["tarjeta"] = _entero_tope(tope_tarjeta, "tarjeta")
    if tope_lote is not None:
        ref["lote"] = _entero_tope(tope_lote, "lote")
    if tope_acumulado is not None:
        ref["acumulado"] = _entero_tope(tope_acumulado, "acumulado")
    return ref


def dar_de_alta_comercio(
    repo,
    *,
    tienda: str,
    client_id: str,
    nombre: str | None = None,
    estado: str | None = None,
    operadores: Iterable[str] | None = None,
    tope_tarjeta: int | None = None,
    tope_lote: int | None = None,
    tope_acumulado: int | None = None,
    cobro_habilitado: bool | None = None,
    emision_habilitada: bool | None = None,
    preservar_operadores: bool = True,
) -> dict:
    """Da de alta o actualiza un comercio. Lo que no se indique conserva su valor; si es nuevo, activo y apagado."""
    dom = normalizar_tienda(tienda)
    cid = normalizar_client_id(client_id)
    actual = repo.comercio(dom, consistente=True)
    est = normalizar_estado(estado if estado is not None else (actual or {}).get("estado", "activo"))

    ops_nuevos = normalizar_operadores(operadores)
    if actual and preservar_operadores:
        ops = normalizar_operadores([*(actual.get("operadores") or []), *ops_nuevos])
    else:
        ops = ops_nuevos

    topes = normalizar_topes(
        tope_tarjeta,
        tope_lote,
        tope_acumulado,
        base=(actual or {}).get("topes"),
    )
    nombre_limpio = str(nombre or (actual or {}).get("nombre") or dom).strip()[:80]
    registro = {
        "tienda": dom,
        "client_id": cid,
        "nombre": nombre_limpio or dom,
        "estado": est,
        "operadores": ops,
        "topes": topes,
        "cobro_habilitado": bool(
            (actual or {}).get("cobro_habilitado", False) if cobro_habilitado is None else cobro_habilitado
        ),
        "emision_habilitada": bool(
            (actual or {}).get("emision_habilitada", False) if emision_habilitada is None else emision_habilitada
        ),
        "mcp_token_hash": (actual or {}).get("mcp_token_hash", ""),
        "creado": (actual or {}).get("creado"),
    }
    guardado = repo.guardar_comercio(registro)
    for op in ops:
        if hasattr(repo, "eliminar_solicitud_operador"):
            repo.eliminar_solicitud_operador(dom, op)
    return guardado


def configurar_comercio(
    repo,
    *,
    tienda: str,
    client_id: str | None = None,
    nombre: str | None = None,
    estado: str | None = None,
    tope_tarjeta: int | None = None,
    tope_lote: int | None = None,
    tope_acumulado: int | None = None,
    cobro_habilitado: bool | None = None,
    emision_habilitada: bool | None = None,
) -> dict:
    """Actualiza configuración, topes o interruptores de un comercio ya registrado."""
    dom = normalizar_tienda(tienda)
    actual = repo.comercio(dom, consistente=True)
    if not actual:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado. Da de alta primero.")

    cid = normalizar_client_id(client_id) if client_id is not None else actual.get("client_id", "")
    est = normalizar_estado(estado) if estado is not None else actual.get("estado", "activo")
    topes = normalizar_topes(tope_tarjeta, tope_lote, tope_acumulado, base=actual.get("topes"))
    nom = str(nombre).strip()[:80] if nombre is not None else actual.get("nombre", dom)
    registro = {
        **actual,
        "tienda": dom,
        "client_id": cid,
        "nombre": nom or dom,
        "estado": est,
        "topes": topes,
        "cobro_habilitado": actual.get("cobro_habilitado", False) if cobro_habilitado is None else bool(cobro_habilitado),
        "emision_habilitada": (
            actual.get("emision_habilitada", False) if emision_habilitada is None else bool(emision_habilitada)
        ),
    }
    return repo.guardar_comercio(registro)


def aprobar_operador_comercio(
    repo,
    *,
    tienda: str,
    sub: str | None = None,
    codigo: str | None = None,
) -> dict:
    """Aprueba un operador para el comercio con su sub o con el código de su solicitud."""
    dom = normalizar_tienda(tienda)
    actual = repo.comercio(dom, consistente=True)
    if not actual:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado. Ejecuta primero el alta del comercio.")

    if sub is not None and str(sub).strip():
        op_sub = normalizar_operador_sub(sub)
        via = "sub"
    elif codigo is not None and str(codigo).strip():
        cod_norm = str(codigo).strip().upper()
        solicitudes = repo.solicitudes_operador(dom)
        match = next((s for s in solicitudes if str(s.get("codigo_solicitud") or "").upper() == cod_norm), None)
        if not match:
            raise d.ErrorValidacion(f"No hay ninguna solicitud pendiente con código {cod_norm} para {dom}.")
        op_sub = normalizar_operador_sub(match["sub"])
        via = "codigo"
    else:
        raise d.ErrorValidacion(
            "Indica --codigo (el que la persona ve en su pantalla y te dicta) o --sub. "
            "No se aprueba una solicitud sin identificarla."
        )

    actualizado = repo.agregar_operador_comercio(dom, op_sub)
    return {"comercio": actualizado, "operador_sub": op_sub, "via": via}


def revocar_operador_comercio(repo, *, tienda: str, sub: str) -> dict:
    """Revoca el acceso de un operador específico únicamente para este comercio."""
    dom = normalizar_tienda(tienda)
    op_sub = normalizar_operador_sub(sub)
    actual = repo.comercio(dom, consistente=True)
    if not actual:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado.")
    actualizado = repo.quitar_operador_comercio(dom, op_sub)
    return {"comercio": actualizado, "operador_sub": op_sub}


_PREFIJO_MCP = "ttm_"
_SUFIJO_TIENDA = ".myshopify.com"


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def emitir_token_mcp(repo, *, tienda: str) -> str:
    """Genera el token del MCP Diseñador para una sola tienda. Solo se guarda su hash; reemplaza el anterior."""
    dom = normalizar_tienda(tienda)
    actual = repo.comercio(dom, consistente=True)
    if not actual:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado. Da de alta primero.")
    token = f"{_PREFIJO_MCP}{dom.removesuffix(_SUFIJO_TIENDA)}_{secrets.token_hex(24)}"
    repo.guardar_comercio({**actual, "mcp_token_hash": _hash_token(token)})
    return token


def revocar_token_mcp(repo, *, tienda: str) -> None:
    dom = normalizar_tienda(tienda)
    actual = repo.comercio(dom, consistente=True)
    if not actual:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado.")
    repo.guardar_comercio({**actual, "mcp_token_hash": ""})


def tienda_de_token_mcp(repo, token: str) -> str | None:
    """Tienda a la que da acceso el token, o None si no es válido o el comercio no está activo."""
    if not token.startswith(_PREFIJO_MCP) or not token.isascii():
        return None
    handle, _, aleatorio = token.removeprefix(_PREFIJO_MCP).rpartition("_")
    dom = f"{handle}{_SUFIJO_TIENDA}"
    if not handle or not aleatorio or not DOMINIO_TIENDA.match(dom):
        return None
    comercio = repo.comercio(dom, consistente=True)
    if not comercio or comercio.get("estado") != "activo":
        return None
    esperado = str(comercio.get("mcp_token_hash") or "")
    return dom if esperado and secrets.compare_digest(_hash_token(token), esperado) else None


def resumen_comercio(repo, tienda: str) -> dict:
    dom = normalizar_tienda(tienda)
    comercio = repo.comercio(dom, consistente=True)
    if not comercio:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado.")
    return {
        "comercio": comercio,
        "tope_acumulado_usado": repo.tope_acumulado(dom),
        "solicitudes_pendientes": repo.solicitudes_operador(dom),
        "instalacion": repo.tienda(dom),
    }
