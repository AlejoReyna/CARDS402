# Despliegue de Tarjetitas por entorno

Las llaves y secretos viven exclusivamente en AWS Secrets Manager (separados por entorno), nunca en el código, en el chat ni en git.

## Entornos separados y seguros por defecto

`TarjetitasStack` soporta `-c entorno=simulacion`, `-c entorno=staging` y `-c entorno=produccion`:
- Cada entorno crea su propia tabla (`tarjetitas-<entorno>`), su propio secreto (`tarjetitas/<entorno>/app`), su prefijo por tienda (`tarjetitas/<entorno>/tienda/`) y su propia HTTP API (`tarjetitas-<entorno>`).
- **Por defecto ningún entorno habilita cobro real ni emisión real** (`OPERACION_REAL_HABILITADA=0`, `COBRO_REAL_HABILITADO=0`, `EMISION_REAL_HABILITADA=0`, `PILOTO_HABILITADO=0`). Ya no existe ningún modo de 1 centavo que emita tarjetas de valor completo.

## 0. Sitio público CARDS402 (`cards402.xyz`, `/`, `/docs`, `/demo`)

La landing y la documentación **no** están en el stack de producción de Monetta. Se despliegan solo en **`entorno=simulacion`** (API `q1l0zj2lpb…`, dominio opcional `cards402.xyz`). Fusionar un PR a `main` **no** actualiza lo que ve el navegador hasta volver a desplegar esa Lambda.

```bash
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-simulacion-http-token)" make deploy-sitio-publico
```

El dominio **cards402.xyz** ya apunta al API por `scripts/cards402_finalizar_dominio.py`; el deploy habitual **no** vuelve a crear API Gateway DomainName (usa `SITIO_DOMINIO_CDK=1` solo en bootstrap DNS vía CDK). Tras cada merge a `main`, GitHub Actions ejecuta **Deploy sitio público** si cambió `panel/` ([docs/CICD.md](CICD.md)).

## 1. Staging (`monetta-staging.myshopify.com`)

Para validar el panel embebido en Monetta staging **no necesitas desplegar AWS ni usar llaves de pey**: sigue **[../CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md)** (`make monetta-plan`, `make monetta-test`, y cuando Alexis lo ordene `make monetta-connect`).

Si deseas un endpoint HTTPS permanente de staging en AWS:

```bash
cd backend
npx aws-cdk@2 deploy -c entorno=staging
```

## 2. Piloto productivo acotado (solo tras autorización escrita)

Antes de desplegar producción revisa [MONETTA.md](MONETTA.md):

1. **Confirmar permiso por escrito** del dueño de la tienda y probar `giftCardCreate` con el plan de la tienda (desactivando la tarjeta de prueba inmediatamente con `giftCardDeactivate`).
2. **Desplegar stack productivo con topes estrictos y piloto acotado** (incluye bundle MCP y `MCP_HTTP_TOKEN`):

   ```bash
   MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-produccion-http-token)" \
   TIENDAS_AUTORIZADAS=<tienda>.myshopify.com \
   OPERADORES_AUTORIZADOS=<shopify_user_sub> \
   PILOTO_VIGENCIA_HASTA=2026-12-31T23:59:59Z \
   make deploy-produccion-piloto
   ```

   Equivalente CDK manual: mismos `-c` que define el target en el [Makefile](../Makefile).
3. **Configurar el secreto `tarjetitas/produccion/app`** conservando `llave_codigos` generada por CDK: agregar `apps` (`client_id -> client_secret` de la app custom productiva) y `pey` (`api_key`, `webhook_secret` `whsec_...`, `bank_account_id` exclusivos del proyecto Tarjetitas).
4. **Registrar `WebhookTarjetitas`** (`https://<ApiUrl>/webhooks/pey/tarjetitas`) en el portal de pey.
5. **Desplegar la app custom productiva** desde `shopify-app/` con `shopify.app.monetta.toml` (sin mezclar con staging).
6. **Apagado inmediato de emergencia:** si necesitas frenar cobros y emisiones al instante, actualiza la variable `APAGADO_EMERGENCIA=1` en las Lambdas (o re-despliega con `-c apagado_emergencia=1`). Si un pago ya llegó durante el apagado, la evidencia se conserva en DynamoDB en estado `revision_manual`.
7. **Limpieza post-piloto:** revocar enlaces desde el panel, ejecutar `giftCardDeactivate` sobre cada tarjeta de prueba y comprobar explícitamente `deactivatedAt` (desactivación definitiva en Shopify, distinta del saldo contable nominal).

## 3. Recuperación operativa y conciliación (sin editar DynamoDB manualmente)

