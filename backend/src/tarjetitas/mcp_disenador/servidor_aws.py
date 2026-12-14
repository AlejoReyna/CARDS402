"""ASGI para API Gateway: MCP streamable HTTP con token Bearer.

MCP_HTTP_TOKEN es interno de Tarjetitas y ve todas las tiendas: no se entrega a comercios.
A un comercio se le da su propio token (`scripts/comercios.py token-mcp`), limitado a su tienda.
"""
from __future__ import annotations

import os
import secrets

from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from ..comercios import tienda_de_token_mcp
from ..handlers.comun import contexto
from .alcance import TIENDA_DEL_TOKEN
from .servidor import crear_servidor


class _AuthMcpHttp(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method == "GET" and request.url.path in ("/health", "/health/mcp"):
            return JSONResponse({
                "ok": True,
                "servicio": "tarjetitas-mcp-disenador",
                "entorno": os.environ.get("ENTORNO", ""),
            })
        esperado = os.environ.get("MCP_HTTP_TOKEN", "").strip()
        if not esperado:
            return JSONResponse(
                {"error": "MCP_HTTP_TOKEN no configurado en el entorno"},
                status_code=503,
            )
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        limite = None
        if not token or not secrets.compare_digest(token.encode(), esperado.encode()):
            limite = tienda_de_token_mcp(contexto().repo, token) if token else None
            if not limite:
                return JSONResponse({"error": "No autorizado"}, status_code=401)
        marca = TIENDA_DEL_TOKEN.set(limite)
        try:
            return await call_next(request)
        finally:
            TIENDA_DEL_TOKEN.reset(marca)


def crear_aplicacion_mcp():
    srv = crear_servidor()
    app = srv.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        json_response=True,
    )
    app.add_middleware(_AuthMcpHttp)
    return app