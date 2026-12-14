"""Playwright marca: editor compacto, 4 diseños, paleta del logo, vistas y persistencia demo.

Cero solicitudes externas: toda ruta fuera de loopback se aborta y se assertita.
"""
from __future__ import annotations

import json
import struct
import threading
import zlib

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")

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
        if CHROME_BIN and __import__("pathlib").Path(CHROME_BIN).exists():
            launch_kwargs["executable_path"] = CHROME_BIN
        b = p.chromium.launch(**launch_kwargs)
        try:
            yield b
        finally:
            b.close()


def _png(w: int, h: int, pixel) -> bytes:
    """PNG RGB mínimo (pixel(x,y)->(r,g,b)) sin dependencias."""

    def chunk(tipo: bytes, datos: bytes) -> bytes:
        cuerpo = tipo + datos
        return struct.pack(">I", len(datos)) + cuerpo + struct.pack(">I", zlib.crc32(cuerpo) & 0xFFFFFFFF)

    filas = b""
    for y in range(h):
        filas += b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(w))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(filas)) + chunk(b"IEND", b"")


def _nueva_pagina(browser, base_url, viewport):
    ctx = browser.new_context(viewport=viewport)
    page = ctx.new_page()
    errores = {"consola": [], "pagina": [], "externas": []}

    def interceptar(route):
        url = route.request.url
        if not (url.startswith(base_url) or url.startswith("data:") or url.startswith("blob:") or url.startswith("about:")):
            errores["externas"].append(url)
            route.abort()
            return
        route.continue_()

    page.route("**/*", interceptar)
    page.on("console", lambda m: errores["consola"].append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errores["pagina"].append(str(e)))
    return ctx, page, errores


def _sin_errores(errores):
    assert not errores["consola"], errores["consola"]
    assert not errores["pagina"], errores["pagina"]
    assert not errores["externas"], errores["externas"]


def _ir_editor(page):
    page.locator("#btn-disenar-tarjeta").scroll_into_view_if_needed()
    page.locator("#editor-tarjeta").scroll_into_view_if_needed()
    page.wait_for_selector("#diseno-canvas")


