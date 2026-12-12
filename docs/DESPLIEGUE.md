# Despliegue de Tarjetitas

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
