"""OAuth 2.1 + PKCE (S256) + Dynamic Client Registration (RFC 7591) para el MCP HTTP.

Permite que clientes MCP sin encabezados personalizados (Gemini Web/Mobile, Claude,
ChatGPT) se conecten con el flujo estándar: descubren el recurso (RFC 9728) y el
servidor de autorización (RFC 8414), registran un cliente público, autorizan en el
navegador pegando el token MCP del comercio (o el interno) y canjean el código con
PKCE por un access token Bearer.

Los clientes, códigos y tokens viven en la tabla única de DynamoDB (`contexto().repo`):
  OAUTH_CLIENT#<client_id>   SK=META  (sin ttl: registro persistente)
  OAUTH_CODE#<sha256(code)>  SK=META  ttl 5 min, un solo uso
  OAUTH_TOKEN#<sha256(tok)>  SK=META  tipo=access (24 h) | refresh (30 días), con ttl

`tienda` guarda el dominio del comercio autorizado o "" cuando se autorizó con el
token interno MCP_HTTP_TOKEN (acceso sin límite de tienda, igual que ese token).
Nunca se guarda un token ni un secreto de cliente en texto claro: solo su sha256.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import secrets
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlsplit, urlunsplit, unquote

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

from ..comercios import tienda_de_token_mcp
from ..handlers.comun import contexto

SCOPE = "mcp"
TTL_CODIGO_SEG = 5 * 60
TTL_ACCESS_SEG = 24 * 60 * 60
TTL_REFRESH_SEG = 30 * 24 * 60 * 60
METODOS_AUTH_CLIENTE = ("none", "client_secret_post", "client_secret_basic")

_VERIFIER_RE = re.compile(r"^[A-Za-z0-9\-._~]{43,128}$")


# --------------------------------------------------------------------------- base_url

def base_url(request: Request) -> str:
    """Origen público derivado de X-Forwarded-Proto + Host (execute-api o dominio propio)."""
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    if not proto:
        proto = request.url.scheme or "https"
    host = (request.headers.get("host") or "").strip() or request.url.netloc
    return f"{proto}://{host}".rstrip("/") if host else ""


def _sha256(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def _ahora() -> int:
    return int(time.time())


# --------------------------------------------------------------------------- almacén

def _repo():
    return contexto().repo


def _tabla(repo):
    return getattr(repo, "t", None)


def _memoria(repo) -> dict:
    """Respaldo en memoria para repos sin tabla DynamoDB (p. ej. RepoMemoria local)."""
    almacen = getattr(repo, "_oauth_items", None)
    if almacen is None:
        almacen = {}
        try:
            repo._oauth_items = almacen  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - repo sellado: usar dict del módulo
            almacen = _MEMORIA_MODULO
    return almacen


_MEMORIA_MODULO: dict = {}


def _limpio_item(item: dict) -> dict:
    salida = {}
    for k, v in item.items():
        if k in ("PK", "SK", "gsi1pk", "gsi1sk"):
            continue
        salida[k] = v
    return salida


def _guardar(repo, pk: str, campos: dict) -> None:
    item = {"PK": pk, "SK": "META", **campos}
    tabla = _tabla(repo)
    if tabla is not None:
        tabla.put_item(Item=item)
    else:
        _memoria(repo)[pk] = dict(item)


def _leer(repo, pk: str) -> dict | None:
    tabla = _tabla(repo)
    if tabla is not None:
        r = tabla.get_item(Key={"PK": pk, "SK": "META"}, ConsistentRead=True).get("Item")
        item = _limpio_item(r) if r else None
    else:
        crudo = _memoria(repo).get(pk)
        item = _limpio_item(crudo) if crudo else None
    if not item:
        return None
    ttl = item.get("ttl")
    if ttl is not None:
        try:
            if int(ttl) <= _ahora():
                _borrar(repo, pk)
                return None
        except (TypeError, ValueError):
            pass
    return item


def _borrar(repo, pk: str) -> None:
    tabla = _tabla(repo)
    if tabla is not None:
        tabla.delete_item(Key={"PK": pk, "SK": "META"})
    else:
        _memoria(repo).pop(pk, None)


def _pk_cliente(client_id: str) -> str:
    return f"OAUTH_CLIENT#{client_id}"


def _pk_codigo(code: str) -> str:
    return f"OAUTH_CODE#{_sha256(code)}"


def _pk_token(token: str) -> str:
    return f"OAUTH_TOKEN#{_sha256(token)}"


def _tienda_guardada(tienda: str | None) -> str:
    return tienda or ""


def _tienda_leida(item: dict) -> str | None:
    valor = str(item.get("tienda") or "").strip()
    return valor or None


def cliente_registrado(repo, client_id: str) -> dict | None:
    if not client_id:
        return None
    return _leer(repo, _pk_cliente(client_id))


def resolver_token_oauth(repo, token: str) -> tuple[bool, str | None]:
    """(válido, tienda) para un access token OAuth; (False, None) si no aplica.

    tienda=None con válido=True significa acceso interno (sin límite), igual que
    MCP_HTTP_TOKEN. Solo se aceptan items tipo=access no vencidos.
    """
    if not token:
        return False, None
    item = _leer(repo, _pk_token(token))
    if not item or item.get("tipo") != "access":
        return False, None
    return True, _tienda_leida(item)


# --------------------------------------------------------------------------- errores / params

def _error(codigo: str, descripcion: str, status: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": codigo, "error_description": descripcion},
        status_code=status,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


async def _parametros(request: Request) -> dict[str, str]:
    """Parámetros de un POST: JSON o application/x-www-form-urlencoded."""
    tipo = (request.headers.get("content-type") or "").lower()
    if "application/json" in tipo:
        try:
            datos = await request.json()
        except Exception:  # noqa: BLE001 - cuerpo no JSON: sin parámetros
            return {}
        if not isinstance(datos, dict):
            return {}
        return {str(k): str(v) for k, v in datos.items() if v is not None and not isinstance(v, (dict, list))}
    try:
        form = await request.form()
    except Exception:  # noqa: BLE001
        return {}
    return {str(k): str(v) for k, v in form.items() if isinstance(v, str)}


def _credenciales_cliente(request: Request, params: dict[str, str]) -> tuple[str, str, bool]:
    """(client_id, client_secret, vía Basic) desde Authorization Basic o el cuerpo."""
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("basic "):
        crudo = auth[6:].strip()
        try:
            texto = base64.b64decode(crudo + "=" * (-len(crudo) % 4)).decode("utf-8", "ignore")
        except Exception:  # noqa: BLE001
            texto = ""
        cid, _, sec = texto.partition(":")
        return unquote(cid).strip(), unquote(sec), True
    return (params.get("client_id") or "").strip(), (params.get("client_secret") or ""), False


def _autenticar_cliente(repo, client_id: str, client_secret: str) -> dict | JSONResponse:
    """Registro del cliente si las credenciales son válidas; si no, respuesta de error."""
    if not client_id:
        return _error("invalid_client", "Falta client_id.")
    cliente = cliente_registrado(repo, client_id)
    if not cliente:
        return _error("invalid_client", "Cliente no registrado.")
    metodo = str(cliente.get("token_endpoint_auth_method") or "none")
    if metodo != "none":
        esperado = str(cliente.get("client_secret_hash") or "")
        if not esperado or not secrets.compare_digest(_sha256(client_secret or ""), esperado):
            return _error("invalid_client", "Credenciales del cliente inválidas.", status=401)
    return cliente


# --------------------------------------------------------------------------- metadata

def _sin_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def recurso_protegido(request: Request):
    base = base_url(request)
    return _sin_cache(JSONResponse({
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [SCOPE],
    }))


async def servidor_autorizacion(request: Request):
    base = base_url(request)
    return _sin_cache(JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": list(METODOS_AUTH_CLIENTE),
        "scopes_supported": [SCOPE],
    }))


# --------------------------------------------------------------------------- registro (RFC 7591)

async def registrar(request: Request):
    try:
        cuerpo = await request.json()
    except Exception:  # noqa: BLE001
        cuerpo = {}
    if not isinstance(cuerpo, dict):
        return _error("invalid_request", "El cuerpo debe ser un objeto JSON.")

    redirect_uris = cuerpo.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list)
        or not redirect_uris
        or any(not isinstance(u, str) or not u.strip() for u in redirect_uris)
    ):
        return _error("invalid_redirect_uri", "redirect_uris debe ser una lista no vacía de URI absolutas.")
    limpias: list[str] = []
    for uri in redirect_uris:
        uri = uri.strip()
        parsed = urlparse(uri)
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.fragment:
            return _error("invalid_redirect_uri", f"redirect_uri inválida: {uri!r}.")
        if uri not in limpias:
            limpias.append(uri)

    metodo = str(cuerpo.get("token_endpoint_auth_method") or "none").strip()
    if metodo not in METODOS_AUTH_CLIENTE:
        return _error("invalid_request", f"token_endpoint_auth_method no soportado: {metodo!r}.")

    client_id = secrets.token_urlsafe(24)
    client_secret = ""
    secret_hash = ""
    if metodo != "none":
        client_secret = secrets.token_urlsafe(32)
        secret_hash = _sha256(client_secret)
    nombre = str(cuerpo.get("client_name") or "").strip()[:120]

    repo = _repo()
    _guardar(repo, _pk_cliente(client_id), {
        "client_id": client_id,
        "client_secret_hash": secret_hash,
        "client_name": nombre,
        "redirect_uris": limpias,
        "token_endpoint_auth_method": metodo,
        "scope": SCOPE,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "creado": _ahora(),
    })

    respuesta: dict = {
        "client_id": client_id,
        "redirect_uris": limpias,
        "token_endpoint_auth_method": metodo,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": SCOPE,
    }
    if nombre:
        respuesta["client_name"] = nombre
    if client_secret:
        respuesta["client_secret"] = client_secret
    return _sin_cache(JSONResponse(respuesta, status_code=201))


# --------------------------------------------------------------------------- autorización

def _validar_solicitud_autorizacion(repo, params: dict[str, str]) -> tuple[dict | None, JSONResponse | None]:
    response_type = (params.get("response_type") or "").strip()
    if not response_type:
        return None, _error("invalid_request", "Falta response_type.")
    if response_type != "code":
        return None, _error("unsupported_response_type", "Solo se admite response_type=code.")

    client_id = (params.get("client_id") or "").strip()
    if not client_id:
        return None, _error("invalid_request", "Falta client_id.")
    cliente = cliente_registrado(repo, client_id)
    if not cliente:
        return None, _error("invalid_client", "Cliente no registrado.")

    redirect_uri = (params.get("redirect_uri") or "").strip()
    if not redirect_uri:
        return None, _error("invalid_request", "Falta redirect_uri.")
    registradas = [str(u) for u in (cliente.get("redirect_uris") or [])]
    if redirect_uri not in registradas:
        return None, _error("invalid_redirect_uri", "redirect_uri no coincide con ninguna registrada.")

    challenge = (params.get("code_challenge") or "").strip()
    if not challenge:
        return None, _error("invalid_request", "Falta code_challenge (PKCE obligatorio).")
    metodo = (params.get("code_challenge_method") or "").strip()
    if metodo != "S256":
        return None, _error("invalid_request", "code_challenge_method debe ser S256.")

    scope = (params.get("scope") or SCOPE).strip()
    if scope and not set(scope.split()).issubset({SCOPE}):
        return None, _error("invalid_scope", f"Scope no admitido; usa {SCOPE!r}.")

    return {
        "client": cliente,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": params.get("state") or "",
        "scope": SCOPE,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }, None


def _pagina_autorizacion(datos: dict, error: str = "") -> HTMLResponse:
    def esc(valor: str) -> str:
        return html.escape(str(valor), quote=True)

    nombre_cliente = esc(str(datos.get("client_name") or "tu asistente"))
    ocultos = "".join(
        f'<input type="hidden" name="{esc(k)}" value="{esc(datos[k])}">'
        for k in ("response_type", "client_id", "redirect_uri", "scope", "state",
                  "code_challenge", "code_challenge_method")
        if datos.get(k)
    )
    aviso = f'<p class="error" role="alert">{esc(error)}</p>' if error else ""
    cuerpo = f"""<!doctype html>
