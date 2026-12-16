"""Flujo completo con DynamoDB y Secrets Manager simulados (moto), pey y Shopify falsos."""
import json
import time
import urllib.parse

import pytest

from tarjetitas import diseno as dmod
from tarjetitas import dominio as d
from tarjetitas import servicio as s
from tarjetitas.handlers import app, emisor, pey_webhook, tarjeta
from tarjetitas.webhooks import firmar
from conftest import CLIENT_ID, TIENDA, WHSEC, WHSEC_TIENDA, evento_http, token_sesion


def api(metodo, ruta, cuerpo=None, headers=None, token=None):
    r = app.handler(evento_http(metodo, ruta, cuerpo, token=token or token_sesion(), headers=headers))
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


def pago(lote, tx="tx-1", monto=None, tienda=None, num_ref=None):
    tipo = "codi.pn.payment_received" if lote["metodo"] == "push" else "codi.qr.payment_received"
    ext = {"lote_id": lote["lote_id"]}
    if tienda is not None:
        ext["tienda"] = tienda
    ev = {
        "type": tipo,
        "amount": (lote["monto_cobro"] if monto is None else monto) / 100,
        "transactionId": tx,
        "datePaid": int(time.time()),
        "metadata": {"externalMetadata": ext},
    }
    if num_ref is not None:
        ev["numRef"] = num_ref
    if tipo == "codi.qr.payment_received":
        ev["codiQrId"] = lote["proveedor_id"]
    else:
        ev["transactionId"] = lote.get("proveedor_id") or tx
    return ev


def emitir_pendientes(ctx):
    while ctx.invocados:
        emisor.handler({"lote_id": ctx.invocados.pop(0)})


def test_panel_se_sirve_con_la_api_key_y_csp_dinamico(ctx):
    r = app.handler(evento_http("GET", f"/app/{CLIENT_ID}", query={"shop": TIENDA}))
    assert r["statusCode"] == 200 and f'content="{CLIENT_ID}"' in r["body"]
    assert f"frame-ancestors https://admin.shopify.com https://{TIENDA};" == r["headers"]["Content-Security-Policy"]
    assert app.handler(evento_http("GET", "/app/otra"))["statusCode"] == 404


def test_sin_token_no_entra(ctx):
    assert app.handler(evento_http("GET", "/api/estado"))["statusCode"] == 401


def test_estado_expone_borrador_del_asistente_mcp(ctx):
    dis = dmod.normalizar_diseno({
        "nombre_visible": "Monetta",
        "plantilla": "sello",
        "tipografia": "elegante",
        "paleta": ["#2C1810", "#8B5A3C", "#F5E6D3"],
        "dedicatoria": "Gracias por elegirnos — un detalle para ti.",
    })
    ctx.repo.guardar_mcp_borrador(TIENDA, dis)
    st, datos = api("GET", "/api/estado")
    assert st == 200
    pack = datos.get("asistente_diseno")
    assert pack and pack["origen"] == "asistente"
    assert pack["diseno"]["plantilla"] == "sello"
    assert pack["diseno"]["dedicatoria"] == dis["dedicatoria"]
    st2, _ = api("POST", "/api/diseno/asistente/descartar")
    assert st2 == 200
    st3, datos3 = api("GET", "/api/estado")
    assert st3 == 200 and "asistente_diseno" not in datos3


def test_instalacion_por_token_exchange_guarda_token_en_secrets_manager(ctx):
    st, datos = api("GET", "/api/estado")
    assert st == 200 and datos["tienda"]["nombre"] == "Monetta" and datos["tienda"]["adeudo"] == 0
    # El token offline vive en Secrets Manager, NO en claro en DynamoDB
    assert "access_token" not in (ctx.repo.tienda(TIENDA) or {})
    assert ctx.secretos.token_shopify(TIENDA)["access_token"] == "shpat_falso"


