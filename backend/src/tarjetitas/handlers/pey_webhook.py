"""Lambda `pey_webhook`: POST /webhooks/pey/{cuenta}.

Verifica Standard Webhooks sobre los bytes originales, cuenta destino, método, referencia,
tienda, lote y monto exacto en centavos.
"""
from __future__ import annotations

import os

from .. import servicio as s
from ..pey import leer_evento
from ..shopify import DOMINIO_TIENDA
from ..webhooks import FirmaInvalida, verificar
from .comun import contexto, cuerpo_bytes, encabezados, json_resp, log


def handler(evento, _contexto=None):
    ctx = contexto()
    if (
        ctx.cfg.entorno == "simulacion"
        and ctx.cfg.tabla != "memoria-demo"
        and os.environ.get("DEMO_HABILITADO", "0").strip() == "1"
    ):
        return json_resp(403, {"error": "Webhook comercial bloqueado en entorno de demostración."})
    cuenta_ruta = ((evento.get("pathParameters") or {}).get("cuenta") or "").lower()
    if cuenta_ruta == s.CUENTA_TARJETITAS:
        cuenta, cred = s.CUENTA_TARJETITAS, ctx.secretos.pey_tarjetitas()
    elif DOMINIO_TIENDA.match(cuenta_ruta) and ctx.cfg.modo_vender_habilitado:
        cuenta, cred = f"tienda:{cuenta_ruta}", ctx.secretos.tienda(cuenta_ruta)
    else:
        return json_resp(404, {"error": "cuenta desconocida"})
    if not cred or not cred.get("webhook_secret"):
        return json_resp(404, {"error": "cuenta sin pey"})

    cuerpo = cuerpo_bytes(evento)
    try:
        webhook_id = verificar(cred["webhook_secret"], encabezados(evento), cuerpo)
    except FirmaInvalida as exc:
        log.warning({"evento": "firma_invalida", "cuenta": cuenta, "motivo": str(exc)})
        return json_resp(401, {"error": "firma inválida"})
    try:
        pago = leer_evento(cuerpo)
    except (ValueError, KeyError) as exc:
        log.warning({"evento": "webhook_mal_formado", "motivo": str(exc)})
        return json_resp(400, {"error": "evento inválido"})
    if pago is None:
        return json_resp(200, {"resultado": "ignorado"})

    servicio_id = pago.externos.get("servicio_id")
    try:
        if servicio_id and cuenta == s.CUENTA_TARJETITAS and ctx.cfg.modo_vender_habilitado:
            resultado = s.procesar_pago_servicio(ctx, pago, str(servicio_id), webhook_id)
        else:
            resultado = s.procesar_pago(ctx, pago, cuenta, webhook_id)
    except Exception as exc:  # noqa: BLE001
        log.exception({"evento": "webhook_error_transitorio", "tx": pago.transaction_id, "lote": pago.lote_id})
        return json_resp(500, {"error": "Error transitorio al persistir pago; reintentar."})
    log.info({"evento": "pago", "resultado": resultado, "tx": pago.transaction_id, "lote": pago.lote_id})
    # 200 también para duplicados, ignorados y pendiente_cotejo: pey no debe reintentar lo ya decidido.
    return json_resp(200, {"resultado": resultado})
