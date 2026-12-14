"""Códigos de tarjeta y tokens revocables/con caducidad de la página pública, derivados con HMAC.

El código completo nunca se guarda en DynamoDB: se vuelve a calcular con la llave secreta.
Como depende solo de (lote_id, índice), sirve también de llave de idempotencia: reintentar la
emisión de la misma tarjeta manda el mismo código, y Shopify rechaza un código repetido.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time

# 32 símbolos sin I, O, 0 ni 1, para que se lea bien en un mensaje.
ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LARGO_CODIGO = 16  # Shopify acepta de 8 a 20 letras y dígitos


def _hmac(llave: bytes, proposito: str, mensaje: str) -> bytes:
    return hmac.new(llave, f"{proposito}:{mensaje}".encode(), hashlib.sha256).digest()


def _base32(datos: bytes, largo: int) -> str:
    numero = int.from_bytes(datos, "big")
    salida = []
    for _ in range(largo):
        numero, resto = divmod(numero, 32)
        salida.append(ALFABETO[resto])
    return "".join(salida)


def codigo_tarjeta(llave: bytes, lote_id: str, indice: int) -> str:
    return _base32(_hmac(llave, "codigo", f"{lote_id}:{indice}"), LARGO_CODIGO)


def ultimos(codigo: str, n: int = 4) -> str:
    return codigo[-n:]


def enmascarar(codigo: str) -> str:
    return "•••• " + ultimos(codigo)


def agrupar_codigo(codigo: str) -> str:
    """ABCD EFGH JKLM NPQR, como lo muestra Shopify."""
    return " ".join(codigo[i : i + 4] for i in range(0, len(codigo), 4))


def nuevo_enlace_id() -> str:
    return secrets.token_hex(6)


def token_enlace(llave: bytes, lote_id: str, indice: int, enlace_id: str, expira_ts: int) -> str:
    """Token individual con identificador revocable y caducidad firmada."""
    firma = _base32(_hmac(llave, "enlace", f"{lote_id}:{indice}:{enlace_id}:{expira_ts}"), 20)
    return f"{lote_id}.{indice}.{enlace_id}.{expira_ts}.{firma}"


def leer_token_enlace(llave: bytes, token: str) -> tuple[str, int, str, int] | None:
    partes = token.split(".")
    if len(partes) != 5 or not partes[1].isdigit() or not partes[3].isdigit():
        return None
    lote_id, indice, enlace_id, expira_ts = partes[0], int(partes[1]), partes[2], int(partes[3])
    esperado = token_enlace(llave, lote_id, indice, enlace_id, expira_ts)
    if not hmac.compare_digest(esperado, token):
        return None
    return lote_id, indice, enlace_id, expira_ts


def enlace_expirado(expira_ts: int, ahora: int | None = None) -> bool:
    ahora_ts = int(time.time()) if ahora is None else int(ahora)
    return expira_ts <= ahora_ts


def token_pagina(llave: bytes, lote_id: str, indice: int) -> str:
    """Compatibilidad para pruebas unitarias previas de derivación determinista."""
    firma = _base32(_hmac(llave, "pagina", f"{lote_id}:{indice}"), 20)
    return f"{lote_id}.{indice}.{firma}"


def leer_token_pagina(llave: bytes, token: str) -> tuple[str, int] | None:
    partes = token.split(".")
    if len(partes) != 3 or not partes[1].isdigit():
        return None
    lote_id, indice = partes[0], int(partes[1])
    if not hmac.compare_digest(token_pagina(llave, lote_id, indice), token):
        return None
    return lote_id, indice


def firmar_cotizacion(llave: bytes, hash_cotizacion: str, expira_ts: int) -> str:
    """Firma una cotización revisada (sin PII en el token) usando propósito separado `cotizacion`."""
    firma = _base32(_hmac(llave, "cotizacion", f"{expira_ts}:{hash_cotizacion}"), 24)
    return f"{int(expira_ts)}.{firma}"


def verificar_cotizacion(
    llave: bytes,
    token: str,
    hash_cotizacion: str,
    *,
    ahora: int | None = None,
) -> tuple[bool, str]:
    """Valida firma y vigencia de una cotización. Devuelve (ok, motivo)."""
    if not token or not isinstance(token, str):
        return False, "falta_cotizacion"
    partes = token.strip().split(".")
    if len(partes) != 2 or not partes[0].isdigit():
        return False, "cotizacion_invalida"
    expira_ts = int(partes[0])
    esperado = firmar_cotizacion(llave, hash_cotizacion, expira_ts)
    if not hmac.compare_digest(esperado, token.strip()):
        return False, "cotizacion_alterada"
    ahora_ts = int(time.time()) if ahora is None else int(ahora)
    if expira_ts < ahora_ts:
        return False, "cotizacion_expirada"
    return True, "ok"
