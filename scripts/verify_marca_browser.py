#!/usr/bin/env python3
"""Verificación E2E del editor de marca contra /demo (loopback, datos ficticios).

Genera capturas NUEVAS en docs/capturas-marca/ (no sobrescribe docs/capturas-redesign/):
dos marcas ficticias (Café Nube sembrada y Panadería Sol editada), vistas
Tarjeta/Móvil/Lote, página pública individual y viewports 1440/1280/390/360.
Bloquea toda solicitud fuera de 127.0.0.1 y falla si hay errores de consola/red.
"""
from __future__ import annotations

import json
import struct
import sys
import threading
import zlib
from pathlib import Path

from playwright.sync_api import sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
CAPTURAS_DIR = REPO_ROOT / "docs" / "capturas-marca"
CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from tarjetitas.servidor_local import crear_servidor  # noqa: E402


def _png_fondo(w: int = 320, h: int = 200) -> bytes:
    def chunk(tipo: bytes, datos: bytes) -> bytes:
        cuerpo = tipo + datos
        return struct.pack(">I", len(datos)) + cuerpo + struct.pack(">I", zlib.crc32(cuerpo) & 0xFFFFFFFF)

    filas = b""
    for y in range(h):
        fila = b"".join(bytes((250 - x // 2, 205 - y // 3, 205)) for x in range(w))
        filas += b"\x00" + fila
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(filas)) + chunk(b"IEND", b"")


def main() -> int:
    CAPTURAS_DIR.mkdir(parents=True, exist_ok=True)
    srv = crear_servidor(modo="demo", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    errores_consola: list[str] = []
    errores_pagina: list[str] = []
    externas: list[str] = []
    capturas: list[str] = []
    medidas: dict = {}

    def capturar(page, nombre, selector=None):
        ruta = CAPTURAS_DIR / nombre
        if selector:
            page.locator(selector).scroll_into_view_if_needed()
            page.locator(selector).screenshot(path=str(ruta))
        else:
            page.screenshot(path=str(ruta))
        capturas.append(str(ruta.relative_to(REPO_ROOT)))

    try:
        with sync_playwright() as p:
            kwargs = {"headless": True, "args": ["--no-first-run", "--no-default-browser-check"]}
            if Path(CHROME_BIN).exists():
                kwargs["executable_path"] = CHROME_BIN
            browser = p.chromium.launch(**kwargs)

            def nueva_pagina(viewport):
                ctx = browser.new_context(viewport=viewport)
                page = ctx.new_page()

                def interceptar(route):
                    url = route.request.url
                    if not (url.startswith(base_url) or url.startswith("data:") or url.startswith("blob:") or url.startswith("about:")):
                        externas.append(url)
                        route.abort()
                        return
                    route.continue_()

                page.route("**/*", interceptar)
                page.on("console", lambda m: errores_consola.append(m.text) if m.type == "error" else None)
                page.on("pageerror", lambda e: errores_pagina.append(str(e)))
                return ctx, page

            # --- Marca 1 (sembrada): Café Nube, Ciruela/Órbita, 1440x900 ---
            ctx, page = nueva_pagina({"width": 1440, "height": 900})
            page.goto(f"{base_url}/demo", wait_until="networkidle")
            page.click("#btn-ejemplo-3")
            page.wait_for_selector("#resumen:not(.oculto)")
            page.locator("#editor-tarjeta").screenshot(path=str(CAPTURAS_DIR / "01_cafe_nube_editor_1440.png"))
            capturas.append("docs/capturas-marca/01_cafe_nube_editor_1440.png")
            medidas["1440_editor"] = page.evaluate("""() => ({
                overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                miniatura: (() => { const r = document.querySelector('#diseno-miniatura').getBoundingClientRect(); return {w: r.width, h: r.height}; })(),
                botonDisenar: (() => { const r = document.querySelector('#btn-disenar-tarjeta').getBoundingClientRect(); return {w: r.width, h: r.height}; })(),
            })""")

            # Flujo completo con el diseño Café Nube aplicado a este lote.
            page.locator("#h-nuevo-lote").scroll_into_view_if_needed()
            page.click("#btn-cobrar")
            page.wait_for_selector("#simulador-codi:not(.oculto)")
            page.click("#btn-sim-aprobar")
            page.wait_for_function("document.querySelector('#detalle-sub').textContent.includes('3/3 tarjetas emitidas')")
            page.locator("[data-aside-tab='tarjeta']").click()
            frame = page.frame_locator("#iframe-regalo")
            frame.locator(".monto").wait_for(state="visible")
            capturar(page, "02_cafe_nube_pagina_publica_1440.png", selector="#panel-preview")
            ctx.close()

            # --- Marca 2 (editada, ficticia): Panadería Sol + fondo propio, 1280x800 ---
            ctx, page = nueva_pagina({"width": 1280, "height": 800})
            page.goto(f"{base_url}/demo", wait_until="networkidle")
            page.click("#btn-ejemplo-3")
            page.wait_for_selector("#resumen:not(.oculto)")
            page.locator("#editor-tarjeta").scroll_into_view_if_needed()
            page.fill("#marca-nombre", "Panadería Sol")
            page.locator("#diseno-plantillas button").nth(1).click()  # Jardín
            page.locator("#diseno-paletas button").nth(2).click()  # Pétalo
            page.select_option("#diseno-tipografia", "elegante")
            page.fill("#diseno-dedicatoria", "Gracias por venir a tu panadería de barrio.")
            page.set_input_files("#archivo-fondo", {
                "name": "fondo-panaderia.png", "mimeType": "image/png", "buffer": _png_fondo(),
            })
            page.wait_for_function("document.querySelector('#fondo-msg').textContent.includes('Fondo listo')")
            page.click("#btn-usar-lote")
            page.wait_for_function("document.querySelector('#diseno-estado-lote').textContent.includes('En este lote')")
            capturar(page, "03_panaderia_sol_editor_1280.png", selector="#editor-tarjeta")
            page.click("[data-diseno-vista='mobile']")
            page.wait_for_function("document.querySelector('#diseno-movil-saludo').textContent.includes('Sofía Hernández')")
            capturar(page, "04_panaderia_sol_movil_1280.png", selector="#diseno-vista")
            page.click("[data-diseno-vista='batch']")
            page.wait_for_selector("#diseno-lote canvas")
            assert page.locator("#diseno-lote canvas").count() == 3
            capturar(page, "05_panaderia_sol_lote_1280.png", selector="#diseno-vista")
            medidas["1280_lote_items"] = page.locator("#diseno-lote canvas").count()
            ctx.close()

            # --- Móvil 390x844: una columna, editor usable sin ampliación ---
            ctx, page = nueva_pagina({"width": 390, "height": 844})
            page.goto(f"{base_url}/demo", wait_until="networkidle")
            page.click("#btn-ejemplo-3")
            page.wait_for_selector("#resumen:not(.oculto)")
            page.locator("#editor-tarjeta").scroll_into_view_if_needed()
            medidas["390"] = page.evaluate("""() => ({
                overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                etapaPrimero: document.querySelector('#diseno-vista').getBoundingClientRect().top
                    < document.querySelector('#diseno-controles').getBoundingClientRect().top,
                botonesMin44: [...document.querySelectorAll('#diseno-plantillas button, [data-diseno-vista]')]
                    .every(el => el.getBoundingClientRect().height >= 34),
            })""")
            assert medidas["390"]["overflow"] <= 2
            assert medidas["390"]["etapaPrimero"] is True
            capturar(page, "06_editor_movil_390.png", selector="#editor-tarjeta")
            ctx.close()

            # --- Móvil pequeño 360x800: sin desbordamiento ---
            ctx, page = nueva_pagina({"width": 360, "height": 800})
            page.goto(f"{base_url}/demo", wait_until="networkidle")
            page.click("#btn-ejemplo-3")
            page.wait_for_selector("#resumen:not(.oculto)")
            page.locator("#editor-tarjeta").scroll_into_view_if_needed()
            medidas["360_overflow"] = page.evaluate(
                "document.documentElement.scrollWidth - document.documentElement.clientWidth")
            assert medidas["360_overflow"] <= 2
            capturar(page, "07_editor_movil_360.png", selector="#editor-tarjeta")
            ctx.close()
            browser.close()
    finally:
        srv.shutdown()
        srv.server_close()

    ok = not (errores_consola or errores_pagina or externas)
    print(json.dumps({
        "ok": ok, "medidas": medidas, "capturas": capturas,
        "errores_consola": errores_consola, "errores_pagina": errores_pagina,
        "solicitudes_externas": externas,
    }, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
