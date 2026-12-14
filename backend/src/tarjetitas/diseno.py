"""Diseño de marca versionado por tienda y copia inmutable por lote.

El diseño es SOLO presentación: nombre visible, paleta, tipografía, plantilla,
referencias opacas a activos (logo/fondo) y dedicatoria de campaña. Nunca lleva
códigos, importes, URLs canjeables ni HTML/CSS del usuario.

Compatibilidad: las tiendas antiguas solo guardaban `nombre`, `color` y
`logo_url`; `diseno_desde_tienda` deriva un diseño v1 desde esos campos. Los
lotes antiguos sin `diseno` se siguen mostrando con esa derivación heredada.
"""
from __future__ import annotations

import re
import unicodedata

VERSION_DISENO = 1

PLANTILLAS = ("orbita", "jardin", "fiesta", "sello")
TIPOGRAFIAS = ("elegante", "moderna", "editorial")
BASES_LOGO = ("clara", "oscura")

# Las cinco paletas iniciales exactas del encargo (base, secundario, detalle).
PALETAS = {
    "ciruela": ("#29243B", "#604455", "#EFCA91"),
    "bosque": ("#063E38", "#387962", "#DCF497"),
    "petalo": ("#FFDDD8", "#F7A9AE", "#9F2548"),
    "noche": ("#182454", "#385EAE", "#91E7FB"),
    "arena": ("#FAF0D8", "#E6C697", "#9E4D29"),
}

MAX_NOMBRE_VISIBLE = 60
MAX_DEDICATORIA = 90
MAX_ACTIVO_BYTES = 250 * 1024
MAX_ACTIVO_PIXELES = 18_000_000

_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_ACTIVO_ID = re.compile(r"^[a-z0-9]{8,48}$")
# Nada de HTML, CSS, llaves de plantilla ni esquemas URL en texto visible.
_RE_PROHIBIDO = re.compile(r"<|>|&lt;|&gt;|\{\{|\}\}|javascript:|data:text|url\s*\(", re.I)


def limpiar_texto_visible(valor, maximo: int) -> str:
    """Texto plano seguro: sin controles, sin marcas HTML/CSS ni enlaces.

    Se elimina cualquier etiqueta residual y se colapsan espacios. Las tildes y
    caracteres especiales legítimos (p. ej. «María José», «Niño») se conservan.
    """
    texto = unicodedata.normalize("NFC", "" if valor is None else str(valor))
    texto = "".join(ch for ch in texto if ch == "\t" or (ord(ch) >= 32 and ord(ch) != 127))
    texto = re.sub(r"javascript\s*:", " ", texto, flags=re.I)
    texto = re.sub(r"url\s*\([^)]*\)", " ", texto, flags=re.I)
    texto = re.sub(r"data\s*:[^\s]*", " ", texto, flags=re.I)
    texto = re.sub(r"<[^>]*>", " ", texto)
    texto = texto.replace("<", " ").replace(">", " ").replace("{", " ").replace("}", " ")
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto[: int(maximo)]


def _color(valor, defecto: str) -> str:
    texto = str(valor or "").strip()
    return texto.upper() if _COLOR.match(texto) else defecto


def _activo_ref(crudo) -> dict:
    """Referencia inmutable a un activo propio: solo id opaco, jamás URL arbitraria."""
    if not isinstance(crudo, dict):
        return {"presente": False, "activo_id": None}
    activo_id = str(crudo.get("activo_id") or "").strip().lower()
    if crudo.get("presente") and _ACTIVO_ID.match(activo_id):
        return {"presente": True, "activo_id": activo_id}
    return {"presente": False, "activo_id": None}


def _entero_0_100(valor, defecto: int = 50) -> int:
    try:
        return max(0, min(100, int(round(float(valor)))))
    except (TypeError, ValueError):
        return defecto


