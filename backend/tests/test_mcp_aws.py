"""MCP en AWS: borrador persistente en Repo y OAuth 2.1 + PKCE del MCP HTTP."""
from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

from tarjetitas import comercios as cmod
from tarjetitas import diseno as dmod
from tarjetitas.mcp_disenador.almacen import reiniciar_almacen_para_pruebas
from tests.conftest import TIENDA

TIENDA_A = "tienda-alfa.myshopify.com"
CLIENT_A = "app-alfa-111"
TIENDA_B = "tienda-beta.myshopify.com"
CLIENT_B = "app-beta-222"
REDIRECT_URI = "https://cliente.example/callback"


def test_repo_mcp_borrador_roundtrip(ctx):
    dis = dmod.normalizar_diseno({
        "nombre_visible": "Monetta",
        "plantilla": "jardin",
        "tipografia": "moderna",
        "paleta": list(dmod.PALETAS["petalo"]),
    })
    ctx.repo.guardar_mcp_borrador(TIENDA, dis)
    leido = ctx.repo.mcp_borrador(TIENDA)
    assert leido is not None
    assert leido["plantilla"] == "jardin"


# --------------------------------------------------------------------- OAuth (PKCE + DCR)

def _activar_produccion_global(ctx):
    ctx.cfg = replace(
        ctx.cfg,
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


def _preparar_oauth(ctx, monkeypatch):
    """Comercios A/B dados de alta y entorno del MCP HTTP listo para la app real."""
    _activar_produccion_global(ctx)
    cmod.dar_de_alta_comercio(ctx.repo, tienda=TIENDA_A, client_id=CLIENT_A)
    cmod.dar_de_alta_comercio(ctx.repo, tienda=TIENDA_B, client_id=CLIENT_B)
    token_comercio = cmod.emitir_token_mcp(ctx.repo, tienda=TIENDA_A)
    monkeypatch.setenv("MCP_HTTP_TOKEN", "token-interno")
    monkeypatch.setenv("TARJETITAS_MCP_ALMACEN", "aws")
    reiniciar_almacen_para_pruebas()
    return token_comercio


def _pkce():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _registrar(cliente, metodo="none"):
    r = cliente.post("/oauth/register", json={
        "client_name": "Cliente de prueba",
        "redirect_uris": [REDIRECT_URI],
        "token_endpoint_auth_method": metodo,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
    })
    assert r.status_code == 201, r.text
    return r.json()


def _codigo_autorizacion(cliente, client_id, challenge, token_pegar):
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "scope": "mcp",
        "state": "estado-123",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    r = cliente.get("/oauth/authorize", params=params)
    assert r.status_code == 200, r.text
    assert "Autorizar CARDS402" in r.text
    r = cliente.post("/oauth/authorize", data={**params, "token": token_pegar}, follow_redirects=False)
    assert r.status_code == 302, r.text
    qs = parse_qs(urlparse(r.headers["location"]).query)
    assert qs.get("state") == ["estado-123"]
    return qs["code"][0]


def _llamar_mcp(token, tienda):
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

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


def test_oauth_metadata_well_known(ctx, monkeypatch):
    _preparar_oauth(ctx, monkeypatch)
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    try:
        with TestClient(crear_aplicacion_mcp()) as cliente:
            for ruta in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
                r = cliente.get(ruta)
                assert r.status_code == 200, r.text
                datos = r.json()
                assert datos["resource"] == "http://testserver/mcp"
                assert datos["authorization_servers"] == ["http://testserver"]
                assert datos["bearer_methods_supported"] == ["header"]
                assert datos["scopes_supported"] == ["mcp"]

            r = cliente.get("/.well-known/oauth-authorization-server")
            assert r.status_code == 200, r.text
            datos = r.json()
            assert datos["issuer"] == "http://testserver"
            assert datos["authorization_endpoint"] == "http://testserver/oauth/authorize"
            assert datos["token_endpoint"] == "http://testserver/oauth/token"
            assert datos["registration_endpoint"] == "http://testserver/oauth/register"
            assert datos["revocation_endpoint"] == "http://testserver/oauth/revoke"
            assert datos["response_types_supported"] == ["code"]
            assert datos["grant_types_supported"] == ["authorization_code", "refresh_token"]
            assert datos["code_challenge_methods_supported"] == ["S256"]
            assert datos["token_endpoint_auth_methods_supported"] == [
                "none", "client_secret_post", "client_secret_basic",
            ]
            assert datos["scopes_supported"] == ["mcp"]
    finally:
        reiniciar_almacen_para_pruebas()


def test_mcp_get_405_inmediato_y_log_seguro(ctx, monkeypatch, capsys):
    _preparar_oauth(ctx, monkeypatch)
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    try:
        with TestClient(crear_aplicacion_mcp()) as cliente:
            # Sin token y con token: el GET /mcp se corta al instante (sin SSE colgado).
            for headers in ({}, {"Authorization": "Bearer token-interno"}):
                r = cliente.get("/mcp", headers=headers)
                assert r.status_code == 405, r.text
                assert r.headers["allow"] == "POST, DELETE"
                assert r.json() == {"error": "Method Not Allowed"}
        salida = capsys.readouterr().out
        assert "MCP GET /mcp -> 405" in salida
        # El log nunca incluye tokens ni headers.
        assert "token-interno" not in salida and "Bearer" not in salida
    finally:
        reiniciar_almacen_para_pruebas()


def test_mcp_sin_token_401_con_www_authenticate(ctx, monkeypatch):
    _preparar_oauth(ctx, monkeypatch)
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    try:
        with TestClient(crear_aplicacion_mcp()) as cliente:
            r = cliente.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
        assert r.status_code == 401, r.text
        assert r.headers["www-authenticate"] == (
            'Bearer resource_metadata="http://testserver/.well-known/oauth-protected-resource"'
        )
        assert _llamar_mcp("token-que-no-existe", TIENDA_A)[0] == 401
    finally:
        reiniciar_almacen_para_pruebas()


def test_oauth_flujo_completo_pkce_refresh_revoke(ctx, monkeypatch):
    token_comercio = _preparar_oauth(ctx, monkeypatch)
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    verifier, challenge = _pkce()
    try:
        with TestClient(crear_aplicacion_mcp()) as cliente:
            registro = _registrar(cliente)
            client_id = registro["client_id"]
            assert "client_secret" not in registro  # cliente público (none + PKCE)

            code = _codigo_autorizacion(cliente, client_id, challenge, token_comercio)

            r = cliente.post("/oauth/token", data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            })
            assert r.status_code == 200, r.text
            tokens = r.json()
            assert tokens["token_type"] == "Bearer"
            assert tokens["expires_in"] == 86400
            assert tokens["scope"] == "mcp"
            access, refresh = tokens["access_token"], tokens["refresh_token"]

            # El access token OAuth conserva el límite del comercio que autorizó.
            estado, texto = _llamar_mcp(access, TIENDA_A)
            assert estado == 200 and '"isError":false' in texto.replace(" ", ""), texto
            assert ctx.repo.mcp_borrador(TIENDA_A) is not None
            estado, texto = _llamar_mcp(access, TIENDA_B)
            assert estado == 200 and "solo da acceso" in texto, texto
            assert ctx.repo.mcp_borrador(TIENDA_B) is None

            # refresh_token rota: emite un par nuevo y el anterior ya no sirve.
            r = cliente.post("/oauth/token", data={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            })
            assert r.status_code == 200, r.text
            renovados = r.json()
            assert renovados["access_token"] != access
            assert renovados["refresh_token"] != refresh
            r = cliente.post("/oauth/token", data={
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": client_id,
            })
            assert r.status_code == 400, r.text

            # revoke elimina el access token nuevo: /mcp vuelve a responder 401.
            r = cliente.post("/oauth/revoke", data={"token": renovados["access_token"], "client_id": client_id})
            assert r.status_code == 200, r.text
            assert _llamar_mcp(renovados["access_token"], TIENDA_A)[0] == 401
    finally:
        reiniciar_almacen_para_pruebas()


