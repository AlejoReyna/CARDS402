import time

import pytest

from tarjetitas import codigos as c
from tarjetitas.webhooks import FirmaInvalida, firmar, verificar
from conftest import WHSEC

LLAVE = bytes.fromhex("ab" * 32)


def test_codigo_determinista_y_valido_para_shopify():
    a = c.codigo_tarjeta(LLAVE, "lote1", 0)
    assert a == c.codigo_tarjeta(LLAVE, "lote1", 0)
    assert a != c.codigo_tarjeta(LLAVE, "lote1", 1)
    assert 8 <= len(a) <= 20 and a.isalnum() and set(a) <= set(c.ALFABETO)
    assert c.agrupar_codigo(a).count(" ") == 3


def test_codigos_distintos_en_un_lote_grande():
    assert len({c.codigo_tarjeta(LLAVE, "lote", i) for i in range(1000)}) == 1000


def test_token_de_pagina():
    tok = c.token_pagina(LLAVE, "lote1", 3)
    assert c.leer_token_pagina(LLAVE, tok) == ("lote1", 3)
    assert c.leer_token_pagina(LLAVE, tok.replace(".3.", ".4.")) is None
    assert c.leer_token_pagina(LLAVE, "basura") is None
    assert c.leer_token_pagina(b"otra-llave", tok) is None


def _headers(cuerpo, ts=None, msg="msg_1", secreto=WHSEC):
    ts = int(time.time()) if ts is None else ts
    return {"webhook-id": msg, "webhook-timestamp": str(ts), "webhook-signature": firmar(secreto, msg, ts, cuerpo)}


def test_firma_valida():
    cuerpo = b'{"type":"x"}'
    assert verificar(WHSEC, _headers(cuerpo), cuerpo) == "msg_1"


def test_firma_con_varias_versiones():
    cuerpo = b"{}"
    h = _headers(cuerpo)
    h["webhook-signature"] = "v1,AAAA " + h["webhook-signature"]
    assert verificar(WHSEC, h, cuerpo) == "msg_1"


def test_firma_alterada_o_vieja():
    cuerpo = b'{"amount":1}'
    with pytest.raises(FirmaInvalida):
        verificar(WHSEC, _headers(cuerpo), b'{"amount":9}')
    with pytest.raises(FirmaInvalida):
        verificar(WHSEC, _headers(cuerpo, ts=int(time.time()) - 3600), cuerpo)
    with pytest.raises(FirmaInvalida):
        verificar(WHSEC, {}, cuerpo)
