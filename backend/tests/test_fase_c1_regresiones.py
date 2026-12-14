"""Pruebas de regresión Fase C1: reproducen todos los defectos financieros P0 y de aislamiento."""
from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest

from tarjetitas import dominio as d
from tarjetitas import servicio as s
from tarjetitas.emisores import EmisorGiftCardApi, ResultadoEmision, TarjetaAEmitir
from tarjetitas.handlers import app, comun, emisor, pey_webhook
from tarjetitas.shopify import AdminGraphQL, ErrorShopify
from conftest import CLIENT_ID, CLIENT_SECRET, TIENDA, WHSEC, evento_http, token_sesion
from test_flujo import api, emitir_pendientes, pago, webhook


def _activar_piloto(ctx, **overrides):
    base = dict(
        entorno="produccion",
        staging_solo_lectura=False,
        operacion_real_habilitada=True,
        cobro_real_habilitado=True,
        emision_real_habilitada=True,
        piloto_habilitado=True,
        piloto_vigencia_hasta="2099-01-01T00:00:00Z",
        tiendas_autorizadas=(TIENDA,),
        operadores_autorizados=("42",),
        tope_tarjeta_centavos=50_000,
        tope_lote_centavos=100_000,
        tope_acumulado_centavos=100_000,
    )
    base.update(overrides)
    ctx.cfg = replace(ctx.cfg, **base)


def _cotizar(payload: dict, token: str | None = None):
    st, r = api("POST", "/api/vista-previa", payload, token=token)
    assert st == 200, r
    return r


# ---------------------------------------------------------------------------
# PASO 2: Vinculación de vista previa con cobro (cotización firmada HMAC)
# ---------------------------------------------------------------------------
def test_c1_cotizacion_rechaza_cambio_de_tarifa_y_alteracion_antes_de_pey(ctx):
    _activar_piloto(ctx)
    payload = {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales",
        "telefono_pago": "8112345678",
        "destinatarios": [
            {"nombre": "Ana", "whatsapp": "8112345678"},
            {"nombre": "Luis", "whatsapp": "5587654321"},
            {"nombre": "Sofía", "whatsapp": "3311223344"},
        ],
    }
    previa = _cotizar(payload)
    assert previa.get("cotizacion_token"), "vista-previa debe emitir cotizacion_token firmado"

    # 1) Cambia la tarifa del servidor entre vista previa ($45) y creación ($60) -> rechazar antes de pey
    ctx.cfg = replace(ctx.cfg, tarifa_centavos=2000)
    st, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "cot-tarifa-1"},
    )
    assert st in (400, 409) and len(ctx.pey_falso.cobros) == 0

    # 2) Alterar destinatarios o cantidad frente a la cotización -> rechazar antes de pey
    ctx.cfg = replace(ctx.cfg, tarifa_centavos=1500)
    st2, _ = api(
        "POST", "/api/lotes",
        {**payload, "n": 1, "destinatarios": [{"nombre": "Ana", "whatsapp": "8112345678"}],
         "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "cot-alterada-1"},
    )
    assert st2 in (400, 409) and len(ctx.pey_falso.cobros) == 0

    # 3) Sin cotizacion_token en piloto productivo -> rechazar antes de pey
    st3, _ = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": "cot-faltante-1"})
    assert st3 == 400 and len(ctx.pey_falso.cobros) == 0


def test_c1_reintento_idempotente_funciona_aunque_expire_cotizacion(ctx):
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    assert previa.get("cotizacion_token")
    st1, r1 = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "cot-reintento-1"},
    )
    assert st1 == 201 and len(ctx.pey_falso.cobros) == 1

    # Reintento con misma clave e intención pero token expirado/alterado devuelve el lote original sin 2º push
    st2, r2 = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": "1.EXPIRADA"},
        headers={"Idempotency-Key": "cot-reintento-1"},
    )
    assert st2 == 200 and r2["idempotente"] is True and r2["lote"]["lote_id"] == r1["lote"]["lote_id"]
    assert len(ctx.pey_falso.cobros) == 1


