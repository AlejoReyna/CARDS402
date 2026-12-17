"""Lambda `app`: panel embebido (GET /app/{client_id}), API (/api/...) y webhook de desinstalación."""
from __future__ import annotations

import base64
import html
import json
import os
import re
import secrets as _secrets
import time
from pathlib import Path
from urllib.parse import unquote

from .. import diseno as dismod
from .. import dominio as d
from .. import qr as qrmod
from .. import servicio as s
from ..activos import ActivoInvalido, validar_activo
from ..entrega import csv_del_lote, entregas_del_lote
from ..repo import ahora_iso, nuevo_id
from ..shopify import (
    DOMINIO_TIENDA,
    ErrorShopify,
    ErrorShopifyAuth,
    SesionShopify,
    TokenInvalido,
    consultar_info_tienda,
    token_exchange,
    token_requiere_renovacion,
    verificar_sesion_detallada,
    verificar_webhook_shopify,
)
from .comun import base_url, contexto, cuerpo_bytes, cuerpo_json, encabezados, html_resp, json_resp, log, query_params

PANEL_DIR = Path(__file__).resolve().parent.parent / "panel"
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


DOMINIO_DOCS_PUBLICO = "docs.cards402.xyz"


def _host_peticion(evento: dict) -> str:
    crudo = encabezados(evento).get("host") or str(
        (evento.get("requestContext") or {}).get("domainName") or ""
    )
    return crudo.strip().lower().split(":")[0]


def _leer_panel_html() -> str:
    return (PANEL_DIR / "index.html").read_text(encoding="utf-8")


def _leer_docs_html() -> str:
    return (PANEL_DIR / "docs.html").read_text(encoding="utf-8")


def _leer_asset(nombre: str) -> tuple[str, str] | None:
    permitidos = {
        "tema.css": "text/css; charset=utf-8",
        "textos.js": "application/javascript; charset=utf-8",
        "panel.js": "application/javascript; charset=utf-8",
        "sitio.css": "text/css; charset=utf-8",
        "sitio.js": "application/javascript; charset=utf-8",
        "landing.js": "application/javascript; charset=utf-8",
        "docs.js": "application/javascript; charset=utf-8",
    }
    if nombre not in permitidos:
        return None
    ruta = PANEL_DIR / nombre
    if not ruta.exists():
        return None
    return permitidos[nombre], ruta.read_text(encoding="utf-8")


# Binarios públicos de la landing (imágenes y videos). Lista blanca cerrada por
# ruta relativa dentro de `panel/assets/`; cualquier otro nombre da 404.
ACTIVOS_BINARIOS = {
    "img/shopify-logo.png": "image/png",
    "img/miguel-poster.jpg": "image/jpeg",
    "img/cards402-demo-poster.jpg": "image/jpeg",
    "img/hero-grok-1.jpg": "image/jpeg",
    "img/hero-grok-2.jpg": "image/jpeg",
    "img/hero-grok-3.jpg": "image/jpeg",
    "img/hero-grok-4.jpg": "image/jpeg",
    "img/hero-gemini-1.jpg": "image/jpeg",
    "img/hero-gemini-2.jpg": "image/jpeg",
    "img/hero-gemini-3.jpg": "image/jpeg",
    "img/hero-gemini-4.jpg": "image/jpeg",
    "videos/gemini-setup.mp4": "video/mp4",
    "videos/codex-setup.mp4": "video/mp4",
    "videos/grok-setup.mp4": "video/mp4",
    "videos/miguel-monetta.mp4": "video/mp4",
    "videos/cards402-demo.mp4": "video/mp4",
}


def _parsear_rango(valor: str | None, total: int) -> tuple[int, int] | None:
    """Parsea un `Range: bytes=...` de un solo rango (inicio-fin, abierto o sufijo).

    Devuelve `None` si no hay header o no aplica (se sirve el archivo completo)
    y levanta `ValueError` si el rango es insatisfiable (la respuesta es 416).
    """
    if not valor:
        return None
    valor = valor.strip()
    if not valor.lower().startswith("bytes="):
        return None
    spec = valor.split("=", 1)[1].strip()
    if not spec or "," in spec or total <= 0:
        raise ValueError("rango no soportado")
    partes = spec.split("-", 1)
    if len(partes) != 2:
        raise ValueError("rango mal formado")
    primero, segundo = partes[0].strip(), partes[1].strip()
    try:
        if not primero:
            # Forma sufijo: `bytes=-500` (últimos 500 bytes).
            cantidad = int(segundo)
            if cantidad <= 0:
                raise ValueError("sufijo vacío")
            return max(0, total - cantidad), total - 1
        inicio = int(primero)
        fin = int(segundo) if segundo else total - 1
    except ValueError:
        raise ValueError("rango mal formado") from None
    fin = min(fin, total - 1)
    if inicio < 0 or inicio >= total or inicio > fin:
        raise ValueError("rango insatisfiable")
    return inicio, fin


MAX_BYTES_LAMBDA_ACTIVO = 3 * 1024 * 1024  # 3 MB raw (~4 MB base64, bajo el límite de 6 MB de Lambda)


