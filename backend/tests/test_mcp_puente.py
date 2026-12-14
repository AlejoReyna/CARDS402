"""Puente MCP ↔ servidor de staging en loopback (misma memoria que el panel)."""
from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from tarjetitas import diseno as dmod
from tarjetitas.mcp_disenador.almacen import reiniciar_almacen_para_pruebas
from tarjetitas.mcp_disenador.puente import generar_material_puente
from tarjetitas.mcp_disenador.servidor import crear_servidor, herramienta
from tarjetitas.servidor_local import crear_servidor as crear_http_staging

TIENDA = "monetta-staging.myshopify.com"


def _req(port: int, metodo: str, ruta: str, token: str, cuerpo=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Authorization": f"Bearer {token}"}
    body = None
    if cuerpo is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(cuerpo).encode("utf-8")
    conn.request(metodo, ruta, body=body, headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    conn.close()
    return resp.status, json.loads(raw.decode("utf-8") or "{}")


@pytest.fixture()
def staging_con_puente(monkeypatch):
    puente = generar_material_puente(backend_url="http://127.0.0.1:0", tienda=TIENDA)
    monkeypatch.setenv("TARJETITAS_ENTORNO", "staging")
    monkeypatch.setenv("STAGING_SOLO_LECTURA", "1")
    monkeypatch.setenv("OPERACION_REAL_HABILITADA", "0")
    monkeypatch.setenv("TIENDAS_AUTORIZADAS", TIENDA)
    monkeypatch.setenv("TARJETITAS_MCP_BRIDGE_TOKEN", puente["token"])
    monkeypatch.setenv("TARJETITAS_MCP_BRIDGE_TIENDA", TIENDA)

    srv = crear_http_staging(modo="staging", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    puente["backend_url"] = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        json.dump(puente, tmp)
        tmp.flush()
        bridge_path = tmp.name
    os.chmod(bridge_path, 0o600)

    monkeypatch.setenv("TARJETITAS_MCP_BRIDGE_FILE", bridge_path)
    reiniciar_almacen_para_pruebas()

    yield port, puente["token"], bridge_path

    srv.shutdown()
    srv.server_close()
    Path(bridge_path).unlink(missing_ok=True)
    reiniciar_almacen_para_pruebas()


def test_puente_rechaza_sin_token(staging_con_puente):
    port, _, _ = staging_con_puente
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/api/mcp/salud")
    resp = conn.getresponse()
    assert resp.status == 403


def test_mcp_guardar_borrador_usa_mismo_proceso_staging(staging_con_puente):
    port, token, _ = staging_con_puente
    st, salud = _req(port, "GET", "/api/mcp/salud", token)
    assert st == 200 and salud.get("puente") is True and salud.get("tienda") == TIENDA

    srv_mcp = crear_servidor()
    diseno = {
        "nombre_visible": "Monetta prueba MCP",
        "plantilla": "jardin",
        "tipografia": "moderna",
        "paleta": list(dmod.PALETAS["petalo"]),
        "logo": {"presente": False, "activo_id": None, "base": "clara"},
        "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
        "dedicatoria": "Gracias por tu lealtad",
    }
    r = herramienta(srv_mcp, "guardar_borrador")(TIENDA, diseno)
    assert r["ok"] is True

    st2, borr = _req(port, "GET", "/api/mcp/borrador", token)
    assert st2 == 200
    assert borr["borrador"]["dedicatoria"] == "Gracias por tu lealtad"
    assert borr["borrador"]["plantilla"] == "jardin"


def test_validar_diseno_tienda_erronea_con_puente(staging_con_puente):
    srv_mcp = crear_servidor()
    with pytest.raises(ToolError):
        herramienta(srv_mcp, "validar_diseno")(
            {"nombre_visible": "X", "plantilla": "orbita", "tipografia": "elegante",
             "paleta": list(dmod.PALETAS["ciruela"]),
             "logo": {"presente": False, "activo_id": None, "base": "clara"},
             "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False}},
            "cafe-nube-demo.myshopify.com",
        )