# Siguientes acciones humanas para entregar Tarjetitas

Cierre oficial del Hackatón México 2026: **15 de diciembre de 2026, 23:59 (CDMX, UTC-6)**.

| Orden | Acción humana | Duración est. | Qué desbloquea |
|---:|---|---:|---|
| 1 | Abrir un agente en este repo, habilitar acceso oficial a Shopify y decirle **«conéctalo»** ([CONECTAR_MONETTA.md](../CONECTAR_MONETTA.md)) | 10–15 min | Panel embebido abierto y autenticado en `monetta-staging.myshopify.com`, comprobando GraphQL, `MXN` y `write_gift_cards` sin escrituras comerciales |
| 2 | Revisar el producto en local (`make demo` -> `http://127.0.0.1:8765/demo`) y cerrar dirección visual editando `panel/tema.css` y `panel/textos.js` | 20–30 min | Estética final sin tocar lógica de pagos |
| 3 | Enviar al dueño de Monetta el borrador de permiso por separado de [MONETTA.md](MONETTA.md) y confirmar inscripción del proyecto y credenciales exclusivas de pey | 15 min + espera | Autorización para piloto acotado en tienda real y cumplimiento de reglas de pey |
| 4 | Probar `giftCardCreate` en la tienda real autorizada (y desactivar la tarjeta de $1.00 con `giftCardDeactivate`) | 10 min | Confirmación definitiva de emisión nativa en el plan de la tienda |
| 5 | Desplegar stack `produccion` con topes estrictos (`docs/DESPLIEGUE.md`) y publicar `/demo` accesible sin invitación | 30–45 min | Backend productivo + demo pública para el jurado |
| 6 | Ejecutar el piloto único autorizado (1 push CoDi real, 3 tarjetas, WhatsApp asistido, aplicación en checkout sin completar compra), medir ahorro ([MEDICION_AHORRO.md](MEDICION_AHORRO.md)) y grabar video (< 3:00, [GUION_VIDEO.md](GUION_VIDEO.md)) | 45–60 min | Evidencia productiva obligatoria del bounty |
| 7 | Revocar enlaces, desactivar todas las tarjetas reales de prueba (`giftCardDeactivate`) y comprobar saldo residual `$0.00 MXN` | 10 min | Exposición cero en la tienda real |
| 8 | Completar marcadores pendientes en [ENTREGA_PEY_BUILD.md](ENTREGA_PEY_BUILD.md) y enviar formulario en `pey.build` | 20 min | Entrega oficial completada |
