# Tarjetitas

Tarjetitas emite tarjetas de regalo nativas de Shopify para otras tiendas, cobradas con CoDi vía pey.
Una tienda pide un lote ("10 tarjetas, $500 en total, a partes iguales"), se paga con un solo cobro CoDi,
y la app crea las tarjetas en esa tienda y las entrega por WhatsApp, correo o CSV. Cada tarjeta solo se
canjea en la tienda que la emitió, en su checkout oficial.

Hecho para el bounty de Shopify del Hackatón México 2026 (Pey · AI Builders México).
Stack: AWS CDK + API Gateway (HTTP API) + Lambda en Python 3.12 + DynamoDB, en us-east-2.

## Cómo funciona

| Modo | Quién paga | A qué cuenta de pey | La tarifa de Tarjetitas |
| --- | --- | --- | --- |
| Regalar | La tienda | Tarjetitas | Es el cobro del lote |
| Vender | La empresa que compra | La tienda | Se anota como adeudo y la tienda la paga aparte desde el panel |

1. En el panel (dentro del admin de Shopify) se arma el lote: modo, N, total, reparto a partes iguales
   o a mano, y destinatarios opcionales. El panel muestra el reparto antes de cobrar.
2. Se crea el lote en DynamoDB (`pendiente_pago`) con los montos en centavos y se pide a pey un cobro
   CoDi por push (si hay celular) o QR, con `lote_id` en la metadata.
3. Llega el webhook de pey (Standard Webhooks). Se verifica la firma, la cuenta y el monto, y en una sola
   transacción se marca el cobro como procesado y el lote como `pagado`. Un webhook repetido no hace nada.
4. La Lambda `emisor` llama a `giftCardCreate` una vez por tarjeta. El código de cada tarjeta se deriva
   con HMAC de `lote_id` + índice: si se reintenta, Shopify rechaza el código repetido y se recupera la
   tarjeta existente, así que nunca se emite dos veces. Si una falla, se reintenta solo esa.
5. Por tarjeta: enlace de WhatsApp con el mensaje listo, enlace de correo, página de la tarjeta con la marca
   de la tienda, y CSV del lote. El código completo no se guarda; se vuelve a calcular al entregarlo.

Reparto: todo en centavos enteros; el residuo va a las primeras tarjetas ($100 entre 3 = 33.34, 33.33,
33.33); 1 ≤ N ≤ 100; mínimo $1 por tarjeta; en modo manual la suma debe ser exactamente el total.

## Estructura

```
backend/
  app.py, cdk.json          app de CDK (stack "Tarjetitas")
  infra/stack.py            HTTP API, 4 Lambdas, tabla DynamoDB, secreto
  src/tarjetitas/
    dominio.py              reparto, validaciones, tarifa, estados
    codigos.py              código de tarjeta y token de su página (HMAC)
    pey.py, webhooks.py     cobro CoDi y verificación de Standard Webhooks
    shopify.py              token de sesión, token exchange, GraphQL del Admin
    emisores.py             interfaz Emisor: giftcard_api y orden_borrador (plan B)
    repo.py                 DynamoDB de tabla única
    servicio.py             casos de uso
    entrega.py              WhatsApp, correo, CSV
    handlers/               app, pey_webhook, emisor, tarjeta
    panel/index.html        panel embebido (App Bridge + Polaris web components)
  tests/                    pytest con moto, pey y Shopify simulados
shopify-app/                configuración de las 2 apps custom (mismo código)
```

## Probar en local

```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
pytest                      # 48 pruebas
npx aws-cdk@2 synth -q      # o `cdk synth -q` si tienes el CLI
```

## Despliegue (lo que hace Alexis)

Nada de esto se ha hecho todavía. Las llaves van en Secrets Manager, nunca en el chat ni en el repo.

1. **Permiso de Monetta.** Pide por escrito al dueño de monetta.mx el permiso para instalar la app y crear
   tarjetas de regalo. Revisa que la tienda tenga activadas las tarjetas de regalo.
