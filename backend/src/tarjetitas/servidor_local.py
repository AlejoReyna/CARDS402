"""Servidor HTTP local en loopback para:
  - `--modo demo` (`make demo`): demo interactiva pública/local en `/demo` sin AWS, Shopify, banco ni CDN.
  - `--modo staging` (usado por `make monetta-connect`): solo rutas de staging en modo solo lectura.

En ambos modos ejecuta la lógica real del producto (`handlers/app.py`, `handlers/pey_webhook.py`,
`handlers/emisor.py`, `handlers/tarjeta.py`). En `--modo demo` sustituye únicamente los límites
externos (DynamoDB, Secrets Manager, pey, Shopify) con dobles en memoria aislados por sesión y
expone instrumentación sanitizada para la línea de tiempo técnica del jurado.
"""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import http.cookies
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import diseno as dismod
from . import dominio as d
from . import servicio as s
from .config import Config
from .emisores import ResultadoEmision
from .handlers import app as h_app
from .handlers import comun as h_comun
from .handlers import emisor as h_emisor
from .handlers import pey_webhook as h_webhook
from .handlers import tarjeta as h_tarjeta
from .pey import Cobro
from .repo import Duplicado, EstadoInvalido, TopeExcedido, ahora_iso
from .shopify import firmar_jwt
from .webhooks import firmar as firmar_webhook

PANEL_DIR = Path(__file__).resolve().parent / "panel"
DEMO_TIENDA = "cafe-nube-demo.myshopify.com"
DEMO_NOMBRE_TIENDA = "Café Nube"
DEMO_URL_TIENDA = "https://cafe-nube-demo.ejemplo.invalid"
DEMO_CLIENT_ID = "demo-local-client"
DEMO_CLIENT_SECRET = "demo-local-secret-no-produccion"