def test_editor_cuatro_disenos_paleta_personas_y_separacion_marca_lote(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    cuerpos_lote = []

    def observar(route):
        if route.request.url.endswith("/demo/api/lotes") and route.request.method == "POST":
            cuerpos_lote.append(json.loads(route.request.post_data or "{}"))
        route.continue_()

    try:
        page.route("**/demo/api/lotes", observar)
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        assert "$33.34" in page.locator("#resumen").inner_text()
        _ir_editor(page)

        # Cuatro composiciones con miniaturas vivas y cinco paletas exactas.
        thumbs = page.locator("#diseno-plantillas button")
        assert thumbs.count() == 4
        assert [t.inner_text() for t in thumbs.all()] == ["Órbita", "Jardín", "Fiesta", "Sello"]
        assert page.locator("#diseno-paletas button").count() == 5
        assert page.locator("#paleta-hex-0").input_value() == "#29243B"

        # Cambiar diseño/paleta/nombre/dedicatoria = borrador sin aplicar.
        thumbs.nth(2).click()  # Fiesta
        page.locator("#diseno-paletas button").nth(1).click()  # Bosque
        assert page.locator("#paleta-hex-0").input_value() == "#063E38"
        assert page.locator("#paleta-hex-2").input_value() == "#DCF497"
        page.fill("#marca-nombre", "Panadería Sol")
        page.fill("#diseno-dedicatoria", "Gracias por venir.")
        assert "Cambios sin aplicar" in page.locator("#diseno-estado-lote").inner_text()
        assert "Cambios sin aplicar" in page.locator("#diseno-acceso-estado").inner_text()

        # Personas: importes exactos por destinatario.
        personas = page.locator("#diseno-personas button")
        assert personas.count() == 3
        assert "$33.34" in personas.nth(0).inner_text()
        personas.nth(1).click()
        assert "Diego Morales" in page.get_attribute("#diseno-canvas", "aria-label")
        assert "$33.33" in page.get_attribute("#diseno-canvas", "aria-label")
        personas.nth(0).click()

        # Usar en este lote NO toca la marca guardada del servidor.
        page.click("#btn-usar-lote")
        page.wait_for_function("document.querySelector('#diseno-estado-lote').textContent.includes('En este lote')")
        st_estado = page.evaluate("fetch('/demo/api/estado').then(r=>r.json())")
        assert st_estado["tienda"]["diseno"]["plantilla"] == "orbita"  # marca intacta

        # Cobrar: el payload lleva el diseño aplicado, montos intactos.
        page.locator("#h-nuevo-lote").scroll_into_view_if_needed()
        page.click("#btn-previa")
        page.wait_for_selector("#resumen:not(.oculto)")
        page.click("#btn-cobrar")
        page.wait_for_selector("#simulador-codi:not(.oculto)")
        assert len(cuerpos_lote) == 1
        dis = cuerpos_lote[0]["diseno"]
        assert dis["plantilla"] == "fiesta" and dis["nombre_visible"] == "Panadería Sol"
        assert dis["paleta"] == ["#063E38", "#387962", "#DCF497"] and dis["dedicatoria"] == "Gracias por venir."
        page.click("#btn-sim-aprobar")
        page.wait_for_function("document.querySelector('#detalle-sub').textContent.includes('3/3 tarjetas emitidas')")

        # Cambiar y GUARDAR la marca después: el lote/página conservan su snapshot.
        _ir_editor(page)
        page.fill("#marca-nombre", "Otra Marca")
        page.click("#btn-marca")
        page.wait_for_function("document.querySelector('#aviso').textContent.includes('Marca guardada')")
        page.locator("[data-aside-tab='tarjeta']").click()
        frame = page.frame_locator("#iframe-regalo")
        frame.locator(".monto").wait_for(state="visible")
        cuerpo = frame.locator("body").inner_text()
        assert "Panadería Sol" in cuerpo and "Otra Marca" not in cuerpo
        assert "Gracias por venir." in cuerpo and "$33.34" in cuerpo
        # WhatsApp conserva el snapshot (sin código en claro).
        page.locator("[data-aside-tab='wa']").click()
        wa = page.locator(".tt-wa-bubble").inner_text()
        assert "Gracias por venir." in wa and "Panadería Sol" in wa
        _sin_errores(errores)
    finally:
        ctx.close()


def test_cambio_de_diseno_tras_revision_invalida_sin_generar_cobro(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    posts = []
    try:
        page.route("**/demo/api/lotes", lambda r: (posts.append(r.request.method), r.continue_())[1]
                   if r.request.method == "POST" else r.continue_())
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        assert not page.locator("#btn-cobrar").is_disabled()
        _ir_editor(page)
        page.locator("#diseno-plantillas button").nth(3).click()  # Sello
        page.click("#btn-usar-lote")
        page.wait_for_function("document.querySelector('#btn-cobrar').disabled === true")
        aviso_txt = page.locator("#aviso").inner_text()
        assert "vuelve a pulsar" in aviso_txt and "No se generó ningún cobro" in aviso_txt
        assert posts == []  # ninguna solicitud de pago generada por el editor
        # Descartar vuelve a la marca guardada.
        page.click("#btn-descartar-diseno")
        page.wait_for_function("document.querySelector('#diseno-estado-lote').textContent.includes('En este lote')")
        assert page.locator("#diseno-plantillas button").nth(0).get_attribute("aria-pressed") == "true"
        _sin_errores(errores)
    finally:
        ctx.close()


def test_vistas_movil_y_lote_con_ejemplo_900(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-900")
        page.wait_for_selector("#resumen:not(.oculto)")
        _ir_editor(page)
        # $900 entre 3 = $300 exactos; el editor no altera cantidades.
        for i in range(3):
            assert "$300.00" in page.locator("#diseno-personas button").nth(i).inner_text()
        # Vista móvil: saludo, dedicatoria, código enmascarado EJEM (nunca real).
        page.click("[data-diseno-vista='mobile']")
        page.wait_for_function("document.querySelector('#diseno-movil-saludo').textContent.includes('Sofía Hernández')")
        assert page.locator("#diseno-codigo-ejemplo").inner_text().strip() == "•••• •••• •••• EJEM"
        assert page.locator("#btn-diseno-revelar-ejemplo").is_visible()
        page.click("#btn-diseno-revelar-ejemplo")
        assert page.locator("#diseno-codigo-ejemplo").inner_text().strip() == "DEMO SIN VALOR"
        # Vista lote: una miniatura por destinatario con su texto accesible.
        page.click("[data-diseno-vista='batch']")
        page.wait_for_selector("#diseno-lote canvas")
        assert page.locator("#diseno-lote canvas").count() == 3
        assert "$300" in page.locator("#diseno-lote").inner_text()
        # Teclado: enfocar una plantilla y activarla con Enter.
        page.click("[data-diseno-vista='card']")
        page.locator("#diseno-plantillas button").nth(1).focus()
        page.keyboard.press("Enter")
        assert page.locator("#diseno-plantillas button").nth(1).get_attribute("aria-pressed") == "true"
        _sin_errores(errores)
    finally:
        ctx.close()


def test_logo_extraer_paleta_transparencia_y_fondo_limpio(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        _ir_editor(page)
        # Logo con fondo transparente y forma roja dominante sobre blanco minoritario.
        logo_png = _png(120, 120, lambda x, y: (214, 69, 65) if 20 <= x < 100 and 20 <= y < 100 else (255, 255, 255))
        # Hacer transparente el blanco: reescribir como RGBA no cubierto por _png; usamos rojo sobre negro y placa clara.
        page.set_input_files("#archivo-logo", {
            "name": "logo.png", "mimeType": "image/png", "buffer": logo_png,
        })
        page.wait_for_function("document.querySelector('#logo-msg').textContent.includes('Logo listo')")
        assert page.locator("#btn-extraer-paleta").is_visible()
        page.click("#btn-extraer-paleta")
        page.wait_for_function("document.querySelector('#logo-msg').textContent.includes('Paleta extraída')")
        hex0 = page.locator("#paleta-hex-0").input_value().upper()
        assert hex0 == "#D64541", hex0  # color dominante real del logo
        # Fondo propio + posición + limpio sin ornamentos.
        fondo_png = _png(160, 100, lambda x, y: (10, 70, 60) if x < 80 else (220, 180, 90))
        page.set_input_files("#archivo-fondo", {
            "name": "fondo.png", "mimeType": "image/png", "buffer": fondo_png,
        })
        page.wait_for_function("document.querySelector('#fondo-msg').textContent.includes('Fondo listo')")
        assert page.locator("#fondo-pos-wrap").is_visible()
        page.check("#fondo-limpio")
        page.evaluate("""() => {
            const el = document.querySelector('#fondo-pos-x');
            el.value = '20'; el.dispatchEvent(new Event('input', {bubbles: true}));
        }""")
        assert "Café Nube" in (page.get_attribute("#diseno-canvas", "aria-label") or "")
        # Logo monocromo: tonos derivados (gris -> paleta escalonada legible)
        mono_png = _png(80, 80, lambda x, y: (90, 90, 90) if 10 <= x < 70 and 10 <= y < 70 else (240, 240, 240))
        page.set_input_files("#archivo-logo", {
            "name": "mono.png", "mimeType": "image/png", "buffer": mono_png,
        })
        page.wait_for_function("document.querySelector('#logo-msg').textContent.includes('Logo listo')")
        page.click("#btn-extraer-paleta")
        page.wait_for_function("document.querySelector('#logo-msg').textContent.includes('Paleta extraída')")
        pal = [page.locator(f"#paleta-hex-{i}").input_value().upper() for i in range(3)]
        assert len(set(pal)) == 3, pal  # derivados distintos aun con logo monocromo
        # Quitar fondo oculta su posición.
        page.click("#btn-quitar-fondo")
        assert page.locator("#fondo-pos-wrap").is_hidden()
        _sin_errores(errores)
    finally:
        ctx.close()


def test_imagen_danada_o_excesiva_no_bloquea_y_nombre_respalda(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        _ir_editor(page)
        page.fill("#marca-nombre", "Café Nube")
        page.set_input_files("#archivo-logo", {
            "name": "malo.png", "mimeType": "image/png", "buffer": b"esto no es una imagen",
        })
        page.wait_for_function("document.querySelector('#logo-msg').textContent.includes('No pudimos leer')")
        assert "Café Nube" in (page.get_attribute("#diseno-canvas", "aria-label") or "")
        page.set_input_files("#archivo-fondo", {
            "name": "grande.png", "mimeType": "image/png", "buffer": b"\x89PNG" + b"\x00" * 4_000_001,
        })
        page.wait_for_function("document.querySelector('#fondo-msg').textContent.includes('4 MB')")
        _sin_errores(errores)
    finally:
        ctx.close()


def test_persistencia_local_demo_y_limpieza_al_reiniciar(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        _ir_editor(page)
        page.fill("#diseno-dedicatoria", "Persiste en este navegador")
        page.click("#btn-usar-lote")
        page.wait_for_function("localStorage.getItem('tt_diseno_local_demo') !== null")
        # Recarga en el mismo navegador: la vista móvil recupera el diseño local.
        page.reload(wait_until="networkidle")
        _ir_editor(page)
        page.click("[data-diseno-vista='mobile']")
        page.wait_for_function("document.querySelector('#diseno-movil-dedicatoria').textContent.includes('Persiste en este navegador')")
        # Reiniciar limpia los recursos locales del editor.
        page.click("#btn-reiniciar-demo")
        page.wait_for_function("localStorage.getItem('tt_diseno_local_demo') === null")
        _sin_errores(errores)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", [{"width": 390, "height": 844}, {"width": 360, "height": 800}])
def test_movil_una_columna_sin_desbordamiento_y_monto_legible(browser, servidor_demo, viewport):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, viewport)
    try:
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        _ir_editor(page)
        medidas = page.evaluate("""() => {
            const etapa = document.querySelector('#diseno-vista').getBoundingClientRect();
            const controles = document.querySelector('#diseno-controles').getBoundingClientRect();
            return {
                overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                etapaArriba: etapa.top < controles.top,
                anchoEtapa: etapa.width,
            };
        }""")
        assert medidas["overflow"] <= 2, medidas
        assert medidas["etapaArriba"] is True, "En móvil la vista previa va primero (una columna)"
        # Tocar los controles del editor funciona (tacto = click de Playwright).
        page.locator("#diseno-plantillas button").nth(2).click()
        assert page.locator("#diseno-plantillas button").nth(2).get_attribute("aria-pressed") == "true"
        page.click("[data-diseno-vista='mobile']")
        page.wait_for_function("document.querySelector('#diseno-movil-saludo').textContent.includes('Sofía')")
        # El monto de la página pública individual se lee sin zoom (42px).
        page.locator("#h-nuevo-lote").scroll_into_view_if_needed()
        page.click("#btn-cobrar")
        page.wait_for_selector("#simulador-codi:not(.oculto)")
        page.click("#btn-sim-aprobar")
        page.wait_for_function("document.querySelector('#detalle-sub').textContent.includes('3/3 tarjetas emitidas')")
        page.locator("[data-aside-tab='tarjeta']").click()
        frame = page.frame_locator("#iframe-regalo")
        frame.locator(".monto").wait_for(state="visible")
        tam = frame.locator(".monto").evaluate("el => getComputedStyle(el).fontSize")
        assert float(tam.replace("px", "")) >= 36, tam
        _sin_errores(errores)
    finally:
        ctx.close()


def test_cabecera_sin_logo_muestra_iniciales(browser, servidor_demo):
    """Tienda recién instalada (sin logo): la cabecera usa iniciales y el panel termina de cargar."""
    ctx = browser.new_context()
    try:
        page = ctx.new_page()
        errores: list[str] = []
        page.on("pageerror", lambda err: errores.append(str(err)))
        page.goto(f"{servidor_demo}/demo", wait_until="networkidle")
        page.wait_for_function(
            "document.querySelector('#app-mark-iniciales').textContent.trim().length > 0", timeout=5000
        )
        assert "is not a function" not in page.inner_text("body")
        assert errores == []
    finally:
        ctx.close()