def _bytes_activo_binario(
    nombre: str, range_header: str | None = None, max_bytes: int | None = None
) -> tuple[int, dict[str, str], bytes] | None:
    """Sirve un binario de la lista blanca con soporte de `Range` (206 para Safari/iOS).

    Lo comparten la Lambda (`handlers/app.py`, que codifica en base64) y el
    servidor local (`servidor_local.py`, que escribe los bytes tal cual).
    """
    mime = ACTIVOS_BINARIOS.get(nombre)
    if mime is None:
        return None
    base = (PANEL_DIR / "assets").resolve()
    ruta = (base / nombre).resolve()
    if not ruta.is_relative_to(base) or not ruta.is_file():
        return None
    datos = ruta.read_bytes()
    total = len(datos)
    headers = {
        "Content-Type": mime,
        "Cache-Control": "public, max-age=86400",
        "Accept-Ranges": "bytes",
        "Referrer-Policy": "no-referrer",
    }
    try:
        rango = _parsear_rango(range_header, total)
    except ValueError:
        return 416, {
            **headers,
            "Content-Range": f"bytes */{total}",
            "Content-Length": "0",
        }, b""
    if rango is None:
        if max_bytes is not None and total > max_bytes:
            fin = max_bytes - 1
            trozo = datos[: max_bytes]
            return 206, {
                **headers,
                "Content-Range": f"bytes 0-{fin}/{total}",
                "Content-Length": str(len(trozo)),
            }, trozo
        return 200, {**headers, "Content-Length": str(total)}, datos
    inicio, fin = rango
    if max_bytes is not None and (fin - inicio + 1) > max_bytes:
        fin = inicio + max_bytes - 1
    trozo = datos[inicio : fin + 1]
    return 206, {
        **headers,
        "Content-Range": f"bytes {inicio}-{fin}/{total}",
        "Content-Length": str(len(trozo)),
    }, trozo


def _respuesta_activo_binario(evento: dict, nombre: str) -> dict | None:
    servido = _bytes_activo_binario(
        nombre,
        encabezados(evento).get("range"),
        max_bytes=MAX_BYTES_LAMBDA_ACTIVO,
    )
    if servido is None:
        return None
    status, headers, datos = servido
    return {
        "statusCode": status,
        "headers": headers,
        "body": base64.b64encode(datos).decode("ascii"),
        "isBase64Encoded": True,
    }


def _registrar_prueba_sesion_staging(
    tienda: str,
    client_id: str,
    *,
    vista_previa_ok: bool | None = None,
    graphql_ok: bool | None = None,
    moneda: str | None = None,
    scopes: list[str] | None = None,
) -> None:
    """Guarda evidencia no sensible de sesión embebida cuando corre el conector de staging."""
    proof_path = os.environ.get("TARJETITAS_STAGING_PROOF_FILE", "").strip()
    if not proof_path:
        return
    p = Path(proof_path)
    actual = {}
    if p.exists():
        try:
            actual = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            actual = {}
    actual.update({
        "tienda": tienda,
        "client_id": client_id,
        "token_exchange_ok": True,
        "escrituras_comerciales": 0,
        "actualizado": ahora_iso(),
    })
    if vista_previa_ok is not None:
        actual["vista_previa_ok"] = bool(vista_previa_ok)
    if graphql_ok is not None:
        actual["graphql_ok"] = bool(graphql_ok)
    if moneda is not None:
        actual["moneda"] = moneda
    if scopes is not None:
        actual["scopes"] = list(scopes)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(actual, indent=2) + "\n", encoding="utf-8")


def _instalar(ctx, tienda: str, client_id: str, token_sesion: str) -> dict:
    import secrets as _secrets

    secreto = ctx.secretos.apps_shopify()[client_id]
    datos = (ctx.intercambio or token_exchange)(tienda, client_id, secreto, token_sesion)
    access_token = datos["access_token"]
    ahora_ts = int(time.time())
    expires_in = int(datos.get("expires_in") or 0)
    expires_at = ahora_ts + expires_in if expires_in > 0 else 0
    refresh_token = str(datos.get("refresh_token") or "")
    refresh_in = int(datos.get("refresh_token_expires_in") or 0)
    refresh_expires_at = ahora_ts + refresh_in if refresh_in > 0 else 0
    scopes_raw = str(datos.get("scope") or "")
    scopes_intercambio = sorted({p.strip() for p in scopes_raw.split(",") if p.strip()})

    info = {
        "nombre": tienda,
        "url_publica": f"https://{tienda}",
        "moneda": "",
        "scopes": scopes_intercambio,
    }
    graphql_ok = False
    try:
        leida = (ctx.info_tienda or consultar_info_tienda)(tienda, access_token, ctx.cfg.shopify_api_version)
        info.update({k: v for k, v in leida.items() if v is not None})
        if not info.get("scopes") and scopes_intercambio:
            info["scopes"] = scopes_intercambio
        graphql_ok = True
    except (ErrorShopify, KeyError, TypeError) as exc:
        log.warning({"evento": "info_tienda_fallo", "tienda": tienda, "error": str(exc)})

    lock_owner = f"inst-{_secrets.token_hex(6)}"
    lock_ok = (
        ctx.repo.adquirir_lock_token_shopify(tienda, lock_owner, ahora_ts, lease_seg=30)
        if hasattr(ctx.repo, "adquirir_lock_token_shopify")
        else False
    )
    try:
        ctx.secretos.guardar_token_shopify(
            tienda,
            client_id,
            access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            refresh_token_expires_at=refresh_expires_at,
        )
    finally:
        if lock_ok and hasattr(ctx.repo, "liberar_lock_token_shopify"):
            ctx.repo.liberar_lock_token_shopify(tienda, lock_owner)
    ctx.repo.guardar_instalacion(tienda, client_id, info)
    _registrar_prueba_sesion_staging(
        tienda,
        client_id,
        graphql_ok=graphql_ok,
        moneda=str(info.get("moneda") or "").upper(),
        scopes=list(info.get("scopes") or []),
    )
    return ctx.repo.tienda(tienda)


