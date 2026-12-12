"""Secrets Manager. Nunca se guardan llaves en el código ni en DynamoDB.

Secreto de la app (APP_SECRET_ID), JSON:
{
  "apps": {"<client_id monetta>": "<client secret>", "<client_id segunda>": "<client secret>"},
  "pey": {"api_key": "...", "webhook_secret": "whsec_...", "bank_account_id": "..."},
  "llave_codigos": "<generada por CDK, 64 caracteres>",
  "variantes_plan_b": {"monetta.myshopify.com": "gid://shopify/ProductVariant/..."}
}
Secreto por tienda que vende (STORE_SECRET_PREFIX + tienda):
{"api_key": "...", "webhook_secret": "whsec_...", "bank_account_id": "..."}
"""
from __future__ import annotations

import hashlib
import json

import boto3
from botocore.exceptions import ClientError


class Secretos:
    def __init__(self, id_app: str, prefijo_tienda: str, cliente=None):
        self.id_app = id_app
        self.prefijo = prefijo_tienda
        self.cliente = cliente or boto3.client("secretsmanager")
        self._app: dict | None = None
        self._tiendas: dict[str, dict | None] = {}

    def app(self) -> dict:
        if self._app is None:
            self._app = json.loads(self.cliente.get_secret_value(SecretId=self.id_app)["SecretString"])
        return self._app

    def apps_shopify(self) -> dict[str, str]:
        return self.app().get("apps", {})

    def pey_tarjetitas(self) -> dict:
        return self.app().get("pey", {})

    def llave_codigos(self) -> bytes:
        """CDK la genera al crear el secreto. Cambiarla invalida los códigos y ligas ya emitidos."""
        valor = str(self.app().get("llave_codigos") or "")
        if len(valor) < 32:
            raise RuntimeError("llave_codigos falta o es muy corta en el secreto de la app")
        return hashlib.sha256(valor.encode()).digest()

    def variante_plan_b(self, tienda: str) -> str | None:
        return (self.app().get("variantes_plan_b") or {}).get(tienda)

    def tienda(self, tienda: str) -> dict | None:
        if tienda not in self._tiendas:
            try:
                valor = self.cliente.get_secret_value(SecretId=self.prefijo + tienda)["SecretString"]
                self._tiendas[tienda] = json.loads(valor)
            except ClientError as e:
                if e.response["Error"]["Code"] != "ResourceNotFoundException":
                    raise
                self._tiendas[tienda] = None
        return self._tiendas[tienda]

    def guardar_tienda(self, tienda: str, datos: dict) -> None:
        nombre = self.prefijo + tienda
        texto = json.dumps(datos)
        try:
            self.cliente.put_secret_value(SecretId=nombre, SecretString=texto)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            self.cliente.create_secret(Name=nombre, SecretString=texto)
        self._tiendas[tienda] = datos
