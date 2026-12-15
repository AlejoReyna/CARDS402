# Monetta · Producción (`monetta.mx`)

Tienda pública: **monetta.mx**  
Dominio canónico Shopify (OAuth / API): **`fakcei-n9.myshopify.com`** (campo `myshopify_domain` de <https://monetta.mx/meta.json>). `monetta-2` es el identificador de la URL del admin (`admin.shopify.com/store/monetta-2`) y **no** sirve para autorizar la tienda.

App custom: plantilla `shopify-app/shopify.app.monetta.toml` (no mezclar con `monetta-staging`).

---

## URL específica del panel (plantilla)

Tras el deploy de `TarjetitasProduccion`, reemplaza valores reales:

```text
ApiUrl:     https://{ID}.execute-api.us-east-2.amazonaws.com
Panel:      https://{ID}.execute-api.us-east-2.amazonaws.com/app/{CLIENT_ID}?shop=fakcei-n9.myshopify.com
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

Primera instalación (sin cobro ni emisión):

```bash
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-produccion-http-token)" \
TIENDAS_AUTORIZADAS=fakcei-n9.myshopify.com \
OPERADORES_AUTORIZADOS="<sub del operador>" \
make deploy-produccion-instalacion
```

Piloto con CoDi/QR, emisión y **MCP actualizado** (usa siempre este target tras el piloto, no `deploy-produccion-instalacion` a secas):

```bash
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-produccion-http-token)" \
TIENDAS_AUTORIZADAS=fakcei-n9.myshopify.com \
OPERADORES_AUTORIZADOS=95658770583 \
PILOTO_VIGENCIA_HASTA=2026-12-31T23:59:59Z \
make deploy-produccion-piloto
```

Opcional: `PILOTO_TOPE_TARJETA`, `PILOTO_TOPE_LOTE`, `PILOTO_TOPE_ACUMULADO` (centavos). Región: `REGION=us-east-2` (defecto en el Makefile).

Variables CDK usadas:

- `entorno=produccion`
- `tiendas_autorizadas=fakcei-n9.myshopify.com`
- `operadores_autorizados=<sub>` (se consulta en la consola de la app; no se versiona)
- `operacion_real_habilitada=0` (defecto)
- `staging_solo_lectura=0` (defecto en producción)

**No ejecutar** `make monetta-connect` en producción (reservado a `monetta-staging`).

---

## Logo y paleta Monetta

1. Obtener logo oficial (PNG/WebP, fondo transparente preferible), hospedado en **HTTPS** o subirlo como activo tras instalar la app.
2. Copiar `config/comercios/monetta.produccion.marca.json.example` → archivo local ignorado por git.
3. Ajustar `nombre_visible`, `paleta` (3 hex de marca Monetta) y `logo_url` si aplica.
4. Sembrar **después** de la primera instalación OAuth (debe existir ítem `TIENDA#fakcei-n9.myshopify.com`):

```bash
backend/.venv/bin/python scripts/sembrar_marca_tienda.py \
  --tabla tarjetitas-produccion \
  --tienda fakcei-n9.myshopify.com \
  --archivo config/comercios/monetta.produccion.marca.json \
  --region us-east-2
```

5. Recargar la app en Admin.

Alternativa: el comercio usa **Diseñar tarjeta → Guardar marca** (requiere producción sin solo lectura).

---

## Instalación en la tienda (resumen ejecutivo)

App Dev Dashboard **CARDS402** (`client_id` `6122a03d94f0e81070617ac6e9f71f4b`), de la misma organización que la tienda. Instalada el 14 de diciembre de 2026 **sin elegir método de distribución** (no lo elijas: no se puede cambiar).

La ruta `/settings/distribution` del Dev Dashboard responde 404 con la página «This store will be right back». No es una caída.

| Paso | Acción | Toca catálogo |
|------|--------|----------------|
| 1 | Deploy CDK `produccion` + secreto `apps` | No |
| 2 | `shopify app deploy --config monetta` | No |
| 3 | Instalar desde Dev Dashboard → CARDS402 → **Instalaciones** → admin **monetta-2** | No |
| 4 | Abrir app, obtener `sub` del operador y redesplegar | No |
| 5 | Sembrar o guardar marca | No |
| 6 | (Más tarde) Piloto CoDi + gift cards | Solo crea gift cards, no productos |

---

## Separación de entornos

| | Staging | Producción Monetta |
|--|---------|-------------------|
| Tienda | `monetta-staging.myshopify.com` | `fakcei-n9.myshopify.com` (`monetta.mx`) |
| TOML | `shopify.app.monetta-staging.toml` | `shopify.app.monetta.toml` |
| Tabla | `tarjetitas-staging` | `tarjetitas-produccion` |
| Conector | `make monetta-connect` | **Prohibido** |
| Cobros | Deshabilitados / solo lectura | Solo tras piloto explícito |