def test_vista_previa_tres_regalos_no_escribe(ctx):
    st, r = api("POST", "/api/vista-previa", {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales"})
    assert st == 200
    assert [g["texto"] for g in r["reparto"]] == ["1 × $33.34", "2 × $33.33"]
    assert r["saldo_tarjetas"] == 10000 and r["tarifa"] == 0 and r["cobro"] == 1
    assert ctx.repo.lotes_de_tienda(TIENDA) == []
    st, r = api("POST", "/api/vista-previa", {"modo": "regalar", "n": 3, "total": "100", "reparto": "manual",
                                              "montos": ["50", "50", "10"]})
    assert st == 400 and "suman" in r["error"]


def test_lote_regalado_de_punta_a_punta_con_enlace_enmascarado_y_revelacion(ctx):
    st, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales",
        "telefono_pago": "8112345678",
        "destinatarios": [
            {"nombre": "Ana", "whatsapp": "81 1234 5678"},
            {"nombre": "Luis", "whatsapp": "+52 55 8765 4321"},
            {"nombre": "Sofía", "whatsapp": "3311223344"},
        ],
    }, headers={"Idempotency-Key": "lote-historia-1"})
    assert st == 201 and r["cobro"]["metodo"] == "push" and r["lote"]["monto_cobro"] == 1
    assert ctx.pey_falso.cobros[-1]["monto_centavos"] == 1
    assert ctx.pey_falso.cred["api_key"] == "pey-llave-tarjetitas"
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)

    st, w = webhook("tarjetitas", pago(lote))
    assert (st, w["resultado"]) == (200, "emitir")
    emitir_pendientes(ctx)

    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == d.EMITIDO
    assert [t["monto"] for t in tarjetas] == [3334, 3333, 3333]
    assert all(t["estado"] == "emitida" for t in tarjetas)
    assert len(ctx.shop_falsa.tarjetas) == 3

    st, det = api("GET", f"/api/lotes/{lote_id}")
    primera = det["tarjetas"][0]["entrega"]
    # Confidencialidad: el código completo NO sale en el API ni en WhatsApp ni en CSV por defecto
    assert "codigo" not in primera
    assert primera["enmascarado"].startswith("•••• ")
    wa_texto = urllib.parse.unquote(primera["whatsapp"])
    assert primera["whatsapp"].startswith("https://wa.me/528112345678?text=")
    assert "Monetta te envió una tarjeta de regalo de $33.34" in wa_texto
    assert "/t/" in wa_texto

    # GET /t/{token} devuelve vista enmascarada (sin revelar código en previsualizaciones de chat)
    tok = primera["token_tarjeta"]
    pagina = tarjeta.handler(evento_http("GET", f"/t/{tok}", path_params={"token": tok}))
    assert pagina["statusCode"] == 200 and "$33.34" in pagina["body"] and "Revelar código" in pagina["body"]
    assert pagina["headers"]["Cache-Control"] == "no-store"
    assert pagina["headers"]["Referrer-Policy"] == "no-referrer"

    # POST /t/{token}/revelar entrega el código completo explícitamente
    rev = tarjeta.handler(evento_http("POST", f"/t/{tok}/revelar", path_params={"token": tok}))
    assert rev["statusCode"] == 200
    rev_datos = json.loads(rev["body"])
    codigo_real = rev_datos["codigo"]
    assert len(codigo_real) == 16
    assert codigo_real not in pagina["body"]  # Nunca estuvo en claro en el GET
    assert codigo_real not in wa_texto        # Nunca estuvo en la URL de WhatsApp
    assert codigo_real not in json.dumps(ctx.repo.lote(lote_id)[1])  # Nunca se guardó en DynamoDB

    # CSV por defecto enmascara códigos
    st, csv_txt = api("GET", f"/api/lotes/{lote_id}/csv")
    filas = csv_txt.strip().splitlines()
    assert len(filas) == 4 and filas[1].startswith("0,33.34,•••• ")
    assert codigo_real not in csv_txt


def test_webhook_repetido_no_emite_dos_veces(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales",
                                      "telefono_pago": "8112345678"}, headers={"Idempotency-Key": "flujo-rep-1"})
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    assert lote["metodo"] == "push"
    assert webhook("tarjetitas", pago(lote), msg="a")[1]["resultado"] == "emitir"
    assert webhook("tarjetitas", pago(lote), msg="b")[1]["resultado"] == "duplicado"
    assert len(ctx.invocados) == 1
    emitir_pendientes(ctx)
    assert ctx.shop_falsa.llamadas == 2


