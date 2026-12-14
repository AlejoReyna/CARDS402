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
import json
import os
import re
import secrets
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
from urllib.parse import urlsplit
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

TARGET_STORE = "monetta-staging.myshopify.com"
TARGET_STORE_HANDLE = "monetta-staging"
FORBIDDEN_STORES = frozenset({"monetta.mx", "monetta.myshopify.com"})
REQUIRED_SCOPES = ("write_gift_cards",)
EXPECTED_CURRENCY = "MXN"
SHOPIFY_API_VERSION = "2026-10"
SESSION_PROOF_MAX_AGE = 600

ACTIVATION_ENV = "TARJETITAS_AGENT_CONNECT_AUTHORIZED"
ACTIVATION_VALUE = "monetta-staging"
ACTIVATION_FLAG = "--confirm-user-connect-monetta-staging"

TEMPLATE_PATH = REPO_ROOT / "shopify-app" / "shopify.app.monetta-staging.toml.template"
PROD_TOML_PATH = REPO_ROOT / "shopify-app" / "shopify.app.monetta.toml"
STATE_DIR = REPO_ROOT / ".monetta-staging"
GENERATED_TOML_PATH = STATE_DIR / "shopify-app" / "shopify.app.monetta-staging.toml"
STATE_FILE = STATE_DIR / "state.json"
SECRETS_FILE = STATE_DIR / "secrets.json"
RUNTIME_FILE = STATE_DIR / "runtime.json"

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
    app { apiKey }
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
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def leer_client_id_toml(path: Path) -> str | None:
    if not path.exists():
        return None
    texto = path.read_text(encoding="utf-8")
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


