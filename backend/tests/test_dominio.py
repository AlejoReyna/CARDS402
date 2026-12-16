import pytest

from tarjetitas import dominio as d


def test_iguales_exacto():
    assert d.calcular_montos(50000, 10, "iguales") == [5000] * 10


def test_residuo_va_a_las_primeras():
    assert d.calcular_montos(10000, 3, "iguales") == [3334, 3333, 3333]
    montos = d.repartir_iguales(1001, 4)
    assert montos == [251, 250, 250, 250] and sum(montos) == 1001


def test_manual_debe_sumar_el_total():
    assert d.calcular_montos(50000, 8, "manual", [10000, 10000] + [5000] * 6) == [10000, 10000] + [5000] * 6
    with pytest.raises(d.ErrorValidacion, match="suman"):
        d.calcular_montos(50000, 3, "manual", [10000, 10000, 10000])
    with pytest.raises(d.ErrorValidacion, match="exactamente"):
        d.calcular_montos(50000, 3, "manual", [50000])


@pytest.mark.parametrize("n", [0, 101, -1])
def test_n_fuera_de_rango(n):
    with pytest.raises(d.ErrorValidacion):
        d.calcular_montos(50000, n, "iguales")


def test_minimo_y_topes_por_tarjeta_y_lote():
    with pytest.raises(d.ErrorValidacion, match="al menos"):
        d.calcular_montos(300, 4, "iguales")
    with pytest.raises(d.ErrorValidacion, match="máximo"):
        d.calcular_montos(60000, 1, "iguales", tope_tarjeta_centavos=50000)
    with pytest.raises(d.ErrorValidacion, match="tope permitido"):
        d.calcular_montos(150000, 5, "iguales", tope_lote_centavos=100000)


def test_total_cero_y_reparto_desconocido():
    with pytest.raises(d.ErrorValidacion):
        d.calcular_montos(0, 1, "iguales")
    with pytest.raises(d.ErrorValidacion):
        d.calcular_montos(100, 1, "vaquita")


@pytest.mark.parametrize("texto,centavos", [("500", 50000), ("33.34", 3334), ("0.5", 50), ("$1,000", 100000), (7, 700)])
def test_pesos_a_centavos(texto, centavos):
    assert d.pesos_a_centavos(texto) == centavos


@pytest.mark.parametrize("texto", ["1.001", "-5", "abc", "NaN", ""])
def test_pesos_invalidos(texto):
    with pytest.raises(d.ErrorValidacion):
        d.pesos_a_centavos(texto)


@pytest.mark.parametrize("raw,esperado", [
    ("8112345678", "8112345678"),
    ("81 1234-5678", "8112345678"),
    ("+52 81 1234 5678", "8112345678"),
    ("5218112345678", "8112345678"),
    ("", ""),
])
def test_normalizar_telefono_mx(raw, esperado):
    assert d.normalizar_telefono_mx(raw) == esperado


def test_normalizar_telefono_mx_invalido():
    with pytest.raises(d.ErrorValidacion):
        d.normalizar_telefono_mx("12345")


def test_texto_y_numero_para_pey():
    assert d.centavos_a_texto(3334) == "33.34"
    assert d.centavos_a_texto(5) == "0.05"
    assert d.centavos_a_pesos_numero(50000) == 500
    assert d.centavos_a_pesos_numero(3334) == 33.34
    assert d.formato_mxn(123456) == "$1,234.56"


def test_monto_a_cobrar_siempre_es_un_centavo():
    # Sin importar el saldo total ni la comisión, el cobro CoDi vía pey es siempre $0.01 (1 centavo).
    for total in (5000, 10000, 50000, 77700, 89000, 100000):
        assert d.monto_a_cobrar("regalar", total, 0) == 1
        assert d.monto_a_cobrar("vender", total, 0) == 1
    assert d.monto_a_cobrar("regalar", 10000, 4500) == 1
    assert d.monto_a_cobrar("vender", 50000, 15000) == 1
    assert d.centavos_a_pesos_numero(d.COBRO_FIJO_CENTAVOS) == 0.01


def test_resumen_separa_saldo_comision_y_cargo_codi():
    r = d.resumen("regalar", [3334, 3333, 3333], 4500)
    assert r["saldo_tarjetas"] == 10000
    assert r["tarifa"] == 4500
    assert r["cobro"] == 1
    assert "Saldo fondeado en tarjetas $100.00" in r["texto"]
    assert "Comisión CoDi $45.00" in r["texto"]
    assert "Cargo CoDi vía pey $0.01" in r["texto"]
    assert "Tarjetitas" not in r["texto"]
    assert [g["texto"] for g in r["reparto"]] == ["1 × $33.34", "2 × $33.33"]


def test_resumen_una_tarjeta_de_diez_pesos_sin_comision():
    r = d.resumen("regalar", [1000], 0)
    assert r["saldo_tarjetas"] == 1000 and r["tarifa"] == 0 and r["cobro"] == 1
    assert r["cobro_texto"] == "$0.01"
    assert "Saldo fondeado en tarjetas $10.00" in r["texto"]
    assert "Comisión CoDi $0.00" in r["texto"]
    assert "Cargo CoDi vía pey $0.01" in r["texto"]
