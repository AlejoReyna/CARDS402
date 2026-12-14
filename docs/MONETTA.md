# Monetta: Staging vs. Piloto en Producción

## 1. Conexión a Monetta staging (`monetta-staging.myshopify.com`)

La guía operativa única y autocontenida para conectar y verificar el panel embebido en staging es **[CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md)**.

- Comando de diagnóstico offline (sin red ni credenciales): `make monetta-plan`
- Comando de ensayo simulado (red bloqueada): `make monetta-test`
- Comando real para cuando Alexis ordene expresamente «conéctalo»: `make monetta-connect` (exige activación explícita por ejecución; solo apunta a `monetta-staging.myshopify.com` con cobros de pey y emisión real deshabilitados).

---

## 2. Diferencias clave entre tienda de desarrollo y tienda real

| Aspecto | Tienda de desarrollo (`monetta-staging.myshopify.com`) | Tienda real (`monetta.mx`, plan Basic) |
|---|---|---|
| Propósito | Verificar instalación embebida, App Bridge, token exchange, GraphQL, permisos (`write_gift_cards`) y vista previa sin escrituras comerciales | Piloto acotado con autorización expresa del dueño |
| Canje real en checkout | **No garantizado / restringido por Shopify** (la documentación de Shopify establece que las tiendas de desarrollo no admiten transacciones reales con tarjetas de regalo) | Admite canje nativo de tarjetas de regalo en el checkout oficial |
| Riesgo económico | Sin saldo comercial real | Cada tarjeta emitida crea un pasivo real canjeable en la tienda |
| App de Shopify | App de desarrollo dedicada (`shopify.app.monetta-staging.toml`, generada localmente e ignorada por git) | App custom separada (`shopify.app.monetta.toml`) y backend en stack `produccion` aislado |

> **Regla de honestidad:** nunca prometas al jurado canje real de tarjetas de regalo dentro de una tienda de desarrollo.

---

## 3. Distribución custom y requisitos de red para piloto productivo

1. **Distribución personalizada (custom):** permite instalar la app en una sola tienda sin revisión de la App Store.
2. **Lista de IPs permitidas (requisito de Shopify desde el 20 de noviembre de 2026):** para apps custom creadas después de esa fecha que se instalen en tiendas fuera de tu organización de Partner/Dev, Shopify exige declarar IPs permitidas de salida. En AWS Lambda detrás de VPC con NAT Gateway (IP elástica fija) o declarando el rango/ASN soportado en el Dev Dashboard; confirmar en el Dev Dashboard antes de depender de la instalación en `monetta.mx`.
3. **Separación total de entornos:** `staging` y `produccion` tienen stacks CDK, tablas DynamoDB (`tarjetitas-staging` vs `tarjetitas-produccion`), secretos (`tarjetitas/<entorno>/app`), dominios y llaves completamente separados.
4. **Habilitación explícita y topes en servidor (`produccion`):** por defecto `OPERACION_REAL_HABILITADA=0`, `COBRO_REAL_HABILITADO=0`, `EMISION_REAL_HABILITADA=0` y `PILOTO_HABILITADO=0`. Para un piloto real se requieren explícitamente:
   - `TIENDAS_AUTORIZADAS=<dominio canónico>.myshopify.com` (en Monetta es `fakcei-n9.myshopify.com`; ver [INSTALACION_COMERCIO.md](INSTALACION_COMERCIO.md))
   - `OPERADORES_AUTORIZADOS=<sub del operador>`
   - `PILOTO_VIGENCIA_HASTA=<ISO-8601 UTC>`
   - Moneda `MXN` y permiso `write_gift_cards` comprobados por GraphQL antes de cobrar
   - Topes estrictos (`TOPE_TARJETA_CENTAVOS`, `TOPE_LOTE_CENTAVOS`, `TOPE_ACUMULADO_CENTAVOS`) con reserva atómica en DynamoDB
   - Apagado de emergencia inmediato (`APAGADO_EMERGENCIA=1`)

