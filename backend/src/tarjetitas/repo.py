"""DynamoDB de tabla única con idempotencia, topes atómicos, buffer de webhooks y locks con vencimiento.

  PK                             SK               Qué es
  TIENDA#{tienda}                META             metadatos de la tienda (sin access_token en claro)
  TOPE#{tienda}                  ACUMULADO        reserva atómica de saldo emitido acumulado
  IDEM#{tienda}#{key}            META             clave de idempotencia ligada a intención de lote
  LOTE#{lote_id}                 META             lote (gsi1: TIENDA#{tienda} / LOTE#{creado})
  LOTE#{lote_id}                 TARJETA#{0001}   tarjeta del lote (estado, lock, enlace revocable)
  LOTE#{lote_id}                 WEBHOOK#{tx}     webhook temprano verificado pendiente de cotejar
  COBRO#{transaction}            META             pago de pey ya procesado (idempotencia)
  SERVICIO#{id}                  META             cobro de tarifa (si modo vender se habilita)
  CONTADOR                       NUMREF           contador atómico para numRef de 7 dígitos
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
        if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float, bool)):
            v = int(v)
        elif isinstance(v, list):
            v = [
                int(x) if hasattr(x, "as_integer_ratio") and not isinstance(x, (int, float, bool)) else x
                for x in v
            ]
        salida[k] = v
    return salida


class Duplicado(Exception):
    pass


class EstadoInvalido(Exception):
    pass


class TopeExcedido(Exception):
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

    def guardar_instalacion(self, tienda: str, client_id: str, info: dict) -> None:
        scopes = list(info.get("scopes") or [])
        self.t.update_item(
            Key={"PK": f"TIENDA#{tienda}", "SK": "META"},
            UpdateExpression=(
                "SET tienda=:t, client_id=:c, nombre=:n, url_publica=:u, moneda=:m, scopes=:sc, "
                "instalada=:i, instalacion_activa=:act, adeudo=if_not_exists(adeudo, :cero), "
                "color=if_not_exists(color, :col), pey_conectada=if_not_exists(pey_conectada, :f)"
            ),
            ExpressionAttributeValues={
                ":t": tienda,
                ":c": client_id,
                ":n": info.get("nombre", tienda),
                ":u": info.get("url_publica", f"https://{tienda}"),
                ":m": str(info.get("moneda") or "").upper(),
                ":sc": scopes,
                ":i": ahora_iso(),
                ":act": True,
                ":cero": 0,
                ":col": "#C84B31",
                ":f": False,
            },
        )

    def marcar_desinstalada(self, tienda: str) -> None:
        self.t.update_item(
            Key={"PK": f"TIENDA#{tienda}", "SK": "META"},
            UpdateExpression="SET instalacion_activa=:f, desinstalada=:d",
            ExpressionAttributeValues={":f": False, ":d": ahora_iso()},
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

    # Topes acumulados atómicos -----------------------------------------------
    def tope_acumulado(self, tienda: str) -> int:
        r = self.t.get_item(Key={"PK": f"TOPE#{tienda}", "SK": "ACUMULADO"}).get("Item")
        return int(r["acumulado"]) if r and "acumulado" in r else 0

    def reservar_tope_acumulado(self, tienda: str, monto_centavos: int, tope_max_centavos: int) -> int:
        if monto_centavos > tope_max_centavos:
            raise TopeExcedido(f"El monto {monto_centavos} supera el tope acumulado {tope_max_centavos}")
        max_previo = tope_max_centavos - monto_centavos
        try:
            r = self.t.update_item(
                Key={"PK": f"TOPE#{tienda}", "SK": "ACUMULADO"},
                UpdateExpression="SET acumulado = if_not_exists(acumulado, :cero) + :m, actualizado = :a",
                ConditionExpression="attribute_not_exists(acumulado) OR acumulado <= :max_previo",
                ExpressionAttributeValues={
                    ":cero": 0, ":m": int(monto_centavos), ":max_previo": int(max_previo), ":a": ahora_iso(),
                },
                ReturnValues="UPDATED_NEW",
            )
            return int(r["Attributes"]["acumulado"])
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise TopeExcedido("Se alcanzó el tope acumulado autorizado para esta tienda") from None
            raise

    def liberar_tope_acumulado(self, tienda: str, monto_centavos: int) -> None:
        try:
            self.t.update_item(
                Key={"PK": f"TOPE#{tienda}", "SK": "ACUMULADO"},
                UpdateExpression="SET acumulado = acumulado - :m, actualizado = :a",
                ConditionExpression="attribute_exists(acumulado) AND acumulado >= :m",
                ExpressionAttributeValues={":m": int(monto_centavos), ":a": ahora_iso()},
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    # Idempotencia de creación de lote ----------------------------------------
    def reservar_idempotencia(self, tienda: str, key: str, intent_hash: str, lote_id: str) -> dict | None:
        """Reserva la clave de idempotencia; si ya existía devuelve el registro existente."""
        pk = f"IDEM#{tienda}#{key}"
        try:
            self.t.put_item(
                Item={
                    "PK": pk, "SK": "META", "tienda": tienda, "key": key,
                    "intent_hash": intent_hash, "lote_id": lote_id, "creado": ahora_iso(),
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
            return None
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            existente = self.t.get_item(Key={"PK": pk, "SK": "META"}).get("Item")
            return _limpio(existente) if existente else None

    def liberar_idempotencia(self, tienda: str, key: str, lote_id: str) -> None:
        try:
            self.t.delete_item(
                Key={"PK": f"IDEM#{tienda}#{key}", "SK": "META"},
                ConditionExpression="lote_id = :l",
                ExpressionAttributeValues={":l": lote_id},
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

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
        with self.t.batch_writer() as bw:
            for t in tarjetas:
                bw.put_item(Item={"PK": f"LOTE#{lote['lote_id']}", "SK": f"TARJETA#{t['indice']:04d}", **t})
        self.cliente.transact_write_items(TransactItems=items)

    def lote(self, lote_id: str) -> tuple[dict | None, list[dict]]:
        r = self.t.query(KeyConditionExpression=Key("PK").eq(f"LOTE#{lote_id}"))
        meta, tarjetas = None, []
        for it in r.get("Items", []):
            sk = it["SK"]
            if sk == "META":
                meta = _limpio(it)
            elif sk.startswith("TARJETA#"):
                tarjetas.append(_limpio(it))
        tarjetas.sort(key=lambda t: t["indice"])
        return meta, tarjetas

    def lotes_de_tienda(self, tienda: str, limite: int = 50) -> list[dict]:
        r = self.t.query(IndexName="gsi1", KeyConditionExpression=Key("gsi1pk").eq(f"TIENDA#{tienda}"),
                         ScanIndexForward=False, Limit=limite)
        return [_limpio(i) for i in r.get("Items", [])]

    def guardar_cobro_del_lote(self, lote_id: str, metodo: str, proveedor_id: str, qr: str | None = None) -> None:
        expr = "SET metodo=:m, proveedor_id=:p, actualizado=:a"
        vals: dict = {":m": metodo, ":p": proveedor_id, ":a": ahora_iso()}
        if qr:
            expr += ", qr=:q"
            vals[":q"] = qr
        self.t.update_item(Key={"PK": f"LOTE#{lote_id}", "SK": "META"}, UpdateExpression=expr,
                           ExpressionAttributeValues=vals)

    def marcar_cobro_incierto(self, lote_id: str, motivo: str) -> None:
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
            UpdateExpression="SET estado=:e, alerta=:al, actualizado=:a",
            ConditionExpression="estado = :pend",
            ExpressionAttributeValues={
                ":e": d.COBRO_INCIERTO, ":al": motivo[:300], ":a": ahora_iso(), ":pend": d.PENDIENTE_PAGO,
            },
        )

    def marcar_alerta_lote(self, lote_id: str, alerta: str, nuevo_estado: str | None = None) -> None:
        if nuevo_estado:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression="SET estado=:e, alerta=:al, actualizado=:a",
                ExpressionAttributeValues={":e": nuevo_estado, ":al": alerta[:300], ":a": ahora_iso()},
            )
        else:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression="SET alerta=:al, actualizado=:a",
                ExpressionAttributeValues={":al": alerta[:300], ":a": ahora_iso()},
            )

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

    # Webhooks tempranos (carrera antes de guardar proveedor_id) --------------
    def guardar_webhook_pendiente(self, lote_id: str, evento: dict) -> None:
        tx = evento["transaction_id"]
        try:
            self.t.put_item(
                Item={
                    "PK": f"LOTE#{lote_id}", "SK": f"WEBHOOK#{tx}",
                    "aplicado": False, "recibido": ahora_iso(), **evento,
                },
                ConditionExpression="attribute_not_exists(SK)",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    def webhooks_pendientes(self, lote_id: str) -> list[dict]:
        r = self.t.query(
            KeyConditionExpression=Key("PK").eq(f"LOTE#{lote_id}") & Key("SK").begins_with("WEBHOOK#"),
        )
        return [_limpio(it) for it in r.get("Items", []) if not it.get("aplicado")]

    def marcar_webhook_pendiente_aplicado(self, lote_id: str, transaction_id: str) -> None:
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": f"WEBHOOK#{transaction_id}"},
            UpdateExpression="SET aplicado=:t, aplicado_en=:a",
            ExpressionAttributeValues={":t": True, ":a": ahora_iso()},
        )

    # Pagos -------------------------------------------------------------------
    def registrar_pago(self, transaction_id: str, lote_id: str, monto: int, webhook_id: str,
                       *, estado_destino: str = d.PAGADO, alerta: str = "") -> None:
        """Atómico: registra el cobro (COBRO#tx) y actualiza el lote + trabajo_pendiente."""
        ahora = ahora_iso()
        upd_expr = "SET estado=:p, pagado=:a, actualizado=:a, transaction_id=:tx, trabajo_pendiente=:tp"
        upd_vals: dict = {
            ":p": estado_destino,
            ":a": ahora,
            ":tx": transaction_id,
            ":tp": estado_destino == d.PAGADO,
            ":pend": d.PENDIENTE_PAGO,
            ":inc": d.COBRO_INCIERTO,
        }
        if alerta:
            upd_expr += ", alerta=:al"
            upd_vals[":al"] = alerta[:300]
        try:
            self.cliente.transact_write_items(TransactItems=[
                {"Put": {"TableName": self.nombre, "Item": {
                    "PK": f"COBRO#{transaction_id}", "SK": "META", "lote_id": lote_id,
                    "monto": monto, "webhook_id": webhook_id, "recibido": ahora},
                    "ConditionExpression": "attribute_not_exists(PK)"}},
                {"Update": {"TableName": self.nombre, "Key": {"PK": f"LOTE#{lote_id}", "SK": "META"},
                            "UpdateExpression": upd_expr,
                            "ConditionExpression": "estado IN (:pend, :inc)",
                            "ExpressionAttributeValues": upd_vals}},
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
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
            UpdateExpression="SET alerta=:a, actualizado=:t",
            ExpressionAttributeValues={
                ":a": f"pago {transaction_id} por {monto} centavos no coincide",
                ":t": ahora_iso(),
            },
        )

    # Emisión concurrente segura (lease de lote + reclamo atómico por tarjeta) -
    def adquirir_lease_emision(self, lote_id: str, worker_id: str, ahora_ts: int, lease_seg: int) -> bool:
        expira = int(ahora_ts) + int(lease_seg)
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression="SET estado=:em, emision_lock_id=:w, emision_lock_expira=:exp, actualizado=:a",
                ConditionExpression=(
                    "estado IN (:pag, :fp) OR "
                    "(estado = :em AND (attribute_not_exists(emision_lock_expira) OR emision_lock_expira < :ahora))"
                ),
                ExpressionAttributeValues={
                    ":em": d.EMITIENDO, ":pag": d.PAGADO, ":fp": d.FALLO_PARCIAL,
                    ":w": worker_id, ":exp": expira, ":ahora": int(ahora_ts), ":a": ahora_iso(),
                },
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def finalizar_lote(self, lote_id: str, worker_id: str, nuevo_estado: str, *, trabajo_pendiente: bool,
                       emitido_ms: int | None = None, alerta: str | None = None) -> bool:
        expr = "SET estado=:n, trabajo_pendiente=:tp, emision_lock_expira=:cero, actualizado=:a"
        vals: dict = {
            ":n": nuevo_estado, ":tp": trabajo_pendiente, ":cero": 0, ":a": ahora_iso(), ":w": worker_id,
        }
        if nuevo_estado == d.EMITIDO:
            expr += ", emitido_en=:a"
        if emitido_ms is not None:
            expr += ", emision_ms=:ms"
            vals[":ms"] = int(emitido_ms)
        if alerta is not None:
            expr += ", alerta=:al"
            vals[":al"] = alerta[:300]
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression=expr,
                ConditionExpression="emision_lock_id = :w",
                ExpressionAttributeValues=vals,
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def reclamar_tarjeta(self, lote_id: str, indice: int, worker_id: str, ahora_ts: int, lease_seg: int,
                         max_intentos: int) -> bool:
        expira = int(ahora_ts) + int(lease_seg)
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": f"TARJETA#{indice:04d}"},
                UpdateExpression=(
                    "SET estado=:em, lock_id=:w, lock_expira=:exp, "
                    "intentos=if_not_exists(intentos, :cero) + :uno, actualizado=:a"
                ),
                ConditionExpression=(
                    "(estado IN (:pend, :fallo) OR "
                    "(estado = :em AND (attribute_not_exists(lock_expira) OR lock_expira < :ahora))) "
                    "AND (attribute_not_exists(intentos) OR intentos < :max)"
                ),
                ExpressionAttributeValues={
                    ":em": d.T_EMITIENDO, ":pend": d.T_PENDIENTE, ":fallo": d.T_FALLO,
                    ":w": worker_id, ":exp": expira, ":cero": 0, ":uno": 1,
                    ":ahora": int(ahora_ts), ":max": int(max_intentos), ":a": ahora_iso(),
                },
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def actualizar_tarjeta(self, lote_id: str, indice: int, **campos) -> None:
        campos["actualizado"] = ahora_iso()
        nombres = {f"#k{i}": k for i, k in enumerate(campos)}
        valores = {f":v{i}": v for i, v in enumerate(campos.values())}
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": f"TARJETA#{indice:04d}"},
            UpdateExpression="SET " + ", ".join(f"#k{i}=:v{i}" for i in range(len(campos))),
            ExpressionAttributeNames=nombres, ExpressionAttributeValues=valores,
        )

    def revocar_enlace_tarjeta(self, lote_id: str, indice: int) -> None:
        self.actualizar_tarjeta(lote_id, indice, enlace_revocado=True, enlace_revocado_en=ahora_iso())

    def marcar_tarjeta_revelada(self, lote_id: str, indice: int) -> None:
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": f"TARJETA#{indice:04d}"},
            UpdateExpression="SET revelada_en = if_not_exists(revelada_en, :a), ultimo_acceso=:a",
            ExpressionAttributeValues={":a": ahora_iso()},
        )

    def marcar_whatsapp_enviado(self, lote_id: str, indice: int) -> None:
        self.actualizar_tarjeta(lote_id, indice, whatsapp_enviado_en=ahora_iso())

    # Cobro de servicio (solo si modo vender se habilita explícitamente) -------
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
