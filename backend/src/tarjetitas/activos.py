"""Validación de activos de marca subidos (logo / fondo) sin decodificar píxeles.

La normalización (escalar y re-codificar sin metadatos) ocurre en el navegador
con Canvas antes de subir; el servidor valida tamaño, firma mágica, formato y
dimensiones desde la cabecera, con tope estricto de 250 KiB por recurso. No se
usa Pillow porque el bundle Lambda (Python 3.12 ARM64, `Code.from_asset`)
no lo incluye verificado; por eso el servidor tampoco decodifica píxeles y un
archivo con cabecera válida pero píxeles corruptos simplemente no se pinta en
el navegador (la tarjeta cae al nombre visible, sin bloquear el regalo).

SVG, HTML, ejecutables y cualquier otro formato se rechazan siempre.
"""
from __future__ import annotations

import base64
import binascii
import re
import struct

from . import diseno as dmod

MAX_BYTES = dmod.MAX_ACTIVO_BYTES
MAX_PIXELES = dmod.MAX_ACTIVO_PIXELES
TIPOS_PERMITIDOS = ("logo", "fondo")


class ActivoInvalido(ValueError):
    """Imagen rechazada con mensaje mostrable al comercio."""


def _dimensiones_png(datos: bytes) -> tuple[int, int]:
    if len(datos) < 33 or datos[12:16] != b"IHDR":
        raise ActivoInvalido("El archivo PNG está dañado o incompleto.")
    ancho, alto = struct.unpack(">II", datos[16:24])
    return ancho, alto


def _dimensiones_jpeg(datos: bytes) -> tuple[int, int]:
    i = 2
    while i + 9 <= len(datos):
        if datos[i] != 0xFF:
            i += 1
            continue
        marcador = datos[i + 1]
        if marcador in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            alto, ancho = struct.unpack(">HH", datos[i + 5 : i + 9])
            return ancho, alto
        if marcador in (0xD8, 0x01) or 0xD0 <= marcador <= 0xD9:
            i += 2
            continue
        if i + 4 > len(datos):
            break
        largo = struct.unpack(">H", datos[i + 2 : i + 4])[0]
        if largo < 2:
            break
        i += 2 + largo
    raise ActivoInvalido("El archivo JPEG está dañado o incompleto.")


def _dimensiones_webp(datos: bytes) -> tuple[int, int]:
    tipo = datos[12:16]
    if tipo == b"VP8X" and len(datos) >= 30:
        ancho = int.from_bytes(datos[24:27], "little") + 1
        alto = int.from_bytes(datos[27:30], "little") + 1
        return ancho, alto
    if tipo == b"VP8 " and len(datos) >= 30 and datos[23:26] == b"\x9d\x01\x2a":
        ancho = struct.unpack("<H", datos[26:28])[0] & 0x3FFF
        alto = struct.unpack("<H", datos[28:30])[0] & 0x3FFF
        return ancho, alto
    if tipo == b"VP8L" and len(datos) >= 25 and datos[20] == 0x2F:
        bits = int.from_bytes(datos[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    raise ActivoInvalido("El archivo WebP está dañado o incompleto.")


def detectar_formato(datos: bytes) -> tuple[str, str, int, int]:
    """Devuelve (mime, extension, ancho, alto) o lanza ActivoInvalido."""
    if not datos:
        raise ActivoInvalido("La imagen llegó vacía.")
    if datos[:8] == b"\x89PNG\r\n\x1a\n":
        ancho, alto = _dimensiones_png(datos)
        return "image/png", "png", ancho, alto
    if datos[:3] == b"\xff\xd8\xff":
        ancho, alto = _dimensiones_jpeg(datos)
        return "image/jpeg", "jpg", ancho, alto
    if len(datos) >= 12 and datos[:4] == b"RIFF" and datos[8:12] == b"WEBP":
        ancho, alto = _dimensiones_webp(datos)
        return "image/webp", "webp", ancho, alto
    raise ActivoInvalido("Usa una imagen PNG, JPEG o WebP. SVG y otros formatos no se aceptan.")


_DATA_URL = re.compile(r"^data:(image/(?:png|jpeg|webp));base64,(.*)$", re.S)


def decodificar_cuerpo(crudo) -> bytes:
    """Acepta data URL del panel o base64 pelón; rechaza cualquier otra cosa."""
    if not isinstance(crudo, str) or not crudo.strip():
        raise ActivoInvalido("Falta la imagen por subir.")
    texto = crudo.strip()
    m = _DATA_URL.match(texto)
    if m:
        texto = m.group(2)
    elif texto.startswith("data:"):
        raise ActivoInvalido("Usa una imagen PNG, JPEG o WebP en base64.")
    # Tope antes de decodificar: 250 KiB binarios << base64 resultante.
    if len(texto) > int(MAX_BYTES * 4 / 3) + 4096:
        raise ActivoInvalido("La imagen normalizada supera 250 KiB; reduce su tamaño e inténtalo de nuevo.")
    try:
        datos = base64.b64decode(texto, validate=True)
    except (binascii.Error, ValueError):
        raise ActivoInvalido("La imagen no es base64 válido.") from None
    return datos


def validar_activo(crudo, tipo: str) -> dict:
    """Valida tipo, tamaño (antes y después), firma y dimensiones <= 18 MP."""
    tipo = str(tipo or "").strip().lower()
    if tipo not in TIPOS_PERMITIDOS:
        raise ActivoInvalido("El activo debe ser un logo o una imagen de fondo.")
    datos = decodificar_cuerpo(crudo)
    if len(datos) > MAX_BYTES:
        raise ActivoInvalido("La imagen normalizada supera 250 KiB; reduce su tamaño e inténtalo de nuevo.")
    mime, ext, ancho, alto = detectar_formato(datos)
    if ancho <= 0 or alto <= 0:
        raise ActivoInvalido("La imagen no tiene dimensiones válidas.")
    if ancho * alto > MAX_PIXELES:
        raise ActivoInvalido("La imagen supera 18 megapíxeles; elige una más pequeña.")
    return {
        "tipo": tipo,
        "contenido": datos,
        "content_type": mime,
        "extension": ext,
        "ancho": ancho,
        "alto": alto,
        "bytes": len(datos),
    }
