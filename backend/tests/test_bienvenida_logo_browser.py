"""Playwright: paso de bienvenida para poner el logo de la tienda al abrir la app.

Corre sobre la demo local (Café Nube, recién instalada y sin logo). Cero solicitudes
externas. En la demo la imagen nunca sale del navegador: se guarda en localStorage.
"""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from test_diseno_browser import (  # noqa: F401  (fixtures compartidas)
    _ir_editor,
    _nueva_pagina,
    _png,
    _sin_errores,
    browser,
    servidor_demo,
)

LOGO_KEY = "tt_marca_logo_demo"
VISIBLE = "!document.querySelector('#bienvenida-logo').classList.contains('oculto')"
OCULTA = "document.querySelector('#bienvenida-logo').classList.contains('oculto')"


def _logo_png() -> bytes:
    # Círculo rojo sobre blanco: un logo reconocible y con color dominante.
    return _png(96, 96, lambda x, y: (214, 69, 65) if (x - 48) ** 2 + (y - 48) ** 2 < 1600 else (255, 255, 255))


def _abrir(page, base):
    page.goto(f"{base}/demo", wait_until="networkidle")
    page.wait_for_function("document.querySelector('#app-mark-iniciales').textContent.trim().length > 0")


def _subir_en_bienvenida(page, datos: bytes, nombre="logo.png", tipo="image/png"):
    page.set_input_files("#bienvenida-archivo", {"name": nombre, "mimeType": tipo, "buffer": datos})


def test_bienvenida_guardar_logo_lo_muestra_en_cabecera_y_tarjeta_y_persiste(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        _abrir(page, servidor_demo)
        # Primera vez: tienda sin logo -> aparece el paso de bienvenida.
        page.wait_for_function(VISIBLE)
        assert "logo" in page.locator("#h-bienvenida").inner_text().lower()
        assert page.locator("#btn-bienvenida-guardar").is_disabled()
        assert page.locator("#app-mark-logo").is_hidden()
        assert "todavía sin logo" in (page.get_attribute("#bienvenida-canvas", "aria-label") or "")
        antes = page.evaluate("document.querySelector('#bienvenida-canvas').toDataURL()")

        # Sube el logo: la tarjeta de ejemplo se redibuja con él antes de guardar.
        _subir_en_bienvenida(page, _logo_png())
        page.wait_for_function("document.querySelector('#bienvenida-msg').textContent.includes('Así se verá tu logo')")
        assert page.locator("#btn-bienvenida-guardar").is_enabled()
        assert "con tu logo" in (page.get_attribute("#bienvenida-canvas", "aria-label") or "")
        despues = page.evaluate("document.querySelector('#bienvenida-canvas').toDataURL()")
        assert despues != antes
        assert page.locator("#btn-bienvenida-subir").inner_text().strip() == "Elegir otra imagen"
        # Sin guardar todavía, nada persiste.
        assert page.evaluate(f"localStorage.getItem('{LOGO_KEY}')") is None

        page.click("#btn-bienvenida-guardar")
        page.wait_for_function(OCULTA)
        page.wait_for_function(f"localStorage.getItem('{LOGO_KEY}') !== null")

        # 1) Cabecera del panel.
        page.wait_for_function("!document.querySelector('#app-mark-logo').classList.contains('oculto')")
        assert (page.get_attribute("#app-mark-logo", "src") or "").startswith("data:image/png")
        # 2) Vista previa de la tarjeta en el editor: el logo quedó cargado.
        _ir_editor(page)
        assert page.evaluate("document.querySelector('#btn-quitar-logo').hidden === false")

        # Recarga: el logo sigue en la cabecera y en el editor; la bienvenida no vuelve.
        page.reload(wait_until="networkidle")
        page.wait_for_function("!document.querySelector('#app-mark-logo').classList.contains('oculto')")
        assert page.locator("#bienvenida-logo").is_hidden()
        _ir_editor(page)
        page.wait_for_function("document.querySelector('#btn-quitar-logo').hidden === false")
        _sin_errores(errores)
    finally:
        ctx.close()


def test_bienvenida_despues_la_pospone_en_la_sesion(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        _abrir(page, servidor_demo)
        page.wait_for_function(VISIBLE)
        page.click("#btn-bienvenida-despues")
        page.wait_for_function(OCULTA)
        page.wait_for_function("document.querySelector('#aviso').textContent.includes('Diseñar tarjeta')")
        # No se guardó nada y la cabecera sigue con iniciales.
        assert page.evaluate(f"localStorage.getItem('{LOGO_KEY}')") is None
        assert page.locator("#app-mark-logo").is_hidden()
        # Recargar en la misma sesión no la vuelve a mostrar.
        page.reload(wait_until="networkidle")
        page.wait_for_function("document.querySelector('#app-mark-iniciales').textContent.trim().length > 0")
        assert page.locator("#bienvenida-logo").is_hidden()
        # Reiniciar la demo la vuelve a ofrecer (tienda otra vez sin logo).
        page.click("#btn-reiniciar-demo")
        page.wait_for_function(VISIBLE)
        _sin_errores(errores)
    finally:
        ctx.close()


def test_bienvenida_rechaza_imagen_invalida_sin_bloquear(browser, servidor_demo):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, {"width": 1280, "height": 800})
    try:
        _abrir(page, servidor_demo)
        page.wait_for_function(VISIBLE)
        # Formato no admitido (misma validación que «Diseñar tarjeta»).
        _subir_en_bienvenida(page, b"<svg></svg>", nombre="logo.svg", tipo="image/svg+xml")
        page.wait_for_function("document.querySelector('#bienvenida-msg').textContent.includes('PNG, JPG o WebP')")
        assert page.locator("#btn-bienvenida-guardar").is_disabled()
        # Archivo dañado.
        _subir_en_bienvenida(page, b"esto no es una imagen")
        page.wait_for_function("document.querySelector('#bienvenida-msg').textContent.includes('No pudimos leer')")
        assert page.locator("#btn-bienvenida-guardar").is_disabled()
        # Demasiado grande.
        _subir_en_bienvenida(page, b"\x89PNG" + b"\x00" * 4_000_001, nombre="grande.png")
        page.wait_for_function("document.querySelector('#bienvenida-msg').textContent.includes('4 MB')")
        assert page.locator("#btn-bienvenida-guardar").is_disabled()
        # La bienvenida sigue ahí y el resto del panel funciona.
        assert page.locator("#bienvenida-logo").is_visible()
        page.click("#btn-ejemplo-3")
        page.wait_for_selector("#resumen:not(.oculto)")
        _sin_errores(errores)
    finally:
        ctx.close()


@pytest.mark.parametrize("viewport", [{"width": 390, "height": 844}])
def test_bienvenida_movil_una_columna_sin_desbordar(browser, servidor_demo, viewport):
    ctx, page, errores = _nueva_pagina(browser, servidor_demo, viewport)
    try:
        _abrir(page, servidor_demo)
        page.wait_for_function(VISIBLE)
        ancho = page.evaluate("document.querySelector('#bienvenida-logo').scrollWidth")
        visible = page.evaluate("document.querySelector('#bienvenida-logo').clientWidth")
        assert ancho <= visible + 1, (ancho, visible)
        assert page.evaluate("document.documentElement.scrollWidth") <= viewport["width"] + 1
        _sin_errores(errores)
    finally:
        ctx.close()
