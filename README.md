# Tarjetitas

**Tarjetas de regalo nativas de Shopify, cobradas con CoDi y entregadas por WhatsApp.**

Una tienda de Shopify pide un lote ("10 tarjetas, $500 en total, a partes iguales"), lo paga con un
solo cobro CoDi vía pey, y Tarjetitas crea las tarjetas en esa tienda y las reparte por WhatsApp,
correo o CSV. Cada tarjeta se canjea en el checkout oficial de la tienda que la emitió, con el
método nativo de Shopify.

Hecho para el **bounty de Shopify del Hackatón México 2026 (pey · AI Builders México)**.

| | |
| --- | --- |
| Video (máx. 3 min) | _pendiente: liga de YouTube_ |
| Demo pública | _pendiente: ver "Probarlo" abajo_ |
| API en producción | _pendiente: salida `ApiUrl` de `cdk deploy`_ |
| Stack | AWS CDK · API Gateway (HTTP API) · Lambda en Python 3.12 · DynamoDB · Secrets Manager (us-east-2) |
| Cobros | CoDi vía pey (`POST /codi/pn` push y `POST /codi/qr`), webhooks Standard Webhooks |

## El problema

En diciembre las empresas regalan tarjetas de regalo: aguinaldo en especie, intercambio navideño,
premios a clientes o a su equipo. En Shopify las tarjetas se crean una por una en el admin, y las apps
que hacen lotes cobran en dólares con tarjeta, entregan por correo y están en inglés. Ninguna cobra el
pedido con CoDi ni entrega por WhatsApp, que es como se mueve México.

## Qué hace

1. **Se arma el lote dentro del admin de Shopify.** El panel es una app embebida (App Bridge y Polaris).
   Eliges cuántas tarjetas, el total y el reparto: a partes iguales o a mano. El panel muestra el
   reparto exacto antes de cobrar ($100 entre 3 = 33.34, 33.33 y 33.33).
2. **Un solo cobro CoDi.** Push al celular si das un número, o QR si no. Todo el dinero se maneja en
   centavos enteros.
3. **Reacciona al pago.** Cuando llega el webhook de pey, Tarjetitas verifica la firma, la cuenta y el
   monto, marca el pago como procesado y el lote como pagado en una sola transacción de DynamoDB, y
   dispara la emisión. Un webhook repetido no hace nada, y un monto que no coincide no emite.
4. **Crea las tarjetas en la tienda** con `giftCardCreate` del Admin API de Shopify. Aparecen en
   Productos > Tarjetas de regalo como cualquier otra.
5. **Las entrega.** Por cada tarjeta: un enlace de WhatsApp con el mensaje listo, un enlace de correo,
   una página pública de la tarjeta con el logo y el color de la tienda, y el CSV del lote.

### Dos modos

| Modo | Quién paga | A qué cuenta de pey | La tarifa de Tarjetitas |
| --- | --- | --- | --- |
| Regalar | La tienda (promociones, empleados, clientes) | La de Tarjetitas | Es el cobro del lote ($15 por tarjeta) |
| Vender | La empresa que le compra el lote a la tienda | La de la tienda | Se anota como adeudo y la tienda la paga aparte desde el panel |

Tarjetitas nunca recibe el valor de las tarjetas: en modo vender ese dinero cae directo en la CLABE de
la tienda. Cada tarjeta sirve solo en la tienda que la emitió.

## Lo que lo hace confiable

- **Nunca se emite dos veces.** El código de cada tarjeta se deriva con HMAC de `lote_id` + índice. Si
  la emisión se reintenta, Shopify rechaza el código repetido y Tarjetitas recupera la tarjeta que ya
  existe.
- **Reintento por tarjeta.** Si una tarjeta falla a medio lote, el lote queda en "Faltan tarjetas" y el
  botón "Reintentar las que fallaron" emite solo esas.
- **Webhooks firmados.** Verificación de Standard Webhooks con tolerancia de 5 minutos, y un endpoint
  de webhook por cuenta de pey (la de Tarjetitas o la de cada tienda que vende).
- **Códigos que no se guardan.** El código completo no vive en la base: se vuelve a calcular al
  entregarlo. Las llaves de pey y de Shopify viven en Secrets Manager.
