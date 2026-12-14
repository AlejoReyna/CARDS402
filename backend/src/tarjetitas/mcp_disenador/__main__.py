"""python -m tarjetitas.mcp_disenador (transporte stdio)."""
from __future__ import annotations

from .servidor import crear_servidor


def main() -> None:
    srv = crear_servidor()
    srv.run(transport="stdio")


if __name__ == "__main__":
    main()