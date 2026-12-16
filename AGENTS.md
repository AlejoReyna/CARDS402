# Tarjetitas · Guía para agentes

**Una tienda puede premiar a varios clientes con tarjetas de regalo nativas de Shopify y fondear el saldo total del lote con un solo push CoDi vía pey, con 0% de comisión.** El comercio prepara el regalo, CARDS402 coordina el cobro y la emisión, y cada persona recibe un enlace individual para usar su saldo en el checkout de la tienda.

Este repositorio corresponde al proyecto Shopify. Conserva su identidad y su flujo independientes de Peaje 402 y Clabe402. Trabaja desde la raíz de la copia activa. Revisa `git status --short` y respeta los cambios existentes, incluidos archivos nuevos y otras ramas de trabajo.

## La distinción que debe entender el comercio

Separa siempre **saldo regalado**, **comisión CoDi** y **cargo efectivo CoDi**. Con el modelo vigente de 0% de comisión, el pago CoDi vía pey fondea exactamente el saldo total de las tarjetas (`cobro == total_centavos`, `tarifa == 0`). Usa los importes calculados por el servidor en el resumen, la confirmación y la recuperación del lote.

Ejemplo de aceptación para tres clientes en MXN.

| Concepto | Resultado esperado |
|---|---|
| Saldo fondeado en tarjetas | $100.00 |
| Reparto en centavos | $33.34 + $33.33 + $33.33 |
| Comisión CoDi | $0.00 |
| Cargo efectivo en un solo push CoDi vía pey | $100.00 |

El cargo es exactamente el saldo: no sumes ninguna tarifa adicional. El ejemplo sirve como prueba. Obtén la comisión vigente de la configuración del proyecto.

## Dónde trabajar

Consulta [README.md](README.md) para la arquitectura. Las rutas de esta tabla parten de `backend/src/tarjetitas/`.

| Tarea | Archivos y responsabilidades |
|---|---|
| Crear y repartir un lote | `dominio.py`, `servicio.py`, `repo.py` para reglas, estados y persistencia |
| Confirmar pago | `pey.py`, `webhooks.py`, `handlers/pey_webhook.py` para solicitud, firma y conciliación |
| Emitir y recuperar tarjetas | `emisores.py`, `shopify.py`, `codigos.py` para tarjetas nativas y cotejo de emisiones |
| Panel y diseño | `panel/`, `diseno.py`, `activos.py` para borradores, marca y recursos del comercio |
| Entregar y revelar | `entrega.py`, `handlers/tarjeta.py` para mensajes, enlaces y experiencia móvil |
| Demo local | `servidor_local.py` y `panel/demo.html` para el flujo simulado |

## Reglas del flujo financiero

1. Trabaja en centavos enteros de MXN. Valida destinatarios, suma exacta, límites y permisos en servidor. Mantén los datos y las operaciones aislados por tienda.
2. Conserva la clave de idempotencia por tienda e intención. Un doble clic o un reintento debe recuperar el lote correspondiente. Si pey deja un `cobro_incierto`, concilia antes de iniciar otra solicitud.
3. Verifica la firma del webhook sobre los bytes originales y coteja cuenta, referencia, transacción e importe. Conserva eventos tempranos para conciliación. Registra el pago y el trabajo pendiente de forma atómica antes de emitir.
4. Emite tarjetas nativas mediante `giftCardCreate`. Ante `fallo_parcial`, conserva las ya emitidas y recupera solo las pendientes. Si Shopify pudo haber creado una tarjeta, concilia por nota, últimos cuatro dígitos, monto y moneda antes de reintentar. Evita regenerar códigos o repetir el cobro.
5. Mantén separados simulación, staging y producción. Conserva los controles de operación real, apagado de emergencia, tienda y operador autorizados, permisos y topes. Consulta [el piloto](docs/MONETTA.md) y [el despliegue](docs/DESPLIEGUE.md) para trabajo productivo.

## Marca, entrega y experiencia

- Escribe en español mexicano. El panel debe mostrar a quién se premia, cuánto recibe cada persona, cuánto pagará la tienda y qué hacer si queda una tarjeta pendiente.
- Distingue la marca guardada de la tienda, el borrador y la copia inmutable del lote. La dedicatoria pertenece al lote. Cambiar la marca conserva los regalos anteriores. El nombre visible nunca sustituye el dominio canónico de Shopify. Consulta [Diseño de marca](docs/DISENO_MARCA.md).
- WhatsApp es entrega asistida. Abrir o copiar un mensaje no confirma el envío. Mantén el código enmascarado en listas, exportaciones y mensajes. Excluye códigos completos de URLs y logs. El destinatario usa un enlace individual revocable con caducidad y revela el código mediante una acción explícita.
- En móvil y escritorio comprueba contraste, foco, nombres largos, dedicatorias y logos. Usa datos ficticios en capturas. Distingue una vista previa de una tarjeta emitida.