def _rechazar_operador(ctx, sesion: SesionShopify, mensaje: str) -> None:
    if (
        sesion.operador_sub
        and not ctx.cfg.staging_solo_lectura
        and hasattr(ctx.repo, "registrar_solicitud_operador")
    ):
        sol = ctx.repo.registrar_solicitud_operador(sesion.tienda, sesion.operador_sub, sesion.client_id)
        cod = sol["codigo_solicitud"]
        raise d.ErrorPolitica(
            f"{mensaje} Código de solicitud: {cod} (ID {sesion.operador_sub}). "
            "Pide a soporte de Tarjetitas aprobar tu acceso y recarga la app.",
            codigo="operador_no_autorizado",
            status=403,
            extra={"solicitud_codigo": cod},
        )
    raise d.ErrorPolitica(mensaje, codigo="operador_no_autorizado", status=403)


def autenticar(ctx, evento: dict, *, metodo: str = "", ruta: str = "") -> tuple[dict, SesionShopify]:
    auth = encabezados(evento).get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise TokenInvalido("falta el token de sesión")
    token = auth[7:].strip()
    sesion = verificar_sesion_detallada(token, ctx.secretos.apps_shopify())

    comercio = ctx.repo.comercio(sesion.tienda) if hasattr(ctx.repo, "comercio") else None
    if comercio is not None:
        if comercio.get("estado") != "activo":
            raise d.ErrorPolitica(
                f"La tienda {sesion.tienda} no está activa en este entorno.",
                codigo="tienda_no_autorizada",
                status=403,
            )
        app_esperada = str(comercio.get("client_id") or "").strip()
        if app_esperada and sesion.client_id != app_esperada:
            raise d.ErrorPolitica(
                f"La app ({sesion.client_id}) no está autorizada para el comercio {sesion.tienda}.",
                codigo="app_no_autorizada",
                status=403,
            )
        ops = tuple(str(o) for o in (comercio.get("operadores") or ()) if str(o).strip())
        if ops:
            if not sesion.operador_sub or sesion.operador_sub not in ops:
                _rechazar_operador(ctx, sesion, "El operador autenticado no está autorizado para operar esta tienda.")
        elif ctx.cfg.entorno == "produccion":
            if not ctx.cfg.operacion_real_habilitada and metodo == "POST" and ruta == "/api/lotes":
                raise d.ErrorPolitica(
                    "La operación real está deshabilitada por defecto en este entorno.",
                    codigo="operacion_real_deshabilitada",
                    status=403,
                )
            _rechazar_operador(ctx, sesion, "No hay operadores autorizados configurados para esta tienda.")
    else:
        if ctx.cfg.tiendas_autorizadas and sesion.tienda not in ctx.cfg.tiendas_autorizadas:
            raise d.ErrorPolitica(
                f"La tienda {sesion.tienda} no está autorizada en este entorno.",
                codigo="tienda_no_autorizada",
                status=403,
            )

        # Política de operador ANTES de efectos de instalación (preserva staging de solo lectura)
        if ctx.cfg.operadores_autorizados:
            if not sesion.operador_sub or sesion.operador_sub not in ctx.cfg.operadores_autorizados:
                _rechazar_operador(ctx, sesion, "El operador autenticado no está autorizado para operar este entorno.")
        elif ctx.cfg.entorno == "produccion":
            if not ctx.cfg.operacion_real_habilitada and metodo == "POST" and ruta == "/api/lotes":
                raise d.ErrorPolitica(
                    "La operación real está deshabilitada por defecto en este entorno.",
                    codigo="operacion_real_deshabilitada",
                    status=403,
                )
            _rechazar_operador(ctx, sesion, "No hay operadores autorizados configurados para este entorno productivo.")

    registro = ctx.repo.tienda(sesion.tienda)
    tok_sec = ctx.secretos.token_shopify(sesion.tienda)
    tiene_token = bool(
        tok_sec
        and tok_sec.get("access_token")
        and tok_sec.get("client_id") == sesion.client_id
        and not token_requiere_renovacion(tok_sec)
    )
    activa = bool(registro and registro.get("instalacion_activa", True) and registro.get("client_id") == sesion.client_id)
    if not registro or not activa or not tiene_token:
        registro = _instalar(ctx, sesion.tienda, sesion.client_id, token)
    return registro, sesion


def _csp_frame_ancestors(ctx, evento: dict, *, client_id: str = "") -> str:
    shop = query_params(evento).get("shop", "").strip().lower()
    if shop and DOMINIO_TIENDA.match(shop):
        comercio = ctx.repo.comercio(shop) if hasattr(ctx.repo, "comercio") else None
        if comercio is not None:
            app_ok = not comercio.get("client_id") or not client_id or comercio.get("client_id") == client_id
            if comercio.get("estado") == "activo" and app_ok:
                return f"frame-ancestors https://admin.shopify.com https://{shop};"
            return "frame-ancestors https://admin.shopify.com;"
        if not ctx.cfg.tiendas_autorizadas or shop in ctx.cfg.tiendas_autorizadas:
            return f"frame-ancestors https://admin.shopify.com https://{shop};"
    dominios = [t for t in ctx.cfg.tiendas_autorizadas if DOMINIO_TIENDA.match(t)]
    if hasattr(ctx.repo, "listar_comercios"):
        for c in ctx.repo.listar_comercios():
            dom = str(c.get("tienda") or "").strip().lower()
            app_ok = not c.get("client_id") or not client_id or c.get("client_id") == client_id
            if c.get("estado") == "activo" and app_ok and DOMINIO_TIENDA.match(dom) and dom not in dominios:
                dominios.append(dom)
    if dominios:
        autorizadas = " ".join(f"https://{t}" for t in dominios)
        return f"frame-ancestors https://admin.shopify.com {autorizadas};"
    return "frame-ancestors https://admin.shopify.com https://*.myshopify.com;"


