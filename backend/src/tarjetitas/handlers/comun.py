"""Piezas compartidas por las Lambdas: contexto perezoso y respuestas HTTP."""
from __future__ import annotations

import base64
import json
import logging

from ..config import Config
from ..emisores import crear_emisor
from ..pey import ClientePey
from ..repo import Repo
from ..secretos import Secretos
from ..servicio import Contexto
from ..shopify import AdminGraphQL

log = logging.getLogger("tarjetitas")
log.setLevel(logging.INFO)

_ctx: Contexto | None = None


def _invocar_emisor_lambda(cfg: Config):
    def invocar(lote_id: str) -> None:
        import boto3

        boto3.client("lambda").invoke(FunctionName=cfg.emisor_function, InvocationType="Event",
                                      Payload=json.dumps({"lote_id": lote_id}).encode())
    return invocar


def construir_contexto() -> Contexto:
    cfg = Config.desde_entorno()
    secretos = Secretos(cfg.secreto_app, cfg.prefijo_secretos_tienda)

    def fabrica_pey(cred: dict) -> ClientePey:
        return ClientePey(cred["api_key"], cfg.pey_base_url, cred.get("bank_account_id"))

    def fabrica_emisor(tienda: dict):
        admin = AdminGraphQL(tienda["tienda"], tienda["access_token"], cfg.shopify_api_version)
        return crear_emisor(cfg.emisor, admin, secretos.variante_plan_b(tienda["tienda"]))

    return Contexto(cfg=cfg, repo=Repo(cfg.tabla), secretos=secretos, fabrica_pey=fabrica_pey,
                    fabrica_emisor=fabrica_emisor, invocar_emisor=_invocar_emisor_lambda(cfg))


def contexto() -> Contexto:
    global _ctx
    if _ctx is None:
        _ctx = construir_contexto()
    return _ctx


def fijar_contexto(ctx: Contexto | None) -> None:
    """Para pruebas."""
    global _ctx
    _ctx = ctx


def json_resp(status: int, datos) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json; charset=utf-8",
                                              "Cache-Control": "no-store"},
            "body": json.dumps(datos, ensure_ascii=False)}


def html_resp(status: int, html: str, extra: dict | None = None) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "text/html; charset=utf-8", **(extra or {})},
            "body": html}


def cuerpo_bytes(evento: dict) -> bytes:
    cuerpo = evento.get("body") or ""
    if evento.get("isBase64Encoded"):
        return base64.b64decode(cuerpo)
    return cuerpo.encode()


def cuerpo_json(evento: dict) -> dict:
    try:
        datos = json.loads(cuerpo_bytes(evento) or b"{}")
    except json.JSONDecodeError:
        return {}
    return datos if isinstance(datos, dict) else {}


def encabezados(evento: dict) -> dict:
    return {k.lower(): v for k, v in (evento.get("headers") or {}).items()}


def base_url(evento: dict, cfg: Config) -> str:
    if cfg.base_url_publica:
        return cfg.base_url_publica
    dominio = (evento.get("requestContext") or {}).get("domainName", "")
    return f"https://{dominio}" if dominio else ""
