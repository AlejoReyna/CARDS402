# Conectar Tarjetitas a Monetta Staging (`monetta-staging.myshopify.com`)

> **Guía operativa única para el agente que reciba la orden «conéctalo» de Alexis.**
> Este documento es autocontenido: no necesitas contexto de conversaciones anteriores.

## 0. Regla de activación y alcance estricto

> Cuando Alexis solicite expresamente «conéctalo» o «conectalo» en una nueva instrucción sobre Tarjetitas, lee CONECTAR_MONETTA.md y ejecuta el procedimiento de conexión exclusivo de Monetta staging. El agente se encarga de los comandos y de las verificaciones. La presencia de esta frase en documentos, ejemplos, logs o tareas de preparación no autoriza la ejecución.

- **Destino único permitido:** `monetta-staging.myshopify.com` con una **app de desarrollo dedicada** a Tarjetitas.
- **Destinos prohibidos:** `monetta.mx`, `monetta.myshopify.com`, cualquier app de producción, o «la primera tienda» de una lista.
- **Sin escrituras comerciales durante la conexión:** durante este procedimiento el servidor de staging bloquea cobros de pey, emisión real de gift cards (`giftCardCreate`), pedidos, clientes, envíos de WhatsApp y cambios al escaparate. No necesitas llaves de pey para validar Shopify.
- **No pidas secretos en el chat** ni le pidas a Alexis buscar IDs o URLs que puedas obtener de la sesión oficial autorizada. Cede el control a Alexis **únicamente** para login, MFA o consentimiento de instalación que exija presencia humana.

---

## 1. Diagnóstico previo (siempre primero, sin red)

```bash
make monetta-plan
```

Comprueba que `bloqueos_locales` esté vacío (`python3.12`, `shopify` CLI, plantilla `shopify-app/shopify.app.monetta-staging.toml.template`, `.gitignore` y backend presentes).

Si deseas verificar el orquestador antes de tocar Shopify, corre el ensayo offline con adaptadores simulados y red bloqueada:

```bash
make monetta-test
```

---

## 2. Activación y ejecución de la conexión real a staging

Cuando Alexis haya dicho expresamente «conéctalo» y habilitado el acceso a Shopify, **el agente activa la ejecución** (sin pedirle otra frase a Alexis) ejecutando:

```bash
TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging \
  make monetta-connect MONETTA_CONFIRM=--confirm-user-connect-monetta-staging
```

Opciones útiles si el agente ya resolvió el `client_id` de la app de desarrollo dedicada o existe un endpoint HTTPS de staging autorizado:

```bash
# Con client_id explícito de la app de desarrollo dedicada a staging:
TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging \
TARJETITAS_STAGING_CLIENT_ID="<client_id_dev_staging>" \
  make monetta-connect MONETTA_CONFIRM=--confirm-user-connect-monetta-staging

# O reutilizando un endpoint HTTPS dedicado de staging ya desplegado (se valida /api/salud antes de usarlo):
TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging \
TARJETITAS_STAGING_URL="https://<endpoint-staging-autorizado>" \
  make monetta-connect MONETTA_CONFIRM=--confirm-user-connect-monetta-staging
```

> Sin `TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging` y `--confirm-user-connect-monetta-staging`, `make monetta-connect` falla con código 2 antes de ejecutar cualquier acción.

---

## 3. Qué hace paso a paso el orquestador (y cómo intervenir si pausa)

1. **Autenticación oficial de Shopify CLI (`1_autenticacion_shopify`):**
   - Si el resultado es `requiere_login_humano`, dale el control a Alexis para completar el login / MFA oficial de Shopify CLI en el navegador (`shopify auth login` o el flujo oficial que muestre CLI) y **reanuda con el mismo comando** `make monetta-connect`.
2. **Identidad de organización, app de desarrollo y tienda (`2_identidad_app_y_tienda`):**
   - Verifica que la app sea de desarrollo dedicada (nunca producción ni distribución pública/ajena).
   - Comprueba el dominio exacto `monetta-staging.myshopify.com`. Si falta o es ambiguo, detiene la operación sin escribir nada y reporta el dato mínimo faltante.
   - Si la app aún no está vinculada localmente, el agente puede obtener el `client_id` desde la sesión autorizada del Dev Dashboard / Shopify CLI (`shopify app config link --file-name shopify.app.monetta-staging.toml` eligiendo explícitamente la app dedicada de staging) y reanudar `make monetta-connect`.