def _vista_tienda(t: dict) -> dict:
    vista = {
        k: t.get(k)
        for k in ("tienda", "nombre", "url_publica", "moneda", "scopes", "logo_url", "color",
                  "pey_conectada", "adeudo", "instalacion_activa")
    }
    vista["marca_version"] = int(t.get("marca_version") or 0)
    vista["diseno"] = dismod.diseno_desde_tienda(t)
    return vista


def _vista_lote(lote: dict) -> dict:
    vista = {
        k: lote.get(k)
        for k in (
            "lote_id", "modo", "estado", "n", "total", "tarifa", "tarifa_por_tarjeta",
            "monto_cobro", "metodo", "creado", "pagado", "emitido_en", "emision_ms",
            "num_ref", "alerta", "comprador", "trabajo_pendiente", "entorno",
            "diseno_version", "marca_version_origen", "dedicatoria",
        )
    }
    # Cobro por QR CoDi: el panel muestra el código mientras el pago sigue pendiente.
    if lote.get("metodo") == "qr" and lote.get("qr") and lote.get("estado") in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
        try:
            vista["qr_svg"] = qrmod.svg(str(lote["qr"]))
        except ValueError:
            vista["qr_svg"] = None
    if lote.get("diseno"):
        try:
            vista["diseno"] = dismod.normalizar_diseno(lote["diseno"])
        except ValueError:
            vista["diseno"] = lote["diseno"]
    return vista


def _manejar_desinstalacion(ctx, evento: dict) -> dict:
    cuerpo = cuerpo_bytes(evento)
    h = encabezados(evento)
    firma = h.get("x-shopify-hmac-sha256", "")
    tienda_hdr = (h.get("x-shopify-shop-domain") or "").strip().lower()
    apps = ctx.secretos.apps_shopify()
    valida = any(verificar_webhook_shopify(sec, firma, cuerpo) for sec in apps.values())
    if not valida:
        return json_resp(401, {"error": "firma de Shopify inválida"})
    datos = cuerpo_json(evento)
    tienda = (tienda_hdr or str(datos.get("myshopify_domain") or "")).strip().lower()
    if DOMINIO_TIENDA.match(tienda):
        ctx.secretos.invalidar_token_shopify(tienda)
        ctx.repo.marcar_desinstalada(tienda)
        log.info({"evento": "app_desinstalada", "tienda": tienda})
    return json_resp(200, {"resultado": "desinstalacion_registrada"})


class _ConflictoSesionDemo(Exception):
    """Conflicto de versión optimista al guardar la sesión de demostración en DynamoDB."""


