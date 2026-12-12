"""Shopify: token de sesión de la app embebida, token exchange y GraphQL del Admin.

- El panel corre dentro del admin con App Bridge; cada llamada trae un token de sesión (JWT HS256
  firmado con el secreto de la app). `aud` es el client_id, así un solo backend sirve a varias apps.
- Con ese token se hace token exchange para obtener un token offline de la tienda (instalación
  gestionada por Shopify, sin redirección OAuth).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time

from .red import ClienteHttp

DOMINIO_TIENDA = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")


class TokenInvalido(Exception):
    pass


class ErrorShopify(Exception):
    pass


def _b64url_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def firmar_jwt(payload: dict, secreto: str) -> str:
    """Solo para pruebas: arma un token como el que entrega App Bridge."""
    cab = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    cue = _b64url(json.dumps(payload).encode())
    firma = hmac.new(secreto.encode(), f"{cab}.{cue}".encode(), hashlib.sha256).digest()
    return f"{cab}.{cue}.{_b64url(firma)}"


def leer_aud_sin_verificar(token: str) -> str:
    try:
        return json.loads(_b64url_dec(token.split(".")[1])).get("aud", "")
    except Exception:  # noqa: BLE001
        raise TokenInvalido("token mal formado") from None


def verificar_token_sesion(token: str, apps: dict[str, str], ahora: int | None = None) -> tuple[str, str]:
    """Devuelve (client_id, tienda.myshopify.com). `apps` es {client_id: secreto}."""
    try:
        cab, cue, firma = token.split(".")
        encabezado = json.loads(_b64url_dec(cab))
        datos = json.loads(_b64url_dec(cue))
    except Exception:  # noqa: BLE001
        raise TokenInvalido("token mal formado") from None
    if encabezado.get("alg") != "HS256":
        raise TokenInvalido("algoritmo no permitido")
    client_id = datos.get("aud")
    secreto = apps.get(client_id or "")
    if not secreto:
        raise TokenInvalido("app desconocida")
    esperada = hmac.new(secreto.encode(), f"{cab}.{cue}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(esperada, _b64url_dec(firma)):
        raise TokenInvalido("firma inválida")
    ahora = int(time.time()) if ahora is None else ahora
    if datos.get("exp", 0) < ahora - 5 or datos.get("nbf", 0) > ahora + 5:
        raise TokenInvalido("token vencido")
    dest = str(datos.get("dest", ""))
    tienda = dest.removeprefix("https://")
    if not DOMINIO_TIENDA.match(tienda) or not str(datos.get("iss", "")).startswith(dest):
        raise TokenInvalido("tienda inválida")
    return client_id, tienda


def token_exchange(tienda: str, client_id: str, secreto: str, token_sesion: str,
                   http: ClienteHttp | None = None) -> dict:
    http = http or ClienteHttp()
    r = http.post_json(
        f"https://{tienda}/admin/oauth/access_token",
        {
            "client_id": client_id,
            "client_secret": secreto,
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": token_sesion,
            "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
            "requested_token_type": "urn:shopify:params:oauth:token-type:offline-access-token",
        },
    )
    if r.status >= 300:
        raise ErrorShopify(f"token exchange falló (HTTP {r.status})")
    datos = r.json() or {}
    if not datos.get("access_token"):
        raise ErrorShopify("token exchange sin access_token")
    return datos


class AdminGraphQL:
    def __init__(self, tienda: str, access_token: str, version: str, http: ClienteHttp | None = None):
        if not DOMINIO_TIENDA.match(tienda):
            raise ErrorShopify("dominio de tienda inválido")
        self.url = f"https://{tienda}/admin/api/{version}/graphql.json"
        self.token = access_token
        self.http = http or ClienteHttp(timeout=20)

    def ejecutar(self, query: str, variables: dict | None = None) -> dict:
        r = self.http.post_json(self.url, {"query": query, "variables": variables or {}},
                                {"X-Shopify-Access-Token": self.token})
        if r.status >= 300:
            raise ErrorShopify(f"GraphQL HTTP {r.status}")
        datos = r.json() or {}
        if datos.get("errors"):
            raise ErrorShopify("GraphQL: " + "; ".join(str(e.get("message")) for e in datos["errors"]))
        return datos.get("data") or {}
