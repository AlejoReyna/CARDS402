"""Pruebas Playwright Fase C1: vista previa retrasada, caché CSV, desbordamiento móvil y reinicio demo."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

try:
    from playwright import sync_api as playwright_sync
except ImportError as exc:
    if os.environ.get("EXIGIR_PLAYWRIGHT", "1").strip() == "1":
        pytest.fail(
            "Playwright no está instalado en este entorno; instala `playwright` para ejecutar la verificación "
            "completa de navegador (o fija EXIGIR_PLAYWRIGHT=0 explícitamente)."
        )
    pytest.skip(f"Playwright ausente: {exc}", allow_module_level=True)

from tarjetitas.servidor_local import crear_servidor

CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


@pytest.fixture(scope="module")
def servidor_demo():
    srv = crear_servidor(modo="demo", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture(scope="module")
def browser():
    with playwright_sync.sync_playwright() as p:
        launch_kwargs = {"headless": True, "args": ["--no-first-run", "--no-default-browser-check"]}
        if Path(CHROME_BIN).exists():
            launch_kwargs["executable_path"] = CHROME_BIN
        b = p.chromium.launch(**launch_kwargs)
        try:
            yield b
        finally:
            b.close()


def _nueva_pagina(browser, base_url: str, viewport: dict[str, int]):
    ctx = browser.new_context(viewport=viewport)
    page = ctx.new_page()
    errores_consola: list[str] = []
    errores_pagina: list[str] = []
    salidas_externas: list[str] = []

    def interceptar(route):
        url = route.request.url
        if not (url.startswith(base_url) or url.startswith("data:") or url.startswith("blob:") or url.startswith("about:")):
            salidas_externas.append(url)
            route.abort()
            return
        route.continue_()

    page.route("**/*", interceptar)
    page.on("console", lambda m: errores_consola.append(f"[{m.type}] {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda err: errores_pagina.append(str(err)))
    return ctx, page, errores_consola, errores_pagina, salidas_externas


def test_browser_c1_respuesta_retrasada_vista_previa_descartada_y_cotizacion_vinculada(browser, servidor_demo):
    """Reproduce P0 UI: respuesta retrasada de vista previa nunca habilita un cobro obsoleto."""
    ctx, page, err_c, err_p, externas = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")

        cuerpos_lote: list[dict] = []
        headers_lote: list[dict] = []

        def observar_lote(route):
            if route.request.url.endswith("/demo/api/lotes") and route.request.method == "POST":
                cuerpos_lote.append(json.loads(route.request.post_data or "{}"))
                headers_lote.append(dict(route.request.headers))
            route.continue_()

        page.route("**/demo/api/lotes", observar_lote)

        # Retrasar únicamente la primera llamada a /demo/api/vista-previa mediante promesa en navegador
        page.evaluate("""() => {
            const origFetch = window.fetch.bind(window);
            let retenida = false;
            window.__previaInterceptada = false;
            window.__liberarPrevia = null;
            window.fetch = async (input, init) => {
                const url = typeof input === "string" ? input : (input && input.url) || "";
                const res = await origFetch(input, init);
                if (!retenida && url.includes("/api/vista-previa")) {
                    retenida = true;
                    window.__previaInterceptada = true;
                    await new Promise((resolve) => { window.__liberarPrevia = resolve; });
                }
                return res;
            };
        }""")

        # 1) Rellenar 3 tarjetas ($100 de saldo) y lanzar vista previa que quedará retenida
        page.fill("#n", "3")
        page.fill("#total", "100")
        page.fill("#telefono", "8112345678")
        page.fill("#destinatarios", "Ana, 8112345678\nLuis, 5587654321\nSofía, 3311223344")
        page.click("#btn-previa")
        page.wait_for_function("() => window.__previaInterceptada === true")

        # 2) Mientras está en vuelo la respuesta, el comercio edita el formulario a 1 tarjeta
        page.fill("#n", "1")
        page.fill("#destinatarios", "Ana, 8112345678")

        # 3) Liberar la respuesta antigua de la vista previa
        page.evaluate("() => window.__liberarPrevia && window.__liberarPrevia()")
        page.wait_for_timeout(300)

        # La respuesta antigua DEBE descartarse y #btn-cobrar permanecer deshabilitado
        assert page.locator("#btn-cobrar").is_disabled()
        assert "$0.01" not in page.locator("#btn-cobrar").inner_text()

        # 4) Nueva vista previa para 1 tarjeta ($100 de saldo, cobro fijo $0.01) y autorización vinculada
        page.click("#btn-previa")
        page.wait_for_selector("#resumen:not(.oculto)")
        assert not page.locator("#btn-cobrar").is_disabled()
        assert "$0.01" in page.locator("#btn-cobrar").inner_text()

        page.click("#btn-cobrar")
        page.wait_for_selector("#simulador-codi:not(.oculto)")
        assert len(cuerpos_lote) == 1
        assert cuerpos_lote[0]["n"] == 1
        assert cuerpos_lote[0].get("cotizacion_token"), "El cliente debe enviar cotizacion_token firmado"
        assert headers_lote[0].get("idempotency-key"), "El cliente debe enviar Idempotency-Key"
        assert not err_c and not err_p and not externas
    finally:
        ctx.close()


def test_browser_c1_csv_actualizado_tras_recuperacion_sin_enlaces_y_reinicio_deshabilita_webhook(browser, servidor_demo):
    """Verifica P1: CSV se actualiza tras recuperación 2/3 -> 3/3, no expone /t/, y reiniciar deshabilita repetir WH."""
    ctx, page, err_c, err_p, externas = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        page.check("#chk-fallo-demo")
        page.click("#btn-cobrar")
        page.wait_for_selector("#simulador-codi:not(.oculto)")
        page.click("#btn-sim-aprobar")
        page.wait_for_selector("#btn-reintentar:not(.oculto)")

        # Abrir pestaña CSV con 2/3 emitidas
        page.click("[data-aside-tab='csv']")
        page.wait_for_function("() => (document.querySelector('#aside-contenido .tt-csv-pre')?.textContent || '').includes('emitida')")
        csv_antes = page.locator("#aside-contenido .tt-csv-pre").inner_text()
        assert csv_antes.count(",emitida,") == 2
        assert "/t/" not in csv_antes

        # Recuperar tarjeta pendiente 2/3 -> 3/3
        page.click("#btn-reintentar")
        page.wait_for_function("() => (document.querySelector('#detalle-badge')?.textContent || '').includes('Emitido')")

        # Volver a consultar pestaña CSV: debe reflejar las 3 tarjetas emitidas (caché invalidada)
        page.click("[data-aside-tab='csv']")
        page.wait_for_function(
            "() => ((document.querySelector('#aside-contenido .tt-csv-pre')?.textContent || '').match(/,emitida,/g) || []).length === 3"
        )
        csv_despues = page.locator("#aside-contenido .tt-csv-pre").inner_text()
        assert csv_despues.count(",emitida,") == 3
        assert "/t/" not in csv_despues

        # Reiniciar demo debe deshabilitar #btn-sim-repetir-wh
        page.click("#btn-reiniciar-demo")
        page.wait_for_timeout(300)
        assert page.locator("#btn-sim-repetir-wh").is_disabled()
        assert not err_c and not err_p and not externas
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", [{"width": 390, "height": 844}, {"width": 360, "height": 800}])
def test_browser_c1_movil_sin_desbordamiento_al_abrir_csv(browser, servidor_demo, viewport):
    """Verifica P1 móvil: al abrir pestaña CSV, el panel lateral y pestaña Tarjeta caben dentro del viewport."""
    ctx, page, err_c, err_p, externas = _nueva_pagina(browser, servidor_demo, viewport)
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        page.click("#btn-cobrar")
        page.wait_for_selector("#simulador-codi:not(.oculto)")
        page.click("#btn-sim-aprobar")
        page.wait_for_function("() => (document.querySelector('#detalle-badge')?.textContent || '').includes('Emitido')")

        page.click("[data-aside-tab='csv']")
        page.wait_for_function("() => (document.querySelector('#aside-contenido .tt-csv-pre')?.textContent || '').includes('emitida')")

        medidas = page.evaluate("""() => {
            const vw = window.innerWidth;
            const docOv = document.documentElement.scrollWidth - document.documentElement.clientWidth;
            const aside = document.querySelector('.tt-preview-aside');
            const tabTarjeta = document.querySelector('[data-aside-tab="tarjeta"]');
            const tabCsv = document.querySelector('[data-aside-tab="csv"]');
            return {
                vw,
                docOv,
                asideWidth: aside ? aside.getBoundingClientRect().width : 0,
                asideRight: aside ? aside.getBoundingClientRect().right : 0,
                tabTarjetaRight: tabTarjeta ? tabTarjeta.getBoundingClientRect().right : 0,
                tabCsvRight: tabCsv ? tabCsv.getBoundingClientRect().right : 0,
            };
        }""")
        assert medidas["docOv"] <= 2, f"Desbordamiento documento en {viewport}: {medidas}"
        assert medidas["asideWidth"] <= viewport["width"] + 2, f"Panel lateral desbordado en {viewport}: {medidas}"
        assert medidas["tabTarjetaRight"] <= viewport["width"] + 2, f"Pestaña Tarjeta fuera de viewport en {viewport}: {medidas}"
        assert medidas["tabCsvRight"] <= viewport["width"] + 2, f"Pestaña CSV fuera de viewport en {viewport}: {medidas}"
        assert not err_c and not err_p and not externas
    finally:
        ctx.close()
