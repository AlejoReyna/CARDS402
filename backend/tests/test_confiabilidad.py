"""Pruebas de confiabilidad financiera, carreras, recuperación, topes, piloto y confidencialidad (P0-B)."""
import base64
import hashlib
import hmac
import json
import time
from dataclasses import replace

import pytest

from tarjetitas import dominio as d
from tarjetitas import servicio as s
from tarjetitas.codigos import token_enlace
from tarjetitas.handlers import app, emisor, pey_webhook, tarjeta
from tarjetitas.webhooks import firmar
from conftest import CLIENT_SECRET, TIENDA, WHSEC, evento_http, token_sesion
from test_flujo import api, emitir_pendientes, pago, webhook


def test_idempotencia_doble_clic_y_conflicto_de_intencion(ctx):
    payload = {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    st1, r1 = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": "doble-clic-1"})
    st2, r2 = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": "doble-clic-1"})
    assert st1 == 201 and st2 == 200 and r2["idempotente"] is True
    assert r1["lote"]["lote_id"] == r2["lote"]["lote_id"]
    assert len(ctx.pey_falso.cobros) == 1  # Solo 1 push a pey

    # Misma clave con distinto contenido -> 409 Conflict
    st3, r3 = api("POST", "/api/lotes", {**payload, "total": "200"}, headers={"Idempotency-Key": "doble-clic-1"})
    assert st3 == 409 and r3["codigo"] == "conflicto_idempotencia"
    assert len(ctx.pey_falso.cobros) == 1


def test_timeout_pey_marca_cobro_incierto_y_concilia_sin_segundo_push(ctx):
    ctx.pey_falso.modo_error = "incierto"
    st, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "timeout-1"})
    assert st == 201
    assert r["lote"]["estado"] == d.COBRO_INCIERTO
    assert r["cobro"]["incierto"] is True
    assert len(ctx.pey_falso.cobros) == 1

    # Reintentar misma clave devuelve el mismo lote incierto sin reenviar push
    st2, r2 = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "timeout-1"})
    assert st2 == 200 and r2["lote"]["lote_id"] == r["lote"]["lote_id"] and len(ctx.pey_falso.cobros) == 1

    # Si luego llega confirmación vía webhook firmado + consulta oficial GET /transaction/{id} (SIN editar proveedor_id a mano)
    lote_id = r["lote"]["lote_id"]
    lote_inc, _ = ctx.repo.lote(lote_id)
    assert not lote_inc.get("proveedor_id")
    tx_real = "tx-timeout-real"
    st_w, w = webhook("tarjetitas", {
        "type": "codi.pn.payment_received",
        "amount": lote_inc["monto_cobro"] / 100,
        "transactionId": tx_real,
        "numRef": lote_inc["num_ref"],
        "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}},
    }, msg="msg-timeout-conciliar")
    assert st_w == 200 and w["resultado"] == "pendiente_cotejo"

    ctx.pey_falso.modo_error = None
    ctx.pey_falso.transacciones[tx_real] = {
        "id": tx_real,
        "status": "PAID",
        "amount": lote_inc["monto_cobro"] / 100,
        "currency": "MXN",
        "paymentMethod": "CODI",
        "payableType": "API_CODI_PN",
        "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}, "numRef": lote_inc["num_ref"]},
    }
    st3, conc = api("POST", f"/api/lotes/{lote_id}/conciliar")
    assert st3 == 200 and conc["resultado"] == "emitir" and conc["estado"] == d.PAGADO
    emitir_pendientes(ctx)
    lote_fin, _ = ctx.repo.lote(lote_id)
    assert lote_fin["estado"] == d.EMITIDO


def test_rechazo_pey_libera_tope_acumulado(ctx):
    ctx.pey_falso.modo_error = "rechazo"
    st, _ = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 2, "total": "500", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "rechazo-1"})
    assert st == 502
    assert ctx.repo.tope_acumulado(TIENDA) == 0