# ---------------------------------------------------------------------------
# PASO 3: Idempotencia obligatoria, lectura fuerte y reservas recuperables
# ---------------------------------------------------------------------------
def test_c1_rechaza_solicitudes_sin_idempotency_key_o_excesivas(ctx):
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    cuerpo = {**payload, "cotizacion_token": previa.get("cotizacion_token", "")}

    st1, _ = api("POST", "/api/lotes", cuerpo)
    st2, _ = api("POST", "/api/lotes", cuerpo)
    assert st1 == 400 and st2 == 400 and len(ctx.pey_falso.cobros) == 0

    # Sin truncamiento silencioso: clave > 120 chars se rechaza
    st3, _ = api("POST", "/api/lotes", cuerpo, headers={"Idempotency-Key": "k" * 121})
    assert st3 == 400 and len(ctx.pey_falso.cobros) == 0


def test_c1_conflicto_idempotencia_con_lectura_obsoleta_no_envia_segundo_push(ctx, monkeypatch):
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    cuerpo = {**payload, "cotizacion_token": previa.get("cotizacion_token", "")}

    st1, _ = api("POST", "/api/lotes", cuerpo, headers={"Idempotency-Key": "stale-read-1"})
    assert st1 == 201 and len(ctx.pey_falso.cobros) == 1

    # Simular que tras ConditionalCheckFailedException la lectura devuelve vacío (lectura obsoleta)
    orig_get_item = ctx.repo.t.get_item

    def get_item_obsoleto(*args, **kwargs):
        key = kwargs.get("Key") or {}
        if str(key.get("PK", "")).startswith("IDEM#"):
            return {}
        return orig_get_item(*args, **kwargs)

    monkeypatch.setattr(ctx.repo.t, "get_item", get_item_obsoleto)
    st2, _ = api("POST", "/api/lotes", cuerpo, headers={"Idempotency-Key": "stale-read-1"})
    assert st2 == 409 and len(ctx.pey_falso.cobros) == 1


def test_c1_caida_al_guardar_lote_no_consume_cupo_ni_bloquea_reintento(ctx, monkeypatch):
    _activar_piloto(ctx, tope_acumulado_centavos=10_000, tope_lote_centavos=10_000, tope_tarjeta_centavos=10_000)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    cuerpo = {**payload, "cotizacion_token": previa.get("cotizacion_token", "")}

    orig_crear = ctx.repo.crear_lote

    def fallar_persistencia(_lote, _tarjetas):
        raise RuntimeError("Fallo DynamoDB al persistir lote")

    monkeypatch.setattr(ctx.repo, "crear_lote", fallar_persistencia)
    st1, _ = api("POST", "/api/lotes", cuerpo, headers={"Idempotency-Key": "fallo-persist-1"})
    assert st1 == 500
    assert len(ctx.pey_falso.cobros) == 0
    assert ctx.repo.tope_acumulado(TIENDA) == 0

    # Al restaurarse DynamoDB, reintentar con la MISMA clave funciona sin 409 ni cupo agotado
    monkeypatch.setattr(ctx.repo, "crear_lote", orig_crear)
    st2, r2 = api("POST", "/api/lotes", cuerpo, headers={"Idempotency-Key": "fallo-persist-1"})
    assert st2 == 201 and len(ctx.pey_falso.cobros) == 1
    assert ctx.repo.tope_acumulado(TIENDA) == 10_000


# ---------------------------------------------------------------------------
# PASO 4: Políticas financieras y autorización centralizada de operador
# ---------------------------------------------------------------------------
def test_c1_no_cobra_si_emision_real_esta_deshabilitada(ctx):
    _activar_piloto(ctx, emision_real_habilitada=False)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    st, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "sin-emision-1"},
    )
    assert st == 403 and r["codigo"] == "emision_real_deshabilitada"
    assert len(ctx.pey_falso.cobros) == 0


