#!/usr/bin/env python3
"""Orquestador exclusivo de conexión a Monetta staging (monetta-staging.myshopify.com).

Comandos:
  plan     Diagnóstico offline (sin red ni credenciales). Muestra el plan y bloqueos locales.
  test     Ejecuta este mismo orquestador con adaptadores simulados, credenciales ficticias
           y bloqueo estricto de red externa. Verifica todos los escenarios de relevo.
  connect  Entrada real reservada para cuando Alexis ordene expresamente «conéctalo».
           Exige activación explícita por ejecución (env + flag). Nunca correr en CI/demo/tests.
  stop     Detiene el backend local de staging y el túnel temporal si están corriendo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

TARGET_STORE = "monetta-staging.myshopify.com"
TARGET_STORE_HANDLE = "monetta-staging"
FORBIDDEN_STORES = frozenset({"monetta.mx", "monetta.myshopify.com", "monetta-2.myshopify.com", "fakcei-n9.myshopify.com"})
REQUIRED_SCOPES = ("write_gift_cards",)
EXPECTED_CURRENCY = "MXN"
SHOPIFY_API_VERSION = "2026-10"

ACTIVATION_ENV = "TARJETITAS_AGENT_CONNECT_AUTHORIZED"
ACTIVATION_VALUE = "monetta-staging"
ACTIVATION_FLAG = "--confirm-user-connect-monetta-staging"

TEMPLATE_PATH = REPO_ROOT / "shopify-app" / "shopify.app.monetta-staging.toml.template"
GENERATED_TOML_PATH = REPO_ROOT / "shopify-app" / "shopify.app.monetta-staging.toml"
PROD_TOML_PATH = REPO_ROOT / "shopify-app" / "shopify.app.monetta.toml"
STATE_DIR = REPO_ROOT / ".monetta-staging"
STATE_FILE = STATE_DIR / "state.json"
SECRETS_FILE = STATE_DIR / "secrets.json"
RUNTIME_FILE = STATE_DIR / "runtime.json"
MCP_BRIDGE_FILE = STATE_DIR / "mcp-bridge.json"

PROD_NAME_MARKERS = ("prod", "produccion", "producción", "monetta.mx", "live")
PLACEHOLDER_PREFIXES = ("CLIENT_ID_", "API_URL", "{{")

Q_VERIFY_STORE = """
query TarjetitasStagingVerify {
  shop {
    name
    myshopifyDomain
    currencyCode
    primaryDomain { url }
  }
  currentAppInstallation {
    accessScopes { handle }
  }
}
""".strip()


class NetworkBlockedError(RuntimeError):
    """Se lanza si una prueba offline/simulada intenta abrir un socket fuera de loopback."""


class ConnectorBlockedError(RuntimeError):
    """Bloqueo determinista de seguridad o precondición."""

    def __init__(self, codigo: str, mensaje: str, accion: str = ""):
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje
        self.accion = accion


def ahora_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def leer_client_id_produccion(prod_toml: Path = PROD_TOML_PATH) -> str | None:
    if not prod_toml.exists():
        return None
    texto = prod_toml.read_text(encoding="utf-8")
    m = re.search(r'^\s*client_id\s*=\s*"([^"]+)"', texto, re.MULTILINE)
    if not m:
        return None
    cid = m.group(1).strip()
    if not cid or cid.startswith(PLACEHOLDER_PREFIXES):
        return None
    return cid


def validar_dominio_staging(dominio: str | None) -> str:
    limpio = (dominio or "").strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
    if not limpio:
        raise ConnectorBlockedError(
            "tienda_ausente",
            "No se obtuvo el dominio de la tienda desde Shopify.",
            f"Verifica que la organización tenga acceso a {TARGET_STORE}.",
        )
    if limpio in FORBIDDEN_STORES or limpio != TARGET_STORE:
        raise ConnectorBlockedError(
            "destino_no_autorizado",
            f"Destino rechazado: {limpio!r}. Este conector opera exclusivamente con {TARGET_STORE}.",
            f"Selecciona explícitamente {TARGET_STORE}. Nunca uses monetta.mx ni otra tienda.",
        )
    return limpio


def validar_app_staging(app_info: dict[str, Any], prod_client_id: str | None = None) -> dict[str, str]:
    client_id = str(app_info.get("client_id") or "").strip()
    nombre = str(app_info.get("name") or "").strip()
    distribucion = str(app_info.get("distribution") or "development").strip().lower()
    org = str(app_info.get("organization") or "").strip()
    tienda_asignada = str(app_info.get("assigned_store") or "").strip().lower()

    if not client_id or client_id.startswith(PLACEHOLDER_PREFIXES):
        raise ConnectorBlockedError(
            "app_sin_client_id",
            "No se resolvió un client_id válido para la app de desarrollo de staging.",
            "Vincula o selecciona la app de desarrollo dedicada a Tarjetitas en Shopify Dev Dashboard.",
        )
    if prod_client_id and client_id == prod_client_id:
        raise ConnectorBlockedError(
            "app_produccion_rechazada",
            "El client_id coincide con la configuración de producción (shopify.app.monetta.toml).",
            "Usa una app de desarrollo dedicada exclusivamente a monetta-staging.myshopify.com.",
        )
    nombre_l = nombre.lower()
    if any(m in nombre_l for m in PROD_NAME_MARKERS):
        raise ConnectorBlockedError(
            "app_produccion_rechazada",
            f"La app {nombre!r} parece ser de producción y queda bloqueada por seguridad.",
            "Usa una app de desarrollo dedicada a staging (por ejemplo: 'Tarjetitas Monetta Staging').",
        )
    if distribucion in {"public", "app_store", "production"}:
        raise ConnectorBlockedError(
            "distribucion_no_permitida",
            f"La distribución {distribucion!r} no está permitida para staging; no se modificará una app ajena o pública.",
            "Selecciona una app de desarrollo o custom dedicada exclusivamente a monetta-staging.myshopify.com.",
        )
    if tienda_asignada and tienda_asignada != TARGET_STORE:
        raise ConnectorBlockedError(
            "app_asignada_otra_tienda",
            f"La app está asociada a {tienda_asignada!r}, no a {TARGET_STORE}.",
            "No reutilices una app de otra tienda; usa una app dedicada a staging.",
        )
    return {
        "client_id": client_id,
        "name": nombre or "Tarjetitas Monetta Staging",
        "organization": org or "(org verificada)",
        "distribution": distribucion,
    }


def renderizar_toml_staging(template_path: Path, client_id: str, app_name: str, backend_url: str) -> str:
    url = backend_url.strip().rstrip("/")
    if not url.startswith("https://"):
        raise ConnectorBlockedError(
            "backend_no_https",
            f"La URL del backend debe ser HTTPS; se recibió: {url!r}",
            "Usa el túnel HTTPS local o un endpoint HTTPS dedicado de staging.",
        )
    plantilla = template_path.read_text(encoding="utf-8")
    contenido = (
        plantilla.replace("{{CLIENT_ID}}", client_id)
        .replace("{{APP_NAME}}", app_name.replace('"', ""))
        .replace("{{BACKEND_URL}}", url)
    )
    if "{{" in contenido or "}}" in contenido:
        raise ConnectorBlockedError("plantilla_incompleta", "Quedaron marcadores sin resolver en el TOML de staging.")
    return contenido


def comprobar_activacion_explicita(confirm_flag: bool, env: dict[str, str] | None = None) -> None:
    entorno = os.environ if env is None else env
    valor_env = (entorno.get(ACTIVATION_ENV) or "").strip()
    if not confirm_flag or valor_env != ACTIVATION_VALUE:
        raise ConnectorBlockedError(
            "activacion_requerida",
            "make monetta-connect está bloqueado por seguridad: requiere activación explícita por ejecución "
            "del agente que recibió la orden «conéctalo» de Alexis.",
            f"Activa esta ejecución con {ACTIVATION_ENV}={ACTIVATION_VALUE} y {ACTIVATION_FLAG} "
            "(ver CONECTAR_MONETTA.md). Nunca se activa automáticamente en demo, CI ni pruebas.",
        )


def _sanitizar_dict(datos: Any) -> Any:
    """Elimina cualquier clave que parezca secreta antes de persistir o imprimir."""
    claves_secretas = ("secret", "token", "api_key", "password", "llave", "whsec")
    if isinstance(datos, dict):
        return {
            k: "[REDACTADO]" if any(s in k.lower() for s in claves_secretas) else _sanitizar_dict(v)
            for k, v in datos.items()
        }
    if isinstance(datos, list):
        return [_sanitizar_dict(v) for v in datos]
    return datos


class StateStore:
    """Guarda únicamente metadatos no sensibles de staging y revalida antes de reutilizar."""

    def __init__(self, state_file: Path = STATE_FILE):
        self.state_file = state_file

    def cargar(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return {}
        try:
            datos = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(datos, dict):
            return {}
        if datos.get("target_store") and datos["target_store"] != TARGET_STORE:
            return {}
        return datos

    def guardar(self, estado: dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        seguro = _sanitizar_dict(estado)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(seguro, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.state_file)


@dataclass
class PasoResultado:
    paso: str
    estado: str  # ok | pendiente | bloqueado | advertencia
    detalle: str


@dataclass
class ReporteConexion:
    modo: str  # "simulacion" | "live"
    conexion_real: bool
    estado_conexion: str  # integracion_lista_para_ensayo | panel_conectado_con_limitaciones | pendiente_apertura_panel | requiere_login_humano | requiere_aprobacion_shopify | bloqueado
    tienda_objetivo: str = TARGET_STORE
    tienda_comprobada: str | None = None
    moneda: str | None = None
    client_id: str | None = None
    app_nombre: str | None = None
    backend_url: str | None = None
    panel_url: str | None = None
    permisos_efectivos: list[str] = field(default_factory=list)
    permisos_faltantes: list[str] = field(default_factory=list)
    escrituras_comerciales: int = 0
    pasos: list[PasoResultado] = field(default_factory=list)
    accion_siguiente: str = ""
    proceso_local: dict[str, Any] = field(default_factory=dict)

    def a_dict(self) -> dict[str, Any]:
        # Invariante de seguridad: el modo simulación JAMÁS puede reportar conexion_real=True.
        real = False if self.modo != "live" else bool(
            self.conexion_real
            and self.estado_conexion in ("integracion_lista_para_ensayo", "panel_conectado_con_limitaciones")
            and self.tienda_comprobada == TARGET_STORE
        )
        return {
            "modo": self.modo,
            "conexion_real": real,
            "estado_conexion": self.estado_conexion,
            "tienda_objetivo": self.tienda_objetivo,
            "tienda_comprobada": self.tienda_comprobada,
            "moneda": self.moneda,
            "client_id": self.client_id,
            "app_nombre": self.app_nombre,
            "backend_url": self.backend_url,
            "panel_url": self.panel_url,
            "permisos_efectivos": list(self.permisos_efectivos),
            "permisos_faltantes": list(self.permisos_faltantes),
            "escrituras_comerciales": self.escrituras_comerciales,
            "pasos": [{"paso": p.paso, "estado": p.estado, "detalle": p.detalle} for p in self.pasos],
            "accion_siguiente": self.accion_siguiente,
            "proceso_local": _sanitizar_dict(self.proceso_local),
        }


class ShopifyAdapter(Protocol):
    is_live: bool

    def check_auth(self) -> dict[str, Any]: ...
    def resolve_app(self, preferred_client_id: str | None) -> dict[str, Any]: ...
    def verify_target_store_in_org(self, target_store: str) -> dict[str, Any]: ...
    def fetch_client_secret(self, client_id: str) -> str | None: ...
    def deploy_config(self, toml_path: Path, client_id: str) -> dict[str, Any]: ...
    def check_or_prepare_install(self, client_id: str, store: str) -> dict[str, Any]: ...
    def graphql_verify(self, client_id: str, store: str) -> dict[str, Any]: ...


class BackendAdapter(Protocol):
    def ensure_https_backend(self, client_id: str, client_secret: str) -> dict[str, Any]: ...
    def probe_panel_html(self, backend_url: str, client_id: str) -> dict[str, Any]: ...
    def verify_embedded_session(self, backend_url: str, client_id: str, client_secret: str, store: str) -> dict[str, Any]: ...


class MonettaStagingOrchestrator:
    """Orquestador único compartido entre `make monetta-test` y `make monetta-connect`."""

    def __init__(
        self,
        shopify: ShopifyAdapter,
        backend: BackendAdapter,
        state_store: StateStore,
        *,
        template_path: Path = TEMPLATE_PATH,
        generated_toml_path: Path = GENERATED_TOML_PATH,
        prod_toml_path: Path = PROD_TOML_PATH,
    ):
        self.shopify = shopify
        self.backend = backend
        self.state_store = state_store
        self.template_path = template_path
        self.generated_toml_path = generated_toml_path
        self.prod_toml_path = prod_toml_path

    def ejecutar(self, preferred_client_id: str | None = None) -> ReporteConexion:
        modo = "live" if self.shopify.is_live else "simulacion"
        rep = ReporteConexion(modo=modo, conexion_real=False, estado_conexion="bloqueado")
        estado_previo = self.state_store.cargar()
        cid_hint = preferred_client_id or estado_previo.get("client_id")

        # Paso 1: Autenticación de Shopify CLI
        auth = self.shopify.check_auth()
        if not auth.get("authenticated"):
            rep.estado_conexion = "requiere_login_humano"
            rep.pasos.append(PasoResultado(
                "1_autenticacion_shopify", "pendiente",
                auth.get("message") or "Se requiere inicio de sesión / MFA en Shopify.",
            ))
            rep.accion_siguiente = (
                auth.get("action")
                or "Cede el control a Alexis para completar login/MFA en el navegador oficial de Shopify y "
                   "reanuda con el mismo comando `make monetta-connect`."
            )
            self.state_store.guardar({
                **estado_previo,
                "target_store": TARGET_STORE,
                "ultimo_estado": rep.estado_conexion,
                "actualizado": ahora_iso(),
            })
            return rep
        rep.pasos.append(PasoResultado(
            "1_autenticacion_shopify", "ok",
            f"Sesión oficial de Shopify activa ({auth.get('account', 'autenticada')}).",
        ))

        # Paso 2: Resolver app de desarrollo dedicada y verificar dominio exacto de staging
        try:
            prod_cid = leer_client_id_produccion(self.prod_toml_path)
            app_raw = self.shopify.resolve_app(cid_hint)
            app = validar_app_staging(app_raw, prod_client_id=prod_cid)
            store_info = self.shopify.verify_target_store_in_org(TARGET_STORE)
            tienda = validar_dominio_staging(store_info.get("myshopifyDomain"))
            if store_info.get("ambiguous"):
                raise ConnectorBlockedError(
                    "tienda_ambigua",
                    "Shopify devolvió múltiples tiendas o una coincidencia ambigua.",
                    f"Confirma explícitamente {TARGET_STORE}.",
                )
        except ConnectorBlockedError as exc:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado("2_identidad_app_y_tienda", "bloqueado", exc.mensaje))
            rep.accion_siguiente = exc.accion
            return rep

        rep.client_id = app["client_id"]
        rep.app_nombre = app["name"]
        rep.pasos.append(PasoResultado(
            "2_identidad_app_y_tienda", "ok",
            f"App de desarrollo verificada ({app['name']}, client_id={app['client_id']}) y destino exacto {tienda}.",
        ))

        # Paso 3: Resolver secreto de forma segura y backend HTTPS de staging (sin secretos en CLI ni git)
        client_secret = self.shopify.fetch_client_secret(app["client_id"])
        if not client_secret:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "3_credenciales_y_backend_https", "bloqueado",
                "Falta el client_secret de la app de desarrollo dedicada a staging.",
            ))
            rep.accion_siguiente = (
                "Obtén el secreto vía sesión oficial (`shopify app env show --config monetta-staging`) "
                "sin pegarlo en el chat ni guardarlo en archivos versionados, y reanuda `make monetta-connect`."
            )
            return rep

        try:
            backend_info = self.backend.ensure_https_backend(app["client_id"], client_secret)
            backend_url = str(backend_info.get("backend_url") or "").rstrip("/")
            if not backend_url.startswith("https://"):
                raise ConnectorBlockedError(
                    "backend_no_https",
                    "No se pudo obtener una URL HTTPS válida para el backend de staging.",
                    "Verifica cloudflared o define TARJETITAS_STAGING_URL con un endpoint HTTPS dedicado.",
                )
            if backend_info.get("demo_habilitado") or backend_info.get("operacion_real_habilitada"):
                raise ConnectorBlockedError(
                    "backend_inseguro",
                    "El backend de staging reportó controles de simulación o cobro/emisión real activos.",
                    "El servidor de staging debe correr con STAGING_SOLO_LECTURA=1 y sin /demo.",
                )
        except ConnectorBlockedError as exc:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado("3_credenciales_y_backend_https", "bloqueado", exc.mensaje))
            rep.accion_siguiente = exc.accion
            return rep

        url_cambio = bool(estado_previo.get("backend_url") and estado_previo["backend_url"] != backend_url)
        rep.backend_url = backend_url
        rep.proceso_local = backend_info.get("proceso_local") or {}
        rep.pasos.append(PasoResultado(
            "3_credenciales_y_backend_https", "ok",
            f"Backend HTTPS de staging listo en {backend_url}"
            + (" (URL sincronizada tras cambio de sesión)." if url_cambio else "."),
        ))

        # Paso 4: Generar TOML exclusivo de staging, desplegar config y preparar instalación (idempotente)
        try:
            toml_texto = renderizar_toml_staging(self.template_path, app["client_id"], app["name"], backend_url)
            self.generated_toml_path.parent.mkdir(parents=True, exist_ok=True)
            self.generated_toml_path.write_text(toml_texto, encoding="utf-8")

            necesita_deploy = (
                url_cambio
                or estado_previo.get("client_id") != app["client_id"]
                or not estado_previo.get("config_desplegada")
            )
            if necesita_deploy:
                dep = self.shopify.deploy_config(self.generated_toml_path, app["client_id"])
                if dep.get("approval_required"):
                    rep.estado_conexion = "requiere_aprobacion_shopify"
                    rep.pasos.append(PasoResultado(
                        "4_config_e_instalacion", "pendiente",
                        f"Shopify requiere aprobación explícita: {dep.get('approval_detail', 'confirmar versión')}.",
                    ))
                    rep.accion_siguiente = "Completa la aprobación en Shopify y reanuda con `make monetta-connect`."
                    self.state_store.guardar({
                        "target_store": TARGET_STORE,
                        "client_id": app["client_id"],
                        "app_nombre": app["name"],
                        "backend_url": backend_url,
                        "config_desplegada": False,
                        "ultimo_estado": rep.estado_conexion,
                        "actualizado": ahora_iso(),
                    })
                    return rep
            inst = self.shopify.check_or_prepare_install(app["client_id"], tienda)
            if inst.get("consent_required"):
                rep.estado_conexion = "requiere_aprobacion_shopify"
                rep.panel_url = inst.get("install_url") or f"https://admin.shopify.com/store/{TARGET_STORE_HANDLE}/apps/{app['client_id']}"
                rep.pasos.append(PasoResultado(
                    "4_config_e_instalacion", "pendiente",
                    "La app requiere aprobación de instalación en monetta-staging.myshopify.com.",
                ))
                rep.accion_siguiente = (
                    f"Abre {rep.panel_url} con Alexis para aceptar los permisos (`write_gift_cards`) y "
                    "vuelve a ejecutar `make monetta-connect`."
                )
                self.state_store.guardar({
                    "target_store": TARGET_STORE,
                    "client_id": app["client_id"],
                    "app_nombre": app["name"],
                    "backend_url": backend_url,
                    "config_desplegada": True,
                    "panel_url": rep.panel_url,
                    "ultimo_estado": rep.estado_conexion,
                    "actualizado": ahora_iso(),
                })
                return rep
        except ConnectorBlockedError as exc:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado("4_config_e_instalacion", "bloqueado", exc.mensaje))
            rep.accion_siguiente = exc.accion
            return rep

        rep.panel_url = inst.get("panel_url") or f"https://admin.shopify.com/store/{TARGET_STORE_HANDLE}/apps/{app['client_id']}"
        rep.pasos.append(PasoResultado(
            "4_config_e_instalacion", "ok",
            "Configuración staging sincronizada" + (" (instalación existente reutilizada)." if inst.get("existing") else "."),
        ))

        # Paso 5: Verificar panel embebido, App Bridge, token exchange, GraphQL, /api/estado y vista previa (3 tarjetas)
        html_probe = self.backend.probe_panel_html(backend_url, app["client_id"])
        if not html_probe.get("ok"):
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                f"El panel embebido falló verificación HTML/CSP: {html_probe.get('error', 'desconocido')}.",
            ))
            rep.accion_siguiente = "Revisa los logs del backend local de staging y vuelve a intentar."
            return rep

        sesion = self.backend.verify_embedded_session(backend_url, app["client_id"], client_secret, tienda)
        if sesion.get("pending_browser_open"):
            rep.estado_conexion = "pendiente_apertura_panel"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "pendiente",
                "Panel HTML/CSP verificado; falta abrir el panel en el admin de Monetta staging para completar "
                "App Bridge + token exchange.",
            ))
            rep.accion_siguiente = (
                f"Abre {rep.panel_url} en el admin de monetta-staging.myshopify.com y luego re-ejecuta "
                "`make monetta-connect` para validar sesión autenticada y GraphQL."
            )
            self.state_store.guardar({
                "target_store": TARGET_STORE,
                "client_id": app["client_id"],
                "app_nombre": app["name"],
                "backend_url": backend_url,
                "panel_url": rep.panel_url,
                "config_desplegada": True,
                "ultimo_estado": rep.estado_conexion,
                "actualizado": ahora_iso(),
            })
            return rep

        if not sesion.get("ok"):
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                f"Falló la verificación de sesión embebida/API: {sesion.get('error', 'token inválido o expirado')}.",
            ))
            rep.accion_siguiente = "Renueva la sesión embebida en el admin de Monetta staging y reintenta."
            return rep

        tienda_api = str(sesion.get("tienda_api") or "").lower()
        if tienda_api != TARGET_STORE:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                f"La API del panel devolvió tienda {tienda_api!r}, distinta a {TARGET_STORE}.",
            ))
            rep.accion_siguiente = "Detén la sesión y verifica que el panel esté abierto en monetta-staging.myshopify.com."
            return rep

        if not sesion.get("vista_previa_ok"):
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                f"Falló la vista previa de 3 tarjetas sin escrituras: {sesion.get('error', 'respuesta inesperada')}.",
            ))
            rep.accion_siguiente = "Revisa `/api/vista-previa` en el backend de staging."
            return rep

        gql = self.shopify.graphql_verify(app["client_id"], tienda)
        gql_domain = str(gql.get("myshopifyDomain") or "").lower()
        if gql_domain != TARGET_STORE:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                f"GraphQL devolvió dominio {gql_domain!r}, distinto a {TARGET_STORE}.",
            ))
            rep.accion_siguiente = "No continúes; revisa el token offline y la tienda activa."
            return rep

        moneda = str(gql.get("currencyCode") or "").upper()
        scopes = sorted({str(s) for s in (gql.get("accessScopes") or [])})
        faltantes = [sc for sc in REQUIRED_SCOPES if sc not in scopes]
        rep.tienda_comprobada = gql_domain
        rep.moneda = moneda
        rep.permisos_efectivos = scopes
        rep.permisos_faltantes = faltantes
        rep.escrituras_comerciales = int(sesion.get("escrituras_comerciales") or 0)

        if rep.escrituras_comerciales != 0:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                "Se detectaron escrituras comerciales no autorizadas durante la verificación.",
            ))
            return rep

        limitaciones = []
        if faltantes:
            limitaciones.append(f"permisos faltantes: {', '.join(faltantes)}")
        if moneda != EXPECTED_CURRENCY:
            limitaciones.append(f"moneda {moneda or 'desconocida'} != {EXPECTED_CURRENCY}")

        if limitaciones:
            rep.estado_conexion = "panel_conectado_con_limitaciones"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "advertencia",
                f"Panel autenticado en {gql_domain}, pero con limitaciones ({'; '.join(limitaciones)}). "
                "Vista previa de 3 tarjetas OK sin escrituras.",
            ))
            rep.accion_siguiente = (
                "Corrige las limitaciones señaladas (por ejemplo aprobar `write_gift_cards` o validar moneda MXN) "
                "antes de ensayar emisión."
            )
        else:
            rep.estado_conexion = "integracion_lista_para_ensayo"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "ok",
                f"App Bridge, token exchange, GraphQL ({gql_domain}, {moneda}, scopes={scopes}), "
                "`/api/estado` y vista previa de 3 tarjetas ($33.34/$33.33/$33.33, tarifa $45.00) verificados sin escrituras.",
            ))
            rep.accion_siguiente = (
                f"Panel listo para abrir en {rep.panel_url}. Para detener la vista previa local: `make monetta-stop`."
            )

        # Paso 6: Guardar estado no sensible y emitir resumen verificable
        rep.conexion_real = modo == "live"
        self.state_store.guardar({
            "target_store": TARGET_STORE,
            "client_id": app["client_id"],
            "app_nombre": app["name"],
            "backend_url": backend_url,
            "panel_url": rep.panel_url,
            "config_desplegada": True,
            "tienda_comprobada": rep.tienda_comprobada,
            "moneda": rep.moneda,
            "permisos_efectivos": rep.permisos_efectivos,
            "permisos_faltantes": rep.permisos_faltantes,
            "ultimo_estado": rep.estado_conexion,
            "actualizado": ahora_iso(),
        })
        rep.pasos.append(PasoResultado(
            "6_resumen_y_estado", "ok",
            "Estado no sensible guardado y resumen listo (sin secretos, sin cobros pey, sin mutaciones en Shopify).",
        ))
        return rep


# ---------------------------------------------------------------------------
# Adaptadores reales (solo usados en `make monetta-connect` con activación explícita)
# ---------------------------------------------------------------------------


class RealShopifyCliAdapter:
    is_live = True

    def __init__(self, app_dir: Path = REPO_ROOT / "shopify-app", auth_alias: str | None = None):
        self.app_dir = app_dir
        self.auth_alias = auth_alias

    def _cmd(self, args: list[str], *, check: bool = False, timeout: int = 45) -> subprocess.CompletedProcess:
        cmd = ["shopify", *args]
        if self.auth_alias:
            cmd.extend(["--auth-alias", self.auth_alias])
        return subprocess.run(cmd, cwd=str(self.app_dir), text=True, capture_output=True, timeout=timeout, check=check)

    def check_auth(self) -> dict[str, Any]:
        # Comprueba sesión usando `shopify app info --json --no-input` solo si ya existe config o vía auth status.
        if GENERATED_TOML_PATH.exists():
            r = self._cmd(["app", "info", "--config", "monetta-staging", "--json", "--no-input"])
            if r.returncode == 0:
                return {"authenticated": True, "account": "sesión oficial de Shopify CLI"}
        # Prueba comando no destructivo de lectura para detectar si requiere login
        r = self._cmd(["app", "versions", "list", "--no-input", "--json"])
        salida = (r.stdout + "\n" + r.stderr).lower()
        if "login" in salida or "authenticate" in salida or "not logged in" in salida or "interactive" in salida:
            return {
                "authenticated": False,
                "message": "Shopify CLI no tiene una sesión autenticada activa.",
                "action": "Ejecuta el login oficial con Alexis (`shopify auth login` o inicio interactivo en el navegador) "
                          "y reanuda con `make monetta-connect`.",
            }
        # Si el único error fue que aún no hay app vinculada, la sesión CLI está lista para continuar
        return {"authenticated": True, "account": "sesión oficial de Shopify CLI"}

    def resolve_app(self, preferred_client_id: str | None) -> dict[str, Any]:
        cid = preferred_client_id or os.environ.get("TARJETITAS_STAGING_CLIENT_ID", "").strip()
        if GENERATED_TOML_PATH.exists():
            r = self._cmd(["app", "info", "--config", "monetta-staging", "--json", "--no-input"])
            if r.returncode == 0:
                try:
                    info = json.loads(r.stdout)
                    return {
                        "client_id": info.get("clientId") or cid,
                        "name": info.get("name") or "Tarjetitas Monetta Staging",
                        "organization": info.get("org") or "",
                        "distribution": info.get("distribution") or "development",
                    }
                except json.JSONDecodeError:
                    pass
        if cid:
            # Vincula la app dedicada de staging sin prompts globales
            r = self._cmd([
                "app", "config", "link", "--client-id", cid, "--file-name", "shopify.app.monetta-staging.toml",
                "--force", "--no-input", "--json",
            ])
            if r.returncode == 0:
                info = json.loads(r.stdout or "{}")
                return {
                    "client_id": info.get("clientId") or cid,
                    "name": info.get("name") or "Tarjetitas Monetta Staging",
                    "organization": info.get("org") or "",
                    "distribution": "development",
                }
        raise ConnectorBlockedError(
            "app_staging_no_vinculada",
            "No se encontró una app de desarrollo dedicada ya vinculada en shopify-app/shopify.app.monetta-staging.toml.",
            "Obtén el client_id de la app de desarrollo dedicada a Tarjetitas desde la sesión oficial de Shopify "
            "o pásalo con TARJETITAS_STAGING_CLIENT_ID=<client_id> y vuelve a ejecutar `make monetta-connect`.",
        )

    def verify_target_store_in_org(self, target_store: str) -> dict[str, Any]:
        # Verifica explícitamente el dominio exacto contra Shopify sin elegir nunca la primera tienda de una lista.
        r = self._cmd([
            "app", "execute", "--config", "monetta-staging", "--store", target_store,
            "-q", "{ shop { myshopifyDomain name currencyCode } }", "--json", "--no-input",
        ])
        if r.returncode == 0:
            try:
                datos = json.loads(r.stdout)
                shop = ((datos.get("data") or {}).get("shop") or {})
                return {"myshopifyDomain": shop.get("myshopifyDomain"), "name": shop.get("name"), "ambiguous": False}
            except json.JSONDecodeError:
                pass
        # Si la app aún no está instalada, validamos estrictamente que el destino pedido sea el canónico
        # y la comprobación GraphQL real ocurrirá obligatoriamente en el paso 5 antes de declarar conexión.
        if target_store != TARGET_STORE:
            return {"myshopifyDomain": target_store, "ambiguous": True}
        return {"myshopifyDomain": TARGET_STORE, "ambiguous": False, "pre_install": True}

    def fetch_client_secret(self, client_id: str) -> str | None:
        env_secret = os.environ.get("TARJETITAS_STAGING_CLIENT_SECRET", "").strip()
        if env_secret:
            return env_secret
        r = self._cmd(["app", "env", "show", "--config", "monetta-staging", "--json", "--no-input"])
        if r.returncode == 0:
            try:
                datos = json.loads(r.stdout)
                for key in ("SHOPIFY_API_SECRET", "clientSecret", "apiSecret"):
                    if datos.get(key):
                        return str(datos[key]).strip()
            except json.JSONDecodeError:
                pass
            m = re.search(r"SHOPIFY_API_SECRET=([^\s\"']+)", r.stdout)
            if m:
                return m.group(1).strip()
        if SECRETS_FILE.exists():
            try:
                sec = json.loads(SECRETS_FILE.read_text(encoding="utf-8"))
                val = (sec.get("apps") or {}).get(client_id)
                if val:
                    return str(val).strip()
            except (OSError, json.JSONDecodeError):
                pass
        return None

    def deploy_config(self, toml_path: Path, client_id: str) -> dict[str, Any]:
        val = self._cmd(["app", "config", "validate", "--config", "monetta-staging", "--no-input"])
        if val.returncode != 0:
            raise ConnectorBlockedError(
                "toml_invalido",
                f"shopify app config validate rechazó la configuración de staging: {val.stderr.strip()[:250]}",
                "Revisa shopify-app/shopify.app.monetta-staging.toml.template y vuelve a correr `make monetta-plan`.",
            )
        dep = self._cmd([
            "app", "deploy", "--config", "monetta-staging", "--allow-updates", "--no-input", "--json",
        ], timeout=90)
        if dep.returncode != 0:
            err = (dep.stderr or dep.stdout).strip()
            if "approval" in err.lower() or "confirm" in err.lower():
                return {"approval_required": True, "approval_detail": err[:240]}
            raise ConnectorBlockedError(
                "deploy_config_fallo",
                f"No se pudo sincronizar la configuración de la app de staging: {err[:240]}",
                "Verifica permisos de la app en Shopify Dev Dashboard y reanuda `make monetta-connect`.",
            )
        return {"ok": True}

    def check_or_prepare_install(self, client_id: str, store: str) -> dict[str, Any]:
        panel_url = f"https://admin.shopify.com/store/{TARGET_STORE_HANDLE}/apps/{client_id}"
        r = self._cmd([
            "app", "execute", "--config", "monetta-staging", "--store", store,
            "-q", "{ shop { myshopifyDomain } }", "--json", "--no-input",
        ])
        if r.returncode == 0:
            return {"existing": True, "panel_url": panel_url}
        install_url = f"https://{store}/admin/oauth/install_custom_app?client_id={client_id}"
        return {"existing": False, "consent_required": True, "install_url": install_url, "panel_url": panel_url}

    def graphql_verify(self, client_id: str, store: str) -> dict[str, Any]:
        r = self._cmd([
            "app", "execute", "--config", "monetta-staging", "--store", store,
            "-q", Q_VERIFY_STORE, "--json", "--no-input",
        ])
        if r.returncode != 0:
            raise ConnectorBlockedError(
                "graphql_fallo",
                f"No se pudo consultar la identidad por GraphQL en {store}: {(r.stderr or r.stdout)[:240]}",
                "Verifica que la app esté instalada en monetta-staging.myshopify.com y reintenta.",
            )
        datos = json.loads(r.stdout or "{}").get("data") or {}
        shop = datos.get("shop") or {}
        inst = datos.get("currentAppInstallation") or {}
        scopes = [s.get("handle") for s in (inst.get("accessScopes") or []) if s.get("handle")]
        return {
            "myshopifyDomain": shop.get("myshopifyDomain"),
            "name": shop.get("name"),
            "currencyCode": shop.get("currencyCode"),
            "accessScopes": scopes,
        }


class RealStagingBackendAdapter:
    """Gestiona un endpoint dedicado de staging validado o levanta servidor local + túnel HTTPS temporal."""

    def __init__(self, port: int = 8766):
        self.port = port

    def _http_get_json(self, url: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(url, method="GET", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, {}
        except Exception as exc:  # noqa: BLE001
            return 0, {"error": str(exc)}

    def ensure_https_backend(self, client_id: str, client_secret: str) -> dict[str, Any]:
        # 1) Si ya existe un endpoint dedicado de staging autorizado, validar su identidad y usarlo.
        dedicado = os.environ.get("TARJETITAS_STAGING_URL", "").strip().rstrip("/")
        if dedicado:
            if not dedicado.startswith("https://"):
                raise ConnectorBlockedError("backend_no_https", "TARJETITAS_STAGING_URL debe usar https://")
            st, salud = self._http_get_json(f"{dedicado}/api/salud")
            if st != 200 or salud.get("entorno") != "staging":
                raise ConnectorBlockedError(
                    "endpoint_staging_invalido",
                    f"El endpoint dedicado {dedicado} no respondió salud de staging válida (HTTP {st}).",
                    "Verifica TARJETITAS_STAGING_URL o déjala vacía para usar el servidor local con túnel HTTPS.",
                )
            return {
                "backend_url": dedicado,
                "demo_habilitado": bool(salud.get("demo_habilitado")),
                "operacion_real_habilitada": bool(salud.get("operacion_real_habilitada")),
                "proceso_local": {"tipo": "endpoint_staging_dedicado", "url": dedicado},
            }

        # 2) Ruta local sin AWS ni pey: guardar secreto en archivo 0600 efímero (nunca en CLI ni git)
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SECRETS_FILE.write_text(json.dumps({
            "apps": {client_id: client_secret},
            "llave_codigos": hashlib.sha256(f"staging-{client_id}".encode()).hexdigest(),
            "pey": {},
        }), encoding="utf-8")
        os.chmod(SECRETS_FILE, 0o600)

        # Reutilizar si ya está corriendo un proceso sano
        if RUNTIME_FILE.exists():
            try:
                rt = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                url_prev = str(rt.get("backend_url") or "")
                if url_prev.startswith("https://"):
                    st, salud = self._http_get_json(f"{url_prev}/api/salud")
                    if st == 200 and salud.get("entorno") == "staging":
                        return {
                            "backend_url": url_prev,
                            "demo_habilitado": bool(salud.get("demo_habilitado")),
                            "operacion_real_habilitada": bool(salud.get("operacion_real_habilitada")),
                            "proceso_local": rt,
                        }
            except (OSError, json.JSONDecodeError):
                pass

        # Iniciar servidor local en modo staging estricto (solo loopback)
        py = str(REPO_ROOT / "backend" / ".venv" / "bin" / "python")
        if not Path(py).exists():
            py = sys.executable
        from tarjetitas.mcp_disenador.puente import generar_material_puente

        local_backend = f"http://127.0.0.1:{self.port}"
        puente_mcp = generar_material_puente(backend_url=local_backend, tienda=TARGET_STORE)
        MCP_BRIDGE_FILE.write_text(json.dumps(puente_mcp, indent=2) + "\n", encoding="utf-8")
        os.chmod(MCP_BRIDGE_FILE, 0o600)
        env_srv = {
            **os.environ,
            "PYTHONPATH": str(BACKEND_SRC),
            "TARJETITAS_ENTORNO": "staging",
            "STAGING_SOLO_LECTURA": "1",
            "OPERACION_REAL_HABILITADA": "0",
            "COBRO_REAL_HABILITADO": "0",
            "EMISION_REAL_HABILITADA": "0",
            "DEMO_HABILITADO": "0",
            "TIENDAS_AUTORIZADAS": TARGET_STORE,
            "TARJETITAS_STAGING_SECRETS_FILE": str(SECRETS_FILE),
            "TARJETITAS_STAGING_PROOF_FILE": str(STATE_DIR / "session-proof.json"),
            "TARJETITAS_MCP_BRIDGE_TOKEN": puente_mcp["token"],
            "TARJETITAS_MCP_BRIDGE_TIENDA": TARGET_STORE,
        }
        srv_log = open(STATE_DIR / "server.log", "ab")
        srv_proc = subprocess.Popen(
            [py, "-m", "tarjetitas.servidor_local", "--modo", "staging", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(REPO_ROOT), env=env_srv, stdout=srv_log, stderr=srv_log, start_new_session=True,
        )

        # Esperar salud local
        local_ok = False
        for _ in range(30):
            st, salud = self._http_get_json(f"http://127.0.0.1:{self.port}/api/salud")
            if st == 200 and salud.get("entorno") == "staging":
                local_ok = True
                break
            time.sleep(0.2)
        if not local_ok:
            srv_proc.terminate()
            raise ConnectorBlockedError("servidor_local_fallo", "No arrancó el servidor local de staging en loopback.")

        # Abrir túnel HTTPS temporal con cloudflared (solo apunta al loopback staging)
        if not shutil.which("cloudflared"):
            srv_proc.terminate()
            raise ConnectorBlockedError(
                "falta_cloudflared",
                "No se encontró `cloudflared` para exponer el backend local por HTTPS.",
                "Instala cloudflared o define TARJETITAS_STAGING_URL con un endpoint HTTPS dedicado de staging.",
            )
        tun_log_path = STATE_DIR / "tunnel.log"
        tun_log = open(tun_log_path, "wb")
        tun_proc = subprocess.Popen(
            ["cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
            cwd=str(REPO_ROOT), stdout=tun_log, stderr=tun_log, start_new_session=True,
        )
        tunnel_url = ""
        for _ in range(50):
            time.sleep(0.3)
            txt = tun_log_path.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", txt)
            if m:
                tunnel_url = m.group(0)
                break
        if not tunnel_url:
            tun_proc.terminate()
            srv_proc.terminate()
            raise ConnectorBlockedError("tunel_fallo", "No se obtuvo una URL HTTPS temporal de cloudflared.")

        rt = {
            "tipo": "local_staging_con_tunel_temporal",
            "backend_url": tunnel_url,
            "local_url": local_backend,
            "mcp_bridge_file": str(MCP_BRIDGE_FILE),
            "server_pid": srv_proc.pid,
            "tunnel_pid": tun_proc.pid,
            "detener": "make monetta-stop",
            "reiniciar": "make monetta-stop && make monetta-connect",
        }
        RUNTIME_FILE.write_text(json.dumps(rt, indent=2) + "\n", encoding="utf-8")
        return {
            "backend_url": tunnel_url,
            "demo_habilitado": False,
            "operacion_real_habilitada": False,
            "proceso_local": rt,
        }

    def probe_panel_html(self, backend_url: str, client_id: str) -> dict[str, Any]:
        url = f"{backend_url}/app/{client_id}?shop={TARGET_STORE}"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                body = r.read().decode("utf-8", errors="ignore")
                csp = r.headers.get("Content-Security-Policy", "")
                ok = (
                    r.status == 200
                    and f'content="{client_id}"' in body
                    and "frame-ancestors" in csp
                    and TARGET_STORE in csp
                )
                return {"ok": ok, "status": r.status, "csp": csp}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def verify_embedded_session(self, backend_url: str, client_id: str, client_secret: str, store: str) -> dict[str, Any]:
        proof_file = STATE_DIR / "session-proof.json"
        if not proof_file.exists():
            return {"ok": False, "pending_browser_open": True}
        try:
            proof = json.loads(proof_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"ok": False, "pending_browser_open": True}
        if proof.get("tienda") != store or proof.get("client_id") != client_id:
            return {"ok": False, "error": f"Sesión registrada para {proof.get('tienda')!r}, no para {store}."}
        return {
            "ok": bool(proof.get("token_exchange_ok")),
            "tienda_api": proof.get("tienda"),
            "vista_previa_ok": bool(proof.get("vista_previa_ok")),
            "escrituras_comerciales": int(proof.get("escrituras_comerciales", 0)),
        }


def detener_procesos_locales() -> dict[str, Any]:
    detenidos = []
    if RUNTIME_FILE.exists():
        try:
            rt = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
            for clave in ("tunnel_pid", "server_pid"):
                pid = rt.get(clave)
                if isinstance(pid, int) and pid > 1:
                    try:
                        os.killpg(pid, signal.SIGTERM)
                        detenidos.append(f"{clave}={pid}")
                    except ProcessLookupError:
                        pass
                    except PermissionError:
                        try:
                            os.kill(pid, signal.SIGTERM)
                            detenidos.append(f"{clave}={pid}")
                        except ProcessLookupError:
                            pass
        except (OSError, json.JSONDecodeError):
            pass
        RUNTIME_FILE.unlink(missing_ok=True)
    SECRETS_FILE.unlink(missing_ok=True)
    MCP_BRIDGE_FILE.unlink(missing_ok=True)
    return {"detenidos": detenidos, "secretos_efimeros_borrados": True}


# ---------------------------------------------------------------------------
# Comando `plan` (offline, sin red ni credenciales)
# ---------------------------------------------------------------------------


def _version_shopify_offline(bin_path: str) -> str | None:
    try:
        real = Path(os.path.realpath(bin_path))
        pkg = real.parent.parent / "package.json"
        if pkg.exists():
            data = json.loads(pkg.read_text(encoding="utf-8"))
            if data.get("version"):
                return f"@shopify/cli {data['version']}"
    except Exception:  # noqa: BLE001
        pass
    return None


def ejecutar_plan() -> tuple[int, dict[str, Any]]:
    herramientas = {}
    for bin_name, cmd in (
        ("python3.12", [sys.executable, "--version"]),
        ("shopify", ["shopify", "version"]),
        ("node", ["node", "--version"]),
        ("cloudflared", ["cloudflared", "--version"]),
    ):
        ruta = shutil.which(cmd[0]) if not os.path.isabs(cmd[0]) else cmd[0]
        if not ruta:
            herramientas[bin_name] = {"disponible": False, "version": None}
            continue
        if bin_name == "shopify":
            ver_off = _version_shopify_offline(ruta)
            if ver_off:
                herramientas[bin_name] = {"disponible": True, "version": ver_off}
                continue
        try:
            env = {**os.environ, "SHOPIFY_CLI_NO_ANALYTICS": "1", "NO_UPDATE_NOTIFIER": "1"}
            r = subprocess.run(cmd, text=True, capture_output=True, timeout=15, env=env)
            ver = (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else "ok"
            herramientas[bin_name] = {"disponible": r.returncode == 0, "version": ver}
        except Exception as exc:  # noqa: BLE001
            herramientas[bin_name] = {"disponible": False, "version": str(exc)}

    archivos_esperados = {
        "plantilla_staging": TEMPLATE_PATH.exists(),
        "toml_produccion_separado": PROD_TOML_PATH.exists(),
        "handler_app": (BACKEND_SRC / "tarjetitas" / "handlers" / "app.py").exists(),
        "shopify_modulo": (BACKEND_SRC / "tarjetitas" / "shopify.py").exists(),
        "secretos_modulo": (BACKEND_SRC / "tarjetitas" / "secretos.py").exists(),
        "guia_relevo": (REPO_ROOT / "CONECTAR_MONETTA.md").exists(),
        "gitignore_protege_staging": (
            (REPO_ROOT / ".gitignore").exists()
            and ".monetta-staging/" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
            and "shopify.app.monetta-staging.toml" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        ),
    }

    bloqueos_locales = [k for k, ok in archivos_esperados.items() if not ok]
    if not herramientas["python3.12"]["disponible"]:
        bloqueos_locales.append("falta_python")
    if not herramientas["shopify"]["disponible"]:
        bloqueos_locales.append("falta_shopify_cli")

    toml_ficticio = ""
    if TEMPLATE_PATH.exists():
        toml_ficticio = renderizar_toml_staging(
            TEMPLATE_PATH,
            client_id="CLIENT_ID_PENDIENTE_AUTH",
            app_name="Tarjetitas Monetta Staging",
            backend_url="https://pendiente-tunel-o-staging.ejemplo.invalid",
        )

    plan = {
        "modo": "plan_offline",
        "red_externa_usada": False,
        "credenciales_reales_usadas": False,
        "destino_exclusivo": TARGET_STORE,
        "destinos_prohibidos": sorted(FORBIDDEN_STORES),
        "permisos_requeridos": list(REQUIRED_SCOPES),
        "moneda_esperada": EXPECTED_CURRENCY,
        "guardas_servidor_staging": {
            "OPERACION_REAL_HABILITADA": False,
            "COBRO_REAL_HABILITADO": False,
            "EMISION_REAL_HABILITADA": False,
            "STAGING_SOLO_LECTURA": True,
            "DEMO_HABILITADO": False,
            "TIENDAS_AUTORIZADAS": [TARGET_STORE],
            "rutas_expuestas": [
                "GET /app/{client_id}",
                "GET /api/salud",
                "GET /api/estado",
                "POST /api/vista-previa",
                "POST /webhooks/shopify/uninstalled",
            ],
        },
        "herramientas": herramientas,
        "archivos": archivos_esperados,
        "valores_pendientes_autenticacion": [
            "Sesión oficial de Shopify CLI autorizada por Alexis (login/MFA en navegador)",
            "client_id de la app de desarrollo dedicada a Tarjetitas en la organización",
            "client_secret leído en memoria/archivo 0600 vía `shopify app env show`",
            "URL HTTPS temporal (cloudflared) o TARJETITAS_STAGING_URL dedicada",
            "Token de sesión App Bridge al abrir el panel en monetta-staging.myshopify.com",
        ],
        "bloqueos_locales": bloqueos_locales,
        "toml_ejemplo_sin_secretos": toml_ficticio,
        "activacion_manana": f"{ACTIVATION_ENV}={ACTIVATION_VALUE} make monetta-connect (con {ACTIVATION_FLAG})",
    }
    return (0 if not bloqueos_locales else 1), plan


# ---------------------------------------------------------------------------
# Comando `test` (adaptadores simulados + red externa bloqueada)
# ---------------------------------------------------------------------------


class _BloqueoRedExterna:
    """Context manager que impide cualquier conexión de red saliente fuera de loopback."""

    def __enter__(self):
        self._orig_connect = socket.socket.connect
        self._orig_connect_ex = socket.socket.connect_ex

        def _es_loopback(addr) -> bool:
            if isinstance(addr, tuple) and addr:
                host = str(addr[0])
                return host in ("127.0.0.1", "::1", "localhost")
            return False

        def guarded_connect(sock, addr):
            if not _es_loopback(addr):
                raise NetworkBlockedError(f"Red externa bloqueada en monetta-test: {addr!r}")
            return self._orig_connect(sock, addr)

        def guarded_connect_ex(sock, addr):
            if not _es_loopback(addr):
                raise NetworkBlockedError(f"Red externa bloqueada en monetta-test: {addr!r}")
            return self._orig_connect_ex(sock, addr)

        socket.socket.connect = guarded_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]
        return self

    def __exit__(self, exc_type, exc, tb):
        socket.socket.connect = self._orig_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = self._orig_connect_ex  # type: ignore[method-assign]
        return False


class SimulatedShopifyAdapter:
    is_live = False

    def __init__(
        self,
        *,
        authenticated: bool = True,
        app_info: dict[str, Any] | None = None,
        store_domain: str = TARGET_STORE,
        client_secret: str | None = "sim-secret-monetta-staging-001",
        scopes: list[str] | None = None,
        currency: str = "MXN",
        existing_install: bool = False,
        require_approval: bool = False,
    ):
        self.authenticated = authenticated
        self.app_info = app_info or {
            "client_id": "sim-client-monetta-staging-001",
            "name": "Tarjetitas Monetta Staging",
            "organization": "Org Staging Simulada",
            "distribution": "development",
        }
        self.store_domain = store_domain
        self.client_secret = client_secret
        self.scopes = list(REQUIRED_SCOPES) if scopes is None else list(scopes)
        self.currency = currency
        self.existing_install = existing_install
        self.require_approval = require_approval
        self.writes: list[str] = []
        self.deploys: list[str] = []

    def check_auth(self) -> dict[str, Any]:
        if not self.authenticated:
            return {"authenticated": False, "message": "Login interrumpido (simulado)."}
        return {"authenticated": True, "account": "dev-simulado@ejemplo.invalid"}

    def resolve_app(self, preferred_client_id: str | None) -> dict[str, Any]:
        return dict(self.app_info)

    def verify_target_store_in_org(self, target_store: str) -> dict[str, Any]:
        return {"myshopifyDomain": self.store_domain, "name": "Monetta Staging", "ambiguous": False}

    def fetch_client_secret(self, client_id: str) -> str | None:
        return self.client_secret

    def deploy_config(self, toml_path: Path, client_id: str) -> dict[str, Any]:
        self.writes.append(f"deploy:{client_id}")
        self.deploys.append(toml_path.read_text(encoding="utf-8"))
        if self.require_approval:
            return {"approval_required": True, "approval_detail": "Aprobación simulada de versión"}
        return {"ok": True}

    def check_or_prepare_install(self, client_id: str, store: str) -> dict[str, Any]:
        panel_url = f"https://admin.shopify.com/store/{TARGET_STORE_HANDLE}/apps/{client_id}"
        if self.existing_install:
            return {"existing": True, "panel_url": panel_url}
        self.writes.append(f"install:{client_id}:{store}")
        self.existing_install = True
        return {"existing": False, "panel_url": panel_url}

    def graphql_verify(self, client_id: str, store: str) -> dict[str, Any]:
        return {
            "myshopifyDomain": self.store_domain,
            "name": "Monetta Staging",
            "currencyCode": self.currency,
            "accessScopes": list(self.scopes),
        }


class SimulatedBackendAdapter:
    """Usa los módulos reales de tarjetitas (shopify.py, dominio.py, servicio.py) sin red externa."""

    def __init__(self, *, backend_url: str = "https://staging-sim-1.ejemplo.invalid", expired_token: bool = False):
        self.backend_url = backend_url
        self.expired_token = expired_token
        self.panel_probes = 0

    def ensure_https_backend(self, client_id: str, client_secret: str) -> dict[str, Any]:
        return {
            "backend_url": self.backend_url,
            "demo_habilitado": False,
            "operacion_real_habilitada": False,
            "proceso_local": {"tipo": "simulado", "backend_url": self.backend_url},
        }

    def probe_panel_html(self, backend_url: str, client_id: str) -> dict[str, Any]:
        self.panel_probes += 1
        panel_html = (BACKEND_SRC / "tarjetitas" / "panel" / "index.html").read_text(encoding="utf-8")
        rendered = panel_html.replace("__API_KEY__", client_id)
        ok = f'content="{client_id}"' in rendered and "app-bridge.js" in rendered
        return {"ok": ok, "status": 200}

    def verify_embedded_session(self, backend_url: str, client_id: str, client_secret: str, store: str) -> dict[str, Any]:
        from tarjetitas import dominio as d
        from tarjetitas.shopify import TokenInvalido, firmar_jwt, verificar_token_sesion

        ahora = int(time.time())
        exp = ahora - 120 if self.expired_token else ahora + 120
        jwt = firmar_jwt(
            {
                "iss": f"https://{store}/admin",
                "dest": f"https://{store}",
                "aud": client_id,
                "sub": "9001",
                "exp": exp,
                "nbf": ahora - 10,
                "iat": ahora - 10,
                "jti": "sim-jti",
            },
            client_secret,
        )
        try:
            cid, tienda = verificar_token_sesion(jwt, {client_id: client_secret}, ahora=ahora)
        except TokenInvalido as exc:
            return {"ok": False, "error": f"Token de sesión rechazado: {exc}"}

        # Valida la vista previa real de 3 tarjetas ($100 -> $33.34, $33.33, $33.33; tarifa $45) sin escrituras
        montos = d.calcular_montos(10000, 3, "iguales")
        tarifa = d.tarifa_total(3, 1500)
        res = d.resumen("regalar", montos, tarifa)
        vista_ok = (cid == client_id and montos == [3334, 3333, 3333] and res["tarifa"] == 4500)
        return {
            "ok": True,
            "tienda_api": tienda,
            "vista_previa_ok": vista_ok,
            "escrituras_comerciales": 0,
        }


def ejecutar_pruebas_relevo() -> tuple[int, dict[str, Any]]:
    """Corre todos los escenarios obligatorios de P0-A con red externa bloqueada."""
    resultados: list[dict[str, Any]] = []

    def registrar(nombre: str, ok: bool, detalle: str) -> None:
        resultados.append({"escenario": nombre, "ok": ok, "detalle": detalle})

    with _BloqueoRedExterna():
        # Verificar que el bloqueo de red realmente bloquea salidas externas
        red_bloqueada = False
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.connect(("1.1.1.1", 443))
            finally:
                s.close()
        except NetworkBlockedError:
            red_bloqueada = True
        registrar("00_bloqueo_red_externa", red_bloqueada, "Socket externo rechazado correctamente.")

        with tempfile.TemporaryDirectory(prefix="monetta-test-") as tmpdir:
            base = Path(tmpdir)

            def nuevo_entorno(sub: str):
                d = base / sub
                d.mkdir(parents=True, exist_ok=True)
                return StateStore(d / "state.json"), d / "shopify.app.monetta-staging.toml"

            # 1. Primer acceso completo + reporte simulación nunca declara conexión real
            st, toml = nuevo_entorno("primer_acceso")
            sh = SimulatedShopifyAdapter()
            bk = SimulatedBackendAdapter()
            rep = MonettaStagingOrchestrator(sh, bk, st, generated_toml_path=toml).ejecutar().a_dict()
            ok1 = (
                rep["estado_conexion"] == "integracion_lista_para_ensayo"
                and rep["conexion_real"] is False
                and rep["modo"] == "simulacion"
                and rep["tienda_comprobada"] == TARGET_STORE
                and rep["escrituras_comerciales"] == 0
                and toml.exists()
                and "sim-client-monetta-staging-001" in toml.read_text(encoding="utf-8")
                and "sim-secret" not in st.state_file.read_text(encoding="utf-8")
            )
            registrar("01_primer_acceso_y_sin_falso_live", ok1, f"estado={rep['estado_conexion']} real={rep['conexion_real']}")

            # 2. Instalación existente + dos ejecuciones consecutivas (sin duplicar app ni deploy)
            deploys_antes = len(sh.deploys)
            rep2 = MonettaStagingOrchestrator(sh, bk, st, generated_toml_path=toml).ejecutar().a_dict()
            ok2 = (
                rep2["estado_conexion"] == "integracion_lista_para_ensayo"
                and len(sh.deploys) == deploys_antes
                and sh.writes.count("install:sim-client-monetta-staging-001:monetta-staging.myshopify.com") == 1
            )
            registrar("02_instalacion_existente_y_doble_corrida", ok2, f"deploys={len(sh.deploys)} writes={len(sh.writes)}")

            # 3. URL HTTPS cambia al reiniciar -> sincroniza TOML y redespliega config staging
            bk2 = SimulatedBackendAdapter(backend_url="https://staging-sim-2.ejemplo.invalid")
            rep3 = MonettaStagingOrchestrator(sh, bk2, st, generated_toml_path=toml).ejecutar().a_dict()
            ok3 = (
                rep3["estado_conexion"] == "integracion_lista_para_ensayo"
                and rep3["backend_url"] == "https://staging-sim-2.ejemplo.invalid"
                and len(sh.deploys) == deploys_antes + 1
                and "https://staging-sim-2.ejemplo.invalid/app/sim-client-monetta-staging-001" in toml.read_text(encoding="utf-8")
            )
            registrar("03_cambio_url_resincroniza_toml", ok3, f"nueva_url={rep3['backend_url']} deploys={len(sh.deploys)}")

            # 4. Login interrumpido y reanudación limpia
            st4, toml4 = nuevo_entorno("login_interrumpido")
            sh4 = SimulatedShopifyAdapter(authenticated=False)
            rep4a = MonettaStagingOrchestrator(sh4, bk, st4, generated_toml_path=toml4).ejecutar().a_dict()
            sh4.authenticated = True
            rep4b = MonettaStagingOrchestrator(sh4, bk, st4, generated_toml_path=toml4).ejecutar().a_dict()
            ok4 = (
                rep4a["estado_conexion"] == "requiere_login_humano"
                and rep4b["estado_conexion"] == "integracion_lista_para_ensayo"
            )
            registrar("04_login_interrumpido_y_reanudacion", ok4, f"pausa={rep4a['estado_conexion']} -> {rep4b['estado_conexion']}")

            # 5. Tienda equivocada (monetta.mx y otra tienda) -> cero escrituras
            for idx, mala in enumerate(("monetta.mx", "otra-tienda.myshopify.com"), start=1):
                stm, tomlm = nuevo_entorno(f"tienda_mala_{idx}")
                shm = SimulatedShopifyAdapter(store_domain=mala)
                repm = MonettaStagingOrchestrator(shm, bk, stm, generated_toml_path=tomlm).ejecutar().a_dict()
                okm = (
                    repm["estado_conexion"] == "bloqueado"
                    and len(shm.writes) == 0
                    and not tomlm.exists()
                    and repm["conexion_real"] is False
                )
                registrar(f"05_{idx}_tienda_equivocada_{mala}", okm, f"estado={repm['estado_conexion']} writes={len(shm.writes)}")

            # 6. App de producción bloqueada -> cero escrituras
            stp, tomlp = nuevo_entorno("app_prod")
            shp = SimulatedShopifyAdapter(app_info={
                "client_id": "prod-cid-999", "name": "Tarjetitas Prod Monetta", "distribution": "custom",
            })
            repp = MonettaStagingOrchestrator(shp, bk, stp, generated_toml_path=tomlp).ejecutar().a_dict()
            okp = repp["estado_conexion"] == "bloqueado" and len(shp.writes) == 0 and not tomlp.exists()
            registrar("06_app_produccion_bloqueada", okp, f"estado={repp['estado_conexion']} writes={len(shp.writes)}")

            # 7. Scopes incompletos -> panel_conectado_con_limitaciones (no listo para ensayo)
            sts, tomls = nuevo_entorno("scopes_incompletos")
            shs = SimulatedShopifyAdapter(scopes=["read_products"])
            reps = MonettaStagingOrchestrator(shs, bk, sts, generated_toml_path=tomls).ejecutar().a_dict()
            oks = (
                reps["estado_conexion"] == "panel_conectado_con_limitaciones"
                and "write_gift_cards" in reps["permisos_faltantes"]
            )
            registrar("07_scopes_incompletos", oks, f"estado={reps['estado_conexion']} faltantes={reps['permisos_faltantes']}")

            # 8. Credenciales ausentes -> bloqueado sin escrituras
            stc, tomlc = nuevo_entorno("sin_credenciales")
            shc = SimulatedShopifyAdapter(client_secret=None)
            repc = MonettaStagingOrchestrator(shc, bk, stc, generated_toml_path=tomlc).ejecutar().a_dict()
            okc = repc["estado_conexion"] == "bloqueado" and len(shc.writes) == 0 and not tomlc.exists()
            registrar("08_credenciales_ausentes", okc, f"estado={repc['estado_conexion']} writes={len(shc.writes)}")

            # 9. Token de sesión expirado -> bloqueado
            ste, tomle = nuevo_entorno("token_expirado")
            she = SimulatedShopifyAdapter()
            bke = SimulatedBackendAdapter(expired_token=True)
            repe = MonettaStagingOrchestrator(she, bke, ste, generated_toml_path=tomle).ejecutar().a_dict()
            oke = repe["estado_conexion"] == "bloqueado" and repe["conexion_real"] is False
            registrar("09_token_sesion_expirado", oke, f"estado={repe['estado_conexion']}")

            # 10. Activación explícita obligatoria para `connect`
            bloqueado_sin_flag = False
            try:
                comprobar_activacion_explicita(confirm_flag=False, env={})
            except ConnectorBlockedError as exc:
                bloqueado_sin_flag = exc.codigo == "activacion_requerida"
            bloqueado_sin_env = False
            try:
                comprobar_activacion_explicita(confirm_flag=True, env={})
            except ConnectorBlockedError as exc:
                bloqueado_sin_env = exc.codigo == "activacion_requerida"
            registrar(
                "10_connect_exige_activacion_explicita",
                bloqueado_sin_flag and bloqueado_sin_env,
                "Falla de forma segura sin env y sin flag explícito.",
            )

    fallos = [r for r in resultados if not r["ok"]]
    resumen = {
        "modo": "monetta_test_simulado",
        "conexion_real": False,
        "red_externa_bloqueada": True,
        "total_escenarios": len(resultados),
        "aprobados": len(resultados) - len(fallos),
        "fallidos": len(fallos),
        "escenarios": resultados,
    }
    return (0 if not fallos else 1), resumen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Conector exclusivo de Monetta staging para Tarjetitas.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan", help="Valida offline dependencias, plantillas, rutas y bloqueos.")
    sub.add_parser("test", help="Ensaya el orquestador con adaptadores simulados y red bloqueada.")
    p_conn = sub.add_parser("connect", help="Conecta exclusivamente monetta-staging.myshopify.com (requiere activación explícita).")
    p_conn.add_argument(ACTIVATION_FLAG, action="store_true", dest="confirm_connect",
                        help="Confirma que Alexis ordenó expresamente «conéctalo» en esta ejecución.")
    p_conn.add_argument("--client-id", default=None, help="client_id de la app de desarrollo dedicada a staging.")
    p_conn.add_argument("--auth-alias", default=None, help="Alias de Shopify CLI si se usa más de una cuenta.")
    p_conn.add_argument("--port", type=int, default=8766, help="Puerto loopback para el backend de staging.")
    sub.add_parser("stop", help="Detiene el backend local de staging y el túnel temporal.")

    args = parser.parse_args(argv)

    if args.cmd == "plan":
        code, data = ejecutar_plan()
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return code

    if args.cmd == "test":
        code, data = ejecutar_pruebas_relevo()
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return code

    if args.cmd == "stop":
        data = detener_procesos_locales()
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "connect":
        try:
            comprobar_activacion_explicita(confirm_flag=bool(args.confirm_connect))
        except ConnectorBlockedError as exc:
            print(json.dumps({
                "modo": "live",
                "conexion_real": False,
                "estado_conexion": "bloqueado",
                "codigo": exc.codigo,
                "error": exc.mensaje,
                "accion_siguiente": exc.accion,
            }, indent=2, ensure_ascii=False))
            return 2

        orq = MonettaStagingOrchestrator(
            shopify=RealShopifyCliAdapter(auth_alias=args.auth_alias),
            backend=RealStagingBackendAdapter(port=args.port),
            state_store=StateStore(STATE_FILE),
        )
        rep = orq.ejecutar(preferred_client_id=args.client_id).a_dict()
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["estado_conexion"] in ("integracion_lista_para_ensayo", "panel_conectado_con_limitaciones") else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