- **Sin pantalla de OAuth propia.** La app usa token exchange de Shopify: al abrirla en el admin, el
  backend cambia el token de sesión por un token offline de la tienda.
- **Modo demo.** Con `demo_cent_mode=1` cada cobro CoDi es de 1 centavo real, para probar el flujo
  completo sin gastar. Las tarjetas sí se crean con su valor completo.

## Arquitectura

```
Admin de Shopify ─(panel embebido, token de sesión)─► API Gateway ─► Lambda app ─► DynamoDB
                                                                        │          (tiendas, lotes,
                                                 pey /codi/pn o /codi/qr ◄┘          tarjetas, pagos)
Celular con CoDi ─paga─► pey ─webhook firmado─► Lambda pey_webhook ─► Lambda emisor ─► giftCardCreate
Destinatario ◄─ WhatsApp o correo ─ página pública /t/{token} ◄─ Lambda tarjeta
```

- `backend/infra/stack.py`: el stack de CDK (HTTP API, 4 Lambdas ARM en Python 3.12, tabla única de
  DynamoDB con un GSI, Secrets Manager).
- `backend/src/tarjetitas/`: dominio (reparto y validaciones), pey, firmas de webhooks, Shopify
  (token de sesión, token exchange, GraphQL), emisores, repositorio de DynamoDB, casos de uso,
  entrega y el panel.
- `backend/tests/`: 48 pruebas con pytest y moto (pey y Shopify simulados), incluida una del synth.
- `shopify-app/`: configuración de las 2 apps custom (mismo código, una por tienda).

## Probarlo

**Como jurado, sin instalar nada:**

1. Mira el video.
2. Abre una tarjeta de muestra del lote de demo: _pendiente: liga `/t/...`_.
3. Canjéala en la tienda de demo: _pendiente: URL y contraseña de la tienda de desarrollo_. En el
   checkout, escribe el código en "Código de descuento o tarjeta de regalo".

**En local:**

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest                      # 48 pruebas
npx aws-cdk@2 synth -q      # synth limpio
```

**Desplegarlo:** los pasos están en [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md).

## Declaración de componentes previos y de terceros

- **Código propio:** todo el código de este repositorio se escribió para el Hackatón México 2026, a
  partir del 12 de diciembre de 2026. No incluye código de proyectos anteriores.
- **Conocimiento previo, sin código:** el formato de la API de pey (rutas `/codi/pn` y `/codi/qr`,
  campos del cobro y eventos `codi.pn.payment_received` y `codi.qr.payment_received`) se tomó de la
  documentación pública de pey y del adaptador de pey de Clabe402, otro proyecto del mismo autor para
  este mismo hackatón. Aquí se reescribió en Python; no se copió código de Clabe402.
- **Bibliotecas de terceros:** `aws-cdk-lib` y `constructs` (infraestructura), `boto3` (incluido en
  Lambda), App Bridge y Polaris web components (CDN de Shopify), `qrcode` 1.5.4 (jsDelivr) para dibujar
  el QR en el panel, y `pytest` y `moto` para las pruebas. La verificación de Standard Webhooks está
  escrita aquí con la biblioteca estándar de Python.
- **Servicios:** AWS, Shopify Admin API y pey.

El detalle está en [docs/DECLARACION_COMPONENTES.md](docs/DECLARACION_COMPONENTES.md).

## Lo que falta verificar

- `giftCardCreate` con una app custom en una tienda de plan Basic. La documentación de Shopify dice que
  la API de tarjetas está abierta a todas las apps desde septiembre de 2024; en el foro hay quien dice
  que no. Si falla, el plan B (`cdk deploy -c emisor=orden_borrador`) crea una orden borrador de un
  producto tarjeta de regalo, y Shopify genera y manda los códigos.
- La primera llamada real a pey: el formato sigue la documentación pública de pey y un adaptador que
  ya cobra en producción, pero este backend todavía no ha hecho un cobro real.
- La regla 1.1.2 de la App Store de Shopify (no saltarse el checkout) aplica a apps públicas, no a apps
  custom. Si Tarjetitas se publicara en la App Store, el modo vender tendría que revisarse.
