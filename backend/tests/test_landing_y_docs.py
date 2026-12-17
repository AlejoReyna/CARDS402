"""Pruebas HTTP, Lambda y Playwright para Landing Page (/) y Documentación (/docs)."""
from __future__ import annotations

import http.client
import os
import threading
from pathlib import Path

import pytest

from tarjetitas.servidor_local import crear_servidor

CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

RUTAS_DOCS_12 = [
    "/docs/introduccion",
    "/docs/arquitectura",
    "/docs/instalacion-comercio",
    "/docs/diseno-marca",
    "/docs/mcp/herramientas",
    "/docs/mcp/local",
    "/docs/mcp/puente-monetta",
    "/docs/mcp/aws",
    "/docs/mcp/panel-shopify",
    "/docs/mcp/clientes",
    "/docs/mcp/limites",
    "/docs/evidencias",
]


def _req(port: int, metodo: str, ruta: str, headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(metodo, ruta, headers=headers or {})
    resp = conn.getresponse()
    raw = resp.read()
    hdrs = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return resp.status, hdrs, raw


@pytest.fixture(scope="module")
def servidor_demo_sitio():
    srv = crear_servidor(modo="demo", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield port
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_landing_y_12_rutas_docs(servidor_demo_sitio):
    port = servidor_demo_sitio

    # GET / sirve la Landing Page (bundle CARDS402) sin crear cookie de sesión demo
    st, hdrs, body = _req(port, "GET", "/")
    html = body.decode("utf-8")
    assert st == 200
    assert "set-cookie" not in hdrs
    assert "Regala en lote desde" in html
    assert "con pagos simplificados de" in html
    assert "write_gift_cards" in html
    assert "q1l0zj2lpb.execute-api.us-east-2.amazonaws.com/demo" in html

    # Marca única CARDS402: sin rastro de la marca anterior
    assert "CARDS402" in html
    assert "tarjetitas" not in html.lower()
    assert '<title>CARDS402' in html
    assert 'content="#ffffff"' in html

    # Reparto del ejemplo: saldo $100.00 en $33.34 + $33.33 + $33.33
    assert "$100.00" in html
    assert "$33.34" in html and "$33.33" in html

    # Modelo 0% comisión (tarifa_centavos=0): comisión $0.00 y cargo CoDi == saldo
    assert 'id="led-fee">$0.00 MXN' in html
    assert 'id="led-codi">$100.00 MXN' in html
    assert "Cargo efectivo CoDi vía pey (comisión 0%)" in html
    assert "$45.00" not in html

    # Lockup vectorial (SVG), nunca braille unicode
    assert 'class="lockup-braille-svg"' in html
    assert "\u2800" not in html

    # Hero: descarga del bundle visible y celular solo con Grokbot y Gemini
    trozo_hero = html[html.index('class="hero"'):html.index('id="monetta-caso"')]
    assert 'id="hero-download-bundle"' in trozo_hero
    assert "github.com/AlejoReyna/CARDS402/archive/refs/heads/main.zip" in trozo_hero
    assert 'data-mcp="grokbot"' in trozo_hero
    assert 'data-mcp="gemini"' in trozo_hero
    assert 'data-mcp="chatgpt"' not in trozo_hero

    # Logo de pey en línea con respaldo tipográfico
    assert "docs.pey.mx/img/logo.svg" in html

    # Estructura narrativa del bundle vigente
    for ancla in (
        'id="monetta-caso"',
        'id="demo-mcp"',
        'id="demo-mcp-video"',
        'id="confiabilidad"',
        'id="simulador"',
        'id="configurar-mcp"',
        'id="testimonio-monetta"',
        'id="docs-cta"',
        'class="comm-sticky"',
        'class="comm-mobile-flow"',
    ):
        assert ancla in html, f"Falta {ancla} en la landing"

    # Testimonio de Monetta: Miguel Fuentes con su video
    pos_testimonio = html.index('id="testimonio-monetta"')
    trozo_testimonio = html[pos_testimonio : pos_testimonio + 80000]
    assert "Miguel Fuentes" in trozo_testimonio
    assert "/assets/videos/miguel-monetta.mp4" in trozo_testimonio
    assert "/assets/img/miguel-poster.jpg" in trozo_testimonio

    # #configurar-mcp muestra la URL pública real del MCP (sin placeholder tu-api)
    pos_mcp = html.index('id="configurar-mcp"')
    trozo_mcp = html[pos_mcp : pos_testimonio]
    assert "https://q1l0zj2lpb.execute-api.us-east-2.amazonaws.com/mcp" in trozo_mcp
    assert "https://tu-api.execute-api.us-east-2.amazonaws.com/mcp" not in html

    # Caso Monetta debajo del hero y antes del simulador
    assert "Monetta" in html
    pos_hero = html.index('class="hero"')
    pos_monetta = html.index('id="monetta-caso"')
    pos_sim = html.index('id="simulador"')
    assert pos_hero < pos_monetta < pos_sim

    # #demo-mcp justo debajo de #monetta-caso y antes de #probar, sin kicker verde:
    # video a la izquierda y texto a la derecha
    pos_demo = html.index('id="demo-mcp"')
    pos_probar = html.index('id="probar"')
    assert pos_monetta < pos_demo < pos_probar
    trozo_demo = html[pos_demo:pos_probar]
    assert "kicker" not in trozo_demo.lower()
    assert "/assets/videos/cards402-demo.mp4" in trozo_demo
    assert "/assets/img/cards402-demo-poster.jpg" in trozo_demo
    assert 'id="demo-mcp-video"' in trozo_demo
    assert "Del diseño por voz al cobro CoDi" in trozo_demo
    assert trozo_demo.index("<video") < trozo_demo.index("<h2")

    # Binarios de la landing: imágenes y videos de la lista blanca
    for ruta_binaria, tipo in (
        ("/assets/img/shopify-logo.png", "image/png"),
        ("/assets/img/miguel-poster.jpg", "image/jpeg"),
        ("/assets/img/cards402-demo-poster.jpg", "image/jpeg"),
        *((f"/assets/img/hero-{c}-{i}.jpg", "image/jpeg") for c in ("grok", "gemini") for i in range(1, 5)),
        ("/assets/videos/gemini-setup.mp4", "video/mp4"),
        ("/assets/videos/codex-setup.mp4", "video/mp4"),
        ("/assets/videos/grok-setup.mp4", "video/mp4"),
        ("/assets/videos/miguel-monetta.mp4", "video/mp4"),
    ):
        sta, hdrs_b, raw_b = _req(port, "GET", ruta_binaria)
        assert sta == 200, f"Falló {ruta_binaria}"
        assert hdrs_b.get("content-type") == tipo
        assert hdrs_b.get("cache-control") == "public, max-age=86400"
        assert len(raw_b) > 1000

    # Range en .mp4: 206 Partial Content para seek en Safari/iOS
    st_r, hdrs_r, raw_r = _req(
        port, "GET", "/assets/videos/gemini-setup.mp4", headers={"Range": "bytes=0-1023"}
    )
    assert st_r == 206
    assert len(raw_r) == 1024
    assert hdrs_r.get("accept-ranges") == "bytes"
    assert hdrs_r.get("content-range", "").startswith("bytes 0-1023/")

    # #demo-mcp en local: el MP4 (~35 MiB) también responde Range 206.
    # No se incluye en el loop anterior para no descargar el archivo completo;
    # el recorte a 3 MB propio de Lambda se cubre en test_lambda_*.
    st_rd, hdrs_rd, raw_rd = _req(
        port, "GET", "/assets/videos/cards402-demo.mp4", headers={"Range": "bytes=0-1023"}
    )
    assert st_rd == 206
    assert hdrs_rd.get("content-type") == "video/mp4"
    assert hdrs_rd.get("cache-control") == "public, max-age=86400"
    assert len(raw_rd) == 1024
    assert hdrs_rd.get("accept-ranges") == "bytes"
    assert hdrs_rd.get("content-range", "").startswith("bytes 0-1023/")

    # Fuera de la lista blanca no se sirve nada (ni traversal)
    st_404b, _, _ = _req(port, "GET", "/assets/videos/no-existe.mp4")
    assert st_404b == 404
    st_trav, _, _ = _req(port, "GET", "/assets/%2e%2e/landing.html")
    assert st_trav == 404

    # Assets compartidos
    for asset in ("/assets/sitio.css", "/assets/sitio.js", "/assets/landing.js", "/assets/docs.js"):
        sta, _, raw_a = _req(port, "GET", asset)
        assert sta == 200 and len(raw_a) > 100
        if asset == "/assets/sitio.css":
            css = raw_a.decode("utf-8")
            assert "overflow-x: clip;" in css
            # Paleta Clabe402 Invertido: blanco puro + obsidiana + esmeralda
            assert "color-scheme: light;" in css
            assert "--bg: #ffffff;" in css
            assert "--surface: #fafafa;" in css
            assert "--text: #09090b;" in css
            assert "--emerald: #059669;" in css
            assert "#F8F3F5" not in css and "#9B2C52" not in css and "#251624" not in css
            # Estilos de la portada de docs (docs-portal-hero) servidos con sitio.css
            assert ".docs-portal-hero" in css
            # Hero y guías son vistas separadas (cover vs. guide)
            assert "body.docs-view-guide .docs-portal-hero" in css

    # GET /docs y las 12 rutas canónicas (con portada docs-portal-hero)
    st_d, hdrs_d, body_d = _req(port, "GET", "/docs")
    html_d = body_d.decode("utf-8")
    assert st_d == 200 and "Índice de documentación" in html_d
    assert 'class="docs-view-cover"' in html_d
    assert "docs-portal-hero" in html_d and "Emite tarjetas Shopify" in html_d
    assert "0% comisión" in html_d
    assert "set-cookie" not in hdrs_d

    # docs.js documenta el modelo tarifa_centavos=0 (cargo == saldo, sin comisión)
    _, _, raw_docs_js = _req(port, "GET", "/assets/docs.js")
    js_docs = raw_docs_js.decode("utf-8")
    assert "tarifa_centavos = 0" in js_docs and "0% de comisión" in js_docs

    # Subdominio docs.cards402.xyz: GET / sirve la portada docs.html (no la landing)
    st_sub, hdrs_sub, body_sub = _req(
        port, "GET", "/", headers={"Host": "docs.cards402.xyz"}
    )
    html_sub = body_sub.decode("utf-8")
    assert st_sub == 200
    assert "docs-portal-hero" in html_sub and "Emite tarjetas Shopify" in html_sub
    assert "Regala en lote desde" not in html_sub
    assert "set-cookie" not in hdrs_sub

    # /docs y /docs/* funcionan también bajo el host del subdominio
    st_sub_d, _, _ = _req(port, "GET", "/docs", headers={"Host": "docs.cards402.xyz"})
    assert st_sub_d == 200
    st_sub_a, _, _ = _req(
        port, "GET", "/docs/arquitectura", headers={"Host": "docs.cards402.xyz"}
    )
    assert st_sub_a == 200

    for ruta in RUTAS_DOCS_12:
        st_r, _, _ = _req(port, "GET", ruta)
        assert st_r == 200, f"Falló ruta {ruta}"

    st_404, _, _ = _req(port, "GET", "/docs/no-existe")
    assert st_404 == 404


def test_lambda_publica_sirve_landing_y_docs_sin_sesiones_ddb(ctx, monkeypatch):
    import base64

    from conftest import evento_http
    from tarjetitas.handlers import app as h_app

    monkeypatch.setenv("DEMO_HABILITADO", "1")

    r_root = h_app.handler(evento_http("GET", "/"))
    assert r_root["statusCode"] == 200
    assert not r_root.get("cookies")
    assert "CARDS402" in r_root["body"] and "Regala en lote desde" in r_root["body"]
    assert 'id="configurar-mcp"' in r_root["body"]
    assert 'id="testimonio-monetta"' in r_root["body"] and "Miguel Fuentes" in r_root["body"]
    # #demo-mcp entre #monetta-caso y #probar, con su video y poster
    assert 'id="demo-mcp"' in r_root["body"]
    assert (
        r_root["body"].index('id="monetta-caso"')
        < r_root["body"].index('id="demo-mcp"')
        < r_root["body"].index('id="probar"')
    )
    assert "/assets/videos/cards402-demo.mp4" in r_root["body"]
    assert "/assets/img/cards402-demo-poster.jpg" in r_root["body"]
    assert "tarjetitas" not in r_root["body"].lower()

    r_docs = h_app.handler(evento_http("GET", "/docs/arquitectura"))
    assert r_docs["statusCode"] == 200
    assert not r_docs.get("cookies")

    # Host docs.cards402.xyz: GET / es la portada de docs; /docs/* sigue igual
    r_sub = h_app.handler(
        evento_http("GET", "/", headers={"Host": "docs.cards402.xyz"})
    )
    assert r_sub["statusCode"] == 200
    assert not r_sub.get("cookies")
    assert "docs-portal-hero" in r_sub["body"] and "Emite tarjetas Shopify" in r_sub["body"]
    assert "Regala en lote desde" not in r_sub["body"]

    r_sub_docs = h_app.handler(
        evento_http("GET", "/docs/arquitectura", headers={"Host": "docs.cards402.xyz"})
    )
    assert r_sub_docs["statusCode"] == 200
    assert "Índice de documentación" in r_sub_docs["body"]

    r_css = h_app.handler(evento_http("GET", "/assets/sitio.css"))
    assert r_css["statusCode"] == 200 and "overflow-x: clip" in r_css["body"]

    # Binarios de la lista blanca: base64 + Content-Type + caché pública
    r_png = h_app.handler(evento_http("GET", "/assets/img/shopify-logo.png"))
    assert r_png["statusCode"] == 200
    assert r_png["headers"]["Content-Type"] == "image/png"
    assert r_png["headers"]["Cache-Control"] == "public, max-age=86400"
    assert r_png.get("isBase64Encoded") is True
    assert base64.b64decode(r_png["body"])[:8] == b"\x89PNG\r\n\x1a\n"

    r_mp4 = h_app.handler(evento_http("GET", "/assets/videos/gemini-setup.mp4"))
    assert r_mp4["statusCode"] == 200
    assert r_mp4["headers"]["Content-Type"] == "video/mp4"
    assert r_mp4["headers"]["Accept-Ranges"] == "bytes"
    assert r_mp4.get("isBase64Encoded") is True
    assert len(base64.b64decode(r_mp4["body"])) > 100000

    # Range: 206 con el trozo exacto pedido
    r_rango = h_app.handler(
        evento_http(
            "GET",
            "/assets/videos/gemini-setup.mp4",
            headers={"Range": "bytes=0-1023"},
        )
    )
    assert r_rango["statusCode"] == 206
    assert r_rango["headers"]["Content-Range"].startswith("bytes 0-1023/")
    assert r_rango["headers"]["Accept-Ranges"] == "bytes"
    assert len(base64.b64decode(r_rango["body"])) == 1024

    # #demo-mcp: poster y MP4 nuevos en la lista blanca. El MP4 (~35 MiB)
    # supera el tope de 3 MB de Lambda, así que _respuesta_activo_binario
    # recorta cualquier bloque a MAX_BYTES_LAMBDA_ACTIVO (~4 MB en base64,
    # bajo el límite de respuesta de 6 MB).
    assert h_app.ACTIVOS_BINARIOS["img/cards402-demo-poster.jpg"] == "image/jpeg"
    assert h_app.ACTIVOS_BINARIOS["videos/cards402-demo.mp4"] == "video/mp4"
    assert h_app.MAX_BYTES_LAMBDA_ACTIVO == 3 * 1024 * 1024

    r_poster_demo = h_app.handler(evento_http("GET", "/assets/img/cards402-demo-poster.jpg"))
    assert r_poster_demo["statusCode"] == 200
    assert r_poster_demo["headers"]["Content-Type"] == "image/jpeg"
    assert r_poster_demo["headers"]["Cache-Control"] == "public, max-age=86400"
    assert r_poster_demo.get("isBase64Encoded") is True
    assert base64.b64decode(r_poster_demo["body"])[:3] == b"\xff\xd8\xff"

    # Sin Range, un archivo mayor que el tope se sirve como 206 parcial recortado
    r_demo_sin_rango = h_app.handler(evento_http("GET", "/assets/videos/cards402-demo.mp4"))
    assert r_demo_sin_rango["statusCode"] == 206
    assert r_demo_sin_rango["headers"]["Content-Type"] == "video/mp4"
    assert r_demo_sin_rango["headers"]["Accept-Ranges"] == "bytes"
    assert r_demo_sin_rango.get("isBase64Encoded") is True
    assert r_demo_sin_rango["headers"]["Content-Range"].startswith(
        f"bytes 0-{h_app.MAX_BYTES_LAMBDA_ACTIVO - 1}/"
    )
    assert len(base64.b64decode(r_demo_sin_rango["body"])) == h_app.MAX_BYTES_LAMBDA_ACTIVO

    # Range sobredimensionado: también se recorta a 3 MB desde el inicio pedido
    r_demo_rango_grande = h_app.handler(
        evento_http(
            "GET",
            "/assets/videos/cards402-demo.mp4",
            headers={"Range": "bytes=0-99999999"},
        )
    )
    assert r_demo_rango_grande["statusCode"] == 206
    assert r_demo_rango_grande["headers"]["Content-Range"].startswith(
        f"bytes 0-{h_app.MAX_BYTES_LAMBDA_ACTIVO - 1}/"
    )
    assert len(base64.b64decode(r_demo_rango_grande["body"])) == h_app.MAX_BYTES_LAMBDA_ACTIVO

    # Range pequeño en el MP4 nuevo: trozo exacto, sin recorte
    r_demo_rango = h_app.handler(
        evento_http(
            "GET",
            "/assets/videos/cards402-demo.mp4",
            headers={"Range": "bytes=0-1023"},
        )
    )
    assert r_demo_rango["statusCode"] == 206
    assert r_demo_rango["headers"]["Content-Range"].startswith("bytes 0-1023/")
    assert r_demo_rango["headers"]["Accept-Ranges"] == "bytes"
    assert len(base64.b64decode(r_demo_rango["body"])) == 1024

    # Fuera de la lista blanca (y traversal) no se sirve nada
    r_404 = h_app.handler(evento_http("GET", "/assets/videos/no-existe.mp4"))
    assert r_404["statusCode"] == 404
    r_trav = h_app.handler(evento_http("GET", "/assets/%2e%2e/landing.html"))
    assert r_trav["statusCode"] == 404


def test_modo_staging_bloquea_landing_y_docs(monkeypatch):
    monkeypatch.setenv("TARJETITAS_ENTORNO", "staging")
    monkeypatch.setenv("STAGING_SOLO_LECTURA", "1")
    monkeypatch.setenv("OPERACION_REAL_HABILITADA", "0")
    monkeypatch.setenv("TIENDAS_AUTORIZADAS", "monetta-staging.myshopify.com")
    srv = crear_servidor(modo="staging", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        assert _req(port, "GET", "/")[0] == 404
        assert _req(port, "GET", "/docs")[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def _importar_playwright():
    try:
        from playwright import sync_api as playwright_sync
        return playwright_sync
    except ImportError as exc:
        if os.environ.get("EXIGIR_PLAYWRIGHT", "0").strip() == "1":
            pytest.fail(f"Playwright requerido pero ausente: {exc}")
        pytest.skip(f"Playwright ausente: {exc}")


def _abrir_pagina_offline(browser, base_url: str, viewport: dict[str, int]):
    ctx = browser.new_context(viewport=viewport)
    page = ctx.new_page()
    errores_consola: list[str] = []
    errores_pagina: list[str] = []

    def interceptar(route):
        url = route.request.url
        if url.startswith(base_url) or url.startswith("data:") or url.startswith("blob:") or url.startswith("about:"):
            route.continue_()
            return
        if "fonts.googleapis.com" in url or "fonts.gstatic.com" in url:
            route.fulfill(status=200, content_type="text/css", body="")
            return
        if "docs.pey.mx" in url:
            # Logo de pey: se sirve un SVG local equivalente para navegar sin red externa.
            route.fulfill(
                status=200,
                content_type="image/svg+xml",
                body='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 24"><text x="0" y="18" font-size="18" fill="#09090b">pey</text></svg>',
            )
            return
        route.abort()

    page.route("**/*", interceptar)
    page.on("console", lambda m: errores_consola.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda err: errores_pagina.append(str(err)))
    return ctx, page, errores_consola, errores_pagina


def test_playwright_landing_y_docs_escritorio_y_movil(servidor_demo_sitio):
    pw_mod = _importar_playwright()
    base_url = f"http://127.0.0.1:{servidor_demo_sitio}"

    with pw_mod.sync_playwright() as p:
        launch_kwargs = {"headless": True, "args": ["--no-first-run", "--no-default-browser-check"]}
        if Path(CHROME_BIN).exists():
            launch_kwargs["executable_path"] = CHROME_BIN
        browser = p.chromium.launch(**launch_kwargs)
        try:
            # 1. Landing Page en escritorio (1440x950)
            ctx, page, err_c, err_p = _abrir_pagina_offline(browser, base_url, {"width": 1440, "height": 950})
            try:
                page.goto(f"{base_url}/", wait_until="networkidle")
                overflow = page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                assert not overflow, "Desbordamiento horizontal en / escritorio"
                overflow_x = page.evaluate("() => getComputedStyle(document.body).overflowX")
                assert overflow_x == "clip"
                sticky_pos = page.evaluate("() => getComputedStyle(document.querySelector('.comm-sticky')).position")
                assert sticky_pos == "sticky"

                # Caso real: Monetta visible y sin romper la barra superior
                monetta_sec = page.locator("#monetta-caso")
                assert monetta_sec.count() == 1
                assert "Monetta" in (monetta_sec.text_content() or "")
                assert monetta_sec.locator("h2").count() >= 1
                nav_wrapped = page.evaluate(
                    "() => Array.from(document.querySelectorAll('.nav-links a'))"
                    ".some(a => a.getBoundingClientRect().height > 28)"
                )
                assert not nav_wrapped, "El menú superior se envolvió en dos líneas en 1440px"

                # Reparto exacto en centavos por defecto (3 tarjetas sobre $100)
                # Modelo 0%: comisión $0.00 y cargo CoDi == saldo regalado ($100.00)
                assert page.text_content("#led-saldo") == "$100.00 MXN"
                assert page.text_content("#led-fee") == "$0.00 MXN"
                assert page.text_content("#led-codi") == "$100.00 MXN"
                filas = page.text_content("#sim-rows") or ""
                assert "$33.34" in filas and "$33.33" in filas

                # 4 tarjetas sobre $100 -> $25.00 c/u, comisión sigue en $0.00
                page.fill("#sim-n", "4")
                assert page.text_content("#led-saldo") == "$100.00 MXN"
                assert page.text_content("#led-fee") == "$0.00 MXN"
                assert page.text_content("#led-codi") == "$100.00 MXN"
                assert "$25.00" in (page.text_content("#sim-rows") or "")

                # Lockup vectorial, logo de Shopify (asset servido) y logo de pey
                assert page.locator(".lockup-braille-svg").count() == 1
                assert page.locator(".shopify-inline-logo").count() >= 1
                assert page.evaluate(
                    "() => { const el = document.querySelector('.shopify-inline-logo');"
                    " return el && el.complete && el.naturalWidth > 0; }"
                )
                assert page.locator(".pey-inline-logo").count() >= 1
                assert not page.is_hidden(".pey-inline-logo")

                # Switcher MCP en teléfono (hero)
                page.click(".mcp-tab[data-mcp='grokbot']")
                assert "Grokbot · MCP" in (page.text_content("#phone-mcp-client") or "")
                assert "Grokbot" in (page.text_content("#mcp-video-slot") or "")

                # #configurar-mcp: cambiar de asistente actualiza URL real y video
                page.click(".mcp-setup-tab[data-mcp-client='codex']")
                assert (
                    page.text_content("#mcp-setup-url-text") or ""
                ).strip() == "https://q1l0zj2lpb.execute-api.us-east-2.amazonaws.com/mcp"
                assert "codex-setup.mp4" in (page.get_attribute("#mcp-setup-video", "src") or "")

                # #testimonio-monetta: Miguel Fuentes con video y poster servidos
                assert page.locator("#testimonio-monetta").count() == 1
                assert "Miguel Fuentes" in (page.locator("#testimonio-monetta").text_content() or "")
                assert "miguel-monetta.mp4" in (page.get_attribute("#owner-video-el", "src") or "")
                assert "miguel-poster.jpg" in (page.get_attribute("#owner-video-el", "poster") or "")

                # #demo-mcp: video a la izquierda, texto a la derecha y sin kicker
                demo_sec = page.locator("#demo-mcp")
                assert demo_sec.count() == 1
                assert "Del diseño por voz al cobro CoDi" in (demo_sec.text_content() or "")
                assert demo_sec.locator(".sec-kicker").count() == 0
                assert "cards402-demo.mp4" in (page.get_attribute("#demo-mcp-video", "src") or "")
                assert "cards402-demo-poster.jpg" in (page.get_attribute("#demo-mcp-video", "poster") or "")

                # Abanico 3D click-to-front
                page.click(".fan-card.left")
                assert "is-front" in (page.get_attribute(".fan-card.left", "class") or "")

                assert err_c == [] and err_p == []
            finally:
                ctx.close()

            # 2. Landing Page en móvil (390x844)
            ctx_m, page_m, err_cm, err_pm = _abrir_pagina_offline(browser, base_url, {"width": 390, "height": 844})
            try:
                page_m.goto(f"{base_url}/", wait_until="networkidle")
                overflow_m = page_m.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                assert not overflow_m, "Desbordamiento horizontal en / móvil"
                assert page_m.locator("#monetta-caso").count() == 1
                assert page_m.locator("#demo-mcp").count() == 1
                assert "cards402-demo.mp4" in (page_m.get_attribute("#demo-mcp-video", "src") or "")
                assert page_m.locator("#testimonio-monetta").count() == 1
                assert "Miguel Fuentes" in (page_m.locator("#testimonio-monetta").text_content() or "")
                svg_hidden = page_m.evaluate("() => getComputedStyle(document.querySelector('.comm-svg-wrap')).display === 'none'")
                mobile_shown = page_m.evaluate("() => getComputedStyle(document.querySelector('.comm-mobile-flow')).display !== 'none'")
                assert svg_hidden and mobile_shown
                assert err_cm == [] and err_pm == []
            finally:
                ctx_m.close()

            # 3. Documentación (/docs) en escritorio (1280x800)
            ctx_d, page_d, err_cd, err_pd = _abrir_pagina_offline(browser, base_url, {"width": 1280, "height": 800})
            try:
                page_d.goto(f"{base_url}/docs", wait_until="networkidle")
                # Portada de documentación (docs.cards402.xyz): hero + escenario MCP
                assert page_d.get_attribute("body", "class") == "docs-view-cover"
                assert page_d.locator(".docs-portal-hero").count() == 1
                assert page_d.locator(".docs-portal-hero").is_visible()
                assert "Emite tarjetas Shopify" in (page_d.locator(".docs-portal-title").text_content() or "")
                assert "0% comisión" in (page_d.locator(".docs-portal-sub").text_content() or "")
                assert page_d.locator("#cpc-view-ok").is_visible()
                page_d.click(".docs-cpc-tab[data-cpc-tab='oauth']")
                assert page_d.locator("#cpc-view-oauth").is_visible()
                assert page_d.locator("#cpc-view-ok").is_hidden()

                assert page_d.locator(".docs-nav-item").count() == 12

                # Filtro en vivo
                page_d.fill("#docs-search", "arquitectura")
                assert page_d.locator(".docs-nav-item").count() == 1
                page_d.click(".docs-nav-item[data-doc-path='/docs/arquitectura']")
                assert "/docs/arquitectura" in page_d.url
                # Vista separada: al abrir una guía el hero se oculta y el
                # workspace aterriza bajo el header (no de vuelta en la portada)
                assert page_d.locator(".docs-portal-hero").is_hidden()
                assert page_d.get_attribute("body", "class") == "docs-view-guide"
                ws_top = page_d.evaluate(
                    "() => document.getElementById('docs-workspace').getBoundingClientRect().top"
                )
                assert ws_top <= 65

                # Inspector de 15 nodos
                assert page_d.locator("#arch-pills .arch-pill").count() == 15
                assert page_d.locator("#arch-svg .arch-node").count() == 15
                page_d.click("#arch-pills .arch-pill[data-node='n11']")
                assert "Lambda Emisor" in (page_d.text_content("#arch-inspector") or "")

                # Guías de clientes MCP
                page_d.fill("#docs-search", "")
                page_d.click(".docs-nav-item[data-doc-path='/docs/mcp/clientes']")
                page_d.click(".client-tab[data-client='chatgpt']")
                assert "?token=TOKEN_DE_LA_TIENDA" in (page_d.text_content("#client-panel") or "")

                overflow_d = page_d.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                assert not overflow_d
                assert err_cd == [] and err_pd == []
            finally:
                ctx_d.close()

            # 4. Documentación (/docs/arquitectura) en móvil (390x844)
            ctx_dm, page_dm, err_cdm, err_pdm = _abrir_pagina_offline(browser, base_url, {"width": 390, "height": 844})
            try:
                page_dm.goto(f"{base_url}/docs/arquitectura", wait_until="networkidle")
                overflow_dm = page_dm.evaluate("() => document.documentElement.scrollWidth > window.innerWidth")
                assert not overflow_dm, "Desbordamiento horizontal en /docs/arquitectura móvil"
                # Deep link a una guía: nace en vista guía (sin hero empujando el contenido)
                assert page_dm.locator(".docs-portal-hero").is_hidden()
                assert page_dm.get_attribute("body", "class") == "docs-view-guide"
                assert err_cdm == [] and err_pdm == []
            finally:
                ctx_dm.close()
        finally:
            browser.close()
