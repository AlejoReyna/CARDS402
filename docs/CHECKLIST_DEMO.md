# Checklist de demo pública y prueba real acotada

## 1. Demo pública interactiva (`/demo`, sin instalación ni dinero real)

La demo pública permite que cualquier miembro del jurado pruebe el producto completo en 60 segundos sin invitación:

- [ ] URL pública de `/demo` accesible en ventana incógnito desde escritorio y celular.
- [ ] Rótulo persistente visible: **«Simulación · sin cobro ni saldo real»**.
- [ ] **«Probar con tres regalos»** calcula `$100.00` -> `1 × $33.34 + 2 × $33.33`, Tarifa `$45.00` y Cargo CoDi `$45.00`.
- [ ] Escenario opcional **«¿Qué pasa si falla una tarjeta?»** termina en `2/3`, **«Recuperar tarjeta pendiente»** completa `3/3` con el mismo cobro, y **«Repetir webhook de pey»** confirma `duplicado` (1 cobro, 3 tarjetas).
- [ ] **«Vista previa WhatsApp»** y **«Vista móvil del regalo»** muestran el código enmascarado primero y revelación explícita al pulsar **«Revelar código»**, sin llamar a servicios reales.
- [ ] Cero errores de consola, cero peticiones 404/500 y cero salidas a pey, Shopify o WhatsApp reales.

## 2. Prueba productiva real acotada (para evidencia del video y del bounty)

> **Importante:** Shopify no admite transacciones reales con tarjetas de regalo en tiendas de desarrollo. Para demostrar canje en checkout necesitas una tienda real autorizada (ver [MONETTA.md](MONETTA.md)).

- [ ] Permiso escrito del dueño de la tienda obtenido por separado (instalación, presupuesto, checkout, video, uso de marca).
- [ ] Stack productivo desplegado con `PILOTO_HABILITADO=1`, `TIENDAS_AUTORIZADAS`, `OPERADORES_AUTORIZADOS`, vigencia y topes atómicos.
- [ ] Credenciales de pey exclusivas de Tarjetitas configuradas en `tarjetitas/produccion/app` y webhook registrado.
- [ ] Un único lote autorizado de 3 tarjetas (`$100.00` -> `$33.34 / $33.33 / $33.33`, tarifa `$45.00`), 1 push CoDi real aprobado desde tu celular, verificación de llegada del webhook y creación de 3 tarjetas nativas en *Productos > Tarjetas de regalo*.
- [ ] Entrega asistida por WhatsApp a tu propio número de prueba, apertura de `/t/{token}` en celular, revelación del código y aplicación en el checkout oficial (sin completar compra salvo autorización expresa).
- [ ] Medición de tiempo manual vs. Tarjetitas anotada en [MEDICION_AHORRO.md](MEDICION_AHORRO.md).

## 3. Limpieza obligatoria inmediatamente después de grabar

- [ ] Revocar todos los enlaces `/t/{token}` desde el panel de Tarjetitas.
- [ ] Desactivar **todas** las tarjetas de prueba reales en Shopify (`giftCardDeactivate`) y comprobar saldo residual `$0.00 MXN`.
- [ ] Verificar que el video (< 3:00, YouTube «No listado») no muestra llaves, CLABE completa, datos personales de terceros ni códigos canjeables activos.
- [ ] Nunca entregar enlaces o códigos canjeables de una tienda real al jurado.
