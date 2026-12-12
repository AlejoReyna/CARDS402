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


def test_minimo_por_tarjeta():
    with pytest.raises(d.ErrorValidacion, match="al menos"):
        d.calcular_montos(300, 4, "iguales")


def test_total_cero_y_reparto_desconocido():
    with pytest.raises(d.ErrorValidacion):
        d.calcular_montos(0, 1, "iguales")
    with pytest.raises(d.ErrorValidacion):
        d.calcular_montos(100, 1, "vaquita")


@pytest.mark.parametrize("texto,centavos", [("500", 50000), ("33.34", 3334), ("0.5", 50), ("1,000", 100000), (7, 700)])
def test_pesos_a_centavos(texto, centavos):
    assert d.pesos_a_centavos(texto) == centavos


@pytest.mark.parametrize("texto", ["1.001", "-5", "abc", "NaN", ""])
def test_pesos_invalidos(texto):
    with pytest.raises(d.ErrorValidacion):
        d.pesos_a_centavos(texto)


def test_texto_y_numero_para_pey():
    assert d.centavos_a_texto(3334) == "33.34"
    assert d.centavos_a_texto(5) == "0.05"
    assert d.centavos_a_pesos_numero(50000) == 500
    assert d.centavos_a_pesos_numero(3334) == 33.34
    assert d.formato_mxn(123456) == "$1,234.56"


def test_monto_a_cobrar():
    assert d.monto_a_cobrar("regalar", 50000, 15000, demo=False) == 15000
    assert d.monto_a_cobrar("vender", 50000, 15000, demo=False) == 50000
    assert d.monto_a_cobrar("vender", 50000, 15000, demo=True) == 1


def test_resumen_agrupa_el_reparto():
    r = d.resumen("vender", [10000, 10000] + [5000] * 6, 12000)
    assert r["texto"] == "Tarjetas $500.00 + servicio $120.00"
    assert [g["texto"] for g in r["reparto"]] == ["2 × $100.00", "6 × $50.00"]
