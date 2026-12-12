"""Cliente de pey para cobros CoDi y lectura de su webhook de pago.

Formato tomado del adaptador que ya funciona en producción en Clabe402 (apps/api/src/adapters/pey.ts
y application/webhook.ts), reescrito aquí en Python:
- POST {base}/codi/pn (push, con phoneNumber) o {base}/codi/qr, Authorization: Bearer <llave>.
- Cuerpo: amount (número en pesos), concept, numRef (1 a 7 dígitos), expiration (minutos),
  bankAccountId, metadata (lo nuestro). Push responde {transactionId}; QR responde {id, qrString}.
- Webhook: type codi.pn.payment_received | codi.qr.payment_received, amount, transactionId,
  codiQrId (en QR), numRef, concept, metadata.externalMetadata.<lo nuestro>.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal

from .dominio import centavos_a_pesos_numero
from .red import ClienteHttp

TIPOS_PAGO = ("codi.pn.payment_received", "codi.qr.payment_received")


class ErrorPey(Exception):
    pass


@dataclass
class Cobro:
    metodo: str  # "push" | "qr"
    proveedor_id: str  # transactionId (push) o id del QR
    qr: str | None = None


@dataclass
class EventoPago:
    tipo: str
    transaction_id: str
    proveedor_id: str
    monto_centavos: int
    lote_id: str | None
    num_ref: str | None
    externos: dict


class ClientePey:
    def __init__(self, api_key: str, base_url: str = "https://api.pey.mx", bank_account_id: str | None = None,
                 http: ClienteHttp | None = None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.bank_account_id = bank_account_id
        self.http = http or ClienteHttp()

    def cobrar(self, *, monto_centavos: int, concepto: str, num_ref: str, metadata: dict,
               telefono: str | None = None, expiracion_min: int = 360) -> Cobro:
        if not re.fullmatch(r"\d{1,7}", num_ref):
            raise ErrorPey("numRef debe tener de 1 a 7 dígitos")
        cuerpo = {
            "amount": centavos_a_pesos_numero(monto_centavos),
            "concept": concepto[:40],
            "numRef": num_ref,
            "expiration": expiracion_min,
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
        r = self.http.post_json(url, cuerpo, {"Authorization": "Bearer " + self.api_key})
        if r.status >= 300:
            raise ErrorPey(f"pey rechazó el cobro (HTTP {r.status})")
        datos = r.json() or {}
        if push:
            tx = datos.get("transactionId")
            if not tx:
                raise ErrorPey("pey no devolvió transactionId")
            return Cobro("push", str(tx))
        qr_id, qr = datos.get("id"), datos.get("qrString")
        if not qr_id or not qr:
            raise ErrorPey("pey no devolvió el QR")
        return Cobro("qr", str(qr_id), str(qr))


def leer_evento(cuerpo: bytes) -> EventoPago | None:
    """Devuelve None si el evento no es un pago (se ignora). Lanza ValueError si está mal formado."""
    datos = json.loads(cuerpo)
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
    push = tipo == "codi.pn.payment_received"
    proveedor_id = tx if push else datos.get("codiQrId")
    if not proveedor_id:
        raise ValueError("evento de QR sin codiQrId")
    externos = ((datos.get("metadata") or {}).get("externalMetadata") or {})
    return EventoPago(
        tipo=tipo,
        transaction_id=str(tx),
        proveedor_id=str(proveedor_id),
        monto_centavos=centavos,
        lote_id=externos.get("lote_id"),
        num_ref=datos.get("numRef"),
        externos=dict(externos),
    )
