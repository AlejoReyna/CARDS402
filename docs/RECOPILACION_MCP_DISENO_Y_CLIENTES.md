# Recopilación: MCP Diseñador, panel Shopify y guías por cliente

Documento maestro para armar después un sitio de documentación. Resume **arquitectura**, **despliegue en AWS**, **integración con el panel**, **trabajo realizado en staging Monetta** y **plantillas de configuración** para conectar el MCP en distintos asistentes.

Documentos relacionados (ya existentes):

| Documento | Contenido |
|-----------|-----------|
| [MCP_DISENADOR.md](./MCP_DISENADOR.md) | Referencia corta del servidor MCP |
| [DISENO_MARCA.md](./DISENO_MARCA.md) | Marca vs borrador vs snapshot de lote |
| [DESPLIEGUE.md](./DESPLIEGUE.md) | CDK por entorno |
| [CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md) | Staging `monetta-staging.myshopify.com` |
| [capturas-marca/PRUEBA_MCP_AWS_GROK.md](./capturas-marca/PRUEBA_MCP_AWS_GROK.md) | Evidencia HTTP MCP + diseño Grok |

---

## Propuesta de estructura para el sitio de docs

```
/docs
  /introduccion          Qué es Tarjetitas + qué hace el MCP (sin pagos)
  /arquitectura          Diagramas App / MCP / Dynamo / Shopify
  /diseno-marca          Modelo marca, lote, borrador, activos
  /mcp/herramientas      Las 7 tools + JSON de diseño
  /mcp/local             stdio + demo Café Nube
  /mcp/puente-monetta    Loopback + monetta-connect
  /mcp/aws               Lambda, bundle, token Bearer, deploy
  /mcp/panel-shopify     asistente_diseno + recargar app
  /mcp/clientes          Antigravity, Gemini, Claude, ChatGPT, Codex, OpenCode, Grok
  /mcp/limites           Imágenes, celebridades, 250 KiB, vista previa
  /evidencias            Pruebas pytest, scripts, capturas
```

---

## 1. Resumen ejecutivo

**Tarjetitas** emite tarjetas de regalo nativas de Shopify con cobro CoDi vía pey. El **MCP Diseñador** es un servidor aparte que expone **solo diseño** (colores, plantilla, dedicatoria, fondo opcional): **no** crea lotes, **no** cobra, **no** emite tarjetas ni escribe en Shopify.

Hay **tres formas** de usar el mismo código MCP:

| Modo | Transporte | Persistencia | Panel |
|------|------------|--------------|--------|
| **Demo local** | stdio | Memoria (`RepoMemoria`) | `make demo` → `/demo` |
| **Puente Monetta** | stdio + HTTP loopback al backend local de staging | Memoria del servidor `8766` | App Shopify vía túnel o AWS |
| **AWS staging/prod** | Streamable HTTP `POST /mcp` + Bearer | DynamoDB (`tarjetitas-staging`, ítem `MCP_BORRADOR`) | App embebida en `ApiUrl` |

Tras `guardar_borrador`, el comercio ve el diseño en Shopify al recargar la app: `GET /api/estado` devuelve `asistente_diseno` y el panel aplica el borrador en el canvas (banner verde).

---

## 2. Cronología de lo implementado y probado (staging Monetta)

Orden aproximado del trabajo en la rama `marca/editor-tarjetas-cafe-nube`:

