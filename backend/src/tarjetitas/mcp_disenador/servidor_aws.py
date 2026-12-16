"""ASGI para API Gateway: MCP streamable HTTP con token Bearer.

MCP_HTTP_TOKEN es interno de Tarjetitas y ve todas las tiendas: no se entrega a comercios.
A un comercio se le da su propio token (`scripts/comercios.py token-mcp`), limitado a su tienda.
Ese token puede ir en el encabezado Authorization o, para clientes como ChatGPT que no
admiten encabezados, en la URL: /mcp?token=... (el token interno nunca se acepta en la URL).

Además, el servidor expone OAuth 2.1 + PKCE (S256) + Dynamic Client Registration
(`oauth.py`): /mcp responde 401 con WWW-Authenticate (RFC 9728) y acepta los access
tokens OAuth emitidos tras pegar el token del comercio en /oauth/authorize.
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
from .oauth import base_url, montar_rutas, resolver_token_oauth
from .servidor import crear_servidor

# Flujo OAuth: descubrimiento, registro, autorización, token y revocación van sin Bearer.
_RUTAS_OAUTH_PUBLICAS = frozenset({
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-authorization-server",
    "/oauth/register",
    "/oauth/authorize",
    "/oauth/token",
    "/oauth/revoke",
})


def _respuesta_no_autorizado(request: Request) -> JSONResponse:
    """401 estándar MCP/OAuth: indica dónde está la metadata del recurso protegido."""
    recurso = f"{base_url(request)}/.well-known/oauth-protected-resource"
    return JSONResponse(
        {"error": "No autorizado"},
        status_code=401,
        headers={"WWW-Authenticate": f'Bearer resource_metadata="{recurso}"'},
    )


def _con_log(request: Request, resp):
    """Línea segura por respuesta: solo método, ruta y código (nunca tokens ni headers)."""
    print(f"MCP {request.method} {request.url.path} -> {resp.status_code}")
    return resp


class _AuthMcpHttp(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        ruta = request.url.path
        if request.method == "GET" and ruta == "/mcp":
            # El transporte es stateless con respuesta JSON: un GET abriría un
            # canal SSE que ningún cliente puede aprovechar y colgaría el
            # Lambda hasta el timeout. Se corta de inmediato con 405.
            return _con_log(request, JSONResponse(
                {"error": "Method Not Allowed"},
                status_code=405,
                headers={"Allow": "POST, DELETE"},
            ))
        if request.method == "GET" and ruta in ("/health", "/health/mcp"):
            return _con_log(request, JSONResponse({
                "ok": True,
                "servicio": "tarjetitas-mcp-disenador",
                "entorno": os.environ.get("ENTORNO", ""),
            }))
        if ruta in _RUTAS_OAUTH_PUBLICAS:
            return _con_log(request, await call_next(request))
        esperado = os.environ.get("MCP_HTTP_TOKEN", "").strip()
        if not esperado:
            return _con_log(request, JSONResponse(
                {"error": "MCP_HTTP_TOKEN no configurado en el entorno"},
                status_code=503,
            ))
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not token:
            # ChatGPT solo conecta servidores con OAuth o sin autenticación: el token
            # del comercio puede ir en la URL (?token=...). El token interno no se
            # acepta ahí, para que nunca quede escrito en una URL.
            token_url = (request.query_params.get("token") or "").strip()
            if token_url:
                limite = tienda_de_token_mcp(contexto().repo, token_url)
                if not limite:
                    return _con_log(request, _respuesta_no_autorizado(request))
                marca = TIENDA_DEL_TOKEN.set(limite)
                try:
                    resp = await call_next(request)
                finally:
                    TIENDA_DEL_TOKEN.reset(marca)
                return _con_log(request, resp)
            return _con_log(request, _respuesta_no_autorizado(request))
        limite: str | None = None
        autorizado = False
        if secrets.compare_digest(token.encode(), esperado.encode()):
            # 1) Token interno MCP_HTTP_TOKEN: sin límite de tienda (TIENDA_DEL_TOKEN=None).
            autorizado = True
        else:
            # 2) Token directo del comercio, limitado a su tienda.
            limite = tienda_de_token_mcp(contexto().repo, token)
            if limite is not None:
                autorizado = True
            else:
                # 3) Access token OAuth (PKCE): conserva la tienda autorizada en el navegador.
                valido_oauth, limite_oauth = resolver_token_oauth(contexto().repo, token)
                if valido_oauth:
                    limite, autorizado = limite_oauth, True
        if not autorizado:
            return _con_log(request, _respuesta_no_autorizado(request))
        marca = TIENDA_DEL_TOKEN.set(limite)
        try:
            resp = await call_next(request)
        finally:
            TIENDA_DEL_TOKEN.reset(marca)
        return _con_log(request, resp)


def crear_aplicacion_mcp():
    srv = crear_servidor()
    app = srv.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        stateless_http=True,
        json_response=True,
    )
    montar_rutas(app)
    app.add_middleware(_AuthMcpHttp)
    return app