def test_c1_lista_vacia_de_operadores_bloquea_produccion_y_otro_operador_no_accede_a_entregas(ctx):
    # Lista vacía de operadores en producción -> bloqueado
    _activar_piloto(ctx, operadores_autorizados=())
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    st_vacio, r_vacio = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": "op-vacio-1"})
    assert st_vacio == 403 and len(ctx.pey_falso.cobros) == 0

    # Operador autorizado ("42") crea y emite un lote
    _activar_piloto(ctx, operadores_autorizados=("42",))
    previa = _cotizar(payload, token=token_sesion(sub="42"))
    st_ok, r_ok = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "op-42-ok"},
        token=token_sesion(sub="42"),
    )
    assert st_ok == 201
    lote_id = r_ok["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    assert webhook("tarjetitas", pago(lote))[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)

    # Operador NO autorizado ("999") de la MISMA tienda no puede consultar, descargar CSV, revocar ni editar marca
    tok_otro = token_sesion(sub="999")
    assert api("GET", "/api/lotes", token=tok_otro)[0] == 403
    assert api("GET", f"/api/lotes/{lote_id}", token=tok_otro)[0] == 403
    assert api("GET", f"/api/lotes/{lote_id}/csv", token=tok_otro)[0] == 403
    assert api("POST", f"/api/lotes/{lote_id}/tarjetas/0/revocar", token=tok_otro)[0] == 403
    assert api("POST", f"/api/lotes/{lote_id}/tarjetas/0/enviado", token=tok_otro)[0] == 403
    assert api("POST", f"/api/lotes/{lote_id}/conciliar", token=tok_otro)[0] == 403
    assert api("POST", f"/api/lotes/{lote_id}/reintentar", token=tok_otro)[0] == 403
    assert api("POST", "/api/marca", {"nombre": "Hack", "color": "#000000"}, token=tok_otro)[0] == 403

    # CSV predeterminado de producción NO contiene enlaces canjeables (/t/)
    st_csv, csv_txt = api("GET", f"/api/lotes/{lote_id}/csv", token=token_sesion(sub="42"))
    assert st_csv == 200 and "/t/" not in csv_txt


# ---------------------------------------------------------------------------
# PASO 5: Cobro incierto recuperable SIN escribir proveedor_id a mano + validación estricta pey
# ---------------------------------------------------------------------------
def test_c1_timeout_pey_concilia_con_webhook_y_consulta_oficial_sin_edicion_manual(ctx):
    _activar_piloto(ctx)
    ctx.pey_falso.modo_error = "incierto"
    payload = {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    st, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "timeout-real-c1"},
    )
    assert st == 201 and r["lote"]["estado"] == d.COBRO_INCIERTO
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    assert not lote.get("proveedor_id")

    # Llega webhook firmado con transacción real mientras el lote no tiene proveedor_id
    tx_real = "01JTIMEOUTREAL000000000001"
    ev_wh = {
        "type": "codi.pn.payment_received",
        "amount": lote["monto_cobro"] / 100,
        "transactionId": tx_real,
        "numRef": lote["num_ref"],
        "datePaid": int(time.time()),
        "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}},
    }
    st_w, w = webhook("tarjetitas", ev_wh, msg="msg-timeout-wh")
    assert st_w == 200 and w["resultado"] == "pendiente_cotejo"

    # Ahora GET /transaction/{id} confirma la transacción con contrato OpenAPI completo (SIN editar DynamoDB!)
    ctx.pey_falso.modo_error = None
    ctx.pey_falso.transacciones[tx_real] = {
        "id": tx_real,
        "status": "PAID",
        "amount": lote["monto_cobro"] / 100,
        "currency": "MXN",
        "paymentMethod": "CODI",
        "payableType": "API_CODI_PN",
        "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}, "numRef": lote["num_ref"]},
    }
    st_c, conc = api("POST", f"/api/lotes/{lote_id}/conciliar")
    assert st_c == 200 and conc["resultado"] == "emitir" and conc["estado"] == d.PAGADO
    assert len(ctx.pey_falso.cobros) == 1
    emitir_pendientes(ctx)
    lote_fin, tarjetas = ctx.repo.lote(lote_id)
    assert lote_fin["estado"] == d.EMITIDO and len(tarjetas) == 2