class RepoMemoria:
    """Implementa el contrato exacto de `Repo` en memoria (sin AWS ni persistencia a disco)."""

    def __init__(self):
        self._lock = threading.RLock()
        self._tiendas: dict[str, dict] = {}
        self._comercios: dict[str, dict] = {}
        self._solicitudes_op: dict[str, dict[str, dict]] = {}
        self._topes: dict[str, int] = {}
        self._idem: dict[str, dict] = {}
        self._lotes: dict[str, dict] = {}
        self._tarjetas: dict[str, dict[int, dict]] = {}
        self._webhooks_pend: dict[str, dict[str, dict]] = {}
        self._cobros: dict[str, dict] = {}
        self._servicios: dict[str, dict] = {}
        # Binarios de activos: NO se exportan en SesionDemo.exportar_estado
        # (en la demo pública las imágenes viven solo en el navegador).
        self._activos: dict[str, dict] = {}
        self._mcp_borradores: dict[str, dict] = {}
        self._mcp_borradores_meta: dict[str, str] = {}
        self._mcp_borradores_info: dict[str, dict] = {}
        self._mcp_galeria: dict[str, list[dict]] = {}
        self._num_ref = 100

    def tienda(self, tienda: str, *, consistente: bool = False) -> dict | None:
        with self._lock:
            t = self._tiendas.get(tienda)
            return copy.deepcopy(t) if t else None

    def comercio(self, tienda: str, *, consistente: bool = False) -> dict | None:
        nombre = str(tienda or "").strip().lower()
        if not nombre:
            return None
        with self._lock:
            c = self._comercios.get(nombre)
            return copy.deepcopy(c) if c else None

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
        with self._lock:
            prev = self._comercios.get(nombre_tienda, {})
            item = {
                "tienda": nombre_tienda,
                "client_id": str(registro.get("client_id") or "").strip(),
                "nombre": str(registro.get("nombre") or nombre_tienda).strip(),
                "estado": str(registro.get("estado") or "activo").strip().lower(),
                "operadores": operadores,
                "topes": topes,
                "cobro_habilitado": bool(registro.get("cobro_habilitado", False)),
                "emision_habilitada": bool(registro.get("emision_habilitada", False)),
                "creado": str(registro.get("creado") or prev.get("creado") or ahora),
                "actualizado": ahora,
            }
            if registro.get("mcp_token_hash"):
                item["mcp_token_hash"] = str(registro["mcp_token_hash"])
            self._comercios[nombre_tienda] = copy.deepcopy(item)
            return copy.deepcopy(item)

    def listar_comercios(self, limite: int = 200) -> list[dict]:
        with self._lock:
            lista = [copy.deepcopy(v) for v in self._comercios.values()]
            lista.sort(key=lambda x: str(x.get("tienda") or ""))
            return lista[:limite]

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
        with self._lock:
            por_tienda = self._solicitudes_op.setdefault(nombre_tienda, {})
            prev = por_tienda.get(op_sub) or {}
            reg = {
                "tienda": nombre_tienda,
                "sub": op_sub,
                "client_id": str(client_id or "").strip(),
                "codigo_solicitud": prev.get("codigo_solicitud") or f"OP-{secrets.token_hex(3).upper()}",
                "creado": prev.get("creado") or ahora,
                "ultimo_intento": ahora,
                "intentos": int(prev.get("intentos") or 0) + 1,
                "ttl": ttl_val,
            }
            por_tienda[op_sub] = reg
            return copy.deepcopy(reg)

    def solicitudes_operador(self, tienda: str, *, ahora_ts: int | None = None) -> list[dict]:
        nombre_tienda = str(tienda or "").strip().lower()
        ahora_num = int(time.time()) if ahora_ts is None else int(ahora_ts)
        with self._lock:
            por_tienda = self._solicitudes_op.get(nombre_tienda, {})
            salida = []
            for it in por_tienda.values():
                ttl_val = int(it.get("ttl") or 0)
                if ttl_val and ttl_val < ahora_num:
                    continue
                salida.append(copy.deepcopy(it))
            salida.sort(key=lambda x: str(x.get("ultimo_intento") or ""), reverse=True)
            return salida

    def eliminar_solicitud_operador(self, tienda: str, sub: str) -> None:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        with self._lock:
            por_tienda = self._solicitudes_op.get(nombre_tienda)
            if por_tienda:
                por_tienda.pop(op_sub, None)

    def agregar_operador_comercio(self, tienda: str, sub: str) -> dict:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        with self._lock:
            actual = self._comercios.get(nombre_tienda)
            if not actual:
                raise EstadoInvalido(f"El comercio {nombre_tienda} no está dado de alta.")
            actual["operadores"] = list(dict.fromkeys([*(actual.get("operadores") or []), op_sub]))
            actual["actualizado"] = ahora_iso()
            self.eliminar_solicitud_operador(nombre_tienda, op_sub)
            return copy.deepcopy(actual)

    def quitar_operador_comercio(self, tienda: str, sub: str) -> dict:
        nombre_tienda = str(tienda or "").strip().lower()
        op_sub = str(sub or "").strip()
        with self._lock:
            actual = self._comercios.get(nombre_tienda)
            if not actual:
                raise EstadoInvalido(f"El comercio {nombre_tienda} no está dado de alta.")
            actual["operadores"] = [str(o) for o in (actual.get("operadores") or []) if str(o) != op_sub]
            actual["actualizado"] = ahora_iso()
            return copy.deepcopy(actual)

    def guardar_instalacion(self, tienda: str, client_id: str, info: dict) -> None:
        with self._lock:
            prev = self._tiendas.get(tienda, {})
            prev.update({
                "tienda": tienda,
                "client_id": client_id,
                "nombre": info.get("nombre", tienda),
                "url_publica": info.get("url_publica", f"https://{tienda}"),
                "moneda": str(info.get("moneda") or "").upper(),
                "scopes": list(info.get("scopes") or []),
                "instalada": ahora_iso(),
                "instalacion_activa": True,
                "adeudo": prev.get("adeudo", 0),
                "color": prev.get("color", "#C84B31"),
                "pey_conectada": prev.get("pey_conectada", False),
            })
            self._tiendas[tienda] = prev

    def marcar_desinstalada(self, tienda: str) -> None:
        with self._lock:
            if tienda in self._tiendas:
                self._tiendas[tienda]["instalacion_activa"] = False

    def guardar_marca(self, tienda: str, logo_url: str, color: str, nombre: str | None = None,
                      diseno: dict | None = None, marca_version: int | None = None) -> None:
        with self._lock:
            t = self._tiendas.setdefault(tienda, {"tienda": tienda})
            t["logo_url"] = logo_url
            t["color"] = color
            if nombre:
                t["nombre"] = nombre
            if diseno is not None:
                t["diseno"] = copy.deepcopy(diseno)
                t["marca_version"] = int(marca_version or 1)

    def guardar_activo(self, activo_id: str, tienda: str, tipo: str, contenido: bytes,
                       content_type: str, ancho: int, alto: int, marca_version: int = 1) -> None:
        if len(contenido) > 250 * 1024:
            raise ValueError("El activo supera 250 KiB")
        with self._lock:
            self._activos[activo_id] = {
                "activo_id": activo_id, "tienda": tienda, "tipo": tipo,
                "content_type": content_type, "binario": bytes(contenido),
                "ancho": int(ancho), "alto": int(alto), "bytes": len(contenido),
                "marca_version": int(marca_version), "creado": ahora_iso(),
            }

    def activo(self, activo_id: str) -> dict | None:
        with self._lock:
            a = self._activos.get(activo_id)
            return copy.deepcopy(a) if a else None

    def mcp_borrador(self, tienda: str) -> dict | None:
        with self._lock:
            b = self._mcp_borradores.get(tienda)
            return copy.deepcopy(b) if b else None

    def guardar_mcp_borrador(self, tienda: str, diseno: dict, meta: dict | None = None) -> str:
        with self._lock:
            ahora = ahora_iso()
            meta = meta or {}
            borrador_id = str(meta.get("id") or "").strip() or f"mcp-{secrets.token_hex(6)}"
            titulo = str(meta.get("titulo") or "").strip()[:80] or str(diseno.get("nombre_visible") or "Diseño MCP")[:80]
            origen = str(meta.get("origen") or meta.get("cliente") or "Asistente MCP").strip()[:60] or "Asistente MCP"
            galeria = [
                g for g in self._mcp_galeria.get(tienda, [])
                if isinstance(g, dict) and g.get("id") != borrador_id
            ]
            entrada = {
                "id": borrador_id,
                "titulo": titulo,
                "origen": origen,
                "actualizado": ahora,
                "diseno": copy.deepcopy(diseno),
            }
            galeria.insert(0, entrada)
            self._mcp_galeria[tienda] = galeria[:12]
            self._mcp_borradores[tienda] = copy.deepcopy(diseno)
            self._mcp_borradores_meta[tienda] = ahora
            self._mcp_borradores_info[tienda] = {
                "id": borrador_id, "titulo": titulo, "origen": origen, "actualizado": ahora,
            }
            return borrador_id

    def meta_mcp_borrador(self, tienda: str) -> dict | None:
        with self._lock:
            b = self._mcp_borradores.get(tienda)
            if not b:
                return None
            info = dict(self._mcp_borradores_info.get(tienda) or {})
            return {
                "diseno": copy.deepcopy(b),
                "actualizado": info.get("actualizado") or self._mcp_borradores_meta.get(tienda),
                "borrador_id": info.get("id"),
                "titulo": info.get("titulo"),
                "origen": info.get("origen"),
            }

    def mcp_galeria(self, tienda: str) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._mcp_galeria.get(tienda, []))

    def eliminar_mcp_borrador(self, tienda: str, borrador_id: str | None = None) -> None:
        with self._lock:
            if not borrador_id:
                self._mcp_borradores.pop(tienda, None)
                self._mcp_borradores_meta.pop(tienda, None)
                self._mcp_borradores_info.pop(tienda, None)
                self._mcp_galeria.pop(tienda, None)
                return
            restantes = [
                g for g in self._mcp_galeria.get(tienda, [])
                if isinstance(g, dict) and g.get("id") != borrador_id
            ]
            if not restantes:
                self._mcp_borradores.pop(tienda, None)
                self._mcp_borradores_meta.pop(tienda, None)
                self._mcp_borradores_info.pop(tienda, None)
                self._mcp_galeria.pop(tienda, None)
                return
            self._mcp_galeria[tienda] = restantes
            ultimo = restantes[0]
            self._mcp_borradores[tienda] = copy.deepcopy(ultimo["diseno"])
            self._mcp_borradores_meta[tienda] = ultimo.get("actualizado")
            self._mcp_borradores_info[tienda] = {
                "id": ultimo.get("id"), "titulo": ultimo.get("titulo") or "",
                "origen": ultimo.get("origen") or "Asistente MCP",
                "actualizado": ultimo.get("actualizado"),
            }

    def marcar_pey_conectada(self, tienda: str) -> None:
        with self._lock:
            self._tiendas.setdefault(tienda, {"tienda": tienda})["pey_conectada"] = True

    def sumar_adeudo(self, tienda: str, centavos: int) -> None:
        with self._lock:
            t = self._tiendas.setdefault(tienda, {"tienda": tienda})
            t["adeudo"] = int(t.get("adeudo", 0)) + int(centavos)

    def tope_acumulado(self, tienda: str) -> int:
        with self._lock:
            return int(self._topes.get(tienda, 0))

    def reservar_tope_acumulado(self, tienda: str, monto_centavos: int, tope_max_centavos: int) -> int:
        with self._lock:
            actual = int(self._topes.get(tienda, 0))
            if actual + monto_centavos > tope_max_centavos:
                raise TopeExcedido("Se alcanzó el tope acumulado autorizado para esta tienda")
            self._topes[tienda] = actual + int(monto_centavos)
            return self._topes[tienda]

    def liberar_tope_acumulado(self, tienda: str, monto_centavos: int) -> None:
        with self._lock:
            actual = int(self._topes.get(tienda, 0))
            self._topes[tienda] = max(0, actual - int(monto_centavos))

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
        with self._lock:
            l = self._lotes.get(lote_id)
            if not l or l.get("cupo_liberado"):
                return False
            if desde and l.get("estado") not in desde:
                return False
            l["cupo_liberado"] = True
            if nuevo_estado:
                l["estado"] = nuevo_estado
            if alerta is not None:
                l["alerta"] = alerta[:300]
            l["actualizado"] = ahora_iso()
            self.liberar_tope_acumulado(tienda, monto_centavos)
            return True

    def adquirir_lock_token_shopify(self, tienda: str, worker_id: str, ahora_ts: int, lease_seg: int = 30) -> bool:
        return True

    def liberar_lock_token_shopify(self, tienda: str, worker_id: str) -> None:
        return None

    def obtener_idempotencia(self, tienda: str, key: str) -> dict | None:
        with self._lock:
            pk = f"{tienda}#{key}"
            return copy.deepcopy(self._idem[pk]) if pk in self._idem else None

    def reservar_idempotencia(self, tienda: str, key: str, intent_hash: str, lote_id: str) -> dict | None:
        with self._lock:
            pk = f"{tienda}#{key}"
            if pk in self._idem:
                return copy.deepcopy(self._idem[pk])
            self._idem[pk] = {"tienda": tienda, "key": key, "intent_hash": intent_hash, "lote_id": lote_id}
            return None

    def liberar_idempotencia(self, tienda: str, key: str, lote_id: str) -> None:
        with self._lock:
            pk = f"{tienda}#{key}"
            if pk in self._idem and self._idem[pk]["lote_id"] == lote_id:
                del self._idem[pk]

    def siguiente_num_ref(self) -> str:
        with self._lock:
            self._num_ref += 1
            return str(self._num_ref)

    def crear_lote(self, lote: dict, tarjetas: list[dict]) -> None:
        with self._lock:
            lid = lote["lote_id"]
            self._lotes[lid] = copy.deepcopy(lote)
            self._tarjetas[lid] = {t["indice"]: copy.deepcopy(t) for t in tarjetas}

    def lote(self, lote_id: str, *, consistente: bool = False) -> tuple[dict | None, list[dict]]:
        with self._lock:
            meta = self._lotes.get(lote_id)
            if not meta:
                return None, []
            tarjetas = [copy.deepcopy(t) for _, t in sorted(self._tarjetas.get(lote_id, {}).items())]
            return copy.deepcopy(meta), tarjetas

    def lotes_de_tienda(self, tienda: str, limite: int = 50) -> list[dict]:
        with self._lock:
            propios = [copy.deepcopy(l) for l in self._lotes.values() if l.get("tienda") == tienda]
            propios.sort(key=lambda l: l.get("creado", ""), reverse=True)
            return propios[:limite]

    def guardar_cobro_del_lote(self, lote_id: str, metodo: str, proveedor_id: str, qr: str | None = None) -> None:
        with self._lock:
            if lote_id in self._lotes:
                self._lotes[lote_id].update(metodo=metodo, proveedor_id=proveedor_id, actualizado=ahora_iso())
                if qr:
                    self._lotes[lote_id]["qr"] = qr

    def vincular_proveedor_cobro_atomico(self, lote_id: str, metodo: str, proveedor_id: str) -> bool:
        with self._lock:
            l = self._lotes.get(lote_id)
            if not l or l.get("estado") not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
                return False
            actual = l.get("proveedor_id") or ""
            if actual and actual != proveedor_id:
                return False
            l.update(metodo=metodo, proveedor_id=proveedor_id, actualizado=ahora_iso())
            return True

    def marcar_cobro_incierto(self, lote_id: str, motivo: str) -> None:
        with self._lock:
            l = self._lotes.get(lote_id)
            if l and l["estado"] == d.PENDIENTE_PAGO:
                l["estado"] = d.COBRO_INCIERTO
                l["alerta"] = motivo[:300]

    def marcar_alerta_lote(self, lote_id: str, alerta: str, nuevo_estado: str | None = None) -> None:
        with self._lock:
            l = self._lotes.get(lote_id)
            if l:
                l["alerta"] = alerta[:300]
                if nuevo_estado:
                    l["estado"] = nuevo_estado

    def marcar_alerta_lote_condicional(
        self,
        lote_id: str,
        alerta: str,
        nuevo_estado: str,
        *,
        desde: tuple[str, ...],
        proveedor_esperado: str | None = None,
    ) -> bool:
        with self._lock:
            l = self._lotes.get(lote_id)
            if not l or l.get("estado") not in desde:
                return False
            if proveedor_esperado is not None:
                actual = l.get("proveedor_id") or ""
                if actual != proveedor_esperado:
                    return False
            l["estado"] = nuevo_estado
            l["alerta"] = alerta[:300]
            l["actualizado"] = ahora_iso()
            return True

    def cambiar_estado(self, lote_id: str, nuevo: str, desde: tuple[str, ...]) -> bool:
        with self._lock:
            l = self._lotes.get(lote_id)
            if not l or l["estado"] not in desde:
                return False
            l["estado"] = nuevo
            l["actualizado"] = ahora_iso()
            return True

    def guardar_webhook_pendiente(self, lote_id: str, evento: dict) -> None:
        with self._lock:
            pend = self._webhooks_pend.setdefault(lote_id, {})
            tx = evento["transaction_id"]
            if tx not in pend:
                pend[tx] = {"aplicado": False, **copy.deepcopy(evento)}

    def webhooks_pendientes(self, lote_id: str) -> list[dict]:
        with self._lock:
            return [copy.deepcopy(v) for v in self._webhooks_pend.get(lote_id, {}).values() if not v.get("aplicado")]

    def marcar_webhook_pendiente_aplicado(self, lote_id: str, transaction_id: str) -> None:
        with self._lock:
            if transaction_id in self._webhooks_pend.get(lote_id, {}):
                self._webhooks_pend[lote_id][transaction_id]["aplicado"] = True

    def registrar_pago(self, transaction_id: str, lote_id: str, monto: int, webhook_id: str,
                       *, estado_destino: str = d.PAGADO, alerta: str = "") -> None:
        with self._lock:
            if transaction_id in self._cobros:
                raise Duplicado(transaction_id)
            l = self._lotes.get(lote_id)
            if not l or l["estado"] not in (d.PENDIENTE_PAGO, d.COBRO_INCIERTO):
                raise EstadoInvalido(lote_id)
            ahora = ahora_iso()
            self._cobros[transaction_id] = {"lote_id": lote_id, "monto": monto, "webhook_id": webhook_id, "recibido": ahora}
            l["estado"] = estado_destino
            l["pagado"] = ahora
            l["actualizado"] = ahora
            l["transaction_id"] = transaction_id
            l["trabajo_pendiente"] = estado_destino == d.PAGADO
            if alerta:
                l["alerta"] = alerta[:300]

    def cobro_procesado(self, transaction_id: str) -> bool:
        with self._lock:
            return transaction_id in self._cobros

    def total_cobros_lote(self, lote_id: str) -> int:
        with self._lock:
            return sum(1 for c in self._cobros.values() if c.get("lote_id") == lote_id)

    def marcar_monto_incorrecto(self, lote_id: str, transaction_id: str, monto: int) -> None:
        self.marcar_alerta_lote(
            lote_id,
            f"Pago recibido por {d.formato_mxn(monto)} MXN no coincide con el importe autorizado.",
        )

    def adquirir_lease_emision(self, lote_id: str, worker_id: str, ahora_ts: int, lease_seg: int) -> bool:
        with self._lock:
            l = self._lotes.get(lote_id)
            if not l:
                return False
            est = l["estado"]
            if est in (d.PAGADO, d.FALLO_PARCIAL) or (est == d.EMITIENDO and int(l.get("emision_lock_expira") or 0) < ahora_ts):
                l["estado"] = d.EMITIENDO
                l["emision_lock_id"] = worker_id
                l["emision_lock_expira"] = int(ahora_ts) + int(lease_seg)
                return True
            return False

    def finalizar_lote(self, lote_id: str, worker_id: str, nuevo_estado: str, *, trabajo_pendiente: bool,
                       emitido_ms: int | None = None, alerta: str | None = None) -> bool:
        with self._lock:
            l = self._lotes.get(lote_id)
            if not l or l.get("emision_lock_id") != worker_id:
                return False
            l["estado"] = nuevo_estado
            l["trabajo_pendiente"] = trabajo_pendiente
            l["emision_lock_expira"] = 0
            l["actualizado"] = ahora_iso()
            if nuevo_estado == d.EMITIDO:
                l["emitido_en"] = l["actualizado"]
            if emitido_ms is not None:
                l["emision_ms"] = int(emitido_ms)
            if alerta is not None:
                l["alerta"] = alerta[:300]
            return True

    def reclamar_tarjeta(self, lote_id: str, indice: int, worker_id: str, ahora_ts: int, lease_seg: int,
                         max_intentos: int) -> bool:
        with self._lock:
            t = self._tarjetas.get(lote_id, {}).get(indice)
            if not t:
                return False
            intentos = int(t.get("intentos", 0))
            est = t["estado"]
            ok_est = est in (d.T_PENDIENTE, d.T_FALLO) or (est == d.T_EMITIENDO and int(t.get("lock_expira") or 0) < ahora_ts)
            if ok_est and intentos < max_intentos:
                t["estado"] = d.T_EMITIENDO
                t["lock_id"] = worker_id
                t["lock_expira"] = int(ahora_ts) + int(lease_seg)
                t["intentos"] = intentos + 1
                return True
            return False

    def actualizar_tarjeta(self, lote_id: str, indice: int, *, worker_id: str | None = None, **campos) -> bool:
        with self._lock:
            t = self._tarjetas.get(lote_id, {}).get(indice)
            if not t:
                return False
            if worker_id is not None and (t.get("lock_id") != worker_id or t.get("estado") != d.T_EMITIENDO):
                return False
            t.update(campos)
            t["actualizado"] = ahora_iso()
            return True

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
        with self._lock:
            t = self._tarjetas.get(lote_id, {}).get(indice)
            if t:
                t.setdefault("revelada_en", ahora_iso())
                t["ultimo_acceso"] = ahora_iso()

    def marcar_whatsapp_enviado(self, lote_id: str, indice: int) -> None:
        self.actualizar_tarjeta(lote_id, indice, whatsapp_enviado_en=ahora_iso())


