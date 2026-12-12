import json
import os
import time

import boto3
import pytest
from moto import mock_aws

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-2")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "prueba")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "prueba")

from tarjetitas.config import Config  # noqa: E402
from tarjetitas.emisores import ResultadoEmision  # noqa: E402
from tarjetitas.handlers import comun  # noqa: E402
from tarjetitas.pey import Cobro  # noqa: E402
from tarjetitas.repo import Repo  # noqa: E402
from tarjetitas.secretos import Secretos  # noqa: E402
from tarjetitas.servicio import Contexto  # noqa: E402
from tarjetitas.shopify import firmar_jwt  # noqa: E402

CLIENT_ID = "app-monetta-123"
CLIENT_SECRET = "secreto-de-la-app-monetta"
TIENDA = "monetta-staging.myshopify.com"
WHSEC = "whsec_" + __import__("base64").b64encode(b"llave-webhook-de-pruebas-1234567").decode()
WHSEC_TIENDA = "whsec_" + __import__("base64").b64encode(b"llave-webhook-de-la-tienda-12345").decode()


def crear_tabla(nombre="tarjetitas"):
    ddb = boto3.resource("dynamodb", region_name="us-east-2")
    ddb.create_table(
        TableName=nombre, BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "gsi1pk", "gsi1sk")],
        GlobalSecondaryIndexes=[{"IndexName": "gsi1", "Projection": {"ProjectionType": "ALL"},
                                 "KeySchema": [{"AttributeName": "gsi1pk", "KeyType": "HASH"},
                                               {"AttributeName": "gsi1sk", "KeyType": "RANGE"}]}],
    )
    return ddb


class PeyFalso:
    def __init__(self):
        self.cobros = []

    def __call__(self, cred):
        self.cred = cred
        return self

    def cobrar(self, **kw):
        self.cobros.append(kw)
        n = len(self.cobros)
        if kw.get("telefono"):
            return Cobro("push", f"tx-push-{n}")
        return Cobro("qr", f"qr-{n}", "00020101021226CODI-FALSO")


class TiendaShopifyFalsa:
    """Simula giftCardCreate: rechaza códigos repetidos y puede fallar en índices dados."""

    def __init__(self):
        self.tarjetas = {}
        self.fallar = set()
        self.llamadas = 0

    def __call__(self, tienda):
        return self

    def emitir(self, t):
        self.llamadas += 1
        if t.indice in self.fallar:
            raise RuntimeError("Shopify no respondió")
        if t.codigo in self.tarjetas:
            return ResultadoEmision(self.tarjetas[t.codigo]["id"], t.codigo[-4:], recuperada=True)
        gid = f"gid://shopify/GiftCard/{len(self.tarjetas) + 1}"
        self.tarjetas[t.codigo] = {"id": gid, "monto": t.monto_centavos, "nota": t.nota}
        return ResultadoEmision(gid, t.codigo[-4:])


@pytest.fixture
def aws():
    with mock_aws():
        crear_tabla()
        sm = boto3.client("secretsmanager", region_name="us-east-2")
        sm.create_secret(Name="tarjetitas/app", SecretString=json.dumps({
            "apps": {CLIENT_ID: CLIENT_SECRET},
            "pey": {"api_key": "pey-llave-tarjetitas", "webhook_secret": WHSEC, "bank_account_id": None},
            "llave_codigos": "ab" * 32,
        }))
        yield


@pytest.fixture
def ctx(aws, monkeypatch):
    monkeypatch.setenv("DEMO_CENT_MODE", "0")
    cfg = Config.desde_entorno()
    pey = PeyFalso()
    shop = TiendaShopifyFalsa()
    repo = Repo("tarjetitas", boto3.resource("dynamodb", region_name="us-east-2"))
    secretos = Secretos("tarjetitas/app", "tarjetitas/tienda/", boto3.client("secretsmanager", region_name="us-east-2"))
    invocados = []
    c = Contexto(cfg=cfg, repo=repo, secretos=secretos, fabrica_pey=pey, fabrica_emisor=shop,
                 invocar_emisor=invocados.append,
                 intercambio=lambda tienda, cid, sec, tok: {"access_token": "shpat_falso", "scope": "write_gift_cards"},
                 info_tienda=lambda tienda, tok, ver: {"nombre": "Monetta", "url_publica": "https://monetta.mx",
                                                     "moneda": "MXN"})
    c.pey_falso, c.shop_falsa, c.invocados = pey, shop, invocados
    comun.fijar_contexto(c)
    yield c
    comun.fijar_contexto(None)


def token_sesion(tienda=TIENDA, client_id=CLIENT_ID, secreto=CLIENT_SECRET, exp_en=60):
    ahora = int(time.time())
    return firmar_jwt({"iss": f"https://{tienda}/admin", "dest": f"https://{tienda}", "aud": client_id,
                       "sub": "42", "exp": ahora + exp_en, "nbf": ahora - 5, "iat": ahora - 5, "jti": "x"}, secreto)


def evento_http(metodo, ruta, cuerpo=None, token=None, path_params=None, headers=None):
    h = dict(headers or {})
    if token:
        h["authorization"] = "Bearer " + token
    return {"rawPath": ruta, "headers": h, "pathParameters": path_params or {},
            "requestContext": {"http": {"method": metodo}, "domainName": "abc.execute-api.us-east-2.amazonaws.com"},
            "body": cuerpo if isinstance(cuerpo, str) or cuerpo is None else json.dumps(cuerpo),
            "isBase64Encoded": False}
