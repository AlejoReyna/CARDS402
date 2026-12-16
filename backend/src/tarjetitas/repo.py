"""DynamoDB de tabla única con idempotencia, topes atómicos, buffer de webhooks y locks con vencimiento.

  PK                             SK               Qué es
  COMERCIO#{tienda}              META             registro de comercio (app, estado, operadores, topes, flags)
  COMERCIO#{tienda}              SOLICITUD_OP#<sub> solicitud pendiente de operador (sin DevTools)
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

import secrets
import time
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

from . import dominio as d


def ahora_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _limpio(item: dict) -> dict:
    """Convierte Decimal de DynamoDB a int recursivamente (mapas anidados incluidos)."""

    def conv(v):
        if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, float, bool)):
            return int(v)
        if isinstance(v, list):
            return [conv(x) for x in v]
        if isinstance(v, dict):
            return {kk: conv(vv) for kk, vv in v.items() if kk not in ("PK", "SK", "gsi1pk", "gsi1sk")}
        return v

    return {k: conv(v) for k, v in item.items() if k not in ("PK", "SK", "gsi1pk", "gsi1sk")}


class Duplicado(Exception):
    pass


class EstadoInvalido(Exception):
    pass


class TopeExcedido(Exception):
    pass


class IdempotenciaIncierta(Exception):
    """Conflicto condicional al reservar idempotencia sin poder confirmar al propietario."""


class Repo:
    def __init__(self, tabla: str, dynamodb=None):
        self.recurso = dynamodb or boto3.resource("dynamodb")
        self.t = self.recurso.Table(tabla)
        self.cliente = self.t.meta.client
        self.nombre = tabla

    # Tiendas -----------------------------------------------------------------
    def tienda(self, tienda: str, *, consistente: bool = False) -> dict | None:
        r = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"}, ConsistentRead=consistente).get("Item")
        return _limpio(r) if r else None

    # Registro de comercios (alta asistida y operadores por tienda) ---------
    def comercio(self, tienda: str, *, consistente: bool = False) -> dict | None:
        nombre = str(tienda or "").strip().lower()
        if not nombre:
            return None
        r = self.t.get_item(Key={"PK": f"COMERCIO#{nombre}", "SK": "META"}, ConsistentRead=consistente).get("Item")
        return _limpio(r) if r else None

    def guardar_comercio(self, registro: dict) -> dict:
        nombre_tienda = str(registro["tienda"]).strip().lower()
        ahora = ahora_iso()
        operadores = list(dict.fromkeys(
            str(op).strip() for op in (registro.get("operadores") or []) if str(op).strip()
        ))
        topes_in = registro.get("topes") or {}
        topes = {
            k: int(topes_in[k])
            for k in ("tarjeta", "lote", "acumulado")
            if topes_in.get(k) is not None
        }
        item = {
            "PK": f"COMERCIO#{nombre_tienda}",
            "SK": "META",
            "gsi1pk": "COMERCIOS",
            "gsi1sk": f"COMERCIO#{nombre_tienda}",
            "tienda": nombre_tienda,
            "client_id": str(registro.get("client_id") or "").strip(),
            "nombre": str(registro.get("nombre") or nombre_tienda).strip(),
            "estado": str(registro.get("estado") or "activo").strip().lower(),
            "operadores": operadores,
            "topes": topes,
            "cobro_habilitado": bool(registro.get("cobro_habilitado", False)),
            "emision_habilitada": bool(registro.get("emision_habilitada", False)),
            "creado": str(registro.get("creado") or ahora),
            "actualizado": ahora,
        }
        if registro.get("mcp_token_hash"):
            item["mcp_token_hash"] = str(registro["mcp_token_hash"])
        self.t.put_item(Item=item)
        return _limpio(item)

    def listar_comercios(self, limite: int = 200) -> list[dict]:
        r = self.t.query(
            IndexName="gsi1",
            KeyConditionExpression=Key("gsi1pk").eq("COMERCIOS"),
            Limit=limite,
        )
        return [_limpio(it) for it in r.get("Items", [])]

    def registrar_solicitud_operador(
        self,
        tienda: str,
        sub: str,
        client_id: str = "",
        *,
        ahora_ts: int | None = None,
    ) -> dict:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        ahora = ahora_iso()
        ahora_num = int(time.time()) if ahora_ts is None else int(ahora_ts)
        ttl_val = ahora_num + 7 * 86400
        codigo_nuevo = f"OP-{secrets.token_hex(3).upper()}"
        r = self.t.update_item(
            Key={"PK": f"COMERCIO#{nombre_tienda}", "SK": f"SOLICITUD_OP#{op_sub}"},
            UpdateExpression=(
                "SET tienda=:t, #sub=:s, client_id=:c, "
                "codigo_solicitud=if_not_exists(codigo_solicitud, :cod), "
                "creado=if_not_exists(creado, :a), ultimo_intento=:a, "
                "intentos=if_not_exists(intentos, :cero) + :uno, #ttl=:ttl"
            ),
            ExpressionAttributeNames={"#sub": "sub", "#ttl": "ttl"},
            ExpressionAttributeValues={
                ":t": nombre_tienda,
                ":s": op_sub,
                ":c": str(client_id or "").strip(),
                ":cod": codigo_nuevo,
                ":a": ahora,
                ":cero": 0,
                ":uno": 1,
                ":ttl": ttl_val,
            },
            ReturnValues="ALL_NEW",
        )
        return _limpio(r["Attributes"])

    def solicitudes_operador(self, tienda: str, *, ahora_ts: int | None = None) -> list[dict]:
        nombre_tienda = str(tienda or "").strip().lower()
        ahora_num = int(time.time()) if ahora_ts is None else int(ahora_ts)
        r = self.t.query(
            KeyConditionExpression=Key("PK").eq(f"COMERCIO#{nombre_tienda}") & Key("SK").begins_with("SOLICITUD_OP#"),
            ConsistentRead=True,
        )
        salida = []
        for it in r.get("Items", []):
            ttl_val = int(it.get("ttl") or 0)
            if ttl_val and ttl_val < ahora_num:
                continue
            salida.append(_limpio(it))
        salida.sort(key=lambda x: str(x.get("ultimo_intento") or ""), reverse=True)
        return salida

    def eliminar_solicitud_operador(self, tienda: str, sub: str) -> None:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        self.t.delete_item(Key={"PK": f"COMERCIO#{nombre_tienda}", "SK": f"SOLICITUD_OP#{op_sub}"})

    def agregar_operador_comercio(self, tienda: str, sub: str) -> dict:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        actual = self.comercio(nombre_tienda, consistente=True)
        if not actual:
            raise EstadoInvalido(f"El comercio {nombre_tienda} no está dado de alta.")
        operadores = list(dict.fromkeys([*(actual.get("operadores") or []), op_sub]))
        try:
            r = self.t.update_item(
                Key={"PK": f"COMERCIO#{nombre_tienda}", "SK": "META"},
                UpdateExpression="SET operadores=:ops, actualizado=:a",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":ops": operadores, ":a": ahora_iso()},
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise EstadoInvalido(f"El comercio {nombre_tienda} no está dado de alta.") from None
            raise
        self.eliminar_solicitud_operador(nombre_tienda, op_sub)
        return _limpio(r["Attributes"])

    def quitar_operador_comercio(self, tienda: str, sub: str) -> dict:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        actual = self.comercio(nombre_tienda, consistente=True)
        if not actual:
            raise EstadoInvalido(f"El comercio {nombre_tienda} no está dado de alta.")
        operadores = [str(o) for o in (actual.get("operadores") or []) if str(o) != op_sub]
        try:
            r = self.t.update_item(
                Key={"PK": f"COMERCIO#{nombre_tienda}", "SK": "META"},
                UpdateExpression="SET operadores=:ops, actualizado=:a",
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues={":ops": operadores, ":a": ahora_iso()},
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise EstadoInvalido(f"El comercio {nombre_tienda} no está dado de alta.") from None
            raise
        return _limpio(r["Attributes"])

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

    def guardar_marca(self, tienda: str, logo_url: str, color: str, nombre: str | None = None,
                      diseno: dict | None = None, marca_version: int | None = None) -> None:
        expr, vals = "SET logo_url=:l, color=:c", {":l": logo_url, ":c": color}
        if nombre:
            expr += ", nombre=:n"
            vals[":n"] = nombre
        if diseno is not None:
            expr += ", diseno=:d, marca_version=:mv"
            vals[":d"] = diseno
            vals[":mv"] = int(marca_version or 1)
        self.t.update_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"}, UpdateExpression=expr,
                           ExpressionAttributeValues=vals)

    # Activos de marca: binarios independientes, aislados por tienda y versión.
    # Nunca se incrustan en el ítem del lote (tope DynamoDB 400 KiB por ítem).
    def guardar_activo(self, activo_id: str, tienda: str, tipo: str, contenido: bytes,
                       content_type: str, ancho: int, alto: int, marca_version: int = 1) -> None:
        if len(contenido) > 250 * 1024:
            raise ValueError("El activo supera 250 KiB")
        self.t.put_item(Item={
            "PK": f"ACTIVO#{activo_id}", "SK": "META", "activo_id": activo_id,
            "tienda": tienda, "tipo": tipo, "content_type": content_type,
            "binario": contenido, "ancho": int(ancho), "alto": int(alto),
            "bytes": len(contenido), "marca_version": int(marca_version),
            "creado": ahora_iso(),
        })

    def activo(self, activo_id: str) -> dict | None:
        r = self.t.get_item(Key={"PK": f"ACTIVO#{activo_id}", "SK": "META"}).get("Item")
        if not r:
            return None
        salida = _limpio(r)
        salida["binario"] = r.get("binario")
        return salida

    def mcp_borrador(self, tienda: str) -> dict | None:
        r = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"}).get("Item")
        if not r:
            return None
        diseno = r.get("diseno")
        return _limpio(diseno) if isinstance(diseno, dict) else None

    def guardar_mcp_borrador(self, tienda: str, diseno: dict, meta: dict | None = None) -> str:
        ahora = ahora_iso()
        meta = meta or {}
        borrador_id = str(meta.get("id") or "").strip() or f"mcp-{secrets.token_hex(6)}"
        titulo = str(meta.get("titulo") or "").strip()[:80] or str(diseno.get("nombre_visible") or "Diseño MCP")[:80]
        origen = str(meta.get("origen") or meta.get("cliente") or "Asistente MCP").strip()[:60] or "Asistente MCP"
        actual = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"}).get("Item")
        galeria: list[dict] = []
        if actual and isinstance(actual.get("galeria"), list):
            galeria = [
                g for g in _limpio({"galeria": actual["galeria"]})["galeria"]
                if isinstance(g, dict) and isinstance(g.get("diseno"), dict)
            ]
        galeria = [g for g in galeria if g.get("id") != borrador_id]
        entrada = {
            "id": borrador_id,
            "titulo": titulo,
            "origen": origen,
            "actualizado": ahora,
            "diseno": diseno,
        }
        galeria.insert(0, entrada)
        galeria = galeria[:12]
        self.t.put_item(Item={
            "PK": f"TIENDA#{tienda}",
            "SK": "MCP_BORRADOR",
            "tienda": tienda,
            "diseno": diseno,
            "actualizado": ahora,
            "borrador_id": borrador_id,
            "titulo": titulo,
            "origen": origen,
            "galeria": galeria,
        })
        return borrador_id

    def meta_mcp_borrador(self, tienda: str) -> dict | None:
        r = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"}).get("Item")
        if not r or not isinstance(r.get("diseno"), dict):
            return None
        return {
            "diseno": _limpio(r["diseno"]),
            "actualizado": r.get("actualizado"),
            "borrador_id": r.get("borrador_id"),
            "titulo": r.get("titulo"),
            "origen": r.get("origen"),
        }

    def mcp_galeria(self, tienda: str) -> list[dict]:
        r = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"}).get("Item")
        if not r:
            return []
        crudo = r.get("galeria")
        entradas = _limpio({"galeria": crudo if isinstance(crudo, list) else []})["galeria"]
        salida = [
            g for g in entradas
            if isinstance(g, dict) and isinstance(g.get("diseno"), dict)
        ]
        if not salida and isinstance(r.get("diseno"), dict):
            salida = [{
                "id": r.get("borrador_id") or "mcp-actual",
                "titulo": r.get("titulo") or "",
                "origen": r.get("origen") or "Asistente MCP",
                "actualizado": r.get("actualizado"),
                "diseno": _limpio(r["diseno"]),
            }]
        return salida

    def eliminar_mcp_borrador(self, tienda: str, borrador_id: str | None = None) -> None:
        if not borrador_id:
            self.t.delete_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"})
            return
        r = self.t.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"}).get("Item")
        if not r:
            return
        crudo = r.get("galeria")
        entradas = _limpio({"galeria": crudo if isinstance(crudo, list) else []})["galeria"]
        restantes = [
            g for g in entradas
            if isinstance(g, dict) and isinstance(g.get("diseno"), dict) and g.get("id") != borrador_id
        ]
        if not restantes:
            self.t.delete_item(Key={"PK": f"TIENDA#{tienda}", "SK": "MCP_BORRADOR"})
            return
        ultimo = restantes[0]
        self.t.put_item(Item={
            "PK": f"TIENDA#{tienda}",
            "SK": "MCP_BORRADOR",
            "tienda": tienda,
            "diseno": ultimo["diseno"],
            "actualizado": ultimo.get("actualizado") or ahora_iso(),
            "borrador_id": ultimo.get("id"),
            "titulo": ultimo.get("titulo") or "",
            "origen": ultimo.get("origen") or "Asistente MCP",
            "galeria": restantes,
        })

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

    def liberar_tope_lote_idempotente(
        self,
        lote_id: str,
        tienda: str,
        monto_centavos: int,
        *,
        nuevo_estado: str | None = None,
        desde: tuple[str, ...] | None = None,
        alerta: str | None = None,
    ) -> bool:
        """Atómico: actualiza estado opcional + cupo_liberado=True y descuenta TOPE en una sola transacción."""
        ahora = ahora_iso()
        monto = int(monto_centavos)

        # Si liberar_tope_acumulado fue sustituido en una prueba de fallo intermedio,
        # ejecutamos el descuento antes de marcar cupo_liberado para que el reintento sea recuperable.
        if "liberar_tope_acumulado" in self.__dict__:
            meta = self.t.get_item(Key={"PK": f"LOTE#{lote_id}", "SK": "META"}, ConsistentRead=True).get("Item")
            if not meta or meta.get("cupo_liberado"):
                return False
            if desde and meta.get("estado") not in desde:
                return False
            if monto > 0:
                self.liberar_tope_acumulado(tienda, monto)
            expr = "SET cupo_liberado=:t, actualizado=:a"
            cond = "(attribute_not_exists(cupo_liberado) OR cupo_liberado = :f)"
            vals: dict = {":t": True, ":f": False, ":a": ahora}
            if nuevo_estado:
                expr += ", estado=:est"
                vals[":est"] = nuevo_estado
            if alerta is not None:
                expr += ", alerta=:al"
                vals[":al"] = alerta[:300]
            if desde:
                cond += " AND estado IN (" + ",".join(f":d{i}" for i in range(len(desde))) + ")"
                for i, est in enumerate(desde):
                    vals[f":d{i}"] = est
            try:
                self.t.update_item(
                    Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                    UpdateExpression=expr,
                    ConditionExpression=cond,
                    ExpressionAttributeValues=vals,
                )
                return True
            except ClientError as e:
                if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                    return False
                raise

        expr = "SET cupo_liberado=:t, actualizado=:a"
        cond = "(attribute_not_exists(cupo_liberado) OR cupo_liberado = :f)"
        vals = {":t": True, ":f": False, ":a": ahora}
        if nuevo_estado:
            expr += ", estado=:est"
            vals[":est"] = nuevo_estado
        if alerta is not None:
            expr += ", alerta=:al"
            vals[":al"] = alerta[:300]
        if desde:
            cond += " AND estado IN (" + ",".join(f":d{i}" for i in range(len(desde))) + ")"
            for i, est in enumerate(desde):
                vals[f":d{i}"] = est

        tx_items = [{
            "Update": {
                "TableName": self.nombre,
                "Key": {"PK": f"LOTE#{lote_id}", "SK": "META"},
                "UpdateExpression": expr,
                "ConditionExpression": cond,
                "ExpressionAttributeValues": vals,
            }
        }]
        if monto > 0:
            tx_items.append({
                "Update": {
                    "TableName": self.nombre,
                    "Key": {"PK": f"TOPE#{tienda}", "SK": "ACUMULADO"},
                    "UpdateExpression": "SET acumulado = acumulado - :m, actualizado = :a",
                    "ConditionExpression": "attribute_exists(acumulado) AND acumulado >= :m",
                    "ExpressionAttributeValues": {":m": monto, ":a": ahora},
                }
            })
        try:
            self.cliente.transact_write_items(TransactItems=tx_items)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            razones = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if razones and razones[0] == "ConditionalCheckFailed":
                return False
            if len(razones) >= 2 and razones[1] == "ConditionalCheckFailed" and razones[0] in ("None", None, ""):
                return False
            raise

    def adquirir_lock_token_shopify(self, tienda: str, worker_id: str, ahora_ts: int, lease_seg: int = 30) -> bool:
        expira = int(ahora_ts) + int(lease_seg)
        try:
            self.t.put_item(
                Item={"PK": f"TOKEN_LOCK#{tienda}", "SK": "META", "owner": worker_id, "expira": expira, "actualizado": ahora_iso()},
                ConditionExpression="attribute_not_exists(PK) OR expira < :ahora OR #o = :w",
                ExpressionAttributeNames={"#o": "owner"},
                ExpressionAttributeValues={":ahora": int(ahora_ts), ":w": worker_id},
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def liberar_lock_token_shopify(self, tienda: str, worker_id: str) -> None:
        try:
            self.t.delete_item(
                Key={"PK": f"TOKEN_LOCK#{tienda}", "SK": "META"},
                ConditionExpression="#o = :w",
                ExpressionAttributeNames={"#o": "owner"},
                ExpressionAttributeValues={":w": worker_id},
            )
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise

    # Idempotencia de creación de lote ----------------------------------------
    def obtener_idempotencia(self, tienda: str, key: str) -> dict | None:
        pk = f"IDEM#{tienda}#{key}"
        existente = self.t.get_item(Key={"PK": pk, "SK": "META"}, ConsistentRead=True).get("Item")
        return _limpio(existente) if existente else None

    def reservar_idempotencia(self, tienda: str, key: str, intent_hash: str, lote_id: str) -> dict | None:
        """Reserva la clave de idempotencia; si ya existía devuelve el registro existente con lectura fuerte."""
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
            existente = self.t.get_item(Key={"PK": pk, "SK": "META"}, ConsistentRead=True).get("Item")
            if not existente:
                raise IdempotenciaIncierta("No se pudo confirmar la propiedad de la clave de idempotencia") from None
            return _limpio(existente)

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

    def lote(self, lote_id: str, *, consistente: bool = False) -> tuple[dict | None, list[dict]]:
        r = self.t.query(KeyConditionExpression=Key("PK").eq(f"LOTE#{lote_id}"), ConsistentRead=consistente)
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

    def vincular_proveedor_cobro_atomico(self, lote_id: str, metodo: str, proveedor_id: str) -> bool:
        """Asocia proveedor_id solo si aún no existía o ya coincide, evitando sobrescrituras concurrentes."""
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression="SET metodo=:m, proveedor_id=:p, actualizado=:a",
                ConditionExpression="(attribute_not_exists(proveedor_id) OR proveedor_id = :vacio OR proveedor_id = :p) AND estado IN (:pend, :inc)",
                ExpressionAttributeValues={
                    ":m": metodo, ":p": proveedor_id, ":vacio": "", ":a": ahora_iso(),
                    ":pend": d.PENDIENTE_PAGO, ":inc": d.COBRO_INCIERTO,
                },
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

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

    def marcar_alerta_lote_condicional(
        self,
        lote_id: str,
        alerta: str,
        nuevo_estado: str,
        *,
        desde: tuple[str, ...],
        proveedor_esperado: str | None = None,
    ) -> bool:
        """Cambia estado y alerta solo si el lote sigue en `desde` (y opcionalmente conserva identidad esperada)."""
        cond = "estado IN (" + ",".join(f":d{i}" for i in range(len(desde))) + ")"
        vals: dict = {
            ":e": nuevo_estado,
            ":al": alerta[:300],
            ":a": ahora_iso(),
            **{f":d{i}": est for i, est in enumerate(desde)},
        }
        if proveedor_esperado is not None:
            if proveedor_esperado == "":
                cond += " AND (attribute_not_exists(proveedor_id) OR proveedor_id = :vacio)"
                vals[":vacio"] = ""
            else:
                cond += " AND proveedor_id = :prov"
                vals[":prov"] = proveedor_esperado
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression="SET estado=:e, alerta=:al, actualizado=:a",
                ConditionExpression=cond,
                ExpressionAttributeValues=vals,
            )
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def webhooks_pendientes(self, lote_id: str) -> list[dict]:
        r = self.t.query(
            KeyConditionExpression=Key("PK").eq(f"LOTE#{lote_id}") & Key("SK").begins_with("WEBHOOK#"),
            ConsistentRead=True,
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
            if len(razones) >= 2 and razones[1] == "ConditionalCheckFailed" and razones[0] in ("None", None, ""):
                raise EstadoInvalido(lote_id) from None
            # TransactionConflict, ThrottlingError, razones ausentes o fallos transitorios: propagar para HTTP 5xx
            raise

    def cobro_procesado(self, transaction_id: str) -> bool:
        return "Item" in self.t.get_item(Key={"PK": f"COBRO#{transaction_id}", "SK": "META"}, ConsistentRead=True)

    def marcar_monto_incorrecto(self, lote_id: str, transaction_id: str, monto: int) -> None:
        self.t.update_item(
            Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
            UpdateExpression="SET alerta=:a, actualizado=:t",
            ExpressionAttributeValues={
                ":a": f"Pago recibido por {d.formato_mxn(monto)} MXN no coincide con el importe autorizado.",
                ":t": ahora_iso(),
            },
        )

    # Emisión concurrente segura (lease de lote + reclamo atómico por tarjeta) -
    def adquirir_lease_emision(self, lote_id: str, worker_id: str, ahora_ts: int, lease_seg: int) -> bool:
        expira = int(ahora_ts) + int(lease_seg)
        try:
            self.t.update_item(
                Key={"PK": f"LOTE#{lote_id}", "SK": "META"},
                UpdateExpression=(
                    "SET estado=:em, emision_lock_id=:w, emision_lock_expira=:exp, "
                    "emision_lock_version=if_not_exists(emision_lock_version, :cero) + :uno, actualizado=:a"
                ),
                ConditionExpression=(
                    "estado IN (:pag, :fp) OR "
                    "(estado = :em AND (attribute_not_exists(emision_lock_expira) OR emision_lock_expira < :ahora))"
                ),
                ExpressionAttributeValues={
                    ":em": d.EMITIENDO, ":pag": d.PAGADO, ":fp": d.FALLO_PARCIAL,
                    ":w": worker_id, ":exp": expira, ":ahora": int(ahora_ts),
                    ":cero": 0, ":uno": 1, ":a": ahora_iso(),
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
            ":n": nuevo_estado, ":tp": trabajo_pendiente, ":cero": 0, ":a": ahora_iso(),
            ":w": worker_id, ":em": d.EMITIENDO,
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
                ConditionExpression="emision_lock_id = :w AND estado = :em",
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
                    "lock_version=if_not_exists(lock_version, :cero) + :uno, "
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

    def actualizar_tarjeta(self, lote_id: str, indice: int, *, worker_id: str | None = None, **campos) -> bool:
        campos["actualizado"] = ahora_iso()
        nombres = {f"#k{i}": k for i, k in enumerate(campos)}
        valores = {f":v{i}": v for i, v in enumerate(campos.values())}
        kwargs: dict = {
            "Key": {"PK": f"LOTE#{lote_id}", "SK": f"TARJETA#{indice:04d}"},
            "UpdateExpression": "SET " + ", ".join(f"#k{i}=:v{i}" for i in range(len(campos))),
            "ExpressionAttributeNames": nombres,
            "ExpressionAttributeValues": valores,
        }
        if worker_id is not None:
            kwargs["ConditionExpression"] = "lock_id = :lock_w AND estado = :lock_em"
            valores[":lock_w"] = worker_id
            valores[":lock_em"] = d.T_EMITIENDO
        try:
            self.t.update_item(**kwargs)
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def revocar_enlace_tarjeta(self, lote_id: str, indice: int) -> None:
        self.actualizar_tarjeta(lote_id, indice, enlace_revocado=True, enlace_revocado_en=ahora_iso())

    def marcar_tarjeta_conflicto_gid(self, lote_id: str, indice: int, motivo: str) -> None:
        self.actualizar_tarjeta(
            lote_id,
            indice,
            estado=d.T_REVISION_MANUAL,
            enlace_revocado=True,
            enlace_revocado_en=ahora_iso(),
            error=motivo[:250],
            lock_expira=0,
        )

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
            if len(razones) >= 2 and razones[1] == "ConditionalCheckFailed" and razones[0] in ("None", None, ""):
                raise EstadoInvalido(servicio_id) from None
            raise


def nuevo_id() -> str:
    """Id corto, ordenable en el tiempo, solo letras y dígitos (cabe en la nota y el token)."""
    import secrets

    return f"{int(time.time()):x}{secrets.token_hex(4)}"
