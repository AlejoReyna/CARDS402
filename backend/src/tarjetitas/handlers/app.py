"""Lambda `app`: panel embebido (GET /app/{client_id}) y su API (/api/...)."""
from __future__ import annotations

import html
import re
from pathlib import Path

from .. import dominio as d
from .. import servicio as s
from ..entrega import csv_del_lote, entregas_del_lote
from ..shopify import AdminGraphQL, ErrorShopify, TokenInvalido, token_exchange, verificar_token_sesion
from .comun import base_url, contexto, cuerpo_json, encabezados, html_resp, json_resp, log

PANEL = (Path(__file__).resolve().parent.parent / "panel" / "index.html").read_text(encoding="utf-8")
Q_TIENDA = "{ shop { name currencyCode primaryDomain { url } } }"
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _info_tienda(tienda: str, access_token: str, version: str) -> dict:
    shop = AdminGraphQL(tienda, access_token, version).ejecutar(Q_TIENDA)["shop"]
    return {"nombre": shop["name"], "url_publica": shop["primaryDomain"]["url"], "moneda": shop["currencyCode"]}


def _instalar(ctx, tienda: str, client_id: str, token_sesion: str) -> dict:
    secreto = ctx.secretos.apps_shopify()[client_id]
    datos = (ctx.intercambio or token_exchange)(tienda, client_id, secreto, token_sesion)
    info = {"nombre": tienda, "url_publica": f"https://{tienda}", "moneda": ctx.cfg.moneda}
    try:
        info = (ctx.info_tienda or _info_tienda)(tienda, datos["access_token"], ctx.cfg.shopify_api_version)
    except (ErrorShopify, KeyError, TypeError) as exc:
        log.warning({"evento": "info_tienda_fallo", "tienda": tienda, "error": str(exc)})
    ctx.repo.guardar_instalacion(tienda, client_id, datos["access_token"], info)
    return ctx.repo.tienda(tienda)


def autenticar(ctx, evento: dict) -> dict:
    auth = encabezados(evento).get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise TokenInvalido("falta el token de sesión")
    token = auth[7:].strip()
    client_id, tienda = verificar_token_sesion(token, ctx.secretos.apps_shopify())
    registro = ctx.repo.tienda(tienda)
    if not registro or not registro.get("access_token") or registro.get("client_id") != client_id:
        registro = _instalar(ctx, tienda, client_id, token)
    return registro


def _vista_tienda(t: dict) -> dict:
    return {k: t.get(k) for k in ("tienda", "nombre", "url_publica", "moneda", "logo_url", "color",
                                  "pey_conectada", "adeudo")}


def _vista_lote(lote: dict) -> dict:
    return {k: lote.get(k) for k in ("lote_id", "modo", "estado", "n", "total", "tarifa", "monto_cobro",
                                     "metodo", "creado", "num_ref", "alerta", "demo", "comprador")}


def handler(evento, _contexto=None):
    ctx = contexto()
    metodo = evento.get("requestContext", {}).get("http", {}).get("method", "GET")
    ruta = evento.get("rawPath", "/")

    if metodo == "GET" and ruta.startswith("/app/"):
        client_id = ruta.split("/")[2]
        if client_id not in ctx.secretos.apps_shopify():
            return html_resp(404, "App desconocida")
        pagina = PANEL.replace("__API_KEY__", html.escape(client_id, quote=True))
        return html_resp(200, pagina, {
            "Content-Security-Policy": "frame-ancestors https://admin.shopify.com https://*.myshopify.com;"})

    try:
        tienda = autenticar(ctx, evento)
    except TokenInvalido as exc:
        return json_resp(401, {"error": str(exc)})
    except ErrorShopify as exc:
        log.error({"evento": "instalacion_fallo", "error": str(exc)})
        return json_resp(502, {"error": "No se pudo conectar con Shopify"})

    datos = cuerpo_json(evento)
    try:
        return _ruta_api(ctx, evento, metodo, ruta, tienda, datos)
    except d.ErrorValidacion as exc:
        return json_resp(400, {"error": str(exc)})
    except Exception as exc:  # noqa: BLE001
        log.exception({"evento": "error_api", "ruta": ruta})
        nombre = type(exc).__name__
        if nombre == "ErrorPey":
            return json_resp(502, {"error": "pey no aceptó el cobro. Intenta de nuevo."})
        return json_resp(500, {"error": "Algo falló. Intenta de nuevo."})


def _ruta_api(ctx, evento, metodo, ruta, tienda, datos):
    nombre_tienda = tienda["tienda"]
    if metodo == "GET" and ruta == "/api/estado":
        return json_resp(200, {"tienda": _vista_tienda(tienda), "demo": ctx.cfg.demo_cent_mode,
                               "tarifa_por_tarjeta": ctx.cfg.tarifa_centavos, "max_tarjetas": ctx.cfg.max_tarjetas,
                               "emisor": ctx.cfg.emisor})

    if metodo == "POST" and ruta == "/api/vista-previa":
        return json_resp(200, s.preparar(ctx, datos))

    if metodo == "POST" and ruta == "/api/lotes":
        r = s.crear_lote(ctx, tienda, datos)
        return json_resp(201, {"lote": _vista_lote(r["lote"]), "resumen": r["resumen"], "cobro": r["cobro"]})

    if metodo == "GET" and ruta == "/api/lotes":
        return json_resp(200, {"lotes": [_vista_lote(l) for l in ctx.repo.lotes_de_tienda(nombre_tienda)]})

    m = re.fullmatch(r"/api/lotes/([a-z0-9]+)(/csv|/reintentar)?", ruta)
    if m:
        lote_id, accion = m.group(1), m.group(2)
        lote, tarjetas = ctx.repo.lote(lote_id)
        if not lote or lote["tienda"] != nombre_tienda:
            return json_resp(404, {"error": "No existe ese lote"})
        if metodo == "POST" and accion == "/reintentar":
            return json_resp(202, {"estado": s.reintentar(ctx, nombre_tienda, lote_id)})
        entregas = entregas_del_lote(ctx.secretos.llave_codigos(), lote, tarjetas, tienda, base_url(evento, ctx.cfg))
        if metodo == "GET" and accion == "/csv":
            return {"statusCode": 200, "headers": {
                "Content-Type": "text/csv; charset=utf-8",
                "Content-Disposition": f'attachment; filename="tarjetitas-{lote_id}.csv"'},
                "body": csv_del_lote(lote, tarjetas, entregas)}
        if metodo == "GET" and accion is None:
            por_indice = {e["indice"]: e for e in entregas}
            vista = []
            for t in tarjetas:
                fila = {k: t.get(k) for k in ("indice", "monto", "estado", "ultimos", "nombre", "whatsapp",
                                              "correo", "error")}
                fila["entrega"] = por_indice.get(t["indice"])
                vista.append(fila)
            return json_resp(200, {"lote": _vista_lote(lote), "tarjetas": vista})

    if metodo == "POST" and ruta == "/api/marca":
        logo = str(datos.get("logo_url") or "")
        color = str(datos.get("color") or "#E4572E")
        if logo and not logo.startswith("https://"):
            raise d.ErrorValidacion("El logo debe ser una liga https://")
        if not COLOR.match(color):
            raise d.ErrorValidacion("El color debe verse como #E4572E")
        ctx.repo.guardar_marca(nombre_tienda, logo, color, (datos.get("nombre") or "").strip()[:60] or None)
        return json_resp(200, {"tienda": _vista_tienda(ctx.repo.tienda(nombre_tienda))})

    if metodo == "POST" and ruta == "/api/pey":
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
