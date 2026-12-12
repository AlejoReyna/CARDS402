# Guion del video de Tarjetitas (máx. 3:00)

- **Duración meta:** 2:50, para dejar margen. La voz son unas 310 palabras: a ritmo de plática deja aire para las tomas.
- **Modo al centro:** "regalar", porque cobra a la cuenta de pey de Tarjetitas y no necesita la cuenta de
  pey de Monetta. El modo "vender" sale en una línea. Si prefieres vender al centro, cambia la toma 3 y la 6.
- **Qué grabar aparte:** pantalla de la compu (admin de Shopify) y pantalla del celular (app del banco y
  WhatsApp). Graba el pago real una sola vez, de corrido, y edita alrededor.
- **Antes de grabar:** sigue [CHECKLIST_DEMO.md](CHECKLIST_DEMO.md).

| # | Tiempo | Toma | Voz |
| --- | --- | --- | --- |
| 1 | 0:00–0:12 | Tu cara o un texto grande sobre fondo de color: "10 empleados · $50 cada uno · hoy". | "Es diciembre. Una empresa quiere regalarle 50 pesos a cada uno de sus diez empleados, en su tienda favorita de Shopify. ¿Cómo lo hace hoy?" |
| 2 | 0:12–0:30 | Admin de Shopify, Productos > Tarjetas de regalo, el formulario vacío de una tarjeta. Luego, rápido, fichas de apps de lotes en inglés y en dólares. | "Una por una, a mano, en el admin. Las apps que hacen lotes cobran en dólares con tarjeta, mandan correos en inglés, y ninguna cobra con CoDi ni entrega por WhatsApp. Por eso hicimos Tarjetitas." |
| 3 | 0:30–1:00 | Admin de monetta.mx > Apps > Tarjetitas. Modo Regalar, 10 tarjetas, total $500, A partes iguales, y los destinatarios ya pegados. Toca "Ver reparto": 10 × $50 y la tarifa del servicio. Escribe el celular y toca "Cobrar con CoDi". | "Tarjetitas vive dentro del admin de la tienda. Pido un lote: diez tarjetas, quinientos pesos, a partes iguales. Antes de cobrar me enseña el reparto exacto, centavo por centavo, y lo que cuesta el servicio. Pongo mi celular y cobro." |
| 4 | 1:00–1:20 | Celular: llega la notificación CoDi del banco, la abres y pagas. Corte a la compu: el lote pasa de "Esperando pago" a "Pagado" y a "Emitido". | "Me llega el cobro CoDi al banco. Es un cobro real, de un centavo porque estamos en modo demo. Pago, y en cuanto pey confirma, Tarjetitas reacciona solo: valida la firma del webhook y el monto, y emite el lote." |
| 5 | 1:20–1:45 | Admin > Productos > Tarjetas de regalo: las 10 tarjetas de $50 nuevas. Regresa al panel, toca WhatsApp en una tarjeta. Celular: se abre WhatsApp con el mensaje listo; abre la página de la tarjeta con el logo de Monetta. | "Ahí están las diez, como tarjetas de regalo nativas de Shopify. Cada una sale con su WhatsApp listo para mandar, su correo y su página con la marca de la tienda. También puedo bajar el lote completo en CSV." |
| 6 | 1:45–2:05 | Checkout de monetta.mx: escribe el código en "Código de descuento o tarjeta de regalo" y se ve el saldo aplicado. No hace falta terminar la compra. | "Quien la recibe la usa en el checkout oficial de la tienda, como cualquier tarjeta de regalo. Nadie marca órdenes como pagadas a mano." |
| 7 | 2:05–2:20 | Admin de la segunda tienda, con otra marca y otro color: el mismo panel, y su tarjeta con su logo. | "Y no es solo para una tienda: esta es otra marca, con el mismo código y el mismo backend. Si la tienda vende las tarjetas, el comprador paga con CoDi directo a la CLABE de la tienda. Tarjetitas nunca toca ese dinero." |
| 8 | 2:20–2:42 | Diagrama de arquitectura del README. Corte breve a la terminal con `pytest` en verde y `cdk deploy`. | "Por dentro: AWS CDK, API Gateway, cuatro Lambdas en Python y DynamoDB. El pago y el cambio de estado van en una sola transacción, un webhook repetido no hace nada, y cada código sale de un HMAC, así que un reintento nunca emite dos veces la misma tarjeta." |
| 9 | 2:42–2:52 | Logo o texto: "Tarjetitas · Tarjetas de regalo nativas de Shopify, cobradas con CoDi". | "Tarjetitas: tu tienda regala o vende tarjetas, las cobras con CoDi y llegan por WhatsApp." |

## Tomas de respaldo

- Si el push no llega a tiempo, usa el QR: deja el celular vacío en el panel, escanea el QR con la app del
  banco y paga. Cambia la voz de la toma 4 a "Escaneo el QR con mi banco".
- Si `giftCardCreate` no funciona en monetta.mx y usas el plan B, la toma 5 muestra la orden borrador
  pagada y el correo de Shopify con los códigos, y se quita el botón de WhatsApp de la voz.
- Si algo falla durante la grabación, no lo escondas: un "Faltan tarjetas" seguido de "Reintentar las que
  fallaron" también demuestra que reacciona al resultado.

## Subirlo

YouTube como "No listado", título "Tarjetitas · Bounty Shopify · Hackatón México 2026 pey". Revisa que
dure 3:00 o menos y que no se vea ninguna llave, CLABE completa ni código de tarjeta de Monetta que siga
activo.