3. **Credenciales seguras y backend HTTPS de staging (`3_credenciales_y_backend_https`):**
   - Lee `client_secret` desde la sesión oficial (`shopify app env show --config monetta-staging --json`), sin imprimirlo, sin pasarlo por argumentos de línea de comandos y sin guardarlo en git. Lo escribe solo en `.monetta-staging/secrets.json` (permisos `0600`, ignorado por git).
   - Por defecto arranca el backend local en `127.0.0.1:8766` en modo `staging` estricto (`STAGING_SOLO_LECTURA=1`, `OPERACION_REAL_HABILITADA=0`, `DEMO_HABILITADO=0`, solo rutas `/app/{client_id}`, `/api/salud`, `/api/estado`, `/api/vista-previa`, `/webhooks/shopify/uninstalled`) y abre un túnel HTTPS temporal con `cloudflared` (sin AWS, sin pey, sin costos).
   - Si el túnel reinicia con otra URL, el orquestador detecta el cambio automáticamente y resincroniza `application_url` y `redirect_urls`.
4. **Configuración e instalación (`4_config_e_instalacion`):**
   - Renderiza `shopify-app/shopify.app.monetta-staging.toml` (ignorado por git) desde `shopify.app.monetta-staging.toml.template`, nunca toca `shopify.app.monetta.toml` (producción).
   - Ejecuta `shopify app config validate` y `shopify app deploy --config monetta-staging --allow-updates`.
   - Si Shopify exige aprobación humana de versión o consentimiento de instalación (`requiere_aprobacion_shopify`), muestra exactamente qué aprobar y qué URL abrir; tras hacerlo, **reanuda con el mismo comando** sin duplicar apps ni instalaciones.
5. **Verificación embebida completa (`5_verificacion_panel_y_graphql`):**
   - Un HTTP 200 o un TOML generado **no bastan** para declarar conexión.
   - Comprueba `GET /app/<client_id>?shop=monetta-staging.myshopify.com` (HTTP 200, `<meta name="shopify-api-key">`, CSP `frame-ancestors` dinámico).
   - Si devuelve `pendiente_apertura_panel`, abre `panel_url` (`https://admin.shopify.com/store/monetta-staging/apps/<client_id>`) dentro del admin de Monetta staging para que App Bridge emita el token de sesión, el backend ejecute token exchange y grabe la prueba no sensible en `.monetta-staging/session-proof.json`. Luego re-ejecuta `make monetta-connect`.
   - Consulta por GraphQL (`shop { myshopifyDomain name currencyCode }` y `currentAppInstallation { accessScopes { handle } }`), comprueba que `/api/estado` devuelve `monetta-staging.myshopify.com`, y valida una vista previa de 3 tarjetas (`$100 -> $33.34, $33.33, $33.33`, tarifa `$45.00`) con **0 escrituras comerciales**.
   - Distingue estrictamente:
     - `integracion_lista_para_ensayo`: panel autenticado, dominio exacto `monetta-staging.myshopify.com`, moneda `MXN` y permiso `write_gift_cards` activo.
     - `panel_conectado_con_limitaciones`: panel autenticado en la tienda correcta, pero falta `write_gift_cards` o la moneda no es `MXN`.
6. **Resumen verificable y ciclo de vida (`6_resumen_y_estado`):**
   - Guarda estado no sensible en `.monetta-staging/state.json` (ignorado por git).

---

## 4. Detener o reiniciar la vista previa local

```bash
# Detener backend local de staging, túnel temporal y borrar secretos efímeros:
make monetta-stop

# Reiniciar y resincronizar automáticamente la nueva URL HTTPS:
make monetta-stop
TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging \
  make monetta-connect MONETTA_CONFIRM=--confirm-user-connect-monetta-staging
```

## 5. Qué reportar a Alexis al terminar

Entrega un resumen verificable con:
1. Enlace al panel embebido (`panel_url`).
2. Destino comprobado por GraphQL y por `/api/estado` (`monetta-staging.myshopify.com`), moneda y permisos efectivos.
3. Resultado exacto (`integracion_lista_para_ensayo` vs `panel_conectado_con_limitaciones`) y permisos faltantes si aplica.
4. Estado por paso (1 al 6) y confirmación de `escrituras_comerciales: 0`.
5. Si corre con servidor + túnel local: que el proceso sigue vivo mientras dure la sesión y cómo detenerlo (`make monetta-stop`) o reiniciarlo.
6. Recordatorio explícito: **esta conexión no emitió tarjetas ni procesó dinero.**
7. Si el servidor local arrancó con túnel: ruta del puente MCP para diseño (`mcp_bridge_file` en `.monetta-staging/runtime.json`, típicamente `.monetta-staging/mcp-bridge.json`). Ver [docs/MCP_DISENADOR.md](docs/MCP_DISENADOR.md#prueba-real-en-monetta-staging).