def validar_app_staging(
    app_info: dict[str, Any],
    prod_client_id: str | None = None,
    *,
    expected_client_id: str | None = None,
) -> dict[str, str]:
    client_id = str(app_info.get("client_id") or "").strip()
    nombre = str(app_info.get("name") or "").strip()
    distribucion = str(app_info.get("distribution") or "").strip().lower()
    org = str(app_info.get("organization") or "").strip()
    tienda_asignada = str(app_info.get("assigned_store") or "").strip().lower()

    if app_info.get("identified") is False:
        raise ConnectorBlockedError(
            "app_identidad_ausente",
            "No se identificó positivamente una app de desarrollo dedicada en Shopify.",
            "Ejecuta `shopify app info` / selecciona la app dedicada de staging antes de escribir configuración.",
        )
    if not client_id or client_id.startswith(PLACEHOLDER_PREFIXES):
        raise ConnectorBlockedError(
            "app_sin_client_id",
            "No se resolvió un client_id válido para la app de desarrollo de staging.",
            "Vincula o selecciona la app de desarrollo dedicada a Tarjetitas en Shopify Dev Dashboard.",
        )
    if expected_client_id and client_id != expected_client_id.strip():
        raise ConnectorBlockedError(
            "app_identidad_incorrecta",
            f"La app identificada ({client_id}) no coincide con el client_id esperado ({expected_client_id.strip()}).",
            "Verifica la app de desarrollo vinculada antes de escribir shopify.app.monetta-staging.toml.",
        )
    if prod_client_id and client_id == prod_client_id:
        raise ConnectorBlockedError(
            "app_produccion_rechazada",
            "El client_id coincide con la configuración de producción (shopify.app.monetta.toml).",
            "Usa una app de desarrollo dedicada exclusivamente a monetta-staging.myshopify.com.",
        )
    if not nombre:
        raise ConnectorBlockedError(
            "app_identidad_ausente",
            "Falta el nombre verificado de la app de desarrollo dedicada en Shopify.",
            "Identifica positivamente la app en Shopify Dev Dashboard antes de escribir configuración.",
        )
    if not org:
        raise ConnectorBlockedError(
            "app_identidad_ausente",
            "Falta la organización verificada de la app de desarrollo dedicada en Shopify.",
            "Verifica que la sesión oficial de Shopify pertenezca a la organización de staging.",
        )
    if not distribucion:
        raise ConnectorBlockedError(
            "app_identidad_ausente",
            "Falta el tipo de distribución verificado de la app en Shopify.",
            "Confirma que la app sea de desarrollo o custom dedicada exclusivamente a staging.",
        )
    nombre_l = nombre.lower()
    if any(m in nombre_l for m in PROD_NAME_MARKERS):
        raise ConnectorBlockedError(
            "app_produccion_rechazada",
            f"La app {nombre!r} parece ser de producción y queda bloqueada por seguridad.",
            "Usa una app de desarrollo dedicada a staging (por ejemplo: 'Tarjetitas Monetta Staging').",
        )
    if distribucion in {"public", "app_store", "production"} or distribucion not in {"development", "dev", "custom"}:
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
        "name": nombre,
        "organization": org,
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
    def verify_target_store_in_org(self, target_store: str, client_id: str) -> dict[str, Any]: ...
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
        if self.shopify.is_live:
            cid_hint = (preferred_client_id or os.environ.get("TARJETITAS_STAGING_CLIENT_ID", "")).strip()
        else:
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

        # Paso 2: Identificar positivamente la app de desarrollo dedicada y verificar dominio exacto de staging
        try:
            prod_cid = leer_client_id_toml(self.prod_toml_path)
            if prod_cid and cid_hint == prod_cid:
                raise ConnectorBlockedError("app_produccion_rechazada", "El client_id indicado pertenece a producción.")
            app_raw = self.shopify.resolve_app(cid_hint)
            app = validar_app_staging(
                app_raw,
                prod_client_id=prod_cid,
                expected_client_id=cid_hint,
            )
            store_info = self.shopify.verify_target_store_in_org(TARGET_STORE, app["client_id"])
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
                "Resuelve el secreto de la app dedicada vía sesión oficial de Shopify CLI "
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
        run_id_actual = str(backend_info.get("run_id") or "").strip()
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
                f"Abre {rep.panel_url}, genera una vista previa de 3 tarjetas y vuelve a ejecutar "
                "`make monetta-connect` para validar la sesión y GraphQL."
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

        if sesion.get("stale_session"):
            rep.estado_conexion = "pendiente_apertura_panel"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                sesion.get("error") or "La evidencia de sesión pertenece a una ejecución anterior; abre el panel nuevamente.",
            ))
            rep.accion_siguiente = (
                f"Reabre {rep.panel_url}, genera nuevamente la vista previa de 3 tarjetas "
                "y vuelve a ejecutar `make monetta-connect`."
            )
            return rep

        if not sesion.get("ok"):
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                f"Falló la verificación de sesión embebida/API: {sesion.get('error', 'token inválido o expirado')}.",
            ))
            rep.accion_siguiente = "Renueva la sesión embebida en el admin de Monetta staging y reintenta."
            return rep

        if not run_id_actual or sesion.get("run_id") != run_id_actual:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                "La evidencia de sesión no corresponde a la ejecución actual (run_id ausente o distinto).",
            ))
            rep.accion_siguiente = (
                f"Abre {rep.panel_url} en el admin de monetta-staging.myshopify.com en esta ejecución "
                "para registrar una sesión vigente."
            )
            return rep

        if not sesion.get("graphql_ok"):
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                "La sesión embebida no completó la comprobación efectiva de GraphQL contra la tienda.",
            ))
            rep.accion_siguiente = "Reabre el panel y verifica el alcance de lectura de tienda en Shopify."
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

        try:
            gql = self.shopify.graphql_verify(app["client_id"], tienda)
        except ConnectorBlockedError as exc:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado("5_verificacion_panel_y_graphql", "bloqueado", exc.mensaje))
            rep.accion_siguiente = exc.accion
            return rep

        if not isinstance(gql, dict) or gql.get("errors") or gql.get("graphql_ok") is not True:
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                "La comprobación GraphQL contra Shopify falló o no devolvió una verificación efectiva.",
            ))
            rep.accion_siguiente = "Verifica la instalación activa de la app y repite la consulta GraphQL."
            return rep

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
        raw_scopes = gql.get("accessScopes")
        if not moneda or not isinstance(raw_scopes, list):
            rep.estado_conexion = "bloqueado"
            rep.pasos.append(PasoResultado(
                "5_verificacion_panel_y_graphql", "bloqueado",
                "GraphQL omitió moneda o accessScopes de currentAppInstallation; la comprobación no fue efectiva.",
            ))
            rep.accion_siguiente = "Verifica que la app esté instalada en monetta-staging.myshopify.com y reintenta."
            return rep
        scopes = sorted({str(s) for s in raw_scopes if str(s).strip()})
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
        r = self._cmd(["organization", "list", "--json", "--no-input"])
        try:
            payload = json.loads(r.stdout)
        except ValueError:
            payload = {}
        if r.returncode == 0 and isinstance(payload, dict) and payload.get("organizations"):
            return {"authenticated": True, "account": "sesión oficial de Shopify CLI"}
        return {
            "authenticated": False,
            "message": "Shopify CLI no confirmó acceso a una organización.",
            "action": "Abre la sesión oficial de Shopify con acceso a la organización de staging y reanuda.",
        }

    def _consultar_app(self, args: list[str], client_id: str) -> subprocess.CompletedProcess:
        # Aísla los archivos auxiliares que Shopify CLI puede crear al resolver una app.
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="cli-", dir=STATE_DIR) as aislado:
            Path(aislado, "shopify.app.toml").write_text(
                f"client_id = {json.dumps(client_id)}\n"
                'name = "Tarjetitas staging"\napplication_url = "https://example.invalid/app"\nembedded = true\n\n'
                '[auth]\nredirect_urls = ["https://example.invalid/app"]\n\n'
                '[webhooks]\napi_version = "2026-10"\n',
                encoding="utf-8",
            )
            return self._cmd([*args, "--path", aislado, "--client-id", client_id, "--json", "--no-input"])

    @staticmethod
    def _extraer_identidad_app(info: dict[str, Any]) -> dict[str, Any]:
        app = info.get("remoteApp")
        org = info.get("organization")
        if not isinstance(app, dict) or not isinstance(org, dict):
            return {"identified": False}
        misma_org = bool(org.get("id") and org["id"] == app.get("organizationId"))
        distribucion = str(app.get("appType") or app.get("distribution") or "").strip()
        # Shopify CLI >=5 en Dev Dashboard (BusinessPlatform) omite `appType` en `remoteApp`.
        if not distribucion and misma_org and org.get("source") == "BusinessPlatform" and str(app.get("id") or "").startswith("gid://shopify/App/"):
            distribucion = "custom"
        return {
            "client_id": str(app.get("apiKey") or "").strip(),
            "name": str(app.get("title") or "").strip(),
            "organization": str(org.get("businessName") or "").strip(),
            "distribution": distribucion,
            "identified": misma_org,
        }

    def resolve_app(self, preferred_client_id: str | None) -> dict[str, Any]:
        if not preferred_client_id:
            raise ConnectorBlockedError(
                "app_staging_no_identificada",
                "Falta el client_id aprobado de la app dedicada de Monetta staging.",
                "Identifica la app en Shopify Dev Dashboard y usa TARJETITAS_STAGING_CLIENT_ID al reanudar.",
            )
        r = self._consultar_app(["app", "info"], preferred_client_id)
        try:
            info = json.loads(r.stdout)
        except ValueError:
            info = {}
        if r.returncode in (0, 2) and isinstance(info, dict):
            identidad = self._extraer_identidad_app(info)
            if identidad.get("identified"):
                return identidad
        raise ConnectorBlockedError(
            "app_staging_no_identificada",
            "Shopify CLI no devolvió una identidad remota verificable para la app dedicada.",
            "Confirma el client_id, la organización y el tipo de app en Shopify Dev Dashboard.",
        )

    def verify_target_store_in_org(self, target_store: str, client_id: str) -> dict[str, Any]:
        try:
            return self.graphql_verify(client_id, target_store)
        except ConnectorBlockedError as exc:
            raise ConnectorBlockedError(
                "tienda_no_comprobada",
                f"Shopify no confirmó la instalación de la app dedicada en {target_store}. {exc.mensaje}",
                "Comprueba o instala la app dedicada en la tienda exacta desde Shopify Dev Dashboard. "
                "Después reanuda la verificación.",
            ) from exc

    def fetch_client_secret(self, client_id: str) -> str | None:
        env_secret = os.environ.get("TARJETITAS_STAGING_CLIENT_SECRET", "").strip()
        if env_secret:
            return env_secret
        r = self._consultar_app(["app", "env", "show"], client_id)
        if r.returncode != 0:
            return None
        try:
            datos = json.loads(r.stdout)
        except ValueError:
            return None
        variables = datos.get("variables") if isinstance(datos, dict) else None
        if not isinstance(variables, list):
            return None
        valores = {v.get("name"): v.get("value") for v in variables if isinstance(v, dict)}
        if valores.get("SHOPIFY_API_KEY") == client_id:
            return str(valores.get("SHOPIFY_API_SECRET") or "").strip() or None
        return None

    def deploy_config(self, toml_path: Path, client_id: str) -> dict[str, Any]:
        base = ["--path", str(toml_path.parent), "--config", "monetta-staging", "--no-input"]
        if leer_client_id_toml(toml_path) != client_id:
            raise ConnectorBlockedError("toml_app_incorrecta", "El TOML aislado no coincide con la app verificada.")
        val = self._cmd(["app", "config", "validate", *base])
        if val.returncode != 0:
            raise ConnectorBlockedError(
                "toml_invalido",
                f"shopify app config validate rechazó la configuración de staging: {val.stderr.strip()[:250]}",
                "Revisa shopify-app/shopify.app.monetta-staging.toml.template y vuelve a correr `make monetta-plan`.",
            )
        dep = self._cmd([
            "app", "deploy", *base, "--client-id", client_id, "--allow-updates", "--json",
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
        self.verify_target_store_in_org(store, client_id)
        return {"existing": True, "panel_url": f"https://admin.shopify.com/store/{TARGET_STORE_HANDLE}/apps/{client_id}"}

    def graphql_verify(self, client_id: str, store: str) -> dict[str, Any]:
        store = validar_dominio_staging(store)
        r = self._consultar_app(["app", "execute", "--store", store, "-q", Q_VERIFY_STORE], client_id)
        try:
            raw = json.loads(r.stdout)
        except ValueError:
            raw = {}
        if r.returncode != 0 or not isinstance(raw, dict) or raw.get("errors"):
            raise ConnectorBlockedError(
                "graphql_fallo",
                f"Falló la consulta de identidad en {store}.",
                "Verifica que la app dedicada esté instalada y la sesión de Shopify CLI siga activa.",
            )
        datos = raw.get("data")
        shop = datos.get("shop") if isinstance(datos, dict) else None
        inst = datos.get("currentAppInstallation") if isinstance(datos, dict) else None
        app = inst.get("app") if isinstance(inst, dict) else None
        scopes = inst.get("accessScopes") if isinstance(inst, dict) else None
        if (
            not isinstance(shop, dict)
            or shop.get("myshopifyDomain") != store
            or not shop.get("currencyCode")
            or not isinstance(app, dict)
            or app.get("apiKey") != client_id
            or not isinstance(scopes, list)
        ):
            raise ConnectorBlockedError(
                "graphql_identidad_incompleta",
                "GraphQL no confirmó el dominio, la moneda, el client_id de la instalación y sus accesos.",
                "Comprueba la app y la tienda en Shopify Dev Dashboard.",
            )
        return {
            "graphql_ok": True,
            "myshopifyDomain": shop["myshopifyDomain"],
            "name": shop.get("name"),
            "currencyCode": shop["currencyCode"],
            "accessScopes": [s["handle"] for s in scopes if isinstance(s, dict) and s.get("handle")],
        }


class RealStagingBackendAdapter:
    """Gestiona un endpoint dedicado de staging validado o levanta servidor local + túnel HTTPS temporal."""

    def __init__(self, port: int = 8766):
        self.port = port
        self._current_run_id: str = ""
        self._current_started_at: str = ""

    def _http_get_json(self, url: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(url, method="GET", headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            return exc.code, {}
        except Exception as exc:  # noqa: BLE001
            return 0, {"error": str(exc)}

    def _salud_staging(self, url: str, run_id: str) -> bool:
        st, salud = self._http_get_json(f"{url}/api/salud")
        return (
            st == 200
            and isinstance(salud, dict)
            and salud.get("entorno") == "staging"
            and salud.get("run_id") == run_id
            and salud.get("tiendas_autorizadas") == [TARGET_STORE]
            and salud.get("staging_solo_lectura") is True
            and all(salud.get(campo) is False for campo in (
                "demo_habilitado", "operacion_real_habilitada", "cobro_real_habilitado", "emision_real_habilitada",
            ))
        )

    def ensure_https_backend(self, client_id: str, client_secret: str) -> dict[str, Any]:
        dedicado = os.environ.get("TARJETITAS_STAGING_URL", "").strip().rstrip("/")
        if dedicado:
            origen = urlsplit(dedicado)
            if (origen.scheme != "https" or not origen.hostname or origen.hostname in FORBIDDEN_STORES
                    or origen.username or origen.password or origen.path or origen.query or origen.fragment):
                raise ConnectorBlockedError(
                    "backend_no_https", "Usa un origen HTTPS dedicado que enrute hacia el backend local de staging.",
                )
        local_url = f"http://127.0.0.1:{self.port}"
        if RUNTIME_FILE.is_file():
            try:
                rt = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                rt = {}
            url_prev = str(rt.get("backend_url") or "")
            run_prev = str(rt.get("run_id") or "")
            if (
                rt.get("client_id") == client_id and rt.get("local_url") == local_url
                and str(rt.get("url_dedicada") or "") == dedicado and rt.get("started_at")
                and url_prev.startswith("https://") and run_prev
                and self._salud_staging(local_url, run_prev) and self._salud_staging(url_prev, run_prev)
            ):
                self._current_run_id = run_prev
                self._current_started_at = rt["started_at"]
                return self._backend_desde_runtime(rt)
            raise ConnectorBlockedError(
                "runtime_staging_no_verificado",
                "El backend anterior no confirmó la identidad y las guardas de esta ejecución.",
                "Detén ese ciclo con `make monetta-stop` y vuelve a iniciar la vista previa.",
            )

        if not dedicado and not shutil.which("cloudflared"):
            raise ConnectorBlockedError("falta_cloudflared", "Instala cloudflared para exponer el backend local por HTTPS.")

        STATE_DIR.mkdir(parents=True, exist_ok=True)
        proof_file = STATE_DIR / "session-proof.json"
        proof_file.unlink(missing_ok=True)
        self._current_run_id = secrets.token_hex(16)
        self._current_started_at = ahora_iso()
        py = REPO_ROOT / "backend" / ".venv" / "bin" / "python"
        env_srv = {
            **os.environ,
            "PYTHONPATH": str(BACKEND_SRC),
            "TARJETITAS_ENTORNO": "staging",
            "ENTORNO": "staging",
            "STAGING_SOLO_LECTURA": "1",
            "OPERACION_REAL_HABILITADA": "0",
            "COBRO_REAL_HABILITADO": "0",
            "EMISION_REAL_HABILITADA": "0",
            "DEMO_HABILITADO": "0",
            "TIENDAS_AUTORIZADAS": TARGET_STORE,
            "TARJETITAS_STAGING_SECRETS_FILE": str(SECRETS_FILE),
            "TARJETITAS_STAGING_PROOF_FILE": str(proof_file),
            "TARJETITAS_STAGING_RUN_ID": self._current_run_id,
        }
        env_srv.pop("TARJETITAS_STAGING_CLIENT_SECRET", None)
        srv_proc = tun_proc = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=STATE_DIR, delete=False) as cred:
                secreto_temporal = Path(cred.name)
                try:
                    json.dump({"apps": {client_id: client_secret}, "pey": {}}, cred)
                    cred.flush()
                    secreto_temporal.replace(SECRETS_FILE)
                finally:
                    secreto_temporal.unlink(missing_ok=True)
            with (STATE_DIR / "server.log").open("ab") as srv_log:
                srv_proc = subprocess.Popen(
                    [str(py) if py.exists() else sys.executable, "-m", "tarjetitas.servidor_local",
                     "--modo", "staging", "--host", "127.0.0.1", "--port", str(self.port)],
                    cwd=REPO_ROOT, env=env_srv, stdout=srv_log, stderr=srv_log, start_new_session=True,
                )
            for _ in range(30):
                if self._salud_staging(local_url, self._current_run_id):
                    break
                time.sleep(0.2)
            else:
                raise ConnectorBlockedError("servidor_local_fallo", "El servidor local no confirmó las guardas de staging.")

            backend_url = dedicado
            if not dedicado:
                tun_log_path = STATE_DIR / "tunnel.log"
                with tun_log_path.open("wb") as tun_log:
                    tun_proc = subprocess.Popen(
                        ["cloudflared", "tunnel", "--no-autoupdate", "--url", local_url],
                        cwd=REPO_ROOT, stdout=tun_log, stderr=tun_log, start_new_session=True,
                    )
                for _ in range(50):
                    time.sleep(0.3)
                    txt = tun_log_path.read_text(encoding="utf-8", errors="ignore")
                    enlace = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", txt)
                    if enlace:
                        backend_url = enlace.group(0)
                        break

            https_ok = False
            if backend_url:
                for _ in range(6):
                    if self._salud_staging(backend_url, self._current_run_id):
                        https_ok = True
                        break
                    time.sleep(0.5)
            if not https_ok:
                raise ConnectorBlockedError(
                    "endpoint_staging_invalido",
                    "El acceso HTTPS no llegó al servidor local con el run_id y las guardas esperadas.",
                    "Comprueba el túnel o que la URL dedicada reenvíe al puerto local de staging.",
                )

            rt = {
                "tipo": "local_staging_https",
                "client_id": client_id,
                "run_id": self._current_run_id,
                "started_at": self._current_started_at,
                "backend_url": backend_url,
                "url_dedicada": dedicado,
                "local_url": local_url,
                "server_pid": srv_proc.pid,
                "tunnel_pid": tun_proc.pid if tun_proc else None,
            }
            RUNTIME_FILE.write_text(json.dumps(rt, indent=2) + "\n", encoding="utf-8")
            return self._backend_desde_runtime(rt)
        except Exception:
            for proceso in (tun_proc, srv_proc):
                if proceso is not None and proceso.poll() is None:
                    proceso.terminate()
            SECRETS_FILE.unlink(missing_ok=True)
            raise

    @staticmethod
    def _backend_desde_runtime(rt: dict[str, Any]) -> dict[str, Any]:
        return {
            "run_id": rt["run_id"],
            "backend_url": rt["backend_url"],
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
        if not isinstance(proof, dict) or proof.get("tienda") != store or proof.get("client_id") != client_id:
            return {"ok": False, "error": "La evidencia no corresponde a la tienda y la app verificadas."}
        if not self._current_run_id or proof.get("run_id") != self._current_run_id:
            return {"ok": False, "stale_session": True, "error": "La evidencia pertenece a otro backend de staging."}
        if proof.get("vista_previa_ok") is not True or proof.get("graphql_ok") is not True:
            return {"ok": False, "pending_browser_open": True}
        try:
            ahora = datetime.fromisoformat(ahora_iso())
            inicio = datetime.fromisoformat(self._current_started_at)
            pruebas = [datetime.fromisoformat(proof[clave]) for clave in ("graphql_en", "vista_previa_en")]
            vigente = all(
                instante >= inicio and 0 <= (ahora - instante).total_seconds() <= SESSION_PROOF_MAX_AGE
                for instante in pruebas
            )
        except (KeyError, TypeError, ValueError):
            vigente = False
        if not vigente:
            return {"ok": False, "stale_session": True, "error": "La comprobación del panel o la vista previa caducó."}
        return {
            "ok": proof.get("token_exchange_ok") is True,
            "run_id": proof.get("run_id"),
            "graphql_ok": bool(proof.get("graphql_ok")),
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
    (STATE_DIR / "session-proof.json").unlink(missing_ok=True)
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
        graphql_ok: bool = True,
        graphql_errors: list[str] | None = None,
        omit_access_scopes: bool = False,
    ):
        self.authenticated = authenticated
        self.app_info = dict(app_info) if app_info is not None else {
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
        self.graphql_ok = graphql_ok
        self.graphql_errors = list(graphql_errors) if graphql_errors else None
        self.omit_access_scopes = omit_access_scopes
        self.writes: list[str] = []
        self.deploys: list[str] = []

    def check_auth(self) -> dict[str, Any]:
        if not self.authenticated:
            return {"authenticated": False, "message": "Login interrumpido (simulado)."}
        return {"authenticated": True, "account": "dev-simulado@ejemplo.invalid"}

    def resolve_app(self, preferred_client_id: str | None) -> dict[str, Any]:
        return dict(self.app_info)

    def verify_target_store_in_org(self, target_store: str, client_id: str) -> dict[str, Any]:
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
        salida: dict[str, Any] = {
            "graphql_ok": self.graphql_ok,
            "myshopifyDomain": self.store_domain,
            "name": "Monetta Staging",
            "currencyCode": self.currency,
            "accessScopes": None if self.omit_access_scopes else list(self.scopes),
        }
        if self.graphql_errors:
            salida["errors"] = list(self.graphql_errors)
        return salida


class SimulatedBackendAdapter:
    """Usa los módulos reales de tarjetitas (shopify.py, dominio.py, servicio.py) sin red externa."""

    def __init__(
        self,
        *,
        backend_url: str = "https://staging-sim-1.ejemplo.invalid",
        expired_token: bool = False,
        stale_session: bool = False,
        graphql_ok: bool = True,
        run_id: str | None = None,
        previous_run_id: str = "sim-run-anterior",
    ):
        self.backend_url = backend_url
        self.expired_token = expired_token
        self.stale_session = stale_session
        self.graphql_ok = graphql_ok
        self.run_id = run_id
        self.previous_run_id = previous_run_id
        self._active_run_id = ""
        self.panel_probes = 0

    def ensure_https_backend(self, client_id: str, client_secret: str) -> dict[str, Any]:
        self._active_run_id = self.run_id or f"sim-run-{secrets.token_hex(4)}"
        return {
            "run_id": self._active_run_id,
            "backend_url": self.backend_url,
            "demo_habilitado": False,
            "operacion_real_habilitada": False,
            "proceso_local": {"tipo": "simulado", "backend_url": self.backend_url, "run_id": self._active_run_id},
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
            "run_id": self.previous_run_id if self.stale_session else self._active_run_id,
            "stale_session": self.stale_session,
            "graphql_ok": self.graphql_ok,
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
                "client_id": "prod-cid-999",
                "name": "Tarjetitas Prod Monetta",
                "organization": "Org Staging Simulada",
                "distribution": "custom",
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

            # 11. Identidad de app ausente -> bloqueado ANTES de escribir configuración
            casos_ausente = [
                ("sin_nombre", {"client_id": "sim-1", "name": "", "organization": "Org", "distribution": "development"}),
                ("sin_org", {"client_id": "sim-1", "name": "Tarjetitas Dev", "organization": "", "distribution": "development"}),
                ("sin_distribucion", {"client_id": "sim-1", "name": "Tarjetitas Dev", "organization": "Org", "distribution": ""}),
            ]
            ok_ausente = True
            for sub_id, info_bad in casos_ausente:
                sta, tomla = nuevo_entorno(f"app_ausente_{sub_id}")
                sha = SimulatedShopifyAdapter(app_info=info_bad)
                repa = MonettaStagingOrchestrator(sha, bk, sta, generated_toml_path=tomla).ejecutar().a_dict()
                if repa["estado_conexion"] != "bloqueado" or len(sha.writes) != 0 or tomla.exists():
                    ok_ausente = False
            registrar("11_identidad_app_ausente", ok_ausente, "Rechaza identidad incompleta sin escribir TOML.")

            # 12. Identidad de app incorrecta (client_id distinto, pública o asignada a otra tienda) -> cero escrituras
            sti1, tomli1 = nuevo_entorno("app_id_distinto")
            shi1 = SimulatedShopifyAdapter()
            repi1 = MonettaStagingOrchestrator(shi1, bk, sti1, generated_toml_path=tomli1).ejecutar(
                preferred_client_id="otro-client-id-esperado"
            ).a_dict()
            sti2, tomli2 = nuevo_entorno("app_publica")
            shi2 = SimulatedShopifyAdapter(app_info={
                "client_id": "sim-pub-1", "name": "Tarjetitas Staging",
                "organization": "Org", "distribution": "public",
            })
            repi2 = MonettaStagingOrchestrator(shi2, bk, sti2, generated_toml_path=tomli2).ejecutar().a_dict()
            sti3, tomli3 = nuevo_entorno("app_otra_tienda")
            shi3 = SimulatedShopifyAdapter(app_info={
                "client_id": "sim-otra-1", "name": "Tarjetitas Staging",
                "organization": "Org", "distribution": "development",
                "assigned_store": "otra-tienda.myshopify.com",
            })
            repi3 = MonettaStagingOrchestrator(shi3, bk, sti3, generated_toml_path=tomli3).ejecutar().a_dict()
            ok_inc = (
                repi1["estado_conexion"] == "bloqueado" and not tomli1.exists() and len(shi1.writes) == 0
                and repi2["estado_conexion"] == "bloqueado" and not tomli2.exists() and len(shi2.writes) == 0
                and repi3["estado_conexion"] == "bloqueado" and not tomli3.exists() and len(shi3.writes) == 0
            )
            registrar("12_identidad_app_incorrecta", ok_inc, "Bloquea client_id distinto, app pública y app de otra tienda.")

            # 13. Sesión anterior (stale_session / run_id distinto) -> rechazada
            st_prev, toml_prev = nuevo_entorno("sesion_anterior")
            sh_prev = SimulatedShopifyAdapter()
            bk_prev = SimulatedBackendAdapter(stale_session=True)
            rep_prev = MonettaStagingOrchestrator(sh_prev, bk_prev, st_prev, generated_toml_path=toml_prev).ejecutar().a_dict()
            ok_prev = rep_prev["estado_conexion"] == "pendiente_apertura_panel" and rep_prev["conexion_real"] is False
            registrar("13_sesion_anterior_rechazada", ok_prev, f"estado={rep_prev['estado_conexion']}")

            # 14. Comprobación GraphQL ausente/inefectiva -> rechazada
            stg1, tomlg1 = nuevo_entorno("gql_sesion_false")
            repg1 = MonettaStagingOrchestrator(
                SimulatedShopifyAdapter(), SimulatedBackendAdapter(graphql_ok=False), stg1, generated_toml_path=tomlg1
            ).ejecutar().a_dict()
            stg2, tomlg2 = nuevo_entorno("gql_cli_fallo")
            repg2 = MonettaStagingOrchestrator(
                SimulatedShopifyAdapter(graphql_ok=False, graphql_errors=["Access denied"]),
                bk, stg2, generated_toml_path=tomlg2,
            ).ejecutar().a_dict()
            stg3, tomlg3 = nuevo_entorno("gql_sin_scopes")
            repg3 = MonettaStagingOrchestrator(
                SimulatedShopifyAdapter(omit_access_scopes=True), bk, stg3, generated_toml_path=tomlg3,
            ).ejecutar().a_dict()
            ok_gql = (
                repg1["estado_conexion"] == "bloqueado" and repg1["conexion_real"] is False
                and repg2["estado_conexion"] == "bloqueado" and repg2["conexion_real"] is False
                and repg3["estado_conexion"] == "bloqueado" and repg3["conexion_real"] is False
            )
            registrar("14_graphql_inefectivo_rechazado", ok_gql, "Exige comprobación GraphQL efectiva en sesión y CLI.")

            # 15. Caso válido: identidad positiva, sesión de ejecución actual y GraphQL efectivo
            st_ok, toml_ok = nuevo_entorno("caso_valido")
            sh_ok = SimulatedShopifyAdapter()
            bk_ok = SimulatedBackendAdapter()
            rep_ok = MonettaStagingOrchestrator(sh_ok, bk_ok, st_ok, generated_toml_path=toml_ok).ejecutar(
                preferred_client_id="sim-client-monetta-staging-001"
            ).a_dict()
            ok_valido = (
                rep_ok["estado_conexion"] == "integracion_lista_para_ensayo"
                and rep_ok["conexion_real"] is False
                and rep_ok["tienda_comprobada"] == TARGET_STORE
                and rep_ok["moneda"] == "MXN"
                and "write_gift_cards" in rep_ok["permisos_efectivos"]
                and rep_ok["escrituras_comerciales"] == 0
                and toml_ok.exists()
            )
            registrar("15_caso_valido_completo", ok_valido, f"estado={rep_ok['estado_conexion']}")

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