def normalizar_diseno(crudo, *, base: dict | None = None) -> dict:
    """Valida y normaliza un diseño contra esquema cerrado y listas permitidas.

    `base` (marca guardada) aporta los valores ausentes. Lanza ValueError con
    mensaje mostrable si un campo PRESENTE es inválido (paleta/tipografía/
    plantilla fuera de lista), para que el panel corrija en vez de guardar basura.
    """
    crudo = crudo if isinstance(crudo, dict) else {}
    base = base if isinstance(base, dict) else {}

    def fusion(clave, defecto):
        return crudo[clave] if clave in crudo and crudo[clave] not in (None, "") else base.get(clave, defecto)

    nombre = limpiar_texto_visible(fusion("nombre_visible", base.get("nombre_visible", "")), MAX_NOMBRE_VISIBLE)
    plantilla = str(fusion("plantilla", "orbita")).strip().lower()
    if plantilla not in PLANTILLAS:
        raise ValueError("La plantilla debe ser una de: " + ", ".join(PLANTILLAS))
    tipografia = str(fusion("tipografia", "moderna")).strip().lower()
    if tipografia not in TIPOGRAFIAS:
        raise ValueError("La tipografía debe ser una de: " + ", ".join(TIPOGRAFIAS))

    paleta_cruda = crudo.get("paleta") if "paleta" in crudo else base.get("paleta")
    if paleta_cruda is None:
        paleta_cruda = list(PALETAS["ciruela"])
    if not isinstance(paleta_cruda, (list, tuple)) or len(paleta_cruda) != 3:
        raise ValueError("La paleta debe tener exactamente tres colores")
    paleta = []
    for i, c in enumerate(paleta_cruda):
        if not _COLOR.match(str(c or "").strip()):
            raise ValueError("Cada color de la paleta debe verse como #RRGGBB")
        paleta.append(str(c).strip().upper())

    logo_crudo = crudo.get("logo") if "logo" in crudo else base.get("logo") or {}
    logo = _activo_ref(logo_crudo)
    base_logo = str((logo_crudo or {}).get("base") if isinstance(logo_crudo, dict) else "" or "clara").lower()
    logo["base"] = base_logo if base_logo in BASES_LOGO else "clara"

    fondo_crudo = crudo.get("fondo") if "fondo" in crudo else base.get("fondo") or {}
    fondo = _activo_ref(fondo_crudo)
    fondo["pos_x"] = _entero_0_100((fondo_crudo or {}).get("pos_x", 50) if isinstance(fondo_crudo, dict) else 50)
    fondo["pos_y"] = _entero_0_100((fondo_crudo or {}).get("pos_y", 50) if isinstance(fondo_crudo, dict) else 50)
    fondo["limpio"] = bool((fondo_crudo or {}).get("limpio")) if isinstance(fondo_crudo, dict) else False

    dedicatoria = limpiar_texto_visible(crudo.get("dedicatoria", base.get("dedicatoria", "")), MAX_DEDICATORIA)

    return {
        "version": VERSION_DISENO,
        "nombre_visible": nombre,
        "plantilla": plantilla,
        "tipografia": tipografia,
        "paleta": paleta,
        "logo": logo,
        "fondo": fondo,
        "dedicatoria": dedicatoria,
    }


def diseno_legacy(tienda: dict | None) -> dict:
    """Diseño v1 derivado de los campos históricos nombre/color/logo_url."""
    t = tienda or {}
    color = _color(t.get("color"), "#C84B31")
    logo_url = str(t.get("logo_url") or "")
    return {
        "version": VERSION_DISENO,
        "nombre_visible": limpiar_texto_visible(t.get("nombre") or t.get("tienda") or "", MAX_NOMBRE_VISIBLE),
        "plantilla": "orbita",
        "tipografia": "moderna",
        "paleta": [color, color, color],
        "logo": {"presente": False, "activo_id": None, "base": "clara", "url_legada": logo_url if logo_url.startswith("https://") else ""},
        "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
        "dedicatoria": "",
    }


COLOR_INSTALACION = "#C84B31"


def es_tienda_sin_marca(tienda: dict | None) -> bool:
    """Tienda recién instalada: nunca guardó marca ni eligió color o logo.

    `guardar_instalacion` deja `color=#C84B31` por defecto. Ese color no lo eligió
    el comercio, así que no debe convertirse en una paleta de un solo tono.
    """
    t = tienda or {}
    if isinstance(t.get("diseno"), dict) and t.get("diseno"):
        return False
    if int(t.get("marca_version") or 0) > 0:
        return False
    if str(t.get("logo_url") or "").strip():
        return False
    color = str(t.get("color") or "").strip().upper()
    return color in ("", COLOR_INSTALACION)