<html lang="es-MX">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Autorizar CARDS402</title>
<style>
  body {{ margin:0; min-height:100vh; display:grid; place-items:center; background:#fff; color:#000;
         font-family:system-ui,-apple-system,"Segoe UI",sans-serif; }}
  main {{ width:min(92vw,26rem); border:2px solid #000; padding:2rem 1.5rem; }}
  h1 {{ font-size:1.35rem; margin:0 0 .5rem; letter-spacing:.02em; }}
  p {{ line-height:1.45; }}
  .error {{ border:1px solid #000; padding:.6rem .8rem; }}
  label {{ display:block; font-weight:600; margin:1rem 0 .35rem; }}
  input[type=password] {{ width:100%; box-sizing:border-box; padding:.65rem; border:1px solid #000;
                         font:inherit; background:#fff; color:#000; }}
  button {{ width:100%; margin-top:1.25rem; padding:.75rem; border:2px solid #000; background:#000;
           color:#fff; font:inherit; font-weight:700; cursor:pointer; }}
  button:focus-visible, input:focus-visible {{ outline:3px solid #000; outline-offset:2px; }}
  .nota {{ font-size:.85rem; }}
</style></head>
<body><main>
<h1>AUTORIZAR CARDS402</h1>
<p>{nombre_cliente} pide permiso para usar el MCP Diseñador de tarjetas con tu tienda.</p>
{aviso}
<form method="post" action="/oauth/authorize">
{ocultos}
<label for="token">Token MCP del comercio (o token interno)</label>
<input type="password" id="token" name="token" autocomplete="current-password" required>
<p class="nota">Pega el token que CARDS402 entregó a tu comercio. No se guarda en texto claro: solo genera un código de un solo uso para el asistente.</p>
<button type="submit">Autorizar CARDS402</button>
</form>
</main></body>
</html>"""
    return HTMLResponse(cuerpo, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


async def autorizar_get(request: Request):
    repo = _repo()
    # El formulario conserva los valores tal cual llegaron (para reenviarlos en el POST).
    crudos = {
        "response_type": request.query_params.get("response_type", ""),
        "client_id": request.query_params.get("client_id", ""),
        "redirect_uri": request.query_params.get("redirect_uri", ""),
        "scope": request.query_params.get("scope", ""),
        "state": request.query_params.get("state", ""),
        "code_challenge": request.query_params.get("code_challenge", ""),
        "code_challenge_method": request.query_params.get("code_challenge_method", ""),
    }
    datos, error = _validar_solicitud_autorizacion(repo, crudos)
    if error is not None:
        return error
    assert datos is not None
    datos = {**crudos, **datos, "client_name": (datos["client"].get("client_name") or "")}
    datos.setdefault("response_type", "code")
    return _pagina_autorizacion(datos)


async def autorizar_post(request: Request):
    repo = _repo()
    params = dict(request.query_params)
    params.update(await _parametros(request))
    datos, error = _validar_solicitud_autorizacion(repo, params)
    if error is not None:
        return error
    assert datos is not None

    token = ""
    for campo in ("token", "mcp_token", "access_token", "bearer_token"):
        token = (params.get(campo) or "").strip()
        if token:
            break

    tienda: str | None = None
    autorizado = False
    if token:
        limite = tienda_de_token_mcp(repo, token)
        if limite:
            tienda, autorizado = limite, True
        else:
            esperado = os.environ.get("MCP_HTTP_TOKEN", "").strip()
            if esperado and secrets.compare_digest(token.encode(), esperado.encode()):
                tienda, autorizado = None, True
    if not autorizado:
        vista = {
            **params,
            "client_name": datos["client"].get("client_name") or "",
        }
        resp = _pagina_autorizacion(vista, "Token inválido. Revisa el token MCP del comercio e inténtalo de nuevo.")
        resp.status_code = 401
        return resp

    code = secrets.token_urlsafe(32)
    ahora = _ahora()
    _guardar(repo, _pk_codigo(code), {
        "client_id": datos["client_id"],
        "redirect_uri": datos["redirect_uri"],
        "code_challenge": datos["code_challenge"],
        "code_challenge_method": "S256",
        "tienda": _tienda_guardada(tienda),
        "scope": SCOPE,
        "creado": ahora,
        "ttl": ahora + TTL_CODIGO_SEG,
    })

    parsed = urlsplit(datos["redirect_uri"])
    qs = dict(parse_qsl(parsed.query, keep_blank_values=True))
    qs["code"] = code
    if datos["state"]:
        qs["state"] = datos["state"]
    destino = urlunsplit(parsed._replace(query=urlencode(qs)))
    return RedirectResponse(destino, status_code=302, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- token / revoke

def _emitir_par(repo, *, client_id: str, tienda: str | None) -> dict:
    ahora = _ahora()
    access = secrets.token_urlsafe(32)
    refresh = secrets.token_urlsafe(32)
    _guardar(repo, _pk_token(access), {
        "tipo": "access",
        "client_id": client_id,
        "tienda": _tienda_guardada(tienda),
        "scope": SCOPE,
        "creado": ahora,
        "ttl": ahora + TTL_ACCESS_SEG,
    })
    _guardar(repo, _pk_token(refresh), {
        "tipo": "refresh",
        "client_id": client_id,
        "tienda": _tienda_guardada(tienda),
        "scope": SCOPE,
        "creado": ahora,
        "ttl": ahora + TTL_REFRESH_SEG,
    })
    return {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": TTL_ACCESS_SEG,
        "refresh_token": refresh,
        "scope": SCOPE,
    }


def _pkce_valido(verifier: str, challenge: str) -> bool:
    if not _VERIFIER_RE.match(verifier or ""):
        return False
    calculado = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return secrets.compare_digest(calculado, challenge or "")


async def token(request: Request):
    repo = _repo()
    params = await _parametros(request)
    grant_type = (params.get("grant_type") or "").strip()
    if grant_type not in ("authorization_code", "refresh_token"):
        return _error("unsupported_grant_type", "grant_type debe ser authorization_code o refresh_token.")

    client_id, client_secret, _via_basic = _credenciales_cliente(request, params)
    cliente: dict | None = None
    if client_id:
        autenticado = _autenticar_cliente(repo, client_id, client_secret)
        if isinstance(autenticado, JSONResponse):
            return autenticado
        cliente = autenticado

    if grant_type == "authorization_code":
        code = (params.get("code") or "").strip()
        if not code:
            return _error("invalid_request", "Falta code.")
        pk = _pk_codigo(code)
        registro = _leer(repo, pk)
        # Un solo uso: se consume al presentarlo, antes de verificar PKCE.
        _borrar(repo, pk)
        if not registro:
            return _error("invalid_grant", "Código inválido o vencido.")
        if client_id and client_id != str(registro.get("client_id") or ""):
            return _error("invalid_grant", "client_id no coincide con el código.")
        if not client_id:
            client_id = str(registro.get("client_id") or "")
            registrado = cliente_registrado(repo, client_id)
            if registrado and str(registrado.get("token_endpoint_auth_method") or "none") != "none":
                return _error("invalid_client", "Este cliente exige autenticación en el token endpoint.", status=401)
        redirect_uri = (params.get("redirect_uri") or "").strip()
        if not redirect_uri or redirect_uri != str(registro.get("redirect_uri") or ""):
            return _error("invalid_grant", "redirect_uri no coincide con la del código.")
        verifier = (params.get("code_verifier") or "").strip()
        if not verifier:
            return _error("invalid_request", "Falta code_verifier (PKCE obligatorio).")
        if str(registro.get("code_challenge_method") or "") != "S256" or not _pkce_valido(
            verifier, str(registro.get("code_challenge") or "")
        ):
            return _error("invalid_grant", "code_verifier inválido para el code_challenge (PKCE S256).")
        scope = (params.get("scope") or SCOPE).strip()
        if scope and not set(scope.split()).issubset({SCOPE}):
            return _error("invalid_scope", f"Scope no admitido; usa {SCOPE!r}.")
        datos = _emitir_par(repo, client_id=client_id, tienda=_tienda_leida(registro))
        return _sin_cache(JSONResponse(datos))

    # refresh_token: valida, rota el refresh y conserva tienda y cliente.
    refresh = (params.get("refresh_token") or "").strip()
    if not refresh:
        return _error("invalid_request", "Falta refresh_token.")
    pk = _pk_token(refresh)
    registro = _leer(repo, pk)
    if not registro or registro.get("tipo") != "refresh":
        return _error("invalid_grant", "refresh_token inválido o vencido.")
    dueno = str(registro.get("client_id") or "")
    if client_id and client_id != dueno:
        return _error("invalid_grant", "client_id no coincide con el refresh_token.")
    if cliente is None and client_id:
        return _error("invalid_client", "Cliente no registrado.")
    if cliente is None and dueno:
        registrado = cliente_registrado(repo, dueno)
        if registrado and str(registrado.get("token_endpoint_auth_method") or "none") != "none":
            return _error("invalid_client", "Este cliente exige autenticación en el token endpoint.", status=401)
    _borrar(repo, pk)  # rotación: el refresh presentado deja de servir
    datos = _emitir_par(repo, client_id=dueno or client_id, tienda=_tienda_leida(registro))
    return _sin_cache(JSONResponse(datos))


async def revocar(request: Request):
    repo = _repo()
    params = await _parametros(request)
    token_val = (params.get("token") or "").strip()
    if not token_val:
        return _error("invalid_request", "Falta token.")
    client_id, client_secret, _via_basic = _credenciales_cliente(request, params)
    if client_id or client_secret:
        autenticado = _autenticar_cliente(repo, client_id, client_secret)
        if isinstance(autenticado, JSONResponse):
            return autenticado
    _borrar(repo, _pk_token(token_val))
    return _sin_cache(JSONResponse({}, status_code=200))


# --------------------------------------------------------------------------- rutas

def rutas_oauth() -> list[Route]:
    return [
        Route("/.well-known/oauth-protected-resource", recurso_protegido, methods=["GET"]),
        Route("/.well-known/oauth-protected-resource/mcp", recurso_protegido, methods=["GET"]),
        Route("/.well-known/oauth-authorization-server", servidor_autorizacion, methods=["GET"]),
        Route("/oauth/register", registrar, methods=["POST"]),
        Route("/oauth/authorize", autorizar_get, methods=["GET"]),
        Route("/oauth/authorize", autorizar_post, methods=["POST"]),
        Route("/oauth/token", token, methods=["POST"]),
        Route("/oauth/revoke", revocar, methods=["POST"]),
    ]


def montar_rutas(app) -> None:
    existentes = {getattr(r, "path", None) for r in app.router.routes}
    for ruta in rutas_oauth():
        if ruta.path not in existentes:
            app.router.routes.append(ruta)
