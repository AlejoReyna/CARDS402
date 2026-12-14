"""Registro de comercios en DynamoDB, alta asistida y aprobación de operadores sin DevTools."""
from __future__ import annotations

import re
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
    estado: str = "activo",
    operadores: Iterable[str] | None = None,
    tope_tarjeta: int | None = None,
    tope_lote: int | None = None,
    tope_acumulado: int | None = None,
    cobro_habilitado: bool = False,
    emision_habilitada: bool = False,
    preservar_operadores: bool = True,
) -> dict:
    """Da de alta o actualiza el registro de un comercio en DynamoDB (seguro por defecto)."""
    dom = normalizar_tienda(tienda)
    cid = normalizar_client_id(client_id)
    est = normalizar_estado(estado)
    actual = repo.comercio(dom, consistente=True)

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
        "cobro_habilitado": bool(cobro_habilitado),
        "emision_habilitada": bool(emision_habilitada),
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
    """Aprueba un operador para el comercio usando sub explícito, código de solicitud o solicitud única."""
    dom = normalizar_tienda(tienda)
    actual = repo.comercio(dom, consistente=True)
    if not actual:
        raise d.ErrorValidacion(f"El comercio {dom} no está registrado. Ejecuta primero el alta del comercio.")

    via = ""
    op_sub = ""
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
        solicitudes = repo.solicitudes_operador(dom)
        if not solicitudes:
            raise d.ErrorValidacion(
                f"No hay solicitudes pendientes para {dom}. Pide al operador abrir la app una vez o indica --sub."
            )
        if len(solicitudes) > 1:
            opciones = ", ".join(
                f"{s.get('codigo_solicitud')} (sub={s.get('sub')})" for s in solicitudes
            )
            raise d.ErrorValidacion(
                f"Hay {len(solicitudes)} solicitudes pendientes para {dom}: {opciones}. "
                "Indica --codigo o --sub para aprobar una específica."
            )
        op_sub = normalizar_operador_sub(solicitudes[0]["sub"])
        via = "solicitud_unica"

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
