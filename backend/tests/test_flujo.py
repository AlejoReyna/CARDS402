"""Flujo completo con DynamoDB y Secrets Manager simulados (moto), pey y Shopify falsos."""
import json
import time

from tarjetitas import dominio as d
from tarjetitas import servicio as s
from tarjetitas.handlers import app, emisor, pey_webhook, tarjeta
from tarjetitas.webhooks import firmar
from conftest import CLIENT_ID, TIENDA, WHSEC, WHSEC_TIENDA, evento_http, token_sesion


def api(metodo, ruta, cuerpo=None):
    r = app.handler(evento_http(metodo, ruta, cuerpo, token=token_sesion()))
    datos = json.loads(r["body"]) if r["headers"]["Content-Type"].startswith("application/json") else r["body"]
    return r["statusCode"], datos


def webhook(cuenta, evento, secreto=WHSEC, msg="msg_1"):
    cuerpo = json.dumps(evento).encode()
    ts = int(time.time())
    ev = evento_http("POST", f"/webhooks/pey/{cuenta}", cuerpo.decode(), path_params={"cuenta": cuenta},
                     headers={"webhook-id": msg, "webhook-timestamp": str(ts),
                              "webhook-signature": firmar(secreto, msg, ts, cuerpo)})
    r = pey_webhook.handler(ev)
    return r["statusCode"], json.loads(r["body"])


def pago(lote, tx="tx-1", monto=None):
    tipo = "codi.pn.payment_received" if lote["metodo"] == "push" else "codi.qr.payment_received"
    ev = {"type": tipo, "amount": (lote["monto_cobro"] if monto is None else monto) / 100, "transactionId": tx,
          "datePaid": int(time.time()), "metadata": {"externalMetadata": {"lote_id": lote["lote_id"]}}}
    if tipo == "codi.qr.payment_received":
        ev["codiQrId"] = lote["proveedor_id"]
    else:
        ev["transactionId"] = lote["proveedor_id"]
    return ev


def emitir_pendientes(ctx):
    while ctx.invocados:
        emisor.handler({"lote_id": ctx.invocados.pop(0)})


def test_panel_se_sirve_con_la_api_key(ctx):
    r = app.handler(evento_http("GET", f"/app/{CLIENT_ID}"))
    assert r["statusCode"] == 200 and f'content="{CLIENT_ID}"' in r["body"]
    assert "frame-ancestors" in r["headers"]["Content-Security-Policy"]
    assert app.handler(evento_http("GET", "/app/otra"))["statusCode"] == 404


def test_sin_token_no_entra(ctx):
    assert app.handler(evento_http("GET", "/api/estado"))["statusCode"] == 401


def test_instalacion_por_token_exchange(ctx):
    st, datos = api("GET", "/api/estado")
    assert st == 200 and datos["tienda"]["nombre"] == "Monetta" and datos["tienda"]["adeudo"] == 0
    assert ctx.repo.tienda(TIENDA)["access_token"] == "shpat_falso"


def test_vista_previa_no_escribe(ctx):
    st, r = api("POST", "/api/vista-previa", {"modo": "regalar", "n": 10, "total": "500", "reparto": "iguales"})
    assert st == 200 and r["reparto"][0]["texto"] == "10 × $50.00"
    assert r["cobro"] == 15000 and r["texto"] == "Tarjetas $500.00 + servicio $150.00"
    assert ctx.repo.lotes_de_tienda(TIENDA) == []
    st, r = api("POST", "/api/vista-previa", {"modo": "regalar", "n": 3, "total": "100", "reparto": "manual",
                                              "montos": ["50", "50", "10"]})
    assert st == 400 and "suman" in r["error"]


def test_lote_regalado_de_punta_a_punta(ctx):
    st, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 10, "total": "500", "reparto": "iguales",
                                       "destinatarios": [{"nombre": "Ana", "whatsapp": "81 1234 5678"}]})
    assert st == 201 and r["cobro"]["metodo"] == "qr" and r["lote"]["monto_cobro"] == 15000
    assert ctx.pey_falso.cred["api_key"] == "pey-llave-tarjetitas"
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)

    st, w = webhook("tarjetitas", pago(lote))
    assert (st, w["resultado"]) == (200, "emitir")
    emitir_pendientes(ctx)

    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == d.EMITIDO
    assert [t["monto"] for t in tarjetas] == [5000] * 10 and all(t["estado"] == "emitida" for t in tarjetas)
    assert len(ctx.shop_falsa.tarjetas) == 10

    st, det = api("GET", f"/api/lotes/{lote_id}")
    primera = det["tarjetas"][0]["entrega"]
    assert primera["whatsapp"].startswith("https://wa.me/528112345678?text=")
    assert "Monetta te manda una tarjeta de regalo de $50.00" in __import__("urllib.parse").parse.unquote(primera["whatsapp"])
    assert primera["codigo"] not in json.dumps(ctx.repo.lote(lote_id)[1])  # el código completo no se guarda

    pagina = tarjeta.handler({"pathParameters": {"token": primera["url_tarjeta"].rsplit("/", 1)[1]}})
    assert pagina["statusCode"] == 200 and "$50.00" in pagina["body"] and "https://monetta.mx" in pagina["body"]

    st, csv_txt = api("GET", f"/api/lotes/{lote_id}/csv")
    filas = csv_txt.strip().splitlines()
    assert len(filas) == 11 and filas[1].startswith("0,50.00,")