@pytest.mark.parametrize("caso,mutacion", [
    ("currency_usd", lambda tx, lid: {**tx, "currency": "USD"}),
    ("id_diferente", lambda tx, lid: {**tx, "id": "01JOTROID00000000000000009"}),
    ("method_card", lambda tx, lid: {**tx, "paymentMethod": "CARD"}),
    ("payable_link", lambda tx, lid: {**tx, "payableType": "PAYMENT_LINK"}),
    ("metadata_otro_lote", lambda tx, lid: {**tx, "metadata": {"externalMetadata": {"lote_id": "otro-lote", "tienda": TIENDA}}}),
    ("metadata_otra_tienda", lambda tx, lid: {**tx, "metadata": {"externalMetadata": {"lote_id": lid, "tienda": "ajena.myshopify.com"}}}),
    ("monto_distinto", lambda tx, lid: {**tx, "amount": 999}),
])
def test_c1_conciliacion_rechaza_transacciones_incompatibles(ctx, caso, mutacion):
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": f"neg-{caso}"},
    )
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    prov_id = lote["proveedor_id"]
    tx_valida = {
        "id": prov_id,
        "status": "PAID",
        "amount": lote["monto_cobro"] / 100,
        "currency": "MXN",
        "paymentMethod": "CODI",
        "payableType": "API_CODI_PN",
        "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}},
    }
    ctx.pey_falso.transacciones[prov_id] = mutacion(tx_valida, lote_id)
    st_c, conc = api("POST", f"/api/lotes/{lote_id}/conciliar")
    assert st_c == 200 and conc["resultado"] != "emitir", f"Caso {caso} no debió emitir: {conc}"
    assert ctx.invocados == [] and len(ctx.shop_falsa.tarjetas) == 0


def test_c1_webhook_exige_bank_account_id_si_esta_configurada(ctx):
    # Configura bank_account_id en el secreto de pey
    sec_app = ctx.secretos.app()
    sec_app["pey"]["bank_account_id"] = "01JCUENTAOBLIGATORIA000001"
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "bank-req-1"},
    )
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])

    # Webhook SIN bankAccountId cuando el push exigió cuenta -> NO emite
    ev_sin_banco = pago(lote)
    st1, w1 = webhook("tarjetitas", ev_sin_banco, msg="sin-banco")
    assert st1 == 200 and w1["resultado"] != "emitir" and ctx.invocados == []

    # Webhook con otra cuenta -> NO emite
    ev_otro_banco = {**ev_sin_banco, "bankAccountId": "01JOTRACUENTA0000000000002"}
    st2, w2 = webhook("tarjetitas", ev_otro_banco, msg="otro-banco")
    assert st2 == 200 and w2["resultado"] != "emitir" and ctx.invocados == []


# ---------------------------------------------------------------------------
# PASO 6: Bloqueos coherentes y fencing ante worker atrasado
# ---------------------------------------------------------------------------
def test_c1_worker_atrasado_no_puede_sobrescribir_tarjeta_emitida_por_worker_posterior(ctx):
    assert ctx.cfg.lease_emision_segundos >= 300, "lease debe cubrir timeout de Lambda emisor (300s)"
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "fencing-1"},
    )
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    assert webhook("tarjetitas", pago(lote))[1]["resultado"] == "emitir"

    t0 = 1_800_000_000
    assert ctx.repo.adquirir_lease_emision(lote_id, "worker-A", t0, ctx.cfg.lease_emision_segundos)
    assert ctx.repo.reclamar_tarjeta(lote_id, 0, "worker-A", t0, ctx.cfg.lease_emision_segundos, 5)

    # Worker B recupera tras vencer el lease y completa 3/3
    t_exp = t0 + ctx.cfg.lease_emision_segundos + 60
    res_b = s.emitir_lote(ctx, lote_id, worker_id="worker-B", ahora_ts=t_exp)
    assert res_b["estado"] == d.EMITIDO and res_b["emitidas"] == 3

    # Worker A atrasado intenta escribir un fallo en tarjeta 0 -> debe ser rechazado por fencing
    ok_write = ctx.repo.actualizar_tarjeta(
        lote_id, 0, estado=d.T_FALLO, error="error tardío de worker-A", lock_expira=0, worker_id="worker-A",
    )
    assert ok_write is False
    lote_fin, tarjetas_fin = ctx.repo.lote(lote_id)
    assert lote_fin["estado"] == d.EMITIDO
    assert all(t["estado"] == d.T_EMITIDA for t in tarjetas_fin)


