"""Pruebas de alta asistida, registro por comercio en DynamoDB, aislamiento entre tiendas y aprobación sin DevTools."""
from __future__ import annotations

import http.client
import json
import sys
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from tarjetitas import comercios as cmod
from tarjetitas import diseno as dmod
from tarjetitas import dominio as d
from tarjetitas import servicio as s
from tarjetitas.handlers import app
from tarjetitas.mcp_disenador.almacen import TiendaNoAutorizada, reiniciar_almacen_para_pruebas
from tarjetitas.mcp_disenador.almacen_aws import AlmacenAws
from tarjetitas.mcp_disenador.servidor import crear_servidor, herramienta
from tarjetitas.servidor_local import RepoMemoria, crear_servidor as crear_http_staging
from conftest import CLIENT_ID, CLIENT_SECRET, TIENDA, evento_http, token_sesion
from test_flujo import api, emitir_pendientes, pago, webhook

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import comercios as cli_comercios  # noqa: E402

TIENDA_A = "tienda-alfa.myshopify.com"
CLIENT_A = "app-alfa-111"
SECRET_A = "secreto-alfa-111"

TIENDA_B = "tienda-beta.myshopify.com"
CLIENT_B = "app-beta-222"
SECRET_B = "secreto-beta-222"


def _registrar_apps_en_secreto(ctx, extra_apps: dict[str, str]) -> None:
    sm = ctx.secretos.cliente
    actual = json.loads(sm.get_secret_value(SecretId=ctx.cfg.secreto_app)["SecretString"])
    actual["apps"].update(extra_apps)
    sm.put_secret_value(SecretId=ctx.cfg.secreto_app, SecretString=json.dumps(actual))
    ctx.secretos._app = None


def _activar_produccion_global(ctx, **overrides):
    base = dict(
        entorno="produccion",
        staging_solo_lectura=False,
        operacion_real_habilitada=True,
        cobro_real_habilitado=True,
        emision_real_habilitada=True,
        piloto_habilitado=True,
        piloto_vigencia_hasta="2099-01-01T00:00:00Z",
        tiendas_autorizadas=(),
        operadores_autorizados=(),
        tope_tarjeta_centavos=50_000,
        tope_lote_centavos=100_000,
        tope_acumulado_centavos=200_000,
    )
    base.update(overrides)
    ctx.cfg = replace(ctx.cfg, **base)


def _instalar_y_dar_alta(
    ctx,
    tienda: str,
    client_id: str,
    secreto: str,
    *,
    operadores=("101",),
    cobro=True,
    emision=True,
    estado="activo",
    tope_tarjeta=None,
    tope_lote=None,
    tope_acumulado=None,
):
    _registrar_apps_en_secreto(ctx, {client_id: secreto})
    cmod.dar_de_alta_comercio(
        ctx.repo,
        tienda=tienda,
        client_id=client_id,
        nombre=tienda.split(".")[0].title(),
        estado=estado,
        operadores=operadores,
        tope_tarjeta=tope_tarjeta,
        tope_lote=tope_lote,
        tope_acumulado=tope_acumulado,
        cobro_habilitado=cobro,
        emision_habilitada=emision,
    )
    ctx.repo.guardar_instalacion(
        tienda, client_id, {"nombre": tienda, "moneda": "MXN", "scopes": ["write_gift_cards"]},
    )
    ctx.secretos.guardar_token_shopify(tienda, client_id, f"shpat_{tienda}")