def _manejar_demo_publica(ctx, evento: dict, metodo: str, ruta: str) -> dict:
    """Ejecuta la demo interactiva pública aislada en `entorno=simulacion` (DynamoDB con TTL y versión).

    Ante conflicto de versión (ConditionalCheckFailedException), recarga la sesión y reintenta de forma
    acotada (hasta 3 intentos). Si el conflicto persiste, responde 409 en vez de confirmar una escritura
    que no quedó persistida.
    """
    from urllib.parse import urlencode

    from botocore.exceptions import ClientError

    from ..servidor_local import SesionDemo, crear_app_wsgi_o_handler
    from . import comun as h_comun

    tabla = ctx.repo.t
    version_leida: dict[str, int] = {}

    def cargar(sid: str) -> SesionDemo | None:
        item = tabla.get_item(Key={"PK": f"DEMO_SESION#{sid}", "SK": "ESTADO"}, ConsistentRead=True).get("Item")
        if not item or not item.get("payload"):
            return None
        ttl_val = int(item.get("ttl") or 0)
        if ttl_val and ttl_val < int(time.time()):
            return None
        try:
            version_leida[sid] = int(item.get("version") or 0)
            return SesionDemo.desde_estado(json.loads(item["payload"]))
        except Exception:  # noqa: BLE001
            return None

    def guardar(sesion: SesionDemo) -> None:
        prev_ver = version_leida.get(sesion.sid, 0)
        nuevo_ver = prev_ver + 1
        estado_json = json.dumps(sesion.exportar_estado(), ensure_ascii=False)
        item = {
            "PK": f"DEMO_SESION#{sesion.sid}",
            "SK": "ESTADO",
            "version": nuevo_ver,
            "ttl": int(time.time()) + 86400,
            "actualizado": ahora_iso(),
            "payload": estado_json,
        }
        kwargs: dict = {"Item": item}
        if prev_ver > 0:
            kwargs["ConditionExpression"] = "attribute_not_exists(PK) OR version = :prev"
            kwargs["ExpressionAttributeValues"] = {":prev": prev_ver}
        try:
            tabla.put_item(**kwargs)
            version_leida[sesion.sid] = nuevo_ver
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                log.warning({"evento": "demo_sesion_conflicto_concurrente", "sid": sesion.sid})
                raise _ConflictoSesionDemo(sesion.sid) from None
            raise

    h = encabezados(evento)
    if not h.get("cookie") and evento.get("cookies"):
        h["cookie"] = "; ".join(str(c) for c in evento["cookies"])
    if not h.get("host"):
        dom = (evento.get("requestContext") or {}).get("domainName") or ""
        if dom:
            h["host"] = dom
    h.setdefault("x-forwarded-proto", "https")

    qs = query_params(evento)
    raw_target = f"{ruta}?{urlencode(qs)}" if qs else ruta
    body_in = cuerpo_bytes(evento)
    prev_ctx = ctx
    status, out_hdrs, body_bytes = 409, {}, b""
    max_intentos = 3
    for intento in range(max_intentos):
        version_leida.clear()
        despachar = crear_app_wsgi_o_handler(
            "demo",
            cargar_sesion=cargar,
            guardar_sesion=guardar,
            cookie_secure=h.get("x-forwarded-proto", "https") == "https",
        )
        try:
            status, out_hdrs, body_bytes = despachar(metodo, raw_target, h, body_in)
            break
        except _ConflictoSesionDemo:
            if intento + 1 >= max_intentos:
                return json_resp(
                    409,
                    {
                        "error": "La sesión de demostración se actualizó en paralelo; vuelve a intentar.",
                        "codigo": "conflicto_sesion_demo",
                    },
                )
        finally:
            h_comun.fijar_contexto(prev_ctx)

    headers_limpios = dict(out_hdrs)
    cookies_out = []
    set_cookie = headers_limpios.pop("Set-Cookie", None)
    if set_cookie:
        cookies_out.append(set_cookie)
    # El subdespacho demo devuelve bytes; si no son texto UTF-8 válido (o el
    # Content-Type es binario), se codifican en base64 para no corromperlos.
    tipo_resp = str(headers_limpios.get("Content-Type") or "").lower()
    es_binario = tipo_resp.startswith(("video/", "image/", "application/octet-stream"))
    try:
        cuerpo_resp = body_bytes.decode("utf-8")
        codificado = False
    except UnicodeDecodeError:
        es_binario = True
        cuerpo_resp = base64.b64encode(body_bytes).decode("ascii")
        codificado = True
    if es_binario and not codificado:
        cuerpo_resp = base64.b64encode(body_bytes).decode("ascii")
        codificado = True
    resp = {
        "statusCode": status,
        "headers": headers_limpios,
        "body": cuerpo_resp,
    }
    if codificado:
        resp["isBase64Encoded"] = True
    if cookies_out:
        resp["cookies"] = cookies_out
    return resp


