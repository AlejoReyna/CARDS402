"""Lógica compartida de herramientas MCP de operación (mismo backend que el panel)."""
from __future__ import annotations

import os
import secrets
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from .. import diseno as dmod
from .. import dominio as d
from .. import qr as qrmod
from .. import servicio as s
from ..entrega import csv_del_lote, entregas_del_lote
from ..handlers import app as h_app
from ..handlers.comun import contexto as contexto_aws
from ..servicio import Contexto
from .alcance import MCP_OPERADOR_SUB, TIENDA_DEL_TOKEN


_demo_ctx: Contexto | None = None


def _almacen():
    from .almacen import obtener_almacen

    return obtener_almacen()


def _base_url_publica(ctx: Contexto) -> str:
    explicito = os.environ.get("TARJETITAS_BASE_URL", "").strip().rstrip("/")
    if explicito:
        return explicito
    cfg_url = str(getattr(ctx.cfg, "base_url_publica", "") or "").strip().rstrip("/")
    if cfg_url:
        return cfg_url
    return "http://127.0.0.1:8765"


def obtener_contexto_operacion(almacen=None) -> Contexto:
    """Contexto de cobro/emisión: AWS Lambda o demo local en memoria."""
    from .almacen import AlmacenPuente, obtener_almacen

    global _demo_ctx
    alm = almacen or obtener_almacen()
    if type(alm).__name__ == "AlmacenAws":
        return contexto_aws()
    if isinstance(alm, AlmacenPuente):
        raise ToolError(
            "El puente loopback de staging solo sincroniza diseño con el panel local. "
            "Para reparto, cobro CoDi y entregas usa MCP HTTP en AWS o make mcp-disenador en demo."
        )
    if _demo_ctx is None or _demo_ctx.repo is not alm.repo:
        from ..servidor_local import construir_contexto_demo_mcp

        _demo_ctx = construir_contexto_demo_mcp(alm.repo)
    return _demo_ctx


def _tienda_registro(ctx: Contexto, dominio: str) -> dict:
    fila = ctx.repo.tienda(dominio) or {"tienda": dominio, "moneda": ctx.cfg.moneda}
    fila.setdefault("tienda", dominio)
    fila.setdefault("moneda", "MXN")
    if not fila.get("scopes"):
        fila["scopes"] = ["write_gift_cards"]
    return fila


def _diseno_para_intento(ctx: Contexto, tienda: str, diseno: dict | None) -> dict | None:
    if diseno is not None:
        return diseno
    if hasattr(ctx.repo, "mcp_borrador"):
        borrador = ctx.repo.mcp_borrador(tienda)
        if borrador:
            return borrador
    alm = _almacen()
    b = alm.borrador_lote(tienda)
    return b if b else None


def _enriquecer_resumen(resumen: dict) -> dict:
    salida = dict(resumen)
    montos = list(resumen.get("montos") or [])
    reparto_txt = " + ".join(d.formato_mxn(m) for m in montos)
    salida["reparto_texto"] = reparto_txt
    salida["saldo_tarjetas_texto"] = d.formato_mxn(resumen.get("saldo_tarjetas", sum(montos)))
    salida["tarifa_texto"] = d.formato_mxn(resumen.get("tarifa", 0))
    salida["cobro_texto"] = d.formato_mxn(resumen.get("cobro", 0))
    salida["explicacion_contable"] = (
        f"La tienda respalda {salida['saldo_tarjetas_texto']} en saldo de tarjetas. "
        f"El cargo CoDi de {salida['cobro_texto']} es solo la tarifa de emisión "
        f"({len(montos)} × {d.formato_mxn(resumen.get('tarifa_por_tarjeta', 0))}); no se suman."
    )
    filas = []
    dests = resumen.get("destinatarios") or []
    for i, monto in enumerate(montos):
        dest = dests[i] if i < len(dests) else {}
        contacto = " · ".join(x for x in (dest.get("whatsapp"), dest.get("correo")) if x) or "Sin contacto"
        filas.append({
            "indice": i + 1,
            "nombre": dest.get("nombre") or f"Destinatario #{i + 1}",
            "contacto": contacto,
            "monto_centavos": monto,
            "monto_texto": d.formato_mxn(monto),
        })
    salida["asignacion"] = filas
    return salida


