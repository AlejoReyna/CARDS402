"""Reglas del lote: reparto del pago en centavos enteros, validaciones, tarifa y estados.

Nunca se usan flotantes para dinero. Los montos viajan como enteros en centavos.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

# Estados del lote
PENDIENTE_PAGO = "pendiente_pago"
PAGADO = "pagado"
EMITIENDO = "emitiendo"
EMITIDO = "emitido"
FALLO_PARCIAL = "fallo_parcial"

# Estados de la tarjeta
T_PENDIENTE = "pendiente"
T_EMITIDA = "emitida"
T_FALLO = "fallo"

MODOS = ("regalar", "vender")
REPARTOS = ("iguales", "manual")


class ErrorValidacion(ValueError):
    """Error que se le puede mostrar a la tienda tal cual."""


def pesos_a_centavos(texto: str | int) -> int:
    """'500' -> 50000, '33.5' -> 3350. Rechaza más de 2 decimales y negativos."""
    try:
        valor = Decimal(str(texto).strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise ErrorValidacion(f"Monto inválido: {texto!r}") from None
    if not valor.is_finite() or valor < 0:
        raise ErrorValidacion(f"Monto inválido: {texto!r}")
    centavos = valor * 100
    if centavos != centavos.to_integral_value():
        raise ErrorValidacion(f"El monto {texto} tiene más de 2 decimales")
    return int(centavos)


def centavos_a_texto(centavos: int) -> str:
    """50000 -> '500.00' (lo que espera Shopify en MoneyInput.amount)."""
    signo = "-" if centavos < 0 else ""
    c = abs(int(centavos))
    return f"{signo}{c // 100}.{c % 100:02d}"


def centavos_a_pesos_numero(centavos: int) -> float | int:
    """Para el campo `amount` de pey, que es un número en pesos. Se arma desde texto exacto."""
    texto = centavos_a_texto(centavos)
    return int(centavos // 100) if centavos % 100 == 0 else float(texto)


def formato_mxn(centavos: int) -> str:
    entero, dec = divmod(int(centavos), 100)
    return f"${entero:,}.{dec:02d}"


def repartir_iguales(total_centavos: int, n: int) -> list[int]:
    """Reparte el total entre n tarjetas; el residuo va, centavo por centavo, a las primeras."""
    if n < 1:
        raise ErrorValidacion("El lote necesita al menos 1 tarjeta")
    base, residuo = divmod(int(total_centavos), n)
    return [base + (1 if i < residuo else 0) for i in range(n)]


def calcular_montos(
    total_centavos: int,
    n: int,
    reparto: str,
    montos_manual: list[int] | None = None,
    *,
    max_tarjetas: int = 100,
    min_centavos: int = 100,
) -> list[int]:
    if reparto not in REPARTOS:
        raise ErrorValidacion("El reparto debe ser 'iguales' o 'manual'")
    if not isinstance(n, int) or n < 1 or n > max_tarjetas:
        raise ErrorValidacion(f"El lote debe tener entre 1 y {max_tarjetas} tarjetas")
    if not isinstance(total_centavos, int) or total_centavos <= 0:
        raise ErrorValidacion("El total debe ser mayor que cero")

    if reparto == "iguales":
        montos = repartir_iguales(total_centavos, n)
    else:
        if not montos_manual or len(montos_manual) != n:
            raise ErrorValidacion(f"Hacen falta exactamente {n} montos")
        if any(not isinstance(m, int) for m in montos_manual):
            raise ErrorValidacion("Los montos deben ser centavos enteros")
        suma = sum(montos_manual)
        if suma != total_centavos:
            raise ErrorValidacion(
                f"Los montos suman {formato_mxn(suma)} y el total es {formato_mxn(total_centavos)}"
            )
        montos = list(montos_manual)

    menor = min(montos)
    if menor < min_centavos:
        raise ErrorValidacion(
            f"Cada tarjeta debe valer al menos {formato_mxn(min_centavos)}; "
            f"una quedaría de {formato_mxn(menor)}"
        )
    return montos


def tarifa_total(n: int, tarifa_por_tarjeta: int) -> int:
    return int(n) * int(tarifa_por_tarjeta)


def monto_a_cobrar(modo: str, total_centavos: int, tarifa_centavos: int, demo: bool) -> int:
    """Lo que se cobra por CoDi para emitir el lote.

    - regalar: la tienda paga solo el servicio, a la cuenta de pey de Tarjetitas.
    - vender: quien compra paga el valor de las tarjetas, a la cuenta de pey de la tienda.
      La tarifa se anota como adeudo de la tienda y se cobra aparte.
    En DEMO_CENT_MODE todo cobro es de 1 centavo.
    """
    if modo not in MODOS:
        raise ErrorValidacion("El modo debe ser 'regalar' o 'vender'")
    if demo:
        return 1
    return tarifa_centavos if modo == "regalar" else total_centavos


def agrupar(montos: list[int]) -> list[tuple[int, int]]:
    """[5000,5000,10000] -> [(2, 5000), (1, 10000)] en orden de aparición, para mostrar el reparto."""
    grupos: list[list[int]] = []
    for m in montos:
        if grupos and grupos[-1][1] == m:
            grupos[-1][0] += 1
        else:
            grupos.append([1, m])
    return [(c, m) for c, m in grupos]


def resumen(modo: str, montos: list[int], tarifa_centavos: int) -> dict:
    total = sum(montos)
    return {
        "modo": modo,
        "n": len(montos),
        "total_tarjetas": total,
        "tarifa": tarifa_centavos,
        "texto": f"Tarjetas {formato_mxn(total)} + servicio {formato_mxn(tarifa_centavos)}",
        "reparto": [
            {"cantidad": c, "monto": m, "texto": f"{c} × {formato_mxn(m)}"} for c, m in agrupar(montos)
        ],
    }
