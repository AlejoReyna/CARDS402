# Despliegue de Tarjetitas por entorno

Las llaves y secretos viven exclusivamente en AWS Secrets Manager (separados por entorno), nunca en el código, en el chat ni en git.

## Entornos separados y seguros por defecto

`TarjetitasStack` soporta `-c entorno=simulacion`, `-c entorno=staging` y `-c entorno=produccion`:
- Cada entorno crea su propia tabla (`tarjetitas-<entorno>`), su propio secreto (`tarjetitas/<entorno>/app`), su prefijo por tienda (`tarjetitas/<entorno>/tienda/`) y su propia HTTP API (`tarjetitas-<entorno>`).
- **Por defecto ningún entorno habilita cobro real ni emisión real** (`OPERACION_REAL_HABILITADA=0`, `COBRO_REAL_HABILITADO=0`, `EMISION_REAL_HABILITADA=0`, `PILOTO_HABILITADO=0`). Ya no existe ningún modo de 1 centavo que emita tarjetas de valor completo.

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
2. **Desplegar stack productivo con topes estrictos y piloto acotado:**
   ```bash
   cd backend
   npx aws-cdk@2 deploy -c entorno=produccion \
     -c operacion_real_habilitada=1 \
     -c cobro_real_habilitado=1 \
     -c emision_real_habilitada=1 \
     -c piloto_habilitado=1 \
     -c piloto_vigencia_hasta=2026-12-16T05:59:59Z \
     -c tiendas_autorizadas=<tienda>.myshopify.com \
     -c operadores_autorizados=<shopify_user_sub> \
     -c tope_tarjeta_centavos=5000 \
     -c tope_lote_centavos=10000 \
     -c tope_acumulado_centavos=10000
   ```
3. **Configurar el secreto `tarjetitas/produccion/app`** conservando `llave_codigos` generada por CDK: agregar `apps` (`client_id -> client_secret` de la app custom productiva) y `pey` (`api_key`, `webhook_secret` `whsec_...`, `bank_account_id` exclusivos del proyecto Tarjetitas).
4. **Registrar `WebhookTarjetitas`** (`https://<ApiUrl>/webhooks/pey/tarjetitas`) en el portal de pey.
5. **Desplegar la app custom productiva** desde `shopify-app/` con `shopify.app.monetta.toml` (sin mezclar con staging).
6. **Apagado inmediato de emergencia:** si necesitas frenar cobros y emisiones al instante, actualiza la variable `APAGADO_EMERGENCIA=1` en las Lambdas (o re-despliega con `-c apagado_emergencia=1`). Si un pago ya llegó durante el apagado, la evidencia se conserva en DynamoDB en estado `revision_manual`.
7. **Limpieza post-piloto:** revocar enlaces desde el panel, ejecutar `giftCardDeactivate` sobre cada tarjeta de prueba y comprobar saldo residual `$0.00 MXN`.
