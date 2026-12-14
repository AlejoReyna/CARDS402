# Monetta · Producción (`monetta.mx`)

Tienda pública: **monetta.mx**  
Dominio canónico Shopify (OAuth / API): **`monetta-2.myshopify.com`** (Admin `monetta-2` → Configuración → Dominios; tienda pública **monetta.mx**).

App custom: plantilla `shopify-app/shopify.app.monetta.toml` (no mezclar con `monetta-staging`).

---

## URL específica del panel (plantilla)

Tras el deploy de `TarjetitasProduccion`, reemplaza valores reales:

```text
ApiUrl:     https://{ID}.execute-api.us-east-2.amazonaws.com
Panel:      https://{ID}.execute-api.us-east-2.amazonaws.com/app/{CLIENT_ID}?shop=monetta-2.myshopify.com
MCP:        https://{ID}.execute-api.us-east-2.amazonaws.com/mcp
Desinstalar: https://{ID}.execute-api.us-east-2.amazonaws.com/webhooks/shopify/uninstalled
```

`application_url` en Partners debe ser exactamente:

```text
https://{ID}.execute-api.us-east-2.amazonaws.com/app/{CLIENT_ID}
```

---

## Deploy inicial Monetta (solo instalación, sin cobros)

Mismos pasos que [INSTALACION_COMERCIO.md](../INSTALACION_COMERCIO.md), con:

```bash
make bundle-mcp-lambda
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-produccion-http-token)" \
CDK_DEFAULT_REGION=us-east-2 AWS_DEFAULT_REGION=us-east-2 \
make deploy-produccion-instalacion
```

Variables CDK usadas:

- `entorno=produccion`
- `tiendas_autorizadas=monetta-2.myshopify.com`
- `operacion_real_habilitada=0` (defecto)
- `staging_solo_lectura=0` (defecto en producción)

**No ejecutar** `make monetta-connect` en producción (reservado a `monetta-staging`).

---

## Logo y paleta Monetta

1. Obtener logo oficial (PNG/WebP, fondo transparente preferible), hospedado en **HTTPS** o subirlo como activo tras instalar la app.
2. Copiar `config/comercios/monetta.produccion.marca.json.example` → archivo local ignorado por git.
3. Ajustar `nombre_visible`, `paleta` (3 hex de marca Monetta) y `logo_url` si aplica.
4. Sembrar **después** de la primera instalación OAuth (debe existir ítem `TIENDA#monetta-2.myshopify.com`):

```bash
backend/.venv/bin/python scripts/sembrar_marca_tienda.py \
  --tabla tarjetitas-produccion \
  --tienda monetta-2.myshopify.com \
  --archivo config/comercios/monetta.produccion.marca.json \
  --region us-east-2
```

5. Recargar la app en Admin.

Alternativa: el comercio usa **Diseñar tarjeta → Guardar marca** (requiere producción sin solo lectura).

---

## Instalación en la tienda (resumen ejecutivo)

App Dev Dashboard **CARDS402** (`client_id` `6122a03d94f0e81070617ac6e9f71f4b`). El enlace genérico `install_custom_app` devuelve `invalid_link` hasta activar **distribución personalizada** en Dev Dashboard → CARDS402 → **Configuración → Distribución** → tienda `monetta-2.myshopify.com` y usar el enlace que genera Shopify.

| Paso | Acción | Toca catálogo |
|------|--------|----------------|
| 1 | Deploy CDK `produccion` + secreto `apps` | No |
| 2 | `shopify app deploy --config monetta` | No |
| 3 | Distribución personalizada + enlace de instalación → admin **monetta-2** | No |
| 4 | Abrir app → token exchange automático | No |
| 5 | Sembrar o guardar marca | No |
| 6 | (Más tarde) Piloto CoDi + gift cards | Solo crea gift cards, no productos |

---

## Separación de entornos

| | Staging | Producción Monetta |
|--|---------|-------------------|
| Tienda | `monetta-staging.myshopify.com` | `monetta-2.myshopify.com` (`monetta.mx`) |
| TOML | `shopify.app.monetta-staging.toml` | `shopify.app.monetta.toml` |
| Tabla | `tarjetitas-staging` | `tarjetitas-produccion` |
| Conector | `make monetta-connect` | **Prohibido** |
| Cobros | Deshabilitados / solo lectura | Solo tras piloto explícito |