1. **Servidor MCP local** (`make mcp-disenador`): 7 herramientas, stdio, tienda demo `cafe-nube-demo.myshopify.com`.
2. **Puente loopback** para Monetta: `scripts/monetta_connector.py` escribe `.monetta-staging/mcp-bridge.json`; rutas `/api/mcp/*` en `servidor_local.py` (solo `127.0.0.1`). Tests: `backend/tests/test_mcp_puente.py`.
3. **Quinta Lambda `McpDisenador`** en CDK (`backend/infra/stack.py`):
   - Handler: `tarjetitas.handlers.mcp_disenador.handler`
   - Bundle sin Docker: `scripts/bundle_mcp_lambda.sh` → `backend/build/mcp-lambda/`
   - Rutas API Gateway: `GET|POST|DELETE /mcp`, `GET /health/mcp`
   - Env: `TARJETITAS_MCP_ALMACEN=aws`, `TARJETITAS_MCP_IMAGEN=0`, `TARJETITAS_MCP_VISTA_PREVIA=0`, `MCP_HTTP_TOKEN=…`
4. **Deploy staging** (`make deploy-mcp-staging` con `MCP_HTTP_TOKEN` y región `us-east-2`).
5. **Prueba grabada Grok → AWS**: `scripts/prueba_mcp_aws_grok.py` → `docs/capturas-marca/PRUEBA_MCP_AWS_GROK.json` (`initialize`, `tools/list`, `opciones_diseno`, `proponer_diseno`, `validar_diseno`, `guardar_borrador`).
6. **Corrección Lambda lifespan**: nueva app ASGI por invocación (`handlers/mcp_disenador.py` + `stateless_http`); evita error de `StreamableHTTPSessionManager` en contenedor cálido.
7. **Panel embebido en AWS** (no túnel muerto):
   - `application_url` en `shopify.app.monetta-staging.toml` → `ApiUrl/app/{client_id}`
   - `client_secret` de la app de staging en Secrets Manager `tarjetitas/staging/app` → clave `apps.{client_id}`
   - Bump de env en Lambda App (`SECRETS_CACHE_BUST`) para invalidar caché de secretos
   - `shopify app deploy --config monetta-staging --allow-updates` (versión publicada ej. `tarjetitas-monetta-staging-4`)
8. **Sincronización MCP → panel Shopify**:
   - `Repo.meta_mcp_borrador` / `eliminar_mcp_borrador`
   - `GET /api/estado` → campo `asistente_diseno`
   - `POST /api/diseno/asistente/descartar` (permitido en staging solo lectura)
   - UI: `#asistente-diseno-banner` en `panel/index.html`, lógica en `panel.js` (`integrarAsistenteDiseno`)
9. **Diseño con fondo ilustrado** (mujer ficticia, estilo glamour; sin likeness de persona real): activo en Dynamo + borrador MCP con `fondo.activo_id`; ejemplo de activo servido en `GET /activos/{id}` (Lambda `tarjeta`).

**Valores de staging usados en pruebas** (no secretos):

| Concepto | Valor |
|----------|--------|
| Región AWS | `us-east-2` |
| ApiUrl / McpUrl | `https://zm93rnr8g4.execute-api.us-east-2.amazonaws.com` (+ `/mcp`) |
| Tienda | `monetta-staging.myshopify.com` |
| App Shopify `client_id` | `7d687cb75a2f5eb9f50c521f8a1c122a` |
| Tabla DynamoDB | `tarjetitas-staging` |
| Secreto app | `tarjetitas/staging/app` |
| Token HTTP MCP | Archivo local `.tarjetitas-local/mcp-staging-http-token` (**gitignore**, no versionar) |

---

## 3. Arquitectura

### 3.1 Vista general (producción / staging)

```mermaid
flowchart TB
  subgraph shopify [Shopify Admin]
    Panel[Panel embebido App Bridge]
  end
  subgraph aws [AWS us-east-2]
    APIGW[API Gateway HTTP]
    AppLambda[Lambda App]
    McpLambda[Lambda McpDisenador]
    TarjetaLambda[Lambda Tarjeta]
    DDB[(DynamoDB)]
    SM[Secrets Manager]
  end
  subgraph asistentes [Asistentes IA]
    ClienteMCP[Cliente MCP stdio o HTTP]
  end

  Panel -->|GET /app, /api/*| APIGW
  APIGW --> AppLambda
  AppLambda --> DDB
  AppLambda --> SM
  Panel -->|GET /activos/id| APIGW
  APIGW --> TarjetaLambda
  TarjetaLambda --> DDB

  ClienteMCP -->|POST /mcp Bearer| APIGW
  APIGW --> McpLambda
  McpLambda --> DDB
  McpLambda --> SM
```

