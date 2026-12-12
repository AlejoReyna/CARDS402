"""Lambda `tarjeta`: GET /t/{token}, la página de la tarjeta con la marca de la tienda."""
from __future__ import annotations

import html

from ..codigos import agrupar_codigo, codigo_tarjeta, leer_token_pagina
from ..dominio import formato_mxn
from .comun import contexto, html_resp

PAGINA = """<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Tarjeta de regalo de {tienda}</title>
<style>
body{{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#f4f4f5;color:#18181b;
display:flex;min-height:100vh;align-items:center;justify-content:center;padding:16px;box-sizing:border-box}}
.t{{width:100%;max-width:380px;border-radius:20px;background:{color};color:#fff;padding:28px;box-sizing:border-box;
box-shadow:0 12px 30px rgba(0,0,0,.18)}}
.t img{{max-height:48px;max-width:160px;background:#fff;border-radius:8px;padding:6px}}
.m{{font-size:44px;font-weight:700;margin:28px 0 4px}} .c{{font-family:ui-monospace,monospace;font-size:22px;
letter-spacing:2px;background:rgba(0,0,0,.18);padding:12px;border-radius:10px;text-align:center;margin:18px 0}}
a{{color:#fff;font-weight:600}} small{{opacity:.85}}
</style></head><body><main class="t">{logo}<div class="m">{monto}</div><div>Tarjeta de regalo de {tienda}</div>
<div class="c" aria-label="Código">{codigo}</div><p>Escribe este código al pagar en
<a href="{url}" rel="noopener">{url_texto}</a>.</p><small>Solo se usa en {tienda}.</small></main></body></html>"""


def handler(evento, _contexto=None):
    ctx = contexto()
    token = ((evento.get("pathParameters") or {}).get("token") or "")[:80]
    llave = ctx.secretos.llave_codigos()
    leido = leer_token_pagina(llave, token)
    if not leido:
        return html_resp(404, "<p>Esta tarjeta no existe.</p>")
    lote_id, indice = leido
    lote, tarjetas = ctx.repo.lote(lote_id)
    tarjeta = next((t for t in tarjetas if t["indice"] == indice), None)
    if not lote or not tarjeta or tarjeta.get("estado") != "emitida" or tarjeta.get("codigo_lo_genera_shopify"):
        return html_resp(404, "<p>Esta tarjeta todavía no está lista.</p>")
    tienda = ctx.repo.tienda(lote["tienda"]) or {}
    e = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    url = tienda.get("url_publica") or f"https://{lote['tienda']}"
    logo = f'<img src="{e(tienda["logo_url"])}" alt="">' if tienda.get("logo_url", "").startswith("https://") else ""
    pagina = PAGINA.format(
        tienda=e(tienda.get("nombre") or lote["tienda"]), color=e(tienda.get("color") or "#E4572E"), logo=logo,
        monto=e(formato_mxn(tarjeta["monto"])), codigo=e(agrupar_codigo(codigo_tarjeta(llave, lote_id, indice))),
        url=e(url), url_texto=e(url.removeprefix("https://")),
    )
    return html_resp(200, pagina, {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
