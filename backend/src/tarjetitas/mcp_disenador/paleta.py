"""Extrae paleta de logo (réplica de analizarPaletaLogo en panel.js)."""
from __future__ import annotations

import io
import math

from PIL import Image

from ..activos import ActivoInvalido, decodificar_cuerpo, validar_activo
from .. import diseno as dmod

_MAX_BASE64_ENTRADA = int(dmod.MAX_ACTIVO_BYTES * 4 / 3) + 8192


def _luminancia_rgb(rgb: tuple[float, float, float]) -> float:
    def canal(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * canal(r) + 0.7152 * canal(g) + 0.0722 * canal(b)


def _hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, round(x))):02X}" for x in rgb)


def _grupos_pixeles(img: Image.Image) -> tuple[list[tuple[tuple[float, float, float], int]], float, int]:
    px = img.convert("RGBA").load()
    w, h = img.size
    grupos: dict[int, list[float]] = {}
    count = 0
    brillo = 0.0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < 96:
                continue
            k = (r >> 5) * 64 + (g >> 5) * 8 + (b >> 5)
            grp = grupos.get(k)
            if grp is None:
                grp = [0.0, 0.0, 0.0, 0.0]
                grupos[k] = grp
            count += 1
            brillo += 0.2126 * r + 0.7152 * g + 0.0722 * b
            grp[0] += r
            grp[1] += g
            grp[2] += b
            grp[3] += 1
    todos = sorted(
        [((g[0] / g[3], g[1] / g[3], g[2] / g[3]), int(g[3])) for g in grupos.values() if g[3]],
        key=lambda t: t[1],
        reverse=True,
    )
    return todos, brillo, count


def analizar_paleta_desde_imagen(img: Image.Image) -> dict | None:
    todos, brillo, count = _grupos_pixeles(img)
    if not count or not todos:
        return None

    def sat(rgb: tuple[float, float, float]) -> float:
        return max(rgb) - min(rgb)

    cand = todos
    if sat(todos[0][0]) <= 26 and todos[0][1] / count >= 0.35 and any(sat(g[0]) > 26 for g in todos):
        cand = [g for g in todos if not (sat(g[0]) <= 26 and g[1] / count >= 0.2)] or todos

    a = (cand[0] if sat(cand[0][0]) > 26 else cand[0])[0]
    a_hex = _hex(a)
    lum = _luminancia_rgb((c / 255 for c in a))
    shade = 255.0 if lum > 0.24 else 0.0

    def tint(p: float) -> tuple[float, float, float]:
        return tuple(c * (1 - p) + p * shade for c in a)

    def dist(x: tuple[float, float, float], y: tuple[float, float, float]) -> float:
        return math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2])

    b_rgb = None
    for q, _n in cand:
        if dist(q, a) > 90 and sat(q) > 26:
            b_rgb = q
            break
    if b_rgb is None:
        b_rgb = tint(0.28)

    d_rgb = None
    for q, _n in cand:
        if dist(a, q) > 155 and dist(b_rgb, q) > 105:
            d_rgb = q
            break
    if d_rgb is None:
        d_rgb = tint(0.83)

    paleta = [_hex(a), _hex(b_rgb), _hex(d_rgb)]
    base_logo = "oscura" if brillo / count > 164 else "clara"
    return {"paleta": paleta, "base_logo": base_logo}


def paleta_desde_bytes(datos: bytes) -> dict:
    validado = validar_activo(
        __import__("base64").b64encode(datos).decode("ascii"),
        "logo",
    )
    img = Image.open(io.BytesIO(validado["contenido"]))
    extraida = analizar_paleta_desde_imagen(img)
    if not extraida:
        raise ActivoInvalido("No pudimos leer colores de esa imagen; edita la paleta manualmente.")
    return extraida


def paleta_desde_base64(crudo: str) -> dict:
    if len(crudo or "") > _MAX_BASE64_ENTRADA:
        raise ActivoInvalido("La imagen supera el tamaño máximo permitido antes de decodificar.")
    datos = decodificar_cuerpo(crudo)
    return paleta_desde_bytes(datos)