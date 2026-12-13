# Guion del video de Tarjetitas (máx. 3:00)

- **Duración meta:** 2:40 (margen de 20 segundos bajo el límite de 3:00).
- **Regla de oro:** abrir en el segundo 0 con el lote de 3 regalos y el celular en pantalla (nada de perder los primeros 30 segundos hablando de otras apps). Reservar la simulación de fallos parciales para la demo interactiva `/demo`, y usar el video para la evidencia productiva real.
- **Seguridad en cámara:** silenciar notificaciones excepto banco/WhatsApp; ocultar CLABE completa, llaves, secretos y desactivar todas las tarjetas reales de prueba al terminar la toma.

| # | Tiempo | Toma en pantalla | Voz en off (aprox. 295 palabras) |
|---|---|---|---|
| 1 | 0:00–0:25 | Pantalla dividida: admin de Shopify con Tarjetitas abierto + celular al lado. Pegando 3 filas desde Sheets: $100 MXN repartidos en $33.34, $33.33 y $33.33. Se ven separados Saldo ($100), Tarifa ($45) y Cargo CoDi ($45). | "Una tienda mexicana quiere premiar a tres clientes frecuentes hoy. Con Tarjetitas pega tres filas desde su hoja de cálculo, reparte cien pesos al centavo exacto —treinta y tres con treinta y cuatro y dos de treinta y tres con treinta y tres—, revisa la tarifa de servicio y autoriza un solo cobro CoDi." |
| 2 | 0:25–0:55 | Clic en **«Autorizar cobro CoDi»**. En el celular llega la notificación push de CoDi vía pey, la apruebas en la app del banco. Sin recargar, el recibo del lote cambia automáticamente a **Pagado** y **Emitido (3/3)**. | "La solicitud push de CoDi llega al celular. En cuanto el banco confirma el pago, pey dispara un webhook firmado. Tarjetitas valida la firma sobre los bytes originales, el monto exacto en centavos y la referencia, registra el cobro en una transacción atómica y crea las tres tarjetas automáticamente." |
| 3 | 0:55–1:25 | Pestaña *Productos > Tarjetas de regalo* en Shopify: aparecen las 3 tarjetas nativas recién creadas con sus montos exactos. Regreso al panel de Tarjetitas: clic en **«Abrir WhatsApp»** en una tarjeta; el mensaje aparece listo con el enlace personal (sin código en claro). | "Aquí están en Shopify: tarjetas de regalo nativas creadas con la API oficial `giftCardCreate`, sin marcar pedidos pagados a mano. Desde el panel, el comercio abre WhatsApp con el mensaje listo para enviar y marca su entrega. El código completo nunca viaja en la liga ni en el chat." |
| 4 | 1:25–1:55 | Celular del destinatario: abre el enlace `/t/...`, ve la tarjeta con la marca de la tienda y el código enmascarado (`••••`), toca **«Revelar código»**, lo copia y lo aplica en el checkout oficial de la tienda viendo el saldo aplicado (sin completar compra). | "Quien recibe el regalo abre su enlace en el celular, revela su código con un toque y lo usa directo en el checkout oficial de la tienda. Y si la tienda necesita cancelar un enlace compartido por error, puede revocarlo desde el panel." |
| 5 | 1:55–2:25 | Breve plano de la demo interactiva `/demo` mostrando el fallo controlado `2/3` -> **«Recuperar tarjeta pendiente»** -> `3/3` + diagrama rápido de AWS CDK, API Gateway, 4 Lambdas en Python y DynamoDB. | "Por dentro corre en AWS CDK, API Gateway, cuatro Lambdas en Python y DynamoDB. Si el jurado quiere probarlo sin instalar nada, en la demo pública puede interrumpir la segunda tarjeta, recuperarla y comprobar que hubo un solo cobro y tres tarjetas distintas, incluso repitiendo el webhook." |
| 6 | 2:25–2:40 | Tarjeta de cierre con el ahorro medido y nombre del proyecto. | "Tarjetitas: tarjetas de regalo nativas de Shopify, cobradas con un solo CoDi y listas para WhatsApp." |

## Checklist rápido antes de subir a YouTube

- [ ] Duración total <= 3:00 (meta 2:40), visibilidad **No listado**.
- [ ] Sin llaves, tokens, CLABE completa ni códigos reales que sigan activos.
- [ ] Todas las tarjetas de prueba desactivadas (`giftCardDeactivate`) y saldo residual verificado en `$0.00 MXN`.