def test_contrato_repo_y_repo_memoria_comercios(ctx):
    for repo in (ctx.repo, RepoMemoria()):
        guardado = cmod.dar_de_alta_comercio(
            repo,
            tienda=TIENDA_A,
            client_id=CLIENT_A,
            nombre="Alfa",
            operadores=["101"],
            tope_tarjeta=10_000,
            tope_lote=25_000,
            tope_acumulado=60_000,
        )
        assert guardado["cobro_habilitado"] is False
        assert guardado["emision_habilitada"] is False
        assert guardado["estado"] == "activo"
        assert guardado["operadores"] == ["101"]
        assert guardado["topes"] == {"tarjeta": 10_000, "lote": 25_000, "acumulado": 60_000}

        # Re-ejecutar alta preserva operadores ya aprobados
        actualizado = cmod.dar_de_alta_comercio(repo, tienda=TIENDA_A, client_id=CLIENT_A)
        assert actualizado["operadores"] == ["101"]

        sol = repo.registrar_solicitud_operador(TIENDA_A, "202", CLIENT_A)
        assert sol["codigo_solicitud"].startswith("OP-")
        assert len(repo.solicitudes_operador(TIENDA_A)) == 1
        apro = cmod.aprobar_operador_comercio(repo, tienda=TIENDA_A, codigo=sol["codigo_solicitud"])
        assert apro["operador_sub"] == "202"
        assert repo.solicitudes_operador(TIENDA_A) == []
        assert set(repo.comercio(TIENDA_A)["operadores"]) == {"101", "202"}

        assert any(c["tienda"] == TIENDA_A for c in repo.listar_comercios())


