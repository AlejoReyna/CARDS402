"""Configuración leída del entorno de la Lambda. Todo tiene un valor por defecto seguro."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(nombre: str, defecto: bool = False) -> bool:
    valor = os.environ.get(nombre)
    if valor is None:
        return defecto
    return valor.strip().lower() in {"1", "true", "si", "sí", "yes"}


def _int(nombre: str, defecto: int) -> int:
    valor = os.environ.get(nombre)
    return int(valor) if valor not in (None, "") else defecto


@dataclass(frozen=True)
class Config:
    tabla: str
    secreto_app: str
    prefijo_secretos_tienda: str
    demo_cent_mode: bool
    tarifa_centavos: int
    max_tarjetas: int
    min_centavos: int
    emisor: str
    shopify_api_version: str
    pey_base_url: str
    moneda: str
    emisor_function: str
    base_url_publica: str

    @staticmethod
    def desde_entorno() -> "Config":
        return Config(
            tabla=os.environ.get("TABLE_NAME", "tarjetitas"),
            secreto_app=os.environ.get("APP_SECRET_ID", "tarjetitas/app"),
            prefijo_secretos_tienda=os.environ.get("STORE_SECRET_PREFIX", "tarjetitas/tienda/"),
            demo_cent_mode=_bool("DEMO_CENT_MODE"),
            tarifa_centavos=_int("TARIFA_CENTAVOS", 1500),
            max_tarjetas=_int("MAX_TARJETAS", 100),
            min_centavos=_int("MIN_CENTAVOS", 100),
            emisor=os.environ.get("EMISOR", "giftcard_api"),
            shopify_api_version=os.environ.get("SHOPIFY_API_VERSION", "2026-10"),
            pey_base_url=os.environ.get("PEY_BASE_URL", "https://api.pey.mx"),
            moneda=os.environ.get("MONEDA", "MXN"),
            emisor_function=os.environ.get("EMISOR_FUNCTION_NAME", ""),
            base_url_publica=os.environ.get("PUBLIC_BASE_URL", "").rstrip("/"),
        )
