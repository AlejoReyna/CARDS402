#!/usr/bin/env python3
"""Verificación E2E completa en navegador real (1440x900, 1280x800, 390x844 y 360x800) contra /demo.

Usa Chrome headless aislado (sin perfil personal), bloquea toda solicitud fuera de 127.0.0.1,
comprueba cero errores de consola/página/red, verifica todos los escenarios del jurado y genera
las 11 capturas requeridas en docs/capturas-redesign/.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
# Permite generar capturas en una carpeta separada sin sobrescribir las previas:
#   TARJETITAS_CAPTURAS_DIR=docs/capturas-marca python scripts/verify_browser.py
CAPTURAS_DIR = Path(os.environ.get("TARJETITAS_CAPTURAS_DIR", REPO_ROOT / "docs" / "capturas-redesign"))
if not CAPTURAS_DIR.is_absolute():
    CAPTURAS_DIR = REPO_ROOT / CAPTURAS_DIR
CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from tarjetitas.servidor_local import crear_servidor  # noqa: E402


def main() -> int:
    CAPTURAS_DIR.mkdir(parents=True, exist_ok=True)
    srv = crear_servidor(modo="demo", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    errores_consola: list[str] = []
    errores_pagina: list[str] = []
    errores_red: list[str] = []
    salidas_externas: list[str] = []
    capturas: list[str] = []
    viewports_ok: dict[str, dict] = {}

    try:
        with sync_playwright() as p:
            launch_kwargs = {"headless": True, "args": ["--no-first-run", "--no-default-browser-check"]}
            if Path(CHROME_BIN).exists():
                launch_kwargs["executable_path"] = CHROME_BIN
            browser = p.chromium.launch(**launch_kwargs)

            def preparar_pagina(viewport: dict[str, int]):
                ctx = browser.new_context(viewport=viewport)
                page = ctx.new_page()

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
                page.on("response", lambda r: errores_red.append(f"{r.status} {r.url}") if r.status >= 400 and not r.url.endswith("/revelar") else None)
                return ctx, page

            def capturar(p_obj, nombre: str, *, full: bool = False, selector: str | None = None):
                ruta = CAPTURAS_DIR / nombre
                if selector:
                    p_obj.locator(selector).scroll_into_view_if_needed()
                    p_obj.locator(selector).screenshot(path=str(ruta))
                else:
                    if full:
                        p_obj.evaluate("window.scrollTo(0, 0)")
                    p_obj.screenshot(path=str(ruta), full_page=full)
                capturas.append(str(ruta.relative_to(REPO_ROOT) if ruta.is_relative_to(REPO_ROOT) else ruta))

            # ---------------- 1) ESCRITORIO 1440x900: INICIO ADMIN SHOPIFY ----------------
            ctx_1440, p1440 = preparar_pagina({"width": 1440, "height": 900})
            p1440.goto(f"{base_url}/demo", wait_until="networkidle")
            assert "Simulación · Sin cobros ni saldo real" in p1440.content()
            assert "Shopify Admin" in p1440.content()
            ov_1440 = p1440.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert ov_1440 <= 2, f"Overflow 1440: {ov_1440}"
            viewports_ok["1440x900"] = {"overflow_px": ov_1440}
            capturar(p1440, "01_admin_shopify_inicio.png", full=False)
            ctx_1440.close()

            # ---------------- 2) LAPTOP 1280x800: RECORRIDO COMPLETO DEL JURADO ----------------
            ctx_1280, page = preparar_pagina({"width": 1280, "height": 800})
            page.goto(f"{base_url}/demo", wait_until="networkidle")
            ov_1280 = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert ov_1280 <= 2, f"Overflow 1280: {ov_1280}"
            viewports_ok["1280x800"] = {"overflow_px": ov_1280}

            # Captura 02: Probar con tres regalos -> reparto exacto + resumen económico
            page.click("#btn-ejemplo-3")
            page.wait_for_selector("#resumen:not(.oculto)")
            resumen_txt = page.locator("#resumen").inner_text()
            assert "$100.00" in resumen_txt and "$45.00" in resumen_txt and "$33.34" in resumen_txt and "$33.33" in resumen_txt
            assert "Simular cobro CoDi de $45.00" in page.locator("#btn-cobrar").inner_text()
            page.evaluate("window.scrollTo(0, 120)")
            capturar(page, "02_reparto_y_tarifa.png", full=False)

            # Activar escenario "1. Falla una tarjeta" y generar cobro CoDi
            page.check("#chk-fallo-demo")
            page.click("#btn-cobrar")
            page.wait_for_selector("#simulador-codi:not(.oculto)")

            # Verificar recarga de página retoma el lote activo
            page.reload(wait_until="networkidle")
            page.wait_for_selector("#simulador-codi:not(.oculto)")

            # Probar escenario "4. Monto incorrecto" -> no emite tarjetas y muestra alerta
            page.click("#btn-sim-monto-malo")
            page.wait_for_selector("#sim-alerta-codi:not(.oculto)")
            assert "no coincide" in page.locator("#sim-alerta-codi").inner_text().lower()

            # Captura 03: Solicitud bancaria CoDi + alerta de monto incorrecto
            page.locator("#simulador-codi").scroll_into_view_if_needed()
            capturar(page, "03_solicitud_bancaria_codi.png", full=False)

            # Aprobar pago CoDi -> pasa por webhook real -> termina en 2/3 fallo_parcial
            page.click("#btn-sim-aprobar")
            page.wait_for_selector("#btn-reintentar:not(.oculto)")
            assert "2/3 tarjetas emitidas" in page.locator("#detalle-sub").inner_text()

            # Captura 04: Procesamiento webhook ("Qué pasa por dentro")
            page.locator("#panel-backend").scroll_into_view_if_needed()
            capturar(page, "04_procesamiento_webhook.png", full=False)

            # Captura 05: Fallo parcial 2/3 con botón "Recuperar tarjeta pendiente"
            page.locator("#detalle").scroll_into_view_if_needed()
            capturar(page, "05_fallo_parcial.png", full=False)

            # Recuperar tarjeta pendiente -> 3/3 emitido con 1 solo cobro
            page.click("#btn-reintentar")
            page.wait_for_function("document.querySelector('#detalle-sub').textContent.includes('3/3 tarjetas emitidas')")
            page.wait_for_selector("#banner-verificado:not(.oculto)")
            assert page.locator("#proof-cobros").inner_text().strip() == "1"
            assert page.locator("#proof-tarjetas").inner_text().strip() == "3"
            assert page.locator("#proof-duplicados").inner_text().strip() == "0"

            # Captura 06: Recuperación completa 3/3
            page.locator("#banner-verificado").scroll_into_view_if_needed()
            capturar(page, "06_recuperacion_completa.png", full=False)

            # Repetir webhook -> idempotencia comprobada
            page.click("#btn-sim-repetir-wh")
            page.wait_for_function("document.querySelector('#proof-titulo').textContent.includes('Idempotencia comprobada')")
            page.locator("#banner-verificado").scroll_into_view_if_needed()
            capturar(page, "07_webhook_duplicado.png", full=False)

            # Captura 08: Vista previa lateral WhatsApp (sin código completo)
            page.locator("[data-aside-tab='wa']").click()
            page.wait_for_selector(".tt-wa-bubble")
            wa_msg = page.locator(".tt-wa-bubble").inner_text()
            assert "/demo/t/" in wa_msg
            page.locator("#detalle").scroll_into_view_if_needed()
            capturar(page, "08_whatsapp_preview.png", full=False)

            # Comprobar también pestaña Correo y CSV enmascarado
            page.locator("[data-aside-tab='correo']").click()
            page.wait_for_selector(".tt-mail-box")
            page.locator("[data-aside-tab='csv']").click()
            page.wait_for_selector(".tt-csv-pre")
            assert "•••• " in page.locator(".tt-csv-pre").inner_text()

            # Captura 09: Tarjeta móvil en el panel lateral + revelación explícita del código
            page.locator("[data-aside-tab='tarjeta']").click()
            page.wait_for_selector("#iframe-regalo")
            frame = page.frame_locator("#iframe-regalo")
            frame.locator("#btn-revelar").wait_for(state="visible")
            assert "••••" in frame.locator("#codigo").inner_text()
            frame.locator("#btn-revelar").click()
            frame.locator("#btn-copiar:not([disabled])").wait_for(state="visible")
            cod_rev = frame.locator("#codigo").inner_text().strip().replace(" ", "")
            assert len(cod_rev) == 16 and cod_rev not in wa_msg
            page.locator("#detalle").scroll_into_view_if_needed()
            capturar(page, "09_tarjeta_movil.png", full=False)

            # Captura 10: Editor de marca/diseño con vista previa en vivo + guardado
            page.fill("#marca-nombre", "Café Nube MX")
            page.locator("#diseno-plantillas button").nth(1).click()  # Jardín
            page.locator("#diseno-paletas button").nth(1).click()  # Bosque
            assert page.locator("#topbar-store-name").inner_text() == "Café Nube MX"
            assert "Café Nube MX" in (page.get_attribute("#diseno-canvas", "aria-label") or "")
            page.click("#btn-marca")
            page.wait_for_function("document.querySelector('#aviso').textContent.includes('Marca guardada')")
            page.locator("#editor-tarjeta").scroll_into_view_if_needed()
            capturar(page, "10_personalizacion.png", full=False)

            # Probar revocación de enlace en tarjeta #3
            page.locator("[data-revocar-row='2']").click()
            page.wait_for_function("document.querySelector('#aviso').textContent.toLowerCase().includes('no cancela')")

            # Probar rechazo bancario en un lote nuevo y verificar reinicio de sesión
            page.click("#btn-ejemplo-3")
            page.wait_for_selector("#resumen:not(.oculto)")
            page.uncheck("#chk-fallo-demo")
            page.click("#btn-cobrar")
            page.wait_for_selector("#simulador-codi:not(.oculto)")
            page.click("#btn-sim-rechazar")
            page.wait_for_function("document.querySelector('#aviso').textContent.includes('rechazada')")
            page.click("#btn-reiniciar-demo")
            page.wait_for_function("document.querySelector('#aviso').textContent.includes('reiniciada')")

            # Navegación básica por teclado
            page.keyboard.press("Tab")
            ctx_1280.close()

            # ---------------- 3) MÓVIL 390x844 ----------------
            ctx_390, mob = preparar_pagina({"width": 390, "height": 844})
            mob.goto(f"{base_url}/demo", wait_until="networkidle")
            mob.click("#btn-ejemplo-3")
            mob.wait_for_selector("#resumen:not(.oculto)")
            ov_390 = mob.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert ov_390 <= 2, f"Overflow 390: {ov_390}"
            viewports_ok["390x844"] = {"overflow_px": ov_390}
            capturar(mob, "11_demo_responsive.png", full=True)
            ctx_390.close()

            # ---------------- 4) MÓVIL PEQUEÑO 360x800 ----------------
            ctx_360, mob360 = preparar_pagina({"width": 360, "height": 800})
            mob360.goto(f"{base_url}/demo", wait_until="networkidle")
            mob360.click("#btn-ejemplo-3")
            mob360.wait_for_selector("#resumen:not(.oculto)")
            ov_360 = mob360.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert ov_360 <= 2, f"Overflow 360: {ov_360}"
            viewports_ok["360x800"] = {"overflow_px": ov_360}
            ctx_360.close()

            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()

    ok = not (errores_consola or errores_pagina or errores_red or salidas_externas)
    resumen = {
        "ok": ok,
        "viewports": viewports_ok,
        "errores_consola": errores_consola,
        "errores_pagina": errores_pagina,
        "errores_red": errores_red,
        "salidas_externas": salidas_externas,
        "total_capturas": len(capturas),
        "capturas": capturas,
    }
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