def test_interruptores_globales_mandan_sobre_el_comercio(ctx):
    _activar_produccion_global(ctx)
    _instalar_y_dar_alta(ctx, TIENDA_A, CLIENT_A, SECRET_A, operadores=("101",), cobro=True, emision=True)
    tok_a = token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="101")
    payload = {"modo": "regalar", "n": 1, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}

    # 1) Global cobro_real_habilitado=False bloquea aunque el comercio tenga cobro_habilitado=True
    ctx.cfg = replace(ctx.cfg, cobro_real_habilitado=False)
    previa = api("POST", "/api/vista-previa", payload, token=tok_a)[1]
    st, r = api("POST", "/api/lotes", {**payload, "cotizacion_token": previa["cotizacion_token"]},
                headers={"Idempotency-Key": "glob-cobro-off"}, token=tok_a)
    assert st == 403 and r["codigo"] == "cobro_real_deshabilitado" and len(ctx.pey_falso.cobros) == 0

    # 2) Global emision_real_habilitada=False bloquea aunque el comercio tenga emision_habilitada=True
    ctx.cfg = replace(ctx.cfg, cobro_real_habilitado=True, emision_real_habilitada=False)
    st2, r2 = api("POST", "/api/lotes", {**payload, "cotizacion_token": previa["cotizacion_token"]},
                  headers={"Idempotency-Key": "glob-em-off"}, token=tok_a)
    assert st2 == 403 and r2["codigo"] == "emision_real_deshabilitada" and len(ctx.pey_falso.cobros) == 0

    # 3) Global todo True, comercio con cobro_habilitado=False -> bloquea nuevo cobro, permite recuperar emisión pagada
    ctx.cfg = replace(ctx.cfg, cobro_real_habilitado=True, emision_real_habilitada=True)
    cmod.configurar_comercio(ctx.repo, tienda=TIENDA_A, cobro_habilitado=False, emision_habilitada=True)
    st3, r3 = api("POST", "/api/lotes", {**payload, "cotizacion_token": previa["cotizacion_token"]},
                  headers={"Idempotency-Key": "com-cobro-off"}, token=tok_a)
    assert st3 == 403 and r3["codigo"] == "cobro_comercio_deshabilitado" and len(ctx.pey_falso.cobros) == 0

    # Habilitar cobro en comercio, crear lote, pagar, luego deshabilitar cobro en comercio y emitir -> funciona
    cmod.configurar_comercio(ctx.repo, tienda=TIENDA_A, cobro_habilitado=True, emision_habilitada=True)
    st4, r4 = api("POST", "/api/lotes", {**payload, "cotizacion_token": previa["cotizacion_token"]},
                  headers={"Idempotency-Key": "com-ok-1"}, token=tok_a)
    assert st4 == 201 and len(ctx.pey_falso.cobros) == 1
    lote_id = r4["lote"]["lote_id"]
    lote, _ = ctx.repo.lote(lote_id)
    cmod.configurar_comercio(ctx.repo, tienda=TIENDA_A, cobro_habilitado=False, emision_habilitada=True)
    assert webhook("tarjetitas", pago(lote))[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    assert ctx.repo.lote(lote_id)[0]["estado"] == d.EMITIDO

    # 4) Si comercio tiene emision_habilitada=False, bloquea tanto nuevo cobro como emisión de un lote pagado
    cmod.configurar_comercio(ctx.repo, tienda=TIENDA_A, cobro_habilitado=True, emision_habilitada=False)
    st5, r5 = api("POST", "/api/lotes", {**payload, "cotizacion_token": previa["cotizacion_token"]},
                  headers={"Idempotency-Key": "com-em-off"}, token=tok_a)
    assert st5 == 403 and r5["codigo"] == "emision_comercio_deshabilitada"


def test_aislamiento_estricto_operadores_apps_datos_y_topes_entre_tiendas(ctx):
    _activar_produccion_global(ctx, operadores_autorizados=("999",))
    _instalar_y_dar_alta(
        ctx, TIENDA_A, CLIENT_A, SECRET_A,
        operadores=("101",), cobro=True, emision=True,
        tope_tarjeta=10_000, tope_lote=20_000, tope_acumulado=30_000,
    )
    _instalar_y_dar_alta(
        ctx, TIENDA_B, CLIENT_B, SECRET_B,
        operadores=("202",), cobro=True, emision=True,
        tope_tarjeta=50_000, tope_lote=100_000, tope_acumulado=100_000,
    )

    tok_a = token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="101")
    tok_b = token_sesion(tienda=TIENDA_B, client_id=CLIENT_B, secreto=SECRET_B, sub="202")

    # Operadores aislados: 101 NO entra a B, 202 NO entra a A, global 999 NO entra a A ni B
    assert api("GET", "/api/estado", token=token_sesion(tienda=TIENDA_B, client_id=CLIENT_B, secreto=SECRET_B, sub="101"))[0] == 403
    assert api("GET", "/api/estado", token=token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="202"))[0] == 403
    assert api("GET", "/api/estado", token=token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="999"))[0] == 403
    assert api("GET", "/api/estado", token=token_sesion(tienda=TIENDA_B, client_id=CLIENT_B, secreto=SECRET_B, sub="999"))[0] == 403

    # App aislada: usar CLIENT_B con TIENDA_A es rechazado incluso con operador válido de A
    tok_app_cruzada = token_sesion(tienda=TIENDA_A, client_id=CLIENT_B, secreto=SECRET_B, sub="101")
    st_app, r_app = api("GET", "/api/estado", token=tok_app_cruzada)
    assert st_app == 403 and r_app["codigo"] == "app_no_autorizada"

    # Topes independientes por tienda en /api/estado
    st_ea, est_a = api("GET", "/api/estado", token=tok_a)
    st_eb, est_b = api("GET", "/api/estado", token=tok_b)
    assert st_ea == 200 and est_a["topes"]["acumulado"] == 30_000 and est_a["topes"]["lote"] == 20_000
    assert st_eb == 200 and est_b["topes"]["acumulado"] == 100_000 and est_b["topes"]["lote"] == 100_000

    # A no puede crear lote de $250 (supera su tope de lote $200), B sí puede
    p_250 = {"modo": "regalar", "n": 1, "total": "250", "reparto": "iguales", "telefono_pago": "8112345678"}
    assert api("POST", "/api/vista-previa", p_250, token=tok_a)[0] == 400
    prev_b = api("POST", "/api/vista-previa", p_250, token=tok_b)[1]
    st_b_lote, r_b_lote = api("POST", "/api/lotes", {**p_250, "cotizacion_token": prev_b["cotizacion_token"]},
                              headers={"Idempotency-Key": "b-250-1"}, token=tok_b)
    assert st_b_lote == 201
    lote_b_id = r_b_lote["lote"]["lote_id"]

    # A crea un lote de $180; un segundo lote de $180 excede su tope acumulado $300 sin afectar a B
    p_180 = {"modo": "regalar", "n": 2, "total": "180", "reparto": "iguales", "telefono_pago": "8112345678"}
    prev_a = api("POST", "/api/vista-previa", p_180, token=tok_a)[1]
    st_a1, r_a1 = api("POST", "/api/lotes", {**p_180, "cotizacion_token": prev_a["cotizacion_token"]},
                      headers={"Idempotency-Key": "a-180-1"}, token=tok_a)
    assert st_a1 == 201
    lote_a_id = r_a1["lote"]["lote_id"]

    st_a2, r_a2 = api("POST", "/api/lotes", {**p_180, "cotizacion_token": prev_a["cotizacion_token"]},
                      headers={"Idempotency-Key": "a-180-2"}, token=tok_a)
    assert st_a2 == 400 and r_a2["codigo"] == "tope_acumulado_excedido"

    # Aislamiento de lotes, CSV, reintentar, conciliar y activos entre A y B
    lotes_a = api("GET", "/api/lotes", token=tok_a)[1]["lotes"]
    lotes_b = api("GET", "/api/lotes", token=tok_b)[1]["lotes"]
    assert [l["lote_id"] for l in lotes_a] == [lote_a_id]
    assert [l["lote_id"] for l in lotes_b] == [lote_b_id]
    assert api("GET", f"/api/lotes/{lote_b_id}", token=tok_a)[0] == 404
    assert api("GET", f"/api/lotes/{lote_b_id}/csv", token=tok_a)[0] == 404
    assert api("POST", f"/api/lotes/{lote_a_id}/reintentar", {}, token=tok_b)[0] == 404
    assert api("POST", f"/api/lotes/{lote_a_id}/conciliar", {}, token=tok_b)[0] == 404

    # Aislamiento de activos de marca entre A y B
    ctx.repo.guardar_activo("actalfa1234", TIENDA_A, "logo", b"\x89PNG\r\n\x1a\n", "image/png", 10, 10)
    st_m, res_m = api(
        "POST",
        "/api/marca",
        {
            "diseno": {
                "nombre_visible": "Beta",
                "plantilla": "orbita",
                "tipografia": "moderna",
                "paleta": list(dmod.PALETAS["ciruela"]),
                "logo": {"presente": True, "activo_id": "actalfa1234", "base": "clara"},
                "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
            }
        },
        token=tok_b,
    )
    assert st_m == 200
    assert res_m["tienda"]["diseno"]["logo"]["presente"] is False
    assert res_m["tienda"]["diseno"]["logo"]["activo_id"] is None

    # Tope global más estricto acota al comercio (min(global, comercio))
    ctx.cfg = replace(ctx.cfg, tope_acumulado_centavos=15_000)
    est_b_acotado = api("GET", "/api/estado", token=tok_b)[1]
    assert est_b_acotado["topes"]["acumulado"] == 15_000

    # Comercio suspendido bloquea panel, CSP y emisión
    cmod.configurar_comercio(ctx.repo, tienda=TIENDA_A, estado="suspendido")
    assert api("GET", "/api/estado", token=tok_a)[0] == 403
    csp_susp = app.handler(evento_http("GET", f"/app/{CLIENT_A}", query={"shop": TIENDA_A}))
    assert TIENDA_A not in csp_susp["headers"]["Content-Security-Policy"]
    csp_b = app.handler(evento_http("GET", f"/app/{CLIENT_B}", query={"shop": TIENDA_B}))
    assert f"https://{TIENDA_B}" in csp_b["headers"]["Content-Security-Policy"]


