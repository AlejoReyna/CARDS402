"""Piezas compartidas por las Lambdas: contexto perezoso y respuestas HTTP."""
from __future__ import annotations

import base64
import json
import logging
import time

from .. import dominio as d
from ..config import Config
from ..emisores import crear_emisor
from ..pey import ClientePey
from ..repo import Repo
from ..secretos import Secretos
from ..servicio import Contexto
from ..shopify import AdminGraphQL, refrescar_token_shopify, token_requiere_renovacion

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

    if cfg.entorno == "simulacion":
        def _bloquear_pey(_cred: dict):
            raise d.ErrorPolitica(
                "ClientePey comercial está bloqueado estructuralmente en entorno simulacion.",
                codigo="entorno_simulacion_bloqueado",
                status=403,
            )

        def _bloquear_emisor(_tienda: dict):
            raise d.ErrorPolitica(
                "Emisor Shopify comercial está bloqueado estructuralmente en entorno simulacion.",
                codigo="entorno_simulacion_bloqueado",
                status=403,
            )

        return Contexto(
            cfg=cfg,
            repo=Repo(cfg.tabla),
            secretos=secretos,
            fabrica_pey=_bloquear_pey,
            fabrica_emisor=_bloquear_emisor,
            invocar_emisor=lambda _lote_id: None,
        )

    def fabrica_pey(cred: dict) -> ClientePey:
        if cfg.staging_solo_lectura:
            raise d.ErrorPolitica("pey bloqueado en staging solo lectura.", codigo="staging_solo_lectura", status=403)
        return ClientePey(cred["api_key"], cfg.pey_base_url, cred.get("bank_account_id"))

    def fabrica_emisor(tienda: dict):
        if cfg.staging_solo_lectura:
            raise d.ErrorPolitica("Emisor bloqueado en staging solo lectura.", codigo="staging_solo_lectura", status=403)
        tok = tienda.get("access_token")
        if not tok:
            sec_tok = secretos.token_shopify(tienda["tienda"], forzar_lectura=True) or {}
            if token_requiere_renovacion(sec_tok) and sec_tok.get("refresh_token"):
                cid = str(sec_tok.get("client_id") or "")
                sec_app = secretos.apps_shopify().get(cid) or ""
                if cid and sec_app:
                    renovado = refrescar_token_shopify(tienda["tienda"], cid, sec_app, sec_tok["refresh_token"])
                    ahora_ts = int(time.time())
                    exp_in = int(renovado.get("expires_in") or 0)
                    ref_in = int(renovado.get("refresh_token_expires_in") or 0)
                    secretos.guardar_token_shopify(
                        tienda["tienda"],
                        cid,
                        renovado["access_token"],
                        refresh_token=str(renovado.get("refresh_token") or sec_tok.get("refresh_token") or ""),
                        expires_at=ahora_ts + exp_in if exp_in > 0 else 0,
                        refresh_token_expires_at=ahora_ts + ref_in if ref_in > 0 else 0,
                    )
                    sec_tok = secretos.token_shopify(tienda["tienda"], forzar_lectura=True) or {}
            tok = sec_tok.get("access_token") or ""
        admin = AdminGraphQL(tienda["tienda"], tok, cfg.shopify_api_version)
        return crear_emisor(
            cfg.emisor,
            admin,
            secretos.variante_plan_b(tienda["tienda"]),
            plan_b_habilitado=cfg.plan_b_habilitado,
        )

    return Contexto(cfg=cfg, repo=Repo(cfg.tabla), secretos=secretos, fabrica_pey=fabrica_pey,
                    fabrica_emisor=fabrica_emisor, invocar_emisor=_invocar_emisor_lambda(cfg))


def contexto() -> Contexto:
    global _ctx
    if _ctx is None:
        _ctx = construir_contexto()
    return _ctx


def fijar_contexto(ctx: Contexto | None) -> None:
    """Para pruebas y servidor local."""
    global _ctx
    _ctx = ctx


def json_resp(status: int, datos, extra: dict | None = None) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            **(extra or {}),
        },
        "body": json.dumps(datos, ensure_ascii=False),
    }


def html_resp(status: int, html_body: str, extra: dict | None = None) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            **(extra or {}),
        },
        "body": html_body,
    }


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


def query_params(evento: dict) -> dict:
    return {str(k).lower(): str(v) for k, v in (evento.get("queryStringParameters") or {}).items()}


def base_url(evento: dict, cfg: Config) -> str:
    if cfg.base_url_publica:
        return cfg.base_url_publica
    h = encabezados(evento)
    proto = h.get("x-forwarded-proto", "https")
    host = h.get("host") or (evento.get("requestContext") or {}).get("domainName", "")
    return f"{proto}://{host}" if host else ""
