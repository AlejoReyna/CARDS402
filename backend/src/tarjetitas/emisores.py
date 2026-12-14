"""Emisión de una tarjeta nativa en Shopify vía `giftCardCreate`.

- giftcard_api (único camino activo por defecto): `giftCardCreate` con código derivado por HMAC.
  Si Shopify reporta código repetido (o se perdió la respuesta previa), concilia buscando la
  tarjeta existente por identidad inequívoca (nota exacta del lote+índice, últimos 4 dígitos,
  importe exacto en centavos y moneda). Si hay ambigüedad o discrepancia, NO regenera otro
  código y lanza `ErrorReconciliacionAmbigua` para revisión manual.
- orden_borrador (código independiente deshabilitado en servidor salvo PLAN_B_HABILITADO=1):
  nunca se usa para simular emisión ni marcar pedidos pagados en el recorrido principal.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .dominio import centavos_a_texto, pesos_a_centavos
from .shopify import AdminGraphQL, ErrorShopify


class ErrorReconciliacionAmbigua(ErrorShopify):
    """El código ya existía o la conciliación no es inequívoca; requiere revisión manual."""


@dataclass
class TarjetaAEmitir:
    lote_id: str
    indice: int
    monto_centavos: int
    codigo: str
    moneda: str = "MXN"
    correo: str | None = None

    @property
    def nota(self) -> str:
        return f"Tarjetitas lote {self.lote_id} #{self.indice}"


@dataclass
class ResultadoEmision:
    shopify_id: str
    ultimos: str
    recuperada: bool = False
    codigo_lo_genera_shopify: bool = False


class Emisor(Protocol):
    def emitir(self, tarjeta: TarjetaAEmitir) -> ResultadoEmision: ...


MUT_GIFT_CARD = """
mutation crear($input: GiftCardCreateInput!) {
  giftCardCreate(input: $input) {
    giftCard { id lastCharacters note initialValue { amount currencyCode } }
    userErrors { field code message }
  }
}
"""

Q_BUSCAR = """
query buscar($q: String!) {
  giftCards(first: 20, query: $q, sortKey: CREATED_AT, reverse: true) {
    nodes { id lastCharacters note initialValue { amount currencyCode } }
  }
}
"""

Q_RECIENTES = """
query recientes {
  giftCards(first: 25, sortKey: CREATED_AT, reverse: true) {
    nodes { id lastCharacters note initialValue { amount currencyCode } }
  }
}
"""


def _es_codigo_repetido(errores: list[dict]) -> bool:
    for e in errores:
        texto = f"{e.get('code', '')} {e.get('message', '')}".lower()
        if "taken" in texto or "already" in texto or "ya existe" in texto:
            return True
    return False


def _coincide_tarjeta_exacta(nodo: dict, t: TarjetaAEmitir, *, exigir_valor: bool = True) -> bool:
    if not str(nodo.get("id") or "").startswith("gid://shopify/GiftCard/"):
        return False
    if nodo.get("note") != t.nota:
        return False
    ult = str(nodo.get("lastCharacters") or "").upper()
    if ult != t.codigo[-4:].upper():
        return False
    val = nodo.get("initialValue")
    if not isinstance(val, dict) or not val:
        return not exigir_valor
    amount = val.get("amount")
    currency = str(val.get("currencyCode") or "").upper()
    if amount is None or not currency:
        return False
    try:
        if pesos_a_centavos(str(amount)) != t.monto_centavos:
            return False
    except Exception:  # noqa: BLE001
        return False
    if currency != t.moneda.upper():
        return False
    return True


def _validar_respuesta_creacion(tarjeta: dict, t: TarjetaAEmitir) -> tuple[str, str]:
    """Exige confirmación completa y exacta de giftCardCreate sin reconstruir valores desde la solicitud."""
    gid = str(tarjeta.get("id") or "").strip()
    if not gid.startswith("gid://shopify/GiftCard/"):
        raise ErrorShopify("giftCardCreate no devolvió un identificador GiftCard válido")
    ult = str(tarjeta.get("lastCharacters") or "").strip()
    if not ult:
        raise ErrorReconciliacionAmbigua("giftCardCreate omitió lastCharacters; requiere cotejo inequívoco.")
    if ult.upper() != t.codigo[-4:].upper():
        raise ErrorShopify("giftCardCreate devolvió últimos caracteres incompatibles con el código solicitado")
    nota = tarjeta.get("note")
    if nota is None:
        raise ErrorReconciliacionAmbigua("giftCardCreate omitió note; requiere cotejo inequívoco.")
    if nota != t.nota:
        raise ErrorShopify("giftCardCreate devolvió una nota incompatible con el lote")
    val = tarjeta.get("initialValue")
    if not isinstance(val, dict) or not val:
        raise ErrorReconciliacionAmbigua("giftCardCreate omitió initialValue; requiere cotejo inequívoco.")
    amount = val.get("amount")
    currency = str(val.get("currencyCode") or "").strip().upper()
    if amount is None or not currency:
        raise ErrorReconciliacionAmbigua("giftCardCreate devolvió initialValue incompleto; requiere cotejo inequívoco.")
    try:
        if pesos_a_centavos(str(amount)) != t.monto_centavos:
            raise ErrorShopify("giftCardCreate devolvió un importe incompatible con el solicitado")
    except ErrorShopify:
        raise
    except Exception:  # noqa: BLE001
        raise ErrorShopify("giftCardCreate devolvió un importe ilegible") from None
    if currency != t.moneda.upper():
        raise ErrorShopify(f"giftCardCreate devolvió moneda {currency} distinta de {t.moneda.upper()}")
    return gid, ult


class EmisorGiftCardApi:
    def __init__(self, admin: AdminGraphQL):
        self.admin = admin

    def emitir(self, t: TarjetaAEmitir) -> ResultadoEmision:
        datos = self.admin.ejecutar(MUT_GIFT_CARD, {"input": {
            "initialAmount": {"amount": centavos_a_texto(t.monto_centavos), "currencyCode": t.moneda},
            "code": t.codigo,
            "note": t.nota,
        }})
        res = datos.get("giftCardCreate") or {}
        errores = res.get("userErrors") or []
        if errores:
            if _es_codigo_repetido(errores):
                return self._recuperar(t)
            raise ErrorShopify("giftCardCreate: " + "; ".join(str(e.get("message")) for e in errores))
        tarjeta = res.get("giftCard") or {}
        try:
            gid, ultimos = _validar_respuesta_creacion(tarjeta, t)
        except ErrorReconciliacionAmbigua:
            gid_parcial = str(tarjeta.get("id") or "").strip()
            if gid_parcial.startswith("gid://shopify/GiftCard/"):
                return self._recuperar(t, gid_esperado=gid_parcial)
            raise
        return ResultadoEmision(gid, ultimos)

    def _recuperar(self, t: TarjetaAEmitir, *, gid_esperado: str | None = None) -> ResultadoEmision:
        # Shopify no indexa el código completo (no lo almacena en claro); busca por los últimos 4 caracteres.
        datos = self.admin.ejecutar(Q_BUSCAR, {"q": t.codigo[-4:].lower()})
        nodos = (datos.get("giftCards") or {}).get("nodes") or []
        if not nodos:
            # El índice de búsqueda de Shopify es eventualmente consistente justo tras giftCardCreate;
            # consultamos las tarjetas más recientes sin filtro `query` y validamos identidad exacta.
            recientes = self.admin.ejecutar(Q_RECIENTES)
            nodos = (recientes.get("giftCards") or {}).get("nodes") or []
        coincidencias = [
            n for n in nodos
            if _coincide_tarjeta_exacta(n, t) and (not gid_esperado or str(n.get("id") or "") == gid_esperado)
        ]
        if len(coincidencias) == 1:
            nodo = coincidencias[0]
            return ResultadoEmision(nodo["id"], str(nodo["lastCharacters"]), recuperada=True)
        if len(coincidencias) > 1:
            raise ErrorReconciliacionAmbigua(
                "Se encontraron múltiples tarjetas candidatas para este índice; se requiere revisión manual."
            )
        raise ErrorReconciliacionAmbigua(
            "La tarjeta en Shopify no pudo confirmarse de forma inequívoca (identidad, últimos 4, nota, importe y MXN); "
            "no se regeneró un nuevo código (revisión manual)."
        )


MUT_BORRADOR = """
mutation borrador($input: DraftOrderInput!) {
  draftOrderCreate(input: $input) { draftOrder { id } userErrors { field message } }
}
"""
MUT_COMPLETAR = """
mutation completar($id: ID!) {
  draftOrderComplete(id: $id, paymentPending: false) {
    draftOrder { id order { id name } } userErrors { field message }
  }
}
"""
Q_BORRADOR_EXISTENTE = """
query existe($q: String!) { draftOrders(first: 1, query: $q) { nodes { id status order { id } } } }
"""


class EmisorOrdenBorrador:
    """Código independiente deshabilitado por defecto (requiere PLAN_B_HABILITADO=1)."""

    def __init__(self, admin: AdminGraphQL, variante_id: str):
        if not variante_id:
            raise ErrorShopify("falta GIFT_CARD_VARIANT_ID para el plan B")
        self.admin = admin
        self.variante_id = variante_id

    def emitir(self, t: TarjetaAEmitir) -> ResultadoEmision:
        etiqueta = f"tt-{t.lote_id}-{t.indice}"
        existentes = self.admin.ejecutar(Q_BORRADOR_EXISTENTE, {"q": f"tag:{etiqueta}"})
        nodos = (existentes.get("draftOrders") or {}).get("nodes") or []
        if nodos and nodos[0].get("order"):
            return ResultadoEmision(nodos[0]["order"]["id"], "", recuperada=True, codigo_lo_genera_shopify=True)
        if nodos:
            borrador_id = nodos[0]["id"]
        else:
            entrada = {
                "lineItems": [{
                    "variantId": self.variante_id,
                    "quantity": 1,
                    "priceOverride": {"amount": centavos_a_texto(t.monto_centavos), "currencyCode": t.moneda},
                }],
                "note": t.nota,
                "tags": ["tarjetitas", etiqueta],
            }
            if t.correo:
                entrada["email"] = t.correo
            res = self.admin.ejecutar(MUT_BORRADOR, {"input": entrada}).get("draftOrderCreate") or {}
            if res.get("userErrors"):
                raise ErrorShopify("draftOrderCreate: " + "; ".join(e["message"] for e in res["userErrors"]))
            borrador_id = res["draftOrder"]["id"]
        res = self.admin.ejecutar(MUT_COMPLETAR, {"id": borrador_id}).get("draftOrderComplete") or {}
        if res.get("userErrors"):
            raise ErrorShopify("draftOrderComplete: " + "; ".join(e["message"] for e in res["userErrors"]))
        orden = ((res.get("draftOrder") or {}).get("order") or {})
        return ResultadoEmision(orden.get("id", borrador_id), "", codigo_lo_genera_shopify=True)


def crear_emisor(tipo: str, admin: AdminGraphQL, variante_id: str | None = None, *, plan_b_habilitado: bool = False) -> Emisor:
    if tipo == "giftcard_api":
        return EmisorGiftCardApi(admin)
    if tipo == "orden_borrador":
        if not plan_b_habilitado:
            raise ErrorShopify("El emisor por orden borrador está deshabilitado en esta versión.")
        return EmisorOrdenBorrador(admin, variante_id or "")
    raise ValueError(f"EMISOR desconocido: {tipo}")