---

## 4. Procedimiento de piloto productivo de mínima exposición

Ejecutar **únicamente** después de contar con autorización escrita del dueño y haber verificado `giftCardCreate` en la tienda real:

1. **Pre-vuelo de 10 minutos (`giftCardCreate`):** verificar en la tienda autorizada si `giftCardCreate` funciona con `write_gift_cards` en su plan actual. Si crea una tarjeta de prueba de $1.00 MXN, desactivarla inmediatamente con `giftCardDeactivate`.
2. **Un único lote acotado:** configurar topes ajustados al presupuesto aprobado (por ejemplo 3 tarjetas por $100 MXN total -> $33.34, $33.33, $33.33; tarifa clara de $45.00 MXN = 3 × $15.00 MXN).
3. **Un solo push CoDi:** autorizar el cobro real de la tarifa en el celular del operador autorizado y comprobar llegada del webhook firmado y creación automática de las 3 tarjetas nativas.
4. **Entrega asistida de prueba:** enviar el enlace personal a un destinatario de prueba autorizado (tu propio número), revelar el código en el celular y aplicarlo en el checkout oficial para comprobar el descuento **sin completar la compra** salvo permiso aparte.
5. **Limpieza inmediata y verificación de saldo residual ($0):**
   - Revocar todos los enlaces individuales desde el panel de Tarjetitas (`Revocar enlace`).
   - Desactivar cada tarjeta de prueba en Shopify (`Productos > Tarjetas de regalo > Desactivar` o mutación GraphQL `giftCardDeactivate(id: "gid://shopify/GiftCard/...")`).
   - Consultar en GraphQL (`giftCard(id: ...) { enabled balance { amount currencyCode } }`) y guardar captura/registro de que `enabled: false` y el saldo activo de pruebas quedó en `$0.00 MXN`.
   - **Nunca** exponer códigos o enlaces canjeables de Monetta en el video, capturas, README ni al jurado.

---

## 5. Borrador de solicitud de permiso al dueño de Monetta (NO ENVIADO)

> *Borrador listo para que Alexis lo revise y envíe por su cuenta. Pide cada permiso por separado.*

```text
Hola [Nombre],

Estoy cerrando un proyecto para el Hackatón México 2026 llamado Tarjetitas: una app embebida de
Shopify para emitir lotes de tarjetas de regalo nativas pagando el servicio con un solo CoDi y
entregándolas por WhatsApp.

Ya estamos preparando las pruebas técnicas primero en monetta-staging.myshopify.com (sin dinero ni
emisión real). Si todo sale bien en staging, me gustaría pedirte autorización por escrito y por
separado para cada uno de estos puntos opcionales en monetta.mx:

1. Instalación temporal de la app custom (solo permiso write_gift_cards, sin acceso a clientes ni
   pedidos) durante la ventana del piloto [fechas].
2. Emisión de un lote único de prueba con tope estricto de saldo de $[monto] MXN (ej. 3 tarjetas
   que suman $100 MXN), que desactivaremos en cuanto termine la prueba.
3. Prueba de aplicación de una tarjeta en el checkout oficial (solo verificar que aplica el saldo,
   sin completar compra, o compra de prueba reembolsada si lo autorizas aparte).
4. Grabación de pantalla del flujo (ocultando datos de clientes, códigos activos y credenciales)
   para el video de máximo 3 minutos del hackatón.
5. Mención o no de la marca Monetta en el material público del hackatón (si prefieres que no se
   mencione la marca públicamente, la mantenemos anónima).

Puedes aprobar solo los puntos que te parezcan cómodos y rechazar cualquiera de los demás. En
cualquier momento podemos desinstalar la app y desactivar todas las tarjetas de prueba dejando
$0.00 MXN residual.

¡Gracias!
Alexis
```
