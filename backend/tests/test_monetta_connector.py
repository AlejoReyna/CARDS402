"""Pruebas unitarias e integración offline del conector exclusivo de Monetta staging (P0-A)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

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
    assert resumen["aprobados"] >= 17


def test_validar_app_staging_exige_identidad_positiva():
    with pytest.raises(mc.ConnectorBlockedError) as exc_nom:
        mc.validar_app_staging({"client_id": "c1", "name": "", "organization": "Org", "distribution": "development"})
    assert exc_nom.value.codigo == "app_identidad_ausente"

    with pytest.raises(mc.ConnectorBlockedError) as exc_dist:
        mc.validar_app_staging({"client_id": "c1", "name": "Dev", "organization": "Org", "distribution": ""})
    assert exc_dist.value.codigo == "app_identidad_ausente"

    with pytest.raises(mc.ConnectorBlockedError) as exc_id:
        mc.validar_app_staging(
            {"client_id": "c1", "name": "Dev", "organization": "Org", "distribution": "development"},
            expected_client_id="c2",
        )
    assert exc_id.value.codigo == "app_identidad_incorrecta"


def test_real_backend_adapter_exige_graphql_y_vista_previa_vigentes(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "STATE_DIR", tmp_path)
    monkeypatch.setattr(mc, "ahora_iso", lambda: "2026-12-14T00:12:30Z")
    adapter = mc.RealStagingBackendAdapter()
    adapter._current_run_id = "run-actual"
    adapter._current_started_at = "2026-12-14T00:00:00Z"
    proof = tmp_path / "session-proof.json"
    completo = {
        "tienda": mc.TARGET_STORE, "client_id": "c1", "run_id": "run-actual",
        "token_exchange_ok": True, "graphql_ok": True, "vista_previa_ok": True,
        "graphql_en": "2026-12-14T00:12:00Z", "vista_previa_en": "2026-12-14T00:12:25Z",
    }

    def verificar(**cambios):
        proof.write_text(json.dumps({**completo, **cambios}), encoding="utf-8")
        return adapter.verify_embedded_session("https://staging.example.invalid", "c1", "ficticio", mc.TARGET_STORE)

    assert verificar(run_id="run-anterior")["stale_session"]
    assert verificar(graphql_en="2026-12-14T00:01:00Z")["stale_session"]
    assert verificar(vista_previa_en="2026-12-13T23:59:59Z")["stale_session"]
    assert verificar(graphql_en="2026-12-14T00:15:00Z")["stale_session"]
    assert verificar(graphql_ok=False)["pending_browser_open"]
    assert verificar(vista_previa_ok=False)["pending_browser_open"]
    assert verificar()["ok"]


@pytest.mark.parametrize("dominio, app_id", [(mc.TARGET_STORE, "app-dev"), (mc.TARGET_STORE, "otra"),
                                            ("otra.myshopify.com", "app-dev")])
def test_adaptador_cli_v5_comprueba_instalacion_antes_de_escribir(tmp_path, monkeypatch, dominio, app_id):
    monkeypatch.setattr(mc, "STATE_DIR", tmp_path / "estado")
    monkeypatch.delenv("TARJETITAS_STAGING_CLIENT_SECRET", raising=False)
    adapter = mc.RealShopifyCliAdapter(app_dir=tmp_path)
    comandos = []

    def cli(args, **_):
        comandos.append(args[:3])
        if args[:2] == ["organization", "list"]:
            payload = {"organizations": [{"id": "org-dev"}]}
        else:
            aislado = Path(args[args.index("--path") + 1])
            assert aislado.parent == mc.STATE_DIR
            assert args[args.index("--client-id") + 1] == "app-dev"
            assert "config" not in args
            if args[:2] == ["app", "info"]:
                payload = {
                    "name": "Proyecto local",
                    "remoteApp": {"apiKey": "app-dev", "title": "Tarjetitas Staging", "appType": "custom",
                                  "organizationId": "org-dev"},
                    "organization": {"id": "org-dev", "businessName": "Organización de pruebas"},
                }
            elif args[:2] == ["app", "execute"]:
                assert args[args.index("--store") + 1] == mc.TARGET_STORE
                payload = {"data": {
                    "shop": {"myshopifyDomain": dominio, "currencyCode": "MXN"},
                    "currentAppInstallation": {"app": {"apiKey": app_id}, "accessScopes": []},
                }}
            else:
                assert args[:3] == ["app", "env", "show"]
                payload = {"variables": [{"name": "SHOPIFY_API_KEY", "value": "app-dev"}]}
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(adapter, "_cmd", cli)
    toml = tmp_path / "shopify.app.monetta-staging.toml"
    rep = mc.MonettaStagingOrchestrator(
        adapter, mc.SimulatedBackendAdapter(), mc.StateStore(tmp_path / "state.json"), generated_toml_path=toml,
    ).ejecutar("app-dev")
    assert bool(rep.app_nombre) == (dominio == mc.TARGET_STORE and app_id == "app-dev")
    assert (["app", "env", "show"] in comandos) == bool(rep.app_nombre)
    assert rep.estado_conexion == "bloqueado"
    assert not toml.exists()
    assert list(mc.STATE_DIR.iterdir()) == []


def test_https_dedicado_exige_el_backend_local_del_mismo_ciclo(tmp_path, monkeypatch):
    monkeypatch.setenv("TARJETITAS_STAGING_URL", "https://staging.example.invalid")
    monkeypatch.setattr(mc, "RUNTIME_FILE", tmp_path / "runtime.json")
    mc.RUNTIME_FILE.write_text(json.dumps({
        "client_id": "app-dev", "run_id": "ciclo", "started_at": "2026-12-14T00:00:00Z",
        "url_dedicada": "https://staging.example.invalid", "backend_url": "https://staging.example.invalid",
        "local_url": "http://127.0.0.1:8766",
    }), encoding="utf-8")
    adapter = mc.RealStagingBackendAdapter()
    salud = {
        "entorno": "staging", "run_id": "ciclo", "tiendas_autorizadas": [mc.TARGET_STORE], "staging_solo_lectura": True,
        "demo_habilitado": False, "operacion_real_habilitada": False, "cobro_real_habilitado": False,
        "emision_real_habilitada": False,
    }

    def health(url):
        return 200, salud if url.startswith("http://127.0.0.1") else {**salud, "run_id": "otro"}

    monkeypatch.setattr(adapter, "_http_get_json", health)
    with pytest.raises(mc.ConnectorBlockedError) as exc:
        adapter.ensure_https_backend("app-dev", "ficticio")
    assert exc.value.codigo == "runtime_staging_no_verificado"
    monkeypatch.setattr(adapter, "_http_get_json", lambda _url: (200, salud))
    assert adapter.ensure_https_backend("app-dev", "ficticio")["run_id"] == "ciclo"


def test_connect_cli_falla_sin_activacion():
    assert mc.main(["connect"]) == 2


def test_evidencia_del_panel_requiere_estado_graphql_y_vista_previa_exacta(ctx, tmp_path, monkeypatch):
    from dataclasses import replace

    from conftest import CLIENT_ID
    from tarjetitas.handlers import app
    from test_flujo import api

    ctx.cfg = replace(
        ctx.cfg, entorno="staging", staging_solo_lectura=True, tiendas_autorizadas=(mc.TARGET_STORE,),
    )
    monkeypatch.setattr(mc, "STATE_DIR", tmp_path)
    monkeypatch.setenv("TARJETITAS_STAGING_RUN_ID", "ciclo-de-prueba")
    monkeypatch.setenv("TARJETITAS_STAGING_PROOF_FILE", str(tmp_path / "session-proof.json"))
    adapter = mc.RealStagingBackendAdapter()
    adapter._current_run_id = "ciclo-de-prueba"
    adapter._current_started_at = mc.ahora_iso()

    def info_staging(tienda, token, version, *, client_id_esperado):
        assert tienda == mc.TARGET_STORE and client_id_esperado == CLIENT_ID
        assert token == "shpat_falso"
        return {"moneda": "MXN", "scopes": ["write_gift_cards"]}

    monkeypatch.setattr(app, "consultar_info_tienda", info_staging)

    def prueba():
        return adapter.verify_embedded_session("https://staging.example.invalid", CLIENT_ID, "ficticio", mc.TARGET_STORE)

    previa = {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales"}
    assert api("POST", "/api/vista-previa", previa)[0] == 200
    assert prueba()["pending_browser_open"]
    assert api("GET", "/api/estado")[0] == 200
    assert prueba()["ok"]
    assert api("POST", "/api/vista-previa", {**previa, "total": "101"})[0] == 200
    assert prueba()["pending_browser_open"]
    proof = (tmp_path / "session-proof.json").read_text()
    assert "shpat_falso" not in proof
