"""Secrets Manager. Nunca se guardan llaves ni tokens offline en código ni en DynamoDB.

Secreto de la app (APP_SECRET_ID), JSON:
{
  "apps": {"<client_id>": "<client secret>"},
  "pey": {"api_key": "...", "webhook_secret": "whsec_...", "bank_account_id": "..."},
  "llave_codigos": "<generada por CDK, 64 caracteres>",
  "variantes_plan_b": {}
}
Secreto de Shopify por tienda (STORE_SECRET_PREFIX + tienda + "/shopify"):
{"client_id": "...", "access_token": "shpat_..."}
Secreto de pey por tienda (solo si modo vender se habilita explícitamente, STORE_SECRET_PREFIX + tienda):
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
        self._shopify_tokens: dict[str, dict | None] = {}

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

    def _leer_secreto(self, nombre: str) -> dict | None:
        try:
            valor = self.cliente.get_secret_value(SecretId=nombre)["SecretString"]
            return json.loads(valor)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            return None

    def _escribir_secreto(self, nombre: str, datos: dict) -> None:
        texto = json.dumps(datos)
        try:
            self.cliente.put_secret_value(SecretId=nombre, SecretString=texto)
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            self.cliente.create_secret(Name=nombre, SecretString=texto)

    def tienda(self, tienda: str) -> dict | None:
        if tienda not in self._tiendas:
            self._tiendas[tienda] = self._leer_secreto(self.prefijo + tienda)
        return self._tiendas[tienda]

    def guardar_tienda(self, tienda: str, datos: dict) -> None:
        self._escribir_secreto(self.prefijo + tienda, datos)
        self._tiendas[tienda] = datos

    def token_shopify(self, tienda: str) -> dict | None:
        if tienda not in self._shopify_tokens:
            self._shopify_tokens[tienda] = self._leer_secreto(f"{self.prefijo}{tienda}/shopify")
        return self._shopify_tokens[tienda]

    def guardar_token_shopify(
        self,
        tienda: str,
        client_id: str,
        access_token: str,
        *,
        refresh_token: str = "",
        expires_at: int = 0,
        refresh_token_expires_at: int = 0,
    ) -> None:
        datos: dict = {"client_id": client_id, "access_token": access_token}
        if refresh_token:
            datos["refresh_token"] = refresh_token
        if expires_at:
            datos["expires_at"] = int(expires_at)
        if refresh_token_expires_at:
            datos["refresh_token_expires_at"] = int(refresh_token_expires_at)
        self._escribir_secreto(f"{self.prefijo}{tienda}/shopify", datos)
        self._shopify_tokens[tienda] = datos

    def invalidar_token_shopify(self, tienda: str) -> None:
        datos = {"client_id": "", "access_token": ""}
        try:
            self._escribir_secreto(f"{self.prefijo}{tienda}/shopify", datos)
        except ClientError:
            pass
        self._shopify_tokens[tienda] = None
