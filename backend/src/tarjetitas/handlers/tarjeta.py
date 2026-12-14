"""Lambda `tarjeta`: GET /t/{token} (vista enmascarada) y POST /t/{token}/revelar (revelación explícita).

Confidencialidad:
- GET /t/{token} nunca incluye el código completo en el HTML inicial (seguro ante previsualizaciones de chat).
- Enlaces individuales con caducidad y revocación por tarjeta.
- Encabezados estrictos: Cache-Control: no-store, Referrer-Policy: no-referrer, X-Robots-Tag: noindex, nofollow.
"""
from __future__ import annotations

import html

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
    --tt-bg: #f1f1f1;
    --tt-ink: #303030;
    --tt-muted: #616161;
    --tt-radius: 20px;
    --tt-font: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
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
    background: linear-gradient(145deg, var(--tt-brand) 0%, color-mix(in srgb, var(--tt-brand) 78%, #000) 100%);
    color: #fff;
    padding: 24px 20px 20px;
    box-shadow: 0 18px 34px rgba(26, 26, 26, .20);
  }}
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
    margin: 18px 0 0; background: rgba(0,0,0,.22); border: 1px solid rgba(255,255,255,.16);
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
  .btn-secundario {{ background: rgba(255,255,255,.16); color: #fff; border: 1px solid rgba(255,255,255,.35); }}
  .btn-secundario:hover:not(:disabled) {{ background: rgba(255,255,255,.26); }}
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
  <section class="card" aria-label="Tarjeta de regalo">
    <div class="top">
      <div>{marca_top}</div>
      <span class="tag">Tarjeta de regalo</span>
    </div>
    <p class="saludo">{saludo}</p>
    <div class="monto">{monto} <span>MXN</span></div>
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
    nombre_tienda = tienda.get("nombre") or lote["tienda"]
    url = tienda.get("url_publica") or f"https://{lote['tienda']}"
    if (not es_simulacion) and tienda.get("logo_url", "").startswith("https://"):
        marca_top = f'<img src="{e(tienda["logo_url"])}" alt="{e(nombre_tienda)}">'
    else:
        marca_top = f'<span class="store-badge">{e(nombre_tienda)}</span>'
    nombre_dest = tarjeta.get("nombre") or ""
    saludo = f"¡Hola, {e(nombre_dest)}! Recibiste un regalo:" if nombre_dest else "Recibiste un regalo:"
    prefijo = "/demo/t/" if ruta.startswith("/demo/t/") else "/t/"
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
        color=e(tienda.get("color") or "#C84B31"),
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
