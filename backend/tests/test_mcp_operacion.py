"""Herramientas MCP de operación (demo local)."""
from __future__ import annotations

import pytest

from mcp.server.mcpserver.exceptions import ToolError

from tarjetitas.mcp_disenador.almacen import reiniciar_almacen_para_pruebas
from tarjetitas.mcp_disenador.servidor import crear_servidor, herramienta
from tarjetitas.servidor_local import DEMO_TIENDA


@pytest.fixture(autouse=True)
def almacen_limpio():
    reiniciar_almacen_para_pruebas()
    yield
    reiniciar_almacen_para_pruebas()


def test_parsear_destinatarios_csv():
    srv = crear_servidor()
    texto = "Ana,5512345678,ana@ejemplo.com\nLuis,5598765432,,"
    r = herramienta(srv, "parsear_destinatarios")(texto)
    assert len(r["filas"]) == 2
    assert not r["errores"]


def test_cotizar_y_cobro_qr_demo():
    srv = crear_servidor()
    cot = herramienta(srv, "cotizar_regalo")(
        DEMO_TIENDA,
        n=2,
        total="100",
        texto_destinatarios="Uno,5511111111\nDos,5522222222",
    )
    assert cot["cotizacion_token"]
    assert cot["resumen"]["cobro_texto"]

    cobro = herramienta(srv, "autorizar_cobro_codi")(
        DEMO_TIENDA,
        n=2,
        total="100",
        cotizacion_token=cot["cotizacion_token"],
        idempotency_key=cot["idempotency_key_sugerida"],
        texto_destinatarios="Uno,5511111111\nDos,5522222222",
    )
    assert cobro["cobro"].get("qr_string")
    assert cobro["cobro"].get("qr_svg")
    det = herramienta(srv, "consultar_regalo")(DEMO_TIENDA, cobro["lote"]["lote_id"])
    assert det["lote"]["estado"] == "pendiente_pago"


def test_csv_rechaza_pendiente():
    srv = crear_servidor()
    cot = herramienta(srv, "cotizar_regalo")(DEMO_TIENDA, n=1, total="50", texto_destinatarios="X,5533333333")
    cobro = herramienta(srv, "autorizar_cobro_codi")(
        DEMO_TIENDA,
        n=1,
        total="50",
        cotizacion_token=cot["cotizacion_token"],
        idempotency_key="idem-test-csv",
        texto_destinatarios="X,5533333333",
    )
    with pytest.raises(ToolError):
        herramienta(srv, "exportar_entregas_csv")(DEMO_TIENDA, cobro["lote"]["lote_id"])