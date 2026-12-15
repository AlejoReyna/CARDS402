"""Servidor MCP Diseñador: validación, aislamiento y superficie sin pagos."""
from __future__ import annotations

import base64
import os
import socket
import struct
import zlib
from unittest.mock import patch

import pytest

from mcp.server.mcpserver.exceptions import ToolError

from tarjetitas import diseno as dmod
from tarjetitas.mcp_disenador.almacen import reiniciar_almacen_para_pruebas
from tarjetitas.mcp_disenador.servidor import crear_servidor, herramienta, listar_herramientas_registradas
from tarjetitas.servidor_local import DEMO_TIENDA

playwright_sync = pytest.importorskip("playwright.sync_api", reason="playwright opcional")


def _png(ancho: int, alto: int, rgb=(10, 62, 56)) -> bytes:
    def chunk(tipo: bytes, datos: bytes) -> bytes:
        cuerpo = tipo + datos
        return struct.pack(">I", len(datos)) + cuerpo + struct.pack(">I", zlib.crc32(cuerpo) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    fila = b"\x00" + bytes(rgb) * ancho
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(fila * alto)) + chunk(b"IEND", b"")


def _diseno_valido(**cambios):
    d = {
        "nombre_visible": "Café Nube",
        "plantilla": "orbita",
        "tipografia": "elegante",
        "paleta": list(dmod.PALETAS["ciruela"]),
        "logo": {"presente": False, "activo_id": None, "base": "clara"},
        "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
        "dedicatoria": "",
    }
    d.update(cambios)
    return d


@pytest.fixture(autouse=True)
def almacen_limpio():
    reiniciar_almacen_para_pruebas()
    yield
    reiniciar_almacen_para_pruebas()


@pytest.fixture
def srv():
    return crear_servidor()


@pytest.fixture(autouse=True)
def bloquear_red_externa(monkeypatch):
    real_socket = socket.socket

    def socket_filtrado(familia, tipo, proto=0, *args, **kwargs):
        s = real_socket(familia, tipo, proto, *args, **kwargs)

        class Wrapper:
            __slots__ = ("_s",)

            def __init__(self, inner):
                self._s = inner

            def connect(self, address):
                host = address[0] if isinstance(address, tuple) else address
                if host not in ("127.0.0.1", "localhost", "::1"):
                    raise OSError("red externa bloqueada en pruebas MCP")
                return self._s.connect(address)

            def __getattr__(self, name):
                return getattr(self._s, name)

        return Wrapper(s)

    monkeypatch.setattr(socket, "socket", socket_filtrado)


def test_superficie_herramientas_mcp(srv):
    nombres = listar_herramientas_registradas(srv)
    assert nombres == sorted([
        "autorizar_cobro_codi",
        "consultar_panel",
        "consultar_regalo",
        "cotizar_regalo",
        "exportar_entregas_csv",
        "generar_fondo",
        "guardar_borrador",
        "listar_regalos",
        "opciones_diseno",
        "paleta_desde_imagen",
        "parsear_destinatarios",
        "proponer_diseno",
        "validar_diseno",
        "vista_previa",
    ])
    prohibidas = ("emitir", "codigo", "pey", "shopify")
    for n in nombres:
        for p in prohibidas:
            assert p not in n


def test_opciones_diseno_listas_cerradas(srv):
    r = herramienta(srv, "opciones_diseno")()
    assert set(r["plantillas"]) == set(dmod.PLANTILLAS)
    assert r["paletas"]["ciruela"] == ["#29243B", "#604455", "#EFCA91"]


def test_validar_diseno_ok_y_contraste(srv):
    fn = herramienta(srv, "validar_diseno")
    ok = fn(_diseno_valido(), DEMO_TIENDA)
    assert ok["ok"] is True
    assert ok["contraste"]["cumple_wcag_aa"] is True


def test_validar_plantilla_hex_e_inyeccion(srv):
    fn = herramienta(srv, "validar_diseno")
    mala_plantilla = fn(_diseno_valido(plantilla="hackeada"), DEMO_TIENDA)
    assert mala_plantilla["ok"] is False
    mala_paleta = fn(_diseno_valido(paleta=["#ZZZZZZ", "#000000", "#FFFFFF"]), DEMO_TIENDA)
    assert mala_paleta["ok"] is False
    xss = fn(_diseno_valido(dedicatoria="<script>alert(1)</script>"), DEMO_TIENDA)
    assert xss["ok"] is True
    assert "<" not in xss["diseno"]["dedicatoria"]


