"""Casos de uso: crear un lote y cobrarlo, procesar el pago de pey, emitir y reintentar."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from . import dominio as d
from .codigos import codigo_tarjeta
from .config import Config
from .emisores import Emisor, TarjetaAEmitir
from .pey import ClientePey, EventoPago
from .repo import Duplicado, EstadoInvalido, Repo, ahora_iso, nuevo_id
from .secretos import Secretos

CUENTA_TARJETITAS = "tarjetitas"


@dataclass
class Contexto:
    cfg: Config
    repo: Repo
    secretos: Secretos
    fabrica_pey: Callable[[dict], ClientePey]
    fabrica_emisor: Callable[[dict], Emisor]
    invocar_emisor: Callable[[str], None]
    # Red de Shopify al instalar; se reemplazan en pruebas.
    intercambio: Callable | None = None
    info_tienda: Callable | None = None


def _cuenta_del_lote(modo: str, tienda: str) -> str:
    return CUENTA_TARJETITAS if modo == "regalar" else f"tienda:{tienda}"


def credenciales_pey(ctx: Contexto, cuenta: str) -> dict:
    if cuenta == CUENTA_TARJETITAS:
        cred = ctx.secretos.pey_tarjetitas()
    else:
        cred = ctx.secretos.tienda(cuenta.split(":", 1)[1])
    if not cred or not cred.get("api_key"):
        raise d.ErrorValidacion("Esta cuenta de pey no está conectada")
    return cred


def _destinatarios(datos: list | None, n: int) -> list[dict]:
    lista = list(datos or [])
    if len(lista) > n:
        raise d.ErrorValidacion("Hay más destinatarios que tarjetas")
    salida = []
    for i in range(n):
        r = lista[i] if i < len(lista) else {}
        tel = re.sub(r"\D", "", str(r.get("whatsapp") or ""))
        if tel and len(tel) not in (10, 12):
            raise d.ErrorValidacion(f"El WhatsApp de la tarjeta {i + 1} debe tener 10 dígitos")
        correo = str(r.get("correo") or "").strip()
        if correo and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", correo):
            raise d.ErrorValidacion(f"El correo de la tarjeta {i + 1} no es válido")
        salida.append({"nombre": str(r.get("nombre") or "").strip()[:60], "whatsapp": tel, "correo": correo})
    return salida


def preparar(ctx: Contexto, datos: dict) -> dict:
    """Valida y calcula el reparto sin escribir nada (vista previa del panel)."""
    modo = datos.get("modo", "regalar")
    if modo not in d.MODOS:
        raise d.ErrorValidacion("El modo debe ser 'regalar' o 'vender'")
    try:
        n = int(datos.get("n", 0))
    except (TypeError, ValueError):
        raise d.ErrorValidacion("N debe ser un número entero") from None
    total = d.pesos_a_centavos(datos.get("total", "0"))
    reparto = datos.get("reparto", "iguales")
    manual = [d.pesos_a_centavos(m) for m in datos.get("montos", [])] if reparto == "manual" else None
    montos = d.calcular_montos(total, n, reparto, manual, max_tarjetas=ctx.cfg.max_tarjetas,
                               min_centavos=ctx.cfg.min_centavos)
    tarifa = d.tarifa_total(n, ctx.cfg.tarifa_centavos)
    resumen = d.resumen(modo, montos, tarifa)
    resumen["cobro"] = d.monto_a_cobrar(modo, total, tarifa, ctx.cfg.demo_cent_mode)
    resumen["cobro_texto"] = d.formato_mxn(resumen["cobro"])
    resumen["demo"] = ctx.cfg.demo_cent_mode
    resumen["montos"] = montos
    return resumen


def crear_lote(ctx: Contexto, tienda: dict, datos: dict) -> dict:
    resumen = preparar(ctx, datos)
    modo, montos = resumen["modo"], resumen["montos"]
    destinatarios = _destinatarios(datos.get("destinatarios"), len(montos))
    telefono = re.sub(r"\D", "", str(datos.get("telefono_pago") or ""))
    if telefono and len(telefono) != 10:
        raise d.ErrorValidacion("El celular para el cobro debe tener 10 dígitos")
    cuenta = _cuenta_del_lote(modo, tienda["tienda"])
    cred = credenciales_pey(ctx, cuenta)

    lote_id = nuevo_id()
    num_ref = ctx.repo.siguiente_num_ref()
    lote = {
        "lote_id": lote_id, "tienda": tienda["tienda"], "modo": modo, "estado": d.PENDIENTE_PAGO,
        "n": len(montos), "total": sum(montos), "montos": montos, "tarifa": resumen["tarifa"],
        "monto_cobro": resumen["cobro"], "cuenta": cuenta, "num_ref": num_ref, "creado": ahora_iso(),
        "demo": ctx.cfg.demo_cent_mode, "comprador": str(datos.get("comprador") or "")[:80],
    }
    tarjetas = [{"indice": i, "monto": m, "estado": d.T_PENDIENTE, **destinatarios[i]}
                for i, m in enumerate(montos)]
    ctx.repo.crear_lote(lote, tarjetas)

    pey = ctx.fabrica_pey(cred)
    cobro = pey.cobrar(
        monto_centavos=lote["monto_cobro"], concepto=f"Tarjetitas lote {num_ref}", num_ref=num_ref,
        metadata={"lote_id": lote_id, "tienda": tienda["tienda"]}, telefono=telefono or None,
    )
    ctx.repo.guardar_cobro_del_lote(lote_id, cobro.metodo, cobro.proveedor_id)
    lote.update(metodo=cobro.metodo, proveedor_id=cobro.proveedor_id)
    return {"lote": lote, "resumen": resumen, "cobro": {"metodo": cobro.metodo, "qr": cobro.qr}}


def procesar_pago(ctx: Contexto, evento: EventoPago, cuenta: str, webhook_id: str) -> str:
    """Devuelve 'emitir', 'duplicado', 'ignorado', 'monto_incorrecto' o 'estado_invalido'."""
    if evento.lote_id is None:
        return "ignorado"
    lote, _ = ctx.repo.lote(evento.lote_id)
    if not lote or lote.get("cuenta") != cuenta:
        return "ignorado"
    if lote.get("proveedor_id") and lote["proveedor_id"] != evento.proveedor_id:
        return "ignorado"
    if ctx.repo.cobro_procesado(evento.transaction_id):
        return "duplicado"
    if evento.monto_centavos != lote["monto_cobro"]:
        ctx.repo.marcar_monto_incorrecto(lote["lote_id"], evento.transaction_id, evento.monto_centavos)
        return "monto_incorrecto"
    try:
        ctx.repo.registrar_pago(evento.transaction_id, lote["lote_id"], evento.monto_centavos, webhook_id)
    except Duplicado:
        return "duplicado"
    except EstadoInvalido:
        return "estado_invalido"
    if lote["modo"] == "vender":
        ctx.repo.sumar_adeudo(lote["tienda"], lote["tarifa"])
    ctx.invocar_emisor(lote["lote_id"])
    return "emitir"


def emitir_lote(ctx: Contexto, lote_id: str) -> dict:
    lote, tarjetas = ctx.repo.lote(lote_id)
    if not lote:
        return {"estado": "no_existe"}
    if lote["estado"] == d.EMITIDO:
        return {"estado": d.EMITIDO, "emitidas": len(tarjetas), "fallos": 0}
    if not ctx.repo.cambiar_estado(lote_id, d.EMITIENDO, (d.PAGADO, d.FALLO_PARCIAL, d.EMITIENDO)):
        return {"estado": lote["estado"], "nota": "el lote no está pagado"}
    tienda = ctx.repo.tienda(lote["tienda"])
    emisor = ctx.fabrica_emisor(tienda)
    llave = ctx.secretos.llave_codigos()
    moneda = (tienda or {}).get("moneda", ctx.cfg.moneda)
    fallos = 0
    for t in tarjetas:
        if t["estado"] == d.T_EMITIDA:
            continue
        a_emitir = TarjetaAEmitir(lote_id, t["indice"], t["monto"], codigo_tarjeta(llave, lote_id, t["indice"]),
                                  moneda=moneda, correo=t.get("correo") or None)
        try:
            r = emisor.emitir(a_emitir)
        except Exception as exc:  # noqa: BLE001 — se guarda el error y se sigue con la siguiente
            fallos += 1
            ctx.repo.actualizar_tarjeta(lote_id, t["indice"], estado=d.T_FALLO, error=str(exc)[:300],
                                        intentos=int(t.get("intentos", 0)) + 1)
            continue
        ctx.repo.actualizar_tarjeta(lote_id, t["indice"], estado=d.T_EMITIDA, shopify_id=r.shopify_id,
                                    ultimos=r.ultimos, recuperada=r.recuperada, error="",
                                    codigo_lo_genera_shopify=r.codigo_lo_genera_shopify,
                                    intentos=int(t.get("intentos", 0)) + 1)
    final = d.EMITIDO if fallos == 0 else d.FALLO_PARCIAL
    ctx.repo.cambiar_estado(lote_id, final, (d.EMITIENDO,))
    return {"estado": final, "emitidas": len(tarjetas) - fallos, "fallos": fallos}


def reintentar(ctx: Contexto, tienda: str, lote_id: str) -> str:
    lote, _ = ctx.repo.lote(lote_id)
    if not lote or lote["tienda"] != tienda:
        raise d.ErrorValidacion("Ese lote no es de esta tienda")
    if lote["estado"] not in (d.FALLO_PARCIAL, d.PAGADO, d.EMITIENDO):
        raise d.ErrorValidacion("Solo se reintenta un lote pagado con tarjetas pendientes")
    ctx.invocar_emisor(lote_id)
    return "reintentando"


def cobrar_servicio(ctx: Contexto, tienda: dict, telefono: str | None) -> dict:
    adeudo = int(tienda.get("adeudo", 0))
    if adeudo <= 0:
        raise d.ErrorValidacion("No hay servicio pendiente de pago")
    telefono = re.sub(r"\D", "", telefono or "") or None
    servicio_id = nuevo_id()
    monto = 1 if ctx.cfg.demo_cent_mode else adeudo
    ctx.repo.crear_servicio(servicio_id, tienda["tienda"], adeudo)
    num_ref = ctx.repo.siguiente_num_ref()
    cobro = ctx.fabrica_pey(credenciales_pey(ctx, CUENTA_TARJETITAS)).cobrar(
        monto_centavos=monto, concepto=f"Servicio Tarjetitas {num_ref}", num_ref=num_ref,
        metadata={"servicio_id": servicio_id, "tienda": tienda["tienda"]}, telefono=telefono)
    return {"servicio_id": servicio_id, "adeudo": adeudo, "cobro": monto, "metodo": cobro.metodo, "qr": cobro.qr}


def procesar_pago_servicio(ctx: Contexto, evento: EventoPago, servicio_id: str, webhook_id: str) -> str:
    servicio = ctx.repo.servicio(servicio_id)
    if not servicio:
        return "ignorado"
    esperado = 1 if ctx.cfg.demo_cent_mode else servicio["monto"]
    if evento.monto_centavos != esperado:
        return "monto_incorrecto"
    try:
        ctx.repo.registrar_pago_servicio(evento.transaction_id, servicio_id, servicio["tienda"],
                                         servicio["monto"], webhook_id)
    except Duplicado:
        return "duplicado"
    except EstadoInvalido:
        return "estado_invalido"
    return "servicio_pagado"