class SecretosMemoria:
    def __init__(self, apps: dict[str, str], whsec: str, llave_codigos: str):
        self._apps = dict(apps)
        self._whsec = whsec
        self._llave = hashlib.sha256(llave_codigos.encode()).digest()
        self._shopify_tokens: dict[str, dict | None] = {}

    def apps_shopify(self) -> dict[str, str]:
        return dict(self._apps)

    def pey_tarjetitas(self) -> dict:
        return {"api_key": "demo-pey-simulado", "webhook_secret": self._whsec, "bank_account_id": None}

    def llave_codigos(self) -> bytes:
        return self._llave

    def variante_plan_b(self, tienda: str) -> str | None:
        return None

    def tienda(self, tienda: str) -> dict | None:
        return None

    def token_shopify(self, tienda: str, *, forzar_lectura: bool = False) -> dict | None:
        return self._shopify_tokens.get(tienda)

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
        self._shopify_tokens[tienda] = datos

    def invalidar_token_shopify(self, tienda: str, *, solo_si_token: str | None = None) -> None:
        if solo_si_token:
            actual = self._shopify_tokens.get(tienda) or {}
            if actual.get("access_token") and actual.get("access_token") != solo_si_token:
                return
        self._shopify_tokens[tienda] = None


class PeyDemoSimulado:
    def __init__(self):
        self.contador = 0

    def __call__(self, _cred):
        return self

    def cobrar(self, **kw) -> Cobro:
        self.contador += 1
        if kw.get("telefono"):
            return Cobro("push", f"tx-demo-{self.contador:04d}-{secrets.token_hex(3)}")
        return Cobro("qr", f"qr-demo-{self.contador:04d}", "00020101021226DEMO-CODI-QR")

    def consultar_transaccion(self, transaction_id: str) -> dict | None:
        return {"id": transaction_id, "status": "PENDING"}