def _urls_activos_diseno(ctx: Contexto, tienda: str, diseno: dict) -> dict:
    base = _base_url_publica(ctx)
    urls: dict[str, str] = {}
    for rol in ("logo", "fondo"):
        bloque = (diseno.get(rol) or {})
        aid = str(bloque.get("activo_id") or "").strip().lower()
        if bloque.get("presente") and aid:
            urls[rol] = f"{base}/activos/{aid}"
    return urls


def _destinatarios_entrada(
    destinatarios: list[dict] | None,
    texto_destinatarios: str | None,
    reparto: str,
    montos: list[str] | None,
) -> tuple[list[dict], list[str]]:
    dest_list = list(destinatarios or [])
    montos_manual = list(montos or [])
    if texto_destinatarios:
        from .destinatarios_texto import parsear_destinatarios_texto

        parsed = parsear_destinatarios_texto(texto_destinatarios)
        if parsed["errores"]:
            raise ToolError("Corrige el texto de destinatarios:\n- " + "\n- ".join(parsed["errores"]))
        dest_list = [{k: v for k, v in f.items() if k != "monto_str"} for f in parsed["filas"]]
        if reparto == "manual" and not montos_manual and len(parsed["montos_detectados"]) == len(dest_list):
            montos_manual = parsed["montos_detectados"]
    return dest_list, montos_manual


def _vista_cobro(ctx: Contexto, metodo: str | None, qr: str | None) -> dict:
    vista: dict[str, Any] = {"metodo": metodo or "push"}
    if qr:
        vista["qr_string"] = qr
        try:
            vista["qr_svg"] = qrmod.svg(str(qr))
        except ValueError:
            vista["qr_svg"] = None
        vista["instrucciones"] = (
            "Muestra al comercio el QR (qr_svg) o el texto qr_string para escanear en la app bancaria CoDi. "
            "Es solo la tarifa del lote, no el saldo de las tarjetas."
        )
    return vista


def consultar_panel(tienda: str) -> dict:
    almacen = _almacen()
    dominio = almacen.verificar_tienda(tienda)
    ctx = obtener_contexto_operacion(almacen)
    reg = _tienda_registro(ctx, dominio)
    acum = ctx.repo.tope_acumulado(dominio)
    topes = s.topes_efectivos(ctx, dominio)
    comercio = ctx.repo.comercio(dominio) if hasattr(ctx.repo, "comercio") else None
    payload: dict[str, Any] = {
        "tienda": dominio,
        "entorno": ctx.cfg.entorno,
        "staging_solo_lectura": ctx.cfg.staging_solo_lectura,
        "operacion_real_habilitada": ctx.cfg.operacion_real_habilitada,
        "qr_habilitado": ctx.cfg.qr_habilitado,
        "tarifa_por_tarjeta_centavos": ctx.cfg.tarifa_centavos,
        "max_tarjetas": ctx.cfg.max_tarjetas,
        "topes": {
            "tarjeta": topes["tarjeta"],
            "lote": topes["lote"],
            "acumulado": topes["acumulado"],
            "usado": acum,
            "disponible": max(0, topes["acumulado"] - acum),
        },
        "cobro_habilitado": bool(
            ctx.cfg.operacion_real_habilitada
            and ctx.cfg.cobro_real_habilitado
            and (comercio.get("cobro_habilitado") if comercio is not None else True)
        ),
        "marca": dmod.diseno_desde_tienda(reg),
    }
    borrador = _diseno_para_intento(ctx, dominio, None)
    if borrador:
        payload["borrador_asistente_diseno"] = borrador
    if ctx.cfg.staging_solo_lectura:
        payload["aviso"] = (
            "Staging solo lectura: puedes cotizar y diseñar, pero autorizar_cobro_codi está bloqueado "
            "hasta producción o demo local."
        )
    return payload