def test_compatibilidad_monetta_no_migrada_convive_con_comercios_migrados(ctx):
    # Monetta sigue en TIENDAS_AUTORIZADAS / OPERADORES_AUTORIZADOS sin registro COMERCIO# en DynamoDB
    _activar_produccion_global(
        ctx,
        tiendas_autorizadas=(TIENDA,),
        operadores_autorizados=("42",),
    )
    ctx.repo.guardar_instalacion(TIENDA, CLIENT_ID, {"nombre": "Monetta", "moneda": "MXN", "scopes": ["write_gift_cards"]})
    ctx.secretos.guardar_token_shopify(TIENDA, CLIENT_ID, "shpat_monetta")

    # Nuevo comercio dado de alta en DynamoDB SIN tocar TIENDAS_AUTORIZADAS ni OPERADORES_AUTORIZADOS
    _instalar_y_dar_alta(ctx, TIENDA_A, CLIENT_A, SECRET_A, operadores=("777",), cobro=True, emision=True)

    tok_monetta = token_sesion(tienda=TIENDA, client_id=CLIENT_ID, secreto=CLIENT_SECRET, sub="42")
    tok_alfa = token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="777")

    assert api("GET", "/api/estado", token=tok_monetta)[0] == 200
    assert api("GET", "/api/estado", token=tok_alfa)[0] == 200
    # CSP permite ambos: Monetta por legado y Alfa por DynamoDB
    csp_a = app.handler(evento_http("GET", f"/app/{CLIENT_A}", query={"shop": TIENDA_A}))
    assert f"https://{TIENDA_A}" in csp_a["headers"]["Content-Security-Policy"]

    # Operador 42 de Monetta NO puede entrar a Alfa; operador 777 de Alfa NO puede entrar a Monetta
    assert api("GET", "/api/estado", token=token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="42"))[0] == 403
    assert api("GET", "/api/estado", token=token_sesion(tienda=TIENDA, client_id=CLIENT_ID, secreto=CLIENT_SECRET, sub="777"))[0] == 403


