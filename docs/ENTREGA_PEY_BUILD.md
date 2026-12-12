# Textos para el formulario de entrega en pey.build

Los campos y sus límites salen del README de otro equipo del mismo hackatón ("Descripción del Proyecto,
máx. 500 palabras", "Instrucciones para probar el Proyecto, máx. 1000 palabras", "Declaración de
componentes previos y de terceros (Sección 9)", "Video, máx. 3 min"). Revisa el formulario real antes de
pegar. Cambia cada `[pendiente]` por su liga.

---

## Nombre

Tarjetitas

## Bounty

Shopify

## Descripción del Proyecto (máx. 500 palabras)

Tarjetitas emite tarjetas de regalo nativas de Shopify, cobradas con CoDi vía pey y entregadas por
WhatsApp.

En diciembre las empresas mexicanas regalan tarjetas: aguinaldo en especie, intercambio navideño,
premios a clientes y a su equipo. En Shopify cada tarjeta se crea a mano en el admin, y las apps que
hacen lotes cobran en dólares con tarjeta, entregan por correo y están en inglés. Ninguna cobra el pedido
con CoDi ni entrega por WhatsApp.

Con Tarjetitas, la tienda arma un lote dentro de su admin de Shopify: por ejemplo, 10 tarjetas por $500 en
total, a partes iguales o con montos a mano. El panel muestra el reparto exacto antes de cobrar. Se paga
con un solo cobro CoDi, por push al celular o por QR. Cuando pey confirma el pago con su webhook,
Tarjetitas verifica la firma y el monto, y crea las tarjetas en la tienda con la API oficial de Shopify
(`giftCardCreate`). Cada tarjeta sale con su enlace de WhatsApp listo para mandar, su correo, una página
con la marca de la tienda y un CSV del lote. Se canjea en el checkout oficial de la tienda, con el método
nativo de Shopify; nadie marca órdenes como pagadas a mano.

Hay dos modos. En "regalar", la tienda paga el servicio de Tarjetitas ($15 por tarjeta). En "vender", una
empresa le compra el lote a la tienda y el dinero cae directo en la CLABE de la tienda, con su propia
cuenta de pey. Tarjetitas nunca toca el valor de las tarjetas, y cada tarjeta sirve solo en la tienda que
la emitió.

Está hecho para no fallar con dinero real: todo en centavos enteros, el pago y el cambio de estado del lote
en una sola transacción de DynamoDB, webhooks repetidos que no hacen nada, y códigos de tarjeta derivados
con HMAC para que un reintento nunca emita dos veces. Si una tarjeta falla a medio lote, se reintenta solo
esa.

Stack: AWS CDK, API Gateway (HTTP API), 4 Lambdas en Python 3.12, DynamoDB de tabla única y Secrets
Manager. La app de Shopify es una app embebida con App Bridge y Polaris, con token exchange, y el mismo
backend atiende a varias tiendas.

Video: [pendiente] · Repositorio: [pendiente]

## Instrucciones para probar el Proyecto (máx. 1000 palabras)

**Sin instalar nada (2 minutos):**

1. Mira el video: [pendiente]. Muestra un lote real de 10 tarjetas pagado con CoDi, las tarjetas en el
   admin de la tienda, la entrega por WhatsApp y el canje en el checkout.
2. Abre una tarjeta de muestra emitida en la demo: [pendiente: liga /t/...]. Es la página que recibe el
   destinatario, con la marca de la tienda.
3. Canjéala en la tienda de demo [pendiente: URL]. Contraseña de la tienda: [pendiente]. Agrega cualquier
   producto al carrito y, en el checkout, escribe el código en "Código de descuento o tarjeta de regalo".
   El saldo de la tarjeta se descuenta como con cualquier tarjeta de regalo de Shopify.

**Revisar el backend en producción:**

- `GET [pendiente: ApiUrl]/t/<token>` sirve la página pública de una tarjeta.
- `POST [pendiente: ApiUrl]/webhooks/pey/tarjetitas` es el webhook de pey: sin firma válida responde 401.

**Correr las pruebas en local:**

```
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest
npx aws-cdk@2 synth -q
```

Son 48 pruebas con pey y Shopify simulados: reparto, firmas, webhook duplicado, monto incorrecto,
reintento por tarjeta, plan B y el synth del stack.

**Desplegarlo en tu propia cuenta:** `docs/DESPLIEGUE.md` en el repositorio, 10 pasos.

**Modo demo:** el despliegue de la demo corre con `demo_cent_mode=1`, así que cada cobro CoDi es de 1
centavo real.

## Declaración de componentes previos y de terceros (Sección 9)

Todo el código se escribió para el Hackatón México 2026, a partir del 12 de diciembre de 2026, con ayuda
de un asistente de IA. No hay código previo propio. El formato de la API de pey se tomó de la
documentación pública de pey y del adaptador de pey de Clabe402, otro proyecto del mismo autor para este
hackatón; se reescribió en Python y no se copió código. Bibliotecas de terceros: aws-cdk-lib y constructs
(Apache-2.0), boto3 (Apache-2.0, incluido en Lambda), App Bridge y Polaris web components (CDN de
Shopify), qrcode 1.5.4 (MIT, jsDelivr), pytest (MIT) y moto (Apache-2.0) para pruebas. Servicios: AWS,
Shopify Admin API y pey. Detalle en `docs/DECLARACION_COMPONENTES.md`.