def cotizar_regalo(
    tienda: str,
    *,
    n: int,
    total: str,
    reparto: str = "iguales",
    montos: list[str] | None = None,
    destinatarios: list[dict] | None = None,
    texto_destinatarios: str | None = None,
    diseno: dict | None = None,
    telefono_pago: str = "",
) -> dict:
    almacen = _almacen()
    dominio = almacen.verificar_tienda(tienda)
    ctx = obtener_contexto_operacion(almacen)
    reg = _tienda_registro(ctx, dominio)

    dest_list, montos_manual = _destinatarios_entrada(
        destinatarios, texto_destinatarios, reparto, montos,
    )

    diseno_eff = _diseno_para_intento(ctx, dominio, diseno)
    datos = {
        "modo": "regalar",
        "n": int(n),
        "total": str(total),
        "reparto": reparto,
        "montos": montos_manual,
        "destinatarios": dest_list,
        "telefono_pago": telefono_pago,
    }
    if diseno_eff is not None:
        datos["diseno"] = diseno_eff

    try:
        resumen = s.preparar(ctx, datos, tienda=reg, operador_sub=MCP_OPERADOR_SUB)
    except d.ErrorValidacion as exc:
        raise ToolError(str(exc)) from exc
    except d.ErrorPolitica as exc:
        raise ToolError(str(exc)) from exc

    enriquecido = _enriquecer_resumen(resumen)
    diseno_res = enriquecido.get("diseno") or {}
    urls = _urls_activos_diseno(ctx, dominio, diseno_res) if isinstance(diseno_res, dict) else {}
    return {
        "resumen": enriquecido,
        "cotizacion_token": resumen.get("cotizacion_token"),
        "cotizacion_expira": resumen.get("cotizacion_expira"),
        "diseno_aplicado": diseno_res,
        "urls_activos": urls,
        "idempotency_key_sugerida": secrets.token_urlsafe(18),
        "siguiente_paso": (
            "Si el comercio confirma, llama autorizar_cobro_codi con los mismos datos, "
            "cotizacion_token e idempotency_key."
        ),
        "vista_tarjeta": {
            "nota": (
                "Para imagen PNG usa vista_previa (local con Playwright). En AWS muestra diseno_aplicado "
                "y urls_activos; el comercio también ve el canvas al recargar la app tras guardar_borrador."
            ),
            "plantilla": diseno_res.get("plantilla") if isinstance(diseno_res, dict) else None,
            "dedicatoria": diseno_res.get("dedicatoria") if isinstance(diseno_res, dict) else None,
        },
    }


def autorizar_cobro_codi(
    tienda: str,
    *,
    n: int,
    total: str,
    cotizacion_token: str,
    idempotency_key: str,
    reparto: str = "iguales",
    montos: list[str] | None = None,
    destinatarios: list[dict] | None = None,
    texto_destinatarios: str | None = None,
    diseno: dict | None = None,
    telefono_pago: str = "",
) -> dict:
    if TIENDA_DEL_TOKEN.get() is None and os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        raise ToolError(
            "El cobro CoDi por MCP exige el token del comercio (Bearer o ?token=), no el token interno MCP_HTTP_TOKEN."
        )
    almacen = _almacen()
    dominio = almacen.verificar_tienda(tienda)
    ctx = obtener_contexto_operacion(almacen)
    reg = _tienda_registro(ctx, dominio)

    dest_list, montos_manual = _destinatarios_entrada(
        destinatarios, texto_destinatarios, reparto, montos,
    )

    diseno_eff = _diseno_para_intento(ctx, dominio, diseno)
    datos = {
        "modo": "regalar",
        "n": int(n),
        "total": str(total),
        "reparto": reparto,
        "montos": montos_manual,
        "destinatarios": dest_list,
        "telefono_pago": telefono_pago,
        "cotizacion_token": cotizacion_token,
        "idempotency_key": idempotency_key,
    }
    if diseno_eff is not None:
        datos["diseno"] = diseno_eff

    try:
        r = s.crear_lote(
            ctx,
            reg,
            datos,
            idempotency_key=idempotency_key,
            operador_sub=MCP_OPERADOR_SUB,
        )
    except d.ErrorValidacion as exc:
        raise ToolError(str(exc)) from exc
    except d.ErrorPolitica as exc:
        raise ToolError(str(exc)) from exc
    except d.ErrorConflicto as exc:
        raise ToolError(str(exc)) from exc

    lote_vista = h_app._vista_lote(r["lote"])  # noqa: SLF001
    cobro_raw = r.get("cobro") or {}
    qr = cobro_raw.get("qr") or lote_vista.get("qr")
    cobro_vista = _vista_cobro(ctx, cobro_raw.get("metodo") or lote_vista.get("metodo"), qr)
    if lote_vista.get("qr_svg"):
        cobro_vista["qr_svg"] = lote_vista["qr_svg"]
    return {
        "lote": lote_vista,
        "resumen": _enriquecer_resumen(r["resumen"]),
        "cobro": cobro_vista,
        "idempotente": bool(r.get("idempotente")),
        "siguiente_paso": (
            "Cuando el lote quede emitido, usa consultar_regalo y exportar_entregas_csv para enlaces y mensajes."
        ),
    }


