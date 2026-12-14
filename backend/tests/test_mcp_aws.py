"""MCP en AWS: borrador persistente en Repo."""
from __future__ import annotations

from tarjetitas import diseno as dmod
from tests.conftest import TIENDA


def test_repo_mcp_borrador_roundtrip(ctx):
    dis = dmod.normalizar_diseno({
        "nombre_visible": "Monetta",
        "plantilla": "jardin",
        "tipografia": "moderna",
        "paleta": list(dmod.PALETAS["petalo"]),
    })
    ctx.repo.guardar_mcp_borrador(TIENDA, dis)
    leido = ctx.repo.mcp_borrador(TIENDA)
    assert leido is not None
    assert leido["plantilla"] == "jardin"