def test_webhook_temprano_antes_de_guardar_proveedor_id_se_conserva_y_coteja(ctx):
    """Simula la carrera donde el webhook llega antes de que crear_lote ejecute guardar_cobro_del_lote."""
    webhook_res = []

    def enviar_webhook_durante_cobro(kw):
        lote_id = kw["metadata"]["lote_id"]
        ev = {
            "type": "codi.pn.payment_received",
            "amount": kw["monto_centavos"] / 100,
            "transactionId": "tx-push-1",
            "numRef": kw["num_ref"],
            "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}},
        }
        st_w, w = webhook("tarjetitas", ev, msg="msg-temprano")
        webhook_res.append((st_w, w))
        # En este punto aún no existe proveedor_id -> NO emite anticipadamente
        assert w["resultado"] == "pendiente_cotejo"
        assert ctx.invocados == []

    ctx.pey_falso.on_cobrar = enviar_webhook_durante_cobro
    st, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "wh-temprano-1"})
    assert st == 201 and len(webhook_res) == 1
    # Tras guardar proveedor_id, crear_lote drenó automáticamente el webhook temprano y disparó emisión
    assert r["lote"]["estado"] == d.PAGADO
    assert len(ctx.invocados) == 1
    emitir_pendientes(ctx)
    lote_fin, tarjetas = ctx.repo.lote(r["lote"]["lote_id"])
    assert lote_fin["estado"] == d.EMITIDO and len(tarjetas) == 3


