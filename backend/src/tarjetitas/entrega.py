"""Entrega asistida de tarjetas: WhatsApp (solo enlace personal, sin código en claro), correo y CSV.

Confidencialidad:
- Nunca expone códigos completos en URLs de WhatsApp, listados ni CSV por defecto.
- Cada tarjeta tiene un enlace individual revocable y con caducidad; al abrirlo se muestra enmascarado
  y el destinatario revela el código explícitamente.
"""
from __future__ import annotations

import csv
import io
import re
import urllib.parse

from . import diseno as dismod
from .codigos import codigo_tarjeta, enmascarar, token_enlace
from .dominio import formato_mxn


def mensaje_whatsapp(nombre: str | None, tienda_nombre: str, monto: int, url_tarjeta: str,
                     url_tienda: str, dedicatoria: str = "") -> str:
    """Mensaje personal para entrega asistida. Nunca incrusta el código completo en la URL."""
    saludo = f"¡Hola {nombre}!" if nombre else "¡Hola!"
    nota = dismod.limpiar_texto_visible(dedicatoria, dismod.MAX_DEDICATORIA)
    frase_nota = f"{nota} " if nota else ""
    return (
        f"{saludo} {tienda_nombre} te envió una tarjeta de regalo de {formato_mxn(monto)}. "
        f"{frase_nota}"
        f"Abre tu enlace personal para ver tu código y cómo usarla en {url_tienda}: {url_tarjeta}"
    )


def enlace_whatsapp(telefono: str | None, texto: str) -> str:
    digitos = re.sub(r"\D", "", telefono or "")
    if len(digitos) == 10:
        digitos = "52" + digitos
    elif len(digitos) == 13 and digitos.startswith("521"):
        digitos = "52" + digitos[3:]
    destino = digitos if len(digitos) >= 11 else ""
    return f"https://wa.me/{destino}?text={urllib.parse.quote(texto)}"


def enlace_correo(correo: str | None, asunto: str, texto: str) -> str:
    return "mailto:" + urllib.parse.quote(correo or "") + "?" + urllib.parse.urlencode(
        {"subject": asunto, "body": texto}, quote_via=urllib.parse.quote)


def indices_en_conflicto_gid(tarjetas: list[dict]) -> set[int]:
    """Devuelve índices de tarjetas con shopify_id duplicado o ausente pese a figurar emitidas."""
    conteo: dict[str, int] = {}
    for t in tarjetas:
        gid = str(t.get("shopify_id") or "").strip()
        if gid:
            conteo[gid] = conteo.get(gid, 0) + 1
    conflictos: set[int] = set()
    for t in tarjetas:
        gid = str(t.get("shopify_id") or "").strip()
        if gid and conteo.get(gid, 0) > 1:
            conflictos.add(t["indice"])
        elif t.get("estado") == "emitida" and not t.get("codigo_lo_genera_shopify") and not gid:
            conflictos.add(t["indice"])
    return conflictos


def entregas_del_lote(
    llave: bytes,
    lote: dict,
    tarjetas: list[dict],
    tienda: dict,
    base_url: str,
    *,
    prefijo_tarjeta: str = "/t/",
    incluir_codigo_en_claro: bool = False,
) -> list[dict]:
    salida = []
    # Nombre visible del snapshot del lote: la marca actual de la tienda no
    # reescribe mensajes de lotes ya creados. La URL canónica sí es de la tienda.
    diseno_lote = dismod.diseno_efectivo_lote(lote, tienda)
    nombre_tienda = diseno_lote.get("nombre_visible") or tienda.get("nombre") or tienda.get("tienda")
    url_tienda = tienda.get("url_publica") or f"https://{tienda.get('tienda')}"
    # Evitar ventana de entrega antes de concluir comprobaciones de unicidad/cierre de emisión
    en_emision = lote.get("estado") == "emitiendo"
    conflictos = indices_en_conflicto_gid(tarjetas)
    for t in tarjetas:
        if en_emision or t["indice"] in conflictos or t.get("estado") != "emitida":
            salida.append({"indice": t["indice"], "lista": False})
            continue
        if t.get("codigo_lo_genera_shopify"):
            salida.append({"indice": t["indice"], "lista": True, "plan_b": True,
                           "nota": "Shopify manda el código por correo a la dirección de la orden"})
            continue
        codigo = codigo_tarjeta(llave, lote["lote_id"], t["indice"])
        enlace_id = str(t.get("enlace_id") or "")
        enlace_expira = int(t.get("enlace_expira") or 0)
        revocado = bool(t.get("enlace_revocado"))
        if enlace_id and enlace_expira:
            tok = token_enlace(llave, lote["lote_id"], t["indice"], enlace_id, enlace_expira)
        else:
            # Fallback para tarjetas antiguas sin enlace_id
            from .codigos import token_pagina

            tok = token_pagina(llave, lote["lote_id"], t["indice"])
        url_tarjeta = f"{base_url}{prefijo_tarjeta}{tok}"
        texto = mensaje_whatsapp(
            t.get("nombre"), nombre_tienda, t["monto"], url_tarjeta, url_tienda,
            dedicatoria=diseno_lote.get("dedicatoria", ""),
        )
        item = {
            "indice": t["indice"],
            "lista": True,
            "enmascarado": enmascarar(codigo),
            "ultimos": codigo[-4:],
            "url_tarjeta": url_tarjeta,
            "token_tarjeta": tok,
            "enlace_expira": enlace_expira,
            "enlace_revocado": revocado,
            "revelada_en": t.get("revelada_en") or "",
            "whatsapp_enviado_en": t.get("whatsapp_enviado_en") or "",
            "mensaje_whatsapp": texto,
            "whatsapp": "" if revocado else enlace_whatsapp(t.get("whatsapp"), texto),
            "correo": "" if revocado else enlace_correo(t.get("correo"), f"Tu tarjeta de regalo de {nombre_tienda}", texto),
        }
        if incluir_codigo_en_claro:
            item["codigo"] = codigo
        salida.append(item)
    return salida


def csv_del_lote(
    lote: dict,
    tarjetas: list[dict],
    entregas: list[dict],
    *,
    incluir_codigos: bool = False,
    incluir_enlaces: bool = False,
) -> str:
    """Exporta CSV del lote. Por defecto omite códigos completos y enlaces canjeables."""
    por_indice = {e["indice"]: e for e in entregas}
    buf = io.StringIO()
    w = csv.writer(buf)
    cab = ["indice", "monto_mxn", "referencia_codigo", "estado", "nombre", "whatsapp", "correo", "enlace_revocado"]
    if incluir_enlaces:
        cab.append("url_tarjeta")
    w.writerow(cab)
    for t in tarjetas:
        e = por_indice.get(t["indice"], {})
        lista = bool(e.get("lista"))
        if not lista:
            ref = ""
        elif incluir_codigos:
            ref = e.get("codigo", "")
        else:
            ref = e.get("enmascarado", f"•••• {t.get('ultimos', '')}".strip())
        fila = [
            t["indice"],
            f"{t['monto'] // 100}.{t['monto'] % 100:02d}",
            ref,
            t.get("estado", ""),
            t.get("nombre", ""),
            t.get("whatsapp", ""),
            t.get("correo", ""),
            "si" if (t.get("enlace_revocado") or e.get("enlace_revocado")) else "no",
        ]
        if incluir_enlaces:
            fila.append("" if (not lista or e.get("enlace_revocado")) else e.get("url_tarjeta", ""))
        w.writerow(fila)
    return buf.getvalue()
