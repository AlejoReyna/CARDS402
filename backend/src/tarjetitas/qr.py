"""Código QR mínimo para mostrar en el panel la solicitud CoDi de pey.

pey devuelve en `qrString` el texto que debe ir dentro del QR. La Lambda del
panel no empaqueta dependencias, así que este módulo codifica el QR en Python
puro: modo byte, corrección de errores nivel M, versión mínima que alcance y la
máscara con menor penalización, según ISO/IEC 18004. El resultado es un SVG
que solo contiene rectángulos negros; ningún texto de entrada llega al SVG.
"""
from __future__ import annotations

# Por versión (1..40), nivel M: códigos de corrección por bloque y número de bloques.
_ECC_POR_BLOQUE_M = (
    -1, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26,
    26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28,
)
_BLOQUES_M = (
    -1, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16,
    17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49,
)
_FORMATO_M = 0  # bits de nivel M en la información de formato


def _modulos_de_datos(version: int) -> int:
    resultado = (16 * version + 128) * version + 64
    if version >= 2:
        num_alin = version // 7 + 2
        resultado -= (25 * num_alin - 10) * num_alin - 55
        if version >= 7:
            resultado -= 36
    return resultado


def _palabras_de_datos(version: int) -> int:
    return _modulos_de_datos(version) // 8 - _ECC_POR_BLOQUE_M[version] * _BLOQUES_M[version]


# --- Reed-Solomon sobre GF(256) con polinomio 0x11D -------------------------

