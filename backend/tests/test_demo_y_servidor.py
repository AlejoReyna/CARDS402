"""Pruebas de integración del servidor local en loopback (/demo y modo staging) con red externa bloqueada."""
import http.client
import json
import socket
import threading

import pytest

from tarjetitas.servidor_local import crear_servidor


class _SoloLoopback:
    def __enter__(self):
        self._orig = socket.socket.connect

        def guarded(sock, addr):
            if isinstance(addr, tuple) and addr and str(addr[0]) not in ("127.0.0.1", "::1", "localhost"):
                raise RuntimeError(f"Red externa bloqueada en prueba de demo: {addr!r}")
            return self._orig(sock, addr)

        socket.socket.connect = guarded  # type: ignore[method-assign]
        return self

    def __exit__(self, *args):
        socket.socket.connect = self._orig  # type: ignore[method-assign]
        return False


def _req(port: int, metodo: str, ruta: str, cuerpo=None, cookie: str = "", headers: dict | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = dict(headers or {})
    if cookie:
        h["Cookie"] = cookie
    body = None
    if cuerpo is not None:
        h["Content-Type"] = "application/json"
        body = json.dumps(cuerpo).encode("utf-8")
    conn.request(metodo, ruta, body=body, headers=h)
    resp = conn.getresponse()
    raw = resp.read()
    set_cookie = resp.getheader("Set-Cookie") or ""
    conn.close()
    return resp.status, dict(resp.getheaders()), raw, set_cookie.split(";", 1)[0]


@pytest.fixture
def demo_server():
    srv = crear_servidor(modo="demo", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield port
    srv.shutdown()
    srv.server_close()


def test_demo_flujo_completo_fallo_recuperacion_idempotencia_y_regalo(demo_server):
    port = demo_server
    with _SoloLoopback():
        # 1. Página /demo sin CDN externo y con rótulo de simulación
        st, _, body, cookie1 = _req(port, "GET", "/demo")
        html_demo = body.decode("utf-8")
        assert st == 200 and cookie1.startswith("tt_demo_sid=")
        assert "Simulación · Sin cobros ni saldo real" in html_demo
        assert "jsdelivr" not in html_demo and "cdn.shopify.com" not in html_demo and "fonts.googleapis.com" not in html_demo

        # Assets locales
        for asset in ("/assets/tema.css", "/assets/textos.js", "/assets/panel.js"):
            sta, _, _, _ = _req(port, "GET", asset)
            assert sta == 200

        # 2. Activar escenario opcional "Falla una tarjeta"
        st, _, raw, _ = _req(port, "POST", "/demo/sim/fallo-tarjeta", {"activar": True}, cookie=cookie1)
        assert st == 200 and json.loads(raw)["fallo_tarjeta_2_activo"] is True

        # 3. Crear lote de 3 regalos ($100 -> $33.34, $33.33, $33.33; cargo CoDi $100, comisión $0) con idempotencia
        payload = {
            "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
            "destinatarios": [
                {"nombre": "Sofía", "whatsapp": "8112345678"},
                {"nombre": "Diego", "whatsapp": "5587654321"},
                {"nombre": "Valeria", "whatsapp": "3311223344"},
            ],
        }
        st1, _, r1, _ = _req(port, "POST", "/demo/api/lotes", payload, cookie=cookie1, headers={"Idempotency-Key": "k-demo-1"})
        st2, _, r2, _ = _req(port, "POST", "/demo/api/lotes", payload, cookie=cookie1, headers={"Idempotency-Key": "k-demo-1"})
        assert st1 == 201 and st2 == 200
        lote_id = json.loads(r1)["lote"]["lote_id"]
        assert lote_id == json.loads(r2)["lote"]["lote_id"]

        # 3b. Probar monto incorrecto antes de aprobar: no emite tarjetas y deja alerta
        st_m, _, raw_m, _ = _req(port, "POST", f"/demo/sim/monto-incorrecto/{lote_id}", {}, cookie=cookie1)
        malo = json.loads(raw_m)
        assert st_m == 200 and malo["resultado"] == "monto_incorrecto"
        assert malo["estado"] == "pendiente_pago" and malo["cobros_procesados"] == 0 and malo["tarjetas_shopify"] == 0

        # 4. Aprobar push CoDi (pasa por Standard Webhooks real) -> 2/3 fallo_parcial
        st, _, raw, _ = _req(port, "POST", f"/demo/sim/aprobar/{lote_id}", {}, cookie=cookie1)
        ap = json.loads(raw)
        assert st == 200 and ap["estado"] == "fallo_parcial" and ap["cobros_procesados"] == 1 and ap["tarjetas_shopify"] == 2
        assert ap["sim_meta"]["cobros_lote"] == 1 and ap["sim_meta"]["tarjetas_lote"] == 2

        # 5. Recuperar solo la tarjeta pendiente -> 3/3 emitido con el MISMO cobro
        st, _, _, _ = _req(port, "POST", f"/demo/api/lotes/{lote_id}/reintentar", {}, cookie=cookie1)
        assert st == 202
        st, _, raw_det, _ = _req(port, "GET", f"/demo/api/lotes/{lote_id}", cookie=cookie1)
        det = json.loads(raw_det)
        assert det["lote"]["estado"] == "emitido"
        assert [t["monto"] for t in det["tarjetas"]] == [3334, 3333, 3333]
        assert all(t["estado"] == "emitida" for t in det["tarjetas"])
        assert det["sim_meta"]["cobros_lote"] == 1 and det["sim_meta"]["tarjetas_lote"] == 3

        # 6. Repetir webhook -> duplicado, 1 cobro y 3 tarjetas distintas
        st, _, raw_rep, _ = _req(port, "POST", f"/demo/sim/repetir-webhook/{lote_id}", {}, cookie=cookie1)
        rep = json.loads(raw_rep)
        assert st == 200 and rep["resultado"] == "duplicado" and rep["cobros_procesados"] == 1 and rep["tarjetas_shopify"] == 3
        assert rep["sim_meta"]["duplicados_bloqueados"] == 1

        # 7. Vista móvil del regalo: GET enmascarado, POST revelar entrega código
        tok = det["tarjetas"][0]["entrega"]["token_tarjeta"]
        st_g, _, body_g, _ = _req(port, "GET", f"/demo/t/{tok}", cookie=cookie1)
        assert st_g == 200 and "Revelar código" in body_g.decode("utf-8") and "Simulación · Sin cobros ni saldo real" in body_g.decode("utf-8")
        st_r, _, body_r, _ = _req(port, "POST", f"/demo/t/{tok}/revelar", {}, cookie=cookie1)
        assert st_r == 200
        cod = json.loads(body_r)["codigo"]
        assert len(cod) == 16 and cod not in body_g.decode("utf-8")
        # El log técnico sanitizado nunca expone el código completo ni secretos
        log_dump = json.dumps(rep["sim_meta"]["eventos"])
        assert cod not in log_dump and "whsec_" not in log_dump and "shpat_" not in log_dump

        # 7b. Crear un 2º lote en la misma sesión y comprobar que los contadores por lote siguen siendo exactos (1 cobro, 3 tarjetas)
        st_l2, _, r_l2, _ = _req(port, "POST", "/demo/api/lotes", payload, cookie=cookie1, headers={"Idempotency-Key": "k-demo-lote2"})
        assert st_l2 == 201
        lid_segundo = json.loads(r_l2)["lote"]["lote_id"]
        st_ap2, _, raw_ap2, _ = _req(port, "POST", f"/demo/sim/aprobar/{lid_segundo}", {}, cookie=cookie1)
        ap2 = json.loads(raw_ap2)
        assert st_ap2 == 200 and ap2["sim_meta"]["cobros_lote"] == 1 and ap2["sim_meta"]["tarjetas_lote"] == 3

        # 7c. Personalización de marca en demo guarda color/nombre e ignora logo externo
        st_m2, _, raw_m2, _ = _req(port, "POST", "/demo/api/marca", {
            "nombre": "Panadería Sol", "color": "#1F6F50", "logo_url": "https://externo.ejemplo/img.png",
        }, cookie=cookie1)
        m2 = json.loads(raw_m2)
        assert st_m2 == 200 and m2["tienda"]["nombre"] == "Panadería Sol" and m2["tienda"]["color"] == "#1F6F50"
        assert m2["tienda"]["logo_url"] == ""

        # 8. Sesiones independientes: otro navegador NO ve el lote de cookie1
        _, _, _, cookie2 = _req(port, "GET", "/demo")
        assert cookie2 != cookie1
        st_ls2, _, raw_ls2, _ = _req(port, "GET", "/demo/api/lotes", cookie=cookie2)
        assert st_ls2 == 200 and json.loads(raw_ls2)["lotes"] == []

        # 9. Rechazo de cobro libera cupo y no emite tarjetas
        st_c, _, raw_c, _ = _req(port, "POST", "/demo/api/lotes", payload, cookie=cookie2, headers={"Idempotency-Key": "k-demo-2"})
        lid2 = json.loads(raw_c)["lote"]["lote_id"]
        st_rej, _, raw_rej, _ = _req(port, "POST", f"/demo/sim/rechazar/{lid2}", {}, cookie=cookie2)
        assert st_rej == 200 and json.loads(raw_rej)["estado"] == "rechazado"


def test_modo_staging_bloquea_demo_y_rutas_de_escritura(monkeypatch):
    monkeypatch.setenv("TARJETITAS_ENTORNO", "staging")
    monkeypatch.setenv("STAGING_SOLO_LECTURA", "1")
    monkeypatch.setenv("OPERACION_REAL_HABILITADA", "0")
    monkeypatch.setenv("TIENDAS_AUTORIZADAS", "monetta-staging.myshopify.com")
    srv = crear_servidor(modo="staging", host="127.0.0.1", port=0)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        st_salud, _, raw_s, _ = _req(port, "GET", "/api/salud")
        salud = json.loads(raw_s)
        assert st_salud == 200 and salud["entorno"] == "staging" and salud["staging_solo_lectura"] is True
        assert salud["demo_habilitado"] is False and salud["operacion_real_habilitada"] is False
        assert _req(port, "GET", "/demo")[0] == 404
        assert _req(port, "POST", "/api/lotes", {})[0] == 404
    finally:
        srv.shutdown()
        srv.server_close()


def test_demo_publica_lambda_persiste_en_dynamodb(ctx, monkeypatch):
    from tarjetitas.handlers import app as h_app
    from conftest import evento_http

    monkeypatch.setenv("DEMO_HABILITADO", "1")
    r_home = h_app.handler(evento_http("GET", "/demo"))
    assert r_home["statusCode"] == 200 and r_home.get("cookies")
    cookie_pair = r_home["cookies"][0].split(";", 1)[0]

    payload = {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678",
        "destinatarios": [
            {"nombre": "Ana", "whatsapp": "8112345678"},
            {"nombre": "Luis", "whatsapp": "5587654321"},
            {"nombre": "Sofía", "whatsapp": "3311223344"},
        ],
    }
    ev_lote = evento_http("POST", "/demo/api/lotes", payload, headers={"Idempotency-Key": "k-lambda-demo"})
    ev_lote["cookies"] = [cookie_pair]
    r_lote = h_app.handler(ev_lote)
    assert r_lote["statusCode"] == 201
    lid = json.loads(r_lote["body"])["lote"]["lote_id"]

    ev_ap = evento_http("POST", f"/demo/sim/aprobar/{lid}", {})
    ev_ap["cookies"] = [cookie_pair]
    r_ap = h_app.handler(ev_ap)
    assert r_ap["statusCode"] == 200 and json.loads(r_ap["body"])["estado"] == "emitido"

    ev_det = evento_http("GET", f"/demo/api/lotes/{lid}")
    ev_det["cookies"] = [cookie_pair]
    r_det = h_app.handler(ev_det)
    det = json.loads(r_det["body"])
    assert r_det["statusCode"] == 200 and len(det["tarjetas"]) == 3
    tok = det["tarjetas"][0]["entrega"]["token_tarjeta"]

    ev_rev = evento_http("POST", f"/demo/t/{tok}/revelar", {})
    ev_rev["cookies"] = [cookie_pair]
    r_rev = h_app.handler(ev_rev)
    assert r_rev["statusCode"] == 200 and len(json.loads(r_rev["body"])["codigo"]) == 16
