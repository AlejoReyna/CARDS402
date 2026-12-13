# Textos para el formulario de entrega en pey.build

Revisa el formulario oficial antes de pegar y sustituye cada marcador `[pendiente: ...]` con tus enlaces y evidencias reales una vez completado el piloto productivo.

---

## Nombre

Tarjetitas

## Bounty

Shopify

## Descripción del Proyecto (máx. 500 palabras)

Tarjetitas permite a una tienda mexicana en Shopify premiar o fidelizar a varios clientes a la vez emitiendo tarjetas de regalo nativas con una sola autorización CoDi vía pey y entrega asistida por WhatsApp.

Hoy, en Shopify las tarjetas de regalo se crean una por una desde el admin. Si un comercio quiere reconocer a tres o diez clientes frecuentes, debe calcular cada monto a mano, llenar un formulario por tarjeta y redactar mensajes uno por uno cuidando no cruzar destinatarios ni códigos. Las apps existentes de lotes cobran en dólares con tarjeta, entregan por correo y están pensadas fuera de México.

Con Tarjetitas el flujo cabe en menos de un minuto dentro del admin de Shopify:
1. El comercio pega las filas de destinatarios desde Google Sheets o Excel (nombre, WhatsApp y correo).
2. El servidor valida cada fila sin alterar la relación persona ↔ importe y calcula el reparto exacto en centavos enteros (por ejemplo, $100 MXN entre 3 clientes: $33.34, $33.33 y $33.33).
3. Antes de pagar, el panel separa claramente tres montos: el saldo de tarjetas que respalda la tienda ($100.00), la tarifa de emisión de Tarjetitas ($15.00 por tarjeta = $45.00) y el cargo efectivo CoDi ($45.00).
4. El comercio autoriza una sola solicitud push de CoDi vía pey (`POST /codi/pn`).
5. Al llegar el webhook de pey (`codi.pn.payment_received`), Tarjetitas verifica la firma de Standard Webhooks sobre los bytes originales, la cuenta, la referencia, la tienda y el monto exacto en centavos; registra el cobro y el trabajo pendiente en una transacción atómica de DynamoDB; y crea cada tarjeta nativa con la API oficial de Shopify (`giftCardCreate`).
6. Por cada tarjeta, el comercio obtiene un mensaje personal listo para copiar o abrir en WhatsApp, con un enlace individual revocable y con caducidad. El código completo nunca viaja en la URL ni en el listado: al abrir el enlace en su celular, el destinatario ve primero el código enmascarado y lo revela explícitamente junto con las instrucciones para aplicarlo en el checkout oficial de la tienda.

Tarjetitas está diseñado para dinero real y recuperación demostrable: idempotencia con `Idempotency-Key` ante doble clic, manejo de webhooks tempranos o repetidos sin duplicar cobros ni emisiones, exclusión concurrente con vencimiento, códigos deterministas derivados por HMAC para reconciliar respuestas perdidas de Shopify, y recuperación parcial (si falla la 2ª tarjeta de 3, se recupera solo la pendiente sin volver a cobrar).

Stack del bounty: AWS CDK, API Gateway (HTTP API), 4 funciones AWS Lambda en Python 3.12, DynamoDB de tabla única y Secrets Manager, con entornos aislados (`simulacion`, `staging` y `produccion`) y topes atómicos por tarjeta, lote y acumulado.

Video: [pendiente: liga de YouTube] · Demo interactiva pública: https://q1l0zj2lpb.execute-api.us-east-2.amazonaws.com/demo · Repositorio: [pendiente: liga si aplica]

---

## Instrucciones para probar el Proyecto (máx. 1000 palabras)

### 1. Probar el producto en 60 segundos sin instalar nada (demo interactiva pública)

Abre la demo pública: **https://q1l0zj2lpb.execute-api.us-east-2.amazonaws.com/demo** (o en local con `make demo` -> `http://127.0.0.1:8765/demo`).

> La demo usa la misma lógica real de reparto, webhooks firmados con Standard Webhooks, idempotencia y recuperación del backend, sustituyendo únicamente los adaptadores externos de banco y Shopify. Muestra de forma permanente el rótulo **«Simulación · sin cobro ni saldo real»**. Usa solo datos ficticios.

