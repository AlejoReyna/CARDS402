"""Lambda `emisor`: emite las tarjetas pendientes de un lote. Se invoca de forma asíncrona."""
from __future__ import annotations

from .. import servicio as s
from .comun import contexto, log


def handler(evento, _contexto=None):
    lote_id = (evento or {}).get("lote_id")
    if not lote_id:
        return {"estado": "sin_lote"}
    resultado = s.emitir_lote(contexto(), str(lote_id))
    log.info({"evento": "emision", "lote": lote_id, **resultado})
    return resultado