def test_cli_alta_y_aprobacion_operador_sin_devtools(ctx, capsys):
    _activar_produccion_global(ctx)
    _registrar_apps_en_secreto(ctx, {CLIENT_A: SECRET_A})

    # 1) Dry-run no escribe
    assert cli_comercios.main(
        ["alta", "--entorno", "produccion", "--tienda", TIENDA_A, "--client-id", CLIENT_A, "--dry-run"],
        repo=ctx.repo,
    ) == 0
    assert ctx.repo.comercio(TIENDA_A) is None

    # 2) Alta real en un comando (sin operadores todavía)
    assert cli_comercios.main(
        [
            "alta", "--entorno", "produccion", "--tienda", TIENDA_A, "--client-id", CLIENT_A,
            "--nombre", "Tienda Alfa", "--tope-acumulado", "80000", "--cobro", "1", "--emision", "1",
        ],
        repo=ctx.repo,
    ) == 0
    capsys.readouterr()

    # 3) El operador abre el panel -> 403 con código de solicitud, SIN token exchange
    intercambios = []
    ctx.intercambio = lambda *a: intercambios.append(a) or {"access_token": "no_debe_crearse"}
    tok_888 = token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="888001")
    st, resp = api("GET", "/api/estado", token=tok_888)
    assert st == 403 and resp["codigo"] == "operador_no_autorizado"
    assert resp.get("solicitud_codigo", "").startswith("OP-")
    assert resp["solicitud_codigo"] in resp["error"]
    assert intercambios == []

    # 4) Listar solicitudes pendientes por CLI y aprobar sin DevTools (con --codigo)
    assert cli_comercios.main(["solicitudes", "--entorno", "produccion", "--tienda", TIENDA_A], repo=ctx.repo) == 0
    out_sol = json.loads(capsys.readouterr().out)
    assert len(out_sol["solicitudes"]) == 1
    assert out_sol["solicitudes"][0]["codigo_solicitud"] == resp["solicitud_codigo"]

    # Sin código ni sub no se aprueba a nadie
    tok_999 = token_sesion(tienda=TIENDA_A, client_id=CLIENT_A, secreto=SECRET_A, sub="888002")
    st2, resp2 = api("GET", "/api/estado", token=tok_999)
    assert st2 == 403 and resp2["solicitud_codigo"] != resp["solicitud_codigo"]
    assert cli_comercios.main(["aprobar-operador", "--entorno", "produccion", "--tienda", TIENDA_A], repo=ctx.repo) == 2
    capsys.readouterr()

    # Aprobar al primero usando --codigo (sin DevTools)
    assert cli_comercios.main(
        ["aprobar-operador", "--entorno", "produccion", "--tienda", TIENDA_A, "--codigo", resp["solicitud_codigo"]],
        repo=ctx.repo,
    ) == 0
    capsys.readouterr()

    # 5) Ahora el operador aprobado entra con 200 OK y el segundo sigue bloqueado
    assert api("GET", "/api/estado", token=tok_888)[0] == 200
    assert api("GET", "/api/estado", token=tok_999)[0] == 403

    # 6) Revocar operador lo vuelve a bloquear; ni con una única solicitud se aprueba sin identificarla
    assert cli_comercios.main(["revocar-operador", "--entorno", "produccion", "--tienda", TIENDA_A, "--sub", "888001"], repo=ctx.repo) == 0
    assert api("GET", "/api/estado", token=tok_888)[0] == 403
    ctx.repo.eliminar_solicitud_operador(TIENDA_A, "888001")
    assert len(ctx.repo.solicitudes_operador(TIENDA_A)) == 1  # solo queda 888002
    assert cli_comercios.main(["aprobar-operador", "--entorno", "produccion", "--tienda", TIENDA_A], repo=ctx.repo) == 2
    assert api("GET", "/api/estado", token=tok_999)[0] == 403