Recorrido sugerido (60 segundos):
1. Haz clic en **«Probar con tres regalos»**. Se cargan 3 clientes ficticios y se calcula el reparto exacto de $100 MXN ($33.34, $33.33 y $33.33) separado de la tarifa ($45.00) y el cargo CoDi ($45.00).
2. *(Opcional, función estrella)* Marca **«¿Qué pasa si falla una tarjeta?»** para probar recuperación ante fallo parcial.
3. Haz clic en **«Generar solicitud CoDi (simulada)»**. Puedes recargar la página para comprobar que el panel retoma el mismo lote sin perder estado.
4. En el paso 2, haz clic en **«Aprobar pago CoDi»**. Esto firma un webhook real con Standard Webhooks y dispara la emisión.
   - Si activaste el escenario de fallo, verás **2/3 tarjetas emitidas** (`Faltan tarjetas`). Haz clic en **«Recuperar tarjeta pendiente»** y comprueba que cierra en **3/3** con el mismo cobro.
5. Haz clic en **«Repetir webhook de pey (probar idempotencia)»** para comprobar que repetir el evento devuelve `duplicado` con **1 cobro** y **3 tarjetas distintas**.
6. Pulsa **«Vista previa WhatsApp»** para revisar el mensaje personal (el enlace nunca lleva el código en claro) y luego **«Ver regalo»** (o la pestaña **«Vista móvil del regalo»**).
7. En el teléfono de muestra, pulsa **«Revelar código»** y **«Copiar código»** para recorrer la experiencia del destinatario. También puedes probar **«Revocar enlace»** o **«Repetir campaña»**.

### 2. Verificar el video con evidencia productiva

Mira el video de flujo completo (< 3 minutos): **[pendiente: liga de YouTube]**.
Muestra la generación real del lote, la aprobación bancaria de CoDi vía pey, la reacción automática del webhook, la aparición de las tarjetas nativas en Shopify Admin, la entrega asistida por WhatsApp y la aplicación del código en el checkout. *(Nota: ningún código canjeable real permanece activo tras la grabación; todas las tarjetas de prueba se desactivan inmediatamente.)*

### 3. Correr todas las pruebas y la síntesis CDK en local

Requisitos: Python 3.12+, Node.js (para `aws-cdk@2`). No se requieren credenciales de AWS, Shopify ni pey.

```bash
git clone [pendiente: URL del repo]
cd tarjetitas
make test
```

`make test` ejecuta automáticamente:
- `pytest` completo (dominio, reparto en centavos, firmas Standard Webhooks, idempotencia de doble clic y conflictos 409, timeout/conciliación `GET /transaction/{id}`, webhook temprano y duplicado, caída tras pago, fallo intermedio en DynamoDB, workers concurrentes, topes atómicos, aislamiento entre tiendas, enlaces revocados/expirados y separación demo/staging/producción).
- `make monetta-plan` (diagnóstico offline) y `make monetta-test` (ensayo completo del conector de staging con red bloqueada).
- `npx aws-cdk@2 synth -q` para los tres entornos aislados (`simulacion`, `staging`, `produccion`).

Para levantar la demo interactiva en local:

```bash
make demo
# Abre http://127.0.0.1:8765/demo
```

---

## Declaración de componentes previos y de terceros (Sección 9)

Todo el código de este repositorio fue escrito específicamente para el Hackatón México 2026 (a partir del 12 de diciembre de 2026) con apoyo de asistentes de IA. No incluye código copiado de proyectos previos ni de otros proyectos del autor (Clabe402 y Peaje 402 permanecen completamente independientes). El contrato HTTP de pey (`POST /codi/pn`, `GET /transaction/{id}` y eventos Standard Webhooks) se verificó contra la especificación pública `https://docs.pey.mx/openapi.json` y se implementó desde cero en Python usando la biblioteca estándar.

Componentes de terceros: `aws-cdk-lib` y `constructs` (Apache-2.0), `boto3`/`botocore` (Apache-2.0, incluido en Lambda), Shopify App Bridge (`cdn.shopify.com`, solo en el panel embebido de Shopify; la demo `/demo` no depende de CDN externo), `pytest` (MIT), `moto` (Apache-2.0) y `playwright` (Apache-2.0, solo para verificación local de navegador). Servicios externos en producción: AWS, Shopify Admin API y pey. Detalle completo en `docs/DECLARACION_COMPONENTES.md`.
