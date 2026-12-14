"""ASGI para API Gateway: MCP streamable HTTP con token Bearer."""
from __future__ import annotations

import os
import secrets

from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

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
        if not token or not secrets.compare_digest(token, esperado):
            return JSONResponse({"error": "No autorizado"}, status_code=401)
        return await call_next(request)


def crear_aplicacion_mcp():
    srv = crear_servidor()
    app = srv.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        json_response=True,
    )
    app.add_middleware(_AuthMcpHttp)
    return app