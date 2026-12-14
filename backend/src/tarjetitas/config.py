"""Configuración leída del entorno de la Lambda.

Por defecto ningún entorno puede mover dinero ni emitir valor real:
- `ENTORNO` separa simulacion, staging y produccion.
- `OPERACION_REAL_HABILITADA`, `COBRO_REAL_HABILITADO`, `EMISION_REAL_HABILITADA` y `PILOTO_HABILITADO`
  arrancan en False.
- Los modos secundarios (`vender`, `qr`, `orden_borrador`) arrancan deshabilitados en servidor.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

ENTORNOS_VALIDOS = ("simulacion", "staging", "produccion")


def _bool(nombre: str, defecto: bool = False) -> bool:
    valor = os.environ.get(nombre)
    if valor is None:
        return defecto
    return valor.strip().lower() in {"1", "true", "si", "sí", "yes"}


def _int(nombre: str, defecto: int) -> int:
    valor = os.environ.get(nombre)
    return int(valor) if valor not in (None, "") else defecto


def _lista(nombre: str) -> tuple[str, ...]:
    crudo = os.environ.get(nombre, "")
    return tuple(p.strip().lower() for p in crudo.split(",") if p.strip())


def _lista_exacta(nombre: str) -> tuple[str, ...]:
    crudo = os.environ.get(nombre, "")
    return tuple(p.strip() for p in crudo.split(",") if p.strip())


@dataclass(frozen=True)
class Config:
    entorno: str
    tabla: str
    secreto_app: str
    prefijo_secretos_tienda: str
    tarifa_centavos: int
    max_tarjetas: int
    min_centavos: int
    tope_tarjeta_centavos: int
    tope_lote_centavos: int
    tope_acumulado_centavos: int
    emisor: str
    shopify_api_version: str
    pey_base_url: str
    moneda: str
    emisor_function: str
    base_url_publica: str
    # Guardas de seguridad y piloto
    operacion_real_habilitada: bool = False
    cobro_real_habilitado: bool = False
    emision_real_habilitada: bool = False
    staging_solo_lectura: bool = False
    piloto_habilitado: bool = False
    piloto_vigencia_hasta: str = ""
    apagado_emergencia: bool = False
    tiendas_autorizadas: tuple[str, ...] = ()
    operadores_autorizados: tuple[str, ...] = ()
    # Recorrido principal único: Regalar + push CoDi + giftCardCreate + WhatsApp asistido
    modo_vender_habilitado: bool = False
    qr_habilitado: bool = False
    plan_b_habilitado: bool = False
    # Recuperación y confidencialidad
    lease_emision_segundos: int = 360
    max_intentos_tarjeta: int = 5
    vigencia_enlace_dias: int = 30
    vigencia_cotizacion_segundos: int = 900
    exportar_codigos_csv: bool = False

    @staticmethod
    def desde_entorno() -> "Config":
        entorno = os.environ.get("ENTORNO", os.environ.get("TARJETITAS_ENTORNO", "simulacion")).strip().lower()
        if entorno not in ENTORNOS_VALIDOS:
            raise ValueError(f"ENTORNO inválido: {entorno!r}; valores permitidos: {ENTORNOS_VALIDOS}")
        staging_defecto = entorno == "staging"
        return Config(
            entorno=entorno,
            tabla=os.environ.get("TABLE_NAME", f"tarjetitas-{entorno}"),
            secreto_app=os.environ.get("APP_SECRET_ID", f"tarjetitas/{entorno}/app"),
            prefijo_secretos_tienda=os.environ.get("STORE_SECRET_PREFIX", f"tarjetitas/{entorno}/tienda/"),
            tarifa_centavos=_int("TARIFA_CENTAVOS", 1500),
            max_tarjetas=_int("MAX_TARJETAS", 100),
            min_centavos=_int("MIN_CENTAVOS", 100),
            tope_tarjeta_centavos=_int("TOPE_TARJETA_CENTAVOS", 50_000),
            tope_lote_centavos=_int("TOPE_LOTE_CENTAVOS", 100_000),
            tope_acumulado_centavos=_int("TOPE_ACUMULADO_CENTAVOS", 200_000),
            emisor=os.environ.get("EMISOR", "giftcard_api"),
            shopify_api_version=os.environ.get("SHOPIFY_API_VERSION", "2026-10"),
            pey_base_url=os.environ.get("PEY_BASE_URL", "https://api.pey.mx"),
            moneda=os.environ.get("MONEDA", "MXN"),
            emisor_function=os.environ.get("EMISOR_FUNCTION_NAME", ""),
            base_url_publica=os.environ.get("PUBLIC_BASE_URL", "").rstrip("/"),
            operacion_real_habilitada=_bool("OPERACION_REAL_HABILITADA", False),
            cobro_real_habilitado=_bool("COBRO_REAL_HABILITADO", False),
            emision_real_habilitada=_bool("EMISION_REAL_HABILITADA", False),
            staging_solo_lectura=_bool("STAGING_SOLO_LECTURA", staging_defecto),
            piloto_habilitado=_bool("PILOTO_HABILITADO", False),
            piloto_vigencia_hasta=os.environ.get("PILOTO_VIGENCIA_HASTA", "").strip(),
            apagado_emergencia=_bool("APAGADO_EMERGENCIA", False),
            tiendas_autorizadas=_lista("TIENDAS_AUTORIZADAS"),
            operadores_autorizados=_lista_exacta("OPERADORES_AUTORIZADOS"),
            modo_vender_habilitado=_bool("MODO_VENDER_HABILITADO", False),
            qr_habilitado=_bool("QR_HABILITADO", False),
            plan_b_habilitado=_bool("PLAN_B_HABILITADO", False),
            lease_emision_segundos=_int("LEASE_EMISION_SEGUNDOS", 360),
            max_intentos_tarjeta=_int("MAX_INTENTOS_TARJETA", 5),
            vigencia_enlace_dias=_int("VIGENCIA_ENLACE_DIAS", 30),
            vigencia_cotizacion_segundos=_int("VIGENCIA_COTIZACION_SEGUNDOS", 900),
            exportar_codigos_csv=_bool("EXPORTAR_CODIGOS_CSV", False),
        )