Todas las recuperaciones operativas se ejecutan mediante los endpoints autenticados por operador autorizado — nunca modificando registros manualmente en DynamoDB:

- **Política pey: webhook firmado normal vs. conciliación explícita (`POST /api/lotes/{lote_id}/conciliar`):**
  - **Camino normal (webhook firmado para transacción ya vinculada):** `POST /webhooks/pey/{cuenta}` verifica firma Standard Webhooks sobre bytes originales, cuenta destino, `lote_id`, tienda, referencia, monto exacto en centavos, moneda `MXN` (si viene informada), `proveedor_id` y `bankAccountId` (obligatorio cuando la cuenta configuró una cuenta bancaria específica). Con esos datos completos registra atómicamente `COBRO#tx` + transición `pagado` sin ejecutar `GET /transaction/{id}` ni iniciar una segunda solicitud push. Ante fallos transitorios de DynamoDB (`TransactionConflict`, límites, razones ausentes), responde **HTTP 500** para que pey reintente sin perder el cobro.
  - **Camino de conciliación explícita (operador, no automática) para `cobro_incierto` o webhooks tempranos:** ante timeout al llamar a pey, Tarjetitas nunca reenvía un segundo push. Los webhooks firmados que llegan sin `proveedor_id` se persisten duraderamente (`pendiente_cotejo`). Cuando el operador ejecuta `POST /api/lotes/{lote_id}/conciliar`, el backend coteja la evidencia firmada contra `GET /transaction/{id}` (OpenAPI de pey documenta `status` en `PENDING` y `PAID`, y puede omitir `bankAccountId` y `numRef`). Si `GET` devuelve un campo contradictorio, nunca emite y pasa condicionalmente a `revision_manual`; si `GET` omite `bankAccountId`, conserva la evidencia bancaria validada en el webhook firmado de la misma transacción. Si el webhook confirmó y emitió mientras `GET` estaba en vuelo, las escrituras condicionales impiden revertir `pagado`, `emitiendo` o `emitido`.
- **Lotes abandonados, cupo y liberación idempotente:**
  - OpenAPI de pey solo documenta `PENDING` y `PAID` en `GET /transaction/{id}`. El cupo reservado nunca se libera automáticamente por vencimiento del reloj local mientras pueda llegar un pago.
  - Ante rechazo definitivo HTTP 4xx en la creación (`ErrorPey`) o ante una confirmación terminal verificada del proveedor sin pago registrado, la transición de estado, `cupo_liberado=true` y el descuento de `TOPE#tienda` se ejecutan en una sola transacción atómica de DynamoDB (sin doble descuento ni cupo negativo).
  - Para lotes abandonados cuyo `GET /transaction/{id}` permanece `PENDING` más allá de la vigencia del push (6 min) sin evidencia de pago, el operador confirma ausencia de abono en el panel de pey/banco antes de cerrar el lote o ajustar topes en un despliegue controlado; Tarjetitas no libera cupo automáticamente por reloj local.
- **Emisión parcial o detenida (`pagado`, `fallo_parcial`, `emitiendo`):**
  - Ejecutar `POST /api/lotes/{lote_id}/reintentar` (disponible incluso si `COBRO_REAL_HABILITADO=0`, siempre que `EMISION_REAL_HABILITADA=1` y `APAGADO_EMERGENCIA=0`).
  - El emisor adquiere un lease de 360 s (> timeout de 300 s de la Lambda), serializa la rotación del token offline por tienda con lock y comprobación de versión `AWSPREVIOUS`, exige confirmación completa de `giftCardCreate` (`id`, `lastCharacters`, `note`, `initialValue.amount`, `currencyCode=MXN`), usa fencing por `worker_id` y bloquea entregas/enlaces individuales ante cualquier GID duplicado o ventana previa al cierre de emisión (preservando la entrega de tarjetas verificadas en un fallo parcial legítimo `2/3`).
- **Idempotencia (`409`) y sesiones de demo (`ttl`):**
  - Reenviar la misma `Idempotency-Key` con la misma intención devuelve el lote original (`200`, `idempotente: true`) sin segundo push; reutilizar la misma clave con una intención diferente devuelve `409` (`conflicto_idempotencia`).
  - Las sesiones públicas de `/demo` se persisten en DynamoDB con atributo `ttl` (caducidad a 24 h verificada también en lectura) y versión optimista `version`: ante conflictos concurrentes la Lambda recarga y reintenta de forma acotada hasta 3 veces y, si persiste el conflicto, responde `409` (`conflicto_sesion_demo`) sin confirmar un `201` no persistido.
