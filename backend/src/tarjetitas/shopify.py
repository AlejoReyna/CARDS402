"""Shopify: token de sesión de la app embebida, token exchange, verificación de webhooks y GraphQL."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass

from .red import ClienteHttp

DOMINIO_TIENDA = re.compile(r"^[a-z0-9][a-z0-9-]*\.myshopify\.com$")


class TokenInvalido(Exception):
    pass


class ErrorShopify(Exception):
    pass


class ErrorShopifyAuth(ErrorShopify):
    """Token offline revocado, expirado o app desinstalada (HTTP 401/403)."""


@dataclass(frozen=True)
class SesionShopify:
    client_id: str
    tienda: str
    operador_sub: str
    exp: int
    jti: str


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


def verificar_sesion_detallada(token: str, apps: dict[str, str], ahora: int | None = None) -> SesionShopify:
    """Valida firma HS256, app permitida, vigencia, dominio canónico y operador (`sub`)."""
    try:
        cab, cue, firma = token.split(".")
        encabezado = json.loads(_b64url_dec(cab))
        datos = json.loads(_b64url_dec(cue))
    except Exception:  # noqa: BLE001
        raise TokenInvalido("token mal formado") from None
    if encabezado.get("alg") != "HS256":
        raise TokenInvalido("algoritmo no permitido")
    client_id = str(datos.get("aud") or "")
    secreto = apps.get(client_id)
    if not secreto:
        raise TokenInvalido("app desconocida")
    esperada = hmac.new(secreto.encode(), f"{cab}.{cue}".encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(esperada, _b64url_dec(firma)):
        raise TokenInvalido("firma inválida")
    ahora_ts = int(time.time()) if ahora is None else int(ahora)
    exp = int(datos.get("exp", 0) or 0)
    nbf = int(datos.get("nbf", 0) or 0)
    if exp < ahora_ts - 5 or nbf > ahora_ts + 5:
        raise TokenInvalido("token vencido")
    dest = str(datos.get("dest", "")).rstrip("/")
    tienda = dest.removeprefix("https://").lower()
    iss = str(datos.get("iss", ""))
    if not DOMINIO_TIENDA.match(tienda) or not iss.lower().startswith(f"https://{tienda}/"):
        raise TokenInvalido("tienda inválida")
    return SesionShopify(
        client_id=client_id,
        tienda=tienda,
        operador_sub=str(datos.get("sub") or ""),
        exp=exp,
        jti=str(datos.get("jti") or ""),
    )


def verificar_token_sesion(token: str, apps: dict[str, str], ahora: int | None = None) -> tuple[str, str]:
    """Devuelve (client_id, tienda.myshopify.com). `apps` es {client_id: secreto}."""
    s = verificar_sesion_detallada(token, apps, ahora=ahora)
    return s.client_id, s.tienda


def verificar_webhook_shopify(secreto: str, firma_b64: str, cuerpo: bytes) -> bool:
    if not secreto or not firma_b64:
        return False
    calculada = base64.b64encode(hmac.new(secreto.encode(), cuerpo, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(calculada, firma_b64.strip())


def _detalle_error_http(cuerpo: bytes) -> str:
    """Extrae un resumen corto y seguro del cuerpo JSON/texto de error de Shopify."""
    if not cuerpo:
        return ""
    try:
        datos = json.loads(cuerpo)
        if isinstance(datos, dict):
            err = datos.get("errors") or datos.get("error_description") or datos.get("error") or ""
            if isinstance(err, (list, dict)):
                err = json.dumps(err, ensure_ascii=False)
            texto = str(err).strip()
            if texto:
                return texto[:240]
    except Exception:  # noqa: BLE001
        pass
    return cuerpo.decode("utf-8", errors="replace").strip()[:240]


def token_requiere_renovacion(registro_token: dict | None, ahora: int | None = None, margen_seg: int = 120) -> bool:
    """Devuelve True si el token offline expirante venció o vence dentro de `margen_seg`."""
    if not registro_token:
        return True
    exp = int(registro_token.get("expires_at") or 0)
    if exp <= 0:
        return False
    ahora_ts = int(time.time()) if ahora is None else int(ahora)
    return exp <= ahora_ts + int(margen_seg)


def token_exchange(tienda: str, client_id: str, secreto: str, token_sesion: str,
                   http: ClienteHttp | None = None, *, expiring: bool = True) -> dict:
    if not DOMINIO_TIENDA.match(tienda):
        raise ErrorShopify("dominio de tienda inválido")
    http = http or ClienteHttp()
    payload = {
        "client_id": client_id,
        "client_secret": secreto,
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": token_sesion,
        "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
        "requested_token_type": "urn:shopify:params:oauth:token-type:offline-access-token",
    }
    if expiring:
        payload["expiring"] = 1
    r = http.post_json(f"https://{tienda}/admin/oauth/access_token", payload)
    detalle = _detalle_error_http(r.cuerpo)
    sufijo = f": {detalle}" if detalle else ""
    if r.status in (401, 403):
        raise ErrorShopifyAuth(f"token exchange rechazado (HTTP {r.status}){sufijo}")
    if r.status >= 300:
        raise ErrorShopify(f"token exchange falló (HTTP {r.status}){sufijo}")
    datos = r.json() or {}
    if not datos.get("access_token"):
        raise ErrorShopify("token exchange sin access_token")
    return datos


def refrescar_token_shopify(tienda: str, client_id: str, secreto: str, refresh_token: str,
                            http: ClienteHttp | None = None) -> dict:
    """Renueva un expiring offline access token sin sesión interactiva del comerciante."""
    if not DOMINIO_TIENDA.match(tienda):
        raise ErrorShopify("dominio de tienda inválido")
    if not refresh_token:
        raise ErrorShopifyAuth("falta refresh_token para renovar acceso a Shopify")
    http = http or ClienteHttp()
    r = http.post_json(
        f"https://{tienda}/admin/oauth/access_token",
        {
            "client_id": client_id,
            "client_secret": secreto,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
    )
    detalle = _detalle_error_http(r.cuerpo)
    sufijo = f": {detalle}" if detalle else ""
    if r.status in (400, 401, 403):
        raise ErrorShopifyAuth(f"renovación de token rechazada (HTTP {r.status}){sufijo}")
    if r.status >= 300:
        raise ErrorShopify(f"renovación de token falló (HTTP {r.status}){sufijo}")
    datos = r.json() or {}
    if not datos.get("access_token"):
        raise ErrorShopify("renovación de token sin access_token")
    return datos


Q_TIENDA_Y_PERMISOS = """
query TarjetitasTienda {
  shop {
    name
    myshopifyDomain
    currencyCode
    primaryDomain { url }
  }
  currentAppInstallation {
    app { apiKey }
    accessScopes { handle }
  }
}
"""


class AdminGraphQL:
    def __init__(self, tienda: str, access_token: str, version: str, http: ClienteHttp | None = None):
        if not DOMINIO_TIENDA.match(tienda):
            raise ErrorShopify("dominio de tienda inválido")
        self.tienda = tienda
        self.url = f"https://{tienda}/admin/api/{version}/graphql.json"
        self.token = access_token
        self.http = http or ClienteHttp(timeout=20)

    def ejecutar(self, query: str, variables: dict | None = None) -> dict:
        r = self.http.post_json(self.url, {"query": query, "variables": variables or {}},
                                {"X-Shopify-Access-Token": self.token})
        if r.status in (401, 403):
            detalle = _detalle_error_http(r.cuerpo)
            sufijo = f": {detalle}" if detalle else ""
            raise ErrorShopifyAuth(f"GraphQL autorización rechazada (HTTP {r.status}){sufijo}")
        if r.status >= 300:
            detalle = _detalle_error_http(r.cuerpo)
            sufijo = f": {detalle}" if detalle else ""
            raise ErrorShopify(f"GraphQL HTTP {r.status}{sufijo}")
        datos = r.json() or {}
        if datos.get("errors"):
            mensajes = "; ".join(str(e.get("message")) for e in datos["errors"])
            if "access denied" in mensajes.lower() or "unauthorized" in mensajes.lower():
                raise ErrorShopifyAuth("GraphQL: " + mensajes)
            raise ErrorShopify("GraphQL: " + mensajes)
        return datos.get("data") or {}


def consultar_info_tienda(
    tienda: str, access_token: str, version: str, http: ClienteHttp | None = None,
    *, client_id_esperado: str | None = None,
) -> dict:
    datos = AdminGraphQL(tienda, access_token, version, http=http).ejecutar(Q_TIENDA_Y_PERMISOS)
    shop = datos.get("shop") or {}
    inst = datos.get("currentAppInstallation") or {}
    if client_id_esperado and (
        shop.get("myshopifyDomain") != tienda or not shop.get("currencyCode")
        or (inst.get("app") or {}).get("apiKey") != client_id_esperado
        or not isinstance(inst.get("accessScopes"), list)
    ):
        raise ErrorShopify("GraphQL no confirmó el dominio, la moneda, la instalación y sus accesos")
    scopes = sorted({str(s.get("handle")) for s in (inst.get("accessScopes") or []) if s.get("handle")})
    dominio_real = str(shop.get("myshopifyDomain") or tienda).lower()
    if dominio_real != tienda:
        raise ErrorShopify(f"Dominio GraphQL ({dominio_real}) no coincide con la sesión ({tienda})")
    return {
        "nombre": shop.get("name") or tienda,
        "url_publica": (shop.get("primaryDomain") or {}).get("url") or f"https://{tienda}",
        "moneda": str(shop.get("currencyCode") or "").upper(),
        "scopes": scopes,
        "dominio_verificado": dominio_real,
    }
