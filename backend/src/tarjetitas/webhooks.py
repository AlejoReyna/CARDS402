"""Verificación de Standard Webhooks (https://www.standardwebhooks.com), que es lo que usa pey.

Firma: base64(HMAC-SHA256(llave, f"{webhook-id}.{webhook-timestamp}.{cuerpo}")),
encabezado `webhook-signature: v1,<firma> [v1,<firma> ...]`, llave `whsec_<base64>`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

TOLERANCIA_SEGUNDOS = 300


class FirmaInvalida(Exception):
    pass


def _llave(secreto: str) -> bytes:
    crudo = secreto[len("whsec_") :] if secreto.startswith("whsec_") else secreto
    try:
        return base64.b64decode(crudo, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise FirmaInvalida("secreto de webhook mal formado") from exc


def firmar(secreto: str, msg_id: str, timestamp: int, cuerpo: bytes) -> str:
    contenido = f"{msg_id}.{timestamp}.".encode() + cuerpo
    firma = hmac.new(_llave(secreto), contenido, hashlib.sha256).digest()
    return "v1," + base64.b64encode(firma).decode()


def verificar(secreto: str, encabezados: dict, cuerpo: bytes, ahora: int | None = None) -> str:
    """Devuelve el webhook-id si la firma es válida; si no, lanza FirmaInvalida."""
    h = {k.lower(): v for k, v in (encabezados or {}).items()}
    msg_id = h.get("webhook-id")
    ts = h.get("webhook-timestamp")
    firmas = h.get("webhook-signature")
    if not msg_id or not ts or not firmas:
        raise FirmaInvalida("faltan encabezados")
    try:
        ts_int = int(ts)
    except ValueError:
        raise FirmaInvalida("timestamp inválido") from None
    ahora = int(time.time()) if ahora is None else ahora
    if abs(ahora - ts_int) > TOLERANCIA_SEGUNDOS:
        raise FirmaInvalida("timestamp fuera de tolerancia")
    esperada = firmar(secreto, msg_id, ts_int, cuerpo).split(",", 1)[1]
    for parte in firmas.split(" "):
        version, _, valor = parte.partition(",")
        if version == "v1" and hmac.compare_digest(valor, esperada):
            return msg_id
    raise FirmaInvalida("firma no coincide")
