"""Emisión de una tarjeta en la tienda, detrás de una interfaz para poder cambiar al plan B.

- giftcard_api: giftCardCreate con nuestro código derivado. Si Shopify dice que el código ya
  existe (un reintento de algo que sí se creó), se busca esa tarjeta y se devuelve.
- orden_borrador (plan B, sin probar): orden borrador de un producto tarjeta de regalo marcada
  como pagada; Shopify genera el código y lo manda por su correo a la dirección de la orden.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .dominio import centavos_a_texto
from .shopify import AdminGraphQL, ErrorShopify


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
    giftCard { id lastCharacters note initialValue { amount } }
    userErrors { field code message }
  }
}
"""

Q_BUSCAR = """
query buscar($q: String!) {
  giftCards(first: 5, query: $q) { nodes { id lastCharacters note initialValue { amount } } }
}
"""


def _es_codigo_repetido(errores: list[dict]) -> bool:
    for e in errores:
        texto = f"{e.get('code', '')} {e.get('message', '')}".lower()
        if "taken" in texto or "already" in texto or "ya existe" in texto:
            return True
    return False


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
        if not tarjeta.get("id"):
            raise ErrorShopify("giftCardCreate no devolvió la tarjeta")
        return ResultadoEmision(tarjeta["id"], tarjeta.get("lastCharacters") or t.codigo[-4:])

    def _recuperar(self, t: TarjetaAEmitir) -> ResultadoEmision:
        datos = self.admin.ejecutar(Q_BUSCAR, {"q": t.codigo})
        for nodo in ((datos.get("giftCards") or {}).get("nodes") or []):
            if nodo.get("note") == t.nota and (nodo.get("lastCharacters") or "").upper() == t.codigo[-4:]:
                return ResultadoEmision(nodo["id"], nodo["lastCharacters"], recuperada=True)
        raise ErrorShopify("el código ya existe en la tienda pero no se encontró la tarjeta de este lote")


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
    """Plan B. Necesita el id de la variante de un producto tarjeta de regalo de la tienda."""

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


def crear_emisor(tipo: str, admin: AdminGraphQL, variante_id: str | None = None) -> Emisor:
    if tipo == "giftcard_api":
        return EmisorGiftCardApi(admin)
    if tipo == "orden_borrador":
        return EmisorOrdenBorrador(admin, variante_id or "")
    raise ValueError(f"EMISOR desconocido: {tipo}")