# ---------------------------------------------------------------------------
# PASO 7: Renovación de token vencido en emisor + invariantes estrictas Shopify
# ---------------------------------------------------------------------------
def test_c1_emisor_renueva_token_offline_vencido_antes_de_emitir(ctx, monkeypatch):
    _activar_piloto(ctx)
    tokens_usados = []

    def refresh_falso(tienda, cid, sec, ref_tok, http=None):
        assert tienda == TIENDA and ref_tok == "shprt_valido"
        return {
            "access_token": "shpat_renovado",
            "expires_in": 3600,
            "refresh_token": "shprt_rotado",
            "refresh_token_expires_in": 7776000,
        }

    class EmisorEspia:
        def __call__(self, tienda_dict):
            tokens_usados.append(tienda_dict.get("access_token"))
            return ctx.shop_falsa

    monkeypatch.setattr(s, "refrescar_token_shopify", refresh_falso)
    ctx.fabrica_emisor = EmisorEspia()

    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "refresh-emisor-1"},
    )
    # Ahora el token vence antes de que se ejecute la Lambda emisor en segundo plano (sin sesión activa)
    ahora = int(time.time())
    ctx.secretos.guardar_token_shopify(
        TIENDA, CLIENT_ID, "shpat_vencido",
        refresh_token="shprt_valido", expires_at=ahora - 60, refresh_token_expires_at=ahora + 86400,
    )
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)

    assert tokens_usados == ["shpat_renovado"]
    assert ctx.secretos.token_shopify(TIENDA)["access_token"] == "shpat_renovado"
    assert ctx.secretos.token_shopify(TIENDA)["refresh_token"] == "shprt_rotado"


def test_c1_shopify_id_duplicado_o_importe_incompatible_no_declara_lote_emitido(ctx):
    # 1) EmisorGiftCardApi rechaza respuesta con moneda/importe incompatibles
    class AdminIncompatible:
        def ejecutar(self, query, variables=None):
            return {
                "giftCardCreate": {
                    "giftCard": {
                        "id": "gid://shopify/GiftCard/777",
                        "lastCharacters": "NPQR",
                        "note": "Tarjetitas lote L1 #0",
                        "initialValue": {"amount": "999.00", "currencyCode": "USD"},
                    },
                    "userErrors": [],
                }
            }

    with pytest.raises(ErrorShopify):
        EmisorGiftCardApi(AdminIncompatible()).emitir(TarjetaAEmitir("L1", 0, 5000, "ABCDEFGHJKLMNPQR", "MXN"))

    # 2) Si un emisor devuelve el MISMO shopify_id para 3 tarjetas, el lote NO puede quedar EMITIDO
    _activar_piloto(ctx)

    class EmisorIdRepetido:
        def __call__(self, _tienda):
            return self

        def emitir(self, t):
            return ResultadoEmision("gid://shopify/GiftCard/DUPLICADO", t.codigo[-4:])

    ctx.fabrica_emisor = EmisorIdRepetido()
    payload = {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa.get("cotizacion_token", "")},
        headers={"Idempotency-Key": "id-dup-1"},
    )
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    lote_fin, tarjetas_fin = ctx.repo.lote(lote_id, consistente=True)
    assert lote_fin["estado"] != d.EMITIDO
    assert lote_fin["estado"] == d.REVISION_MANUAL
    assert all(t["estado"] == d.T_REVISION_MANUAL and t.get("enlace_revocado") for t in tarjetas_fin)

    # Resultado para el comercio y destinatario: ninguna tarjeta entregable en detalle, CSV ni /t/{token}
    from tarjetitas.codigos import token_enlace
    from tarjetitas.handlers import tarjeta as h_tarjeta

    st_det, detalle = api("GET", f"/api/lotes/{lote_id}")
    assert st_det == 200
    assert all(not (t.get("entrega") or {}).get("lista") for t in detalle["tarjetas"])

    st_csv, csv_txt = api("GET", f"/api/lotes/{lote_id}/csv")
    assert st_csv == 200 and ",emitida," not in csv_txt and "••••" not in csv_txt

    llave = ctx.secretos.llave_codigos()
    for t in tarjetas_fin:
        tok = token_enlace(llave, lote_id, t["indice"], t.get("enlace_id") or "e1", int(t.get("enlace_expira") or (int(time.time()) + 3600)))
        assert h_tarjeta._resolver_tarjeta(ctx, tok)[-1] != "ok"
        r_get = h_tarjeta.handler(evento_http("GET", f"/t/{tok}", path_params={"token": tok}))
        r_rev = h_tarjeta.handler(evento_http("POST", f"/t/{tok}/revelar", path_params={"token": tok}))
        assert r_get["statusCode"] in (404, 410) and r_rev["statusCode"] in (404, 410)


