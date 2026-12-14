# Apps de Shopify de Tarjetitas

El panel embebido lo sirve la Lambda `app` en `/app/<client_id>` junto con sus assets en `/assets/` (`tema.css`, `textos.js`, `panel.js`). Aquí vive únicamente la configuración de Shopify CLI, separada estrictamente por entorno:

Para instalar en cualquier comercio, sigue [../docs/INSTALACION_COMERCIO.md](../docs/INSTALACION_COMERCIO.md).

## 1. Monetta Staging (`monetta-staging.myshopify.com`)

- Plantilla versionada: `shopify.app.monetta-staging.toml.template`.
- Archivo generado en tiempo de conexión: `shopify.app.monetta-staging.toml` (**ignorado por git**, nunca versionar `client_id` ni URLs temporales).
- No edites marcadores manualmente: usa el conector automatizado descrito en **[../CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md)** (`make monetta-plan`, `make monetta-test`, y `make monetta-connect` cuando Alexis lo ordene).

## 2. Producción (`monetta.mx` — separado, requiere autorización expresa)

- `shopify.app.monetta.toml` está reservado exclusivamente para un piloto productivo autorizado y nunca es modificado por el conector de staging.
- Alcance mínimo: `write_gift_cards` (sin `read_customers` ni `write_draft_orders`) y webhook `app/uninstalled`.
- Consulta [../docs/MONETTA.md](../docs/MONETTA.md) para requisitos de distribución custom (incluyendo lista de IPs permitidas de Shopify para tiendas fuera de la organización).
