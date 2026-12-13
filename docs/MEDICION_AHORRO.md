# Hoja de medición: emisión manual en Shopify vs. Tarjetitas

Esta hoja permite medir con transparencia el tiempo y los pasos que ahorra un comercio mexicano al emitir el mismo lote de fidelización (**3 clientes · $100 MXN repartidos en $33.34, $33.33 y $33.33**, más referencia para **10 clientes**).

> **Transparencia:** se distingue estrictamente entre **mediciones locales/simuladas obtenidas** y **mediciones en vivo pendientes** (marcadas como `[pendiente medición en vivo]`).

## 1. Comparativa de pasos por lote (mismo lote de 3 tarjetas)

| Paso del comercio | Proceso manual en Shopify Admin + WhatsApp | Con Tarjetitas |
|---|---|---|
| 1. Calcular reparto exacto (centavos) | En hoja de cálculo o calculadora (`33.34`, `33.33`, `33.33`) | Automático en servidor al pegar filas |
| 2. Crear tarjetas en Shopify | 3 formularios manuales en *Productos > Tarjetas de regalo* (escribir monto, nota y código/guardar × 3) | 0 formularios manuales: 1 autorización CoDi crea las 3 vía `giftCardCreate` |
| 3. Copiar códigos y redactar WhatsApp | Abrir cada tarjeta, copiar código, redactar 3 mensajes distintos cuidando no cruzar montos ni clientes | Enlace individual revocable + mensaje personal listo por destinatario (código nunca en claro en la URL) |
| 4. Recuperar un error parcial | Revisar manualmente cuáles tarjetas sí se crearon y evitar duplicar códigos | 1 clic en «Recuperar tarjeta pendiente» con reconciliación idempotente y sin segundo cobro |
| **Total de acciones manuales (3 tarjetas)** | **~18 acciones repetitivas** (6 por tarjeta) | **4 acciones** (pegar filas, revisar reparto, aprobar 1 push CoDi, enviar mensajes) |
| **Total de acciones manuales (10 tarjetas)** | **~60 acciones repetitivas** | **4 acciones + envío asistido de mensajes** |

## 2. Registro de mediciones obtenidas vs. pendientes

| Métrica | Lote 3 tarjetas (Simulación local verificada) | Lote 3 tarjetas (Monetta / tienda real) | Lote 10 tarjetas (Referencia) |
|---|---:|---:|---:|
| Tiempo manual en Shopify Admin (cronometrado) | _[pendiente cronometrar en tienda real]_ | _[pendiente medición en vivo]_ | _[pendiente medición en vivo]_ |
| Tiempo de cálculo y validación de vista previa | `< 15 ms` (servidor loopback local) | _[pendiente medición en vivo]_ | `< 20 ms` (local) |
| Tiempo de emisión automática tras webhook CoDi | `1–5 ms` (adaptador Shopify simulado, medido en `emision_ms`) | _[pendiente medición en vivo]_ | _[pendiente medición en vivo]_ |
| Cobros CoDi generados | `1` (verificado con doble clic y webhook repetido) | _[pendiente evidencia real]_ | `1` |
| Tarjetas duplicadas tras fallo parcial + recuperación | `0` (2/3 -> recuperar -> 3/3 con mismo pago) | _[pendiente medición en vivo]_ | `0` |

## 3. Cómo llenar las columnas en vivo mañana

1. Abre un cronómetro y crea 3 tarjetas manualmente en el admin de Shopify (sin usar Tarjetitas) anotando los segundos desde «Crear tarjeta» hasta tener los 3 mensajes de WhatsApp redactados.
2. Desactiva esas 3 tarjetas de prueba.
3. Ejecuta el mismo lote con Tarjetitas y anota el tiempo total (pegado -> push CoDi -> `emision_ms` mostrado en el recibo del lote -> mensajes listos).
4. Sustituye únicamente las celdas `[pendiente medición en vivo]` con tus números cronometrados.