### 3.2 Modo puente (desarrollo Monetta local)

```mermaid
sequenceDiagram
  participant MCP as MCP stdio local
  participant Bridge as Puente 127.0.0.1:8766
  participant Panel as Panel Shopify vía túnel
  participant Shop as Shopify OAuth

  Panel->>Bridge: token exchange + /api/estado
  MCP->>Bridge: /api/mcp/* Bearer puente
  Note over MCP,Bridge: Misma memoria RepoMemoria + borradores
  MCP-->>MCP: guardar_borrador en RAM
  Note over Panel: Recargar panel no lee RAM del puente si panel apunta a AWS
```

**Importante:** el puente comparte estado con el **backend local** en `8766`, no con la Lambda en AWS. Para ver borradores del MCP HTTP en Shopify, el panel debe usar **ApiUrl AWS** y Dynamo `MCP_BORRADOR`.

### 3.3 Datos en DynamoDB relevantes al MCP

| PK | SK | Uso |
|----|-----|-----|
| `TIENDA#{dominio}` | `META` | Marca guardada, instalación |
| `TIENDA#{dominio}` | `MCP_BORRADOR` | Borrador del asistente (`diseno` JSON + `actualizado`) |
| `ACTIVO#{id}` | `META` | Binario logo/fondo ≤ 250 KiB, `tienda` |

El panel **no** promueve automáticamente el borrador MCP a marca guardada; el comercio usa «Guardar marca» / «Usar en este lote» en el editor.

### 3.4 Mapa de código

| Ruta | Responsabilidad |
|------|-----------------|
| `backend/src/tarjetitas/mcp_disenador/servidor.py` | Registro de las 7 tools |
| `backend/src/tarjetitas/mcp_disenador/servidor_aws.py` | ASGI + auth Bearer + `/health/mcp` |
| `backend/src/tarjetitas/handlers/mcp_disenador.py` | Entrada Lambda + Mangum |
| `backend/src/tarjetitas/mcp_disenador/almacen.py` | Demo memoria + puente |
| `backend/src/tarjetitas/mcp_disenador/almacen_aws.py` | `AlmacenAws` → `Repo` Dynamo |
| `backend/src/tarjetitas/mcp_disenador/puente.py` | Auth loopback, borrador vía API |
| `backend/src/tarjetitas/mcp_disenador/imagen.py` | `generar_fondo`, filtros de prompt |
| `backend/src/tarjetitas/mcp_disenador/previa.py` | PNG Playwright (local) |
| `backend/src/tarjetitas/diseno.py` | `normalizar_diseno`, plantillas, paletas |
| `backend/src/tarjetitas/handlers/app.py` | Panel + `asistente_diseno` en `/api/estado` |
| `backend/src/tarjetitas/panel/panel.js` | Canvas, `integrarAsistenteDiseno` |
| `backend/infra/stack.py` | Lambda McpDisenador + rutas `/mcp` |
| `scripts/bundle_mcp_lambda.sh` | Empaquetado ARM64 |
| `scripts/prueba_mcp_aws_grok.py` | Smoke test JSON-RPC contra AWS |

### 3.5 Lambdas y rutas API Gateway (staging)

| Método y ruta | Lambda |
|---------------|--------|
| `GET /app/{client_id}` | App |
| `GET /assets/*` | App |
| `GET|POST /api/*` | App |
| `GET /activos/{activo_id}` | Tarjeta |
| `GET|POST|DELETE /mcp` | McpDisenador |
| `GET /health/mcp` | McpDisenador |

---

## 4. Herramientas MCP (contrato para el LLM)