# ---------------------------------------------------------------------------
# PASO 8: Aislamiento estructural de entorno simulacion
# ---------------------------------------------------------------------------
def test_c1_entorno_simulacion_bloquea_estructuralmente_clientes_comerciales(aws, monkeypatch):
    monkeypatch.setenv("ENTORNO", "simulacion")
    monkeypatch.setenv("TABLE_NAME", "tarjetitas-simulacion")
    monkeypatch.setenv("APP_SECRET_ID", "tarjetitas/simulacion/app")
    monkeypatch.setenv("STORE_SECRET_PREFIX", "tarjetitas/simulacion/tienda/")
    monkeypatch.setenv("OPERACION_REAL_HABILITADA", "1")
    monkeypatch.setenv("COBRO_REAL_HABILITADO", "1")
    monkeypatch.setenv("EMISION_REAL_HABILITADA", "1")

    ctx_sim = comun.construir_contexto()
    with pytest.raises(d.ErrorPolitica, match="simulacion"):
        ctx_sim.fabrica_pey({"api_key": "ficticia"})
    with pytest.raises(d.ErrorPolitica, match="simulacion"):
        ctx_sim.fabrica_emisor({"tienda": TIENDA})


def test_c1_demo_lambda_bloquea_rutas_comerciales_y_webhooks_directos(ctx, monkeypatch):
    monkeypatch.setenv("DEMO_HABILITADO", "1")
    r_app = app.handler(evento_http("GET", "/app", query={"shop": TIENDA}))
    assert r_app["statusCode"] == 403
    r_api = app.handler(evento_http("GET", "/api/lotes", headers={"Authorization": f"Bearer {token_sesion()}"}))
    assert r_api["statusCode"] == 403
    r_wh = pey_webhook.handler(evento_http("POST", "/webhooks/pey/tarjetitas", {}, path_params={"cuenta": "tarjetitas"}))
    assert r_wh["statusCode"] == 403


def test_c1_webhook_error_transitorio_dynamodb_devuelve_500(ctx, monkeypatch):
    _activar_piloto(ctx)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "wh-500-1"},
    )
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])

    def _boom(*_a, **_kw):
        raise RuntimeError("DynamoDB ProvisionedThroughputExceededException")

    monkeypatch.setattr(ctx.repo, "registrar_pago", _boom)
    st_w, _ = webhook("tarjetitas", pago(lote))
    assert st_w == 500


