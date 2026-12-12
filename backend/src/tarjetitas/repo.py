"""DynamoDB de tabla única.

  PK                    SK               Qué es
  TIENDA#{tienda}       META             tienda instalada (token offline, marca, adeudo)
  LOTE#{lote_id}        META             lote (gsi1: TIENDA#{tienda} / LOTE#{creado})
  LOTE#{lote_id}        TARJETA#{0001}   tarjeta del lote
  COBRO#{transaction}   META             pago de pey ya procesado (idempotencia)
  SERVICIO#{id}         META             cobro de la tarifa acumulada de una tienda
  CONTADOR              NUMREF           contador atómico para el numRef de 7 dígitos
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from . import dominio as d


def ahora_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _limpio(item: dict) -> dict:
    """Convierte Decimal de DynamoDB a int (todo lo numérico aquí son enteros)."""
    salida = {}
    for k, v in item.items():
        if k in ("PK", "SK", "gsi1pk", "gsi1sk"):
            continue
        if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float)):
            v = int(v)
        elif isinstance(v, list):
            v = [int(x) if hasattr(x, "as_integer_ratio") and not isinstance(x, (int, float)) else x for x in v]
        salida[k] = v
    return salida


class Duplicado(Exception):
    pass


class EstadoInvalido(Exception):
    pass


class Repo:
    def __init__(self, tabla: str, dynamodb=None):
        self.recurso = dynamodb or boto3.resource("dynamodb")
        self.t = self.recurso.Table(tabla)
        self.cliente = self.t.meta.client
        self.nombre = tabla

    # Tiendas -----------------------------------------------------------------
    def tienda(self, tienda: str) -> dict | None:
        r = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"}).get("Item")
        return _limpio(r) if r else None

    def guardar_instalacion(self, tienda: str, client_id: str, access_token: str, info: dict) -> None:
        self.t.update_item(
            Key={"PK": f"TIENDA#{tienda}", "SK": "META"},
            UpdateExpression=(
                "SET tienda=:t, client_id=:c, access_token=:a, nombre=:n, url_publica=:u, moneda=:m, "
                "instalada=:i, adeudo=if_not_exists(adeudo, :cero), color=if_not_exists(color, :col), "
                "pey_conectada=if_not_exists(pey_conectada, :f)"
            ),
            ExpressionAttributeValues={
                ":t": tienda, ":c": client_id, ":a": access_token, ":n": info.get("nombre", tienda),
                ":u": info.get("url_publica", f"https://{tienda}"), ":m": info.get("moneda", "MXN"),
                ":i": ahora_iso(), ":cero": 0, ":col": "#E4572E", ":f": False,
            },
        )

    def guardar_marca(self, tienda: str, logo_url: str, color: str, nombre: str | None = None) -> None:
        expr, vals = "SET logo_url=:l, color=:c", {":l": logo_url, ":c": color}
        if nombre:
            expr += ", nombre=:n"
            vals[":n"] = nombre
        self.t.update_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"}, UpdateExpression=expr,
                           ExpressionAttributeValues=vals)

    def marcar_pey_conectada(self, tienda: str) -> None:
        self.t.update_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"},
                           UpdateExpression="SET pey_conectada=:v", ExpressionAttributeValues={":v": True})

    def sumar_adeudo(self, tienda: str, centavos: int) -> None:
        self.t.update_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"},
                           UpdateExpression="ADD adeudo :c", ExpressionAttributeValues={":c": centavos})

    # Contador ----------------------------------------------------------------
    def siguiente_num_ref(self) -> str:
        r = self.t.update_item(Key={"PK": "CONTADOR", "SK": "NUMREF"}, UpdateExpression="ADD n :uno",
                               ExpressionAttributeValues={":uno": 1}, ReturnValues="UPDATED_NEW")
        return str(int(r["Attributes"]["n"]) % 10_000_000 or 1)

    # Lotes -------------------------------------------------------------------
    def crear_lote(self, lote: dict, tarjetas: list[dict]) -> None:
        creado = lote["creado"]
        items = [{"Put": {"TableName": self.nombre, "Item": {
            "PK": f"LOTE#{lote['lote_id']}", "SK": "META",
            "gsi1pk": f"TIENDA#{lote['tienda']}", "gsi1sk": f"LOTE#{creado}", **lote},
            "ConditionExpression": "attribute_not_exists(PK)"}}]
        # Transacción para el META + las primeras tarjetas; el resto va en lotes de escritura.
        with self.t.batch_writer() as bw:
            for t in tarjetas:
                bw.put_item(Item={"PK": f"LOTE#{lote['lote_id']}", "SK": f"TARJETA#{t['indice']:04d}", **t})
        self.cliente.transact_write_items(TransactItems=items)

    def lote(self, lote_id: str) -> tuple[dict | None, list[dict]]:
        r = self.t.query(KeyConditionExpression=Key("PK").eq(f"LOTE#{lote_id}"))
        meta, tarjetas = None, []
        for it in r.get("Items", []):
            if it["SK"] == "META":
                meta = _limpio(it)
            else:
                tarjetas.append(_limpio(it))
        tarjetas.sort(key=lambda t: t["indice"])
        return meta, tarjetas

    def lotes_de_tienda(self, tienda: str, limite: int = 50) -> list[dict]:
        r = self.t.query(IndexName="gsi1", KeyConditionExpression=Key("gsi1pk").eq(f"TIENDA#{tienda}"),
                         ScanIndexForward=False, Limit=limite)
        return [_limpio(i) for i in r.get("Items", [])]

    def guardar_cobro_del_lote(self, lote_id: str, metodo: str, proveedor_id: str) -> None:
        self.t.update_item(Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                           UpdateExpression="SET metodo=:m, proveedor_id=:p",
                           ExpressionAttributeValues={":m": metodo, ":p": proveedor_id})

    def cambiar_estado(self, lote_id: str, nuevo: str, desde: tuple[str, ...]) -> bool:
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression="SET estado=:n, actualizado=:a",
                ConditionExpression="estado IN (" + ",".join(f":d{i}" for i in range(len(desde))) + ")",
                ExpressionAttributeValues={":n": nuevo, ":a": ahora_iso(),
                                           **{f":d{i}": e for i, e in enumerate(desde)}},
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def registrar_pago(self, transaction_id: str, lote_id: str, monto: int, webhook_id: str) -> None:
        """Atómico: marca el cobro como procesado y pasa el lote de pendiente_pago a pagado."""
        try:
            self.cliente.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.nombre, "Item": {
                    "PK": f"COBRO#{transaction_id}", "SK": "META", "lote_id": lote_id,
                    "monto": monto, "webhook_id": webhook_id, "recibido": ahora_iso()},
                    "ConditionExpression": "attribute_not_exists(PK)"}},
                {"Update": {"TableName": self.nombre, "Key": {"PK": f"LOTE#{lote_id}", "SK": "META"},
                            "UpdateExpression": "SET estado=:p, pagado=:a, transaction_id=:tx",
                            "ConditionExpression": "estado = :pend",
                            "ExpressionAttributeValues": {":p": d.PAGADO, ":a": ahora_iso(),
                                                          ":tx": transaction_id, ":pend": d.PENDIENTE_PAGO}}},
            ])
        except ClientError as e:
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            razones = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if razones and razones[0] == "ConditionalCheckFailed":
                raise Duplicado(transaction_id) from None
            raise EstadoInvalido(lote_id) from None

    def cobro_procesado(self, transaction_id: str) -> bool:
        return "Item" in self.t.get_item(Key={"PK": f"COBRO#{transaction_id}", "SK": "META"})

    def marcar_monto_incorrecto(self, lote_id: str, transaction_id: str, monto: int) -> None:
        self.t.update_item(Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                           UpdateExpression="SET alerta=:a",
                           ExpressionAttributeValues={":a": f"pago {transaction_id} por {monto} centavos no coincide"})

    def actualizar_tarjeta(self, lote_id: str, indice: int, **campos) -> None:
        campos["actualizado"] = ahora_iso()
        nombres = {f"#k{i}": k for i, k in enumerate(campos)}
        valores = {f":v{i}": v for i, v in enumerate(campos.values())}
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": f"TARJETA#{indice:04d}"},
            UpdateExpression="SET " + ", ".join(f"#k{i}=:v{i}" for i in range(len(campos))),
            ExpressionAttributeNames=nombres, ExpressionAttributeValues=valores,
        )

    # Cobro de servicio --------------------------------------------------------
    def crear_servicio(self, servicio_id: str, tienda: str, monto: int) -> None:
        self.t.put_item(Item={"PK": f"SERVICIO#{servicio_id}", "SK": "META", "servicio_id": servicio_id,
                              "tienda": tienda, "monto": monto, "estado": "pendiente", "creado": ahora_iso()})

    def servicio(self, servicio_id: str) -> dict | None:
        r = self.t.get_item(Key={"PK": f"SERVICIO#{servicio_id}", "SK": "META"}).get("Item")
        return _limpio(r) if r else None

    def registrar_pago_servicio(self, transaction_id: str, servicio_id: str, tienda: str, monto: int,
                                webhook_id: str) -> None:
        try:
            self.cliente.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.nombre, "Item": {
                    "PK": f"COBRO#{transaction_id}", "SK": "META", "servicio_id": servicio_id,
                    "monto": monto, "webhook_id": webhook_id, "recibido": ahora_iso()},
                    "ConditionExpression": "attribute_not_exists(PK)"}},
                {"Update": {"TableName": self.nombre, "Key": {"PK": f"SERVICIO#{servicio_id}", "SK": "META"},
                            "UpdateExpression": "SET estado=:p", "ConditionExpression": "estado = :pend",
                            "ExpressionAttributeValues": {":p": "pagado", ":pend": "pendiente"}}},
                {"Update": {"TableName": self.nombre, "Key": {"PK": f"TIENDA#{tienda}", "SK": "META"},
                            "UpdateExpression": "ADD adeudo :m",
                            "ExpressionAttributeValues": {":m": -monto}}},
            ])
        except ClientError as e:
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            razones = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if razones and razones[0] == "ConditionalCheckFailed":
                raise Duplicado(transaction_id) from None
            raise EstadoInvalido(servicio_id) from None


def nuevo_id() -> str:
    """Id corto, ordenable en el tiempo, solo letras y dígitos (cabe en la nota y el token)."""
    import secrets

    return f"{int(time.time()):x}{secrets.token_hex(4)}"