El asistente **arma el JSON**; el servidor **valida y normaliza**. `proponer_diseno` puede devolver variantes **deterministas** a partir de palabras clave del brief (no llama a otro modelo).

| Tool | Descripción |
|------|-------------|
| `opciones_diseno` | Plantillas, tipografías, paletas preset, límites |
| `validar_diseno` | Normaliza un `diseno` + reporte contraste WCAG |
| `proponer_diseno` | Valida 1–3 propuestas del cliente |
| `paleta_desde_imagen` | Hex desde `activo_id` o base64 |
| `vista_previa` | PNG 1200×750 (requiere Playwright; **off** en Lambda por defecto) |
| `generar_fondo` | Requiere `TARJETITAS_MCP_IMAGEN=1` + `GEMINI_API_KEY` ( **off** en Lambda staging) |
| `guardar_borrador` | Persiste borrador de lote; en AWS → `MCP_BORRADOR` |

### Esquema de diseño (resumen)

- **plantillas:** `orbita` \| `jardin` \| `fiesta` \| `sello`
- **tipografías:** ver `dmod.TIPOGRAFIAS` en `diseno.py` (p. ej. `moderna`, `elegante`, `editorial`)
- **paleta:** tres colores `#RRGGBB`
- **nombre_visible:** ≤ 60 caracteres
- **dedicatoria:** ≤ 90 (solo lote, no marca guardada)
- **logo / fondo:** `{ presente, activo_id, … }`; activos ≤ **250 KiB**, PNG/JPEG/WebP

Instrucciones del servidor (resumen para prompts del asistente):

1. Llamar siempre primero `opciones_diseno`.
2. Proponer 1–3 variantes y pasar por `proponer_diseno` o `validar_diseno`.
3. Opcional: `vista_previa` (solo local con Playwright).
4. Si el comercio acepta: `guardar_borrador` con `tienda` correcta.
5. Decir al humano que **recargue la app Shopify** (o abra «Diseñar tarjeta») para ver el borrador.

### API del panel ligada al MCP (AWS)

```http
GET /api/estado
Authorization: Bearer <session Shopify>
```

Respuesta incluye, si existe borrador MCP:

```json
{
  "asistente_diseno": {
    "origen": "asistente",
    "actualizado": "2026-12-14T…",
    "diseno": { "...": "normalizado" }
  }
}
```

```http
POST /api/diseno/asistente/descartar
```

Elimina `MCP_BORRADOR` para esa tienda (no es cobro ni cambio de marca comercial).

---

## 5. Despliegue del MCP en AWS

### Prerrequisitos

- AWS CLI autenticado, región **`us-east-2`**
- `make setup`
- Token Bearer largo para MCP (no commitear)

### Comandos

```bash
# Generar token (ejemplo; guardar en .tarjetitas-local/mcp-staging-http-token)
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'

# Empaquetar dependencias MCP (mcp, mangum, pillow…) para ARM64
make bundle-mcp-lambda

# Desplegar stack staging completo (incluye App + McpDisenador)
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-staging-http-token)" \
CDK_DEFAULT_REGION=us-east-2 AWS_DEFAULT_REGION=us-east-2 \
make deploy-mcp-staging
```

Salidas CDK útiles: `ApiUrl`, `McpUrl`, `NombreTabla`, `NombreSecretoApp`.

### Autenticación HTTP

- Header: `Authorization: Bearer <MCP_HTTP_TOKEN>`
- Salud sin token: `GET {ApiUrl}/health/mcp`
- MCP: `POST {ApiUrl}/mcp` con cuerpo JSON-RPC (Streamable HTTP del SDK `mcp`)

### Prueba sin cliente gráfico

```bash
backend/.venv/bin/python scripts/prueba_mcp_aws_grok.py
# Lee MCP_HTTP_TOKEN o .tarjetitas-local/mcp-staging-http-token
# Escribe docs/capturas-marca/PRUEBA_MCP_AWS_GROK.json
```

