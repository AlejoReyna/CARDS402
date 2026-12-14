"""Lambda `tarjeta`: GET /t/{token} (vista enmascarada) y POST /t/{token}/revelar (revelación explícita).

Confidencialidad:
- GET /t/{token} nunca incluye el código completo en el HTML inicial (seguro ante previsualizaciones de chat).
- Enlaces individuales con caducidad y revocación por tarjeta.
- Encabezados estrictos: Cache-Control: no-store, Referrer-Policy: no-referrer, X-Robots-Tag: noindex, nofollow.
"""
from __future__ import annotations

import base64
import html
import re

from .. import diseno as dismod
from ..codigos import (
    agrupar_codigo,
    codigo_tarjeta,
    enlace_expirado,
    enmascarar,
    leer_token_enlace,
    leer_token_pagina,
)
from ..dominio import formato_mxn
from ..entrega import indices_en_conflicto_gid
from .comun import contexto, html_resp, json_resp

HEADERS_PRIVADOS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
}

PAGINA_ENMASCARADA = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<meta name="referrer" content="no-referrer">
<title>Tarjeta de regalo · {tienda}</title>
<style>
  :root {{
    --tt-brand: {color};
    --tt-alt: {color_alt};
    --tt-accent: {color_accent};
    --tt-card-ink: {color_ink};
    --tt-bg: #f1f1f1;
    --tt-ink: #303030;
    --tt-muted: #616161;
    --tt-radius: 20px;
    --tt-font: {fuente_css};
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: var(--tt-font); background: var(--tt-bg); color: var(--tt-ink);
    min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 14px;
    -webkit-font-smoothing: antialiased;
  }}
  .wrap {{ width: 100%; max-width: 390px; }}
  .demo-pill {{
    background: #fff8db; color: #5e4200; border: 1px solid #e8d37a; border-radius: 12px;
    padding: 9px 12px; font-size: 12px; margin-bottom: 12px; line-height: 1.4;
  }}
  .card {{
    position: relative;
    overflow: hidden;
    border-radius: var(--tt-radius);
    aspect-ratio: 1.6 / 1;
    min-height: 240px;
    display: flex;
    flex-direction: column;
    background: linear-gradient(145deg, var(--tt-brand) 0%, var(--tt-alt) 100%);
    color: var(--tt-card-ink);
    padding: 24px 20px 20px;
    box-shadow: 0 18px 34px rgba(26, 26, 26, .20);
  }}
  .card.con-foto {{ background-size: cover; }}
  .card .veil {{
    position: absolute; inset: 0; pointer-events: none;
    background: linear-gradient(90deg, color-mix(in srgb, var(--tt-brand) 92%, transparent) 0%, color-mix(in srgb, var(--tt-brand) 72%, transparent) 55%, transparent 82%);
  }}
  .card.sin-foto .veil {{ display: none; }}
  .card .ornamento {{ position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; opacity: .9; }}
  .card.sin-ornamentos .ornamento {{ display: none; }}
  .card > *:not(.veil):not(.ornamento) {{ position: relative; z-index: 1; }}
  .card .sello {{
    position: absolute; right: 18px; bottom: 64px; z-index: 1;
    width: 74px; height: 74px; border: 2px solid var(--tt-accent); border-radius: 50%;
    display: none; place-items: center; color: var(--tt-accent);
    font-size: 30px; font-weight: 700;
    box-shadow: inset 0 0 0 5px transparent, inset 0 0 0 6px var(--tt-accent);
  }}
  .card.plantilla-sello .sello {{ display: grid; }}
  .dedicatoria {{ margin: 2px 0 0; font-size: 14px; line-height: 1.45; max-width: 34ch; font-style: italic; overflow-wrap: anywhere; }}
  .logo-fallback {{ display: none; }}
  @media (max-width: 420px) {{ .card {{ aspect-ratio: auto; min-height: 0; }} .card .sello {{ display: none !important; }} }}
  .card::before {{
    content: "";
    position: absolute;
    inset: -40% -20% auto auto;
    width: 220px;
    height: 220px;
    border-radius: 50%;
    background: radial-gradient(circle, rgba(255,255,255,.18) 0%, rgba(255,255,255,0) 70%);
    pointer-events: none;
  }}
  .top {{ display: flex; justify-content: space-between; align-items: center; gap: 10px; position: relative; }}
  .store-badge {{
    display: inline-flex; align-items: center; gap: 6px;
    background: #fff; color: #1a1a1a; border-radius: 8px; padding: 5px 10px;
    font-weight: 700; font-size: 13px; box-shadow: 0 2px 6px rgba(0,0,0,.12);
  }}
  .card img {{ max-height: 36px; max-width: 140px; background: #fff; border-radius: 8px; padding: 4px 6px; }}
  .tag {{ font-size: 11px; text-transform: uppercase; letter-spacing: .08em; opacity: .9; font-weight: 600; }}
  .saludo {{ margin: 18px 0 4px; font-size: 14px; opacity: .95; }}
  .monto {{ font-size: 42px; font-weight: 800; letter-spacing: -.025em; line-height: 1.05; margin: 2px 0 4px; }}
  .monto span {{ font-size: 16px; font-weight: 600; opacity: .9; }}
  .tienda {{ font-size: 13.5px; opacity: .92; }}
  .codigo-box {{
    margin: auto 0 0; background: color-mix(in srgb, var(--tt-card-ink) 16%, transparent); border: 1px solid color-mix(in srgb, var(--tt-card-ink) 28%, transparent);
    border-radius: 14px; padding: 14px 12px; text-align: center;
  }}
  .codigo-valor {{
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 17px;
    letter-spacing: 1.4px; font-weight: 700; white-space: nowrap;
  }}
  .estado-msg {{ font-size: 12px; margin-top: 6px; opacity: .92; min-height: 16px; }}
  .acciones {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 12px; }}
  button {{
    border: 0; border-radius: 10px; padding: 10px 10px; font: inherit; font-size: 13px;
    font-weight: 700; cursor: pointer; min-height: 40px;
  }}
  .btn-primario {{ background: #fff; color: #1a1a1a; }}
  .btn-primario:hover:not(:disabled) {{ background: #f4f4f5; }}
  .btn-secundario {{ background: color-mix(in srgb, var(--tt-card-ink) 18%, transparent); color: var(--tt-card-ink); border: 1px solid color-mix(in srgb, var(--tt-card-ink) 40%, transparent); }}
  .btn-secundario:hover:not(:disabled) {{ background: color-mix(in srgb, var(--tt-card-ink) 28%, transparent); }}
  button:disabled {{ opacity: .52; cursor: not-allowed; }}
  button:focus-visible, a:focus-visible {{ outline: 2px solid #005bd3; outline-offset: 2px; }}
  .pasos {{
    background: #fff; border: 1px solid #e3e3e3; border-radius: 14px; padding: 16px 18px; margin-top: 12px;
    box-shadow: 0 1px 0 rgba(26,26,26,.06); font-size: 13px; line-height: 1.5;
  }}
  .pasos h2 {{ margin: 0 0 8px; font-size: 14px; font-weight: 700; color: #303030; }}
  .pasos ol {{ margin: 0; padding-left: 18px; color: var(--tt-muted); }}
  .pasos li {{ margin-bottom: 4px; }}
  .pasos a {{ color: #005bd3; font-weight: 600; text-decoration: none; }}
  .pasos a:hover {{ text-decoration: underline; }}
  .nota {{ font-size: 11.5px; color: var(--tt-muted); margin: 10px 0 0; text-align: center; }}
  @media (prefers-reduced-motion: reduce) {{ * {{ transition: none !important; }} }}
</style>
</head>
<body>
<main class="wrap">
  {banner_demo}
  <section class="card {clases_card}" style="{estilo_fondo}" aria-label="Tarjeta de regalo">
    <div class="veil" aria-hidden="true"></div>
    {ornamento}
    <div class="sello" aria-hidden="true">{monograma}</div>
    <div class="top">
      <div>{marca_top}</div>
      <span class="tag">Tarjeta de regalo</span>
    </div>
    <p class="saludo">{saludo}</p>
    <div class="monto">{monto} <span>MXN</span></div>
    {dedicatoria_html}
    <div class="tienda">Válida en {tienda}</div>
    <div class="codigo-box">
      <div id="codigo" class="codigo-valor" aria-live="polite">{enmascarado}</div>
      <div id="estado" class="estado-msg">Código protegido hasta que pulses «Revelar código».</div>
      <div class="acciones">
        <button id="btn-revelar" type="button" class="btn-primario">Revelar código</button>
        <button id="btn-copiar" type="button" class="btn-secundario" disabled>Copiar código</button>
      </div>
    </div>
  </section>
  <section class="pasos">
    <h2>Cómo usarla en {tienda}</h2>
    <ol>
      <li>Toca <strong>Revelar código</strong> y cópialo.</li>
      <li>Entra a <a href="{url}" rel="noopener noreferrer">{url_texto}</a> y agrega tus productos al carrito.</li>
      <li>En el checkout, pega el código en <em>«Código de descuento o tarjeta de regalo»</em>.</li>
    </ol>
    {nota_demo}
  </section>
  <p class="nota">Solo funciona en {tienda}. Resguarda tu código una vez revelado.</p>
</main>
<script>
const btnRevelar = document.getElementById("btn-revelar");
const btnCopiar = document.getElementById("btn-copiar");
const elCodigo = document.getElementById("codigo");
const elEstado = document.getElementById("estado");
let codigoRevelado = "";

btnRevelar.addEventListener("click", async () => {{
  btnRevelar.disabled = true;
  elEstado.textContent = "Verificando enlace…";
  try {{
    const r = await fetch("{ruta_revelar}", {{ method: "POST", headers: {{ "Accept": "application/json" }} }});
    const d = await r.json().catch(() => ({{}}));
    if (!r.ok) throw new Error(d.error || "No se pudo revelar el código");
    codigoRevelado = d.codigo_agrupado || d.codigo;
    elCodigo.textContent = codigoRevelado;
    elEstado.textContent = d.es_simulacion
      ? "Código de ejemplo sin valor real (simulación)."
      : "Código revelado. Guárdalo en un lugar seguro.";
    btnCopiar.disabled = false;
    btnRevelar.textContent = "Código revelado";
  }} catch (err) {{
    elEstado.textContent = err.message;
    btnRevelar.disabled = false;
  }}
}});

btnCopiar.addEventListener("click", async () => {{
  if (!codigoRevelado) return;
  try {{
    await navigator.clipboard.writeText(codigoRevelado.replace(/\\s+/g, ""));
    elEstado.textContent = "Código copiado al portapapeles.";
  }} catch (_e) {{
    elEstado.textContent = "Selecciona y copia el código manualmente.";
  }}
}});
</script>
</body>
</html>"""


FUENTES_CSS = {
    "elegante": "Georgia, 'Times New Roman', serif",
    "moderna": "Inter, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
    "editorial": "Georgia, 'Times New Roman', serif",
}


def _ornamento_svg(plantilla: str, accent: str, ink: str) -> str:
    """Ornamentos decorativos deterministas (aria-hidden); jamás llevan datos."""
    a = html.escape(accent, quote=True)
    ramas = ""
    if plantilla == "orbita":
        elipses = "".join(
            f'<ellipse cx="0" cy="0" rx="{150 + i * 16}" ry="{290 - i * 8}" transform="rotate({i * 7} 0 0)"/>'
            for i in range(9)
        )
        ramas = f'<g transform="translate(330,190) rotate(-32)" fill="none" stroke="{a}" stroke-width="1.6" opacity=".75">{elipses}</g>'
    elif plantilla == "jardin":
        flores = []
        for cx, cy, r in ((340, 60, 62), (300, 210, 48), (375, 255, 38)):
            petalos = "".join(
                f'<ellipse cx="0" cy="{-r * 0.55}" rx="{r * 0.22}" ry="{r * 0.52}" transform="rotate({k * 40})"/>'
                for k in range(9)
            )
            flores.append(
                f'<g transform="translate({cx},{cy})" fill="{a}" opacity=".8">{petalos}'
                f'<circle r="{r * 0.22}" fill="{ink}"/></g>'
            )
        ramas = "".join(flores)
    elif plantilla == "fiesta":
        formas = []
        for i in range(26):
            x = 210 + (i * 67) % 210
            y = 8 + (i * 53) % 280
            rot = (i * 47) % 180
            if i % 3 == 0:
                formas.append(f'<circle cx="{x}" cy="{y}" r="{3 + i % 4}" fill="{a}"/>')
            elif i % 3 == 1:
                formas.append(f'<rect x="{x}" y="{y}" width="5" height="16" fill="{a}" transform="rotate({rot} {x} {y})"/>')
            else:
                formas.append(
                    f'<polygon points="{x},{y - 8} {x + 3},{y - 2} {x + 9},{y - 2} {x + 4},{y + 2} '
                    f'{x + 6},{y + 8} {x},{y + 4} {x - 6},{y + 8} {x - 4},{y + 2} {x - 9},{y - 2} {x - 3},{y - 2}" fill="{a}"/>'
                )
        ramas = f'<g opacity=".85">{"".join(formas)}</g>'
    elif plantilla == "sello":
        ramas = (
            f'<g transform="translate(335,190)" fill="none" stroke="{a}" opacity=".8">'
            '<circle r="92" stroke-width="1.6"/><circle r="84" stroke-width="1"/><circle r="76" stroke-width="1.6"/></g>'
        )
    return f'<svg class="ornamento" viewBox="0 0 420 300" preserveAspectRatio="xMidYMid slice" aria-hidden="true">{ramas}</svg>'


def _servir_activo(ctx, activo_id: str):
    if not re.fullmatch(r"[a-z0-9]{8,48}", activo_id or "") or not hasattr(ctx.repo, "activo"):
        return json_resp(404, {"error": "Activo no encontrado"}, HEADERS_PRIVADOS)
    activo = ctx.repo.activo(activo_id)
    if not activo or activo.get("content_type") not in ("image/png", "image/jpeg", "image/webp"):
        return json_resp(404, {"error": "Activo no encontrado"}, HEADERS_PRIVADOS)
    binario = activo.get("binario") or b""
    if isinstance(binario, str):
        binario = base64.b64decode(binario)
    return {
        "statusCode": 200,
        "headers": {
            "Content-Type": activo["content_type"],
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Content-Type-Options": "nosniff",
        },
        "body": base64.b64encode(bytes(binario)).decode("ascii"),
        "isBase64Encoded": True,
    }


def _resolver_tarjeta(ctx, token: str, ahora_ts: int | None = None):
    llave = ctx.secretos.llave_codigos()
    leido = leer_token_enlace(llave, token)
    expirado = False
    enlace_id_tok = None
    if leido:
        lote_id, indice, enlace_id_tok, expira_ts = leido
        expirado = enlace_expirado(expira_ts, ahora=ahora_ts)
    else:
        viejo = leer_token_pagina(llave, token)
        if not viejo:
            return None, None, None, "no_existe"
        lote_id, indice = viejo

    try:
        lote, tarjetas = ctx.repo.lote(lote_id, consistente=True)
    except TypeError:
        lote, tarjetas = ctx.repo.lote(lote_id)
    tarjeta = next((t for t in tarjetas if t["indice"] == indice), None)
    if (
        not lote
        or not tarjeta
        or lote.get("estado") == "emitiendo"
        or tarjeta.get("estado") != "emitida"
        or tarjeta.get("codigo_lo_genera_shopify")
        or indice in indices_en_conflicto_gid(tarjetas)
    ):
        return None, None, None, "no_lista"
    if tarjeta.get("enlace_revocado"):
        return lote, tarjeta, None, "revocado"
    if enlace_id_tok and tarjeta.get("enlace_id") and tarjeta["enlace_id"] != enlace_id_tok:
        return lote, tarjeta, None, "revocado"
    if expirado:
        return lote, tarjeta, None, "expirado"
    tienda = ctx.repo.tienda(lote["tienda"]) or {}
    return lote, tarjeta, tienda, "ok"


def _pagina_estado(status: int, titulo: str, mensaje: str) -> dict:
    e = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    body = (
        f'<!doctype html><html lang="es"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="robots" content="noindex,nofollow"><title>{e(titulo)}</title>'
        f'<style>body{{font-family:Inter,system-ui,sans-serif;background:#f1f1f1;color:#303030;display:flex;'
        f'min-height:100vh;align-items:center;justify-content:center;padding:20px;margin:0}}'
        f'main{{max-width:390px;background:#fff;border:1px solid #e3e3e3;border-radius:14px;padding:24px;'
        f'box-shadow:0 1px 0 rgba(26,26,26,.07)}}h1{{margin:0 0 8px;font-size:18px}}p{{margin:0;color:#616161;font-size:14px}}'
        f'</style></head><body><main><h1>{e(titulo)}</h1><p>{e(mensaje)}</p></main></body></html>'
    )
    return html_resp(status, body, HEADERS_PRIVADOS)


def handler(evento, _contexto=None):
    ctx = contexto()
    metodo = (evento.get("requestContext") or {}).get("http", {}).get("method", "GET")
    ruta = evento.get("rawPath", "")
    # Activos de marca por tienda/versión: la referencia NO lleva el token del regalo.
    if metodo == "GET" and (ruta.startswith("/activos/") or ruta.startswith("/demo/activos/")):
        activo_id = (ruta.rsplit("/", 1)[-1] or "").strip()
        return _servir_activo(ctx, activo_id)
    token = ((evento.get("pathParameters") or {}).get("token") or "")[:120]
    es_revelar = metodo == "POST" and ruta.endswith("/revelar")
    es_simulacion = ctx.cfg.entorno == "simulacion"

    lote, tarjeta, tienda, estado = _resolver_tarjeta(ctx, token)
    if estado == "no_existe":
        return json_resp(404, {"error": "Este enlace de tarjeta no es válido."}, HEADERS_PRIVADOS) if es_revelar else _pagina_estado(
            404, "Enlace no válido", "Esta tarjeta no existe o el enlace está incompleto."
        )
    if estado == "no_lista":
        return json_resp(404, {"error": "Esta tarjeta todavía no está lista."}, HEADERS_PRIVADOS) if es_revelar else _pagina_estado(
            404, "Tarjeta no disponible", "Esta tarjeta todavía no está lista."
        )
    if estado == "revocado":
        return json_resp(410, {"error": "Este enlace fue revocado por la tienda."}, HEADERS_PRIVADOS) if es_revelar else _pagina_estado(
            410, "Enlace revocado", "La tienda revocó este enlace de entrega. Si necesitas ayuda, contáctala directamente."
        )
    if estado == "expirado":
        return json_resp(410, {"error": "Este enlace expiró."}, HEADERS_PRIVADOS) if es_revelar else _pagina_estado(
            410, "Enlace expirado", "Este enlace superó su vigencia. Solicita a la tienda confirmación de tu tarjeta."
        )

    llave = ctx.secretos.llave_codigos()
    codigo = codigo_tarjeta(llave, lote["lote_id"], tarjeta["indice"])

    if es_revelar:
        ctx.repo.marcar_tarjeta_revelada(lote["lote_id"], tarjeta["indice"])
        return json_resp(
            200,
            {
                "codigo": codigo,
                "codigo_agrupado": agrupar_codigo(codigo),
                "enmascarado": enmascarar(codigo),
                "ultimos": codigo[-4:],
                "monto": tarjeta["monto"],
                "monto_texto": formato_mxn(tarjeta["monto"]),
                "tienda": tienda.get("nombre") or lote["tienda"],
                "es_simulacion": es_simulacion,
            },
            HEADERS_PRIVADOS,
        )

    e = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    # Diseño inmutable del lote (o derivado legado para lotes antiguos).
    diseno = dismod.diseno_efectivo_lote(lote, tienda)
    paleta = list(diseno.get("paleta") or ["#C84B31", "#C84B31", "#C84B31"])
    base_c, alt_c, accent_c = (paleta + ["#C84B31"] * 3)[:3]
    ink_c = dismod.color_texto_para(base_c)
    nombre_tienda = diseno.get("nombre_visible") or tienda.get("nombre") or lote["tienda"]
    url = tienda.get("url_publica") or f"https://{lote['tienda']}"
    prefijo = "/demo/t/" if ruta.startswith("/demo/t/") else "/t/"
    prefijo_activo = "/demo/activos/" if ruta.startswith("/demo/") else "/activos/"
    logo = diseno.get("logo") or {}
    fondo = diseno.get("fondo") or {}
    logo_legado = str(logo.get("url_legada") or tienda.get("logo_url") or "")
    if logo.get("presente") and logo.get("activo_id"):
        fondo_logo = "#ffffff" if logo.get("base") == "clara" else "#20242a"
        marca_top = (
            f'<span class="store-badge" style="background:{fondo_logo}">'
            f'<img src="{prefijo_activo}{e(logo["activo_id"])}" alt="{e(nombre_tienda)}" '
            f'onerror="this.style.display=\'none\';this.nextElementSibling.style.display=\'inline-flex\'">'
            f'<span class="logo-fallback">{e(nombre_tienda)}</span></span>'
        )
    elif (not es_simulacion) and logo_legado.startswith("https://"):
        marca_top = f'<img src="{e(logo_legado)}" alt="{e(nombre_tienda)}">'
    else:
        marca_top = f'<span class="store-badge">{e(nombre_tienda)}</span>'
    tiene_fondo = bool(fondo.get("presente") and fondo.get("activo_id"))
    estilo_fondo = (
        f"background-image:url('{prefijo_activo}{fondo['activo_id']}');"
        f"background-position:{int(fondo.get('pos_x', 50))}% {int(fondo.get('pos_y', 50))}%;"
        if tiene_fondo else ""
    )
    clases = [f"plantilla-{diseno.get('plantilla', 'orbita')}"]
    clases.append("con-foto" if tiene_fondo else "sin-foto")
    if fondo.get("limpio"):
        clases.append("sin-ornamentos")
    dedicatoria = dismod.limpiar_texto_visible(diseno.get("dedicatoria", ""), dismod.MAX_DEDICATORIA)
    dedicatoria_html = f'<p class="dedicatoria">{e(dedicatoria)}</p>' if dedicatoria else ""
    monograma_src = next((ch for ch in nombre_tienda if ch.isalnum()), "T")
    nombre_dest = tarjeta.get("nombre") or ""
    saludo = f"¡Hola, {e(nombre_dest)}! Recibiste un regalo:" if nombre_dest else "Recibiste un regalo:"
    ruta_revelar = f"{prefijo}{e(token)}/revelar"
    banner_demo = (
        '<div class="demo-pill"><strong>Simulación · Sin cobros ni saldo real.</strong> '
        'Código sintético de ejemplo; no tiene valor monetario ni se canjea en una tienda real.</div>'
        if es_simulacion else ""
    )
    nota_demo = (
        '<p style="margin:8px 0 0;font-size:11.5px;color:#5e4200">'
        'Hasta aquí llega la simulación. En producción con tienda autorizada, este código corresponde '
        'a una tarjeta nativa creada vía <code>giftCardCreate</code> en Shopify.</p>'
        if es_simulacion else ""
    )
    pagina = PAGINA_ENMASCARADA.format(
        tienda=e(nombre_tienda),
        color=e(base_c),
        color_alt=e(alt_c),
        color_accent=e(accent_c),
        color_ink=e(ink_c),
        fuente_css=FUENTES_CSS.get(diseno.get("tipografia", "moderna"), FUENTES_CSS["moderna"]),
        clases_card=e(" ".join(clases)),
        estilo_fondo=e(estilo_fondo),
        ornamento=_ornamento_svg(str(diseno.get("plantilla", "orbita")), accent_c, ink_c),
        monograma=e(monograma_src.upper()),
        dedicatoria_html=dedicatoria_html,
        marca_top=marca_top,
        saludo=saludo,
        monto=e(formato_mxn(tarjeta["monto"])),
        enmascarado=e(enmascarar(codigo)),
        url=e(url),
        url_texto=e(url.removeprefix("https://")),
        ruta_revelar=ruta_revelar,
        banner_demo=banner_demo,
        nota_demo=nota_demo,
    )
    return html_resp(200, pagina, HEADERS_PRIVADOS)
