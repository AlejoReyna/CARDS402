# Servidor MCP «Diseñador de tarjetas»

Expone el editor de diseño de Tarjetitas como herramientas MCP para que un LLM (Gemini CLI, Claude, Cursor) **proponga y valide** diseños y genere vistas previas. Usa el **mismo backend** que el panel para cotizar, cobrar CoDi (push o QR), listar regalos y exportar entregas. No sustituye la sesión OAuth de Shopify ni sube archivos binarios: el CSV va **pegado como texto**.

> Documentación extendida (arquitectura AWS, staging Monetta, panel `asistente_diseno`, configuración por cliente): [RECOPILACION_MCP_DISENO_Y_CLIENTES.md](./RECOPILACION_MCP_DISENO_Y_CLIENTES.md).

## Qué hace

| Herramienta | Uso |
|---|---|
| `opciones_diseno` | Primera lectura: plantillas, tipografías, paletas, límites. |
| `validar_diseno` | Normaliza un JSON de diseño o devuelve errores en español + contraste ≥ 4.5:1. |
| `proponer_diseno` | El LLM cliente arma el JSON; el servidor valida 1–3 variantes (no llama a ningún modelo). |
| `paleta_desde_imagen` | Tres hex + base de logo desde `activo_id` o base64 (como «Extraer paleta del logo»). |
| `vista_previa` | PNG con el renderizador del panel, marca **VISTA PREVIA** y `•••• EJEM`. |
| `generar_fondo` | Solo con `TARJETITAS_MCP_IMAGEN=1`; guarda activo `fondo` tras validar. |
| `guardar_borrador` | Solo el borrador «Diseño de este lote» en memoria demo; no toca marca ni lotes. |

### Operación (mismo flujo que la app)

| Herramienta | Uso |
|---|---|
| `consultar_panel` | Topes, tarifa, `qr_habilitado`, borrador MCP, staging solo lectura. |
| `parsear_destinatarios` | Valida CSV/TSV pegado (ChatGPT no adjunta archivos). |
| `cotizar_regalo` | Reparto + tarifa + `cotizacion_token` («Ver reparto y tarifa»). |
| `autorizar_cobro_codi` | Un cobro CoDi por la tarifa; devuelve `qr_svg` / `qr_string` si aplica. |
| `listar_regalos` / `consultar_regalo` | Estados, enlaces `/t/...`, mensajes de entrega. |
| `exportar_entregas_csv` | Contenido del CSV en el resultado (códigos enmascarados por defecto). |

**ChatGPT:** reconecta el plugin MCP tras desplegar; pega destinatarios con `parsear_destinatarios` o `texto_destinatarios` en `cotizar_regalo`. Muestra `qr_svg` al comercio cuando no hay celular de cobro. En AWS, `vista_previa` PNG sigue deshabilitada: usa `cotizar_regalo` (`diseno_aplicado`, `urls_activos`) o `guardar_borrador` + recargar la app.

## Arranque local

```bash
make setup
make mcp-disenador
```

Equivalente:

```bash
cd backend && PYTHONPATH=src .venv/bin/python -m tarjetitas.mcp_disenador
```

Transporte: **stdio** (Model Context Protocol).

## Conectar clientes

### Gemini CLI

Copia `.gemini/settings.json.example` a `.gemini/settings.json` y ajusta la ruta del proyecto. **No** guardes llaves en el repositorio.

### Cursor / Claude Desktop

Fragmento `mcpServers` (valores de ejemplo, sin secretos):

```json
{
  "mcpServers": {
    "tarjetitas-disenador": {
      "command": "/ruta/al/backend/.venv/bin/python",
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

## Variables de entorno

| Variable | Efecto |
|---|---|
| `PYTHONPATH=backend/src` | Obligatoria para importar `tarjetitas`. |
| `TARJETITAS_MCP_ENTORNO` | Por defecto `demo`: solo `cafe-nube-demo.myshopify.com`. Otro valor exige lista de tiendas. |
| `TARJETITAS_MCP_TIENDAS_AUTORIZADAS` | Lista separada por comas de dominios `*.myshopify.com`. |
| `TARJETITAS_MCP_IMAGEN` | `1` habilita `generar_fondo`. |
| `GEMINI_API_KEY` | Solo para generación real de imagen (nunca versionar). |
| `TARJETITAS_MCP_IMAGEN_MODELO` | Modelo Imagen de Gemini (opcional). |
| `EXIGIR_PLAYWRIGHT=1` | En pytest, exige prueba de `vista_previa` con navegador. |

## MCP en AWS (staging / simulación / producción)

El mismo diseñador puede desplegarse como **quinta Lambda** del stack CDK (`McpDisenador`), con protocolo **Streamable HTTP** en `{ApiUrl}/mcp` y salud en `{ApiUrl}/health/mcp`.

```bash
# Token obligatorio (no versionar). Ejemplo staging Monetta:
cd backend && npx aws-cdk@2 deploy -c entorno=staging \
  -c mcp_http_token="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