def test_c1_multiples_candidatos_o_consulta_ausente_en_cobro_incierto(ctx):
    _activar_piloto(ctx)
    ctx.pey_falso.modo_error = "incierto"
    payload = {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    st, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "inc-multi-1"},
    )
    assert st == 201
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)

    # 1) Un webhook llega, pero GET /transaction/{id} no devuelve datos todavía -> pendiente_confirmacion, 0 emisiones
    ev1 = pago(lote, tx="tx-cand-1")
    st_w1, w1 = webhook("tarjetitas", ev1, msg="wh-cand-1")
    assert st_w1 == 200 and w1["resultado"] == "pendiente_cotejo"
    st_c1, c1 = api("POST", f"/api/lotes/{lote_id}/conciliar", {})
    assert st_c1 == 200 and c1["resultado"] == "pendiente_confirmacion" and ctx.shop_falsa.llamadas == 0

    # 2) Llega un segundo candidato incompatible -> escala a REVISION_MANUAL con 0 emisiones
    ev2 = pago(lote, tx="tx-cand-2")
    st_w2, w2 = webhook("tarjetitas", ev2, msg="wh-cand-2")
    assert st_w2 == 200 and w2["resultado"] == "pendiente_cotejo"
    st_c2, c2 = api("POST", f"/api/lotes/{lote_id}/conciliar", {})
    assert st_c2 == 200 and c2["estado"] == d.REVISION_MANUAL and ctx.shop_falsa.llamadas == 0


def test_c1_intentos_agotados_escalan_revision_manual_y_enlace_revocado_permanece_revocado(ctx):
    _activar_piloto(ctx, max_intentos_tarjeta=2)
    payload = {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "max-int-1"},
    )
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    ctx.shop_falsa.fallar.add(1)
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)

    # Revocamos el enlace de la tarjeta 0 ya emitida y comprobamos que un reintento no lo reabre
    st_rev, _ = api("POST", f"/api/lotes/{lote_id}/tarjetas/0/revocar", {})
    assert st_rev == 200

    # Segundo fallo agota max_intentos_tarjeta=2 -> tarjeta 1 y lote pasan a REVISION_MANUAL
    s.emitir_lote(ctx, lote_id, worker_id="w-agotar")
    lote_fin, tarjetas_fin = ctx.repo.lote(lote_id)
    t1 = next(t for t in tarjetas_fin if t["indice"] == 0)
    t2 = next(t for t in tarjetas_fin if t["indice"] == 1)
    assert t1["enlace_revocado"] is True
    assert t2["estado"] == d.T_REVISION_MANUAL
    assert lote_fin["estado"] == d.REVISION_MANUAL


def test_c1_error_auth_token_viejo_no_borra_token_nuevo_y_entorno_desconocido_falla_seguro(ctx, monkeypatch):
    from tarjetitas.config import Config

    ctx.secretos.guardar_token_shopify(TIENDA, CLIENT_ID, "shpat_nuevo_ok", refresh_token="shprt_nuevo")
    # Un worker con token viejo intenta invalidar: solo_si_token evita borrar el token nuevo
    ctx.secretos.invalidar_token_shopify(TIENDA, solo_si_token="shpat_viejo_expirado")
    actual = ctx.secretos.token_shopify(TIENDA, forzar_lectura=True)
    assert actual is not None and actual["access_token"] == "shpat_nuevo_ok"

    # Entorno desconocido falla de forma segura
    monkeypatch.setenv("ENTORNO", "desconocido_mal_configurado")
    with pytest.raises(ValueError, match="ENTORNO inválido"):
        Config.desde_entorno()