def listar_regalos(tienda: str) -> dict:
    almacen = _almacen()
    dominio = almacen.verificar_tienda(tienda)
    ctx = obtener_contexto_operacion(almacen)
    try:
        s.verificar_acceso_administrativo(ctx, _tienda_registro(ctx, dominio), operador_sub=MCP_OPERADOR_SUB)
    except d.ErrorPolitica as exc:
        raise ToolError(str(exc)) from exc
    lotes = [h_app._vista_lote(l) for l in ctx.repo.lotes_de_tienda(dominio)]  # noqa: SLF001
    return {"lotes": lotes}


def consultar_regalo(tienda: str, regalo_id: str) -> dict:
    almacen = _almacen()
    dominio = almacen.verificar_tienda(tienda)
    ctx = obtener_contexto_operacion(almacen)
    reg = _tienda_registro(ctx, dominio)
    try:
        s.verificar_acceso_administrativo(ctx, reg, operador_sub=MCP_OPERADOR_SUB)
    except d.ErrorPolitica as exc:
        raise ToolError(str(exc)) from exc
    lote_id = str(regalo_id or "").strip().lower()
    lote, tarjetas = ctx.repo.lote(lote_id)
    if not lote or lote.get("tienda") != dominio:
        raise ToolError("No existe ese regalo (lote) en esta tienda.")
    base = _base_url_publica(ctx)
    entregas = entregas_del_lote(
        ctx.secretos.llave_codigos(),
        lote,
        tarjetas,
        reg,
        base,
        incluir_codigo_en_claro=False,
    )
    por_indice = {e["indice"]: e for e in entregas}
    vista_tarjetas = []
    for t in tarjetas:
        fila = {k: t.get(k) for k in (
            "indice", "monto", "estado", "ultimos", "nombre", "whatsapp", "correo",
            "error", "intentos", "recuperada", "enlace_revocado",
        )}
        fila["entrega"] = por_indice.get(t["indice"])
        vista_tarjetas.append(fila)
    lote_vista = h_app._vista_lote(lote)  # noqa: SLF001
    return {"lote": lote_vista, "tarjetas": vista_tarjetas}


def exportar_entregas_csv(tienda: str, regalo_id: str) -> dict:
    almacen = _almacen()
    dominio = almacen.verificar_tienda(tienda)
    ctx = obtener_contexto_operacion(almacen)
    reg = _tienda_registro(ctx, dominio)
    try:
        s.verificar_acceso_administrativo(ctx, reg, operador_sub=MCP_OPERADOR_SUB)
    except d.ErrorPolitica as exc:
        raise ToolError(str(exc)) from exc
    lote_id = str(regalo_id or "").strip().lower()
    lote, tarjetas = ctx.repo.lote(lote_id)
    if not lote or lote.get("tienda") != dominio:
        raise ToolError("No existe ese regalo (lote) en esta tienda.")
    if lote.get("estado") not in (d.EMITIDO, d.FALLO_PARCIAL):
        raise ToolError("El CSV está disponible cuando el regalo está emitido o en fallo parcial recuperable.")
    base = _base_url_publica(ctx)
    entregas = entregas_del_lote(
        ctx.secretos.llave_codigos(), lote, tarjetas, reg, base, incluir_codigo_en_claro=False,
    )
    texto = csv_del_lote(lote, tarjetas, entregas, incluir_codigos=ctx.cfg.exportar_codigos_csv, incluir_enlaces=False)
    return {
        "nombre_archivo": f"tarjetitas-{lote_id}.csv",
        "csv": texto,
        "aviso": "Los códigos completos no van en el CSV por defecto; usa los enlaces individuales en consultar_regalo.",
    }