def test_webhook_tardio_o_erroneo_no_revierte_exito(ctx):
    _, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "wh-tardio-1"})
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    assert webhook("tarjetitas", pago(lote), msg="ok")[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    # Evento tardío con otro tx y monto malo no altera EMITIDO
    st, w = webhook("tarjetitas", pago(lote, tx="tx-tardio", monto=999), msg="tardio")
    assert st == 200 and w["resultado"] in ("duplicado", "estado_invalido")
    lote_fin, _ = ctx.repo.lote(lote["lote_id"])
    assert lote_fin["estado"] == d.EMITIDO


def test_caida_entre_registrar_pago_e_invocar_emisor_es_recuperable(ctx):
    def fallar_invoke(_lote_id):
        raise RuntimeError("Lambda invoke falló por red")

    ctx.invocar_emisor = fallar_invoke
    _, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "caida-emisor-1"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    st, w = webhook("tarjetitas", pago(lote))
    assert (st, w["resultado"]) == (200, "emitir")

    # El pago quedó duradero en PAGADO con trabajo_pendiente=True y alerta visible
    lote_post, _ = ctx.repo.lote(lote_id)
    assert lote_post["estado"] == d.PAGADO and lote_post["trabajo_pendiente"] is True
    assert "Recuperar" in lote_post.get("alerta", "")

    # Recuperamos desde el panel (/reintentar) una vez que el emisor vuelve a estar disponible
    ctx.invocar_emisor = ctx.invocados.append
    st_r, rr = api("POST", f"/api/lotes/{lote_id}/reintentar")
    assert st_r == 202 and rr["estado"] == "reintentando"
    emitir_pendientes(ctx)
    lote_fin, tarjetas = ctx.repo.lote(lote_id)
    assert lote_fin["estado"] == d.EMITIDO and len(tarjetas) == 3


def test_emitiendo_estancado_y_exclusion_concurrente_de_workers(ctx):
    _, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "estancado-1"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    webhook("tarjetitas", pago(lote))

    ahora = int(time.time())
    # Worker 1 adquiere el lease y deja el lote en EMITIENDO
    assert ctx.repo.adquirir_lease_emision(lote_id, "worker-1", ahora, 120) is True
    # Worker 2 intenta emitir mientras el lease de worker-1 sigue vigente -> bloqueado
    res2 = s.emitir_lote(ctx, lote_id, worker_id="worker-2", ahora_ts=ahora + 10)
    assert res2["nota"] == "emision_en_curso"
    assert ctx.shop_falsa.llamadas == 0

    # Una vez expirado el lease (emitiendo estancado), Worker 2 recupera y completa las 2 tarjetas
    res3 = s.emitir_lote(ctx, lote_id, worker_id="worker-2", ahora_ts=ahora + 200)
    assert res3["estado"] == d.EMITIDO and res3["emitidas"] == 2
    assert ctx.shop_falsa.llamadas == 2


def test_entornos_piloto_topes_y_apagado_de_emergencia(ctx):
    # En produccion sin habilitación explícita: bloqueado por defecto
    ctx.cfg = replace(ctx.cfg, entorno="produccion", operacion_real_habilitada=False)
    st, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    })
    assert st == 403 and r["codigo"] == "operacion_real_deshabilitada"

    # En staging solo lectura: vista previa funciona, crear lote bloqueado
    ctx.cfg = replace(ctx.cfg, entorno="staging", staging_solo_lectura=True, tiendas_autorizadas=(TIENDA,))
    st_p, _ = api("POST", "/api/vista-previa", {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales"})
    assert st_p == 200
    st_c, rc = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    })
    assert st_c == 403 and rc["codigo"] == "staging_solo_lectura"

    # Piloto habilitado pero moneda != MXN -> bloqueado ANTES de cobrar
    ctx.cfg = replace(
        ctx.cfg, entorno="produccion", staging_solo_lectura=False,
        operacion_real_habilitada=True, cobro_real_habilitado=True, emision_real_habilitada=True,
        piloto_habilitado=True, piloto_vigencia_hasta="2099-01-01T00:00:00Z",
        tiendas_autorizadas=(TIENDA,), operadores_autorizados=("42",),
    )
    ctx.repo.guardar_instalacion(TIENDA, "app-monetta-staging-123", {"nombre": "Monetta", "moneda": "USD", "scopes": ["write_gift_cards"]})
    st_m, rm = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    })
    assert st_m == 400 and rm["codigo"] == "moneda_invalida" and len(ctx.pey_falso.cobros) == 0

    # Operador no autorizado -> bloqueado ANTES de cobrar
    ctx.repo.guardar_instalacion(TIENDA, "app-monetta-staging-123", {"nombre": "Monetta", "moneda": "MXN", "scopes": ["write_gift_cards"]})
    st_op, rop = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, token=token_sesion(sub="999"))
    assert st_op == 403 and rop["codigo"] == "operador_no_autorizado" and len(ctx.pey_falso.cobros) == 0

    # Tope acumulado atómico (con cotización revisada y clave de idempotencia)
    ctx.cfg = replace(ctx.cfg, tope_acumulado_centavos=15000, tope_lote_centavos=15000, tope_tarjeta_centavos=15000)
    payload_tope = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    st_vp, vp = api("POST", "/api/vista-previa", payload_tope)
    assert st_vp == 200 and vp.get("cotizacion_token")
    st_ok, r_ok = api(
        "POST", "/api/lotes",
        {**payload_tope, "cotizacion_token": vp["cotizacion_token"]},
        headers={"Idempotency-Key": "tope-ok-1"},
    )
    assert st_ok == 201
    st_cap, rcap = api(
        "POST", "/api/lotes",
        {**payload_tope, "cotizacion_token": vp["cotizacion_token"]},
        headers={"Idempotency-Key": "tope-cap-2"},
    )
    assert st_cap == 400 and rcap["codigo"] == "tope_acumulado_excedido"

    # Si se activa apagado de emergencia y llega un pago real ya hecho -> conserva evidencia en REVISION_MANUAL
    ctx.cfg = replace(ctx.cfg, apagado_emergencia=True)
    lote_pend, _ = ctx.repo.lote(r_ok["lote"]["lote_id"])
    st_w, w = webhook("tarjetitas", pago(lote_pend))
    assert (st_w, w["resultado"]) == (200, "revision_manual")
    lote_ev, _ = ctx.repo.lote(lote_pend["lote_id"])
    assert lote_ev["estado"] == d.REVISION_MANUAL and ctx.repo.cobro_procesado(lote_pend["proveedor_id"])