def test_oauth_pkce_invalido_falla_con_400(ctx, monkeypatch):
    token_comercio = _preparar_oauth(ctx, monkeypatch)
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    verifier, challenge = _pkce()
    falso, _ = _pkce()
    try:
        with TestClient(crear_aplicacion_mcp()) as cliente:
            client_id = _registrar(cliente)["client_id"]
            code = _codigo_autorizacion(cliente, client_id, challenge, token_comercio)
            r = cliente.post("/oauth/token", data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": falso,
            })
            assert r.status_code == 400, r.text
            assert r.json()["error"] == "invalid_grant"
            # El código es de un solo uso: ni el verifier correcto lo rescata.
            r = cliente.post("/oauth/token", data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            })
            assert r.status_code == 400, r.text
    finally:
        reiniciar_almacen_para_pruebas()


def test_oauth_cliente_confidencial_y_validaciones(ctx, monkeypatch):
    _preparar_oauth(ctx, monkeypatch)
    from starlette.testclient import TestClient

    from tarjetitas.mcp_disenador.servidor_aws import crear_aplicacion_mcp

    verifier, challenge = _pkce()
    try:
        with TestClient(crear_aplicacion_mcp()) as cliente:
            registro = _registrar(cliente, metodo="client_secret_post")
            client_id, client_secret = registro["client_id"], registro["client_secret"]
            assert client_secret

            # redirect_uri no registrada y método plain: 400 antes de mostrar el formulario.
            base = {
                "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT_URI,
                "code_challenge": challenge, "code_challenge_method": "S256",
            }
            r = cliente.get("/oauth/authorize", params={**base, "redirect_uri": "https://otro.example/cb"})
            assert r.status_code == 400, r.text
            r = cliente.get("/oauth/authorize", params={**base, "code_challenge_method": "plain"})
            assert r.status_code == 400, r.text

            # Autorizando con el token interno: tienda=None (sin límite) en el access token.
            code = _codigo_autorizacion(cliente, client_id, challenge, "token-interno")
            r = cliente.post("/oauth/token", data={
                "grant_type": "authorization_code", "code": code, "client_id": client_id,
                "client_secret": "secreto-equivocado", "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            })
            assert r.status_code == 401, r.text

            code = _codigo_autorizacion(cliente, client_id, challenge, "token-interno")
            r = cliente.post("/oauth/token", data={
                "grant_type": "authorization_code", "code": code, "client_id": client_id,
                "client_secret": client_secret, "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            })
            assert r.status_code == 200, r.text
            access = r.json()["access_token"]
            estado, texto = _llamar_mcp(access, TIENDA_B)
            assert estado == 200 and '"isError":false' in texto.replace(" ", ""), texto
    finally:
        reiniciar_almacen_para_pruebas()
