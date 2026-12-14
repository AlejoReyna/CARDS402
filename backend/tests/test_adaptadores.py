import json
import time

import pytest

from tarjetitas.emisores import EmisorGiftCardApi, ErrorReconciliacionAmbigua, TarjetaAEmitir, crear_emisor
from tarjetitas.pey import ClientePey, ErrorPey, ErrorPeyIncierto, leer_evento
from tarjetitas.red import ErrorRedIncierto, Respuesta
from tarjetitas.shopify import (
    AdminGraphQL,
    ErrorShopify,
    ErrorShopifyAuth,
    TokenInvalido,
    firmar_jwt,
    refrescar_token_shopify,
    token_exchange,
    token_requiere_renovacion,
    verificar_token_sesion,
)
from conftest import CLIENT_ID, CLIENT_SECRET, TIENDA, token_sesion


class HttpFalso:
    def __init__(self, respuesta=None, error=None):
        self.respuesta, self.error, self.llamadas = respuesta, error, []

    def post_json(self, url, datos, encabezados=None):
        self.llamadas.append(("POST", url, datos, encabezados))
        if self.error:
            raise self.error
        return self.respuesta

    def get_json(self, url, encabezados=None):
        self.llamadas.append(("GET", url, None, encabezados))
        if self.error:
            raise self.error
        return self.respuesta


def test_cobro_push_con_el_formato_de_pey():
    http = HttpFalso(Respuesta(200, b'{"transactionId":"tx9"}'))
    cobro = ClientePey("llave", "https://api.pey.mx/", "01ARZ3NDEKTSV4RRFFQ69G5FAV", http).cobrar(
        monto_centavos=4500, concepto="Tarjetitas lote 7", num_ref="7", metadata={"lote_id": "L"},
        telefono="8112345678")
    _, url, cuerpo, enc = http.llamadas[0]
    assert url == "https://api.pey.mx/codi/pn" and enc["Authorization"] == "Bearer llave"
    assert cuerpo == {"amount": 45, "concept": "Tarjetitas lote 7", "numRef": "7", "expiration": 360,
                      "metadata": {"lote_id": "L"}, "bankAccountId": "01ARZ3NDEKTSV4RRFFQ69G5FAV",
                      "phoneNumber": "8112345678"}
    assert (cobro.metodo, cobro.proveedor_id) == ("push", "tx9")


def test_cobro_timeout_y_5xx_son_inciertos():
    with pytest.raises(ErrorPeyIncierto):
        ClientePey("k", http=HttpFalso(error=ErrorRedIncierto("timeout"))).cobrar(
            monto_centavos=4500, concepto="c", num_ref="1", metadata={}, telefono="8112345678")
    with pytest.raises(ErrorPeyIncierto):
        ClientePey("k", http=HttpFalso(Respuesta(503, b"{}"))).cobrar(
            monto_centavos=4500, concepto="c", num_ref="1", metadata={}, telefono="8112345678")


def test_consultar_transaccion_usa_endpoint_oficial_pey():
    http = HttpFalso(Respuesta(200, b'{"id":"tx9","status":"PAID","amount":45}'))
    tx = ClientePey("llave", "https://api.pey.mx", http=http).consultar_transaccion("tx9")
    assert http.llamadas[0][0] == "GET" and http.llamadas[0][1] == "https://api.pey.mx/transaction/tx9"
    assert tx["status"] == "PAID" and tx["amount"] == 45


def test_cobro_qr_y_errores():
    http = HttpFalso(Respuesta(200, b'{"id":"qr1","qrString":"000201"}'))
    cobro = ClientePey("k", http=http).cobrar(monto_centavos=100, concepto="c", num_ref="1", metadata={})
    assert http.llamadas[0][1].endswith("/codi/qr") and cobro.qr == "000201"
    with pytest.raises(ErrorPey):
        ClientePey("k", http=HttpFalso(Respuesta(422, b"{}"))).cobrar(monto_centavos=100, concepto="c", num_ref="1",
                                                                       metadata={})
    with pytest.raises(ErrorPey):
        ClientePey("k", http=http).cobrar(monto_centavos=100, concepto="c", num_ref="12345678", metadata={})
    with pytest.raises(ErrorPey):
        ClientePey("k", http=http).cobrar(monto_centavos=100, concepto="c", num_ref="1", metadata={}, telefono="123")


def test_leer_eventos_de_pey():
    push = leer_evento(json.dumps({
        "type": "codi.pn.payment_received", "amount": 500.5, "transactionId": "tx1", "numRef": "77",
        "datePaid": 1, "metadata": {"externalMetadata": {"lote_id": "L1", "tienda": TIENDA}},
    }).encode())
    assert (push.monto_centavos, push.lote_id, push.proveedor_id, push.metodo, push.tienda, push.num_ref) == (
        50050, "L1", "tx1", "push", TIENDA, "77")
    qr = leer_evento(json.dumps({"type": "codi.qr.payment_received", "amount": 1, "transactionId": "tx2",
                                 "codiQrId": "qr7"}).encode())
    assert qr.proveedor_id == "qr7" and qr.lote_id is None and qr.metodo == "qr"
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
    admin = AdminFalso([{"giftCardCreate": {"giftCard": {
        "id": "gid://shopify/GiftCard/1",
        "lastCharacters": "NPQR",
        "note": "Tarjetitas lote L1 #2",
        "initialValue": {"amount": "50.00", "currencyCode": "MXN"},
    }, "userErrors": []}}])
    r = EmisorGiftCardApi(admin).emitir(_t())
    entrada = admin.llamadas[0][1]["input"]
    assert entrada == {"initialAmount": {"amount": "50.00", "currencyCode": "MXN"}, "code": "ABCDEFGHJKLMNPQR",
                       "note": "Tarjetitas lote L1 #2"}
    assert r.shopify_id.endswith("/1") and not r.recuperada


