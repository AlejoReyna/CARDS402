"""Reglas del lote: reparto del pago en centavos enteros, validaciones, tarifa y estados.

Nunca se usan flotantes para dinero. Los montos viajan como enteros en centavos.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# Estados del lote
PENDIENTE_PAGO = "pendiente_pago"
COBRO_INCIERTO = "cobro_incierto"
RECHAZADO = "rechazado"
EXPIRADO = "expirado"
PAGADO = "pagado"
EMITIENDO = "emitiendo"
EMITIDO = "emitido"
FALLO_PARCIAL = "fallo_parcial"
REVISION_MANUAL = "revision_manual"

# Estados de la tarjeta
T_PENDIENTE = "pendiente"
T_EMITIENDO = "emitiendo"
T_EMITIDA = "emitida"
T_FALLO = "fallo"
T_REVISION_MANUAL = "revision_manual"

MODOS = ("regalar", "vender")
REPARTOS = ("iguales", "manual")


class ErrorValidacion(ValueError):
    """Error que se le puede mostrar a la tienda tal cual."""


class ErrorConflicto(Exception):
    """Conflicto de idempotencia (misma clave con distinta intención)."""


class ErrorPolitica(Exception):
    """Operación bloqueada por política de entorno, permisos, topes o apagado."""

    def __init__(self, mensaje: str, codigo: str = "politica_bloqueada", status: int = 403,
                 extra: dict | None = None):
        super().__init__(mensaje)
        self.codigo = codigo
        self.status = status
        self.extra = dict(extra or {})


def pesos_a_centavos(texto: str | int) -> int:
    """'500' -> 50000, '33.5' -> 3350, '$1,000.00' -> 100000. Rechaza más de 2 decimales y negativos."""
    limpio = str(texto).strip().replace("$", "").replace(",", "").replace(" ", "")
    try:
        valor = Decimal(limpio)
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
    signo = "-" if int(centavos) < 0 else ""
    entero, dec = divmod(abs(int(centavos)), 100)
    return f"{signo}${entero:,}.{dec:02d}"


def normalizar_telefono_mx(texto: str | None) -> str:
    """Normaliza celulares mexicanos a 10 dígitos. Acepta +52, 521, espacios y guiones."""
    digitos = re.sub(r"\D", "", str(texto or ""))
    if not digitos:
        return ""
    if len(digitos) == 13 and digitos.startswith("521"):
        digitos = digitos[3:]
    elif len(digitos) == 12 and digitos.startswith("52"):
        digitos = digitos[2:]
    if len(digitos) != 10:
        raise ErrorValidacion("El celular mexicano debe tener 10 dígitos (puedes incluir +52)")
    return digitos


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
    tope_tarjeta_centavos: int | None = None,
    tope_lote_centavos: int | None = None,
) -> list[int]:
    if reparto not in REPARTOS:
        raise ErrorValidacion("El reparto debe ser 'iguales' o 'manual'")
    if not isinstance(n, int) or n < 1 or n > max_tarjetas:
        raise ErrorValidacion(f"El lote debe tener entre 1 y {max_tarjetas} tarjetas")
    if not isinstance(total_centavos, int) or total_centavos <= 0:
        raise ErrorValidacion("El total debe ser mayor que cero")
    if tope_lote_centavos is not None and total_centavos > tope_lote_centavos:
        raise ErrorValidacion(
            f"El total del lote ({formato_mxn(total_centavos)}) supera el tope permitido de {formato_mxn(tope_lote_centavos)}"
        )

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
    if tope_tarjeta_centavos is not None:
        mayor = max(montos)
        if mayor > tope_tarjeta_centavos:
            raise ErrorValidacion(
                f"Cada tarjeta puede valer como máximo {formato_mxn(tope_tarjeta_centavos)}; "
                f"una quedaría de {formato_mxn(mayor)}"
            )
    return montos


def tarifa_total(n: int, tarifa_por_tarjeta: int) -> int:
    return int(n) * int(tarifa_por_tarjeta)


def monto_a_cobrar(modo: str, total_centavos: int, tarifa_centavos: int) -> int:
    """Lo que se cobra por CoDi para emitir el lote.

    - regalar: la tienda respalda el saldo de las tarjetas y paga a Tarjetitas la tarifa de emisión.
    - vender (deshabilitado en esta versión por defecto): quien compra paga el valor de las tarjetas.
    No existe un modo de 1 centavo que emita saldo real completo.
    """
    if modo not in MODOS:
        raise ErrorValidacion("El modo debe ser 'regalar' o 'vender'")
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
    cobro = monto_a_cobrar(modo, total, tarifa_centavos)
    return {
        "modo": modo,
        "n": len(montos),
        "total_tarjetas": total,
        "saldo_tarjetas": total,
        "saldo_tarjetas_texto": formato_mxn(total),
        "tarifa": tarifa_centavos,
        "tarifa_texto": formato_mxn(tarifa_centavos),
        "cobro": cobro,
        "cobro_texto": formato_mxn(cobro),
        "texto": (
            f"Saldo en tarjetas {formato_mxn(total)} (respaldado por tu tienda) · "
            f"Tarifa Tarjetitas {formato_mxn(tarifa_centavos)} · "
            f"Cargo CoDi {formato_mxn(cobro)}"
        ),
        "reparto": [
            {"cantidad": c, "monto": m, "texto": f"{c} × {formato_mxn(m)}"} for c, m in agrupar(montos)
        ],
    }