def test_webhook_repetido_no_emite_dos_veces(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales",
                                      "telefono_pago": "8112345678"})
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    assert lote["metodo"] == "push"
    assert webhook("tarjetitas", pago(lote), msg="a")[1]["resultado"] == "emitir"
    assert webhook("tarjetitas", pago(lote), msg="b")[1]["resultado"] == "duplicado"
    assert len(ctx.invocados) == 1
    emitir_pendientes(ctx)
    assert ctx.shop_falsa.llamadas == 2


def test_firma_mala_y_monto_que_no_cuadra(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales"})
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    assert webhook("tarjetitas", pago(lote), secreto=WHSEC_TIENDA)[0] == 401
    assert webhook("tarjetitas", pago(lote, monto=1))[1]["resultado"] == "monto_incorrecto"
    lote, _ = ctx.repo.lote(lote["lote_id"])
    assert lote["estado"] == d.PENDIENTE_PAGO and "no coincide" in lote["alerta"]
    assert ctx.invocados == []


def test_pago_a_la_cuenta_equivocada_se_ignora(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales"})
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    ctx.secretos.guardar_tienda(TIENDA, {"api_key": "x", "webhook_secret": WHSEC_TIENDA})
    assert webhook(TIENDA, pago(lote), secreto=WHSEC_TIENDA)[1]["resultado"] == "ignorado"


def test_falla_a_medio_lote_y_reintento(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 5, "total": "500", "reparto": "iguales"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    ctx.shop_falsa.fallar = {2, 4}
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == d.FALLO_PARCIAL
    assert [t["estado"] for t in tarjetas] == ["emitida", "emitida", "fallo", "emitida", "fallo"]

    ctx.shop_falsa.fallar = set()
    st, _ = api("POST", f"/api/lotes/{lote_id}/reintentar")
    assert st == 202
    emitir_pendientes(ctx)
    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == d.EMITIDO and len(ctx.shop_falsa.tarjetas) == 5
    assert ctx.shop_falsa.llamadas == 7  # 5 + solo las 2 que fallaron


def test_emisor_repetido_recupera_en_vez_de_duplicar(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 3, "total": "300", "reparto": "iguales"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    # Simula una segunda invocación tras un corte: se fuerza el estado y las tarjetas a pendiente.
    ctx.repo.cambiar_estado(lote_id, d.FALLO_PARCIAL, (d.EMITIDO,))
    for i in range(3):
        ctx.repo.actualizar_tarjeta(lote_id, i, estado="pendiente")
    s.emitir_lote(ctx, lote_id)
    _, tarjetas = ctx.repo.lote(lote_id)
    assert len(ctx.shop_falsa.tarjetas) == 3 and all(t["recuperada"] for t in tarjetas)


def test_vender_cobra_a_la_tienda_y_anota_la_tarifa(ctx):
    st, r = api("POST", "/api/lotes", {"modo": "vender", "n": 8, "total": "500", "reparto": "manual",
                                       "montos": ["100", "100", "50", "50", "50", "50", "50", "50"]})
    assert st == 400 and "no está conectada" in r["error"]

    st, r = api("POST", "/api/pey", {"api_key": "pey-de-monetta", "webhook_secret": WHSEC_TIENDA})
    assert st == 200 and r["webhook_url"].endswith(f"/webhooks/pey/{TIENDA}")
    st, r = api("POST", "/api/lotes", {"modo": "vender", "n": 8, "total": "500", "reparto": "manual",
                                       "montos": ["100", "100", "50", "50", "50", "50", "50", "50"],
                                       "comprador": "Aceros del Norte"})
    assert st == 201 and r["lote"]["monto_cobro"] == 50000
    assert ctx.pey_falso.cred["api_key"] == "pey-de-monetta"
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])

    assert webhook("tarjetitas", pago(lote))[1]["resultado"] == "ignorado"  # cuenta equivocada
    assert webhook(TIENDA, pago(lote), secreto=WHSEC_TIENDA)[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    lote, tarjetas = ctx.repo.lote(lote["lote_id"])
    assert lote["estado"] == d.EMITIDO and sorted(t["monto"] for t in tarjetas)[-2:] == [10000, 10000]
    assert ctx.repo.tienda(TIENDA)["adeudo"] == 12000

    st, serv = api("POST", "/api/servicio", {})
    assert st == 201 and serv["cobro"] == 12000
    ev = {"type": "codi.qr.payment_received", "amount": 120, "transactionId": "tx-serv", "codiQrId": "qr-x",
          "metadata": {"externalMetadata": {"servicio_id": serv["servicio_id"]}}}
    assert webhook("tarjetitas", ev)[1]["resultado"] == "servicio_pagado"
    assert webhook("tarjetitas", ev, msg="otra")[1]["resultado"] == "duplicado"
    assert ctx.repo.tienda(TIENDA)["adeudo"] == 0


def test_modo_demo_cobra_un_centavo(ctx, monkeypatch):
    monkeypatch.setenv("DEMO_CENT_MODE", "1")
    from tarjetitas.config import Config
    ctx.cfg = Config.desde_entorno()
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 10, "total": "500", "reparto": "iguales"})
    assert r["lote"]["monto_cobro"] == 1 and ctx.pey_falso.cobros[-1]["monto_centavos"] == 1
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    _, tarjetas = ctx.repo.lote(lote["lote_id"])
    assert [t["monto"] for t in tarjetas] == [5000] * 10


def test_lote_de_otra_tienda_no_se_ve(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 1, "total": "10", "reparto": "iguales"})
    otra = evento_http("GET", f"/api/lotes/{r['lote']['lote_id']}", token=token_sesion(tienda="otra.myshopify.com"))
    assert app.handler(otra)["statusCode"] == 404
