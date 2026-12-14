"""PNG de vista previa vía Playwright y el renderizador del panel."""
from __future__ import annotations

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, urlencode

from .. import diseno as dmod
from .almacen import AlmacenMcp

PANEL_DIR = Path(__file__).resolve().parent.parent / "panel"
MCP_DIR = Path(__file__).resolve().parent


def _data_url_activo(activo: dict | None) -> str:
    if not activo:
        return ""
    binario = activo.get("binario") or b""
    if isinstance(binario, str):
        binario = base64.b64decode(binario)
    mime = activo.get("content_type") or "image/png"
    return f"data:{mime};base64,{base64.b64encode(bytes(binario)).decode('ascii')}"


def _resolver_imagenes(diseno: dict, almacen: AlmacenMcp, tienda: str) -> tuple[str, str]:
    logo_url = ""
    fondo_url = ""
    logo = diseno.get("logo") or {}
    fondo = diseno.get("fondo") or {}
    if logo.get("presente") and logo.get("activo_id"):
        act = almacen.activo_de_tienda(tienda, logo["activo_id"])
        logo_url = _data_url_activo(act)
    if fondo.get("presente") and fondo.get("activo_id"):
        act = almacen.activo_de_tienda(tienda, fondo["activo_id"])
        fondo_url = _data_url_activo(act)
    return logo_url, fondo_url


def _servidor_preview(puerto: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):  # noqa: N802
            ruta = self.path.split("?", 1)[0]
            if ruta == "/mcp/preview":
                body = (MCP_DIR / "preview_page.html").read_text(encoding="utf-8").encode("utf-8")
                self._ok("text/html; charset=utf-8", body)
                return
            if ruta == "/mcp/preview_boot.js":
                body = (MCP_DIR / "preview_boot.js").read_text(encoding="utf-8").encode("utf-8")
                self._ok("application/javascript; charset=utf-8", body)
                return
            if ruta.startswith("/assets/"):
                nombre = ruta.split("/assets/", 1)[1]
                permitidos = {"tema.css", "panel.js", "textos.js"}
                if nombre not in permitidos:
                    self.send_error(404)
                    return
                body = (PANEL_DIR / nombre).read_bytes()
                mime = "text/css" if nombre.endswith(".css") else "application/javascript"
                self._ok(f"{mime}; charset=utf-8", body)
                return
            self.send_error(404)

        def _ok(self, ctype: str, body: bytes):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", puerto), Handler)


def generar_png_previa(
    diseno: dict,
    *,
    almacen: AlmacenMcp,
    tienda: str,
    nombre_destinatario: str | None = None,
    importe_centavos: int | None = None,
) -> bytes:
    """Captura el canvas de preview_page.html; bloquea red externa."""
    import playwright.sync_api as pw

    dis = dmod.normalizar_diseno(diseno, base=almacen.marca_guardada(tienda))
    dis = dmod.referencias_activos_validas(dis, almacen.repo, tienda)
    logo_url, fondo_url = _resolver_imagenes(dis, almacen, tienda)
    persona = {
        "nombre": dmod.limpiar_texto_visible(nombre_destinatario or "Destinatario ejemplo", 60),
        "monto": int(importe_centavos) if importe_centavos is not None else 10_000,
    }
    payload = {"diseno": dis, "persona": persona, "logoDataUrl": logo_url, "fondoDataUrl": fondo_url}
    srv = _servidor_preview(0)
    puerto = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{puerto}"
    url = f"{base}/mcp/preview?payload={quote(json.dumps(payload, ensure_ascii=False), safe='')}"
    try:
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-first-run"])
            page = browser.new_page(viewport={"width": 800, "height": 900})
            page.route("**/*", lambda route: route.abort() if not route.request.url.startswith(base) else route.continue_())
            page.goto(url, wait_until="networkidle")
            page.wait_for_function("window.__MCP_PREVIEW_READY__ === true")
            png = page.locator("#diseno-canvas").screenshot(type="png")
            browser.close()
            return png
    finally:
        srv.shutdown()
        srv.server_close()