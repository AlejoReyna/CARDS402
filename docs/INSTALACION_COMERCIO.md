# Instalación de Tarjetitas en un comercio (Shopify)

Guía reutilizable para integrar el panel embebido en **cualquier tienda** sin modificar catálogo, productos, colecciones ni pedidos existentes. La app solo usa el alcance `write_gift_cards` y escribe en **DynamoDB + Secrets Manager** (instalación, marca, lotes, tarjetas).

**Monetta producción:** ver también [comercios/MONETTA_PRODUCCION.md](./comercios/MONETTA_PRODUCCION.md).

---

## Qué sí y qué no toca la integración

| Sí hace | No hace |
|---------|---------|
| Instalar app embebida en Admin | Crear, editar o borrar productos |
| Guardar marca (logo/colores/nombre visible) en backend | Cambiar temas, menús ni páginas de la tienda |
| Emitir **tarjetas de regalo nativas** tras cobro autorizado | `read_customers`, órdenes borrador masivas, inventario |
| Webhook `app/uninstalled` (limpia instalación en backend) | Acceso al catálogo vía API de productos |

---

## Arquitectura de URL por comercio

Cada comercio tiene:

1. **Un stack AWS** (recomendado: un entorno `produccion` dedicado o multi-tenant con `TIENDAS_AUTORIZADAS`).
2. **Una app custom de Shopify** (distribución personalizada, una tienda o Plus según contrato).
3. **URL fija del panel:**

```text
https://{ApiUrl}/app/{client_id}?shop={tienda}.myshopify.com
```

Ejemplos de rutas en el mismo host:

| Ruta | Uso |
|------|-----|
| `GET /app/{client_id}` | Panel embebido (HTML + App Bridge) |
| `GET\|POST /api/*` | API autenticada con sesión Shopify |
| `GET /activos/{id}` | Logo/fondo de marca (binario aislado) |
| `POST /webhooks/shopify/uninstalled` | Desinstalación |
| `POST /mcp` | MCP Diseñador (opcional, Bearer) |

El dominio público de la tienda (`monetta.mx`) **no** sustituye a `{tienda}.myshopify.com` en OAuth; el comercio abre la app desde **Admin de Shopify**.

---

## Pasos estándar (cualquier negocio)

### Fase A — Infraestructura AWS

1. **Región** acordada (ej. `us-east-2`).
2. **Empaquetar MCP** (incluido en el stack): `make bundle-mcp-lambda`.
3. **Desplegar CDK** con entorno `produccion` (o `staging` para pruebas):

```bash
# Instalación inicial: sin cobro ni emisión real hasta piloto explícito
export MCP_HTTP_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
# Guardar MCP_HTTP_TOKEN en gestor de secretos local (.tarjetitas-local/, 0600)

cd backend
npx aws-cdk@2 deploy -c entorno=produccion \
  -c tiendas_autorizadas=SU-TIENDA.myshopify.com \
  -c mcp_http_token="$MCP_HTTP_TOKEN" \
  --require-approval never
```

4. Anotar outputs: **`ApiUrl`**, **`NombreSecretoApp`**, **`NombreTabla`**, **`McpUrl`**.
5. **Secreto `tarjetitas/produccion/app`** (conservar `llave_codigos` generada por CDK):
   - `apps`: `{ "<client_id>": "<client_secret shpss_…>" }`
   - `pey`: solo cuando habilites cobro real (`api_key`, `webhook_secret`, `bank_account_id`)

### Fase B — App en Shopify Partners

1. Crear app **custom** (distribución personalizada).
2. Alcance mínimo: `write_gift_cards`.
3. Copiar plantilla `shopify-app/shopify.app.monetta.toml` → `shopify.app.<comercio>.toml` (no versionar secretos).
4. Sustituir:
   - `CLIENT_ID_MONETTA_PROD` → `client_id` real
   - `API_URL_PROD` → `ApiUrl` del deploy
5. Publicar configuración:

```bash
cd shopify-app
shopify app deploy --config <comercio> --allow-updates
```

6. **Instalar en la tienda** con el enlace de instalación de Partners (OAuth). Solo el dueño/admin autorizado.

### Fase C — Marca en el panel (logo y paleta)

Tras la primera apertura de la app (token exchange automático):

**Opción 1 — Desde el panel (recomendado)**

1. Ir a **Diseñar tarjeta**.
2. Nombre visible, paleta (primer color = acento del panel), **Subir logo**.
3. **Guardar marca** (`POST /api/marca`). Requiere entorno **sin** `staging_solo_lectura`.

**Opción 2 — Sembrado operativo (solo metadatos de tienda)**

```bash
# Archivo JSON sin secretos: config/comercios/ejemplo.marca.json
backend/.venv/bin/python scripts/sembrar_marca_tienda.py \
  --tabla tarjetitas-produccion \
  --tienda SU-TIENDA.myshopify.com \
  --archivo config/comercios/su-comercio.marca.json \
  --region us-east-2
```

Esto actualiza únicamente el ítem `TIENDA#{dominio}` (marca/diseno). **No** toca productos Shopify.

### Fase D — Verificación sin cobros

1. Abrir app en Admin → cabecera muestra **nombre y colores del comercio** (no «Tarjetitas» como título).
2. Pegar destinatarios de prueba → **Ver reparto y tarifa** (`POST /api/vista-previa`, sin escritura de lote si solo lectura).
3. Prueba MCP opcional: `guardar_borrador` → recargar app → banner de asistente.

### Fase E — Piloto con dinero real (opcional, posterior)

Solo con autorización escrita del comercio. Ver [DESPLIEGUE.md](./DESPLIEGUE.md) y [MONETTA.md](./MONETTA.md):

- Redesplegar con `-c operacion_real_habilitada=1`, cobro/emisión, `piloto_habilitado=1`, topes, `operadores_autorizados`.
- Registrar webhook pey.
- Probar `giftCardCreate` y desactivar tarjetas de prueba.

---

## Cabecera del panel (white-label)

A partir de la marca guardada (o borrador MCP pendiente):

- Título = **nombre visible** del comercio.
- Ícono = **logo** (`logo_url` o activo subido).
- Acento UI = **primer color** de la paleta.
- En **producción** no aparece el aviso «staging solo lectura».
- El subtítulo genérico pasa a: *«Tarjetas de regalo con un solo pago CoDi.»* (sin nombre del producto).

---

## Checklist por comercio

- [ ] `TIENDAS_AUTORIZADAS` incluye el dominio `.myshopify.com` exacto
- [ ] `apps.{client_id}` en Secrets Manager
- [ ] `shopify app deploy` con `application_url` = `{ApiUrl}/app/{client_id}`
- [ ] Instalación OAuth completada (una vez)
- [ ] Marca sembrada o guardada desde el panel
- [ ] Documentar `ApiUrl` y contacto operador para piloto
- [ ] Confirmar con el comercio: **cero cambios en catálogo**

---

## Referencias

- [DISENO_MARCA.md](./DISENO_MARCA.md)
- [MCP_DISENADOR.md](./MCP_DISENADOR.md)
- [RECOPILACION_MCP_DISENO_Y_CLIENTES.md](./RECOPILACION_MCP_DISENO_Y_CLIENTES.md)