def test_mcp_aws_y_puente_soportan_multiples_comercios_y_aislan_activos(ctx, monkeypatch):
    _activar_produccion_global(ctx, tiendas_autorizadas=(TIENDA,))
    _instalar_y_dar_alta(ctx, TIENDA_A, CLIENT_A, SECRET_A, operadores=("101",))
    _instalar_y_dar_alta(ctx, TIENDA_B, CLIENT_B, SECRET_B, operadores=("202",))
    cmod.dar_de_alta_comercio(ctx.repo, tienda="suspendida.myshopify.com", client_id="app-susp", estado="suspendido")

    almacen = AlmacenAws()
    assert almacen.verificar_tienda(TIENDA) == TIENDA
    assert almacen.verificar_tienda(TIENDA_A) == TIENDA_A
    assert almacen.verificar_tienda(TIENDA_B) == TIENDA_B
    with pytest.raises(TiendaNoAutorizada):
        almacen.verificar_tienda("suspendida.myshopify.com")
    with pytest.raises(TiendaNoAutorizada):
        almacen.verificar_tienda("no-registrada.myshopify.com")

    # Aislamiento de borradores y activos en AlmacenAws
    dis_a = dmod.normalizar_diseno({
        "nombre_visible": "Alfa", "plantilla": "orbita", "tipografia": "elegante",
        "paleta": list(dmod.PALETAS["ciruela"]),
    })
    almacen.guardar_borrador_lote(TIENDA_A, dis_a)
    assert almacen.borrador_lote(TIENDA_A)["nombre_visible"] == "Alfa"
    assert almacen.borrador_lote(TIENDA_B) is None
    act_a = almacen.guardar_activo_fondo(TIENDA_A, b"\x89PNG\r\n\x1a\n", "image/png", 10, 10)
    assert almacen.activo_de_tienda(TIENDA_A, act_a) is not None
    assert almacen.activo_de_tienda(TIENDA_B, act_a) is None

    # Puente loopback con múltiples tiendas (no se queda pegado solo a la primera)
    monkeypatch.setenv("TARJETITAS_ENTORNO", "staging")
    monkeypatch.setenv("STAGING_SOLO_LECTURA", "1")
    monkeypatch.setenv("TIENDAS_AUTORIZADAS", f"{TIENDA_A},{TIENDA_B}")
    monkeypatch.delenv("TARJETITAS_MCP_BRIDGE_TIENDA", raising=False)
    monkeypatch.delenv("TARJETITAS_MCP_BRIDGE_FILE", raising=False)
    monkeypatch.setenv("TARJETITAS_MCP_BRIDGE_TOKEN", "tok-multi-123")

    srv = crear_http_staging(modo="staging", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        monkeypatch.setenv("TARJETITAS_MCP_BACKEND_URL", f"http://127.0.0.1:{port}")
        monkeypatch.setenv("TARJETITAS_MCP_TIENDAS_AUTORIZADAS", f"{TIENDA_A},{TIENDA_B}")
        reiniciar_almacen_para_pruebas()
        srv_mcp = crear_servidor()
        dis_b = {
            "nombre_visible": "Beta", "plantilla": "jardin", "tipografia": "moderna",
            "paleta": list(dmod.PALETAS["petalo"]),
            "logo": {"presente": False, "activo_id": None, "base": "clara"},
            "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
            "dedicatoria": "Hola Beta",
        }
        r = herramienta(srv_mcp, "guardar_borrador")(TIENDA_B, dis_b)
        assert r["ok"] is True and r["borrador"]["nombre_visible"] == "Beta"

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", f"/api/mcp/borrador?tienda={TIENDA_B}", headers={"Authorization": "Bearer tok-multi-123"})
        resp_b = json.loads(conn.getresponse().read().decode("utf-8"))
        conn.request("GET", f"/api/mcp/borrador?tienda={TIENDA_A}", headers={"Authorization": "Bearer tok-multi-123"})
        resp_a = json.loads(conn.getresponse().read().decode("utf-8"))
        conn.close()
        assert resp_b["borrador"]["nombre_visible"] == "Beta"
        assert resp_a["borrador"] is None

        with pytest.raises(ToolError):
            herramienta(srv_mcp, "validar_diseno")(dis_b, "otra-ajena.myshopify.com")
    finally:
        srv.shutdown()
        srv.server_close()
        monkeypatch.delenv("TARJETITAS_MCP_BACKEND_URL", raising=False)
        monkeypatch.delenv("TARJETITAS_MCP_TIENDAS_AUTORIZADAS", raising=False)
        monkeypatch.delenv("TARJETITAS_MCP_BRIDGE_TOKEN", raising=False)
        reiniciar_almacen_para_pruebas()


def test_repetir_alta_no_reactiva_ni_cambia_interruptores(ctx):
    for repo in (ctx.repo, RepoMemoria()):
        cmod.dar_de_alta_comercio(
            repo, tienda=TIENDA_A, client_id=CLIENT_A, cobro_habilitado=True, emision_habilitada=True,
        )
        token = cmod.emitir_token_mcp(repo, tienda=TIENDA_A)
        cmod.configurar_comercio(repo, tienda=TIENDA_A, estado="suspendido")
        repetido = cmod.dar_de_alta_comercio(repo, tienda=TIENDA_A, client_id=CLIENT_A)
        assert repetido["estado"] == "suspendido"
        assert repetido["cobro_habilitado"] is True and repetido["emision_habilitada"] is True
        assert cmod.tienda_de_token_mcp(repo, token) is None  # suspendido
        cmod.configurar_comercio(repo, tienda=TIENDA_A, estado="activo")
        assert cmod.tienda_de_token_mcp(repo, token) == TIENDA_A


def test_cli_exige_entorno(ctx):
    assert cli_comercios.main(["listar"], repo=ctx.repo) == 2


def test_mcp_http_token_de_comercio_solo_ve_su_tienda(ctx, monkeypatch):
    """Recorre el ASGI real: el límite del token debe llegar hasta la herramienta."""
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    _activar_produccion_global(ctx)
    cmod.dar_de_alta_comercio(ctx.repo, tienda=TIENDA_A, client_id=CLIENT_A)
    cmod.dar_de_alta_comercio(ctx.repo, tienda=TIENDA_B, client_id=CLIENT_B)
    token_a = cmod.emitir_token_mcp(ctx.repo, tienda=TIENDA_A)
    monkeypatch.setenv("MCP_HTTP_TOKEN", "token-interno")
    monkeypatch.setenv("TARJETITAS_MCP_ALMACEN", "aws")

    def llamar(token: str, tienda: str) -> tuple[int, str]:
        reiniciar_almacen_para_pruebas()
        with TestClient(crear_aplicacion_mcp()) as cliente:
            r = cliente.post(
                "/mcp",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": "guardar_borrador",
                    "arguments": {"tienda": tienda, "diseno": {
                        "nombre_visible": "Prueba", "plantilla": "orbita", "tipografia": "elegante",
                        "paleta": list(dmod.PALETAS["ciruela"]),
                    }},
                }},
            )
        return r.status_code, r.text

    try:
        estado, texto = llamar(token_a, TIENDA_A)
        assert estado == 200 and '"isError":false' in texto.replace(" ", ""), texto
        estado, texto = llamar(token_a, TIENDA_B)
        assert estado == 200 and "solo da acceso" in texto, texto
        assert ctx.repo.mcp_borrador(TIENDA_B) is None
        estado, texto = llamar("token-interno", TIENDA_B)
        assert '"isError":false' in texto.replace(" ", ""), texto
        assert llamar(token_a + "0", TIENDA_A)[0] == 401
        cmod.revocar_token_mcp(ctx.repo, tienda=TIENDA_A)
        assert llamar(token_a, TIENDA_A)[0] == 401
    finally:
        reiniciar_almacen_para_pruebas()