def test_firma_mala_y_monto_que_no_cuadra(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales",
                                      "telefono_pago": "8112345678"}, headers={"Idempotency-Key": "flujo-firma-1"})
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    assert webhook("tarjetitas", pago(lote), secreto=WHSEC_TIENDA)[0] == 401
    assert webhook("tarjetitas", pago(lote, monto=2))[1]["resultado"] == "monto_incorrecto"
    lote, _ = ctx.repo.lote(lote["lote_id"])
    assert lote["estado"] == d.PENDIENTE_PAGO and "no coincide" in lote["alerta"]
    assert ctx.invocados == []


def test_falla_a_medio_lote_y_reintento(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales",
                                      "telefono_pago": "8112345678"}, headers={"Idempotency-Key": "flujo-falla-1"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    ctx.shop_falsa.fallar = {1}
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == d.FALLO_PARCIAL
    assert [t["estado"] for t in tarjetas] == ["emitida", "fallo", "emitida"]

    ctx.shop_falsa.fallar = set()
    st, _ = api("POST", f"/api/lotes/{lote_id}/reintentar")
    assert st == 202
    emitir_pendientes(ctx)
    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == d.EMITIDO and len(ctx.shop_falsa.tarjetas) == 3
    assert ctx.shop_falsa.llamadas == 4  # 3 + solo la 1 que falló


def test_emisor_repetido_recupera_en_vez_de_duplicar(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 3, "total": "300", "reparto": "iguales",
                                      "telefono_pago": "8112345678"}, headers={"Idempotency-Key": "flujo-emisor-1"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    ctx.repo.cambiar_estado(lote_id, d.FALLO_PARCIAL, (d.EMITIDO,))
    for i in range(3):
        ctx.repo.actualizar_tarjeta(lote_id, i, estado="pendiente", intentos=0)
    s.emitir_lote(ctx, lote_id)
    _, tarjetas = ctx.repo.lote(lote_id)
    assert len(ctx.shop_falsa.tarjetas) == 3 and all(t["recuperada"] for t in tarjetas)


def test_vender_y_qr_bloqueados_en_servidor_por_defecto(ctx):
    st, r = api("POST", "/api/vista-previa", {"modo": "vender", "n": 2, "total": "100", "reparto": "iguales"})
    assert st == 403 and r["codigo"] == "modo_vender_deshabilitado"
    st, _ = api("POST", "/api/pey", {"api_key": "k", "webhook_secret": WHSEC_TIENDA})
    assert st == 403
    st, _ = api("POST", "/api/servicio", {})
    assert st == 403
    # Sin teléfono (QR) también bloqueado mientras QR_HABILITADO=0
    st, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales"})
    assert st == 400 and "push" in r["error"].lower()


def test_lote_de_otra_tienda_no_se_ve(ctx):
    _, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 1, "total": "10", "reparto": "iguales",
                                      "telefono_pago": "8112345678"}, headers={"Idempotency-Key": "flujo-otra-1"})
    otra = evento_http("GET", f"/api/lotes/{r['lote']['lote_id']}", token=token_sesion(tienda="otra.myshopify.com"))
    assert app.handler(otra)["statusCode"] == 404


@pytest.mark.parametrize("total_pesos", ["50", "100", "500", "777", "890", "1000"])
def test_cobro_codi_siempre_es_un_centavo_y_acredita_saldo_completo(ctx, total_pesos):
    total_centavos = d.pesos_a_centavos(total_pesos)
    st, r = api("POST", "/api/lotes", {
        "modo": "regalar",
        "n": 2,
        "total": total_pesos,
        "reparto": "iguales",
        "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": f"fijo-001-{total_pesos}"})
    assert st == 201
    assert r["lote"]["total"] == total_centavos
    assert r["lote"]["monto_cobro"] == 1
    assert r["resumen"]["cobro"] == 1
    assert r["resumen"]["cobro_texto"] == "$0.01"
    assert ctx.pey_falso.cobros[-1]["monto_centavos"] == 1

    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    st_w, w = webhook("tarjetitas", pago(lote, monto=1), msg=f"msg-001-{total_pesos}")
    assert (st_w, w["resultado"]) == (200, "emitir")
    emitir_pendientes(ctx)

    lote_final, tarjetas = ctx.repo.lote(lote_id)
    assert lote_final["estado"] == d.EMITIDO
    assert sum(t["monto"] for t in tarjetas) == total_centavos
    assert sum(t["monto"] for t in ctx.shop_falsa.tarjetas.values()) == total_centavos
