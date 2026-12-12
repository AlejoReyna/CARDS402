"""Entrega de las tarjetas: mensaje de WhatsApp (enlace wa.me), correo (mailto) y CSV."""
from __future__ import annotations

import csv
import io
import re
import urllib.parse

from .codigos import agrupar_codigo, codigo_tarjeta, token_pagina
from .dominio import formato_mxn


def mensaje(nombre: str | None, tienda_nombre: str, monto: int, codigo: str, url_tienda: str,
            url_tarjeta: str) -> str:
    saludo = f"¡Hola {nombre}!" if nombre else "¡Hola!"
    return (
        f"{saludo} {tienda_nombre} te manda una tarjeta de regalo de {formato_mxn(monto)}. "
        f"Tu código: {agrupar_codigo(codigo)}. Úsala al pagar en {url_tienda}. "
        f"Tu tarjeta: {url_tarjeta}"
    )


def enlace_whatsapp(telefono: str | None, texto: str) -> str:
    digitos = re.sub(r"\D", "", telefono or "")
    if len(digitos) == 10:
        digitos = "52" + digitos
    destino = digitos if len(digitos) >= 11 else ""
    return f"https://wa.me/{destino}?text={urllib.parse.quote(texto)}"


def enlace_correo(correo: str | None, asunto: str, texto: str) -> str:
    return "mailto:" + urllib.parse.quote(correo or "") + "?" + urllib.parse.urlencode(
        {"subject": asunto, "body": texto}, quote_via=urllib.parse.quote)


def entregas_del_lote(llave: bytes, lote: dict, tarjetas: list[dict], tienda: dict, base_url: str) -> list[dict]:
    salida = []
    nombre_tienda = tienda.get("nombre") or tienda.get("tienda")
    url_tienda = tienda.get("url_publica") or f"https://{tienda.get('tienda')}"
    for t in tarjetas:
        if t.get("estado") != "emitida":
            salida.append({"indice": t["indice"], "lista": False})
            continue
        if t.get("codigo_lo_genera_shopify"):
            salida.append({"indice": t["indice"], "lista": True, "plan_b": True,
                           "nota": "Shopify manda el código por su correo a la dirección de la orden"})
            continue
        codigo = codigo_tarjeta(llave, lote["lote_id"], t["indice"])
        url_tarjeta = f"{base_url}/t/{token_pagina(llave, lote['lote_id'], t['indice'])}"
        texto = mensaje(t.get("nombre"), nombre_tienda, t["monto"], codigo, url_tienda, url_tarjeta)
        salida.append({
            "indice": t["indice"], "lista": True, "codigo": codigo, "url_tarjeta": url_tarjeta,
            "whatsapp": enlace_whatsapp(t.get("whatsapp"), texto),
            "correo": enlace_correo(t.get("correo"), f"Tu tarjeta de regalo de {nombre_tienda}", texto),
        })
    return salida


def csv_del_lote(lote: dict, tarjetas: list[dict], entregas: list[dict]) -> str:
    por_indice = {e["indice"]: e for e in entregas}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["indice", "monto_mxn", "codigo", "estado", "nombre", "whatsapp", "correo", "url_tarjeta"])
    for t in tarjetas:
        e = por_indice.get(t["indice"], {})
        w.writerow([t["indice"], f"{t['monto'] // 100}.{t['monto'] % 100:02d}",
                    e.get("codigo", ""), t.get("estado", ""), t.get("nombre", ""), t.get("whatsapp", ""),
                    t.get("correo", ""), e.get("url_tarjeta", "")])
    return buf.getvalue()
