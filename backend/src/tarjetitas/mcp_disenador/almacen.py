"""Almacén demo en memoria aislado por tienda (borrador de lote ≠ marca guardada)."""
from __future__ import annotations

import copy
import os
import re
import threading

from .. import diseno as dmod
from ..servidor_local import DEMO_TIENDA, RepoMemoria
from .puente import ConfigPuente, cargar_config_puente
from .puente_cliente import ClientePuente, ErrorPuente

_DOMINIO_TIENDA = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")


class RepoPuente:
    """Vista del repo de staging vía HTTP (solo lectura de activos + registro de tienda)."""

    def __init__(self, cliente: ClientePuente) -> None:
        self._cliente = cliente
        self._cache_tiendas: dict[str, dict] = {}
        self._tienda_activa = cliente.tienda

    def _registro_tienda(self, nombre: str) -> dict:
        if nombre not in self._cache_tiendas:
            self._cache_tiendas[nombre] = self._cliente.marca_tienda(nombre)
        return self._cache_tiendas[nombre]

    def tienda(self, nombre: str) -> dict | None:
        dom = str(nombre or "").strip().lower()
        if dom not in self._cliente.tiendas:
            return None
        self._tienda_activa = dom
        return self._registro_tienda(dom)

    def activo(self, activo_id: str, tienda: str | None = None) -> dict | None:
        return self._cliente.activo(activo_id, tienda or self._tienda_activa)

    def invalidar_cache(self, tienda: str | None = None) -> None:
        if tienda:
            self._cache_tiendas.pop(str(tienda).strip().lower(), None)
        else:
            self._cache_tiendas.clear()


class TiendaNoAutorizada(PermissionError):
    """La tienda no está permitida en este entorno MCP."""


