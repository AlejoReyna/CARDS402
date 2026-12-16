"""Almacén MCP respaldado por DynamoDB (mismo Repo que el panel en AWS)."""
from __future__ import annotations

import copy

from .. import diseno as dmod
from ..handlers.comun import contexto
from ..servidor_local import DEMO_TIENDA
from ..shopify import DOMINIO_TIENDA
from .alcance import TIENDA_DEL_TOKEN
from .almacen import TiendaNoAutorizada


class AlmacenAws:
    def __init__(self) -> None:
        self._ctx = contexto()

    @property
    def repo(self):
        return self._ctx.repo

    def modo_demo(self) -> bool:
        return self._ctx.cfg.entorno == "simulacion"

    def verificar_tienda(self, tienda: str) -> str:
        nombre = str(tienda or "").strip().lower()
        if not DOMINIO_TIENDA.match(nombre):
            raise TiendaNoAutorizada("Indica una tienda válida (*.myshopify.com).")
        limite = TIENDA_DEL_TOKEN.get()
        if limite is not None and nombre != limite:
            raise TiendaNoAutorizada(f"Este token solo da acceso a {limite}.")
        autorizadas = tuple(t.strip().lower() for t in self._ctx.cfg.tiendas_autorizadas if t.strip())
        if self.modo_demo():
            if nombre != DEMO_TIENDA:
                raise TiendaNoAutorizada(
                    f"En simulación AWS solo está autorizada {DEMO_TIENDA} para el MCP."
                )
            return nombre
        comercio = self.repo.comercio(nombre) if hasattr(self.repo, "comercio") else None
        if comercio is not None:
            if comercio.get("estado") != "activo":
                raise TiendaNoAutorizada(f"El comercio {nombre} no está activo en este entorno.")
            return nombre
        if autorizadas and nombre not in autorizadas:
            raise TiendaNoAutorizada("La tienda no está autorizada en este entorno.")
        if self._ctx.cfg.entorno == "produccion" and not autorizadas:
            raise TiendaNoAutorizada("La tienda no está registrada ni autorizada en este entorno.")
        return nombre

    def marca_guardada(self, tienda: str) -> dict:
        self.verificar_tienda(tienda)
        registro = self.repo.tienda(tienda) or {"tienda": tienda}
        return dmod.diseno_desde_tienda(registro)

    def borrador_lote(self, tienda: str) -> dict | None:
        self.verificar_tienda(tienda)
        if hasattr(self.repo, "mcp_borrador"):
            b = self.repo.mcp_borrador(tienda)
            return copy.deepcopy(b) if b else None
        return None

    def guardar_borrador_lote(self, tienda: str, diseno: dict, meta: dict | None = None) -> dict:
        self.verificar_tienda(tienda)
        copia = copy.deepcopy(diseno)
        if hasattr(self.repo, "guardar_mcp_borrador"):
            if meta:
                try:
                    self.repo.guardar_mcp_borrador(tienda, copia, meta)
                except TypeError:
                    self.repo.guardar_mcp_borrador(tienda, copia)
            else:
                self.repo.guardar_mcp_borrador(tienda, copia)
        return copy.deepcopy(copia)

    def activo_de_tienda(self, tienda: str, activo_id: str) -> dict | None:
        self.verificar_tienda(tienda)
        activo = self.repo.activo(activo_id)
        if not activo or str(activo.get("tienda") or "") != tienda:
            return None
        return activo

    def guardar_activo_fondo(self, tienda: str, datos: bytes, content_type: str, ancho: int, alto: int) -> str:
        from ..repo import nuevo_id
        import secrets as secmod

        self.verificar_tienda(tienda)
        registro = self.repo.tienda(tienda) or {}
        mv = int(registro.get("marca_version") or 0)
        activo_id = f"{nuevo_id()}{secmod.token_hex(4)}"
        self.repo.guardar_activo(activo_id, tienda, "fondo", datos, content_type, ancho, alto, marca_version=mv)
        return activo_id

    def crear_lote_ficticio_para_pruebas(self, tienda: str, diseno: dict) -> str:
        raise RuntimeError("Lotes ficticios no disponibles en el MCP de AWS")