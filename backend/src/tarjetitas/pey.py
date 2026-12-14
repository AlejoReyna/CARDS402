"""Cliente de pey para cobros CoDi, consulta de transacción y lectura de webhooks.

Verificado contra la especificación pública https://docs.pey.mx/openapi.json:
- POST {base}/codi/pn (push con phoneNumber), Authorization: Bearer <llave>.
- POST {base}/codi/qr (QR, opcional/secundario).
- GET  {base}/transaction/{id} (conciliación oficial de una transacción por ULID).
- Cuerpo de cobro: amount (pesos MXN), concept (<=40 chars), numRef (1-7 dígitos),
  expiration (segundos, mínimo 360 = 6 min), bankAccountId (opcional), metadata.
- Webhook Standard Webhooks: type codi.pn.payment_received | codi.qr.payment_received,
  amount, transactionId, codiQrId (en QR), numRef, concept, metadata.externalMetadata.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal

from .dominio import centavos_a_pesos_numero
from .red import ClienteHttp, ErrorRedIncierto

TIPOS_PAGO = ("codi.pn.payment_received", "codi.qr.payment_received")


class ErrorPey(Exception):
    pass


class ErrorPeyIncierto(ErrorPey):
    """Timeout o error 5xx donde el push pudo haberse enviado; no reenviar a ciegas."""


@dataclass
class Cobro:
    metodo: str  # "push" | "qr"
    proveedor_id: str  # transactionId (push) o id del QR
    qr: str | None = None


@dataclass
class EventoPago:
    tipo: str
    metodo: str  # "push" | "qr"
    transaction_id: str
    proveedor_id: str
    monto_centavos: int
    lote_id: str | None
    tienda: str | None
    num_ref: str | None
    bank_account_id: str | None
    externos: dict
    currency: str | None = None
    api_key_id: str | None = None


class ClientePey:
    def __init__(self, api_key: str, base_url: str = "https://api.pey.mx", bank_account_id: str | None = None,
                 http: ClienteHttp | None = None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.bank_account_id = bank_account_id
        self.http = http or ClienteHttp()

    def cobrar(self, *, monto_centavos: int, concepto: str, num_ref: str, metadata: dict,
               telefono: str | None = None, expiracion_seg: int = 360) -> Cobro:
        if not re.fullmatch(r"\d{1,7}", num_ref):
            raise ErrorPey("numRef debe tener de 1 a 7 dígitos")
        if expiracion_seg < 360:
            raise ErrorPey("expiration debe ser de al menos 360 segundos")
        cuerpo = {
            "amount": centavos_a_pesos_numero(monto_centavos),
            "concept": concepto[:40],
            "numRef": num_ref,
            "expiration": int(expiracion_seg),
            "metadata": metadata,
        }
        if self.bank_account_id:
            cuerpo["bankAccountId"] = self.bank_account_id
        push = bool(telefono)
        if push:
            if not re.fullmatch(r"\d{10}", telefono or ""):
                raise ErrorPey("El celular debe tener 10 dígitos")
            cuerpo["phoneNumber"] = telefono
        url = self.base_url + ("/codi/pn" if push else "/codi/qr")
        try:
            r = self.http.post_json(url, cuerpo, {"Authorization": "Bearer " + self.api_key})
        except ErrorRedIncierto as exc:
            raise ErrorPeyIncierto(f"Tiempo de espera o error de red con pey: {exc}") from exc
        if r.status >= 500:
            raise ErrorPeyIncierto(f"pey devolvió estado incierto (HTTP {r.status})")
        if r.status >= 300:
            raise ErrorPey(f"pey rechazó el cobro (HTTP {r.status})")
        try:
            datos = r.json() or {}
        except ValueError as exc:
            raise ErrorPeyIncierto("pey devolvió una respuesta ilegible") from exc
        if push:
            tx = datos.get("transactionId")
            if not tx:
                raise ErrorPeyIncierto("pey no devolvió transactionId")
            return Cobro("push", str(tx))
        qr_id, qr = datos.get("id"), datos.get("qrString")
        if not qr_id or not qr:
            raise ErrorPeyIncierto("pey no devolvió el QR")
        return Cobro("qr", str(qr_id), str(qr))

    def consultar_transaccion(self, transaction_id: str) -> dict | None:
        """Consulta el estado real de una transacción vía GET /transaction/{id} (OpenAPI de pey)."""
        if not transaction_id:
            return None
        url = f"{self.base_url}/transaction/{transaction_id}"
        try:
            r = self.http.get_json(url, {"Authorization": "Bearer " + self.api_key})
        except ErrorRedIncierto as exc:
            raise ErrorPeyIncierto(f"No se pudo consultar la transacción en pey: {exc}") from exc
        if r.status == 404:
            return None
        if r.status >= 500:
            raise ErrorPeyIncierto(f"pey devolvió HTTP {r.status} al consultar transacción")
        if r.status >= 300:
            raise ErrorPey(f"pey rechazó la consulta de transacción (HTTP {r.status})")
        datos = r.json() or {}
        return datos if isinstance(datos, dict) else None


def leer_evento(cuerpo: bytes) -> EventoPago | None:
    """Devuelve None si el evento no es un pago (se ignora). Lanza ValueError si está mal formado."""
    datos = json.loads(cuerpo)
    if not isinstance(datos, dict):
        raise ValueError("evento no es un objeto JSON")
    tipo = datos.get("type")
    if tipo not in TIPOS_PAGO:
        return None
    tx = datos.get("transactionId")
    monto = datos.get("amount")
    if not tx or monto is None:
        raise ValueError("evento de pago sin transactionId o amount")
    texto = str(monto)
    if not re.fullmatch(r"\d+(\.\d{1,2})?", texto):
        raise ValueError("amount inválido")
    centavos = int(Decimal(texto) * 100)
    if centavos <= 0:
        raise ValueError("amount debe ser positivo")
    push = tipo == "codi.pn.payment_received"
    proveedor_id = tx if push else datos.get("codiQrId")
    if not proveedor_id:
        raise ValueError("evento de QR sin codiQrId")
    meta = datos.get("metadata") or {}
    externos = (meta.get("externalMetadata") if isinstance(meta, dict) else None) or {}
    if not isinstance(externos, dict):
        externos = {}
    num_ref = datos.get("numRef")
    bank_account_id = datos.get("bankAccountId") or (meta.get("bankAccountId") if isinstance(meta, dict) else None)
    currency = datos.get("currency")
    api_key_id = datos.get("apiKeyId")
    return EventoPago(
        tipo=tipo,
        metodo="push" if push else "qr",
        transaction_id=str(tx),
        proveedor_id=str(proveedor_id),
        monto_centavos=centavos,
        lote_id=str(externos["lote_id"]) if externos.get("lote_id") else None,
        tienda=str(externos["tienda"]).lower() if externos.get("tienda") else None,
        num_ref=str(num_ref) if num_ref is not None else None,
        bank_account_id=str(bank_account_id) if bank_account_id else None,
        externos=dict(externos),
        currency=str(currency).upper() if currency else None,
        api_key_id=str(api_key_id) if api_key_id else None,
    )
