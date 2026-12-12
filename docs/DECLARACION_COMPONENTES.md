# Declaración de componentes previos y de terceros

Proyecto: Tarjetitas · Bounty de Shopify · Hackatón México 2026 (pey · AI Builders México)

## 1. Qué se hizo durante el hackatón

Todo el código de este repositorio se escribió para el hackatón, a partir del 12 de diciembre de 2026.
La historia de git empieza ese día. Esto incluye:

- `backend/src/tarjetitas/`: dominio (reparto en centavos, validaciones, tarifa, estados), cliente de pey,
  verificación de Standard Webhooks, integración con Shopify (token de sesión, token exchange, GraphQL del
  Admin API), emisores (`giftCardCreate` y el plan B con orden borrador), repositorio de DynamoDB, casos
  de uso, entrega (WhatsApp, correo, CSV), las 4 Lambdas y el panel embebido.
- `backend/infra/` y `backend/app.py`: el stack de AWS CDK.
- `backend/tests/`: las pruebas.
- `shopify-app/`: la configuración de las 2 apps custom.
- `README.md` y `docs/`.

El código se escribió con ayuda de un asistente de IA.

## 2. Componentes previos propios

No hay código previo propio en este repositorio.

El autor desarrolla en paralelo **Clabe402**, otro proyecto para este mismo hackatón, que ya cobra con
pey en producción. De él se tomó solo el conocimiento del formato de la API de pey:

- las rutas `POST /codi/pn` (push, con `phoneNumber`) y `POST /codi/qr`;
- los campos del cobro (`amount` en pesos, `concept`, `numRef`, `expiration`, `bankAccountId`, `metadata`);
- los eventos `codi.pn.payment_received` y `codi.qr.payment_received` y dónde viene la metadata.

Ese formato se reescribió desde cero en Python (`backend/src/tarjetitas/pey.py`). No se copió código de
Clabe402, y Clabe402 no forma parte de este entregable.

## 3. Componentes de terceros

| Componente | Para qué | Licencia | Cómo entra |
| --- | --- | --- | --- |
| `aws-cdk-lib`, `constructs` | Infraestructura como código | Apache-2.0 | Dependencia (`requirements.txt`) |
| `boto3` / `botocore` | DynamoDB, Secrets Manager e invocación de Lambda | Apache-2.0 | Incluido en el runtime de Lambda |
| App Bridge y Polaris web components | Panel embebido en el admin de Shopify | Términos de Shopify | Script desde `cdn.shopify.com` |
| `qrcode` 1.5.4 | Dibujar el QR de CoDi en el panel | MIT | Script desde `cdn.jsdelivr.net` |
| `pytest` | Pruebas | MIT | Solo desarrollo |
| `moto` | Simular AWS en pruebas | Apache-2.0 | Solo desarrollo |

La verificación de firmas de Standard Webhooks está implementada en este repositorio con la biblioteca
estándar de Python (`hmac`, `hashlib`, `base64`); no usa la biblioteca `standardwebhooks`.

## 4. Servicios externos

- **AWS** (API Gateway, Lambda, DynamoDB, Secrets Manager, CloudWatch Logs), en la cuenta del autor.
- **Shopify Admin API** (GraphQL, versión 2026-10), con apps custom creadas en el Dev Dashboard.
- **pey** (`api.pey.mx`) para los cobros CoDi y sus webhooks.
