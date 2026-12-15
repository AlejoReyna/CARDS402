"""Tienda a la que está limitada la petición MCP en curso (None: token interno o uso local)."""
from __future__ import annotations

from contextvars import ContextVar

TIENDA_DEL_TOKEN: ContextVar[str | None] = ContextVar("mcp_tienda_del_token", default=None)

# Identificador de operador cuando el MCP usa token del comercio (aislado por TIENDA_DEL_TOKEN).
MCP_OPERADOR_SUB = "mcp:comercio"
