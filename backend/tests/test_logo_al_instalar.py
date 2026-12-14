"""Logo al instalar: tienda recién instalada, paleta inicial y logo en los tres lugares.

Sin red ni AWS real: moto + adaptadores falsos del conftest.
"""
from __future__ import annotations

import base64

from tarjetitas import diseno as dismod
from tarjetitas.handlers import tarjeta as h_tarjeta
from conftest import TIENDA, evento_http
from test_diseno_marca import _crear_lote, _emitir, _png
from test_flujo import api


def test_tienda_recien_instalada_no_hereda_color_liso():
    """El color de instalación (#C84B31) no es una marca: la paleta inicial tiene tres tonos."""
    recien = {"tienda": TIENDA, "nombre": "Monetta", "color": dismod.COLOR_INSTALACION}
    assert dismod.es_tienda_sin_marca(recien)
    d = dismod.diseno_desde_tienda(recien)
    assert d["paleta"] == list(dismod.PALETAS["ciruela"])
    assert len(set(d["paleta"])) == 3
    assert d["logo"]["presente"] is False and d["nombre_visible"] == "Monetta"
    # Una tienda que eligió su color (API legada) conserva su paleta de un solo tono.
    elegida = {"tienda": TIENDA, "nombre": "Monetta", "color": "#1F6F50"}
    assert not dismod.es_tienda_sin_marca(elegida)
    assert dismod.diseno_desde_tienda(elegida)["paleta"] == ["#1F6F50"] * 3
    # Con marca versionada guardada, manda la marca.
    assert not dismod.es_tienda_sin_marca({**recien, "marca_version": 1})
    assert not dismod.es_tienda_sin_marca({**recien, "logo_url": "https://x/logo.png"})


def test_estado_de_tienda_recien_instalada_trae_paleta_con_contraste(ctx):
    st, datos = api("GET", "/api/estado")
    assert st == 200, datos
    diseno = datos["tienda"]["diseno"]
    assert diseno["paleta"] == list(dismod.PALETAS["ciruela"])
    assert diseno["logo"]["presente"] is False


def test_logo_guardado_persiste_y_llega_a_la_pagina_del_destinatario(ctx):
    """Sube logo → guarda marca → /api/estado lo trae (recarga) → lote → /t/{token} lo muestra."""
    from test_fase_c1_regresiones import _activar_piloto

    cfg_original = ctx.cfg
    _activar_piloto(ctx)  # la subida real solo existe fuera de simulación
    png = _png(40, 20, rgb=(41, 36, 59))
    st, r = api("POST", "/api/marca/activo",
                {"tipo": "logo", "datos": "data:image/png;base64," + base64.b64encode(png).decode()})
    assert st == 201, r
    activo_id = r["activo_id"]
    ctx.cfg = cfg_original

    _st0, estado0 = api("GET", "/api/estado")
    diseno = dict(estado0["tienda"]["diseno"])
    diseno["logo"] = {"presente": True, "activo_id": activo_id, "base": "clara"}
    st_m, rm = api("POST", "/api/marca", {"diseno": diseno})
    assert st_m == 200, rm

    # "Recargar": dos lecturas independientes devuelven el mismo logo.
    for _ in range(2):
        st_e, estado = api("GET", "/api/estado")
        assert st_e == 200
        logo = estado["tienda"]["diseno"]["logo"]
        assert logo["presente"] is True and logo["activo_id"] == activo_id
        assert estado["tienda"]["diseno"]["paleta"] == list(dismod.PALETAS["ciruela"])

    _p, _pr, lote_r = _crear_lote(ctx, estado["tienda"]["diseno"], idem="logo-al-instalar-1", nombres=("Sofía",))
    lote_id = lote_r["lote"]["lote_id"]
    lote, _ = _emitir(ctx, lote_id)
    assert lote["diseno"]["logo"]["activo_id"] == activo_id

    _st_det, det = api("GET", f"/api/lotes/{lote_id}")
    tok = det["tarjetas"][0]["entrega"]["token_tarjeta"]
    pagina = h_tarjeta.handler(evento_http("GET", f"/t/{tok}", path_params={"token": tok}))
    assert pagina["statusCode"] == 200
    assert f"/activos/{activo_id}" in pagina["body"]
    img = h_tarjeta.handler(evento_http("GET", f"/activos/{activo_id}", path_params={"activo_id": activo_id}))
    assert img["statusCode"] == 200 and base64.b64decode(img["body"]) == png