class ShopifyDemoSimulado:
    def __init__(self):
        self.tarjetas: dict[str, dict] = {}
        self.fallar_siguiente_indice_1 = False

    def __call__(self, _tienda):
        return self

    def emitir(self, t) -> ResultadoEmision:
        if self.fallar_siguiente_indice_1 and t.indice == 1:
            self.fallar_siguiente_indice_1 = False
            raise RuntimeError("Error transitorio simulado en la tarjeta #2 (Shopify 503)")
        if t.codigo in self.tarjetas:
            return ResultadoEmision(self.tarjetas[t.codigo]["id"], t.codigo[-4:], recuperada=True)
        gid = f"gid://shopify/GiftCard/demo-{len(self.tarjetas) + 1}"
        self.tarjetas[t.codigo] = {"id": gid, "lote_id": t.lote_id, "indice": t.indice, "monto": t.monto_centavos, "nota": t.nota}
        return ResultadoEmision(gid, t.codigo[-4:])

    def tarjetas_por_lote(self, lote_id: str) -> int:
        return sum(1 for item in self.tarjetas.values() if item.get("lote_id") == lote_id)


class SesionDemo:
    """Contenedor completamente aislado por navegador para `/demo`."""

    def __init__(self, sid: str, *, whsec: str | None = None, llave_codigos_hex: str | None = None):
        self.sid = sid
        self.whsec = whsec or ("whsec_" + base64.b64encode(secrets.token_bytes(24)).decode())
        self.llave_codigos_hex = llave_codigos_hex or secrets.token_hex(32)
        self.repo = RepoMemoria()
        self.secretos = SecretosMemoria(
            apps={DEMO_CLIENT_ID: DEMO_CLIENT_SECRET},
            whsec=self.whsec,
            llave_codigos=self.llave_codigos_hex,
        )
        self.pey = PeyDemoSimulado()
        self.shopify = ShopifyDemoSimulado()
        self.eventos_por_lote: dict[str, list[dict]] = {}
        self.duplicados_por_lote: dict[str, int] = {}
        self._ev_seq = 0

        self.cfg = Config(
            entorno="simulacion",
            tabla="memoria-demo",
            secreto_app="memoria-demo",
            prefijo_secretos_tienda="memoria-demo/",
            tarifa_centavos=0,
            max_tarjetas=50,
            min_centavos=100,
            tope_tarjeta_centavos=50_000,
            tope_lote_centavos=100_000,
            tope_acumulado_centavos=500_000,
            emisor="giftcard_api",
            shopify_api_version="2026-10",
            pey_base_url="http://127.0.0.1.invalid",
            moneda="MXN",
            emisor_function="",
            base_url_publica="",
            operacion_real_habilitada=False,
            cobro_real_habilitado=False,
            emision_real_habilitada=False,
            staging_solo_lectura=False,
            piloto_habilitado=False,
            apagado_emergencia=False,
            tiendas_autorizadas=(DEMO_TIENDA,),
            modo_vender_habilitado=False,
            qr_habilitado=False,
            plan_b_habilitado=False,
        )
        self.repo.guardar_instalacion(
            DEMO_TIENDA,
            DEMO_CLIENT_ID,
            {
                "nombre": DEMO_NOMBRE_TIENDA,
                "url_publica": DEMO_URL_TIENDA,
                "moneda": "MXN",
                "scopes": ["write_gift_cards"],
            },
        )
        # Marca ficticia inicial de la demo pública (Café Nube, paleta Ciruela).
        self.repo.guardar_marca(
            DEMO_TIENDA, "", dismod.PALETAS["ciruela"][0], DEMO_NOMBRE_TIENDA,
            diseno=dismod.normalizar_diseno({
                "nombre_visible": DEMO_NOMBRE_TIENDA,
                "plantilla": "orbita", "tipografia": "elegante",
                "paleta": list(dismod.PALETAS["ciruela"]),
            }),
            marca_version=1,
        )
        self.secretos.guardar_token_shopify(DEMO_TIENDA, DEMO_CLIENT_ID, "shpat_demo_sin_valor")

        def invocar_emisor_sync(lote_id: str) -> None:
            lote_pre, tarjetas_pre = self.repo.lote(lote_id)
            estados_pre = {t["indice"]: t["estado"] for t in tarjetas_pre}
            es_reintento = bool(lote_pre and lote_pre.get("estado") == d.FALLO_PARCIAL)
            self.registrar_evento(
                lote_id,
                "info",
                "backend",
                "Reintento iniciado: solo tarjetas pendientes (mismo código HMAC, sin segundo cobro)."
                if es_reintento
                else "Emisión iniciada en Shopify (giftCardCreate con adaptador simulado).",
            )
            res = h_emisor.handler({"lote_id": lote_id})
            lote_post, tarjetas_post = self.repo.lote(lote_id)
            for t in tarjetas_post:
                prev_st = estados_pre.get(t["indice"])
                if prev_st == d.T_EMITIDA:
                    continue
                etiqueta = (t.get("nombre") or f"Tarjeta #{t['indice'] + 1}").strip()
                monto_txt = d.formato_mxn(t["monto"])
                if t["estado"] == d.T_EMITIDA:
                    ref = f"•••• {t.get('ultimos', '')}".strip()
                    sufijo = "Recuperada" if t.get("recuperada") else "Emitida"
                    self.registrar_evento(lote_id, "ok", "simulador", f"{etiqueta} · {monto_txt} · {sufijo} ({ref})")
                elif t["estado"] == d.T_FALLO:
                    self.registrar_evento(
                        lote_id, "err", "simulador",
                        f"{etiqueta} · {monto_txt} · Falló (error transitorio simulado en Shopify)",
                    )
            if lote_post:
                emitidas = sum(1 for t in tarjetas_post if t["estado"] == d.T_EMITIDA)
                if lote_post["estado"] == d.EMITIDO:
                    self.registrar_evento(
                        lote_id, "ok", "backend",
                        f"Lote #{lote_post['num_ref']} completado · {emitidas}/{lote_post['n']} tarjetas verificadas ({res.get('duracion_ms', 1)} ms).",
                    )
                elif lote_post["estado"] == d.FALLO_PARCIAL:
                    self.registrar_evento(
                        lote_id, "warn", "backend",
                        f"Lote #{lote_post['num_ref']} en Faltan tarjetas ({emitidas}/{lote_post['n']}). Listo para recuperar pendientes sin volver a cobrar.",
                    )

        self.ctx = s.Contexto(
            cfg=self.cfg,
            repo=self.repo,
            secretos=self.secretos,
            fabrica_pey=self.pey,
            fabrica_emisor=self.shopify,
            invocar_emisor=invocar_emisor_sync,
            intercambio=lambda tienda, cid, sec, tok: {"access_token": "shpat_demo_sin_valor", "scope": "write_gift_cards"},
            info_tienda=lambda tienda, tok, ver: {
                "nombre": DEMO_NOMBRE_TIENDA, "url_publica": DEMO_URL_TIENDA, "moneda": "MXN",
                "scopes": ["write_gift_cards"],
            },
        )
        self.ultimos_webhooks: dict[str, tuple[bytes, dict]] = {}

    def registrar_evento(self, lote_id: str, tono: str, origen: str, texto: str) -> None:
        self._ev_seq += 1
        lista = self.eventos_por_lote.setdefault(lote_id, [])
        lista.append({
            "id": self._ev_seq,
            "ts": ahora_iso()[11:19],
            "lote_id": lote_id,
            "tono": tono,
            "origen": origen,
            "texto": texto[:240],
        })
        if len(lista) > 60:
            del lista[:-60]

    def sim_meta(self, lote_id: str) -> dict:
        return {
            "cobros_lote": self.repo.total_cobros_lote(lote_id),
            "tarjetas_lote": self.shopify.tarjetas_por_lote(lote_id),
            "duplicados_bloqueados": int(self.duplicados_por_lote.get(lote_id, 0)),
            "eventos": list(self.eventos_por_lote.get(lote_id, [])),
        }

    def token_jwt(self) -> str:
        ahora = int(time.time())
        return firmar_jwt(
            {
                "iss": f"https://{DEMO_TIENDA}/admin",
                "dest": f"https://{DEMO_TIENDA}",
                "aud": DEMO_CLIENT_ID,
                "sub": "demo-user",
                "exp": ahora + 300,
                "nbf": ahora - 5,
                "iat": ahora - 5,
                "jti": "demo",
            },
            DEMO_CLIENT_SECRET,
        )

    def exportar_estado(self) -> dict:
        # Limitar historial persistido en DynamoDB (máx. 15 lotes y 30 eventos/lote) para mantenerse muy debajo de 400 KB
        lotes_ordenados = sorted(
            self.repo._lotes.values(),
            key=lambda l: l.get("creado", ""),
            reverse=True,
        )[:15]
        lids_activos = {l["lote_id"] for l in lotes_ordenados}
        return {
            "sid": self.sid,
            "whsec": self.whsec,
            "llave_codigos_hex": self.llave_codigos_hex,
            "repo": {
                "tiendas": self.repo._tiendas,
                "topes": self.repo._topes,
                "idem": {k: v for k, v in self.repo._idem.items() if v.get("lote_id") in lids_activos},
                "lotes": {lid: self.repo._lotes[lid] for lid in lids_activos},
                "tarjetas": {
                    lid: {str(idx): t for idx, t in mapa.items()}
                    for lid, mapa in self.repo._tarjetas.items()
                    if lid in lids_activos
                },
                "webhooks_pend": {lid: v for lid, v in self.repo._webhooks_pend.items() if lid in lids_activos},
                "cobros": {k: v for k, v in self.repo._cobros.items() if v.get("lote_id") in lids_activos},
                "num_ref": self.repo._num_ref,
                "mcp_borradores": copy.deepcopy(self.repo._mcp_borradores),
                "mcp_borradores_meta": copy.deepcopy(self.repo._mcp_borradores_meta),
                "mcp_borradores_info": copy.deepcopy(self.repo._mcp_borradores_info),
                "mcp_galeria": copy.deepcopy(self.repo._mcp_galeria),
            },
            "pey_contador": self.pey.contador,
            "shopify_tarjetas": {k: v for k, v in self.shopify.tarjetas.items() if v.get("lote_id") in lids_activos},
            "shopify_fallar": self.shopify.fallar_siguiente_indice_1,
            "eventos_por_lote": {
                lid: evs[-30:] for lid, evs in self.eventos_por_lote.items() if lid in lids_activos
            },
            "duplicados_por_lote": {k: v for k, v in self.duplicados_por_lote.items() if k in lids_activos},
            "ev_seq": self._ev_seq,
            "ultimos_webhooks": {
                lid: [base64.b64encode(raw).decode("ascii"), hdrs]
                for lid, (raw, hdrs) in self.ultimos_webhooks.items()
                if lid in lids_activos
            },
        }

    @classmethod
    def desde_estado(cls, data: dict) -> "SesionDemo":
        s_demo = cls(
            str(data["sid"]),
            whsec=str(data["whsec"]),
            llave_codigos_hex=str(data["llave_codigos_hex"]),
        )
        r_data = data.get("repo") or {}
        s_demo.repo._tiendas = copy.deepcopy(r_data.get("tiendas") or s_demo.repo._tiendas)
        s_demo.repo._topes = {k: int(v) for k, v in (r_data.get("topes") or {}).items()}
        s_demo.repo._idem = copy.deepcopy(r_data.get("idem") or {})
        s_demo.repo._lotes = copy.deepcopy(r_data.get("lotes") or {})
        s_demo.repo._tarjetas = {
            lid: {int(idx): copy.deepcopy(t) for idx, t in mapa.items()}
            for lid, mapa in (r_data.get("tarjetas") or {}).items()
        }
        s_demo.repo._webhooks_pend = copy.deepcopy(r_data.get("webhooks_pend") or {})
        s_demo.repo._cobros = copy.deepcopy(r_data.get("cobros") or {})
        s_demo.repo._num_ref = int(r_data.get("num_ref") or 100)
        s_demo.repo._mcp_borradores = copy.deepcopy(r_data.get("mcp_borradores") or {})
        s_demo.repo._mcp_borradores_meta = copy.deepcopy(r_data.get("mcp_borradores_meta") or {})
        s_demo.repo._mcp_borradores_info = copy.deepcopy(r_data.get("mcp_borradores_info") or {})
        s_demo.repo._mcp_galeria = copy.deepcopy(r_data.get("mcp_galeria") or {})
        s_demo.pey.contador = int(data.get("pey_contador") or 0)
        s_demo.shopify.tarjetas = copy.deepcopy(data.get("shopify_tarjetas") or {})
        s_demo.shopify.fallar_siguiente_indice_1 = bool(data.get("shopify_fallar"))
        s_demo.eventos_por_lote = copy.deepcopy(data.get("eventos_por_lote") or {})
        s_demo.duplicados_por_lote = {k: int(v) for k, v in (data.get("duplicados_por_lote") or {}).items()}
        s_demo._ev_seq = int(data.get("ev_seq") or 0)
        s_demo.ultimos_webhooks = {
            lid: (base64.b64decode(par[0]), dict(par[1]))
            for lid, par in (data.get("ultimos_webhooks") or {}).items()
        }
        return s_demo