class AlmacenMcp:
    """Repo en memoria + borradores de lote por tienda; nunca escribe marca_version ni lotes."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.repo = RepoMemoria()
        self._borradores: dict[str, dict] = {}
        self._entorno = os.environ.get("TARJETITAS_MCP_ENTORNO", "demo").strip().lower()
        autorizadas = os.environ.get("TARJETITAS_MCP_TIENDAS_AUTORIZADAS") or os.environ.get("TIENDAS_AUTORIZADAS", "")
        self._tiendas_autorizadas = tuple(
            t.strip().lower() for t in autorizadas.split(",") if t.strip()
        )
        self._sembrar_demo()

    def _sembrar_demo(self) -> None:
        if self.repo.tienda(DEMO_TIENDA):
            return
        from ..servidor_local import DEMO_CLIENT_ID, DEMO_NOMBRE_TIENDA, DEMO_URL_TIENDA

        self.repo.guardar_instalacion(
            DEMO_TIENDA,
            DEMO_CLIENT_ID,
            {"nombre": DEMO_NOMBRE_TIENDA, "url_publica": DEMO_URL_TIENDA, "moneda": "MXN", "scopes": []},
        )
        dis = dmod.normalizar_diseno({
            "nombre_visible": DEMO_NOMBRE_TIENDA,
            "plantilla": "orbita",
            "tipografia": "elegante",
            "paleta": list(dmod.PALETAS["ciruela"]),
        })
        self.repo.guardar_marca(DEMO_TIENDA, "", dis["paleta"][0], DEMO_NOMBRE_TIENDA, diseno=dis, marca_version=1)

    def modo_demo(self) -> bool:
        return self._entorno in ("", "demo", "local", "simulacion")

    def verificar_tienda(self, tienda: str) -> str:
        nombre = str(tienda or "").strip().lower()
        if not nombre or not _DOMINIO_TIENDA.match(nombre):
            raise TiendaNoAutorizada("Indica una tienda válida (dominio *.myshopify.com).")
        if self.modo_demo():
            if nombre != DEMO_TIENDA:
                raise TiendaNoAutorizada(
                    f"En modo demo solo está autorizada {DEMO_TIENDA}. "
                    "Define TARJETITAS_MCP_ENTORNO y TARJETITAS_MCP_TIENDAS_AUTORIZADAS para otras tiendas."
                )
            return nombre
        if self._tiendas_autorizadas and nombre not in self._tiendas_autorizadas:
            raise TiendaNoAutorizada("La tienda no está en la lista autorizada de este entorno MCP.")
        return nombre

    def marca_guardada(self, tienda: str) -> dict:
        registro = self.repo.tienda(tienda) or {"tienda": tienda}
        return dmod.diseno_desde_tienda(registro)

    def borrador_lote(self, tienda: str) -> dict | None:
        with self._lock:
            b = self._borradores.get(tienda)
            return copy.deepcopy(b) if b else None

    def guardar_borrador_lote(self, tienda: str, diseno: dict, meta: dict | None = None) -> dict:
        """Solo «Diseño de este lote»; no toca marca_version ni ítems de lote."""
        with self._lock:
            copia = copy.deepcopy(diseno)
            self._borradores[tienda] = copia
            if hasattr(self.repo, "guardar_mcp_borrador"):
                self.repo.guardar_mcp_borrador(tienda, copia, meta or {})
            return copy.deepcopy(copia)

    def activo_de_tienda(self, tienda: str, activo_id: str) -> dict | None:
        activo = self.repo.activo(activo_id)
        if not activo or str(activo.get("tienda") or "") != tienda:
            return None
        return activo

    def guardar_activo_fondo(self, tienda: str, datos: bytes, content_type: str, ancho: int, alto: int) -> str:
        from ..repo import nuevo_id
        import secrets

        activo_id = f"{nuevo_id()}{secrets.token_hex(4)}"
        registro = self.repo.tienda(tienda) or {}
        mv = int(registro.get("marca_version") or 0)
        self.repo.guardar_activo(activo_id, tienda, "fondo", datos, content_type, ancho, alto, marca_version=mv)
        return activo_id

    def crear_lote_ficticio_para_pruebas(self, tienda: str, diseno: dict) -> str:
        """Semilla interna de tests: lote con snapshot inmutable (no usar desde herramientas MCP)."""
        from ..repo import ahora_iso, nuevo_id

        lote_id = nuevo_id()
        snap = dmod.normalizar_diseno(diseno)
        with self._lock:
            self.repo._lotes[lote_id] = {
                "lote_id": lote_id,
                "tienda": tienda,
                "estado": "emitido",
                "diseno": copy.deepcopy(snap),
                "diseno_version": 1,
                "marca_version_origen": int((self.repo.tienda(tienda) or {}).get("marca_version") or 1),
                "creado": ahora_iso(),
                "n": 1,
                "total": 10000,
            }
        return lote_id


class AlmacenPuente:
    """Mismo estado que el panel de staging (memoria del proceso monetta-connect)."""

    def __init__(self, cfg: ConfigPuente) -> None:
        self._cfg = cfg
        self._lock = threading.RLock()
        self._cliente = ClientePuente(cfg)
        self.repo = RepoPuente(self._cliente)
        self._cliente.salud()

    @property
    def puente_activo(self) -> bool:
        return True

    def modo_demo(self) -> bool:
        return False

    def verificar_tienda(self, tienda: str) -> str:
        nombre = str(tienda or "").strip().lower()
        permitidas = self._cfg.tiendas_permitidas
        if nombre not in permitidas:
            raise TiendaNoAutorizada(
                f"Con el puente de staging activo solo está autorizada {', '.join(permitidas)}."
            )
        return nombre

    def marca_guardada(self, tienda: str) -> dict:
        t = self.verificar_tienda(tienda)
        return dmod.diseno_desde_tienda(self.repo.tienda(t) or {"tienda": t})

    def borrador_lote(self, tienda: str) -> dict | None:
        t = self.verificar_tienda(tienda)
        return self._cliente.borrador(t)

    def guardar_borrador_lote(self, tienda: str, diseno: dict, meta: dict | None = None) -> dict:
        t = self.verificar_tienda(tienda)
        guardado = self._cliente.guardar_borrador(diseno, t, meta)
        self.repo.invalidar_cache(t)
        return copy.deepcopy(guardado)

    def activo_de_tienda(self, tienda: str, activo_id: str) -> dict | None:
        t = self.verificar_tienda(tienda)
        return self._cliente.activo(activo_id, t)

    def guardar_activo_fondo(self, tienda: str, datos: bytes, content_type: str, ancho: int, alto: int) -> str:
        t = self.verificar_tienda(tienda)
        return self._cliente.guardar_activo("fondo", datos, content_type, ancho, alto, tienda=t)

    def crear_lote_ficticio_para_pruebas(self, tienda: str, diseno: dict) -> str:
        raise RuntimeError("Lotes ficticios no disponibles con el puente de staging")


def _fabricar_almacen():
    if os.environ.get("TARJETITAS_MCP_ALMACEN", "").strip().lower() == "aws" or os.environ.get(
        "AWS_LAMBDA_FUNCTION_NAME"
    ):
        from .almacen_aws import AlmacenAws

        return AlmacenAws()
    cfg = cargar_config_puente()
    if cfg:
        try:
            return AlmacenPuente(cfg)
        except ErrorPuente as exc:
            raise TiendaNoAutorizada(str(exc)) from exc
    return AlmacenMcp()


_almacen: AlmacenMcp | AlmacenPuente | None = None
_almacen_lock = threading.Lock()


def obtener_almacen() -> AlmacenMcp | AlmacenPuente:
    global _almacen
    with _almacen_lock:
        if _almacen is None:
            _almacen = _fabricar_almacen()
        return _almacen


def reiniciar_almacen_para_pruebas() -> None:
    """Solo pruebas: nuevo estado en memoria."""
    global _almacen
    with _almacen_lock:
        _almacen = _fabricar_almacen()