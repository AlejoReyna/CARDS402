"""Cobro por QR CoDi: el panel recibe el QR como SVG mientras el pago sigue pendiente."""
from dataclasses import replace

from tarjetitas import dominio as d
from tarjetitas import qr
from test_flujo import api, emitir_pendientes, pago, webhook


def _lote_qr(ctx, clave):
    ctx.cfg = replace(ctx.cfg, qr_habilitado=True)
    st, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales"},
                headers={"Idempotency-Key": clave})
    assert st == 201, r
    return r


def test_estado_informa_si_el_qr_esta_habilitado(ctx):
    assert api("GET", "/api/estado")[1]["qr_habilitado"] is False
    ctx.cfg = replace(ctx.cfg, qr_habilitado=True)
    assert api("GET", "/api/estado")[1]["qr_habilitado"] is True


def test_lote_sin_celular_devuelve_qr_svg_mientras_espera_el_pago(ctx):
    r = _lote_qr(ctx, "qr-panel-1")
    assert r["cobro"]["metodo"] == "qr" and r["cobro"]["qr"] == "00020101021226CODI-FALSO"
    assert r["lote"]["metodo"] == "qr"
    assert r["lote"]["qr_svg"] == qr.svg("00020101021226CODI-FALSO")
    lote_id = r["lote"]["lote_id"]

    st, det = api("GET", f"/api/lotes/{lote_id}")
    assert st == 200 and det["lote"]["qr_svg"].startswith("<svg")
    st, lista = api("GET", "/api/lotes")
    assert lista["lotes"][0]["qr_svg"].startswith("<svg")

    # Al pagarse, el QR deja de mostrarse y se emiten las tarjetas.
    lote, _ = ctx.repo.lote(lote_id)
    assert webhook("tarjetitas", pago(lote, tx="tx-qr-1"))[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    st, det = api("GET", f"/api/lotes/{lote_id}")
    assert det["lote"]["estado"] == d.EMITIDO
    assert "qr_svg" not in det["lote"]


def test_lote_push_no_trae_qr(ctx):
    ctx.cfg = replace(ctx.cfg, qr_habilitado=True)
    st, r = api("POST", "/api/lotes", {"modo": "regalar", "n": 1, "total": "10", "reparto": "iguales",
                                       "telefono_pago": "8112345678"}, headers={"Idempotency-Key": "qr-push-1"})
    assert st == 201 and r["lote"]["metodo"] == "push"
    assert "qr_svg" not in r["lote"]


def test_doble_clic_en_qr_devuelve_el_mismo_codigo(ctx):
    r1 = _lote_qr(ctx, "qr-doble-1")
    st, r2 = api("POST", "/api/lotes", {"modo": "regalar", "n": 2, "total": "100", "reparto": "iguales"},
                 headers={"Idempotency-Key": "qr-doble-1"})
    assert st == 200 and r2["idempotente"] is True
    assert r2["lote"]["lote_id"] == r1["lote"]["lote_id"]
    assert r2["lote"]["qr_svg"] == r1["lote"]["qr_svg"]
    assert len(ctx.pey_falso.cobros) == 1