def _mult(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _divisor(grado: int) -> list[int]:
    resultado = [0] * (grado - 1) + [1]
    raiz = 1
    for _ in range(grado):
        for j in range(len(resultado)):
            resultado[j] = _mult(resultado[j], raiz)
            if j + 1 < len(resultado):
                resultado[j] ^= resultado[j + 1]
        raiz = _mult(raiz, 0x02)
    return resultado


def _residuo(datos: list[int], divisor: list[int]) -> list[int]:
    resultado = [0] * len(divisor)
    for b in datos:
        factor = b ^ resultado.pop(0)
        resultado.append(0)
        for i, coef in enumerate(divisor):
            resultado[i] ^= _mult(coef, factor)
    return resultado


def _con_correccion(datos: list[int], version: int) -> list[int]:
    num_bloques = _BLOQUES_M[version]
    ecc_len = _ECC_POR_BLOQUE_M[version]
    crudos = _modulos_de_datos(version) // 8
    cortos = num_bloques - crudos % num_bloques
    largo_corto = crudos // num_bloques
    divisor = _divisor(ecc_len)
    bloques = []
    k = 0
    for i in range(num_bloques):
        n = largo_corto - ecc_len + (0 if i < cortos else 1)
        dat = datos[k:k + n]
        k += n
        ecc = _residuo(dat, divisor)
        if i < cortos:
            dat = dat + [0]  # relleno para intercalar; se omite abajo
        bloques.append(dat + ecc)
    salida = []
    for i in range(len(bloques[0])):
        for j, blk in enumerate(bloques):
            if i != largo_corto - ecc_len or j >= cortos:
                salida.append(blk[i])
    return salida


# --- Matriz -----------------------------------------------------------------

class _Matriz:
    def __init__(self, version: int):
        self.version = version
        self.tam = version * 4 + 17
        self.m = [[False] * self.tam for _ in range(self.tam)]
        self.fijo = [[False] * self.tam for _ in range(self.tam)]

    def poner(self, x: int, y: int, oscuro: bool) -> None:
        self.m[y][x] = oscuro
        self.fijo[y][x] = True

    def _posiciones_alineacion(self) -> list[int]:
        v = self.version
        if v == 1:
            return []
        num = v // 7 + 2
        paso = (v * 8 + num * 3 + 5) // (num * 4 - 4) * 2
        res = [6]
        pos = self.tam - 7
        while len(res) < num:
            res.insert(1, pos)
            pos -= paso
        return res

    def patrones_fijos(self) -> None:
        t = self.tam
        for i in range(t):
            self.poner(6, i, i % 2 == 0)
            self.poner(i, 6, i % 2 == 0)
        for cx, cy in ((3, 3), (t - 4, 3), (3, t - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < t and 0 <= y < t:
                        dist = max(abs(dx), abs(dy))
                        self.poner(x, y, dist not in (2, 4))
        pos = self._posiciones_alineacion()
        n = len(pos)
        for i in range(n):
            for j in range(n):
                if (i == 0 and j == 0) or (i == 0 and j == n - 1) or (i == n - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.poner(pos[i] + dx, pos[j] + dy, max(abs(dx), abs(dy)) != 1)
        self.formato(0)
        if self.version >= 7:
            rem = self.version
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.version << 12 | rem
            for i in range(18):
                bit = (bits >> i) & 1 == 1
                a, b = t - 11 + i % 3, i // 3
                self.poner(a, b, bit)
                self.poner(b, a, bit)

    def formato(self, mascara: int) -> None:
        datos = _FORMATO_M << 3 | mascara
        rem = datos
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (datos << 10 | rem) ^ 0x5412
        t = self.tam
        b = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        for i in range(0, 6):
            self.poner(8, i, b(i))
        self.poner(8, 7, b(6))
        self.poner(8, 8, b(7))
        self.poner(7, 8, b(8))
        for i in range(9, 15):
            self.poner(14 - i, 8, b(i))
        for i in range(0, 8):
            self.poner(t - 1 - i, 8, b(i))
        for i in range(8, 15):
            self.poner(8, t - 15 + i, b(i))
        self.poner(8, t - 8, True)

    def datos(self, palabras: list[int]) -> None:
        t = self.tam
        i = 0
        total = len(palabras) * 8
        derecha = t - 1
        while derecha >= 1:
            if derecha == 6:
                derecha = 5
            for vert in range(t):
                for j in range(2):
                    x = derecha - j
                    hacia_arriba = ((derecha + 1) & 2) == 0
                    y = t - 1 - vert if hacia_arriba else vert
                    if not self.fijo[y][x] and i < total:
                        self.m[y][x] = (palabras[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            derecha -= 2

    def aplicar_mascara(self, mascara: int) -> None:
        f = (
            lambda x, y: (x + y) % 2 == 0,
            lambda x, y: y % 2 == 0,
            lambda x, y: x % 3 == 0,
            lambda x, y: (x + y) % 3 == 0,
            lambda x, y: (x // 3 + y // 2) % 2 == 0,
            lambda x, y: x * y % 2 + x * y % 3 == 0,
            lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
            lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
        )[mascara]
        for y in range(self.tam):
            for x in range(self.tam):
                if not self.fijo[y][x] and f(x, y):
                    self.m[y][x] = not self.m[y][x]

    def penalizacion(self) -> int:
        t, m = self.tam, self.m
        total = 0

        def corridas(linea: list[bool]) -> int:
            p = 0
            # Regla 1: corridas de 5 o más del mismo color.
            k = 1
            for i in range(1, len(linea) + 1):
                if i < len(linea) and linea[i] == linea[i - 1]:
                    k += 1
                else:
                    if k >= 5:
                        p += 3 + (k - 5)
                    k = 1
            # Regla 3: patrón 1:1:3:1:1 con cuatro claros a un lado (fuera = claro).
            ext = [False] * 4 + list(linea) + [False] * 4
            patron = [True, False, True, True, True, False, True]
            for i in range(len(ext) - 6):
                if ext[i:i + 7] == patron:
                    antes = ext[max(0, i - 4):i]
                    despues = ext[i + 7:i + 11]
                    if (len(antes) == 4 and not any(antes)) or (len(despues) == 4 and not any(despues)):
                        p += 40
            return p

        for y in range(t):
            total += corridas(m[y])
        for x in range(t):
            total += corridas([m[y][x] for y in range(t)])
        # Regla 2: bloques 2x2 del mismo color.
        for y in range(t - 1):
            for x in range(t - 1):
                c = m[y][x]
                if c == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    total += 3
        # Regla 4: proporción de oscuros.
        oscuros = sum(sum(1 for v in fila if v) for fila in m)
        k = (abs(oscuros * 20 - t * t * 10) + t * t - 1) // (t * t) - 1
        total += k * 10
        return total


def _codificar_datos(datos: bytes) -> tuple[int, list[int]]:
    for version in range(1, 41):
        cap_bits = _palabras_de_datos(version) * 8
        bits_conteo = 8 if version <= 9 else 16
        usados = 4 + bits_conteo + len(datos) * 8
        if usados <= cap_bits:
            break
    else:
        raise ValueError("El texto es demasiado largo para un código QR.")
    bits: list[int] = []

    def agregar(valor: int, n: int) -> None:
        bits.extend((valor >> i) & 1 for i in reversed(range(n)))

    agregar(0b0100, 4)
    agregar(len(datos), bits_conteo)
    for b in datos:
        agregar(b, 8)
    agregar(0, min(4, cap_bits - len(bits)))
    agregar(0, (-len(bits)) % 8)
    relleno = 0xEC
    while len(bits) < cap_bits:
        agregar(relleno, 8)
        relleno ^= 0xEC ^ 0x11
    palabras = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    return version, palabras


def matriz(texto: str, mascara: int | None = None) -> list[list[bool]]:
    """Devuelve la matriz del QR (True = módulo oscuro), sin zona de silencio."""
    version, palabras = _codificar_datos(texto.encode("utf-8"))
    finales = _con_correccion(palabras, version)
    mejor, mejor_pen = None, None
    for k in ([mascara] if mascara is not None else range(8)):
        q = _Matriz(version)
        q.patrones_fijos()
        q.datos(finales)
        q.aplicar_mascara(k)
        q.formato(k)
        pen = q.penalizacion()
        if mejor_pen is None or pen < mejor_pen:
            mejor, mejor_pen = q, pen
    assert mejor is not None
    return mejor.m


def svg(texto: str, *, modulo: int = 6, margen: int = 4) -> str:
    """SVG del QR con zona de silencio blanca. Solo rectángulos, sin texto."""
    m = matriz(texto)
    n = len(m)
    lado = (n + 2 * margen) * modulo
    partes = []
    for y, fila in enumerate(m):
        x = 0
        while x < n:
            if fila[x]:
                inicio = x
                while x < n and fila[x]:
                    x += 1
                partes.append(f"M{(inicio + margen) * modulo} {(y + margen) * modulo}h{(x - inicio) * modulo}v{modulo}h-{(x - inicio) * modulo}z")
            else:
                x += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {lado} {lado}" '
        f'width="{lado}" height="{lado}" shape-rendering="crispEdges" role="img" '
        f'aria-label="Código QR de pago CoDi">'
        f'<rect width="{lado}" height="{lado}" fill="#fff"/>'
        f'<path fill="#000" d="{"".join(partes)}"/></svg>'
    )
