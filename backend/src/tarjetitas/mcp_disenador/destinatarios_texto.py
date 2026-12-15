"""Parseo de filas pegadas (TSV/CSV) igual que el panel Shopify."""
from __future__ import annotations

import re

from .. import dominio as d

_CABECERA = re.compile(r"^(nombre|cliente|destinatario)", re.I)
_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def parsear_destinatarios_texto(texto: str) -> dict:
    """Convierte texto multilínea (Excel/Sheets) en filas validables por el servidor."""
    lineas = [ln.strip() for ln in str(texto or "").splitlines() if ln.strip()]
    filas: list[dict] = []
    errores: list[str] = []
    montos_detectados: list[str] = []
    tels_vistos: dict[str, int] = {}
    correos_vistos: dict[str, int] = {}

    for idx, linea in enumerate(lineas):
        sep = "\t" if "\t" in linea else ","
        cols = [c.strip() for c in linea.split(sep)]
        if idx == 0 and cols and _CABECERA.match(cols[0] or ""):
            continue

        fila_num = len(filas) + 1
        nombre = (cols[0] if cols else "")[:60]
        tel_raw = cols[1] if len(cols) > 1 else ""
        correo = cols[2] if len(cols) > 2 else ""
        monto_str = cols[3] if len(cols) > 3 else ""

        whatsapp = ""
        if tel_raw:
            try:
                whatsapp = d.normalizar_telefono_mx(tel_raw)
            except d.ErrorValidacion as exc:
                errores.append(f"Fila {fila_num} ({nombre or 'sin nombre'}): {exc}")

        if whatsapp:
            if whatsapp in tels_vistos:
                errores.append(
                    f"Fila {fila_num}: WhatsApp {whatsapp} duplicado con fila {tels_vistos[whatsapp]}"
                )
            else:
                tels_vistos[whatsapp] = fila_num

        if correo:
            if not _CORREO.fullmatch(correo):
                errores.append(f"Fila {fila_num} ({nombre or 'sin nombre'}): correo inválido ({correo})")
            else:
                cl = correo.lower()
                if cl in correos_vistos:
                    errores.append(f"Fila {fila_num}: correo {correo} duplicado con fila {correos_vistos[cl]}")
                else:
                    correos_vistos[cl] = fila_num

        if monto_str:
            limpio = monto_str.replace("$", "").replace(",", "").replace(" ", "")
            if not re.fullmatch(r"\d+(\.\d{1,2})?", limpio) or float(limpio) <= 0:
                errores.append(f"Fila {fila_num} ({nombre or 'sin nombre'}): importe inválido ({monto_str})")
            else:
                montos_detectados.append(limpio)

        filas.append({"nombre": nombre, "whatsapp": whatsapp, "correo": correo, "monto_str": monto_str})

    return {
        "filas": filas,
        "errores": errores,
        "montos_detectados": montos_detectados,
        "nota": "Pega columnas nombre, WhatsApp, correo (opcional), importe (solo reparto manual).",
    }