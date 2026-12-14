"""El QR del panel debe coincidir módulo por módulo con python-qrcode (solo en pruebas)."""
import pytest

from tarjetitas import qr

qrcode = pytest.importorskip("qrcode")
from qrcode.util import MODE_8BIT_BYTE, QRData  # noqa: E402

# Textos de distinto largo para cubrir versiones con 1 bloque, varios bloques,
# bloques largos y cortos, y versiones con información de versión (>= 7).
TEXTOS = [
    "A",
    "hola",
    '{"TYP":19,"v":{"DEV":"00000000000000000000"},"ic":{"IDC":"abc"}}',
    "x" * 120,
    "CoDi-" + "0123456789" * 25,
    "ñ" * 200,
    "z" * 600,
    "w" * 1500,
]


def _referencia(texto: str, mascara: int, version: int) -> list[list[bool]]:
    q = qrcode.QRCode(
        version=version, error_correction=qrcode.constants.ERROR_CORRECT_M, mask_pattern=mascara, border=0,
    )
    q.add_data(QRData(texto.encode("utf-8"), mode=MODE_8BIT_BYTE))
    q.make(fit=False)
    return q.get_matrix()


def _version(m: list[list[bool]]) -> int:
    return (len(m) - 17) // 4


@pytest.mark.parametrize("texto", TEXTOS)
@pytest.mark.parametrize("mascara", range(8))
def test_matriz_igual_a_la_referencia(texto, mascara):
    m = qr.matriz(texto, mascara=mascara)
    assert m == _referencia(texto, mascara, _version(m))


@pytest.mark.parametrize("texto", TEXTOS)
def test_mascara_automatica_produce_un_qr_valido(texto):
    m = qr.matriz(texto)
    validas = [_referencia(texto, k, _version(m)) for k in range(8)]
    assert m in validas


def test_svg_solo_contiene_rectangulos_y_no_el_texto():
    secreto = '<script>alert(1)</script>"&'
    s = qr.svg(secreto)
    assert s.startswith("<svg") and s.endswith("</svg>")
    assert "script" not in s and "alert" not in s and "&" not in s


def test_version_minima():
    assert _version(qr.matriz("A")) == 1
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    q.add_data(QRData(("x" * 300).encode(), mode=MODE_8BIT_BYTE))
    q.make(fit=True)
    assert _version(qr.matriz("x" * 300)) == q.version


def test_texto_demasiado_largo():
    with pytest.raises(ValueError):
        qr.matriz("a" * 5000)