def test_codigo_repetido_recupera_solo_con_identidad_monto_y_moneda_exactos():
    admin = AdminFalso([
        {"giftCardCreate": {"giftCard": None, "userErrors": [{"code": "TAKEN", "message": "Code has already been taken"}]}},
        {"giftCards": {"nodes": [{
            "id": "gid://shopify/GiftCard/9", "lastCharacters": "NPQR",
            "note": "Tarjetitas lote L1 #2", "initialValue": {"amount": "50.00", "currencyCode": "MXN"},
        }]}},
    ])
    r = EmisorGiftCardApi(admin).emitir(_t())
    assert r.recuperada and r.shopify_id.endswith("/9")
    assert admin.llamadas[1][1] == {"q": "npqr"}

    # Si el importe no coincide, NO recupera ni regenera: pide revisión manual
    admin_malo = AdminFalso([
        {"giftCardCreate": {"giftCard": None, "userErrors": [{"code": "TAKEN", "message": "already taken"}]}},
        {"giftCards": {"nodes": [{
            "id": "gid://shopify/GiftCard/9", "lastCharacters": "NPQR",
            "note": "Tarjetitas lote L1 #2", "initialValue": {"amount": "99.00", "currencyCode": "MXN"},
        }]}},
    ])
    with pytest.raises(ErrorReconciliacionAmbigua):
        EmisorGiftCardApi(admin_malo).emitir(_t())

    # Si el índice de búsqueda aún no indexa la tarjeta recién creada (0 nodos),
    # recurre a las tarjetas recientes manteniendo validación exacta de nota, últimos 4, importe y moneda.
    admin_rezago = AdminFalso([
        {"giftCardCreate": {"giftCard": None, "userErrors": [{"code": "TAKEN", "message": "already taken"}]}},
        {"giftCards": {"nodes": []}},
        {"giftCards": {"nodes": [{
            "id": "gid://shopify/GiftCard/10", "lastCharacters": "npqr",
            "note": "Tarjetitas lote L1 #2", "initialValue": {"amount": "50.00", "currencyCode": "MXN"},
        }]}},
    ])
    r_rec = EmisorGiftCardApi(admin_rezago).emitir(_t())
    assert r_rec.recuperada and r_rec.shopify_id.endswith("/10")


def test_plan_b_bloqueado_por_defecto():
    admin = AdminFalso([])
    with pytest.raises(ErrorShopify, match="deshabilitado"):
        crear_emisor("orden_borrador", admin, "gid://shopify/ProductVariant/1")


def test_otro_error_de_shopify_se_propaga():
    admin = AdminFalso([{"giftCardCreate": {"giftCard": None, "userErrors": [{"code": "INVALID", "message": "nope"}]}}])
    with pytest.raises(ErrorShopify, match="nope"):
        EmisorGiftCardApi(admin).emitir(_t())


def test_token_exchange_solicita_expiring_y_refrescar_token_rota():
    http = HttpFalso(Respuesta(200, json.dumps({
        "access_token": "shpat_exp_1",
        "expires_in": 3600,
        "refresh_token": "shprt_1",
        "refresh_token_expires_in": 7776000,
        "scope": "write_gift_cards",
    }).encode()))
    datos = token_exchange(TIENDA, CLIENT_ID, CLIENT_SECRET, "jwt-sesion", http=http)
    assert http.llamadas[0][2]["expiring"] == 1
    assert datos["access_token"] == "shpat_exp_1"
    assert datos["refresh_token"] == "shprt_1"

    http_ref = HttpFalso(Respuesta(200, json.dumps({
        "access_token": "shpat_exp_2",
        "expires_in": 3600,
        "refresh_token": "shprt_2",
        "refresh_token_expires_in": 7776000,
    }).encode()))
    renovado = refrescar_token_shopify(TIENDA, CLIENT_ID, CLIENT_SECRET, "shprt_1", http=http_ref)
    assert http_ref.llamadas[0][2] == {
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "grant_type": "refresh_token",
        "refresh_token": "shprt_1",
    }
    assert renovado["access_token"] == "shpat_exp_2" and renovado["refresh_token"] == "shprt_2"

    assert token_requiere_renovacion(None, ahora=1000) is True
    assert token_requiere_renovacion({"access_token": "shpat", "expires_at": 0}, ahora=1000) is False
    assert token_requiere_renovacion({"access_token": "shpat", "expires_at": 1050}, ahora=1000, margen_seg=120) is True
    assert token_requiere_renovacion({"access_token": "shpat", "expires_at": 2000}, ahora=1000, margen_seg=120) is False


def test_graphql_403_conserva_detalle_de_shopify():
    http = HttpFalso(Respuesta(403, b'{"errors":"Expiring offline access tokens are required"}'))
    admin = AdminGraphQL(TIENDA, "shpat_viejo", "2026-10", http=http)
    with pytest.raises(ErrorShopifyAuth, match="Expiring offline access tokens are required"):
        admin.ejecutar("{ shop { name } }")
