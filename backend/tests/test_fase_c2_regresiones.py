"""Pruebas de regresión Fase C2: cobros recuperables, conciliación segura y entrega verificada."""
from __future__ import annotations

import json
import time
from dataclasses import replace

import pytest
from botocore.exceptions import ClientError

from tarjetitas import dominio as d
from tarjetitas import servicio as s
from tarjetitas.codigos import token_enlace
from tarjetitas.emisores import EmisorGiftCardApi, ResultadoEmision, TarjetaAEmitir
from tarjetitas.entrega import entregas_del_lote
from tarjetitas.handlers import app, tarjeta as h_tarjeta
from conftest import CLIENT_ID, TIENDA, evento_http, token_sesion
from test_fase_c1_regresiones import _activar_piloto, _cotizar
from test_flujo import api, emitir_pendientes, pago, webhook

BANK_OBLIGATORIO = "01JCUENTAOBLIGATORIA000001"


def _crear_lote_piloto(ctx, *, n=1, incierto=False, banco=False, idem="c2-lote-1"):
    _activar_piloto(ctx)
    ctx.secretos.app()["pey"]["bank_account_id"] = BANK_OBLIGATORIO if banco else None
    ctx.pey_falso.modo_error = "incierto" if incierto else None
    payload = {"modo": "regalar", "n": n, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    payload["cotizacion_token"] = _cotizar(payload)["cotizacion_token"]
    st, r = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": idem})
    assert st == 201, r
    return ctx.repo.lote(r["lote"]["lote_id"], consistente=True)[0]


def _tx_pey(lote, tid, *, status="PAID", **extra):
    base = {
        "id": tid,
        "status": status,
        "amount": lote["monto_cobro"] / 100,
        "currency": "MXN",
        "paymentMethod": "CODI",
        "payableType": "API_CODI_PN",
        "metadata": {"externalMetadata": {"lote_id": lote["lote_id"], "tienda": TIENDA}},
    }
    base.update(extra)
    return base


def _wh_lote(lote, *, msg="msg_c2", bank_override=None, omitir_bank=False, **extra):
    ev = pago(lote, tienda=TIENDA, num_ref=lote["num_ref"], **extra)
    ev["apiKeyId"] = "key-ficticia"
    if not omitir_bank:
        if bank_override is not None:
            ev["bankAccountId"] = bank_override
        elif lote.get("bank_account_id"):
            ev["bankAccountId"] = lote["bank_account_id"]
    return webhook("tarjetitas", ev, msg=msg)


# ---------------------------------------------------------------------------
# BLOQUE 1: TransactionConflict / fallos transitorios + lecturas consistentes
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("razones", [
    [{"Code": "None"}, {"Code": "TransactionConflict"}],
    [{"Code": "ThrottlingError"}, {"Code": "None"}],
    [{"Code": "ProvisionedThroughputExceeded"}, {"Code": "None"}],
    [],
])
def test_c2_transact_write_items_transitorio_devuelve_500_y_reintento_converge(ctx, monkeypatch, razones):
    lote = _crear_lote_piloto(ctx, n=2, idem="c2-tx-conflict")

    def fail(**_kwargs):
        err = {"Error": {"Code": "TransactionCanceledException", "Message": "Transitorio"}}
        if razones:
            err["CancellationReasons"] = razones
        raise ClientError(err, "TransactWriteItems")

    with monkeypatch.context() as m:
        m.setattr(ctx.repo.cliente, "transact_write_items", fail)
        st1, _ = _wh_lote(lote, msg="wh-falla-1")
    assert st1 == 500
    assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["estado"] == d.PENDIENTE_PAGO
    assert len(ctx.invocados) == 0

    # Al reintentar pey el mismo webhook tras superarse el fallo transitorio -> 1 cobro, 1 emisión/índice, 0 push extra
    st2, r2 = _wh_lote(lote, msg="wh-falla-1")
    assert st2 == 200 and r2["resultado"] == "emitir"
    st3, r3 = _wh_lote(lote, msg="wh-falla-1")
    assert st3 == 200 and r3["resultado"] == "duplicado"
    emitir_pendientes(ctx)
    lote_fin, tarjetas_fin = ctx.repo.lote(lote["lote_id"], consistente=True)
    assert lote_fin["estado"] == d.EMITIDO
    assert len(tarjetas_fin) == 2 and all(t["estado"] == d.T_EMITIDA for t in tarjetas_fin)
    assert len(ctx.pey_falso.cobros) == 1 and ctx.shop_falsa.llamadas == 2


def test_c2_control_duplicado_real_sigue_siendo_200_duplicado(ctx):
    lote = _crear_lote_piloto(ctx, idem="c2-ctrl-dup")
    assert _wh_lote(lote, msg="m1") == (200, {"resultado": "emitir"})
    assert _wh_lote(lote, msg="m2") == (200, {"resultado": "duplicado"})
    emitir_pendientes(ctx)
    assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["estado"] == d.EMITIDO
    assert len(ctx.pey_falso.cobros) == 1 and ctx.shop_falsa.llamadas == 1


def test_c2_lectura_eventual_en_webhook_no_pierde_pago_valido(ctx, monkeypatch):
    lote = _crear_lote_piloto(ctx, idem="c2-eventual")
    original = ctx.repo.lote

    def leer(lid, *, consistente=False):
        return original(lid, consistente=True) if consistente else (None, [])

    monkeypatch.setattr(ctx.repo, "lote", leer)
    st, r = _wh_lote(lote)
    assert st == 200 and r["resultado"] == "emitir"
    assert original(lote["lote_id"], consistente=True)[0]["estado"] == d.PAGADO


# ---------------------------------------------------------------------------
# BLOQUE 2: Carreras de conciliación y escrituras condicionales
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("respuesta_get_tardia", [
    lambda l, tid: _tx_pey(l, tid),  # omite bankAccountId
    lambda l, tid: _tx_pey(l, tid, currency="USD"),  # discrepancia tardía
    lambda l, tid: _tx_pey(l, tid, status="EXPIRED"),  # estado terminal tardío
])
def test_c2_carrera_conciliar_get_atrasado_nunca_revierte_lote_emitido(ctx, monkeypatch, respuesta_get_tardia):
    lote = _crear_lote_piloto(ctx, banco=True, idem="c2-carrera-get")

    def consultar(tid):
        # Mientras GET está en vuelo, llega el webhook real y completa la emisión
        assert _wh_lote(lote)[1]["resultado"] == "emitir"
        emitir_pendientes(ctx)
        assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["estado"] == d.EMITIDO
        return respuesta_get_tardia(lote, tid)

    monkeypatch.setattr(ctx.pey_falso, "consultar_transaccion", consultar)
    res = s.conciliar_lote(ctx, TIENDA, lote["lote_id"])
    meta, tarjetas = ctx.repo.lote(lote["lote_id"], consistente=True)
    assert meta["estado"] == d.EMITIDO
    assert tarjetas[0]["estado"] == d.T_EMITIDA
    assert res["estado"] == d.EMITIDO


def test_c2_carrera_orden_inverso_webhook_temprano_y_conciliacion(ctx):
    lote = _crear_lote_piloto(ctx, incierto=True, banco=True, idem="c2-orden-inv")
    assert _wh_lote(lote, tx="tx-temp-1")[1]["resultado"] == "pendiente_cotejo"
    ctx.pey_falso.transacciones["tx-temp-1"] = _tx_pey(lote, "tx-temp-1")
    r_conc = s.conciliar_lote(ctx, TIENDA, lote["lote_id"])
    assert r_conc["estado"] == d.PAGADO
    emitir_pendientes(ctx)
    # Llega webhook duplicado después de emitido -> nunca revierte ni re-emite
    assert _wh_lote(lote, tx="tx-temp-1", msg="dup-post")[1]["resultado"] == "duplicado"
    assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["estado"] == d.EMITIDO
    assert len(ctx.pey_falso.cobros) == 1 and ctx.shop_falsa.llamadas == 1


# ---------------------------------------------------------------------------
# BLOQUE 3: Contrato pey (webhook firmado normal vs conciliación explícita)
# ---------------------------------------------------------------------------
def test_c2_timeout_con_cuenta_obligatoria_conserva_banco_del_webhook_cuando_get_lo_omite(ctx):
    lote = _crear_lote_piloto(ctx, incierto=True, banco=True, idem="c2-bank-ok")
    assert _wh_lote(lote, tx="tx-b-1")[1]["resultado"] == "pendiente_cotejo"
    # GET /transaction/{id} según OpenAPI puede omitir bankAccountId y numRef
    ctx.pey_falso.transacciones["tx-b-1"] = _tx_pey(lote, "tx-b-1")
    r = s.conciliar_lote(ctx, TIENDA, lote["lote_id"])
    assert r["estado"] == d.PAGADO
    emitir_pendientes(ctx)
    assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["estado"] == d.EMITIDO


def test_c2_control_timeout_sin_cuenta_y_banco_incorrecto_o_ausente(ctx):
    # Control 1: timeout sin cuenta bancaria configurada -> concilia normal
    l1 = _crear_lote_piloto(ctx, incierto=True, banco=False, idem="c2-ctrl-no-bank")
    assert _wh_lote(l1, tx="tx-nb-1")[1]["resultado"] == "pendiente_cotejo"
    ctx.pey_falso.transacciones["tx-nb-1"] = _tx_pey(l1, "tx-nb-1")
    assert s.conciliar_lote(ctx, TIENDA, l1["lote_id"])["estado"] == d.PAGADO
    emitir_pendientes(ctx)
    assert ctx.repo.lote(l1["lote_id"], consistente=True)[0]["estado"] == d.EMITIDO

    # Control 2: webhook con banco incorrecto -> ignorado, 0 emisiones
    l2 = _crear_lote_piloto(ctx, incierto=False, banco=True, idem="c2-ctrl-bad-bank")
    assert _wh_lote(l2, bank_override="otra-cuenta-ajena")[1]["resultado"] == "ignorado"
    assert len(ctx.invocados) == 0
    assert ctx.repo.lote(l2["lote_id"], consistente=True)[0]["estado"] == d.PENDIENTE_PAGO

    # Banco ausente tanto en webhook como en GET cuando la cuenta exige banco -> queda recuperable sin emitir ni liberar cupo
    cupo_antes = ctx.repo.tope_acumulado(TIENDA)
    ctx.pey_falso.transacciones[l2["proveedor_id"]] = _tx_pey(l2, l2["proveedor_id"])
    r_aus = s.conciliar_lote(ctx, TIENDA, l2["lote_id"])
    assert r_aus["resultado"] == "pendiente_confirmacion" and r_aus["estado"] == d.PENDIENTE_PAGO
    assert ctx.repo.tope_acumulado(TIENDA) == cupo_antes and len(ctx.invocados) == 0

    # Banco contradictorio explícito en GET -> revision_manual con 0 emisiones
    ctx.pey_falso.transacciones[l2["proveedor_id"]] = _tx_pey(l2, l2["proveedor_id"], bankAccountId="cuenta-contradictoria")
    r_bad = s.conciliar_lote(ctx, TIENDA, l2["lote_id"])
    assert r_bad["resultado"] == "cuenta_bancaria_incompatible" and r_bad["estado"] == d.REVISION_MANUAL
    assert len(ctx.invocados) == 0


def test_c2_politica_pey_webhook_firmado_normal_no_llama_get_ni_repite_push(ctx, monkeypatch):
    """Documenta y verifica la política elegida: webhook firmado vinculado valida campos completos sin GET."""
    lote = _crear_lote_piloto(ctx, banco=True, idem="c2-pol-wh")
    consultas = []
    monkeypatch.setattr(ctx.pey_falso, "consultar_transaccion", lambda tid: consultas.append(tid) or None)

    # Moneda contradictoria en webhook normal es rechazada
    ev_usd = pago(lote, tienda=TIENDA, num_ref=lote["num_ref"])
    ev_usd["bankAccountId"] = BANK_OBLIGATORIO
    ev_usd["currency"] = "USD"
    assert webhook("tarjetitas", ev_usd, msg="m-usd")[1]["resultado"] == "ignorado"
    assert len(ctx.invocados) == 0

    # Webhook normal válido confirma y emite sin invocar GET ni generar un segundo push
    assert _wh_lote(lote, msg="m-ok")[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    assert consultas == []
    assert len(ctx.pey_falso.cobros) == 1
    assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["estado"] == d.EMITIDO


# ---------------------------------------------------------------------------
# BLOQUE 4: Respuestas incompletas de giftCardCreate, ventana de entrega y fallo parcial 2/3
# ---------------------------------------------------------------------------
def test_c2_shopify_incompleto_no_se_confirma_y_cotejo_inequivoco_si_recupera(ctx):
    # 1) Respuesta parcial (solo id) sin respaldo en giftCards -> REVISION_MANUAL
    class SoloId:
        def ejecutar(self, query, variables=None):
            if "giftCardCreate" in query:
                return {"giftCardCreate": {"giftCard": {"id": "gid://shopify/GiftCard/1001"}, "userErrors": []}}
            return {"giftCards": {"nodes": []}}

    ctx.fabrica_emisor = lambda _t: EmisorGiftCardApi(SoloId())
    lote = _crear_lote_piloto(ctx, idem="c2-solo-id")
    assert _wh_lote(lote)[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    meta, tarjetas = ctx.repo.lote(lote["lote_id"], consistente=True)
    assert meta["estado"] == d.REVISION_MANUAL and tarjetas[0]["estado"] == d.T_REVISION_MANUAL

    # 2) Respuesta parcial recuperada solo cuando giftCards confirma id, lastCharacters, note, amount y MXN
    class ParcialConCotejo:
        def ejecutar(self, query, variables=None):
            if "giftCardCreate" in query:
                return {"giftCardCreate": {"giftCard": {"id": "gid://shopify/GiftCard/2002"}, "userErrors": []}}
            return {"giftCards": {"nodes": [{
                "id": "gid://shopify/GiftCard/2002",
                "lastCharacters": "NPQR",
                "note": "Tarjetitas lote L9 #0",
                "initialValue": {"amount": "50.00", "currencyCode": "MXN"},
            }]}}

    res = EmisorGiftCardApi(ParcialConCotejo()).emitir(TarjetaAEmitir("L9", 0, 5000, "ABCDEFGHJKLMNPQR", "MXN"))
    assert res.shopify_id == "gid://shopify/GiftCard/2002" and res.recuperada is True


def test_c2_sin_ventana_en_emitiendo_y_fallo_parcial_legitimo_2_de_3_entregable(ctx):
    lote = _crear_lote_piloto(ctx, n=3, idem="c2-parcial-2-3")
    ctx.shop_falsa.fallar.add(2)
    assert _wh_lote(lote)[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)

    # En FALLO_PARCIAL legítimo 2/3: índices 0 y 1 son entregables; índice 2 no
    st_det, det = api("GET", f"/api/lotes/{lote['lote_id']}")
    assert st_det == 200 and det["lote"]["estado"] == d.FALLO_PARCIAL
    assert det["tarjetas"][0]["entrega"]["lista"] is True
    assert det["tarjetas"][1]["entrega"]["lista"] is True
    assert det["tarjetas"][2]["entrega"]["lista"] is False
    tok0 = det["tarjetas"][0]["entrega"]["token_tarjeta"]
    assert h_tarjeta._resolver_tarjeta(ctx, tok0)[-1] == "ok"

    # Mientras el lote vuelve a estar en EMITIENDO, se bloquea la ventana de entrega hasta cerrar comprobaciones
    lote_em, tarjetas_em = ctx.repo.lote(lote["lote_id"], consistente=True)
    ctx.repo.cambiar_estado(lote["lote_id"], d.EMITIENDO, (d.FALLO_PARCIAL,))
    assert h_tarjeta._resolver_tarjeta(ctx, tok0)[-1] == "no_lista"
    entregas_em = entregas_del_lote(
        ctx.secretos.llave_codigos(), {**lote_em, "estado": d.EMITIENDO}, tarjetas_em, {"tienda": TIENDA}, "https://x",
    )
    assert all(not e["lista"] for e in entregas_em)

    # Restaurar FALLO_PARCIAL, revocar enlace 0, recuperar 2/3 -> 3/3 sin cobrar de nuevo
    ctx.repo.cambiar_estado(lote["lote_id"], d.FALLO_PARCIAL, (d.EMITIENDO,))
    assert api("POST", f"/api/lotes/{lote['lote_id']}/tarjetas/0/revocar", {})[0] == 200
    assert h_tarjeta._resolver_tarjeta(ctx, tok0)[-1] == "revocado"
    ctx.shop_falsa.fallar.clear()
    assert api("POST", f"/api/lotes/{lote['lote_id']}/reintentar", {})[0] == 202
    emitir_pendientes(ctx)
    meta_fin, _ = ctx.repo.lote(lote["lote_id"], consistente=True)
    assert meta_fin["estado"] == d.EMITIDO and len(ctx.pey_falso.cobros) == 1
    assert h_tarjeta._resolver_tarjeta(ctx, tok0)[-1] == "revocado"


# ---------------------------------------------------------------------------
# BLOQUE 5: Liberación atómica/recuperable de cupo y rechazos definitivos
# ---------------------------------------------------------------------------
def test_c2_liberacion_cupo_atomica_recuperable_ante_corte_y_rechazo_definitivo(ctx, monkeypatch):
    # 1) Fallo inyectado en liberar_tope_acumulado -> reintento recupera y deja tope en 0 sin doble descuento
    lote = _crear_lote_piloto(ctx, idem="c2-cupo-corte")
    tid = lote["proveedor_id"]
    ctx.pey_falso.transacciones[tid] = _tx_pey(lote, tid, status="EXPIRED")
    with monkeypatch.context() as m:
        m.setattr(ctx.repo, "liberar_tope_acumulado", lambda *a: (_ for _ in ()).throw(RuntimeError("corte")))
        with pytest.raises(RuntimeError):
            s.conciliar_lote(ctx, TIENDA, lote["lote_id"])
    r_ok = s.conciliar_lote(ctx, TIENDA, lote["lote_id"])
    assert r_ok["estado"] == d.EXPIRADO
    assert ctx.repo.lote(lote["lote_id"], consistente=True)[0]["cupo_liberado"] is True
    assert ctx.repo.tope_acumulado(TIENDA) == 0
    assert ctx.repo.liberar_tope_lote_idempotente(lote["lote_id"], TIENDA, lote["total"]) is False
    assert ctx.repo.tope_acumulado(TIENDA) == 0

    # 2) Rechazo definitivo HTTP 422 de pey en creación libera cupo atómicamente y permite reintentar
    ctx.pey_falso.modo_error = "rechazo"
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    payload["cotizacion_token"] = _cotizar(payload)["cotizacion_token"]
    st_err, _ = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": "c2-rechazo-422"})
    assert st_err == 502 and ctx.repo.tope_acumulado(TIENDA) == 0

    # 3) Reintento tras corregir rechazo funciona con la misma clave sin tope huérfano
    ctx.pey_falso.modo_error = None
    st_ok, _ = api("POST", "/api/lotes", payload, headers={"Idempotency-Key": "c2-rechazo-422"})
    assert st_ok == 201 and ctx.repo.tope_acumulado(TIENDA) == 10_000


# ---------------------------------------------------------------------------
# BLOQUE 6: Carrera de token offline y autorización admin antes de instalación
# ---------------------------------------------------------------------------
def test_c2_invalidacion_intercalada_conserva_token_nuevo_sin_filtrar_secretos(ctx, monkeypatch, caplog):
    _crear_lote_piloto(ctx, idem="c2-tok-race")
    sec = ctx.secretos
    viejo = sec.token_shopify(TIENDA)["access_token"]
    escribir = sec._escribir_secreto

    def intercalar(k, v):
        if not v.get("access_token"):
            escribir(k, {"access_token": "shpat_nuevo_rotado_secreto", "client_id": CLIENT_ID, "token_version": 2})
        escribir(k, v)

    monkeypatch.setattr(sec, "_escribir_secreto", intercalar)
    sec.invalidar_token_shopify(TIENDA, solo_si_token=viejo)
    vigente = sec.token_shopify(TIENDA, forzar_lectura=True)
    assert vigente and vigente.get("access_token") == "shpat_nuevo_rotado_secreto"
    assert "shpat_nuevo_rotado_secreto" not in caplog.text


def test_c2_autorizacion_operador_bloquea_estado_y_previa_antes_de_instalar_y_preserva_staging(ctx):
    _activar_piloto(ctx)
    intercambios = []
    ctx.intercambio = lambda *a: intercambios.append(a) or {"access_token": "shpat_no_debe_crearse"}
    ctx.secretos.invalidar_token_shopify(TIENDA)

    no_autorizado = token_sesion(sub="999")
    assert api("GET", "/api/estado", token=no_autorizado)[0] == 403
    assert api("POST", "/api/vista-previa", {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales"}, token=no_autorizado)[0] == 403
    assert api("GET", "/api/lotes", token=no_autorizado)[0] == 403
    assert intercambios == [], "No deben ejecutarse efectos de instalación para operador no autorizado"

    # Staging solo lectura sigue permitiendo estado y vista previa
    ctx.cfg = replace(
        ctx.cfg,
        entorno="staging",
        staging_solo_lectura=True,
        operacion_real_habilitada=False,
        operadores_autorizados=(),
        tiendas_autorizadas=(TIENDA,),
    )
    assert api("GET", "/api/estado", token=no_autorizado)[0] == 200
    assert api("POST", "/api/vista-previa", {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales"}, token=no_autorizado)[0] == 200


# ---------------------------------------------------------------------------
# BLOQUE 7: Demo Lambda conflictos concurrentes, TTL e idempotencia 409
# ---------------------------------------------------------------------------
def test_c2_demo_lambda_conflicto_persistente_devuelve_409_y_transitorio_recupera(ctx, monkeypatch):
    monkeypatch.setenv("DEMO_HABILITADO", "1")
    cookie = app.handler(evento_http("GET", "/demo"))["cookies"][0].split(";", 1)[0]

    def demo(metodo, ruta, cuerpo=None, idem="demo-c2-1"):
        ev = evento_http(metodo, ruta, cuerpo, headers={"Idempotency-Key": idem})
        ev["cookies"] = [cookie]
        return app.handler(ev)

    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}

    # 1) Conflicto persistente en put_item -> 409 explícito, nunca 201 seguido de 404
    def fail_always(**_kwargs):
        raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "Conflicto"}}, "PutItem")

    with monkeypatch.context() as m:
        m.setattr(ctx.repo.t, "put_item", fail_always)
        r_fail = demo("POST", "/demo/api/lotes", payload, idem="demo-fail-1")
    assert r_fail["statusCode"] == 409 and json.loads(r_fail["body"])["codigo"] == "conflicto_sesion_demo"

    # 2) Conflicto transitorio (1ª escritura falla por solicitud paralela que ganó; 2º intento recarga y guarda)
    orig_put = ctx.repo.t.put_item
    intentos = {"n": 0}

    def fail_once(**kwargs):
        intentos["n"] += 1
        if intentos["n"] == 1:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException", "Message": "Carrera"}}, "PutItem")
        return orig_put(**kwargs)

    with monkeypatch.context() as m:
        m.setattr(ctx.repo.t, "put_item", fail_once)
        r_ok = demo("POST", "/demo/api/lotes", payload, idem="demo-retry-1")
    assert r_ok["statusCode"] == 201 and intentos["n"] == 2
    lid = json.loads(r_ok["body"])["lote"]["lote_id"]
    assert demo("GET", f"/demo/api/lotes/{lid}")["statusCode"] == 200

    # 3) Dos solicitudes simultáneas reales: B escribe mientras A está en vuelo -> A recarga, reintenta y ambos lotes sobreviven
    sid = cookie.split("=", 1)[1]
    disparo_b = {"hecho": False}
    lid_b_ref = {"lid": ""}

    def intercalar_b(**kwargs):
        if not disparo_b["hecho"]:
            disparo_b["hecho"] = True
            # Mientras A intenta guardar con version N, B completa una escritura real -> sube version a N+1
            r_b_inner = demo("POST", "/demo/api/lotes", payload, idem="demo-sim-b")
            assert r_b_inner["statusCode"] == 201
            lid_b_ref["lid"] = json.loads(r_b_inner["body"])["lote"]["lote_id"]
        return orig_put(**kwargs)

    with monkeypatch.context() as m:
        m.setattr(ctx.repo.t, "put_item", intercalar_b)
        r_a = demo("POST", "/demo/api/lotes", payload, idem="demo-sim-a")
    assert r_a["statusCode"] == 201
    lid_a = json.loads(r_a["body"])["lote"]["lote_id"]
    assert demo("GET", f"/demo/api/lotes/{lid_a}")["statusCode"] == 200
    assert demo("GET", f"/demo/api/lotes/{lid_b_ref['lid']}")["statusCode"] == 200

    # Misma clave con distinta intención -> 409 conflicto_idempotencia
    r_409 = demo("POST", "/demo/api/lotes", {**payload, "n": 2}, idem="demo-sim-a")
    assert r_409["statusCode"] == 409 and json.loads(r_409["body"])["codigo"] == "conflicto_idempotencia"

    # TTL expirado: al caducar el atributo ttl en DynamoDB, la sesión ya no se carga
    ctx.repo.t.update_item(
        Key={"PK": f"DEMO_SESION#{sid}", "SK": "ESTADO"},
        UpdateExpression="SET #t = :pasado",
        ExpressionAttributeNames={"#t": "ttl"},
        ExpressionAttributeValues={":pasado": int(time.time()) - 10},
    )
    assert demo("GET", f"/demo/api/lotes/{lid_a}")["statusCode"] == 404



def test_c2_instalacion_e_invalidacion_respetan_el_lock_de_renovacion(ctx, monkeypatch):
    ctx.secretos.guardar_token_shopify(TIENDA, CLIENT_ID, "token_vigente")
    assert ctx.repo.adquirir_lock_token_shopify(TIENDA, "rotacion", int(time.time()), lease_seg=60)
    llamadas = []
    monkeypatch.setattr(ctx, "intercambio", lambda *args: llamadas.append(args))
    try:
        with pytest.raises(d.ErrorPolitica) as exc:
            app._instalar(ctx, TIENDA, CLIENT_ID, "jwt_ficticio")
        assert exc.value.status == 503
        assert not s.invalidar_token_offline(ctx, TIENDA, solo_si_token="token_vigente")
        assert not llamadas
        assert ctx.secretos.token_shopify(TIENDA, forzar_lectura=True)["access_token"] == "token_vigente"
    finally:
        ctx.repo.liberar_lock_token_shopify(TIENDA, "rotacion")
