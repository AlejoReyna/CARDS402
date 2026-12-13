"""Pruebas unitarias e integración offline del conector exclusivo de Monetta staging (P0-A)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import monetta_connector as mc  # noqa: E402


def test_monetta_plan_offline_sin_bloqueos():
    code, plan = mc.ejecutar_plan()
    assert code == 0
    assert plan["red_externa_usada"] is False
    assert plan["credenciales_reales_usadas"] is False
    assert plan["destino_exclusivo"] == "monetta-staging.myshopify.com"
    assert plan["bloqueos_locales"] == []
    assert "CLIENT_ID_PENDIENTE_AUTH" in plan["toml_ejemplo_sin_secretos"]


def test_monetta_test_todos_los_escenarios_pasan_con_red_bloqueada():
    code, resumen = mc.ejecutar_pruebas_relevo()
    assert code == 0
    assert resumen["conexion_real"] is False
    assert resumen["red_externa_bloqueada"] is True
    assert resumen["fallidos"] == 0
    assert resumen["aprobados"] >= 12


def test_connect_cli_falla_sin_activacion():
    assert mc.main(["connect"]) == 2
