"""Lambda: MCP Diseñador (Streamable HTTP /mcp). Sin cobros ni emisión."""
from __future__ import annotations

import os

from mangum import Mangum

from ..mcp_disenador.servidor_aws import crear_aplicacion_mcp


def handler(evento, _contexto=None):
    # Cada invocación arma una app nueva: StreamableHTTPSessionManager.run() solo
    # puede ejecutarse una vez por instancia y Mangum no mantiene el lifespan entre requests.
    os.environ.setdefault("TARJETITAS_MCP_ALMACEN", "aws")
    asgi = crear_aplicacion_mcp()
    return Mangum(asgi, lifespan="auto", api_gateway_base_path="")(evento, _contexto)