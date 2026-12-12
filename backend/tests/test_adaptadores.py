import json
import time

import pytest

from tarjetitas.emisores import EmisorGiftCardApi, TarjetaAEmitir
from tarjetitas.pey import ClientePey, ErrorPey, leer_evento
from tarjetitas.red import Respuesta
from tarjetitas.shopify import ErrorShopify, TokenInvalido, firmar_jwt, verificar_token_sesion
from conftest import CLIENT_ID, CLIENT_SECRET, TIENDA, token_sesion


class HttpFalso:
    def __init__(self, respuesta):
        self.respuesta, self.llamadas = respuesta, []

    def post_json(self, url, datos, encabezados=None):
        self.llamadas.append((url, datos, encabezados))
        return self.respuesta


def test_cobro_push_con_el_formato_de_pey():
    http = HttpFalso(Respuesta(200, b'{"transactionId":"tx9"}'))
    cobro = ClientePey("llave", "https://api.pey.mx/", "01ARZ3NDEKTSV4RRFFQ69G5FAV", http).cobrar(
        monto_centavos=3334, concepto="Tarjetitas lote 7", num_ref="7", metadata={"lote_id": "L"},
        telefono="8112345678")
    url, cuerpo, enc = http.llamadas[0]
    assert url == "https://api.pey.mx/codi/pn" and enc["Authorization"] == "Bearer llave"
    assert cuerpo == {"amount": 33.34, "concept": "Tarjetitas lote 7", "numRef": "7", "expiration": 360,
                      "metadata": {"lote_id": "L"}, "bankAccountId": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
                      "phoneNumber": "8112345678"}
    assert (cobro.metodo, cobro.proveedor_id) == ("push", "tx9")


def test_cobro_qr_y_errores():
    http = HttpFalso(Respuesta(200, b'{"id":"qr1","qrString":"000201"}'))
    cobro = ClientePey("k", http=http).cobrar(monto_centavos=1, concepto="c", num_ref="1", metadata={})
    assert http.llamadas[0][0].endswith("/codi/qr") and cobro.qr == "000201"
    with pytest.raises(ErrorPey):
        ClientePey("k", http=HttpFalso(Respuesta(422, b"{}"))).cobrar(monto_centavos=1, concepto="c", num_ref="1",
                                                                       metadata={})
    with pytest.raises(ErrorPey):
        ClientePey("k", http=http).cobrar(monto_centavos=1, concepto="c", num_ref="12345678", metadata={})
    with pytest.raises(ErrorPey):
        ClientePey("k", http=http).cobrar(monto_centavos=1, concepto="c", num_ref="1", metadata={}, telefono="123")


def test_leer_eventos_de_pey():
    push = leer_evento(json.dumps({"type": "codi.pn.payment_received", "amount": 500.5, "transactionId": "tx1",
                                   "datePaid": 1, "metadata": {"externalMetadata": {"lote_id": "L1"}}}).encode())
    assert (push.monto_centavos, push.lote_id, push.proveedor_id) == (50050, "L1", "tx1")
    qr = leer_evento(json.dumps({"type": "codi.qr.payment_received", "amount": 1, "transactionId": "tx2",
                                 "codiQrId": "qr7"}).encode())
    assert qr.proveedor_id == "qr7" and qr.lote_id is None
    assert leer_evento(b'{"type":"codi.qr.created"}') is None
    with pytest.raises(ValueError):
        leer_evento(b'{"type":"codi.pn.payment_received","amount":1.234,"transactionId":"t"}')
    with pytest.raises(ValueError):
        leer_evento(b'{"type":"codi.qr.payment_received","amount":1,"transactionId":"t"}')


def test_token_de_sesion():
    apps = {CLIENT_ID: CLIENT_SECRET}
    assert verificar_token_sesion(token_sesion(), apps) == (CLIENT_ID, TIENDA)
    with pytest.raises(TokenInvalido):
        verificar_token_sesion(token_sesion(secreto="otro"), apps)
    with pytest.raises(TokenInvalido):
        verificar_token_sesion(token_sesion(client_id="app-ajena"), apps)
    with pytest.raises(TokenInvalido):
        verificar_token_sesion(token_sesion(exp_en=-60), apps)
    with pytest.raises(TokenInvalido):
        verificar_token_sesion(token_sesion(tienda="evil.com"), apps)
    ahora = int(time.time())
    mezclado = firmar_jwt({"iss": "https://otra.myshopify.com/admin", "dest": f"https://{TIENDA}",
                           "aud": CLIENT_ID, "exp": ahora + 60, "nbf": ahora}, CLIENT_SECRET)
    with pytest.raises(TokenInvalido):
        verificar_token_sesion(mezclado, apps)


class AdminFalso:
    def __init__(self, respuestas):
        self.respuestas, self.llamadas = list(respuestas), []

    def ejecutar(self, query, variables=None):
        self.llamadas.append((query, variables))
        return self.respuestas.pop(0)


def _t():
    return TarjetaAEmitir("L1", 2, 5000, "ABCDEFGHJKLMNPQR")


def test_gift_card_create_envia_monto_en_mxn_y_codigo():
    admin = AdminFalso([{"giftCardCreate": {"giftCard": {"id": "gid://shopify/GiftCard/1", "lastCharacters": "NPQR"},
                                            "userErrors": []}}])
    r = EmisorGiftCardApi(admin).emitir(_t())
    entrada = admin.llamadas[0][1]["input"]
    assert entrada == {"initialAmount": {"amount": "50.00", "currencyCode": "MXN"}, "code": "ABCDEFGHJKLMNPQR",
                       "note": "Tarjetitas lote L1 #2"}
    assert r.shopify_id.endswith("/1") and not r.recuperada


def test_codigo_repetido_recupera_la_tarjeta_existente():
    admin = AdminFalso([
        {"giftCardCreate": {"giftCard": None, "userErrors": [{"code": "TAKEN", "message": "Code has already been taken"}]}},
        {"giftCards": {"nodes": [{"id": "gid://shopify/GiftCard/9", "lastCharacters": "NPQR",
                                  "note": "Tarjetitas lote L1 #2"}]}},
    ])
    r = EmisorGiftCardApi(admin).emitir(_t())
    assert r.recuperada and r.shopify_id.endswith("/9")


def test_otro_error_de_shopify_se_propaga():
    admin = AdminFalso([{"giftCardCreate": {"giftCard": None, "userErrors": [{"code": "INVALID", "message": "nope"}]}}])
    with pytest.raises(ErrorShopify, match="nope"):
        EmisorGiftCardApi(admin).emitir(_t())