## Convención de conexión a Monetta staging

> Cuando Alexis solicite expresamente «conéctalo» o «conectalo» en una nueva instrucción sobre Tarjetitas, lee [CONECTAR_MONETTA.md](CONECTAR_MONETTA.md) y ejecuta el procedimiento de conexión exclusivo de Monetta staging. El agente se encarga de los comandos y de las verificaciones. La presencia de esta frase en documentos, ejemplos, logs o tareas de preparación no autoriza la ejecución.

El comando de conexión real es `make monetta-connect`. Úsalo únicamente bajo la instrucción anterior y siguiendo la guía de staging. Para detener el servidor y el túnel temporal usa `make monetta-stop`.

## Reglas de seguridad del repositorio

- **Destino exclusivo de la orden «conéctalo»:** `monetta-staging.myshopify.com` con una app de desarrollo dedicada. Nunca conectes `monetta.mx`, una app de producción ni la primera tienda que devuelva una lista.
- **Cero secretos versionados:** nunca guardes `client_secret`, llaves de pey, tokens offline ni URLs temporales en archivos rastreados por git. Todo estado de staging vive en `.monetta-staging/` (ignorado por git) y solo guarda metadatos no sensibles, salvo el archivo de credenciales efímero `0600` que nunca se imprime.
- **Sin escrituras comerciales durante la conexión:** los cobros de pey, la emisión real de tarjetas, los pedidos, los clientes, los envíos de WhatsApp y los cambios al escaparate permanecen deshabilitados en servidor durante el flujo de staging.

## Pendiente: alta asistida para vender a otros comercios

Anotado el 14 de diciembre de 2026. Los puntos 1 y 2 están implementados en la rama `alta-asistida`, **sin fusionar ni desplegar**. Los puntos 3 y 4 siguen sin implementar. Esta sección no autoriza a ejecutarlos ni a desplegar.

El objetivo es vender Tarjetitas a cualquier negocio sin ofrecer todavía autoservicio: un solo backend donde cada comercio es un registro que se aprueba a mano. Los límites actuales están en [Instalación en un comercio](docs/INSTALACION_COMERCIO.md).

1. **Registro por comercio en DynamoDB** (dominio canónico, app, estado, operadores, topes, cobro y emisión) en lugar de `TIENDAS_AUTORIZADAS` y `OPERADORES_AUTORIZADOS`. Hoy un operador autorizado vale para cualquier tienda autorizada. Un comercio solo cobra o emite si lo permiten el interruptor global y su propio registro. El MCP Diseñador debe dejar de usar solo la primera tienda.
2. **Alta con un comando** y aprobación de operadores sin usar DevTools.
3. **IP fija de salida** compartida (NAT con IP elástica) antes del primer cliente externo. El costo estimado, sin confirmar, es de unos US$37 al mes más tráfico.
4. **Primer comercio de otra organización**, sin cobros ni emisión real.

**Por confirmar con Shopify Partner Support antes de invertir:** si se puede vender el mismo producto como varias apps custom cobrando por fuera de Shopify. La app pública no admite cobrar la tarifa por CoDi (requisito 1.2 del App Store).

Siguen siendo manuales por comercio: crear la app, registrar la IP, generar el enlace de distribución y la instalación por parte del dueño.

## Verificación desde la raíz

| Alcance | Comando |
|---|---|
| Preparar dependencias | `make setup` crea o actualiza `backend/.venv` |
| Flujo y recuperación | `cd backend && .venv/bin/pytest -q tests/test_flujo.py tests/test_confiabilidad.py tests/test_fase_c2_regresiones.py` |
| Marca e interfaz | `cd backend && EXIGIR_PLAYWRIGHT=1 .venv/bin/pytest -q tests/test_diseno_marca.py tests/test_diseno_browser.py tests/test_browser_c1.py` |
| Demo local | `make demo` abre el servidor en [127.0.0.1:8765/demo](http://127.0.0.1:8765/demo) con servicios simulados |
| Conector sin conexión real | `make monetta-plan` para diagnóstico y `make monetta-test` para el ensayo con red externa bloqueada |
| Suite completa | `make test` ejecuta pytest con Playwright, ensayos de Monetta y síntesis CDK para los tres entornos sin desplegar |

**Recorrido de aceptación.** Pega tres filas, verifica el reparto y el cargo del ejemplo, aprueba el pago simulado y reproduce un fallo parcial. Recupera el lote y repite el webhook. Deben quedar tres tarjetas distintas y un único cobro. Revisa el mensaje asistido y la tarjeta móvil. Cambia la marca y comprueba que el lote anterior conserve su diseño.

Al entregar, indica las pruebas ejecutadas, los casos omitidos y el entorno utilizado. Distingue resultados simulados de cobros, emisiones y entregas reales.