Tras el deploy, anota el output **McpUrl** y configura el cliente MCP con transporte HTTP (no stdio), por ejemplo en Cursor:

```json
{
  "mcpServers": {
    "tarjetitas-disenador-aws": {
      "url": "https://xxxx.execute-api.us-east-2.amazonaws.com/mcp",
      "headers": {
        "Authorization": "Bearer TU_MCP_HTTP_TOKEN"
      }
    }
  }
}
```

| En AWS | Comportamiento |
|--------|----------------|
| Marca / activos / borrador | Misma tabla DynamoDB que el panel (`Repo`, ítem `MCP_BORRADOR` por tienda). |
| `vista_previa` | Deshabilitada por defecto (sin Chromium en Lambda). |
| `generar_fondo` | Deshabilitado (`TARJETITAS_MCP_IMAGEN=0`). |
| Cobros / emisión | Sin rutas ni permisos de emisor en esta Lambda. |

En **simulación**, la tienda MCP permitida sigue siendo `cafe-nube-demo.myshopify.com`. En **staging**, respeta `TIENDAS_AUTORIZADAS` (p. ej. `monetta-staging.myshopify.com`).

## Gemini con la tienda de un comercio (diciembre 2026)

- **App de Gemini (gemini.google.com, «Custom apps»):** Google solo la ofrece a personas de 18 años o más **en Estados Unidos**, con cuenta personal, en inglés y con historial activo. Además pide OAuth o registro dinámico de cliente; este servidor usa un token Bearer fijo. Desde México no sirve para la demo.
- **Gemini CLI:** Google la reemplazó por **Antigravity CLI** el 18 de junio de 2026 para cuentas personales.
- **Antigravity (CLI o IDE de Google, con Gemini):** sí admite un servidor MCP remoto con encabezado `Authorization`. Archivo global `~/.gemini/config/mcp_config.json`, clave `serverUrl` (no `httpUrl`), sin comentarios en el JSON:

```json
{
  "mcpServers": {
    "cards402-disenador": {
      "serverUrl": "https://{ID}.execute-api.us-east-2.amazonaws.com/mcp",
      "headers": {
        "Authorization": "Bearer TOKEN_DE_LA_TIENDA"
      }
    }
  }
}
```

Usa el token **de la tienda** (`scripts/comercios.py token-mcp --entorno produccion --tienda <dominio>.myshopify.com`), nunca `MCP_HTTP_TOKEN`, que ve todas las tiendas. Comprueba con `/mcp` en Antigravity que aparezcan las herramientas antes de grabar.

## ChatGPT con la tienda de un comercio

ChatGPT (web, plan de pago) solo conecta servidores MCP con OAuth o sin autenticación; no manda encabezados propios. Por eso el token **del comercio** también se acepta en la URL:

```text
https://{ID}.execute-api.us-east-2.amazonaws.com/mcp?token=TOKEN_DE_LA_TIENDA
```

En chatgpt.com/plugins: **+** → «Add custom MCP server» → esa URL → «No authentication» → aceptar el aviso → crear e instalar el plugin.

- El token interno `MCP_HTTP_TOKEN` **nunca** se acepta en la URL (responde 401).
- El token en la URL queda visible en la configuración de ChatGPT y puede aparecer en registros. Solo da acceso a las herramientas de diseño de esa tienda. Revócalo al terminar con `scripts/comercios.py token-mcp --entorno produccion --tienda <dominio> --revocar`.

## Grok Bot con la tienda de un comercio

Grok Bot (app de escritorio de xAI) sí manda encabezados propios, así que no hace falta poner el token en la URL:

1. **Connect apps** en la barra lateral → hasta abajo, **Add a custom connector**.
2. Nombre `Cards402`, tipo remoto HTTPS, URL `https://{ID}.execute-api.us-east-2.amazonaws.com/mcp`.
3. Encabezado `Authorization` con valor `Bearer TOKEN_DE_LA_TIENDA` (el que da `scripts/comercios.py token-mcp`, nunca `MCP_HTTP_TOKEN`).
4. **Add plugin** para guardar.

En grok.com/connectors: **New Connector** → **Custom** → URL. Si ahí no aparece la opción de encabezados, usa la URL con `?token=` de la sección de ChatGPT.

- Grok Bot corre en su propia computadora en la nube: el servidor tiene que estar desplegado y ser público (no sirve `localhost`).
- En un plan de equipo, un administrador puede bloquear servidores MCP propios.
- Revoca el token al terminar, igual que con ChatGPT.

## Prueba real en Monetta staging (local)

Con el panel conectado a `monetta-staging.myshopify.com`, el backend local de staging y el MCP pueden compartir **el mismo estado en memoria** vía un puente solo loopback (sin pasar por el túnel HTTPS ni exponer pagos).

1. Conecta staging (orden explícita «conéctalo»): `make monetta-connect` según [CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md).
2. El conector escribe `.monetta-staging/mcp-bridge.json` (`0600`, ignorado por git) con:
   - `backend_url`: `http://127.0.0.1:8766` (loopback, no la URL de cloudflared)
   - `tienda`: `monetta-staging.myshopify.com`
   - `token`: secreto efímero del puente
3. Configura el cliente MCP (Cursor / Gemini):

```json
{
  "mcpServers": {
    "tarjetitas-disenador": {
      "command": "backend/.venv/bin/python",
      "args": ["-m", "tarjetitas.mcp_disenador"],
      "cwd": ".",
      "env": {
        "PYTHONPATH": "backend/src",
        "TARJETITAS_MCP_BRIDGE_FILE": ".monetta-staging/mcp-bridge.json",
        "TARJETITAS_MCP_ENTORNO": "staging"
      }
    }
  }
}
```

4. Usa siempre `tienda="monetta-staging.myshopify.com"` en las herramientas.
5. `validar_diseno` / `proponer_diseno` leen la **marca guardada** del mismo proceso que atiende el panel (tras abrir la app y completar token exchange).
6. `guardar_borrador` y activos de diseño (`generar_fondo` → `POST` puente) viven en ese servidor: **cobros y emisión siguen bloqueados**; la marca guardada del panel no se escribe por MCP.
7. Al cerrar: `make monetta-stop` borra secretos y el archivo del puente.

**Panel (Shopify o demo):** tras `guardar_borrador`, el borrador queda en DynamoDB (`MCP_BORRADOR`). Al abrir o recargar la app, `GET /api/estado` incluye `asistente_diseno` y el panel aplica ese diseño en la vista previa (banner verde + canvas). «Descartar sugerencia» llama a `POST /api/diseno/asistente/descartar`.

**Qué no hace el puente:** no sustituye App Bridge ni llama a Shopify desde el MCP.

## Límites honestos

- **Modo demo:** datos en memoria; la tienda ficticia es Café Nube (`cafe-nube-demo.myshopify.com`). No hay DynamoDB ni Shopify real.
- **IA solo propone:** todo diseño pasa por `normalizar_diseno()` y `validar_activo()` en el servidor.
- **Generación de imagen:** con `TARJETITAS_MCP_IMAGEN=1` y `GEMINI_API_KEY`, la integración con la API de Google **no se verificó aquí** contra una llave real; las pruebas usan `ProveedorFalso`.
- **Vista previa:** requiere Chromium de Playwright instalado (`playwright install chromium`).

## Ejemplo de conversación

**Usuario:** Diseña una tarjeta navideña para Café Nube.

**Flujo sugerido para el asistente:**

1. Llamar `opciones_diseno`.
2. Armar 1–3 JSON con plantilla `fiesta` o `sello`, paleta `bosque`/`noche`, dedicatoria corta.
3. `proponer_diseno(tienda="cafe-nube-demo.myshopify.com", descripcion="navideña cálida cafetería", propuestas=[...])`.
4. `vista_previa` con la variante elegida.
5. Si el comercio confirma: `guardar_borrador` (solo borrador del lote en demo).

El humano sigue usando el panel para promover a marca guardada, reparto y cobro CoDi.