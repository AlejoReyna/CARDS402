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


def _req(port: int, metodo: str, ruta: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(metodo, ruta)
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

    # GET / sirve la Landing Page sin crear cookie de sesión demo
    st, hdrs, body = _req(port, "GET", "/")
    html = body.decode("utf-8")
    assert st == 200
    assert "set-cookie" not in hdrs
    assert "Regala en lote desde Shopify" in html
    assert "con pagos simplificados de" in html
    assert "un solo push CoDi" in html
    assert "write_gift_cards" in html
    assert 'href="/demo"' in html
    assert 'href="/docs"' in html

    # Marca única CARDS402: sin rastro de la marca anterior
    assert "CARDS402" in html
    assert "tarjetitas" not in html.lower()
    assert '<title>CARDS402' in html
    assert 'content="#ffffff"' in html

    # Saldo respaldado ($100.00) y cargo CoDi ($45.00) nunca se suman
    assert "$100.00" in html and "$45.00" in html
    assert "$33.34" in html and "$33.33" in html

    # Lockup vectorial (SVG), nunca braille unicode en un <pre>
    assert 'class="lockup-braille-svg"' in html
    assert "<pre" not in html
    assert "\u2800" not in html

    # Logo de pey en línea con respaldo tipográfico
    assert "docs.pey.mx/img/logo.svg" in html

    # Estructura narrativa solicitada
    for ancla in (
        'id="caso-monetta"',
        'id="confiabilidad"',
        'id="simulador"',
        'id="alta-seguridad"',
        'id="destinatario"',
        'id="docs-cta"',
        'class="comm-sticky"',
        'class="comm-mobile-flow"',
    ):
        assert ancla in html, f"Falta {ancla} en la landing"

    # Sección Caso real: Monetta debajo del hero y antes de la franja económica ($100.00 / $45.00)
    assert "CASO REAL · MONETTA" in html
    assert "Tarjetas de regalo en lote para una boutique Shopify con app Flutter" in html
    assert "Monetta" in html
    pos_hero = html.index('class="hero"')
    pos_monetta = html.index('id="caso-monetta"')
    pos_strip = html.index('class="hero-strip')
    pos_sim = html.index('id="simulador"')
    assert pos_hero < pos_monetta < pos_strip < pos_sim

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

    # GET /docs y las 12 rutas canónicas
    st_d, _, body_d = _req(port, "GET", "/docs")
    assert st_d == 200 and "Índice de documentación" in body_d.decode("utf-8")

    for ruta in RUTAS_DOCS_12:
        st_r, _, _ = _req(port, "GET", ruta)
        assert st_r == 200, f"Falló ruta {ruta}"

    st_404, _, _ = _req(port, "GET", "/docs/no-existe")
    assert st_404 == 404


def test_lambda_publica_sirve_landing_y_docs_sin_sesiones_ddb(ctx, monkeypatch):
    from conftest import evento_http
    from tarjetitas.handlers import app as h_app

    monkeypatch.setenv("DEMO_HABILITADO", "1")

    r_root = h_app.handler(evento_http("GET", "/"))
    assert r_root["statusCode"] == 200
    assert not r_root.get("cookies")
    assert "CARDS402" in r_root["body"] and "Regala en lote desde Shopify" in r_root["body"]
    assert "tarjetitas" not in r_root["body"].lower()

    r_docs = h_app.handler(evento_http("GET", "/docs/arquitectura"))
    assert r_docs["statusCode"] == 200
    assert not r_docs.get("cookies")

    r_css = h_app.handler(evento_http("GET", "/assets/sitio.css"))
    assert r_css["statusCode"] == 200 and "overflow-x: clip" in r_css["body"]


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

                # Caso real: Monetta visible, kicker/h2 presentes y sin romper la barra superior
                monetta_sec = page.locator("#caso-monetta")
                assert monetta_sec.count() == 1
                assert "CASO REAL · MONETTA" in (monetta_sec.locator(".sec-kicker").text_content() or "")
                assert "Monetta" in (monetta_sec.text_content() or "")
                assert monetta_sec.locator("h2").count() == 1
                nav_wrapped = page.evaluate(
                    "() => Array.from(document.querySelectorAll('.nav-links a'))"
                    ".some(a => a.getBoundingClientRect().height > 28)"
                )
                assert not nav_wrapped, "El menú superior se envolvió en dos líneas en 1440px"

                # Reparto exacto en centavos por defecto (3 tarjetas sobre $100)
                assert page.text_content("#led-saldo") == "$100.00 MXN"
                assert page.text_content("#led-fee") == "$45.00 MXN"
                assert page.text_content("#led-codi") == "$45.00 MXN"
                filas = page.text_content("#sim-rows") or ""
                assert "$33.34" in filas and "$33.33" in filas

                # 4 tarjetas sobre $100 -> $25.00 c/u y $60.00 CoDi (nunca $160)
                page.fill("#sim-n", "4")
                assert page.text_content("#led-saldo") == "$100.00 MXN"
                assert page.text_content("#led-codi") == "$60.00 MXN"

                # Lockup vectorial de Shopify y logo de pey alineado al texto
                assert page.locator(".lockup-braille-svg").count() == 1
                assert page.locator(".shopify-word-svg .shop-ch").count() >= 6
                assert page.locator(".pey-inline-logo").count() == 1
                assert not page.is_hidden(".pey-inline-logo")
                assert page.evaluate(
                    "() => { const el = document.querySelector('.pey-inline-logo');"
                    " return el.complete && el.naturalWidth > 0; }"
                )

                # Switcher MCP en teléfono
                page.click(".mcp-tab[data-mcp='grokbot']")
                assert "Grokbot · MCP" in (page.text_content("#phone-mcp-client") or "")
                assert page.get_attribute("#mcp-video-slot", "data-mcp-client") == "grokbot"

                # Doble candado interactivo
                assert "Modo verificación" in (page.text_content("#lock-status-title") or "")
                page.click("#lock-store")
                assert "Dinero real habilitado" in (page.text_content("#lock-status-title") or "")

                # Experiencia móvil /t/{token}
                assert page.is_disabled("#btn-copy-demo")
                page.click("#btn-reveal-demo")
                assert "CNUB-8421-9X3M-7K9Q" in (page.text_content("#phone-code") or "")
                assert not page.is_disabled("#btn-copy-demo")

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
                assert page_m.locator("#caso-monetta").count() == 1
                assert "CASO REAL · MONETTA" in (page_m.locator("#caso-monetta .sec-kicker").text_content() or "")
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
                assert page_d.locator(".docs-nav-item").count() == 12

                # Filtro en vivo
                page_d.fill("#docs-search", "arquitectura")
                assert page_d.locator(".docs-nav-item").count() == 1
                page_d.click(".docs-nav-item[data-doc-path='/docs/arquitectura']")
                assert "/docs/arquitectura" in page_d.url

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
                assert err_cdm == [] and err_pdm == []
            finally:
                ctx_dm.close()
        finally:
            browser.close()