Variables opcionales del script: `MCP_AWS_URL`, `MCP_TIENDA` (default `monetta-staging.myshopify.com`).

### Habilitar imagen o vista previa en Lambda (opcional, no hecho en staging)

En `stack.py` hoy: `TARJETITAS_MCP_IMAGEN=0`, `TARJETITAS_MCP_VISTA_PREVIA=0`. Para fondos con `generar_fondo` haría falta:

- Capa o contenedor con dependencias Gemini + `GEMINI_API_KEY` en env/secreto
- O generar fondo fuera de banda, subir activo a Dynamo (como en la prueba de fondo glamour) y referenciar `activo_id` en `guardar_borrador`

---

## 6. Panel Shopify + Monetta staging

### Conectar la app (solo bajo instrucción «conéctalo»)

Ver [CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md). Resumen:

```bash
TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging \
TARJETITAS_STAGING_CLIENT_ID=7d687cb75a2f5eb9f50c521f8a1c122a \
TARJETITAS_STAGING_URL=https://zm93rnr8g4.execute-api.us-east-2.amazonaws.com \
make monetta-connect MONETTA_CONFIRM=--confirm-user-connect-monetta-staging
```

Plantilla generada (gitignore): `shopify-app/shopify.app.monetta-staging.toml`.

Publicar URLs en Partner Dashboard:

```bash
cd shopify-app && shopify app deploy --config monetta-staging --allow-updates
```

### Secretos App en AWS

El panel `GET /app/{client_id}` exige que `client_id` exista en el JSON del secreto `tarjetitas/staging/app`:

```json
{
  "apps": {
    "<client_id>": "<client_secret shpss_…>"
  },
  "pey": { … },
  "llave_codigos": "…"
}
```

Tras actualizar Secrets Manager, las Lambdas App pueden seguir con caché en memoria → bump de variable de entorno en la Lambda App para forzar recarga.

### Flujo «diseño por asistente → comercio lo ve»

1. Asistente llama `guardar_borrador` (MCP AWS) con diseño validado.
2. Comercio abre o **recarga** Tarjetitas en Shopify.
3. Panel llama `GET /api/estado` → aplica `asistente_diseno` al canvas y muestra banner verde.
4. Comercio ajusta en «Diseñar tarjeta» o descarta sugerencia.

---

## 7. Configuración del MCP por cliente

Los clientes cambian nombres de archivo y formato; las **ideas** son siempre:

- **stdio:** `python -m tarjetitas.mcp_disenador` con `PYTHONPATH=backend/src`
- **HTTP remoto:** URL `{ApiUrl}/mcp` + header `Authorization: Bearer …`

Sustituye `/ruta/al/repo` y nunca versiones tokens ni `GEMINI_API_KEY`.

### 7.1 Cursor (y forks compatibles con `mcp.json`)

**Local demo:**

```json
{
  "mcpServers": {
    "tarjetitas-disenador": {
      "command": "/ruta/al/repo/backend/.venv/bin/python",
      "args": ["-m", "tarjetitas.mcp_disenador"],
      "cwd": "/ruta/al/repo",
      "env": {
        "PYTHONPATH": "backend/src",
        "TARJETITAS_MCP_ENTORNO": "demo"
      }
    }
  }
}
```

**AWS staging (HTTP):**

```json
{
  "mcpServers": {
    "tarjetitas-disenador-aws": {
      "url": "https://zm93rnr8g4.execute-api.us-east-2.amazonaws.com/mcp",
      "headers": {
        "Authorization": "Bearer TU_MCP_HTTP_TOKEN"
      }
    }
  }
}
```

**Monetta puente (stdio + bridge file tras `make monetta-connect`):**

