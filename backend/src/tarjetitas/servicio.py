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

from . import diseno as dismod
from . import dominio as d
from .codigos import codigo_tarjeta, firmar_cotizacion, nuevo_enlace_id, verificar_cotizacion
from .config import Config
from .emisores import Emisor, ErrorReconciliacionAmbigua, TarjetaAEmitir
from .pey import ClientePey, ErrorPey, ErrorPeyIncierto, EventoPago
from .repo import Duplicado, EstadoInvalido, IdempotenciaIncierta, Repo, TopeExcedido, ahora_iso, nuevo_id
from .secretos import Secretos
from .shopify import ErrorShopifyAuth, refrescar_token_shopify, token_requiere_renovacion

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


def _vigencia_piloto_activa(vigencia_iso: str, ahora_ts: int | None = None, margen_seg: int = 0) -> bool:
    if not vigencia_iso:
        return False
    try:
        dt = datetime.fromisoformat(vigencia_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
        return int(dt.timestamp()) > ahora + int(margen_seg)
    except ValueError:
        return False


def _comercio_de_tienda(ctx: Contexto, nombre_tienda: str) -> dict | None:
    dom = str(nombre_tienda or "").strip().lower()
    if not dom or not hasattr(ctx.repo, "comercio"):
        return None
    return ctx.repo.comercio(dom)


def topes_efectivos(ctx: Contexto, nombre_tienda: str | None = None) -> dict[str, int]:
    """Topes efectivos por tienda: siempre acotados por los topes globales del entorno."""
    cfg = ctx.cfg
    tarjeta = int(cfg.tope_tarjeta_centavos)
    lote = int(cfg.tope_lote_centavos)
    acumulado = int(cfg.tope_acumulado_centavos)
    comercio = _comercio_de_tienda(ctx, nombre_tienda or "")
    if comercio and isinstance(comercio.get("topes"), dict):
        ct = comercio["topes"]
        if ct.get("tarjeta") is not None:
            tarjeta = min(tarjeta, max(0, int(ct["tarjeta"])))
        if ct.get("lote") is not None:
            lote = min(lote, max(0, int(ct["lote"])))
        if ct.get("acumulado") is not None:
            acumulado = min(acumulado, max(0, int(ct["acumulado"])))
    return {"tarjeta": tarjeta, "lote": lote, "acumulado": acumulado}


def _mcp_comercio_autorizado(nombre_tienda: str, operador_sub: str) -> bool:
    """Token MCP por comercio: mismo aislamiento que el panel sin listar subs de Shopify."""
    if operador_sub != "mcp:comercio":
        return False
    try:
        from .mcp_disenador.alcance import MCP_OPERADOR_SUB, TIENDA_DEL_TOKEN

        if operador_sub != MCP_OPERADOR_SUB:
            return False
        limite = TIENDA_DEL_TOKEN.get()
        return limite is not None and limite == nombre_tienda
    except Exception:
        return False


def verificar_acceso_administrativo(ctx: Contexto, tienda: dict, operador_sub: str = "") -> None:
    """Autorización centralizada de operador/tienda para operaciones administrativas sensibles."""
    cfg = ctx.cfg
    nombre_tienda = (tienda.get("tienda") or "").lower()
    if _mcp_comercio_autorizado(nombre_tienda, operador_sub):
        comercio = _comercio_de_tienda(ctx, nombre_tienda)
        if comercio is not None and comercio.get("estado") != "activo":
            raise d.ErrorPolitica(
                f"El comercio {nombre_tienda or '(desconocido)'} no está activo en este entorno.",
                codigo="tienda_no_autorizada",
                status=403,
            )
        return
    client_id_tienda = str(tienda.get("client_id") or "").strip()
    comercio = _comercio_de_tienda(ctx, nombre_tienda)

    if comercio is not None:
        if comercio.get("estado") != "activo":
            raise d.ErrorPolitica(
                f"El comercio {nombre_tienda or '(desconocido)'} no está activo en este entorno.",
                codigo="tienda_no_autorizada",
                status=403,
            )
        app_esperada = str(comercio.get("client_id") or "").strip()
        if app_esperada and client_id_tienda and client_id_tienda != app_esperada:
            raise d.ErrorPolitica(
                f"La app ({client_id_tienda}) no está autorizada para el comercio {nombre_tienda}.",
                codigo="app_no_autorizada",
                status=403,
            )
        ops = tuple(str(o) for o in (comercio.get("operadores") or ()) if str(o).strip())
        if cfg.entorno == "produccion":
            if not ops:
                raise d.ErrorPolitica(
                    "No hay operadores autorizados configurados para este comercio.",
                    codigo="operador_no_autorizado",
                    status=403,
                )
            if not operador_sub or operador_sub not in ops:
                raise d.ErrorPolitica(
                    "El operador autenticado no está autorizado para operar este comercio.",
                    codigo="operador_no_autorizado",
                    status=403,
                )
        elif ops:
            if not operador_sub or operador_sub not in ops:
                raise d.ErrorPolitica(
                    "El operador autenticado no está autorizado para operar esta tienda.",
                    codigo="operador_no_autorizado",
                    status=403,
                )
        return

    # Respaldo legado mientras el comercio no haya sido migrado a DynamoDB
    if cfg.tiendas_autorizadas and nombre_tienda not in cfg.tiendas_autorizadas:
        raise d.ErrorPolitica(
            f"La tienda {nombre_tienda or '(desconocida)'} no está autorizada en este entorno.",
            codigo="tienda_no_autorizada",
            status=403,
        )
    if cfg.entorno == "produccion":
        if not cfg.operadores_autorizados:
            raise d.ErrorPolitica(
                "No hay operadores autorizados configurados para este entorno productivo.",
                codigo="operador_no_autorizado",
                status=403,
            )
        if not operador_sub or operador_sub not in cfg.operadores_autorizados:
            raise d.ErrorPolitica(
                "El operador autenticado no está autorizado para operar este entorno.",
                codigo="operador_no_autorizado",
                status=403,
            )
    elif cfg.operadores_autorizados:
        if not operador_sub or operador_sub not in cfg.operadores_autorizados:
            raise d.ErrorPolitica(
                "El operador autenticado no está autorizado para operar esta tienda.",
                codigo="operador_no_autorizado",
                status=403,
            )


def verificar_politica_operacion(
    ctx: Contexto,
    tienda: dict,
    *,
    operador_sub: str = "",
    para_emision: bool = False,
    ahora_ts: int | None = None,
) -> None:
    """Comprueba apagado de emergencia, entorno, piloto autorizado, comercio, moneda MXN y permisos."""
    cfg = ctx.cfg
    nombre_tienda = (tienda.get("tienda") or "").lower()
    client_id_tienda = str(tienda.get("client_id") or "").strip()
    comercio = _comercio_de_tienda(ctx, nombre_tienda)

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

    if comercio is not None:
        if comercio.get("estado") != "activo":
            raise d.ErrorPolitica(
                f"El comercio {nombre_tienda or '(desconocido)'} no está activo en este entorno.",
                codigo="tienda_no_autorizada",
                status=403,
            )
        app_esperada = str(comercio.get("client_id") or "").strip()
        if app_esperada and client_id_tienda and client_id_tienda != app_esperada:
            raise d.ErrorPolitica(
                f"La app ({client_id_tienda}) no está autorizada para el comercio {nombre_tienda}.",
                codigo="app_no_autorizada",
                status=403,
            )

    if cfg.entorno != "simulacion":
        if not para_emision and cfg.entorno != "produccion":
            raise d.ErrorPolitica(
                "Los cobros comerciales solo están permitidos en el entorno productivo autorizado.",
                codigo="entorno_no_productivo",
                status=403,
            )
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
        # Antes de cobrar TAMBIÉN exigimos que la emisión real esté habilitada (evitar cobrar sin poder emitir)
        if not cfg.emision_real_habilitada:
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
        margen = 0 if para_emision else 360
        if not _vigencia_piloto_activa(cfg.piloto_vigencia_hasta, ahora_ts=ahora_ts, margen_seg=margen):
            raise d.ErrorPolitica(
                "La vigencia del piloto autorizado venció o no tiene margen suficiente para completar el cobro.",
                codigo="piloto_vencido",
                status=403,
            )
        if comercio is not None:
            if not para_emision and not bool(comercio.get("cobro_habilitado")):
                raise d.ErrorPolitica(
                    f"El cobro real por CoDi está deshabilitado para la tienda {nombre_tienda}.",
                    codigo="cobro_comercio_deshabilitado",
                    status=403,
                )
            if not bool(comercio.get("emision_habilitada")):
                raise d.ErrorPolitica(
                    f"La emisión real de tarjetas está deshabilitada para la tienda {nombre_tienda}.",
                    codigo="emision_comercio_deshabilitada",
                    status=403,
                )
        elif not cfg.tiendas_autorizadas or nombre_tienda not in cfg.tiendas_autorizadas:
            raise d.ErrorPolitica(
                f"La tienda {nombre_tienda or '(desconocida)'} no está en la lista de tiendas autorizadas.",
                codigo="tienda_no_autorizada",
                status=403,
            )
        if not para_emision:
            verificar_acceso_administrativo(ctx, tienda, operador_sub=operador_sub)
        if tienda.get("instalacion_activa") is False:
            raise d.ErrorPolitica(
                "La instalación de Shopify no está activa; reinstala o vuelve a abrir la app.",
                codigo="instalacion_inactiva",
                status=403,
            )
        if cfg.emisor != "giftcard_api" and not cfg.plan_b_habilitado:
            raise d.ErrorPolitica(
                "El emisor configurado no está permitido en este entorno.",
                codigo="emisor_no_permitido",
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

    # Permiso mínimo write_gift_cards comprobado antes de cobrar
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


def _huella_diseno(diseno: dict | None) -> str:
    """Huella estable del diseño: cambia la cotización/intención si cambia el aspecto."""
    canon = json.dumps(diseno or {}, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(canon).hexdigest()


def _hash_cotizacion(
    tienda: str,
    operador_sub: str,
    modo: str,
    montos: list[int],
    destinatarios: list[dict],
    telefono: str,
    tarifa_por_tarjeta: int,
    cobro_centavos: int,
    moneda: str,
    diseno: dict | None = None,
) -> str:
    canon = json.dumps(
        {
            "tienda": tienda,
            "operador_sub": operador_sub,
            "modo": modo,
            "n": len(montos),
            "montos": montos,
            "total": sum(montos),
            "destinatarios": destinatarios,
            "telefono": telefono,
            "tarifa_por_tarjeta": int(tarifa_por_tarjeta),
            "cobro": int(cobro_centavos),
            "moneda": moneda.upper(),
            "diseno": _huella_diseno(diseno),
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canon).hexdigest()


def preparar(
    ctx: Contexto,
    datos: dict,
    tienda: dict | None = None,
    *,
    operador_sub: str = "",
    ahora_ts: int | None = None,
) -> dict:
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
    topes = topes_efectivos(ctx, (tienda or {}).get("tienda"))
    montos = d.calcular_montos(
        total,
        n,
        reparto,
        manual,
        max_tarjetas=ctx.cfg.max_tarjetas,
        min_centavos=ctx.cfg.min_centavos,
        tope_tarjeta_centavos=topes["tarjeta"],
        tope_lote_centavos=topes["lote"],
    )
    destinatarios, avisos_duplicados = _destinatarios(datos.get("destinatarios"), len(montos))
    tel_raw = str(datos.get("telefono_pago") or "").strip()
    telefono = d.normalizar_telefono_mx(tel_raw) if tel_raw else ""
    # Diseño efectivo del borrador: el enviado (validado) o la marca de la tienda.
    # Solo presentación; jamás altera montos, tarifa ni cobro.
    base_diseno = dismod.sin_dedicatoria(dismod.diseno_desde_tienda(tienda))
    if datos.get("diseno") is not None:
        try:
            diseno_sel = dismod.normalizar_diseno(datos.get("diseno"), base=base_diseno)
        except ValueError as exc:
            raise d.ErrorValidacion(str(exc)) from None
    else:
        diseno_sel = base_diseno
    if tienda:
        diseno_sel = dismod.referencias_activos_validas(diseno_sel, ctx.repo, tienda["tienda"])
    tarifa = d.tarifa_total(n, ctx.cfg.tarifa_centavos)
    resumen = d.resumen(modo, montos, tarifa)
    resumen["diseno"] = diseno_sel
    resumen["montos"] = montos
    resumen["tarifa_por_tarjeta"] = ctx.cfg.tarifa_centavos
    resumen["destinatarios"] = destinatarios
    resumen["avisos"] = avisos_duplicados
    resumen["qr_habilitado"] = ctx.cfg.qr_habilitado
    resumen["moneda"] = str((tienda or {}).get("moneda") or ctx.cfg.moneda).upper()
    resumen["topes"] = {
        "tarjeta": topes["tarjeta"],
        "lote": topes["lote"],
        "acumulado": topes["acumulado"],
    }
    if tienda:
        acum = ctx.repo.tope_acumulado(tienda["tienda"])
        resumen["topes"]["usado"] = acum
        resumen["topes"]["disponible"] = max(0, topes["acumulado"] - acum)
        ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
        expira = ahora + int(ctx.cfg.vigencia_cotizacion_segundos)
        h_cot = _hash_cotizacion(
            tienda["tienda"],
            operador_sub,
            modo,
            montos,
            destinatarios,
            telefono,
            ctx.cfg.tarifa_centavos,
            resumen["cobro"],
            resumen["moneda"],
            diseno_sel,
        )
        resumen["cotizacion_token"] = firmar_cotizacion(ctx.secretos.llave_codigos(), h_cot, expira)
        resumen["cotizacion_expira"] = expira
    return resumen


def _hash_intencion(
    tienda: str,
    modo: str,
    montos: list[int],
    destinatarios: list[dict],
    telefono: str,
    tarifa_por_tarjeta: int = 0,
    cobro: int = 0,
    moneda: str = "MXN",
    diseno: dict | None = None,
) -> str:
    canon = json.dumps(
        {
            "tienda": tienda,
            "modo": modo,
            "montos": montos,
            "destinatarios": destinatarios,
            "telefono": telefono,
            "tarifa_por_tarjeta": int(tarifa_por_tarjeta),
            "cobro": int(cobro),
            "moneda": moneda.upper(),
            "diseno": _huella_diseno(diseno),
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(canon).hexdigest()


def _validar_idempotency_key(raw: str | None) -> str:
    key = (raw or "").strip()
    if not key:
        raise d.ErrorValidacion("Falta el encabezado obligatorio Idempotency-Key para autorizar el cobro.")
    if len(key) > 120:
        raise d.ErrorValidacion("Idempotency-Key excede el máximo permitido de 120 caracteres.")
    if any(ord(ch) < 33 or ord(ch) > 126 for ch in key):
        raise d.ErrorValidacion("Idempotency-Key contiene caracteres no permitidos.")
    return key


def crear_lote(
    ctx: Contexto,
    tienda: dict,
    datos: dict,
    *,
    idempotency_key: str | None = None,
    operador_sub: str = "",
    ahora_ts: int | None = None,
) -> dict:
    verificar_politica_operacion(ctx, tienda, operador_sub=operador_sub, para_emision=False, ahora_ts=ahora_ts)
    resumen = preparar(ctx, datos, tienda=tienda, operador_sub=operador_sub, ahora_ts=ahora_ts)
    modo, montos, destinatarios = resumen["modo"], resumen["montos"], resumen["destinatarios"]

    tel_raw = str(datos.get("telefono_pago") or "").strip()
    telefono = d.normalizar_telefono_mx(tel_raw) if tel_raw else ""
    if not telefono and not ctx.cfg.qr_habilitado:
        raise d.ErrorValidacion("Ingresa el celular de 10 dígitos para enviar la solicitud push de CoDi.")

    key = _validar_idempotency_key(idempotency_key if idempotency_key is not None else str(datos.get("idempotency_key") or ""))
    intent_hash = _hash_intencion(
        tienda["tienda"], modo, montos, destinatarios, telefono,
        tarifa_por_tarjeta=ctx.cfg.tarifa_centavos, cobro=resumen["cobro"], moneda=resumen["moneda"],
        diseno=resumen.get("diseno"),
    )

    # 1) Si esta clave ya fue registrada previamente, resolver idempotencia ANTES de exigir vigencia de cotización
    prev_idem = ctx.repo.obtener_idempotencia(tienda["tienda"], key) if hasattr(ctx.repo, "obtener_idempotencia") else None
    if prev_idem is not None:
        if prev_idem.get("intent_hash") != intent_hash:
            raise d.ErrorConflicto("Esta clave de idempotencia ya se usó con un lote distinto.")
        lote_prev, _ = ctx.repo.lote(prev_idem["lote_id"])
        if lote_prev:
            return {
                "lote": lote_prev,
                "resumen": resumen,
                "cobro": {"metodo": lote_prev.get("metodo") or ("push" if telefono else "qr"), "qr": lote_prev.get("qr")},
                "idempotente": True,
            }
        raise d.ErrorConflicto("La creación del lote anterior sigue en proceso; recarga en unos segundos.")

    # 2) Verificar cotización firmada HMAC (obligatoria en producción y siempre que se envíe token)
    cot_token = str(datos.get("cotizacion_token") or "").strip()
    if ctx.cfg.entorno != "simulacion" or cot_token:
        h_cot = _hash_cotizacion(
            tienda["tienda"],
            operador_sub,
            modo,
            montos,
            destinatarios,
            telefono,
            ctx.cfg.tarifa_centavos,
            resumen["cobro"],
            resumen["moneda"],
            resumen.get("diseno"),
        )
        ok_cot, motivo_cot = verificar_cotizacion(ctx.secretos.llave_codigos(), cot_token, h_cot, ahora=ahora_ts)
        if not ok_cot:
            mensajes_cot = {
                "falta_cotizacion": "Revisa primero «Ver reparto y tarifa» para generar una cotización verificada antes de cobrar.",
                "cotizacion_invalida": "La cotización recibida no es válida; vuelve a calcular el reparto y la tarifa.",
                "cotizacion_alterada": "El formulario o la tarifa cambiaron respecto a la vista previa; revisa nuevamente «Ver reparto y tarifa».",
                "cotizacion_expirada": "La vista previa venció; pulsa «Ver reparto y tarifa» nuevamente antes de autorizar.",
            }
            raise d.ErrorValidacion(mensajes_cot.get(motivo_cot, "Cotización inválida; vuelve a revisar la vista previa."))

    # 3) Verificar credenciales operativas completas antes de reservar o cobrar
    cuenta = _cuenta_del_lote(modo, tienda["tienda"])
    cred = credenciales_pey(ctx, cuenta)
    if ctx.cfg.entorno != "simulacion":
        if not str(cred.get("webhook_secret") or "").startswith("whsec_"):
            raise d.ErrorValidacion("Falta configurar el secreto de webhook de pey (whsec_...) antes de cobrar.")
        tok_sh = ctx.secretos.token_shopify(tienda["tienda"]) or {}
        if not (tok_sh.get("access_token") or tok_sh.get("refresh_token")):
            raise d.ErrorPolitica(
                "Falta token de acceso de Shopify para emitir tarjetas; vuelve a abrir la app.",
                codigo="shopify_sin_token",
                status=403,
            )

    lote_id = nuevo_id()
    try:
        existente = ctx.repo.reservar_idempotencia(tienda["tienda"], key, intent_hash, lote_id)
    except IdempotenciaIncierta as exc:
        raise d.ErrorConflicto(str(exc)) from None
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
    topes_tienda = topes_efectivos(ctx, tienda["tienda"])
    try:
        ctx.repo.reservar_tope_acumulado(tienda["tienda"], total, topes_tienda["acumulado"])
    except TopeExcedido as exc:
        ctx.repo.liberar_idempotencia(tienda["tienda"], key, lote_id)
        raise d.ErrorPolitica(str(exc), codigo="tope_acumulado_excedido", status=400) from None
    except Exception:
        ctx.repo.liberar_idempotencia(tienda["tienda"], key, lote_id)
        raise

    # Persistir lote + tarjetas; ante cualquier caída previa a contactar a pey, compensar cupo e idempotencia
    try:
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
            "cupo_liberado": False,
            "metodo": "push" if telefono else "qr",
            "bank_account_id": cred.get("bank_account_id") or "",
            # Copia inmutable del diseño de este lote: los cambios posteriores a
            # la marca de la tienda nunca reescriben lotes ya creados.
            "diseno": resumen.get("diseno") or {},
            "diseno_version": int((resumen.get("diseno") or {}).get("version") or dismod.VERSION_DISENO),
            "marca_version_origen": int(tienda.get("marca_version") or 0),
            "dedicatoria": str((resumen.get("diseno") or {}).get("dedicatoria") or ""),
        }
        tarjetas = [
            {"indice": i, "monto": m, "estado": d.T_PENDIENTE, "intentos": 0, **destinatarios[i]}
            for i, m in enumerate(montos)
        ]
        ctx.repo.crear_lote(lote, tarjetas)
    except Exception:
        ctx.repo.liberar_tope_acumulado(tienda["tienda"], total)
        ctx.repo.liberar_idempotencia(tienda["tienda"], key, lote_id)
        raise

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
        if hasattr(ctx.repo, "liberar_tope_lote_idempotente"):
            try:
                ctx.repo.liberar_tope_lote_idempotente(
                    lote_id, tienda["tienda"], total, nuevo_estado=d.RECHAZADO, desde=(d.PENDIENTE_PAGO,),
                )
            except TypeError:
                ctx.repo.cambiar_estado(lote_id, d.RECHAZADO, (d.PENDIENTE_PAGO,))
                ctx.repo.liberar_tope_lote_idempotente(lote_id, tienda["tienda"], total)
        else:
            ctx.repo.cambiar_estado(lote_id, d.RECHAZADO, (d.PENDIENTE_PAGO,))
            ctx.repo.liberar_tope_acumulado(tienda["tienda"], total)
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


def _leer_lote_consistente(repo, lote_id: str) -> tuple[dict | None, list[dict]]:
    try:
        return repo.lote(lote_id, consistente=True)
    except TypeError:
        return repo.lote(lote_id)


def _marcar_revision_si_vigente(
    ctx: Contexto,
    lote_id: str,
    alerta: str,
    motivo: str,
    *,
    proveedor_esperado: str | None = None,
) -> dict:
    """Cambia a REVISION_MANUAL solo si el lote sigue en PENDIENTE_PAGO/COBRO_INCIERTO; si ya avanzó, relee sin revertir."""
    cambiado = (
        ctx.repo.marcar_alerta_lote_condicional(
            lote_id,
            alerta,
            d.REVISION_MANUAL,
            desde=(d.PENDIENTE_PAGO, d.COBRO_INCIERTO),
            proveedor_esperado=proveedor_esperado,
        )
        if hasattr(ctx.repo, "marcar_alerta_lote_condicional")
        else (ctx.repo.marcar_alerta_lote(lote_id, alerta, d.REVISION_MANUAL) or True)
    )
    if cambiado:
        return {"resultado": motivo, "estado": d.REVISION_MANUAL}
    lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
    est = (lote_act or {}).get("estado", d.REVISION_MANUAL)
    return {"resultado": "ya_emitido" if est == d.EMITIDO else "sin_cambios", "estado": est}


def procesar_pago(ctx: Contexto, evento: EventoPago, cuenta: str, webhook_id: str) -> str:
    """Procesa un evento de pago verificado (camino webhook firmado normal o conciliación validada).

    Política pey:
    - En webhook firmado normal para una transacción ya vinculada (`lote.proveedor_id == evento.proveedor_id`),
      la firma Standard Webhooks + cuenta + lote + tienda + referencia + monto + moneda + cuenta bancaria
      basta para registrar atómicamente `COBRO#tx` y emitir sin llamar a GET /transaction/{id} ni abrir otro push.
    - En webhook temprano o `cobro_incierto` (sin `proveedor_id`), el evento se persiste duraderamente en
      `WEBHOOK#{tx}` (`pendiente_cotejo`) y la vinculación requiere conciliación explícita con `GET /transaction/{id}`.

    Devuelve: 'emitir', 'duplicado', 'ignorado', 'monto_incorrecto', 'estado_invalido',
    'pendiente_cotejo' o 'revision_manual'.
    """
    if evento.lote_id is None:
        return "ignorado"
    if evento.currency and evento.currency != "MXN":
        return "ignorado"
    lote, _ = _leer_lote_consistente(ctx.repo, evento.lote_id)
    if not lote or lote.get("cuenta") != cuenta:
        return "ignorado"
    if evento.tienda and evento.tienda != lote.get("tienda"):
        return "ignorado"
    if evento.num_ref and lote.get("num_ref") and str(evento.num_ref) != str(lote["num_ref"]):
        return "ignorado"
    if lote.get("metodo") and lote["metodo"] != evento.metodo:
        return "ignorado"

    # Cuenta bancaria destino obligatoria si el cobro o la cuenta de pey fijaron una específica
    cred = ctx.secretos.pey_tarjetitas() if cuenta == CUENTA_TARJETITAS else (ctx.secretos.tienda(lote["tienda"]) or {})
    expected_bank = lote.get("bank_account_id") or (cred or {}).get("bank_account_id")
    if expected_bank and (not evento.bank_account_id or evento.bank_account_id != expected_bank):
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


def _validar_transaccion_pey(
    tx_info: dict,
    *,
    tx_esperado: str,
    lote: dict,
    expected_bank: str | None,
    bank_validado_webhook: str | None = None,
    num_ref_validado_webhook: str | None = None,
) -> tuple[bool, str, EventoPago | None]:
    """Valida GET /transaction/{id} contra el contrato OpenAPI de pey sin inventar identidad.

    OpenAPI de pey documenta `status` en PENDING | PAID y puede omitir `bankAccountId` y `numRef`.
    Si GET trae un campo contradictorio, se rechaza; si omite `bankAccountId`, conserva la evidencia
    bancaria previamente validada en el webhook firmado del mismo lote/transacción.
    """
    if not isinstance(tx_info, dict):
        return False, "pendiente_confirmacion", None
    tx_id = str(tx_info.get("id") or "").strip()
    if not tx_id or tx_id != tx_esperado:
        return False, "transaccion_incompatible", None
    status = str(tx_info.get("status") or "").upper()
    if status == "PENDING":
        return False, "aun_pendiente", None
    if status not in ("PAID", "EXPIRED", "CANCELLED", "REJECTED", "DECLINED", "FAILED"):
        return False, "aun_pendiente", None
    currency = str(tx_info.get("currency") or "").upper()
    if currency != "MXN":
        return False, "moneda_incompatible", None
    payment_method = str(tx_info.get("paymentMethod") or "").upper()
    if payment_method != "CODI":
        return False, "metodo_incompatible", None
    payable_type = str(tx_info.get("payableType") or "").upper()
    if payable_type != "API_CODI_PN":
        return False, "tipo_payable_incompatible", None

    monto_raw = tx_info.get("amount")
    if monto_raw is None:
        return False, "pendiente_confirmacion", None
    try:
        monto_centavos = d.pesos_a_centavos(str(monto_raw))
    except d.ErrorValidacion:
        return False, "monto_incompatible", None
    if monto_centavos != int(lote["monto_cobro"]):
        return False, "monto_incorrecto", None

    meta = tx_info.get("metadata") if isinstance(tx_info.get("metadata"), dict) else {}
    ext = meta.get("externalMetadata") if isinstance(meta.get("externalMetadata"), dict) else {}
    meta_lote = str(ext.get("lote_id") or meta.get("lote_id") or "").strip()
    meta_tienda = str(ext.get("tienda") or meta.get("tienda") or "").strip().lower()
    if meta_lote != lote["lote_id"]:
        return False, "metadata_incompatible", None
    if meta_tienda != lote["tienda"]:
        return False, "tienda_incompatible", None

    meta_ref = tx_info.get("numRef")
    if meta_ref is None:
        meta_ref = meta.get("numRef")
    if meta_ref is not None and str(meta_ref) != str(lote.get("num_ref") or ""):
        return False, "referencia_incompatible", None
    ref_efectiva = str(meta_ref) if meta_ref is not None else num_ref_validado_webhook

    tx_bank = tx_info.get("bankAccountId") or meta.get("bankAccountId")
    if tx_bank and expected_bank and str(tx_bank) != str(expected_bank):
        return False, "cuenta_bancaria_incompatible", None
    bank_efectivo = str(tx_bank) if tx_bank else bank_validado_webhook
    if status == "PAID" and expected_bank:
        if not bank_efectivo:
            return False, "pendiente_evidencia_bancaria", None
        if str(bank_efectivo) != str(expected_bank):
            return False, "cuenta_bancaria_incompatible", None

    if status in ("EXPIRED", "CANCELLED"):
        return False, "expirado_proveedor", None
    if status in ("REJECTED", "DECLINED", "FAILED"):
        return False, "rechazado_proveedor", None

    ev = EventoPago(
        tipo="codi.pn.payment_received",
        metodo="push",
        transaction_id=tx_id,
        proveedor_id=tx_id,
        monto_centavos=monto_centavos,
        lote_id=meta_lote,
        tienda=meta_tienda,
        num_ref=ref_efectiva,
        bank_account_id=str(bank_efectivo) if bank_efectivo else None,
        externos=dict(ext),
        currency=currency,
    )
    return True, "ok", ev


def conciliar_lote(ctx: Contexto, tienda: str, lote_id: str) -> dict:
    """Conciliación explícita de un lote pendiente o incierto usando webhooks firmados y GET /transaction/{id}.

    Todas las transiciones de estado usan escrituras condicionales para que una respuesta atrasada de GET
    nunca pueda revertir un lote ya pagado, en emisión, emitido o en estado terminal.
    """
    lote, _ = _leer_lote_consistente(ctx.repo, lote_id)
    if not lote or lote["tienda"] != tienda:
        raise d.ErrorValidacion("Ese lote no es de esta tienda")
    if lote["estado"] in (d.PAGADO, d.EMITIENDO, d.FALLO_PARCIAL):
        _invocar_emisor_seguro(ctx, lote_id)
        return {"resultado": "reintento_disparado", "estado": lote["estado"]}
    if lote["estado"] == d.EMITIDO:
        return {"resultado": "ya_emitido", "estado": d.EMITIDO}
    if lote["estado"] in (d.EXPIRADO, d.RECHAZADO):
        if not lote.get("cupo_liberado") and hasattr(ctx.repo, "liberar_tope_lote_idempotente"):
            ctx.repo.liberar_tope_lote_idempotente(lote_id, lote["tienda"], int(lote["total"]))
        return {"resultado": "sin_cambios", "estado": lote["estado"]}
    if lote["estado"] not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
        return {"resultado": "sin_cambios", "estado": lote["estado"]}

    cred = credenciales_pey(ctx, lote["cuenta"])
    expected_bank = lote.get("bank_account_id") or (cred or {}).get("bank_account_id")
    pey = ctx.fabrica_pey(cred)

    # 1) Si ya existe proveedor_id, intentar drenar webhooks pendientes primero
    if lote.get("proveedor_id"):
        drenado = _drenar_webhooks_pendientes(ctx, lote_id)
        if drenado in ("emitir", "revision_manual"):
            lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
            return {"resultado": drenado, "estado": (lote_act or lote)["estado"]}

    # 2) Caso COBRO_INCIERTO o webhook temprano sin proveedor_id: asociar mediante webhook firmado + GET /transaction/{id}
    prov_id = lote.get("proveedor_id")
    if not prov_id and lote.get("metodo") == "push":
        pendientes = ctx.repo.webhooks_pendientes(lote_id)
        candidatos: dict[str, dict] = {}
        for p in pendientes:
            if p.get("cuenta") != lote.get("cuenta"):
                continue
            if p.get("metodo") != "push":
                continue
            if p.get("lote_id") != lote_id:
                continue
            if p.get("tienda") and p.get("tienda") != tienda:
                continue
            if p.get("num_ref") and str(p.get("num_ref")) != str(lote.get("num_ref") or ""):
                continue
            if int(p.get("monto_centavos") or 0) != int(lote["monto_cobro"]):
                continue
            if expected_bank and p.get("bank_account_id") != expected_bank:
                continue
            tx_cand = str(p.get("transaction_id") or "").strip()
            if tx_cand:
                candidatos[tx_cand] = p

        if len(candidatos) > 1:
            return _marcar_revision_si_vigente(
                ctx,
                lote_id,
                "Múltiples transacciones candidatas para cobro incierto; requiere revisión manual.",
                "revision_manual",
                proveedor_esperado="",
            )

        if len(candidatos) == 1:
            tx_cand = next(iter(candidatos))
            cand = candidatos[tx_cand]
            if not hasattr(pey, "consultar_transaccion"):
                return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}
            tx_info = pey.consultar_transaccion(tx_cand)
            if not tx_info:
                lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
                return {"resultado": "pendiente_confirmacion", "estado": (lote_act or lote)["estado"]}
            ok_tx, motivo_tx, ev_validado = _validar_transaccion_pey(
                tx_info,
                tx_esperado=tx_cand,
                lote=lote,
                expected_bank=expected_bank,
                bank_validado_webhook=cand.get("bank_account_id"),
                num_ref_validado_webhook=cand.get("num_ref"),
            )
            if not ok_tx or ev_validado is None:
                lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
                if lote_act and lote_act["estado"] not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
                    return {
                        "resultado": "ya_emitido" if lote_act["estado"] == d.EMITIDO else "sin_cambios",
                        "estado": lote_act["estado"],
                    }
                if motivo_tx == "aun_pendiente":
                    return {"resultado": "aun_pendiente", "estado": (lote_act or lote)["estado"], "status_pey": tx_info.get("status")}
                if motivo_tx == "pendiente_evidencia_bancaria":
                    return {"resultado": "pendiente_confirmacion", "estado": (lote_act or lote)["estado"]}
                return _marcar_revision_si_vigente(
                    ctx,
                    lote_id,
                    f"Conciliación detenida por discrepancia de transacción ({motivo_tx}).",
                    motivo_tx,
                    proveedor_esperado="",
                )
            vinculado = (
                ctx.repo.vincular_proveedor_cobro_atomico(lote_id, "push", tx_cand)
                if hasattr(ctx.repo, "vincular_proveedor_cobro_atomico")
                else (ctx.repo.guardar_cobro_del_lote(lote_id, "push", tx_cand) or True)
            )
            if not vinculado:
                lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
                est = (lote_act or lote)["estado"]
                return {"resultado": "ya_emitido" if est == d.EMITIDO else "pendiente_confirmacion", "estado": est}
            res = procesar_pago(ctx, ev_validado, lote["cuenta"], webhook_id=str(cand.get("webhook_id") or f"conciliacion-{tx_cand}"))
            if res != "pendiente_cotejo":
                ctx.repo.marcar_webhook_pendiente_aplicado(lote_id, tx_cand)
            lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
            return {"resultado": res, "estado": (lote_act or lote)["estado"]}

        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}

    if not prov_id or lote.get("metodo") != "push":
        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}

    if not hasattr(pey, "consultar_transaccion"):
        return {"resultado": "pendiente_confirmacion", "estado": lote["estado"]}

    # Buscar si ya existe evidencia bancaria firmada para esta misma transacción
    bank_wh = None
    ref_wh = None
    for p in ctx.repo.webhooks_pendientes(lote_id):
        if (
            str(p.get("transaction_id") or "") == str(prov_id)
            and p.get("cuenta") == lote.get("cuenta")
            and p.get("lote_id") == lote_id
            and int(p.get("monto_centavos") or 0) == int(lote["monto_cobro"])
        ):
            bank_wh = p.get("bank_account_id")
            ref_wh = p.get("num_ref")
            break

    tx_info = pey.consultar_transaccion(prov_id)
    if not tx_info:
        lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
        est = (lote_act or lote)["estado"]
        return {"resultado": "ya_emitido" if est == d.EMITIDO else "pendiente_confirmacion", "estado": est}
    ok_tx, motivo_tx, ev_validado = _validar_transaccion_pey(
        tx_info,
        tx_esperado=str(prov_id),
        lote=lote,
        expected_bank=expected_bank,
        bank_validado_webhook=bank_wh,
        num_ref_validado_webhook=ref_wh,
    )
    if not ok_tx or ev_validado is None:
        lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
        if lote_act and lote_act["estado"] not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
            return {
                "resultado": "ya_emitido" if lote_act["estado"] == d.EMITIDO else "sin_cambios",
                "estado": lote_act["estado"],
            }
        if motivo_tx == "aun_pendiente":
            return {"resultado": "aun_pendiente", "estado": (lote_act or lote)["estado"], "status_pey": tx_info.get("status")}
        if motivo_tx == "pendiente_evidencia_bancaria":
            return {"resultado": "pendiente_confirmacion", "estado": (lote_act or lote)["estado"]}
        if motivo_tx in ("expirado_proveedor", "rechazado_proveedor") and not ctx.repo.cobro_procesado(str(prov_id)):
            destino = d.EXPIRADO if motivo_tx == "expirado_proveedor" else d.RECHAZADO
            liberado = False
            if hasattr(ctx.repo, "liberar_tope_lote_idempotente"):
                try:
                    liberado = ctx.repo.liberar_tope_lote_idempotente(
                        lote_id,
                        lote["tienda"],
                        int(lote["total"]),
                        nuevo_estado=destino,
                        desde=(d.PENDIENTE_PAGO, d.COBRO_INCIERTO),
                    )
                except TypeError:
                    if ctx.repo.cambiar_estado(lote_id, destino, (d.PENDIENTE_PAGO, d.COBRO_INCIERTO)):
                        liberado = ctx.repo.liberar_tope_lote_idempotente(lote_id, lote["tienda"], int(lote["total"]))
            else:
                liberado = ctx.repo.cambiar_estado(lote_id, destino, (d.PENDIENTE_PAGO, d.COBRO_INCIERTO))
            if liberado:
                return {"resultado": motivo_tx, "estado": destino}
            lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
            return {"resultado": "sin_cambios", "estado": (lote_act or lote)["estado"]}
        return _marcar_revision_si_vigente(
            ctx,
            lote_id,
            f"Conciliación rechazada: la transacción de pey no coincide ({motivo_tx}).",
            motivo_tx,
            proveedor_esperado=str(prov_id),
        )

    res = procesar_pago(ctx, ev_validado, lote["cuenta"], webhook_id=f"conciliacion-{prov_id}")
    lote_act, _ = _leer_lote_consistente(ctx.repo, lote_id)
    est = (lote_act or lote)["estado"]
    if res in ("duplicado", "estado_invalido") and est == d.EMITIDO:
        return {"resultado": "ya_emitido", "estado": est}
    return {"resultado": res, "estado": est}


def _resolver_token_shopify_vigente(ctx: Contexto, tienda_dom: str, *, ahora_ts: int | None = None) -> str:
    """Resuelve un access_token vigente, serializando la rotación por tienda para evitar carreras."""
    try:
        tok_sec = ctx.secretos.token_shopify(tienda_dom, forzar_lectura=True)
    except TypeError:
        tok_sec = ctx.secretos.token_shopify(tienda_dom)
    if not tok_sec:
        return ""
    if not token_requiere_renovacion(tok_sec, ahora=ahora_ts):
        return str(tok_sec.get("access_token") or "")

    ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
    lock_owner = f"tok-{secrets.token_hex(6)}"
    lock_adquirido = False
    if hasattr(ctx.repo, "adquirir_lock_token_shopify"):
        lock_adquirido = ctx.repo.adquirir_lock_token_shopify(tienda_dom, lock_owner, ahora, lease_seg=30)
        if not lock_adquirido:
            # Otro worker está rotando en este instante: releer versión efectiva antes de fallar
            try:
                tok_sec2 = ctx.secretos.token_shopify(tienda_dom, forzar_lectura=True)
            except TypeError:
                tok_sec2 = ctx.secretos.token_shopify(tienda_dom)
            if tok_sec2 and not token_requiere_renovacion(tok_sec2, ahora=ahora_ts):
                return str(tok_sec2.get("access_token") or "")
            raise ErrorShopifyAuth("Rotación de token offline en curso en otro trabajador; reintentar.")
    try:
        # Doble comprobación dentro del lock por si otro trabajador terminó justo antes
        try:
            tok_sec = ctx.secretos.token_shopify(tienda_dom, forzar_lectura=True)
        except TypeError:
            tok_sec = ctx.secretos.token_shopify(tienda_dom)
        if not tok_sec:
            return ""
        if not token_requiere_renovacion(tok_sec, ahora=ahora_ts):
            return str(tok_sec.get("access_token") or "")

        refresh_tok = str(tok_sec.get("refresh_token") or "")
        cid = str(tok_sec.get("client_id") or "")
        sec_app = (ctx.secretos.apps_shopify() or {}).get(cid) or ""
        if not (refresh_tok and cid and sec_app):
            raise ErrorShopifyAuth("Token offline de Shopify expirado y sin refresh_token disponible")

        renovado = refrescar_token_shopify(tienda_dom, cid, sec_app, refresh_tok)
        exp_in = int(renovado.get("expires_in") or 0)
        ref_in = int(renovado.get("refresh_token_expires_in") or 0)
        ctx.secretos.guardar_token_shopify(
            tienda_dom,
            cid,
            renovado["access_token"],
            refresh_token=str(renovado.get("refresh_token") or refresh_tok),
            expires_at=ahora + exp_in if exp_in > 0 else 0,
            refresh_token_expires_at=ahora + ref_in if ref_in > 0 else 0,
        )
        return str(renovado["access_token"])
    finally:
        if lock_adquirido and hasattr(ctx.repo, "liberar_lock_token_shopify"):
            ctx.repo.liberar_lock_token_shopify(tienda_dom, lock_owner)


def _actualizar_tarjeta_segura(repo, lote_id: str, indice: int, worker: str, **campos) -> bool:
    try:
        res = repo.actualizar_tarjeta(lote_id, indice, worker_id=worker, **campos)
        return True if res is None else bool(res)
    except TypeError:
        repo.actualizar_tarjeta(lote_id, indice, **campos)
        return True


def emitir_lote(ctx: Contexto, lote_id: str, *, worker_id: str | None = None, ahora_ts: int | None = None) -> dict:
    inicio_ms = int(time.monotonic() * 1000)
    ahora = int(time.time()) if ahora_ts is None else int(ahora_ts)
    worker = worker_id or f"w-{secrets.token_hex(6)}"

    lote, tarjetas = _leer_lote_consistente(ctx.repo, lote_id)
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
        if hasattr(ctx.repo, "marcar_alerta_lote_condicional"):
            ctx.repo.marcar_alerta_lote_condicional(
                lote_id, f"Emisión detenida por política ({exc.codigo}): {exc}", d.REVISION_MANUAL,
                desde=(d.PAGADO, d.FALLO_PARCIAL, d.EMITIENDO),
            )
        else:
            ctx.repo.marcar_alerta_lote(lote_id, f"Emisión detenida por política ({exc.codigo}): {exc}", d.REVISION_MANUAL)
        return {"estado": d.REVISION_MANUAL, "error": str(exc), "emitidas": 0, "fallos": len(tarjetas)}

    if not ctx.repo.adquirir_lease_emision(lote_id, worker, ahora, ctx.cfg.lease_emision_segundos):
        return {"estado": d.EMITIENDO, "nota": "emision_en_curso"}

    tienda_con_token = dict(tienda)
    token_usado = ""
    try:
        token_usado = _resolver_token_shopify_vigente(ctx, lote["tienda"], ahora_ts=ahora)
        if token_usado:
            tienda_con_token["access_token"] = token_usado
    except ErrorShopifyAuth as exc:
        ctx.repo.finalizar_lote(
            lote_id, worker, d.FALLO_PARCIAL, trabajo_pendiente=True,
            alerta=f"Sesión de Shopify vencida o revocada: {exc}",
        )
        return {"estado": d.FALLO_PARCIAL, "error": str(exc), "emitidas": 0, "fallos": len(tarjetas)}

    emisor = ctx.fabrica_emisor(tienda_con_token)
    llave = ctx.secretos.llave_codigos()
    moneda = str(tienda.get("moneda") or ctx.cfg.moneda).upper()
    expira_enlace = ahora + ctx.cfg.vigencia_enlace_dias * 86400

    for t in tarjetas:
        if t["estado"] in (d.T_EMITIDA, d.T_REVISION_MANUAL):
            continue
        ahora_iter = ahora if ahora_ts is not None else int(time.time())
        if not ctx.repo.reclamar_tarjeta(
            lote_id, t["indice"], worker, ahora_iter, ctx.cfg.lease_emision_segundos, ctx.cfg.max_intentos_tarjeta,
        ):
            if int(t.get("intentos") or 0) >= ctx.cfg.max_intentos_tarjeta:
                ctx.repo.actualizar_tarjeta(
                    lote_id, t["indice"],
                    estado=d.T_REVISION_MANUAL,
                    error="Se agotaron los reintentos de emisión; requiere revisión manual.",
                    lock_expira=0,
                )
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
            _actualizar_tarjeta_segura(
                ctx.repo, lote_id, t["indice"], worker,
                estado=d.T_REVISION_MANUAL, error=str(exc)[:300], lock_expira=0,
            )
            continue
        except ErrorShopifyAuth as exc:
            try:
                ctx.secretos.invalidar_token_shopify(lote["tienda"], solo_si_token=token_usado or None)
            except TypeError:
                ctx.secretos.invalidar_token_shopify(lote["tienda"])
            _actualizar_tarjeta_segura(
                ctx.repo, lote_id, t["indice"], worker,
                estado=d.T_FALLO, error=f"Sesión de Shopify inválida: {exc}"[:300], lock_expira=0,
            )
            continue
        except Exception as exc:  # noqa: BLE001
            intentos_actual = int(t.get("intentos") or 0) + 1
            estado_err = d.T_REVISION_MANUAL if intentos_actual >= ctx.cfg.max_intentos_tarjeta else d.T_FALLO
            _actualizar_tarjeta_segura(
                ctx.repo, lote_id, t["indice"], worker,
                estado=estado_err, error=str(exc)[:300], lock_expira=0,
            )
            continue

        _actualizar_tarjeta_segura(
            ctx.repo,
            lote_id,
            t["indice"],
            worker,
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

    # Verificación estricta de invariantes (lectura consistente, IDs únicos y suma exacta) antes de cerrar EMITIDO
    _, tarjetas_final = _leer_lote_consistente(ctx.repo, lote_id)
    conteo_gid: dict[str, int] = {}
    for t in tarjetas_final:
        gid = str(t.get("shopify_id") or "").strip()
        if gid:
            conteo_gid[gid] = conteo_gid.get(gid, 0) + 1

    # Cualquier tarjeta con GID duplicado o ausente se marca REVISION_MANUAL + enlace_revocado=True
    conflictos_gid = [
        t for t in tarjetas_final
        if (t.get("shopify_id") and conteo_gid.get(str(t["shopify_id"]).strip(), 0) > 1)
        or (t.get("estado") == d.T_EMITIDA and not t.get("shopify_id"))
    ]
    if conflictos_gid:
        motivo_dup = "Conflicto de identificador de Shopify duplicado o incompleto; entrega bloqueada hasta revisión manual."
        for tc in conflictos_gid:
            if hasattr(ctx.repo, "marcar_tarjeta_conflicto_gid"):
                ctx.repo.marcar_tarjeta_conflicto_gid(lote_id, tc["indice"], motivo_dup)
            else:
                ctx.repo.actualizar_tarjeta(
                    lote_id, tc["indice"], estado=d.T_REVISION_MANUAL, enlace_revocado=True, error=motivo_dup, lock_expira=0,
                )
        _, tarjetas_final = _leer_lote_consistente(ctx.repo, lote_id)

    emitidas = [t for t in tarjetas_final if t["estado"] == d.T_EMITIDA and t.get("shopify_id")]
    ids_unicos = {str(t["shopify_id"]) for t in emitidas}
    en_revision = [t for t in tarjetas_final if t["estado"] == d.T_REVISION_MANUAL]
    suma_emitidas = sum(int(t["monto"]) for t in emitidas)
    duracion_ms = max(1, int(time.monotonic() * 1000) - inicio_ms)

    if conflictos_gid or len(ids_unicos) != len(emitidas):
        final = d.REVISION_MANUAL
        alerta = "Se detectaron identificadores de Shopify duplicados entre tarjetas; entrega bloqueada hasta revisión manual."
        tp = False
    elif en_revision:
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

    cerrado = ctx.repo.finalizar_lote(lote_id, worker, final, trabajo_pendiente=tp, emitido_ms=duracion_ms, alerta=alerta)
    if not cerrado:
        lote_actual, tarjetas_actual = _leer_lote_consistente(ctx.repo, lote_id)
        emit_act = sum(1 for t in tarjetas_actual if t.get("estado") == d.T_EMITIDA and t.get("shopify_id"))
        return {
            "estado": (lote_actual or lote)["estado"],
            "emitidas": emit_act,
            "fallos": lote["n"] - emit_act,
            "revision_manual": sum(1 for t in tarjetas_actual if t.get("estado") == d.T_REVISION_MANUAL),
            "duracion_ms": duracion_ms,
            "nota": "lease_perdido",
        }
    return {
        "estado": final,
        "emitidas": len(emitidas),
        "fallos": lote["n"] - len(emitidas),
        "revision_manual": len(en_revision),
        "duracion_ms": duracion_ms,
    }


def reintentar(ctx: Contexto, tienda: str, lote_id: str, *, ahora_ts: int | None = None) -> str:
    lote, _ = _leer_lote_consistente(ctx.repo, lote_id)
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
