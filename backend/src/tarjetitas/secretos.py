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
import threading
import time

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
        self._lock_global = threading.Lock()
        self._locks_tienda: dict[str, threading.RLock] = {}

    def _lock_de(self, tienda: str) -> threading.RLock:
        with self._lock_global:
            lk = self._locks_tienda.get(tienda)
            if lk is None:
                lk = threading.RLock()
                self._locks_tienda[tienda] = lk
            return lk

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

    def _leer_secreto_con_version(self, nombre: str, *, stage: str | None = None) -> tuple[dict | None, str | None]:
        try:
            kwargs: dict = {"SecretId": nombre}
            if stage:
                kwargs["VersionStage"] = stage
            resp = self.cliente.get_secret_value(**kwargs)
            return json.loads(resp["SecretString"]), resp.get("VersionId")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
            return None, None

    def _leer_secreto(self, nombre: str) -> dict | None:
        datos, _ = self._leer_secreto_con_version(nombre)
        return datos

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

    def token_shopify(self, tienda: str, *, forzar_lectura: bool = False) -> dict | None:
        with self._lock_de(tienda):
            if forzar_lectura or tienda not in self._shopify_tokens:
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
        nombre = f"{self.prefijo}{tienda}/shopify"
        with self._lock_de(tienda):
            prev = self._leer_secreto(nombre) or {}
            datos: dict = {
                "client_id": client_id,
                "access_token": access_token,
                "token_version": int(prev.get("token_version") or 0) + 1,
                "actualizado_ts": int(time.time()),
            }
            if refresh_token:
                datos["refresh_token"] = refresh_token
            if expires_at:
                datos["expires_at"] = int(expires_at)
            if refresh_token_expires_at:
                datos["refresh_token_expires_at"] = int(refresh_token_expires_at)
            self._escribir_secreto(nombre, datos)
            self._shopify_tokens[tienda] = datos

    def invalidar_token_shopify(
        self,
        tienda: str,
        *,
        solo_si_token: str | None = None,
        solo_si_version: int | None = None,
    ) -> None:
        nombre = f"{self.prefijo}{tienda}/shopify"
        with self._lock_de(tienda):
            actual, ver_antes = self._leer_secreto_con_version(nombre)
            if solo_si_token:
                if actual and actual.get("access_token") and actual.get("access_token") != solo_si_token:
                    # Otro worker ya rotó el token; refrescar caché local sin borrar el nuevo token.
                    self._shopify_tokens[tienda] = actual
                    return
            if solo_si_version is not None:
                if actual and int(actual.get("token_version") or 0) != int(solo_si_version):
                    self._shopify_tokens[tienda] = actual
                    return

            datos = {
                "client_id": "",
                "access_token": "",
                "token_version": int((actual or {}).get("token_version") or 0) + 1,
                "actualizado_ts": int(time.time()),
            }
            try:
                self._escribir_secreto(nombre, datos)
            except ClientError:
                self._shopify_tokens[tienda] = None
                return

            # Detección de escritura intercalada entre lectura e invalidación vía versión AWSPREVIOUS
            if solo_si_token or solo_si_version is not None:
                try:
                    prev_datos, prev_ver = self._leer_secreto_con_version(nombre, stage="AWSPREVIOUS")
                except ClientError:
                    prev_datos, prev_ver = None, None
                if (
                    prev_ver
                    and ver_antes
                    and prev_ver != ver_antes
                    and isinstance(prev_datos, dict)
                    and prev_datos.get("access_token")
                    and (not solo_si_token or prev_datos.get("access_token") != solo_si_token)
                ):
                    restaurado = dict(prev_datos)
                    restaurado["token_version"] = max(
                        int(prev_datos.get("token_version") or 0),
                        int(datos["token_version"]),
                    )
                    try:
                        self.cliente.put_secret_value(SecretId=nombre, SecretString=json.dumps(restaurado))
                        self._shopify_tokens[tienda] = restaurado
                        return
                    except ClientError:
                        pass
            self._shopify_tokens[tienda] = None