def test_mcp_token_de_comercio_en_la_url_para_chatgpt(ctx, monkeypatch):
    """ChatGPT no manda encabezados: el token del comercio puede ir en ?token=."""
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    _activar_produccion_global(ctx)
    cmod.dar_de_alta_comercio(ctx.repo, tienda=TIENDA_A, client_id=CLIENT_A)
    cmod.dar_de_alta_comercio(ctx.repo, tienda=TIENDA_B, client_id=CLIENT_B)
    token_a = cmod.emitir_token_mcp(ctx.repo, tienda=TIENDA_A)
    monkeypatch.setenv("MCP_HTTP_TOKEN", "token-interno")
    monkeypatch.setenv("TARJETITAS_MCP_ALMACEN", "aws")

    def llamar(token: str | None, tienda: str, metodo: str = "tools/call") -> tuple[int, str]:
        reiniciar_almacen_para_pruebas()
        params = {"name": "guardar_borrador", "arguments": {"tienda": tienda, "diseno": {
            "nombre_visible": "Prueba", "plantilla": "orbita", "tipografia": "elegante",
            "paleta": list(dmod.PALETAS["ciruela"]),
        }}} if metodo == "tools/call" else {}
        with TestClient(crear_aplicacion_mcp()) as cliente:
            r = cliente.post(
                "/mcp",
                params={} if token is None else {"token": token},
                headers={"Accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": metodo, "params": params},
            )
        return r.status_code, r.text

    try:
        estado, texto = llamar(token_a, TIENDA_A, "tools/list")
        assert estado == 200 and "guardar_borrador" in texto, texto
        estado, texto = llamar(token_a, TIENDA_A)
        assert estado == 200 and '"isError":false' in texto.replace(" ", ""), texto
        assert ctx.repo.mcp_borrador(TIENDA_A) is not None
        # El token sigue limitado a su tienda.
        estado, texto = llamar(token_a, TIENDA_B)
        assert estado == 200 and "solo da acceso" in texto, texto
        assert ctx.repo.mcp_borrador(TIENDA_B) is None
        # Sin token, con token alterado o con el token interno en la URL: 401.
        assert llamar(None, TIENDA_A)[0] == 401
        assert llamar(token_a + "0", TIENDA_A)[0] == 401
        assert llamar("token-interno", TIENDA_B)[0] == 401
        cmod.revocar_token_mcp(ctx.repo, tienda=TIENDA_A)
        assert llamar(token_a, TIENDA_A)[0] == 401
    finally:
        reiniciar_almacen_para_pruebas()