def construir_contexto_demo_mcp(repo: RepoMemoria) -> s.Contexto:
    """Contexto de cobro simulado para MCP stdio local (mismo Repo que el almacén MCP)."""
    pey = PeyDemoSimulado()
    shopify = ShopifyDemoSimulado()
    whsec = "whsec_" + base64.b64encode(secrets.token_bytes(24)).decode()
    secretos = SecretosMemoria(
        apps={DEMO_CLIENT_ID: DEMO_CLIENT_SECRET},
        whsec=whsec,
        llave_codigos=secrets.token_hex(32),
    )
    cfg = Config(
        entorno="simulacion",
        tabla="memoria-mcp",
        secreto_app="memoria-mcp",
        prefijo_secretos_tienda="memoria-mcp/",
        tarifa_centavos=0,
        max_tarjetas=50,
        min_centavos=100,
        tope_tarjeta_centavos=50_000,
        tope_lote_centavos=100_000,
        tope_acumulado_centavos=500_000,
        emisor="giftcard_api",
        shopify_api_version="2026-10",
        pey_base_url="http://127.0.0.1.invalid",
        moneda="MXN",
        emisor_function="",
        base_url_publica="http://127.0.0.1:8765",
        operacion_real_habilitada=False,
        cobro_real_habilitado=False,
        emision_real_habilitada=False,
        staging_solo_lectura=False,
        piloto_habilitado=False,
        apagado_emergencia=False,
        tiendas_autorizadas=(DEMO_TIENDA,),
        modo_vender_habilitado=False,
        qr_habilitado=True,
        plan_b_habilitado=False,
    )
    if not repo.tienda(DEMO_TIENDA):
        repo.guardar_instalacion(
            DEMO_TIENDA,
            DEMO_CLIENT_ID,
            {"nombre": DEMO_NOMBRE_TIENDA, "url_publica": DEMO_URL_TIENDA, "moneda": "MXN", "scopes": ["write_gift_cards"]},
        )
    secretos.guardar_token_shopify(DEMO_TIENDA, DEMO_CLIENT_ID, "shpat_demo_sin_valor")

    from tarjetitas.handlers import emisor as h_emisor

    ctx_holder: list[s.Contexto | None] = [None]

    def invocar_emisor_sync(lote_id: str) -> None:
        h_comun.fijar_contexto(ctx_holder[0])
        try:
            h_emisor.handler({"lote_id": lote_id})
        finally:
            h_comun.fijar_contexto(None)

    ctx_holder[0] = s.Contexto(
        cfg=cfg,
        repo=repo,
        secretos=secretos,
        fabrica_pey=pey,
        fabrica_emisor=shopify,
        invocar_emisor=invocar_emisor_sync,
        intercambio=lambda *_a, **_k: {"access_token": "shpat_demo_sin_valor", "scope": "write_gift_cards"},
        info_tienda=lambda *_a, **_k: {
            "nombre": DEMO_NOMBRE_TIENDA,
            "url_publica": DEMO_URL_TIENDA,
            "moneda": "MXN",
            "scopes": ["write_gift_cards"],
        },
    )
    return ctx_holder[0]


_CTX_LOCK = threading.Lock()