def test_c1_cupo_no_se_libera_solo_por_reloj_y_liberacion_por_expiracion_pey_es_idempotente(ctx):
    _activar_piloto(ctx, tope_acumulado_centavos=20_000)
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    st, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "exp-cupo-1"},
    )
    assert st == 201 and ctx.repo.tope_acumulado(TIENDA) == 10_000
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    prov_id = lote["proveedor_id"]

    # Mientras pey reporta PENDING, el cupo NO se libera automáticamente aunque venza el reloj local
    st_p, rp = api("POST", f"/api/lotes/{lote_id}/conciliar", {})
    assert st_p == 200 and rp["resultado"] == "aun_pendiente"
    assert ctx.repo.tope_acumulado(TIENDA) == 10_000

    # Con evidencia oficial de pey (EXPIRED con identidad verificada), se marca EXPIRADO y se libera 1 sola vez
    ctx.pey_falso.transacciones[prov_id] = {
        "id": prov_id,
        "status": "EXPIRED",
        "amount": lote["monto_cobro"] / 100,
        "currency": "MXN",
        "paymentMethod": "CODI",
        "payableType": "API_CODI_PN",
        "numRef": lote["num_ref"],
        "metadata": {"externalMetadata": {"lote_id": lote_id, "tienda": TIENDA}},
    }
    st_e, re_ = api("POST", f"/api/lotes/{lote_id}/conciliar", {})
    assert st_e == 200 and re_["estado"] == d.EXPIRADO
    assert ctx.repo.tope_acumulado(TIENDA) == 0

    # Llamar liberar_tope_lote_idempotente repetidamente nunca deja cupo negativo ni libera 2 veces
    assert ctx.repo.liberar_tope_lote_idempotente(lote_id, TIENDA, 10_000) is False
    assert ctx.repo.tope_acumulado(TIENDA) == 0


def test_c1_politica_recuperacion_diferenciada_y_aislamiento_entre_tiendas(ctx):
    _activar_piloto(ctx, tiendas_autorizadas=(TIENDA, "otra-tienda.myshopify.com"))
    ctx.repo.guardar_instalacion(
        "otra-tienda.myshopify.com", CLIENT_ID,
        {"nombre": "Otra", "moneda": "MXN", "scopes": ["write_gift_cards"]},
    )
    payload = {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    previa = _cotizar(payload)
    _, r = api(
        "POST", "/api/lotes",
        {**payload, "cotizacion_token": previa["cotizacion_token"]},
        headers={"Idempotency-Key": "rec-dif-1"},
    )
    lote_id = r["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)

    # Otra tienda con sesión válida NO puede ver, exportar CSV ni revocar lotes de TIENDA
    tok_otra = token_sesion(tienda="otra-tienda.myshopify.com", sub="42")
    assert api("GET", f"/api/lotes/{lote_id}", token=tok_otra)[0] == 404
    assert api("GET", f"/api/lotes/{lote_id}/csv", token=tok_otra)[0] == 404
    assert api("POST", f"/api/lotes/{lote_id}/reintentar", {}, token=tok_otra)[0] == 404

    # Fallo parcial 1/2 tras pago
    ctx.shop_falsa.fallar.add(1)
    webhook("tarjetitas", pago(lote))
    emitir_pendientes(ctx)
    assert len(ctx.pey_falso.cobros) == 1

    # Si se deshabilitan NUEVOS cobros pero la emisión sigue habilitada, la recuperación del lote YA pagado funciona sin cobrar de nuevo
    ctx.shop_falsa.fallar.clear()
    ctx.cfg = replace(ctx.cfg, cobro_real_habilitado=False, emision_real_habilitada=True)
    st_rec, r_rec = api("POST", f"/api/lotes/{lote_id}/reintentar", {})
    assert st_rec == 202 and r_rec["estado"] == "reintentando"
    emitir_pendientes(ctx)
    lote_fin, _ = ctx.repo.lote(lote_id)
    assert lote_fin["estado"] == d.EMITIDO and len(ctx.pey_falso.cobros) == 1

    # Si se activa apagado de emergencia, bloquea incluso la recuperación de emisión
    ctx.cfg = replace(ctx.cfg, apagado_emergencia=True)
    ctx.repo.marcar_alerta_lote(lote_id, "simulado", d.FALLO_PARCIAL)
    st_ap, r_ap = api("POST", f"/api/lotes/{lote_id}/reintentar", {})
    assert st_ap == 503 and r_ap["codigo"] == "apagado_emergencia"