2. **Prueba de 10 minutos de `giftCardCreate` en Basic.** Con la app Shopify GraphiQL en monetta.mx:
   ```graphql
   mutation { giftCardCreate(input: {initialAmount: {amount: "1.00", currencyCode: MXN}, note: "Prueba Tarjetitas"}) {
     giftCard { id lastCharacters } userErrors { field code message } } }
   ```
   Si sale bien, desactívala con `giftCardDeactivate(id: "<id>")`. Si sale un error de plan o de permiso,
   la demo en monetta.mx va con el plan B (paso 9) o solo en tiendas de desarrollo.
3. **Repo privado.** Crea el repo y sube este: `git remote add origin <url> && git push -u origin main`.
4. **AWS.** `cdk bootstrap aws://<cuenta>/us-east-2` una vez, y luego desde `backend/`:
   `cdk deploy -c demo_cent_mode=1`. Guarda las salidas `ApiUrl` y `WebhookTarjetitas`.
5. **Secreto `tarjetitas/app`.** CDK lo crea con `llave_codigos` ya generada; no la cambies después de
   emitir tarjetas. Llena lo demás sin borrar esa llave:
   ```bash
   aws secretsmanager get-secret-value --secret-id tarjetitas/app --query SecretString --output text > s.json
   # edita s.json: apps {client_id: secreto} de las 2 apps; pey.api_key, pey.webhook_secret (whsec_...), pey.bank_account_id
   aws secretsmanager put-secret-value --secret-id tarjetitas/app --secret-string file://s.json && rm s.json
   ```
6. **pey.** Registra `WebhookTarjetitas` como URL de webhook de la cuenta de Tarjetitas. Una tienda que
   vende conecta su propia cuenta desde el panel, y el panel le dice qué URL registrar en su pey.
7. **Shopify.** Sigue `shopify-app/README.md`: 2 apps custom en el Dev Dashboard, `client_id` y `API_URL`
   en cada `.toml`, `shopify app deploy --config monetta`, e instalación desde la liga del Dev Dashboard.
   Si el Dev Dashboard pide lista de IPs permitidas para tiendas fuera de tu organización, agrega el ASN de AWS.
8. **Demo.** En el panel: lote de 10 · $500 · a partes iguales, cobro CoDi de 1 centavo (modo demo), las
   tarjetas aparecen en Productos > Tarjetas de regalo, una sale por WhatsApp, y se canjea en el checkout.
9. **Plan B**, si `giftCardCreate` no funciona en Basic: agrega `write_draft_orders` a los scopes, pon el
   id de la variante de un producto tarjeta de regalo en `variantes_plan_b` del secreto, y
   `cdk deploy -c emisor=orden_borrador`. Shopify genera los códigos y los manda por su correo.
10. **Fuera del modo demo:** `cdk deploy -c demo_cent_mode=0` cobra los montos reales.

## Declaración de componentes previos

- El código de este repo se escribió desde cero para el hackatón, el 12 de diciembre de 2026.
- El formato de la API de pey (rutas `/codi/pn` y `/codi/qr`, campos del cobro y eventos
  `codi.*.payment_received`) se tomó del adaptador de pey de Clabe402, otro proyecto del mismo autor para
  el mismo hackatón. Aquí se reescribió en Python; no se copió código.
- Bibliotecas de terceros: `aws-cdk-lib` y `constructs` (infraestructura), `boto3` (incluido en Lambda),
  App Bridge y Polaris web components (CDN de Shopify), `qrcode` (jsDelivr) para dibujar el QR en el panel,
  y `pytest` y `moto` para las pruebas.

## Lo que no está verificado

- `giftCardCreate` en una tienda Basic real con una app custom: la documentación de Shopify dice que funciona;
  en el foro hay quien dice que no. Es la prueba del paso 2.
- El plan B (orden borrador marcada como pagada) no se ha probado contra Shopify.
- El formato de pey viene de un adaptador que funciona en producción, pero no se llamó a pey desde aquí.
- La política 1.1.2 de la App Store no aplica a apps custom; queda como pregunta para el jurado si se publica.
