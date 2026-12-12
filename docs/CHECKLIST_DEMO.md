# Checklist de la demo pública de Tarjetitas

El jurado pide (según tu resumen del bounty): que funcione en producción, un cobro CoDi real, que reaccione
al resultado, una demo pública y un video de 3 minutos o menos. El panel vive dentro del admin de Shopify,
así que el jurado no puede abrirlo. La demo pública es: el video, una tarjeta de muestra que cualquiera
abre, y su canje en la tienda de desarrollo.

## Un día antes

- [ ] `cdk deploy -c demo_cent_mode=1` hecho, y `ApiUrl` anotada en el README.
- [ ] Secreto `tarjetitas/app` con las 2 apps de Shopify y la llave, el `whsec_` y el `bankAccountId` de tu
      cuenta de pey. La `llave_codigos` que creó CDK sigue igual.
- [ ] Webhook de pey registrado con la salida `WebhookTarjetitas`.
- [ ] Tarjetas de regalo activadas en monetta.mx y en la tienda de desarrollo (Configuración > Tarjetas de
      regalo).
- [ ] App instalada en las 2 tiendas. Al abrirla, el panel carga y no sale "App desconocida".
- [ ] "Marca de la tarjeta" llena en cada tienda: logo con liga https y color distinto en cada una.
- [ ] Tienda de desarrollo con el gateway de prueba de Shopify activado, para que un canje se pueda
      terminar sin pagar.

## Ensayo completo (con 1 centavo, antes de grabar)

- [ ] Lote de 2 tarjetas en la tienda de desarrollo, con push a tu celular. Te llega el cobro y lo pagas.
- [ ] El lote pasa a "Pagado" y luego a "Emitido" sin recargar. Si se queda en "Esperando pago", revisa
      en CloudWatch los logs de `PeyWebhook`: `firma_invalida`, `ignorado` o `monto_incorrecto` dicen
      qué falló. Es la primera vez que este backend habla con pey.
- [ ] Las 2 tarjetas aparecen en Productos > Tarjetas de regalo.
- [ ] El botón de WhatsApp abre el mensaje con la liga de la tarjeta, y la página `/t/...` muestra monto,
      código y marca.
- [ ] El código se aplica en el checkout de la tienda de desarrollo.
- [ ] Repite el lote con QR (celular vacío) y paga escaneando con tu banco.

## Grabación

- [ ] Sigue [GUION_VIDEO.md](GUION_VIDEO.md). Lote de 10 · $500 · a partes iguales en monetta.mx.
- [ ] En destinatarios pon al menos una línea con tu propio WhatsApp, para que el envío se vea en tu
      celular. No uses números de otras personas sin su permiso.
- [ ] Notificaciones del celular en silencio, salvo la del banco. Que no se vean saldos, CLABE completa,
      llaves ni el portal de pey.
- [ ] Video de 3:00 o menos, subido a YouTube como "No listado".

## Después de grabar

- [ ] **Desactiva en monetta.mx las 10 tarjetas de la demo.** En modo demo se pagan con 1 centavo, pero
      valen $50 cada una de verdad en esa tienda. Productos > Tarjetas de regalo > cada una > Desactivar.
- [ ] Deja activa una tarjeta de muestra **solo en la tienda de desarrollo**, y pon su liga `/t/...` en el
      README y en el formulario. Nunca publiques la liga de una tarjeta de monetta.mx.
- [ ] Pon en el README y en el formulario: video, repositorio, `ApiUrl`, URL y contraseña de la tienda
      de desarrollo.
- [ ] Deja el stack desplegado y el modo demo encendido hasta que pase el jurado (anuncio el 19 de
      diciembre, según pey.build).

## Si el jurado quiere probar un lote él mismo

Puedes invitar a alguien del jurado como colaborador o personal de la tienda de desarrollo, si Shopify te
lo permite en ese tipo de tienda. Con eso abre la app en el admin y hace un lote de 1 centavo con su propio
CoDi. No lo he comprobado.
