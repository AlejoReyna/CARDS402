# Declaración de componentes previos y de terceros

Proyecto: Tarjetitas · Bounty de Shopify · Hackatón México 2026 (pey · AI Builders México)

## 1. Qué se hizo durante el hackatón

Todo el código de este repositorio se escribió específicamente para el Hackatón México 2026 a partir del 12 de diciembre de 2026, con apoyo de asistentes de IA:

- `backend/src/tarjetitas/`: dominio en centavos enteros, políticas de entorno y topes atómicos, cliente de pey (`POST /codi/pn`, `GET /transaction/{id}`), verificación de Standard Webhooks con stdlib, integración Shopify (JWT App Bridge, token exchange, GraphQL, webhook `app/uninstalled`), emisor `giftCardCreate` con conciliación inequívoca, repositorio DynamoDB con idempotencia y locks con vencimiento, entrega asistida con enlaces revocables/enmascarados, servidor local en loopback (`servidor_local.py`), y panel + demo interactiva (`panel/`).
- `backend/infra/` y `backend/app.py`: stack AWS CDK aislado por entorno (`simulacion`, `staging`, `produccion`).
- `scripts/monetta_connector.py` y `CONECTAR_MONETTA.md`: conector exclusivo de Monetta staging y pruebas offline.
- `backend/tests/` y `scripts/verify_browser.py`: pruebas unitarias, integración, contratos y navegador.
- `shopify-app/`, `README.md`, `docs/` y `LEEME_AL_DESPERTAR.md`.

## 2. Componentes previos propios e independencia

No hay código previo propio ni código copiado de otros proyectos en este repositorio. **Tarjetitas es completamente independiente de Clabe402 y Peaje 402**: no comparte código, activos ni credenciales.

El contrato HTTP de pey (`POST /codi/pn`, `GET /transaction/{id}` y eventos Standard Webhooks) se verificó contra la especificación OpenAPI pública `https://docs.pey.mx/openapi.json` y se implementó desde cero en Python (`backend/src/tarjetitas/pey.py`).

## 3. Componentes de terceros

| Componente | Para qué | Licencia | Cómo entra |
| --- | --- | --- | --- |
| `aws-cdk-lib`, `constructs` | Infraestructura como código | Apache-2.0 | Dependencia (`backend/requirements.txt`) |
| `boto3` / `botocore` | DynamoDB, Secrets Manager e invocación Lambda | Apache-2.0 | Incluido en el runtime de Lambda |
| Shopify App Bridge (`app-bridge.js`) | Sesión embebida dentro del admin de Shopify | Términos de Shopify | Solo en `panel/index.html` (`cdn.shopify.com`). La demo `/demo` no depende de ningún CDN externo. |
| `pytest` | Pruebas unitarias e integración | MIT | Solo desarrollo (`backend/requirements-dev.txt`) |
| `moto` | Simulación local de DynamoDB y Secrets Manager | Apache-2.0 | Solo desarrollo |
| `playwright` | Pruebas automatizadas de escritorio y móvil en Chrome headless | Apache-2.0 | Solo verificación local |

La verificación de firmas de Standard Webhooks está implementada con la biblioteca estándar de Python (`hmac`, `hashlib`, `base64`). La dependencia previa de `qrcode` por jsDelivr (que devolvía HTTP 404) fue eliminada.

## 4. Servicios externos (solo en despliegue productivo autorizado)

- **AWS** (API Gateway HTTP API, Lambda Python 3.12, DynamoDB, Secrets Manager, CloudWatch Logs).
- **Shopify Admin API** (GraphQL `2026-10`).
- **pey** (`api.pey.mx`) para solicitudes push CoDi y webhooks Standard Webhooks.