```json
{
  "mcpServers": {
    "tarjetitas-disenador": {
      "command": "/ruta/al/repo/backend/.venv/bin/python",
      "args": ["-m", "tarjetitas.mcp_disenador"],
      "cwd": "/ruta/al/repo",
      "env": {
        "PYTHONPATH": "backend/src",
        "TARJETITAS_MCP_BRIDGE_FILE": ".monetta-staging/mcp-bridge.json",
        "TARJETITAS_MCP_ENTORNO": "staging",
        "TARJETITAS_MCP_TIENDAS_AUTORIZADAS": "monetta-staging.myshopify.com"
      }
    }
  }
}
```

En conversación, usa `tienda="monetta-staging.myshopify.com"` en cada tool.

### 7.2 Google Antigravity

Antigravity (IDE agente de Google) sigue el mismo patrón que **Gemini CLI / proyecto con MCP**: servidor definido por comando o URL en la configuración del workspace.

1. Clona/abre el repo y ejecuta `make setup`.
2. En la configuración MCP del proyecto (equivalente a `mcpServers`), pega el bloque **stdio demo** o **HTTP AWS** de la sección 7.1.
3. Para staging con tienda real y mismo proceso que el panel local, usa el bloque **puente** con `TARJETITAS_MCP_BRIDGE_FILE`.
4. Verifica en el panel de MCP que aparezcan las 7 herramientas (`opciones_diseno`, …).

Si Antigravity solo admite servidores por URL, usa exclusivamente el endpoint **HTTP AWS** con Bearer.

### 7.3 Gemini CLI

Copia el ejemplo del repo:

```bash
cp .gemini/settings.json.example .gemini/settings.json
# Edita rutas absolutas y, si aplica, TARJETITAS_MCP_ENTORNO / BRIDGE_FILE
```

El archivo de ejemplo arranca stdio en modo `demo`. Para AWS, sustituye el servidor por uno con `url` + `headers` si tu versión del CLI lo soporta; si no, mantén stdio apuntando al mismo código pero con variables que usen `TARJETITAS_MCP_ALMACEN=aws` **no** aplica en stdio local (el almacén AWS se activa en Lambda). Para persistir en Dynamo desde tu máquina, usa el cliente HTTP contra `McpUrl` (script de prueba o extensión MCP HTTP).

### 7.4 Claude Desktop / Claude Code

Archivo típico: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS).

```json
{
  "mcpServers": {
    "tarjetitas-disenador": {
      "command": "/ruta/al/repo/backend/.venv/bin/python",
      "args": ["-m", "tarjetitas.mcp_disenador"],
      "env": {
        "PYTHONPATH": "/ruta/al/repo/backend/src",
        "TARJETITAS_MCP_ENTORNO": "demo"
      }
    }
  }
}
```

Claude Code: configuración de MCP en `.claude/settings.json` o comando `claude mcp add` según versión — mismos `command`/`args`/`env`.

Para **HTTP remoto**, algunas versiones aceptan `type: http` / `url` / `headers`; usa el mismo `McpUrl` y token que Cursor.

### 7.5 ChatGPT (Desktop / Team con conectores MCP)

La disponibilidad de MCP remoto en ChatGPT evoluciona por canal (Desktop, Team, Developer mode). Patrón recomendado:

1. Crear conector MCP personalizado con URL: `https://…/mcp`
2. Autenticación: **Bearer token** = `MCP_HTTP_TOKEN`
3. Probar listado de herramientas; si el cliente solo habla SSE, confirmar compatibilidad con **Streamable HTTP** del SDK MCP 2.x (puede requerir proxy en algunos clientes).

Prompt sugerido para el GPT:

> Eres diseñador de tarjetas Tarjetitas. Usa solo las herramientas MCP. Siempre `opciones_diseno` primero. Tienda: `monetta-staging.myshopify.com`. Tras validar, `guardar_borrador` y pide al usuario recargar la app Shopify.

### 7.6 OpenAI Codex (CLI)

En `~/.codex/config.toml` (o el path que use tu instalación), bloque `mcp_servers` con el mismo esquema de **command + args + env** que Claude/Cursor para stdio local.