def handler(evento, _contexto=None):
    ctx = contexto()
    metodo = evento.get("requestContext", {}).get("http", {}).get("method", "GET")
    ruta = evento.get("rawPath", "/")
    # docs.cards402.xyz: la portada de la documentación (docs.html) es la raíz
    # del subdominio. En el dominio principal, GET / sigue siendo la landing y
    # /docs (y /docs/*) sirven la misma documentación en ambos hosts.
    if metodo == "GET" and ruta == "/" and _host_peticion(evento) == DOMINIO_DOCS_PUBLICO:
        return html_resp(200, _leer_docs_html())

    es_subdespacho_demo = ctx.cfg.tabla == "memoria-demo"
    demo_activo = (
        not es_subdespacho_demo
        and ctx.cfg.entorno == "simulacion"
        and os.environ.get("DEMO_HABILITADO", "0").strip() == "1"
    )

    if demo_activo and (
        ruta == "/"
        or ruta == "/docs"
        or ruta.startswith("/docs/")
        or ruta == "/demo"
        or ruta.startswith("/demo/")
    ):
        return _manejar_demo_publica(ctx, evento, metodo, ruta)

    if metodo == "GET" and ruta == "/api/salud":
        return json_resp(200, {
            "ok": True,
            "entorno": ctx.cfg.entorno,
            "operacion_real_habilitada": ctx.cfg.operacion_real_habilitada,
            "cobro_real_habilitado": ctx.cfg.cobro_real_habilitado,
            "emision_real_habilitada": ctx.cfg.emision_real_habilitada,
            "staging_solo_lectura": ctx.cfg.staging_solo_lectura,
            "apagado_emergencia": ctx.cfg.apagado_emergencia,
            "demo_habilitado": demo_activo,
            "tiendas_autorizadas": list(ctx.cfg.tiendas_autorizadas),
        })

    if metodo == "GET" and ruta.startswith("/assets/"):
        archivo = unquote(ruta.split("/assets/", 1)[1]).lstrip("/")
        if not archivo:
            # Respaldo para API Gateway: el proxy + puede venir en pathParameters.
            archivo = str((evento.get("pathParameters") or {}).get("proxy") or "")
        binario = _respuesta_activo_binario(evento, archivo)
        if binario is not None:
            return binario
        asset = _leer_asset(archivo)
        if not asset:
            return html_resp(404, "Recurso no encontrado")
        mime, contenido = asset
        return {
            "statusCode": 200,
            "headers": {"Content-Type": mime, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
            "body": contenido,
        }

    if metodo == "POST" and ruta == "/webhooks/shopify/uninstalled":
        if demo_activo:
            return json_resp(403, {"error": "Ruta comercial bloqueada en entorno de demostración."})
        return _manejar_desinstalacion(ctx, evento)

    if metodo == "GET" and ruta.startswith("/app/"):
        if demo_activo:
            return html_resp(403, "Ruta comercial bloqueada en entorno de demostración.")
        client_id = ruta.split("/")[2]
        if client_id not in ctx.secretos.apps_shopify():
            return html_resp(404, "App desconocida")
        pagina = _leer_panel_html().replace("__API_KEY__", html.escape(client_id, quote=True))
        return html_resp(200, pagina, {
            "Content-Security-Policy": _csp_frame_ancestors(ctx, evento, client_id=client_id),
            "X-Robots-Tag": "noindex, nofollow",
        })

    if demo_activo:
        return json_resp(403, {"error": "Ruta comercial bloqueada en entorno de demostración. Usa /demo."})

    try:
        tienda, sesion = autenticar(ctx, evento, metodo=metodo, ruta=ruta)
    except TokenInvalido as exc:
        return json_resp(401, {"error": str(exc)})
    except d.ErrorPolitica as exc:
        cuerpo_err = {"error": str(exc), "codigo": exc.codigo}
        if getattr(exc, "extra", None):
            cuerpo_err.update(exc.extra)
        return json_resp(exc.status, cuerpo_err)
    except ErrorShopifyAuth as exc:
        log.warning({"evento": "shopify_auth_fallo", "error": str(exc)})
        return json_resp(401, {"error": "Sesión de Shopify vencida o revocada. Vuelve a abrir la app."})
    except ErrorShopify as exc:
        log.error({"evento": "instalacion_fallo", "error": str(exc)})
        return json_resp(502, {"error": "No se pudo conectar con Shopify"})

    datos = cuerpo_json(evento)
    try:
        return _ruta_api(ctx, evento, metodo, ruta, tienda, sesion, datos)
    except d.ErrorValidacion as exc:
        return json_resp(400, {"error": str(exc)})
    except d.ErrorConflicto as exc:
        return json_resp(409, {"error": str(exc), "codigo": "conflicto_idempotencia"})
    except d.ErrorPolitica as exc:
        cuerpo_err = {"error": str(exc), "codigo": exc.codigo}
        if getattr(exc, "extra", None):
            cuerpo_err.update(exc.extra)
        return json_resp(exc.status, cuerpo_err)
    except Exception as exc:  # noqa: BLE001
        log.exception({"evento": "error_api", "ruta": ruta})
        nombre = type(exc).__name__
        if nombre in ("ErrorPey", "ErrorPeyIncierto"):
            return json_resp(502, {"error": "pey no aceptó el cobro. Intenta de nuevo."})
        return json_resp(500, {"error": "Algo falló. Intenta de nuevo."})


def _normalizar_diseno_asistente(ctx, nombre_tienda: str, diseno: dict) -> dict | None:
    fila = ctx.repo.tienda(nombre_tienda) or {"tienda": nombre_tienda}
    base = dismod.sin_dedicatoria(dismod.diseno_desde_tienda(fila))
    try:
        norm = dismod.normalizar_diseno(diseno, base=base)
        return dismod.referencias_activos_validas(norm, ctx.repo, nombre_tienda)
    except ValueError:
        return None


def _vista_asistente_diseno(ctx, nombre_tienda: str) -> dict | None:
    """Borrador guardado por MCP (Grok u otro asistente), listo para el panel."""
    if not hasattr(ctx.repo, "meta_mcp_borrador"):
        return None
    meta = ctx.repo.meta_mcp_borrador(nombre_tienda)
    if not meta:
        return None
    norm = _normalizar_diseno_asistente(ctx, nombre_tienda, meta["diseno"])
    if not norm:
        return None
    return {
        "origen": "asistente",
        "id": meta.get("borrador_id") or "mcp-actual",
        "titulo": meta.get("titulo") or norm.get("nombre_visible") or "Diseño MCP",
        "agente": meta.get("origen") or "Asistente MCP",
        "actualizado": meta.get("actualizado"),
        "diseno": norm,
    }


def _vista_galeria_asistente(ctx, nombre_tienda: str) -> list[dict]:
    """Todos los borradores recibidos vía MCP para la galería del editor."""
    if not hasattr(ctx.repo, "mcp_galeria"):
        return []
    salida: list[dict] = []
    for entrada in ctx.repo.mcp_galeria(nombre_tienda) or []:
        if not isinstance(entrada, dict) or not isinstance(entrada.get("diseno"), dict):
            continue
        norm = _normalizar_diseno_asistente(ctx, nombre_tienda, entrada["diseno"])
        if not norm:
            continue
        salida.append({
            "origen": "asistente",
            "id": entrada.get("id") or "mcp-actual",
            "titulo": entrada.get("titulo") or norm.get("nombre_visible") or "Diseño MCP",
            "agente": entrada.get("origen") or "Asistente MCP",
            "actualizado": entrada.get("actualizado"),
            "diseno": norm,
        })
    return salida


def _ruta_api(ctx, evento, metodo, ruta, tienda, sesion: SesionShopify, datos):
    nombre_tienda = tienda["tienda"]
    if metodo == "GET" and ruta == "/api/estado":
        acum = ctx.repo.tope_acumulado(nombre_tienda)
        topes = s.topes_efectivos(ctx, nombre_tienda)
        comercio = ctx.repo.comercio(nombre_tienda) if hasattr(ctx.repo, "comercio") else None
        payload = {
            "tienda": _vista_tienda(tienda),
            "entorno": ctx.cfg.entorno,
            "staging_solo_lectura": ctx.cfg.staging_solo_lectura,
            "operacion_real_habilitada": ctx.cfg.operacion_real_habilitada,
            "apagado_emergencia": ctx.cfg.apagado_emergencia,
            "tarifa_por_tarjeta": ctx.cfg.tarifa_centavos,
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
            "emision_habilitada": bool(
                ctx.cfg.operacion_real_habilitada
                and ctx.cfg.emision_real_habilitada
                and (comercio.get("emision_habilitada") if comercio is not None else True)
            ),
            "comercio_registrado": comercio is not None,
            "modo_vender_habilitado": ctx.cfg.modo_vender_habilitado,
            "qr_habilitado": ctx.cfg.qr_habilitado,
            "emisor": ctx.cfg.emisor,
        }
        asistente = _vista_asistente_diseno(ctx, nombre_tienda)
        if asistente:
            payload["asistente_diseno"] = asistente
        galeria = _vista_galeria_asistente(ctx, nombre_tienda)
        if galeria:
            payload["asistente_diseno_galeria"] = galeria
        return json_resp(200, payload)

    if metodo == "POST" and ruta == "/api/diseno/asistente/descartar":
        if hasattr(ctx.repo, "eliminar_mcp_borrador"):
            borrador_id = None
            if isinstance(datos, dict):
                borrador_id = str(datos.get("id") or "").strip() or None
            ctx.repo.eliminar_mcp_borrador(nombre_tienda, borrador_id)
        return json_resp(200, {"descartado": True})

    if metodo == "POST" and ruta == "/api/vista-previa":
        res = s.preparar(ctx, datos, tienda=tienda, operador_sub=sesion.operador_sub)
        _registrar_prueba_sesion_staging(nombre_tienda, sesion.client_id, vista_previa_ok=True)
        return json_resp(200, res)

    if metodo == "POST" and ruta == "/api/lotes":
        idem_key = encabezados(evento).get("idempotency-key")
        if idem_key is None:
            idem_key = datos.get("idempotency_key")
        r = s.crear_lote(ctx, tienda, datos, idempotency_key=idem_key, operador_sub=sesion.operador_sub)
        return json_resp(
            200 if r.get("idempotente") else 201,
            {"lote": _vista_lote(r["lote"]), "resumen": r["resumen"], "cobro": r["cobro"],
             "idempotente": bool(r.get("idempotente"))},
        )

    # Autorización centralizada para todas las operaciones administrativas, consultas y entregas
    s.verificar_acceso_administrativo(ctx, tienda, sesion.operador_sub)

    if metodo == "GET" and ruta == "/api/lotes":
        return json_resp(200, {"lotes": [_vista_lote(l) for l in ctx.repo.lotes_de_tienda(nombre_tienda)]})

    # Acciones por tarjeta: revocar enlace o marcar WhatsApp enviado manualmente
    m_tar = re.fullmatch(r"/api/lotes/([a-z0-9]+)/tarjetas/(\d+)/(revocar|enviado)", ruta)
    if m_tar and metodo == "POST":
        lote_id, indice, accion_t = m_tar.group(1), int(m_tar.group(2)), m_tar.group(3)
        if accion_t == "revocar":
            return json_resp(200, s.revocar_enlace(ctx, nombre_tienda, lote_id, indice))
        return json_resp(200, s.marcar_enviado_whatsapp(ctx, nombre_tienda, lote_id, indice))

    m = re.fullmatch(r"/api/lotes/([a-z0-9]+)(/csv|/reintentar|/conciliar)?", ruta)
    if m:
        lote_id, accion = m.group(1), m.group(2)
        lote, tarjetas = ctx.repo.lote(lote_id)
        if not lote or lote["tienda"] != nombre_tienda:
            return json_resp(404, {"error": "No existe ese lote"})
        if metodo == "POST" and accion == "/reintentar":
            return json_resp(202, {"estado": s.reintentar(ctx, nombre_tienda, lote_id)})
        if metodo == "POST" and accion == "/conciliar":
            return json_resp(200, s.conciliar_lote(ctx, nombre_tienda, lote_id))
        entregas = entregas_del_lote(
            ctx.secretos.llave_codigos(),
            lote,
            tarjetas,
            tienda,
            base_url(evento, ctx.cfg),
            incluir_codigo_en_claro=False,
        )
        if metodo == "GET" and accion == "/csv":
            entregas_csv = entregas
            if ctx.cfg.exportar_codigos_csv:
                entregas_csv = entregas_del_lote(
                    ctx.secretos.llave_codigos(), lote, tarjetas, tienda, base_url(evento, ctx.cfg),
                    incluir_codigo_en_claro=True,
                )
            return {
                "statusCode": 200,
                "headers": {
                    "Content-Type": "text/csv; charset=utf-8",
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer",
                    "Content-Disposition": f'attachment; filename="tarjetitas-{lote_id}.csv"',
                },
                "body": csv_del_lote(
                    lote,
                    tarjetas,
                    entregas_csv,
                    incluir_codigos=ctx.cfg.exportar_codigos_csv,
                    incluir_enlaces=False,
                ),
            }
        if metodo == "GET" and accion is None:
            por_indice = {e["indice"]: e for e in entregas}
            vista = []
            for t in tarjetas:
                fila = {
                    k: t.get(k)
                    for k in ("indice", "monto", "estado", "ultimos", "nombre", "whatsapp", "correo",
                              "error", "intentos", "recuperada", "enlace_revocado", "revelada_en",
                              "whatsapp_enviado_en")
                }
                fila["entrega"] = por_indice.get(t["indice"])
                vista.append(fila)
            return json_resp(200, {"lote": _vista_lote(lote), "tarjetas": vista})

    if metodo == "POST" and ruta == "/api/marca/activo":
        # Subida real (Shopify): el navegador normaliza y re-codifica sin metadatos;
        # el servidor valida tamaño/firma/formato/dimensiones y guarda el binario
        # como ítem independiente <= 250 KiB, aislado por tienda. En la demo las
        # imágenes nunca salen del navegador (ver servidor_local).
        if ctx.cfg.staging_solo_lectura:
            raise d.ErrorPolitica("Staging en modo solo lectura.", codigo="staging_solo_lectura", status=403)
        if ctx.cfg.entorno == "simulacion":
            raise d.ErrorPolitica(
                "En la demo las imágenes viven solo en tu navegador; la subida al servidor aplica en Shopify real.",
                codigo="activo_solo_navegador_demo", status=403,
            )
        crudo = datos.get("datos") or datos.get("data") or datos.get("base64") or ""
        try:
            validado = validar_activo(crudo, str(datos.get("tipo") or ""))
        except ActivoInvalido as exc:
            raise d.ErrorValidacion(str(exc)) from None
        activo_id = f"{nuevo_id()}{_secrets.token_hex(4)}"
        ctx.repo.guardar_activo(
            activo_id, nombre_tienda, validado["tipo"], validado["contenido"],
            validado["content_type"], validado["ancho"], validado["alto"],
            marca_version=int(tienda.get("marca_version") or 0),
        )
        return json_resp(201, {
            "activo_id": activo_id, "tipo": validado["tipo"],
            "content_type": validado["content_type"], "extension": validado["extension"],
            "ancho": validado["ancho"], "alto": validado["alto"], "bytes": validado["bytes"],
        })

    if metodo == "POST" and ruta == "/api/marca":
        if ctx.cfg.staging_solo_lectura:
            raise d.ErrorPolitica("Staging en modo solo lectura.", codigo="staging_solo_lectura", status=403)
        if isinstance(datos.get("diseno"), dict):
            # Marca versionada v1: nombre visible separado del dominio canónico.
            try:
                nuevo = dismod.normalizar_diseno(
                    datos["diseno"],
                    base=dismod.sin_dedicatoria(dismod.diseno_desde_tienda(tienda)),
                )
            except ValueError as exc:
                raise d.ErrorValidacion(str(exc)) from None
            nuevo = dismod.sin_dedicatoria(nuevo)
            nuevo = dismod.referencias_activos_validas(nuevo, ctx.repo, nombre_tienda)
            logo = str(datos.get("logo_url") or "") if "logo_url" in datos else ""
            if logo and not logo.startswith("https://"):
                raise d.ErrorValidacion("El logo debe ser una liga https://")
            version_marca = int(tienda.get("marca_version") or 0) + 1
            ctx.repo.guardar_marca(
                nombre_tienda, logo, nuevo["paleta"][0],
                nuevo["nombre_visible"] or None, diseno=nuevo, marca_version=version_marca,
            )
            return json_resp(200, {"tienda": _vista_tienda(ctx.repo.tienda(nombre_tienda))})
        # Compatibilidad: clientes antiguos {nombre, color, logo_url}.
        # Reemplaza el diseño versionado anterior por el derivado legado,
        # para que _vista_tienda no resucite la marca previa.
        logo = str(datos.get("logo_url") or "")
        color = str(datos.get("color") or "#C84B31")
        if logo and not logo.startswith("https://"):
            raise d.ErrorValidacion("El logo debe ser una liga https://")
        if not COLOR.match(color):
            raise d.ErrorValidacion("El color debe verse como #C84B31")
        nombre_nuevo = (datos.get("nombre") or "").strip()[:60] or None
        derivado = dismod.diseno_legacy({
            **tienda, "nombre": nombre_nuevo or tienda.get("nombre"), "color": color, "logo_url": logo,
        })
        ctx.repo.guardar_marca(
            nombre_tienda, logo, color, nombre_nuevo,
            diseno=dismod.sin_dedicatoria(derivado),
            marca_version=int(tienda.get("marca_version") or 0) + 1,
        )
        return json_resp(200, {"tienda": _vista_tienda(ctx.repo.tienda(nombre_tienda))})

    if metodo == "POST" and ruta == "/api/pey":
        if not ctx.cfg.modo_vender_habilitado:
            raise d.ErrorPolitica("El modo 'vender' y la cuenta pey por tienda están deshabilitados en esta versión.",
                                  codigo="modo_vender_deshabilitado", status=403)
        llave = str(datos.get("api_key") or "").strip()
        secreto_wh = str(datos.get("webhook_secret") or "").strip()
        cuenta = str(datos.get("bank_account_id") or "").strip()
        if not llave or not secreto_wh.startswith("whsec_"):
            raise d.ErrorValidacion("Hacen falta la llave de pey y el secreto de webhook (whsec_...)")
        ctx.secretos.guardar_tienda(nombre_tienda, {"api_key": llave, "webhook_secret": secreto_wh,
                                                     "bank_account_id": cuenta or None})
        ctx.repo.marcar_pey_conectada(nombre_tienda)
        return json_resp(200, {"pey_conectada": True,
                               "webhook_url": f"{base_url(evento, ctx.cfg)}/webhooks/pey/{nombre_tienda}"})

    if metodo == "POST" and ruta == "/api/servicio":
        return json_resp(201, s.cobrar_servicio(ctx, tienda, datos.get("telefono_pago")))

    return json_resp(404, {"error": "Ruta desconocida"})