def diseno_inicial(tienda: dict | None) -> dict:
    """Diseño de arranque con paleta completa (Ciruela), igual al del editor.

    Con una paleta de tres colores iguales, Órbita, Jardín, Fiesta y Sello dibujan
    sus ornamentos del mismo color que el fondo y la tarjeta se ve lisa.
    """
    t = tienda or {}
    return {
        "version": VERSION_DISENO,
        "nombre_visible": limpiar_texto_visible(t.get("nombre") or t.get("tienda") or "", MAX_NOMBRE_VISIBLE),
        "plantilla": "orbita",
        "tipografia": "elegante",
        "paleta": list(PALETAS["ciruela"]),
        "logo": {"presente": False, "activo_id": None, "base": "clara", "url_legada": ""},
        "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
        "dedicatoria": "",
    }


def diseno_desde_tienda(tienda: dict | None) -> dict:
    """Diseño efectivo de la tienda: el versionado si existe; si no, el legado.

    Una tienda recién instalada (sin marca guardada) recibe `diseno_inicial`.
    """
    t = tienda or {}
    if es_tienda_sin_marca(t):
        return diseno_inicial(t)
    guardado = t.get("diseno")
    if isinstance(guardado, dict) and guardado:
        try:
            efectivo = normalizar_diseno(guardado)
        except ValueError:
            return diseno_legacy(t)
        # La URL legada https se conserva solo como compatibilidad de lectura.
        if not efectivo["logo"].get("activo_id"):
            efectivo["logo"]["url_legada"] = str(t.get("logo_url") or "") if str(t.get("logo_url") or "").startswith("https://") else ""
        return efectivo
    return diseno_legacy(t)


def diseno_efectivo_lote(lote: dict | None, tienda: dict | None) -> dict:
    """Copia inmutable del lote si existe; lotes antiguos derivan de la tienda."""
    lote = lote or {}
    guardado = lote.get("diseno")
    if isinstance(guardado, dict) and guardado:
        try:
            return normalizar_diseno(guardado)
        except ValueError:
            pass
    return diseno_desde_tienda(tienda)


def luminancia(hex_color: str) -> float:
    def canal(i: int) -> float:
        v = int(hex_color[i : i + 2], 16) / 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    return 0.2126 * canal(1) + 0.7152 * canal(3) + 0.0722 * canal(5)


def contraste(a: str, b: str) -> float:
    la, lb = luminancia(a), luminancia(b)
    mayor, menor = max(la, lb), min(la, lb)
    return (mayor + 0.05) / (menor + 0.05)


def color_texto_para(base: str) -> str:
    """Negro puro o blanco, el que más contraste dé sobre `base` (siempre >= 4.5:1).

    Con #000/#FFF el peor caso teórico (luminancia ~0.179) da ~4.58:1 en ambos.
    """
    base = _color(base, "#29243B")
    return "#000000" if contraste(base, "#000000") >= contraste(base, "#FFFFFF") else "#FFFFFF"


def sin_dedicatoria(diseno: dict) -> dict:
    """Copia para persistir como marca de la tienda: la dedicatoria es del lote."""
    copia = {**diseno, "dedicatoria": ""}
    return copia


def referencias_activos_validas(diseno: dict, repo, tienda: str) -> dict:
    """Depura refs que no existan o sean de otra tienda (nunca bloquea el regalo).

    Si `repo` no implementa `activo`, las referencias se conservan tal cual
    (compatibilidad con dobles antiguos en pruebas).
    """
    if not hasattr(repo, "activo"):
        return diseno
    salida = dict(diseno)
    for clave in ("logo", "fondo"):
        ref = dict(salida.get(clave) or {})
        if ref.get("presente") and ref.get("activo_id"):
            activo = repo.activo(ref["activo_id"])
            if not activo or str(activo.get("tienda") or "") != str(tienda):
                ref["presente"] = False
                ref["activo_id"] = None
                salida[clave] = ref
    return salida
