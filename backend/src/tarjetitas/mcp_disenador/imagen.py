"""Adaptador intercambiable para generación de fondos (Gemini / falso)."""
from __future__ import annotations

import hashlib
import io
import os
import re
import struct
import zlib
from typing import Protocol

from PIL import Image

from ..activos import ActivoInvalido, validar_activo

_PROMPT_PROHIBIDO = re.compile(
    r"\b(logo|logotipo|marca registrada|trademark|nike|adidas|coca.?cola|mcdonald|"
    r"persona real|rostro|celebridad|famoso|texto|letras|palabra|slogan|tipograf[ií]a en la imagen)\b",
    re.I,
)
_MAX_LADO = 1600


class ProveedorImagen(Protocol):
    def generar(self, prompt: str, ancho: int, alto: int) -> bytes: ...


def _png_solido(ancho: int, alto: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(tipo: bytes, datos: bytes) -> bytes:
        cuerpo = tipo + datos
        return struct.pack(">I", len(datos)) + cuerpo + struct.pack(">I", zlib.crc32(cuerpo) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    fila = b"\x00" + bytes(rgb) * ancho
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(fila * alto)) + chunk(b"IEND", b"")


def rechazar_prompt_inseguro(prompt: str) -> None:
    if _PROMPT_PROHIBIDO.search(prompt or ""):
        raise ActivoInvalido(
            "El prompt no puede pedir logos, marcas reconocibles, personas reales ni texto dentro de la imagen."
        )


def recodificar_fondo(datos: bytes, *, max_lado: int = _MAX_LADO) -> tuple[bytes, str]:
    """Escala ≤ max_lado, quita metadatos, devuelve PNG."""
    img = Image.open(io.BytesIO(datos)).convert("RGB")
    w, h = img.size
    esc = min(1.0, max_lado / max(w, h))
    if esc < 1.0:
        img = img.resize((max(1, int(w * esc)), max(1, int(h * esc))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png = buf.getvalue()
    validado = validar_activo(__import__("base64").b64encode(png).decode("ascii"), "fondo")
    return validado["contenido"], validado["content_type"]


class ProveedorFalso:
    """PNG determinista para pruebas sin red."""

    def generar(self, prompt: str, ancho: int, alto: int) -> bytes:
        rechazar_prompt_inseguro(prompt)
        h = hashlib.sha256((prompt or "").encode("utf-8")).digest()
        rgb = (h[0], h[1], h[2])
        lado = min(max(ancho, alto), _MAX_LADO)
        return _png_solido(max(64, lado), max(40, int(lado * 0.625)), rgb)


class GeminiProveedor:
    def __init__(self) -> None:
        llave = os.environ.get("GEMINI_API_KEY", "").strip()
        if not llave:
            raise ActivoInvalido("Falta GEMINI_API_KEY en el entorno para generar imágenes.")
        self._llave = llave
        self._modelo = os.environ.get("TARJETITAS_MCP_IMAGEN_MODELO", "imagen-3.0-generate-002").strip()

    def generar(self, prompt: str, ancho: int, alto: int) -> bytes:
        rechazar_prompt_inseguro(prompt)
        from google import genai
        from google.genai import types

        cliente = genai.Client(api_key=self._llave)
        resp = cliente.models.generate_images(
            model=self._modelo,
            prompt=prompt,
            config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="16:9"),
        )
        if not resp.generated_images:
            raise ActivoInvalido("El proveedor no devolvió ninguna imagen.")
        img = resp.generated_images[0].image
        if hasattr(img, "image_bytes") and img.image_bytes:
            raw = bytes(img.image_bytes)
        else:
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            raw = buf.getvalue()
        lado = min(max(ancho, alto), _MAX_LADO)
        return recodificar_fondo(raw, max_lado=lado)[0]


def obtener_proveedor() -> ProveedorImagen:
    if os.environ.get("TARJETITAS_MCP_IMAGEN", "").strip() == "1":
        try:
            return GeminiProveedor()
        except ActivoInvalido:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ActivoInvalido("No se pudo invocar el proveedor de imágenes.") from exc
    return ProveedorFalso()