def crear_app_wsgi_o_handler(
    modo: str,
    *,
    cargar_sesion=None,
    guardar_sesion=None,
    cookie_secure: bool = False,
):
    sesiones_demo: dict[str, SesionDemo] = {}
    sesiones_lock = threading.Lock()

    # Para modo staging (solo lectura, con secreto desde archivo 0600 efímero)
    staging_ctx: s.Contexto | None = None
    if modo == "staging":
        sec_env = os.environ.get("TARJETITAS_STAGING_SECRETS_FILE", "").strip()
        sec_path = Path(sec_env) if sec_env else None
        sec_data = json.loads(sec_path.read_text(encoding="utf-8")) if (sec_path and sec_path.is_file()) else {}
        cfg = Config.desde_entorno()
        repo = RepoMemoria()
        secretos = SecretosMemoria(
            apps=sec_data.get("apps") or {},
            whsec="",
            llave_codigos=sec_data.get("llave_codigos") or secrets.token_hex(32),
        )
        staging_ctx = s.Contexto(
            cfg=cfg,
            repo=repo,
            secretos=secretos,
            fabrica_pey=lambda _c: (_ for _ in ()).throw(RuntimeError("pey deshabilitado en staging")),
            fabrica_emisor=lambda _t: (_ for _ in ()).throw(RuntimeError("emisor deshabilitado en staging")),
            invocar_emisor=lambda _l: None,
        )

    def obtener_sesion_demo(cookie_header: str) -> tuple[SesionDemo, bool]:
        c = http.cookies.SimpleCookie()
        try:
            c.load(cookie_header or "")
        except http.cookies.CookieError:
            pass
        sid = c["tt_demo_sid"].value if "tt_demo_sid" in c else ""
        sid_valido = bool(re.fullmatch(r"[a-f0-9]{24}", sid))
        if not sid_valido:
            sid = secrets.token_hex(12)
        if cargar_sesion is not None:
            if sid_valido:
                guardada = cargar_sesion(sid)
                if guardada is not None:
                    return guardada, False
            nueva_s = SesionDemo(sid)
            if guardar_sesion is not None:
                guardar_sesion(nueva_s)
            return nueva_s, True
        with sesiones_lock:
            nueva = sid not in sesiones_demo
            if nueva:
                if len(sesiones_demo) > 200:
                    sesiones_demo.pop(next(iter(sesiones_demo)))
                sesiones_demo[sid] = SesionDemo(sid)
            return sesiones_demo[sid], nueva

    def _persistir_demo(sesion: SesionDemo) -> None:
        if guardar_sesion is not None:
            guardar_sesion(sesion)

    def despachar(
        metodo: str,
        raw_target: str,
        headers: dict[str, str],
        cuerpo: bytes,
        cliente_ip: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        parsed = urlparse(raw_target)
        ruta = parsed.path
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
        h_low = {k.lower(): v for k, v in headers.items()}
        host = h_low.get("host", "127.0.0.1:8765")
        proto = h_low.get("x-forwarded-proto", "http")

        if modo == "staging":
            assert staging_ctx is not None
            from .mcp_disenador.puente import despachar_puente_staging

            respuesta_puente = despachar_puente_staging(
                staging_ctx, metodo, ruta, cuerpo, headers, cliente_ip, qs=qs,
            )
            if respuesta_puente is not None:
                return respuesta_puente
            rutas_permitidas = (
                ruta == "/api/salud"
                or ruta.startswith("/app/")
                or ruta.startswith("/assets/")
                or ruta in ("/api/estado", "/api/vista-previa", "/webhooks/shopify/uninstalled")
                or (metodo == "GET" and ruta == "/api/lotes")
            )
            if not rutas_permitidas:
                return 404, {"Content-Type": "application/json; charset=utf-8"}, b'{"error":"Ruta no disponible en staging"}'
            ev = {
                "rawPath": ruta,
                "headers": {**h_low, "x-forwarded-proto": proto, "host": host},
                "queryStringParameters": qs,
                "pathParameters": {},
                "requestContext": {"http": {"method": metodo}, "domainName": host},
                "body": cuerpo.decode("utf-8", errors="replace"),
                "isBase64Encoded": False,
            }
            with _CTX_LOCK:
                h_comun.fijar_contexto(staging_ctx)
                try:
                    resp = h_app.handler(ev)
                finally:
                    h_comun.fijar_contexto(None)
            cuerpo_resp = resp.get("body", "")
            if resp.get("isBase64Encoded"):
                cuerpo_bytes_resp = base64.b64decode(cuerpo_resp)
            elif isinstance(cuerpo_resp, str):
                cuerpo_bytes_resp = cuerpo_resp.encode("utf-8")
            else:
                cuerpo_bytes_resp = cuerpo_resp
            return resp["statusCode"], resp.get("headers", {}), cuerpo_bytes_resp

        # ------------------------ MODO DEMO ------------------------
        if metodo in ("GET", "HEAD") and ruta == "/":
            # docs.cards402.xyz: docs.html (portada) como raíz; en cualquier
            # otro host, GET / sigue siendo la landing.
            host_pet = (h_low.get("host") or "").strip().lower().split(":")[0]
            nombre_raiz = "docs.html" if host_pet == h_app.DOMINIO_DOCS_PUBLICO else "landing.html"
            html_body = (PANEL_DIR / nombre_raiz).read_text(encoding="utf-8")
            return 200, {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            }, html_body.encode("utf-8")

        if metodo in ("GET", "HEAD") and (ruta == "/docs" or ruta.startswith("/docs/")):
            rutas_docs_validas = {
                "/docs",
                "/docs/introduccion",
                "/docs/arquitectura",
                "/docs/instalacion-comercio",
                "/docs/diseno-marca",
                "/docs/mcp/herramientas",
                "/docs/mcp/local",
                "/docs/mcp/puente-monetta",
                "/docs/mcp/aws",
                "/docs/mcp/panel-shopify",
                "/docs/mcp/clientes",
                "/docs/mcp/limites",
                "/docs/evidencias",
            }
            norm_docs = ruta.rstrip("/") or "/docs"
            status_docs = 200 if norm_docs in rutas_docs_validas else 404
            html_body = (PANEL_DIR / "docs.html").read_text(encoding="utf-8")
            return status_docs, {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            }, html_body.encode("utf-8")

        if metodo == "GET" and ruta == "/api/salud":
            return 200, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}, json.dumps({
                "ok": True, "entorno": "simulacion", "demo_habilitado": True, "operacion_real_habilitada": False,
            }).encode("utf-8")

        if metodo in ("GET", "HEAD") and ruta.startswith("/assets/"):
            archivo = unquote(ruta.split("/assets/", 1)[1]).lstrip("/")
            binario = h_app._bytes_activo_binario(archivo, h_low.get("range"))
            if binario is not None:
                return binario
            asset = h_app._leer_asset(archivo)
            if not asset:
                return 404, {"Content-Type": "text/plain"}, b"No encontrado"
            mime, contenido = asset
            return 200, {"Content-Type": mime, "Cache-Control": "no-store"}, contenido.encode("utf-8")

        sesion, es_nueva = obtener_sesion_demo(h_low.get("cookie", ""))
        extra_hdrs = {}
        if es_nueva:
            extra_hdrs["Set-Cookie"] = (
                f"tt_demo_sid={sesion.sid}; Path=/; HttpOnly; SameSite=Lax"
                + ("; Secure" if cookie_secure else "")
            )

        if metodo == "GET" and ruta in ("/demo", "/demo/"):
            html_body = (PANEL_DIR / "demo.html").read_text(encoding="utf-8")
            return 200, {
                "Content-Type": "text/html; charset=utf-8",
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                **extra_hdrs,
            }, html_body.encode("utf-8")

        # Tarjeta pública de la demo (usa el handler real de tarjeta.py)
        m_tar = re.fullmatch(r"/demo/t/([^/]+)(/revelar)?", ruta)
        if m_tar:
            tok = m_tar.group(1)
            ev = {
                "rawPath": ruta,
                "headers": {**h_low, "x-forwarded-proto": proto, "host": host},
                "pathParameters": {"token": tok},
                "requestContext": {"http": {"method": metodo}, "domainName": host},
                "body": cuerpo.decode("utf-8", errors="replace"),
                "isBase64Encoded": False,
            }
            with _CTX_LOCK:
                h_comun.fijar_contexto(sesion.ctx)
                try:
                    resp = h_tarjeta.handler(ev)
                finally:
                    h_comun.fijar_contexto(None)
            if metodo == "POST":
                _persistir_demo(sesion)
            return resp["statusCode"], {**resp.get("headers", {}), **extra_hdrs}, resp.get("body", "").encode("utf-8")

        # Activos de marca en demo (normalmente no existen: las imágenes son locales al navegador)
        if metodo == "GET" and ruta.startswith("/demo/activos/"):
            ev = {
                "rawPath": ruta,
                "headers": {**h_low, "x-forwarded-proto": proto, "host": host},
                "pathParameters": {},
                "requestContext": {"http": {"method": metodo}, "domainName": host},
                "body": "", "isBase64Encoded": False,
            }
            with _CTX_LOCK:
                h_comun.fijar_contexto(sesion.ctx)
                try:
                    resp = h_tarjeta.handler(ev)
                finally:
                    h_comun.fijar_contexto(None)
            cuerpo_act = resp.get("body", "")
            if resp.get("isBase64Encoded"):
                cuerpo_act = base64.b64decode(cuerpo_act)
            elif isinstance(cuerpo_act, str):
                cuerpo_act = cuerpo_act.encode("utf-8")
            return resp["statusCode"], {**resp.get("headers", {}), **extra_hdrs}, cuerpo_act

        # API del panel dentro de /demo/api/* (enruta al handler real app.py)
        if ruta.startswith("/demo/api/"):
            subruta = "/api/" + ruta[len("/demo/api/"):]
            cuerpo_str = cuerpo.decode("utf-8", errors="replace")
            # En la demo las imágenes NUNCA viajan al servidor ni a DynamoDB:
            # viven solo en el navegador (localStorage acotado de la demo).
            if metodo == "POST" and subruta == "/api/marca/activo":
                return 403, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, (
                    b'{"error":"En la demo las imagenes viven solo en tu navegador."}'
                )
            if metodo == "POST" and subruta in ("/api/marca", "/api/lotes", "/api/vista-previa"):
                try:
                    m_json = json.loads(cuerpo_str or "{}")

                    def _sin_data_urls(v):
                        if isinstance(v, str) and v.startswith("data:image/"):
                            return ""
                        if isinstance(v, dict):
                            return {k: _sin_data_urls(x) for k, x in v.items()}
                        if isinstance(v, list):
                            return [_sin_data_urls(x) for x in v]
                        return v

                    if isinstance(m_json, dict):
                        m_json = _sin_data_urls(m_json)
                        if subruta == "/api/marca":
                            m_json["logo_url"] = ""
                        cuerpo_str = json.dumps(m_json)
                except json.JSONDecodeError:
                    pass

            ev = {
                "rawPath": subruta,
                "headers": {
                    **h_low,
                    "authorization": "Bearer " + sesion.token_jwt(),
                    "x-forwarded-proto": proto,
                    "host": host,
                },
                "queryStringParameters": qs,
                "pathParameters": {},
                "requestContext": {"http": {"method": metodo}, "domainName": host},
                "body": cuerpo_str,
                "isBase64Encoded": False,
            }
            with _CTX_LOCK:
                h_comun.fijar_contexto(sesion.ctx)
                try:
                    resp = h_app.handler(ev)
                finally:
                    h_comun.fijar_contexto(None)
            cuerpo_resp = resp.get("body", "")
            es_json = resp.get("headers", {}).get("Content-Type", "").startswith("application/json")
            if es_json:
                cuerpo_resp = cuerpo_resp.replace(f"{proto}://{host}/t/", f"{proto}://{host}/demo/t/")
                try:
                    parsed_resp = json.loads(cuerpo_resp)
                except json.JSONDecodeError:
                    parsed_resp = None

                if isinstance(parsed_resp, dict):
                    # Registrar eventos sanitizados derivados de resultados efectivos del backend
                    if metodo == "POST" and subruta == "/api/lotes" and resp["statusCode"] in (200, 201):
                        lote_r = parsed_resp.get("lote") or {}
                        lid = lote_r.get("lote_id")
                        if lid:
                            if parsed_resp.get("idempotente"):
                                sesion.registrar_evento(
                                    lid, "info", "backend",
                                    f"Doble clic prevenido: Idempotency-Key devolvió el lote #{lote_r.get('num_ref')} sin segundo cobro.",
                                )
                            else:
                                sesion.registrar_evento(
                                    lid, "ok", "backend",
                                    f"Lote #{lote_r.get('num_ref')} registrado ({lote_r.get('n')} tarjetas · saldo {d.formato_mxn(lote_r.get('total', 0))}) con tope atómico reservado.",
                                )
                                sesion.registrar_evento(
                                    lid, "info", "simulador",
                                    f"Solicitud push CoDi generada vía pey (/codi/pn simulado) por {d.formato_mxn(lote_r.get('monto_cobro', 0))}.",
                                )
                            parsed_resp["sim_meta"] = sesion.sim_meta(lid)
                            cuerpo_resp = json.dumps(parsed_resp, ensure_ascii=False)

                    m_det = re.fullmatch(r"/api/lotes/([a-z0-9]+)", subruta)
                    if metodo == "GET" and m_det and resp["statusCode"] == 200:
                        parsed_resp["sim_meta"] = sesion.sim_meta(m_det.group(1))
                        cuerpo_resp = json.dumps(parsed_resp, ensure_ascii=False)

                    m_rev = re.fullmatch(r"/api/lotes/([a-z0-9]+)/tarjetas/(\d+)/revocar", subruta)
                    if metodo == "POST" and m_rev and resp["statusCode"] == 200:
                        sesion.registrar_evento(
                            m_rev.group(1), "warn", "backend",
                            f"Enlace individual de la tarjeta #{int(m_rev.group(2)) + 1} revocado (HTTP 410 en accesos futuros).",
                        )

            if metodo == "POST":
                _persistir_demo(sesion)
            return resp["statusCode"], {**resp.get("headers", {}), **extra_hdrs}, cuerpo_resp.encode("utf-8")

        # Acciones de simulación CoDi (EXCLUSIVAS de /demo/sim/*)
        if metodo == "POST" and ruta == "/demo/sim/reiniciar":
            nueva_s = SesionDemo(sesion.sid)
            if guardar_sesion is not None:
                guardar_sesion(nueva_s)
            else:
                with sesiones_lock:
                    sesiones_demo[sesion.sid] = nueva_s
            return 200, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, b'{"ok":true}'

        if metodo == "POST" and ruta == "/demo/sim/fallo-tarjeta":
            datos = json.loads(cuerpo or b"{}")
            sesion.shopify.fallar_siguiente_indice_1 = bool(datos.get("activar"))
            _persistir_demo(sesion)
            return 200, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, json.dumps({
                "fallo_tarjeta_2_activo": sesion.shopify.fallar_siguiente_indice_1,
            }).encode("utf-8")

        m_sim = re.fullmatch(r"/demo/sim/(aprobar|rechazar|repetir-webhook|monto-incorrecto)/([a-z0-9]+)", ruta)
        if metodo == "POST" and m_sim:
            accion, lid = m_sim.group(1), m_sim.group(2)
            lote, _ = sesion.repo.lote(lid)
            if not lote:
                return 404, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, b'{"error":"Lote no encontrado"}'

            if accion == "rechazar":
                if sesion.repo.cambiar_estado(lid, d.RECHAZADO, (d.PENDIENTE_PAGO, d.COBRO_INCIERTO)):
                    sesion.repo.liberar_tope_acumulado(DEMO_TIENDA, lote["total"])
                    sesion.repo.marcar_alerta_lote(lid, "Solicitud CoDi rechazada en la simulación bancaria.")
                    sesion.registrar_evento(
                        lid, "err", "simulador",
                        f"Banco rechazó la solicitud CoDi del lote #{lote['num_ref']}. Cupo liberado y 0 tarjetas emitidas.",
                    )
                _persistir_demo(sesion)
                return 200, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, json.dumps({
                    "estado": d.RECHAZADO,
                    "sim_meta": sesion.sim_meta(lid),
                }).encode("utf-8")

            if accion == "monto-incorrecto":
                monto_malo = lote["monto_cobro"] + 100  # +$1.00 MXN para forzar rechazo exacto en centavos
                ev_pago = {
                    "type": "codi.pn.payment_received",
                    "amount": d.centavos_a_pesos_numero(monto_malo),
                    "transactionId": lote["proveedor_id"],
                    "numRef": lote["num_ref"],
                    "datePaid": int(time.time()),
                    "metadata": {"externalMetadata": {"lote_id": lid, "tienda": DEMO_TIENDA}},
                }
                raw = json.dumps(ev_pago).encode("utf-8")
                ts = int(time.time())
                msg_id = f"msg-demo-badamt-{secrets.token_hex(4)}"
                wh_hdrs = {
                    "webhook-id": msg_id,
                    "webhook-timestamp": str(ts),
                    "webhook-signature": firmar_webhook(sesion.whsec, msg_id, ts, raw),
                }
                ev_lambda = {
                    "rawPath": "/webhooks/pey/tarjetitas",
                    "pathParameters": {"cuenta": "tarjetitas"},
                    "headers": wh_hdrs,
                    "requestContext": {"http": {"method": "POST"}},
                    "body": raw.decode("utf-8"),
                    "isBase64Encoded": False,
                }
                with _CTX_LOCK:
                    h_comun.fijar_contexto(sesion.ctx)
                    try:
                        wh_resp = h_webhook.handler(ev_lambda)
                    finally:
                        h_comun.fijar_contexto(None)
                wh_body = json.loads(wh_resp["body"])
                resultado = wh_body.get("resultado")
                sesion.registrar_evento(
                    lid, "info", "backend",
                    "Webhook recibido (firma Standard Webhooks verificada sobre bytes originales).",
                )
                sesion.registrar_evento(
                    lid, "err", "backend",
                    f"Importe rechazado ({resultado}): llegaron {d.formato_mxn(monto_malo)} y se esperaban "
                    f"{d.formato_mxn(lote['monto_cobro'])}. No se emitieron tarjetas.",
                )
                lote_post, _ = sesion.repo.lote(lid)
                _persistir_demo(sesion)
                return 200, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, json.dumps({
                    "resultado": resultado,
                    "estado": (lote_post or lote)["estado"],
                    "alerta": (lote_post or lote).get("alerta", ""),
                    "monto_recibido": monto_malo,
                    "monto_esperado": lote["monto_cobro"],
                    "cobros_procesados": sesion.repo.total_cobros_lote(lid),
                    "tarjetas_shopify": len(sesion.shopify.tarjetas),
                    "sim_meta": sesion.sim_meta(lid),
                }).encode("utf-8")

            if accion == "aprobar":
                ev_pago = {
                    "type": "codi.pn.payment_received",
                    "amount": d.centavos_a_pesos_numero(lote["monto_cobro"]),
                    "transactionId": lote["proveedor_id"],
                    "numRef": lote["num_ref"],
                    "datePaid": int(time.time()),
                    "metadata": {"externalMetadata": {"lote_id": lid, "tienda": DEMO_TIENDA}},
                }
                raw = json.dumps(ev_pago).encode("utf-8")
                ts = int(time.time())
                msg_id = f"msg-demo-{lid}"
                wh_hdrs = {
                    "webhook-id": msg_id,
                    "webhook-timestamp": str(ts),
                    "webhook-signature": firmar_webhook(sesion.whsec, msg_id, ts, raw),
                }
                sesion.ultimos_webhooks[lid] = (raw, wh_hdrs)
                ev_lambda = {
                    "rawPath": "/webhooks/pey/tarjetitas",
                    "pathParameters": {"cuenta": "tarjetitas"},
                    "headers": wh_hdrs,
                    "requestContext": {"http": {"method": "POST"}},
                    "body": raw.decode("utf-8"),
                    "isBase64Encoded": False,
                }
                sesion.registrar_evento(lid, "info", "simulador", f"Pago CoDi enviado por {d.formato_mxn(lote['monto_cobro'])}; invocando webhook firmado.")
                with _CTX_LOCK:
                    h_comun.fijar_contexto(sesion.ctx)
                    try:
                        wh_resp = h_webhook.handler(ev_lambda)
                    finally:
                        h_comun.fijar_contexto(None)
                wh_body = json.loads(wh_resp["body"])
                res_wh = wh_body.get("resultado")
                if wh_resp["statusCode"] == 200 and res_wh == "emitir":
                    # Insertar la confirmación de firma/monto justo antes de los eventos de emisión
                    ev_list = sesion.eventos_por_lote.setdefault(lid, [])
                    idx_em = next((i for i, e in enumerate(ev_list) if "Emisión iniciada" in e["texto"] or "Reintento iniciado" in e["texto"]), len(ev_list))
                    confirmaciones = [
                        {"id": sesion._ev_seq + 1, "ts": ahora_iso()[11:19], "lote_id": lid, "tono": "ok", "origen": "backend",
                         "texto": "Firma Standard Webhooks verificada sobre bytes originales (HTTP 200)."},
                        {"id": sesion._ev_seq + 2, "ts": ahora_iso()[11:19], "lote_id": lid, "tono": "ok", "origen": "backend",
                         "texto": f"Cuenta, referencia #{lote['num_ref']} e importe exacto ({d.formato_mxn(lote['monto_cobro'])}) comprobados; pago registrado."},
                    ]
                    sesion._ev_seq += 2
                    ev_list[idx_em:idx_em] = confirmaciones
                else:
                    sesion.registrar_evento(lid, "warn", "backend", f"Webhook procesado con resultado «{res_wh}» (HTTP {wh_resp['statusCode']}).")
                lote_post, _ = sesion.repo.lote(lid)
                _persistir_demo(sesion)
                return 200, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, json.dumps({
                    "webhook": wh_body,
                    "estado": (lote_post or lote)["estado"],
                    "cobros_procesados": sesion.repo.total_cobros_lote(lid),
                    "tarjetas_shopify": len(sesion.shopify.tarjetas),
                    "sim_meta": sesion.sim_meta(lid),
                }).encode("utf-8")

            if accion == "repetir-webhook":
                guardado = sesion.ultimos_webhooks.get(lid)
                if not guardado:
                    return 400, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, b'{"error":"Primero aprueba el pago de este lote"}'
                raw, _ = guardado
                ts = int(time.time())
                msg_id = f"msg-demo-replay-{secrets.token_hex(4)}"
                wh_hdrs = {
                    "webhook-id": msg_id,
                    "webhook-timestamp": str(ts),
                    "webhook-signature": firmar_webhook(sesion.whsec, msg_id, ts, raw),
                }
                ev_lambda = {
                    "rawPath": "/webhooks/pey/tarjetitas",
                    "pathParameters": {"cuenta": "tarjetitas"},
                    "headers": wh_hdrs,
                    "requestContext": {"http": {"method": "POST"}},
                    "body": raw.decode("utf-8"),
                    "isBase64Encoded": False,
                }
                with _CTX_LOCK:
                    h_comun.fijar_contexto(sesion.ctx)
                    try:
                        wh_resp = h_webhook.handler(ev_lambda)
                    finally:
                        h_comun.fijar_contexto(None)
                wh_body = json.loads(wh_resp["body"])
                resultado = wh_body.get("resultado")
                if resultado == "duplicado":
                    sesion.duplicados_por_lote[lid] = sesion.duplicados_por_lote.get(lid, 0) + 1
                sesion.registrar_evento(
                    lid, "ok", "backend",
                    f"Webhook repetido recibido → resultado «{resultado}». Se conservan {sesion.repo.total_cobros_lote(lid)} cobro y "
                    f"{sesion.shopify.tarjetas_por_lote(lid)} tarjetas distintas (0 duplicados).",
                )
                _persistir_demo(sesion)
                return 200, {"Content-Type": "application/json; charset=utf-8", **extra_hdrs}, json.dumps({
                    "resultado": resultado,
                    "cobros_procesados": sesion.repo.total_cobros_lote(lid),
                    "tarjetas_shopify": len(sesion.shopify.tarjetas),
                    "sim_meta": sesion.sim_meta(lid),
                }).encode("utf-8")

        return 404, {"Content-Type": "application/json; charset=utf-8"}, b'{"error":"Ruta desconocida"}'

    return despachar


def crear_servidor(modo: str = "demo", host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    despachar = crear_app_wsgi_o_handler(modo)

    class Handler(BaseHTTPRequestHandler):
        def _procesar(self, metodo: str):
            largo = int(self.headers.get("Content-Length") or 0)
            cuerpo = self.rfile.read(largo) if largo > 0 else b""
            hdrs = {k: v for k, v in self.headers.items()}
            status, out_hdrs, body = despachar(metodo, self.path, hdrs, cuerpo, self.client_address[0])
            self.send_response(status)
            for k, v in out_hdrs.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if metodo != "HEAD":
                self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            self._procesar("GET")

        def do_POST(self):  # noqa: N802
            self._procesar("POST")

        def do_HEAD(self):  # noqa: N802
            self._procesar("HEAD")

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Servidor local en loopback de Tarjetitas.")
    parser.add_argument("--modo", choices=("demo", "staging"), default="demo")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)

    srv = crear_servidor(modo=args.modo, host=args.host, port=args.port)
    ruta_inicial = "/demo" if args.modo == "demo" else "/api/salud"
    print(f"Tarjetitas ({args.modo}) escuchando en http://{args.host}:{args.port}{ruta_inicial}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