def test_tres_colores_iguales_contraste(srv):
    hex_c = "#3A7CA5"
    r = herramienta(srv, "validar_diseno")(_diseno_valido(paleta=[hex_c, hex_c, hex_c]), DEMO_TIENDA)
    assert r["contraste"]["ratio"] >= 4.5


def test_tienda_ajena_rechazada(srv):
    with pytest.raises(ToolError):
        herramienta(srv, "validar_diseno")(_diseno_valido(), "otra-tienda.myshopify.com")


def test_paleta_desde_imagen_y_svg(srv):
    from tarjetitas.mcp_disenador.almacen import obtener_almacen

    alm = obtener_almacen()
    png = _png(40, 40, (214, 69, 65))
    b64 = base64.b64encode(png).decode()
    r = herramienta(srv, "paleta_desde_imagen")(DEMO_TIENDA, imagen_base64=b64)
    assert len(r["paleta"]) == 3
    activo_id = alm.guardar_activo_fondo(DEMO_TIENDA, png, "image/png", 40, 40)
    with pytest.raises(ToolError):
        herramienta(srv, "paleta_desde_imagen")(DEMO_TIENDA, activo_id="noexiste123456")
    with pytest.raises(ToolError):
        herramienta(srv, "paleta_desde_imagen")(DEMO_TIENDA, imagen_base64=base64.b64encode(b"<svg/>").decode())
    grande = png + b"\x00" * (260 * 1024)
    with pytest.raises(ToolError):
        herramienta(srv, "paleta_desde_imagen")(DEMO_TIENDA, imagen_base64=base64.b64encode(grande).decode())
    _ = activo_id


def test_proponer_diseno_variantes(srv):
    r = herramienta(srv, "proponer_diseno")(DEMO_TIENDA, "tarjeta navideña cálida para cafetería")
    assert 1 <= len(r["variantes"]) <= 3
    assert any(v.get("valido") for v in r["variantes"])


def test_guardar_borrador_no_toca_marca_ni_lote(srv):
    from tarjetitas.mcp_disenador.almacen import obtener_almacen

    alm = obtener_almacen()
    antes = int((alm.repo.tienda(DEMO_TIENDA) or {}).get("marca_version") or 0)
    snap = _diseno_valido(plantilla="fiesta", dedicatoria="Lote fijo")
    lote_id = alm.crear_lote_ficticio_para_pruebas(DEMO_TIENDA, snap)
    lote_pre, _ = alm.repo.lote(lote_id)
    herramienta(srv, "guardar_borrador")(DEMO_TIENDA, _diseno_valido(plantilla="sello", dedicatoria="Solo borrador"))
    despues = int((alm.repo.tienda(DEMO_TIENDA) or {}).get("marca_version") or 0)
    lote_post, _ = alm.repo.lote(lote_id)
    assert despues == antes
    assert lote_post["diseno"]["plantilla"] == lote_pre["diseno"]["plantilla"] == "fiesta"


def test_generar_fondo_deshabilitado_y_con_falso(srv, monkeypatch):
    monkeypatch.delenv("TARJETITAS_MCP_IMAGEN", raising=False)
    with pytest.raises(ToolError):
        herramienta(srv, "generar_fondo")(DEMO_TIENDA, "fondo abstracto acuarela sin texto")
    monkeypatch.setenv("TARJETITAS_MCP_IMAGEN", "1")
    from tarjetitas.mcp_disenador import imagen as imod
    import tarjetitas.mcp_disenador.servidor as srv_mod

    monkeypatch.setattr(srv_mod, "obtener_proveedor", lambda: imod.ProveedorFalso())
    r = herramienta(srv, "generar_fondo")(DEMO_TIENDA, "motivo botánico suave")
    assert r["activo_id"]
    with pytest.raises(ToolError):
        herramienta(srv, "generar_fondo")(DEMO_TIENDA, "logo de Nike con texto")


@pytest.mark.skipif(os.environ.get("EXIGIR_PLAYWRIGHT") != "1", reason="vista previa Playwright opcional")
def test_vista_previa_png(srv):
    r = herramienta(srv, "vista_previa")(
        _diseno_valido(nombre_visible="VISTA PREVIA TEST"),
        tienda=DEMO_TIENDA,
        nombre_destinatario="Sofía Ejemplo",
        importe_centavos=12_345,
    )
    assert r["formato"] == "image/png"
    datos = base64.b64decode(r["imagen_base64"])
    assert datos[:8] == b"\x89PNG\r\n\x1a\n"
    assert "EJEM" in r["aviso"]