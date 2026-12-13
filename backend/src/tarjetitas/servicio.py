"""Casos de uso: vista previa, creación idempotente con topes, cobro CoDi, webhooks, conciliación y emisión recuperable."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from . import dominio as d
from .codigos import codigo_tarjeta, nuevo_enlace_id
from .config import Config
from .emisores import Emisor, ErrorReconciliacionAmbigua, TarjetaAEmitir
from .pey import ClientePey, ErrorPey, ErrorPeyIncierto, EventoPago
from .repo import Duplicado, EstadoInvalido, Repo, TopeExcedido, ahora_iso, nuevo_id
from .secretos import Secretos
from .shopify import ErrorShopifyAuth

CUENTA_TARJETITAS = "tarjetitas"
log = logging.getLogger("tarjetitas")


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


def _vigencia_piloto_activa(vigencia_iso: str, ahora_ts: int | None = None) -> bool:
    if not vigencia_iso:
        return False
    try:
        dt = datetime.fromisoformat(vigencia_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
        return int(dt.timestamp()) > ahora
    except ValueError:
        return False


def verificar_politica_operacion(
    ctx: Contexto,
    tienda: dict,
    *,
    operador_sub: str = "",
    para_emision: bool = False,
    ahora_ts: int | None = None,
) -> None:
    """Comprueba apagado de emergencia, entorno, piloto autorizado, moneda MXN y permisos."""
    cfg = ctx.cfg
    nombre_tienda = (tienda.get("tienda") or "").lower()

    if cfg.apagado_emergencia:
        raise d.ErrorPolitica(
            "Operación detenida por apagado de emergencia del servidor.",
            codigo="apagado_emergencia",
            status=503,
        )

    if cfg.staging_solo_lectura:
        raise d.ErrorPolitica(
            "Este entorno de staging está en modo solo lectura: la vista previa está activa, pero los cobros "
            "de pey y la emisión real de tarjetas permanecen deshabilitados.",
            codigo="staging_solo_lectura",
            status=403,
        )

    if cfg.entorno != "simulacion":
        if not cfg.operacion_real_habilitada:
            raise d.ErrorPolitica(
                "La operación real está deshabilitada por defecto en este entorno.",
                codigo="operacion_real_deshabilitada",
                status=403,
            )
        if not para_emision and not cfg.cobro_real_habilitado:
            raise d.ErrorPolitica(
                "El cobro real por CoDi está deshabilitado en este entorno.",
                codigo="cobro_real_deshabilitado",
                status=403,
            )
        if para_emision and not cfg.emision_real_habilitada:
            raise d.ErrorPolitica(
                "La emisión real de tarjetas en Shopify está deshabilitada en este entorno.",
                codigo="emision_real_deshabilitada",
                status=403,
            )
        if not cfg.piloto_habilitado:
            raise d.ErrorPolitica(
                "El piloto autorizado no está habilitado (PILOTO_HABILITADO=0).",
                codigo="piloto_deshabilitado",
                status=403,
            )
        if not _vigencia_piloto_activa(cfg.piloto_vigencia_hasta, ahora_ts=ahora_ts):
            raise d.ErrorPolitica(
                "La vigencia del piloto autorizado venció o no está configurada.",
                codigo="piloto_vencido",
                status=403,
            )
        if not cfg.tiendas_autorizadas or nombre_tienda not in cfg.tiendas_autorizadas:
            raise d.ErrorPolitica(
                f"La tienda {nombre_tienda or '(desconocida)'} no está en la lista de tiendas autorizadas.",
                codigo="tienda_no_autorizada",
                status=403,
            )
        if cfg.operadores_autorizados and not para_emision:
            if not operador_sub or operador_sub not in cfg.operadores_autorizados:
                raise d.ErrorPolitica(
                    "El operador autenticado no está autorizado para operar el piloto.",
                    codigo="operador_no_autorizado",
                    status=403,
                )

    # Moneda MXN comprobada antes de cobrar o emitir
    moneda = str(tienda.get("moneda") or "").upper()
    if moneda != "MXN":
        raise d.ErrorPolitica(
            f"La tienda debe operar en moneda MXN comprobada (actual: {moneda or 'desconocida'}).",
            codigo="moneda_invalida",
            status=400,
        )

    # Permiso mínimo write_gift_cards comprobado antes de cobrar (en entornos no simulados o cuando scopes fue leído)
    scopes = tienda.get("scopes")
    if scopes is not None and "write_gift_cards" not in scopes:
        raise d.ErrorPolitica(
            "Falta el permiso write_gift_cards en la instalación de Shopify; se bloquea antes de cobrar.",
            codigo="permiso_faltante",
            status=403,
        )
    if cfg.entorno != "simulacion" and not scopes:
        raise d.ErrorPolitica(
            "No se han verificado los permisos efectivos de Shopify (write_gift_cards); vuelve a abrir el panel.",
            codigo="permiso_no_verificado",
            status=403,
        )


def _destinatarios(datos: list | None, n: int) -> tuple[list[dict], list[dict]]:
    """Valida destinatarios preservando la posición exacta de cada fila y reporta errores por fila."""
    lista = list(datos or [])
    if len(lista) > n:
        raise d.ErrorValidacion("Hay más destinatarios que tarjetas")
    salida = []
    errores_fila = []
    telefonos_vistos: dict[str, int] = {}
    correos_vistos: dict[str, int] = {}
    duplicados: list[str] = []

    for i in range(n):
        r = lista[i] if i < len(lista) else {}
        nombre = str(r.get("nombre") or "").strip()[:60]
        tel_raw = str(r.get("whatsapp") or "").strip()
        tel = ""
        if tel_raw:
            try:
                tel = d.normalizar_telefono_mx(tel_raw)
            except d.ErrorValidacion as exc:
                errores_fila.append({"fila": i + 1, "campo": "whatsapp", "mensaje": str(exc)})
        correo = str(r.get("correo") or "").strip()
        if correo and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", correo):
            errores_fila.append({"fila": i + 1, "campo": "correo", "mensaje": f"El correo de la fila {i + 1} no es válido"})
        if tel:
            if tel in telefonos_vistos:
                duplicados.append(f"WhatsApp {tel} repetido en filas {telefonos_vistos[tel]} y {i + 1}")
            else:
                telefonos_vistos[tel] = i + 1
        if correo:
            cl = correo.lower()
            if cl in correos_vistos:
                duplicados.append(f"Correo {correo} repetido en filas {correos_vistos[cl]} y {i + 1}")
            else:
                correos_vistos[cl] = i + 1
        salida.append({"nombre": nombre, "whatsapp": tel, "correo": correo})

    if errores_fila:
        primero = errores_fila[0]
        raise d.ErrorValidacion(f"Fila {primero['fila']}: {primero['mensaje']}")
    return salida, [{"aviso": a} for a in duplicados]


def preparar(ctx: Contexto, datos: dict, tienda: dict | None = None) -> dict:
    """Valida y calcula el reparto exacto desde servidor sin escribir nada (vista previa del panel)."""
    modo = str(datos.get("modo") or "regalar").strip().lower()
    if modo not in d.MODOS:
        raise d.ErrorValidacion("El modo debe ser 'regalar' o 'vender'")
    if modo == "vender" and not ctx.cfg.modo_vender_habilitado:
        raise d.ErrorPolitica(
            "El modo 'vender' está deshabilitado en esta versión. Usa el recorrido principal 'regalar'.",
            codigo="modo_vender_deshabilitado",
            status=403,
        )
    try:
        n = int(datos.get("n", 0))
    except (TypeError, ValueError):
        raise d.ErrorValidacion("N debe ser un número entero") from None
    total = d.pesos_a_centavos(datos.get("total", "0"))
    reparto = str(datos.get("reparto") or "iguales").strip().lower()
    manual = [d.pesos_a_centavos(m) for m in datos.get("montos", [])] if reparto == "manual" else None
    montos = d.calcular_montos(
        total,
        n,
        reparto,
        manual,
        max_tarjetas=ctx.cfg.max_tarjetas,
        min_centavos=ctx.cfg.min_centavos,
        tope_tarjeta_centavos=ctx.cfg.tope_tarjeta_centavos,
        tope_lote_centavos=ctx.cfg.tope_lote_centavos,
    )
    destinatarios, avisos_duplicados = _destinatarios(datos.get("destinatarios"), len(montos))
    tarifa = d.tarifa_total(n, ctx.cfg.tarifa_centavos)
    resumen = d.resumen(modo, montos, tarifa)
    resumen["montos"] = montos
    resumen["tarifa_por_tarjeta"] = ctx.cfg.tarifa_centavos
    resumen["destinatarios"] = destinatarios
    resumen["avisos"] = avisos_duplicados
    resumen["qr_habilitado"] = ctx.cfg.qr_habilitado
    resumen["topes"] = {
        "tarjeta": ctx.cfg.tope_tarjeta_centavos,
        "lote": ctx.cfg.tope_lote_centavos,
        "acumulado": ctx.cfg.tope_acumulado_centavos,
    }
    if tienda:
        acum = ctx.repo.tope_acumulado(tienda["tienda"])
        resumen["topes"]["usado"] = acum
        resumen["topes"]["disponible"] = max(0, ctx.cfg.tope_acumulado_centavos - acum)
    return resumen


def _hash_intencion(tienda: str, modo: str, montos: list[int], destinatarios: list[dict], telefono: str) -> str:
    canon = json.dumps(
        {"tienda": tienda, "modo": modo, "montos": montos, "destinatarios": destinatarios, "telefono": telefono},
        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canon).hexdigest()


def crear_lote(
    ctx: Contexto,
    tienda: dict,
    datos: dict,
    *,
    idempotency_key: str | None = None,
    operador_sub: str = "",
) -> dict:
    verificar_politica_operacion(ctx, tienda, operador_sub=operador_sub, para_emision=False)
    resumen = preparar(ctx, datos, tienda=tienda)
    modo, montos, destinatarios = resumen["modo"], resumen["montos"], resumen["destinatarios"]

    tel_raw = str(datos.get("telefono_pago") or "").strip()
    telefono = d.normalizar_telefono_mx(tel_raw) if tel_raw else ""
    if not telefono and not ctx.cfg.qr_habilitado:
        raise d.ErrorValidacion("Ingresa el celular de 10 dígitos para enviar la solicitud push de CoDi.")

    cuenta = _cuenta_del_lote(modo, tienda["tienda"])
    cred = credenciales_pey(ctx, cuenta)

    key = (idempotency_key or str(datos.get("idempotency_key") or "")).strip()[:120]
    intent_hash = _hash_intencion(tienda["tienda"], modo, montos, destinatarios, telefono)
    lote_id = nuevo_id()

    if key:
        existente = ctx.repo.reservar_idempotencia(tienda["tienda"], key, intent_hash, lote_id)
        if existente is not None:
            if existente.get("intent_hash") != intent_hash:
                raise d.ErrorConflicto("Esta clave de idempotencia ya se usó con un lote distinto.")
            lote_prev, _ = ctx.repo.lote(existente["lote_id"])
            if lote_prev:
                return {
                    "lote": lote_prev,
                    "resumen": resumen,
                    "cobro": {"metodo": lote_prev.get("metodo") or ("push" if telefono else "qr"), "qr": lote_prev.get("qr")},
                    "idempotente": True,
                }
            raise d.ErrorConflicto("La creación del lote anterior sigue en proceso; recarga en unos segundos.")

    # Reserva atómica del tope acumulado antes de crear y cobrar
    total = sum(montos)
    try:
        ctx.repo.reservar_tope_acumulado(tienda["tienda"], total, ctx.cfg.tope_acumulado_centavos)
    except TopeExcedido as exc:
        if key:
            ctx.repo.liberar_idempotencia(tienda["tienda"], key, lote_id)
        raise d.ErrorPolitica(str(exc), codigo="tope_acumulado_excedido", status=400) from None

    num_ref = ctx.repo.siguiente_num_ref()
    lote = {
        "lote_id": lote_id,
        "tienda": tienda["tienda"],
        "modo": modo,
        "estado": d.PENDIENTE_PAGO,
        "n": len(montos),
        "total": total,
        "montos": montos,
        "tarifa": resumen["tarifa"],
        "tarifa_por_tarjeta": ctx.cfg.tarifa_centavos,
        "monto_cobro": resumen["cobro"],
        "cuenta": cuenta,
        "num_ref": num_ref,
        "creado": ahora_iso(),
        "actualizado": ahora_iso(),
        "entorno": ctx.cfg.entorno,
        "comprador": str(datos.get("comprador") or "")[:80],
        "operador_sub": operador_sub,
        "idempotency_key": key,
        "trabajo_pendiente": False,
        "metodo": "push" if telefono else "qr",
    }
    tarjetas = [
        {"indice": i, "monto": m, "estado": d.T_PENDIENTE, "intentos": 0, **destinatarios[i]}
        for i, m in enumerate(montos)
    ]
    ctx.repo.crear_lote(lote, tarjetas)

    pey = ctx.fabrica_pey(cred)
    try:
        cobro = pey.cobrar(
            monto_centavos=lote["monto_cobro"],
            concepto=f"Tarjetitas lote {num_ref}",
            num_ref=num_ref,
            metadata={"lote_id": lote_id, "tienda": tienda["tienda"]},
            telefono=telefono or None,
        )
    except ErrorPeyIncierto as exc:
        # Respuesta ambigua/timeout: NO se reenvía otro push a ciegas; queda conciliable.
        ctx.repo.marcar_cobro_incierto(
            lote_id,
            f"Respuesta ambigua de pey ({exc}). No generes otro cobro; espera confirmación o usa Conciliar.",
        )
        lote["estado"] = d.COBRO_INCIERTO
        lote["alerta"] = "Respuesta ambigua de pey; pendiente de conciliación sin reenviar otro push."
        return {
            "lote": lote,
            "resumen": resumen,
            "cobro": {"metodo": lote["metodo"], "qr": None, "incierto": True},
            "idempotente": False,
        }
    except ErrorPey:
        ctx.repo.cambiar_estado(lote_id, d.RECHAZADO, (d.PENDIENTE_PAGO,))
        ctx.repo.liberar_tope_acumulado(tienda["tienda"], total)
        if key:
            ctx.repo.liberar_idempotencia(tienda["tienda"], key, lote_id)
        raise

    ctx.repo.guardar_cobro_del_lote(lote_id, cobro.metodo, cobro.proveedor_id, cobro.qr)
    lote.update(metodo=cobro.metodo, proveedor_id=cobro.proveedor_id, qr=cobro.qr)

    # Si un webhook verificado llegó antes de guardar proveedor_id, cotejarlo ahora mismo
    _drenar_webhooks_pendientes(ctx, lote_id)

    lote_actual, _ = ctx.repo.lote(lote_id)
    return {
        "lote": lote_actual or lote,
        "resumen": resumen,
        "cobro": {"metodo": cobro.metodo, "qr": cobro.qr},
        "idempotente": False,
    }


def _drenar_webhooks_pendientes(ctx: Contexto, lote_id: str) -> str | None:
    pendientes = ctx.repo.webhooks_pendientes(lote_id)
    ultimo = None
    for p in pendientes:
        ev = EventoPago(
            tipo=p["tipo"],
            metodo=p["metodo"],
            transaction_id=p["transaction_id"],
            proveedor_id=p["proveedor_id"],
            monto_centavos=int(p["monto_centavos"]),
            lote_id=p.get("lote_id"),
            tienda=p.get("tienda"),
            num_ref=p.get("num_ref"),
            bank_account_id=p.get("bank_account_id"),
            externos=dict(p.get("externos") or {}),
        )
        res = procesar_pago(ctx, ev, p["cuenta"], p["webhook_id"])
        if res != "pendiente_cotejo":
            ctx.repo.marcar_webhook_pendiente_aplicado(lote_id, ev.transaction_id)
        ultimo = res
    return ultimo


def _invocar_emisor_seguro(ctx: Contexto, lote_id: str) -> None:
    try:
        ctx.invocar_emisor(lote_id)
    except Exception as exc:  # noqa: BLE001
        log.error({"evento": "invocar_emisor_fallo", "lote_id": lote_id, "error": str(exc)})
        ctx.repo.marcar_alerta_lote(
            lote_id,
            "Pago confirmado pero falló el disparo automático de emisión; usa «Recuperar emisión».",
        )


def procesar_pago(ctx: Contexto, evento: EventoPago, cuenta: str, webhook_id: str) -> str:
    """Procesa un evento de pago verificado.

    Devuelve: 'emitir', 'duplicado', 'ignorado', 'monto_incorrecto', 'estado_invalido',
    'pendiente_cotejo' o 'revision_manual'.
    """
    if evento.lote_id is None:
        return "ignorado"
    lote, _ = ctx.repo.lote(evento.lote_id)
    if not lote or lote.get("cuenta") != cuenta:
        return "ignorado"
    if evento.tienda and evento.tienda != lote.get("tienda"):
        return "ignorado"
    if evento.num_ref and lote.get("num_ref") and str(evento.num_ref) != str(lote["num_ref"]):
        return "ignorado"
    if lote.get("metodo") and lote["metodo"] != evento.metodo:
        return "ignorado"

    # Cuenta bancaria destino si fue configurada y viene en el evento
    cred = ctx.secretos.pey_tarjetitas() if cuenta == CUENTA_TARJETITAS else (ctx.secretos.tienda(lote["tienda"]) or {})
    expected_bank = (cred or {}).get("bank_account_id")
    if expected_bank and evento.bank_account_id and evento.bank_account_id != expected_bank:
        return "ignorado"

    if ctx.repo.cobro_procesado(evento.transaction_id):
        return "duplicado"

    # Nunca revertir un lote ya pagado/emitido/en emisión ante eventos tardíos o erróneos
    if lote["estado"] not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
        return "estado_invalido"

    if evento.monto_centavos != lote["monto_cobro"]:
        ctx.repo.marcar_monto_incorrecto(lote["lote_id"], evento.transaction_id, evento.monto_centavos)
        return "monto_incorrecto"

    # Carrera: webhook llegó antes de persistir proveedor_id -> guardar duraderamente sin emitir aún
    if not lote.get("proveedor_id"):
        ctx.repo.guardar_webhook_pendiente(
            lote["lote_id"],
            {
                "cuenta": cuenta,
                "webhook_id": webhook_id,
                "tipo": evento.tipo,
                "metodo": evento.metodo,
                "transaction_id": evento.transaction_id,
                "proveedor_id": evento.proveedor_id,
                "monto_centavos": evento.monto_centavos,
                "lote_id": evento.lote_id,
                "tienda": evento.tienda,
                "num_ref": evento.num_ref,
                "bank_account_id": evento.bank_account_id,
                "externos": evento.externos,
            },
        )
        return "pendiente_cotejo"

    if lote["proveedor_id"] != evento.proveedor_id:
        return "ignorado"

    # Si el apagado de emergencia está activo cuando llegó un pago real, conservar evidencia y dejar revisión visible
    if ctx.cfg.apagado_emergencia:
        try:
            ctx.repo.registrar_pago(
                evento.transaction_id,
                lote["lote_id"],
                evento.monto_centavos,
                webhook_id,
                estado_destino=d.REVISION_MANUAL,
                alerta="Pago CoDi recibido durante apagado de emergencia; evidencia conservada para revisión manual.",
            )
        except Duplicado:
            return "duplicado"
        except EstadoInvalido:
            return "estado_invalido"
        return "revision_manual"

    try:
        ctx.repo.registrar_pago(evento.transaction_id, lote["lote_id"], evento.monto_centavos, webhook_id)
    except Duplicado:
        return "duplicado"
    except EstadoInvalido:
        return "estado_invalido"

    if lote["modo"] == "vender":
        ctx.repo.sumar_adeudo(lote["tienda"], lote["tarifa"])
    _invocar_emisor_seguro(ctx, lote["lote_id"])
    return "emitir"


def conciliar_lote(ctx: Contexto, tienda: str, lote_id: str) -> dict:
    """Concilia un lote pendiente o con cobro incierto usando webhooks pendientes o GET /transaction/{id}."""
    lote, _ = ctx.repo.lote(lote_id)
    if not lote or lote["tienda"] != tienda:
        raise d.ErrorValidacion("Ese lote no es de esta tienda")
    if lote["estado"] in (d.PAGADO, d.EMITIENDO, d.FALLO_PARCIAL):
        _invocar_emisor_seguro(ctx, lote_id)
        return {"resultado": "reintento_disparado", "estado": lote["estado"]}
    if lote["estado"] == d.EMITIDO:
        return {"resultado": "ya_emitido", "estado": d.EMITIDO}
    if lote["estado"] not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
        return {"resultado": "sin_cambios", "estado": lote["estado"]}

    drenado = _drenar_webhooks_pendientes(ctx, lote_id)
    if drenado in ("emitir", "revision_manual"):
        lote_act, _ = ctx.repo.lote(lote_id)
        return {"resultado": drenado, "estado": (lote_act or lote)["estado"]}

    prov_id = lote.get("proveedor_id")
    if not prov_id or lote.get("metodo") != "push":
        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}

    cred = credenciales_pey(ctx, lote["cuenta"])
    pey = ctx.fabrica_pey(cred)
    if not hasattr(pey, "consultar_transaccion"):
        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}

    tx_info = pey.consultar_transaccion(prov_id)
    if not tx_info:
        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}
    if str(tx_info.get("status") or "").upper() != "PAID":
        return {"resultado": "aun_pendiente", "estado": lote["estado"], "status_pey": tx_info.get("status")}

    monto_raw = tx_info.get("amount")
    if monto_raw is None:
        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}
    monto_centavos = d.pesos_a_centavos(str(monto_raw))
    ev = EventoPago(
        tipo="codi.pn.payment_received",
        metodo="push",
        transaction_id=str(tx_info.get("id") or prov_id),
        proveedor_id=str(prov_id),
        monto_centavos=monto_centavos,
        lote_id=lote_id,
        tienda=tienda,
        num_ref=lote.get("num_ref"),
        bank_account_id=tx_info.get("bankAccountId"),
        externos={"lote_id": lote_id, "tienda": tienda},
    )
    res = procesar_pago(ctx, ev, lote["cuenta"], webhook_id=f"conciliacion-{prov_id}")
    lote_act, _ = ctx.repo.lote(lote_id)
    return {"resultado": res, "estado": (lote_act or lote)["estado"]}


def emitir_lote(ctx: Contexto, lote_id: str, *, worker_id: str | None = None, ahora_ts: int | None = None) -> dict:
    inicio_ms = int(time.monotonic() * 1000)
    ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
    worker = worker_id or f"w-{secrets.token_hex(6)}"

    lote, tarjetas = ctx.repo.lote(lote_id)
    if not lote:
        return {"estado": "no_existe"}
    if lote["estado"] == d.EMITIDO:
        return {"estado": d.EMITIDO, "emitidas": len(tarjetas), "fallos": 0}
    if lote["estado"] not in (d.PAGADO, d.FALLO_PARCIAL, d.EMITIENDO):
        return {"estado": lote["estado"], "nota": "el lote no está pagado"}

    tienda = ctx.repo.tienda(lote["tienda"]) or {"tienda": lote["tienda"]}
    try:
        verificar_politica_operacion(ctx, tienda, para_emision=True, ahora_ts=ahora)
    except d.ErrorPolitica as exc:
        ctx.repo.marcar_alerta_lote(lote_id, f"Emisión detenida por política ({exc.codigo}): {exc}", d.REVISION_MANUAL)
        return {"estado": d.REVISION_MANUAL, "error": str(exc), "emitidas": 0, "fallos": len(tarjetas)}

    if not ctx.repo.adquirir_lease_emision(lote_id, worker, ahora, ctx.cfg.lease_emision_segundos):
        return {"estado": d.EMITIENDO, "nota": "emision_en_curso"}

    # Obtener access_token desde Secrets Manager (con fallback para pruebas/legacy)
    tok_sec = ctx.secretos.token_shopify(lote["tienda"])
    tienda_con_token = dict(tienda)
    if tok_sec and tok_sec.get("access_token"):
        tienda_con_token["access_token"] = tok_sec["access_token"]

    emisor = ctx.fabrica_emisor(tienda_con_token)
    llave = ctx.secretos.llave_codigos()
    moneda = str(tienda.get("moneda") or ctx.cfg.moneda).upper()
    expira_enlace = ahora + ctx.cfg.vigencia_enlace_dias * 86400

    for t in tarjetas:
        if t["estado"] in (d.T_EMITIDA, d.T_REVISION_MANUAL):
            continue
        if not ctx.repo.reclamar_tarjeta(
            lote_id, t["indice"], worker, ahora, ctx.cfg.lease_emision_segundos, ctx.cfg.max_intentos_tarjeta,
        ):
            continue

        a_emitir = TarjetaAEmitir(
            lote_id,
            t["indice"],
            t["monto"],
            codigo_tarjeta(llave, lote_id, t["indice"]),
            moneda=moneda,
            correo=t.get("correo") or None,
        )
        try:
            r = emisor.emitir(a_emitir)
        except ErrorReconciliacionAmbigua as exc:
            ctx.repo.actualizar_tarjeta(
                lote_id, t["indice"], estado=d.T_REVISION_MANUAL, error=str(exc)[:300], lock_expira=0,
            )
            continue
        except ErrorShopifyAuth as exc:
            ctx.secretos.invalidar_token_shopify(lote["tienda"])
            ctx.repo.actualizar_tarjeta(
                lote_id, t["indice"], estado=d.T_FALLO, error=f"Sesión de Shopify inválida: {exc}"[:300], lock_expira=0,
            )
            continue
        except Exception as exc:  # noqa: BLE001
            ctx.repo.actualizar_tarjeta(
                lote_id, t["indice"], estado=d.T_FALLO, error=str(exc)[:300], lock_expira=0,
            )
            continue

        ctx.repo.actualizar_tarjeta(
            lote_id,
            t["indice"],
            estado=d.T_EMITIDA,
            shopify_id=r.shopify_id,
            ultimos=r.ultimos,
            recuperada=r.recuperada,
            error="",
            codigo_lo_genera_shopify=r.codigo_lo_genera_shopify,
            enlace_id=t.get("enlace_id") or nuevo_enlace_id(),
            enlace_expira=int(t.get("enlace_expira") or expira_enlace),
            enlace_revocado=bool(t.get("enlace_revocado", False)),
            lock_expira=0,
        )

    # Verificación estricta de invariantes antes de cerrar como EMITIDO
    _, tarjetas_final = ctx.repo.lote(lote_id)
    emitidas = [t for t in tarjetas_final if t["estado"] == d.T_EMITIDA and t.get("shopify_id")]
    en_revision = [t for t in tarjetas_final if t["estado"] == d.T_REVISION_MANUAL]
    suma_emitidas = sum(int(t["monto"]) for t in emitidas)
    duracion_ms = max(1, int(time.monotonic() * 1000) - inicio_ms)

    if en_revision:
        final = d.REVISION_MANUAL
        alerta = f"{len(en_revision)} tarjeta(s) requieren revisión manual de conciliación."
        tp = False
    elif len(tarjetas_final) == lote["n"] and len(emitidas) == lote["n"] and suma_emitidas == lote["total"]:
        final = d.EMITIDO
        alerta = ""
        tp = False
    else:
        final = d.FALLO_PARCIAL
        alerta = f"Emitidas {len(emitidas)} de {lote['n']}. Puedes recuperar solo las pendientes sin volver a cobrar."
        tp = True

    ctx.repo.finalizar_lote(lote_id, worker, final, trabajo_pendiente=tp, emitido_ms=duracion_ms, alerta=alerta)
    return {
        "estado": final,
        "emitidas": len(emitidas),
        "fallos": lote["n"] - len(emitidas),
        "revision_manual": len(en_revision),
        "duracion_ms": duracion_ms,
    }


def reintentar(ctx: Contexto, tienda: str, lote_id: str, *, ahora_ts: int | None = None) -> str:
    lote, _ = ctx.repo.lote(lote_id)
    if not lote or lote["tienda"] != tienda:
        raise d.ErrorValidacion("Ese lote no es de esta tienda")
    if lote["estado"] not in (d.FALLO_PARCIAL, d.PAGADO, d.EMITIENDO):
        raise d.ErrorValidacion("Solo se recupera un lote pagado con tarjetas pendientes o emisión detenida")
    tienda_reg = ctx.repo.tienda(tienda) or {"tienda": tienda}
    verificar_politica_operacion(ctx, tienda_reg, para_emision=True, ahora_ts=ahora_ts)
    if lote["estado"] == d.EMITIENDO:
        ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
        expira = int(lote.get("emision_lock_expira") or 0)
        if expira > ahora:
            return "emision_en_curso"
    _invocar_emisor_seguro(ctx, lote_id)
    return "reintentando"


def revocar_enlace(ctx: Contexto, tienda: str, lote_id: str, indice: int) -> dict:
    lote, tarjetas = ctx.repo.lote(lote_id)
    if not lote or lote["tienda"] != tienda:
        raise d.ErrorValidacion("Ese lote no es de esta tienda")
    tarjeta = next((t for t in tarjetas if t["indice"] == indice), None)
    if not tarjeta or tarjeta.get("estado") != d.T_EMITIDA:
        raise d.ErrorValidacion("Esa tarjeta no está emitida")
    ctx.repo.revocar_enlace_tarjeta(lote_id, indice)
    return {
        "indice": indice,
        "enlace_revocado": True,
        "aviso": "El enlace fue revocado y ya no puede abrirse. Revocar el enlace no cancela una tarjeta cuyo código ya fue revelado.",
    }


def marcar_enviado_whatsapp(ctx: Contexto, tienda: str, lote_id: str, indice: int) -> dict:
    lote, tarjetas = ctx.repo.lote(lote_id)
    if not lote or lote["tienda"] != tienda:
        raise d.ErrorValidacion("Ese lote no es de esta tienda")
    tarjeta = next((t for t in tarjetas if t["indice"] == indice), None)
    if not tarjeta or tarjeta.get("estado") != d.T_EMITIDA:
        raise d.ErrorValidacion("Esa tarjeta no está emitida")
    ctx.repo.marcar_whatsapp_enviado(lote_id, indice)
    return {"indice": indice, "whatsapp_enviado": True}


def cobrar_servicio(ctx: Contexto, tienda: dict, telefono: str | None) -> dict:
    if not ctx.cfg.modo_vender_habilitado:
        raise d.ErrorPolitica("El cobro separado de adeudos está deshabilitado en esta versión.",
                              codigo="modo_vender_deshabilitado", status=403)
    adeudo = int(tienda.get("adeudo", 0))
    if adeudo <= 0:
        raise d.ErrorValidacion("No hay servicio pendiente de pago")
    tel = d.normalizar_telefono_mx(telefono) if telefono else ""
    if not tel and not ctx.cfg.qr_habilitado:
        raise d.ErrorValidacion("Ingresa el celular de 10 dígitos para el cobro push de CoDi.")
    servicio_id = nuevo_id()
    ctx.repo.crear_servicio(servicio_id, tienda["tienda"], adeudo)
    num_ref = ctx.repo.siguiente_num_ref()
    cobro = ctx.fabrica_pey(credenciales_pey(ctx, CUENTA_TARJETITAS)).cobrar(
        monto_centavos=adeudo, concepto=f"Servicio Tarjetitas {num_ref}", num_ref=num_ref,
        metadata={"servicio_id": servicio_id, "tienda": tienda["tienda"]}, telefono=tel or None)
    return {"servicio_id": servicio_id, "adeudo": adeudo, "cobro": adeudo, "metodo": cobro.metodo, "qr": cobro.qr}


def procesar_pago_servicio(ctx: Contexto, evento: EventoPago, servicio_id: str, webhook_id: str) -> str:
    servicio = ctx.repo.servicio(servicio_id)
    if not servicio:
        return "ignorado"
    if evento.monto_centavos != servicio["monto"]:
        return "monto_incorrecto"
    try:
        ctx.repo.registrar_pago_servicio(evento.transaction_id, servicio_id, servicio["tienda"],
                                         servicio["monto"], webhook_id)
    except Duplicado:
        return "duplicado"
    except EstadoInvalido:
        return "estado_invalido"
    return "servicio_pagado"