Para AWS, si tu build de Codex admite servidores HTTP, define URL y header Bearer equivalentes al bloque Cursor HTTP.

Documentación de referencia: [OpenAI Codex MCP](https://github.com/openai/codex) (verificar sintaxis exacta de la versión instalada).

### 7.7 OpenCode

OpenCode usa configuración JSON/YAML del proyecto (p. ej. `opencode.json`) con sección `mcp` / `servers`:

```json
{
  "mcp": {
    "tarjetitas-disenador": {
      "type": "stdio",
      "command": ["backend/.venv/bin/python", "-m", "tarjetitas.mcp_disenador"],
      "cwd": ".",
      "env": {
        "PYTHONPATH": "backend/src",
        "TARJETITAS_MCP_ENTORNO": "demo"
      }
    }
  }
}
```

Ajusta keys (`mcp` vs `mcpServers`) según la versión de OpenCode; el comando y env son los mismos.

### 7.8 Grok (bot / asistente xAI / Grok en IDE)

- **Grok dentro de Cursor u otro IDE con MCP:** misma config que §7.1 (stdio o HTTP AWS).
- **Grok standalone sin MCP nativo:** no hay contrato único público equivalente a stdio; opciones:
  1. Exponer solo el endpoint HTTP (`POST /mcp`) desde un **cliente puente** que traduzca chat → JSON-RPC (script propio).
  2. Usar `scripts/prueba_mcp_aws_grok.py` como plantilla de llamadas `tools/call`.
  3. Operar en modo **demo local**: stdio + `make mcp-disenador` y pegar el JSON de diseño al panel manualmente (solo pruebas).

Instrucciones de sistema sugeridas para Grok cuando tenga MCP:

> No cobres ni emitas tarjetas. Diseña con `opciones_diseno` → `proponer_diseno` → `guardar_borrador`. No uses nombres de celebridades ni pidas rostros identificables en `generar_fondo`. Tras guardar, el comercio recarga la app Tarjetitas en Shopify.

---

## 8. Variables de entorno (referencia completa)

| Variable | Dónde | Efecto |
|----------|--------|--------|
| `PYTHONPATH=backend/src` | Cliente stdio | Imports |
| `TARJETITAS_MCP_ENTORNO` | Cliente | `demo` → solo Café Nube; `staging` + lista → tiendas reales |
| `TARJETITAS_MCP_TIENDAS_AUTORIZADAS` | Cliente / Lambda | CSV `*.myshopify.com` |
| `TARJETITAS_MCP_BRIDGE_FILE` | Cliente stdio | JSON puente Monetta |
| `TARJETITAS_MCP_ALMACEN` | Lambda | `aws` → Dynamo |
| `TARJETITAS_MCP_IMAGEN` | Lambda / local | `1` → `generar_fondo` real |
| `TARJETITAS_MCP_VISTA_PREVIA` | Lambda / local | `1` → `vista_previa` en Lambda (Chromium) |
| `TARJETITAS_MCP_IMAGEN_MODELO` | Local | Modelo Gemini Imagen |
| `GEMINI_API_KEY` | Local | Generación de fondo |
| `MCP_HTTP_TOKEN` | Lambda + cliente HTTP | Bearer obligatorio en `/mcp` |
| `ENTORNO` | Lambda | `staging` / `simulacion` / `produccion` |
| `TIENDAS_AUTORIZADAS` | Lambda App/MCP | Allowlist tiendas |

---

## 9. Límites legales y técnicos (imágenes y fondos)

- **Prompts prohibidos** en `generar_fondo` (`imagen.py`): logos, marcas, **personas reales / celebridades / rostros**, texto en imagen.
- No generar imitaciones de **Karely Ruiz** ni de otra persona pública: usar personajes **ficticios** o fondos abstractos.
- Activos: máx. **250 KiB** tras normalización; hasta **18 MP**.
- En AWS staging, `generar_fondo` está **deshabilitado**; publicar fondo = subir activo + `guardar_borrador` con `fondo.activo_id` (operación de despliegue/controlada).

---

## 10. Pruebas automatizadas

| Archivo | Qué cubre |
|---------|-----------|
| `tests/test_mcp_disenador.py` | Tools, validación, demo |
| `tests/test_mcp_puente.py` | Puente loopback Monetta |
| `tests/test_mcp_aws.py` | Repo `mcp_borrador` |
| `tests/test_flujo.py` | `asistente_diseno` en `/api/estado` |
| `tests/test_diseno_marca.py` | Marca y reglas de diseño |
| `tests/test_diseno_browser.py` | Playwright panel |

Comandos útiles:

```bash
cd backend && .venv/bin/pytest -q tests/test_mcp_disenador.py tests/test_mcp_puente.py tests/test_mcp_aws.py
cd backend && .venv/bin/pytest -q tests/test_flujo.py::test_estado_expone_borrador_del_asistente_mcp
EXIGIR_PLAYWRIGHT=1 .venv/bin/pytest -q tests/test_diseno_marca.py tests/test_diseno_browser.py
make test
```

---

## 11. Make targets relacionados

| Comando | Acción |
|---------|--------|
| `make setup` | `backend/.venv` |
| `make demo` | Panel demo `127.0.0.1:8765/demo` |
| `make mcp-disenador` | MCP stdio |
| `make bundle-mcp-lambda` | `backend/build/mcp-lambda/` |
| `make deploy-mcp-staging` | CDK deploy staging + MCP |
| `make monetta-connect` | Staging Shopify (solo «conéctalo») |
| `make monetta-stop` | Detiene túnel y borra puente |

---

## 12. Seguridad y secretos

- **Nunca** versionar: `client_secret`, `MCP_HTTP_TOKEN`, `GEMINI_API_KEY`, tokens Shopify, `.monetta-staging/`, `.tarjetitas-local/`, `shopify.app.monetta-staging.toml` generado.
- MCP en AWS: **solo** diseño + borrador + activos de esa tienda; sin rutas de emisor/pey en la Lambda MCP.
- Puente: solo **loopback** + Bearer efímero escrito por el conector.
- Staging comercial: `staging_solo_lectura` bloquea cobros y POST `/api/marca`; **sí** permite leer estado y descartar sugerencia del asistente.

---

## 13. Ejemplo de sesión completa (AWS + Shopify)

1. Configurar cliente MCP con HTTP + Bearer (§7.1).
2. Usuario: «Diseña tarjeta cálida para Monetta staging, plantilla sello, dedicatoria corta».
3. Asistente:
   - `opciones_diseno()`
   - `proponer_diseno(tienda="monetta-staging.myshopify.com", descripcion="…", propuestas=[{...}])`
   - `guardar_borrador(tienda="monetta-staging.myshopify.com", diseno={...})`
4. Comercio recarga **Tarjetitas Monetta Staging** en Shopify.
5. Ve banner verde + canvas actualizado; opcionalmente «Descartar sugerencia».

Evidencia JSON de una corrida real: [PRUEBA_MCP_AWS_GROK.json](./capturas-marca/PRUEBA_MCP_AWS_GROK.json).

---

## 14. Pendientes / mejoras para la doc pública

- [ ] Página interactiva «Probar MCP» (solo `health/mcp` + ejemplo curl)
- [ ] Habilitar `generar_fondo` en Lambda con secreto Gemini y documentar costos
- [ ] Script formal `publicar_fondo_staging.py` (activo + borrador) en `scripts/`
- [ ] Vídeo corto: asistente guarda borrador → recarga Shopify
- [ ] Actualizar README raíz: stack **5 Lambdas** (incluye McpDisenador)

---

*Última ampliación: diciembre 2026 — rama marca/MCP staging Monetta.*