def test_revocacion_expiracion_y_desinstalacion_shopify(ctx):
    _, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "revoc-1"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)

    _, det = api("GET", f"/api/lotes/{lote_id}")
    tok = det["tarjetas"][0]["entrega"]["token_tarjeta"]

    # Enlace expirado -> HTTP 410
    llave = ctx.secretos.llave_codigos()
    _, tarjetas = ctx.repo.lote(lote_id)
    tok_viejo = token_enlace(llave, lote_id, 0, tarjetas[0]["enlace_id"], int(time.time()) - 10)
    resp_exp = tarjeta.handler(evento_http("GET", f"/t/{tok_viejo}", path_params={"token": tok_viejo}))
    assert resp_exp["statusCode"] == 410 and "expir" in resp_exp["body"].lower()

    # Revocar enlace desde el panel -> aviso explícito y GET/POST devuelven 410
    st_rev, r_rev = api("POST", f"/api/lotes/{lote_id}/tarjetas/0/revocar")
    assert st_rev == 200 and r_rev["enlace_revocado"] is True and "no cancela" in r_rev["aviso"].lower()
    assert tarjeta.handler(evento_http("GET", f"/t/{tok}", path_params={"token": tok}))["statusCode"] == 410
    assert tarjeta.handler(evento_http("POST", f"/t/{tok}/revelar", path_params={"token": tok}))["statusCode"] == 410

    # Webhook app/uninstalled firmado invalida token offline y marca desinstalada
    cuerpo = json.dumps({"myshopify_domain": TIENDA}).encode()
    firma = base64.b64encode(hmac.new(CLIENT_SECRET.encode(), cuerpo, hashlib.sha256).digest()).decode()
    resp_un = app.handler(evento_http(
        "POST", "/webhooks/shopify/uninstalled", cuerpo.decode(),
        headers={"x-shopify-hmac-sha256": firma, "x-shopify-shop-domain": TIENDA},
    ))
    assert resp_un["statusCode"] == 200
    assert ctx.repo.tienda(TIENDA)["instalacion_activa"] is False
    assert ctx.secretos.token_shopify(TIENDA) is None


def test_fallo_intermedio_dynamodb_durante_emision_se_recupera_sin_duplicar(ctx, monkeypatch):
    _, r = api("POST", "/api/lotes", {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
    }, headers={"Idempotency-Key": "fallo-ddb-1"})
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    webhook("tarjetitas", pago(lote))

    orig_actualizar = ctx.repo.actualizar_tarjeta
    fallo_inyectado = {"hecho": False}

    def actualizar_con_fallo_en_segunda(lid, indice, **campos):
        if indice == 1 and campos.get("estado") == d.T_EMITIDA and not fallo_inyectado["hecho"]:
            fallo_inyectado["hecho"] = True
            raise RuntimeError("Fallo intermedio simulado en DynamoDB al guardar tarjeta #2")
        return orig_actualizar(lid, indice, **campos)

    monkeypatch.setattr(ctx.repo, "actualizar_tarjeta", actualizar_con_fallo_en_segunda)
    # La 1ª corrida falla al persistir la tarjeta #2 (ya creada en Shopify!)
    with pytest.raises(RuntimeError, match="DynamoDB"):
        s.emitir_lote(ctx, lote_id, worker_id="w-1", ahora_ts=1_700_000_000)

    # Restauramos DynamoDB y recuperamos tras vencer el lease -> concilia la tarjeta #2 existente sin duplicarla
    monkeypatch.setattr(ctx.repo, "actualizar_tarjeta", orig_actualizar)
    res = s.emitir_lote(ctx, lote_id, worker_id="w-2", ahora_ts=1_700_000_500)
    assert res["estado"] == d.EMITIDO and res["emitidas"] == 3
    assert len(ctx.shop_falsa.tarjetas) == 3  # Exactamente 3 tarjetas en Shopify, cero duplicadas
    _, tarjetas = ctx.repo.lote(lote_id)
    assert tarjetas[1]["recuperada"] is True

