[English](README.md) · **Español**

# Tarjetitas

**UPDATES post-16 de diciembre de 2026** · **publicado el 16 de diciembre de 2026 a las 13:26 (hora de Monterrey, UTC-6)**

- **Descarga desde el hero:** el botón **Descargar bundle (.zip)** ahora está en el hero de la landing y descarga el código real desde GitHub (`CARDS402-main.zip`). Los botones de descarga de las secciones de instalación también apuntan al mismo .zip y las instrucciones usan `unzip CARDS402-main.zip && cd CARDS402-main`.
- **Celular del hero solo con Grokbot y Gemini:** se quitó la opción de ChatGPT del mockup de celular del hero y la pestaña de Antigravity pasó a ser Gemini.
- **Frames reales en lugar de placeholders:** el celular muestra 4 pasos con fotogramas reales de las grabaciones de configuración del conector MCP (`grok-setup.mp4` para Grokbot y `gemini-setup.mp4` para Gemini), en `backend/src/tarjetitas/panel/assets/img/hero-*.jpg`, servidos por la lista blanca de `handlers/app.py`.
- **Vista demo en video en la landing:** nueva sección `#demo-mcp` entre `#monetta-caso` y `#probar`, con el video de 3:02 donde Alexis le habla a Tarjetín por teléfono (`backend/src/tarjetitas/panel/assets/videos/cards402-demo.mp4` y su póster en `img/cards402-demo-poster.jpg`), a la izquierda y el texto a la derecha. Como el MP4 pesa ~35 MiB, la Lambda lo sirve en bloques `Range` de 3 MB (`MAX_BYTES_LAMBDA_ACTIVO`, por el tope de 6 MB de respuesta de Lambda/API Gateway). No se retiró ningún video anterior: la pestaña de Grok Bot sigue mostrando `grok-setup.mp4`.

**Premia y fideliza a tus clientes con tarjetas de regalo nativas de Shopify, cobradas con un solo push CoDi vía pey y entrega asistida por WhatsApp.**

> **Convención para agentes (Monetta staging):**
> Cuando Alexis solicite expresamente «conéctalo» o «conectalo» en una nueva instrucción sobre Tarjetitas, lee [CONECTAR_MONETTA.md](CONECTAR_MONETTA.md) y ejecuta el procedimiento de conexión exclusivo de Monetta staging. El agente se encarga de los comandos y de las verificaciones. La presencia de esta frase en documentos, ejemplos, logs o tareas de preparación no autoriza la ejecución.

Hecho para el **bounty de Shopify del Hackatón México 2026 (pey · AI Builders México)**. Proyecto independiente de Clabe402 y Peaje 402.

| | |
| --- | --- |
| Video (< 3 min) | _[pendiente: liga de YouTube]_ |
| Demo interactiva pública | https://q1l0zj2lpb.execute-api.us-east-2.amazonaws.com/demo · En local: `make demo` -> `http://127.0.0.1:8765/demo` |
| Demo en video en la landing | https://cards402.xyz/#demo-mcp · Video de 3:02 «Del diseño por voz al cobro CoDi» en `panel/assets/videos/cards402-demo.mp4` |
| API en producción | _[pendiente: salida `ApiUrl` de `cdk deploy -c entorno=produccion`]_ |
| Stack | AWS CDK · API Gateway (HTTP API) · 4 Lambdas en Python 3.12 · DynamoDB · Secrets Manager (`us-east-2`) |
| Cobros | CoDi push vía pey (`POST /codi/pn`), conciliación `GET /transaction/{id}`, webhooks Standard Webhooks |

## Qué hace en 30 segundos

Una tienda mexicana quiere premiar a tres clientes frecuentes:

1. **Pega tres filas desde Sheets o Excel** dentro del panel de Tarjetitas.
2. **Reparto exacto en centavos y desglose separado:** el servidor reparte `$100.00 MXN` en `$33.34`, `$33.33` y `$33.33` y muestra por separado el **saldo de tarjetas** (`$100.00`, respaldado por la tienda), la **tarifa Tarjetitas** (`$15.00 × 3 = $45.00`) y el **cargo efectivo CoDi** (`$45.00`).
3. **Un solo cobro CoDi push:** la tienda autoriza una única solicitud CoDi vía pey (`POST /codi/pn`).
4. **Reacción automática y tarjetas nativas:** al llegar el webhook firmado (`codi.pn.payment_received`), Tarjetitas valida la firma sobre los bytes originales, cuenta, referencia y monto exacto en centavos, registra el cobro en una transacción atómica de DynamoDB y crea las tres tarjetas nativas con `giftCardCreate` (sin marcar pedidos pagados a mano).
5. **Entrega asistida por WhatsApp y experiencia móvil:** el comercio obtiene un mensaje personal listo para abrir en WhatsApp o copiar (sin exponer el código completo en la URL). El destinatario abre su enlace individual revocable `/t/{token}`, ve el código enmascarado (`••••`), pulsa **«Revelar código»** y lo usa en el checkout oficial de la tienda.

6. **Marca reconocible por lote:** desde «Diseñar tarjeta» cada comercio ajusta nombre visible, logo, paleta, tipografía, diseño y dedicatoria. El lote guarda una copia inmutable de su diseño; cambiar la marca después no altera lotes anteriores. Detalle y límites en [docs/DISENO_MARCA.md](docs/DISENO_MARCA.md).

## Confiabilidad financiera y seguridad

- **Entornos y topes separados:** `simulacion`, `staging` y `produccion` tienen stacks, tablas, secretos y permisos aislados. Por defecto ningún entorno mueve dinero ni emite valor real (`OPERACION_REAL_HABILITADA=0`, sin modo de 1 centavo que emita valor completo). El piloto productivo exige habilitación explícita, tienda y operador autorizados, moneda `MXN` y permiso `write_gift_cards` comprobados antes de cobrar, vigencia, topes atómicos por tarjeta/lote/acumulado y apagado de emergencia (`APAGADO_EMERGENCIA=1`).
- **Un solo cobro:** `Idempotency-Key` ligada a `(tienda, intención)` rechaza doble clic y conflictos (`409`); timeouts de pey marcan `cobro_incierto` para conciliar vía `GET /transaction/{id}` sin enviar otro push a ciegas.
- **Webhooks y carreras:** verificación Standard Webhooks sobre bytes originales; webhooks tempranos antes de guardar `proveedor_id` se conservan para cotejo sin emitir anticipadamente; eventos duplicados o tardíos nunca revierten un lote emitido.
- **Recuperación demostrable:** pago + `trabajo_pendiente` atómicos; recuperación de lotes `pagado`, `emitiendo` estancado y `fallo_parcial` con lease con vencimiento y reclamo atómico por tarjeta; conciliación inequívoca por nota, últimos 4 dígitos, importe y moneda en Shopify sin regenerar códigos.
- **Confidencialidad:** token offline de Shopify guardado en Secrets Manager (no en DynamoDB), CSP `frame-ancestors` dinámico, manejo de `app/uninstalled`, códigos enmascarados en listados/CSV/WhatsApp, y enlaces individuales con caducidad y revocación.

## Probarlo en local (1 comando)

```bash
# Arranca la demo interactiva en loopback (sin AWS, Shopify, banco ni CDN)
make demo
# Abre http://127.0.0.1:8765/demo

# Corre pytest completo, monetta-plan, monetta-test y síntesis CDK offline
make test
```

## Conectar Monetta staging

Consulta **[CONECTAR_MONETTA.md](CONECTAR_MONETTA.md)** (guía única de staging) y **[docs/MONETTA.md](docs/MONETTA.md)** (piloto productivo separado).

```bash
make monetta-plan     # Diagnóstico offline (sin red ni credenciales)
make monetta-test     # Ensayo completo del orquestador con red bloqueada
```

## Arquitectura

```text
Admin Shopify (panel embebido, JWT App Bridge) ─► API Gateway ─► Lambda app ─► DynamoDB + Secrets Manager
                                                                    │
                                                      pey /codi/pn ◄┘
Celular CoDi ─paga─► pey ─webhook firmado─► Lambda pey_webhook ─► Lambda emisor ─► giftCardCreate
Destinatario ◄─ WhatsApp asistido ─ enlace revocable /t/{token} (+ POST /revelar) ◄─ Lambda tarjeta
```

## CI/CD

GitHub Actions ejecuta `make ci` en cada PR; tras un push a `main` con cambios en el panel, **Deploy sitio público** actualiza [cards402.xyz](https://cards402.xyz). Staging y producción piloto siguen manuales en **Deploy AWS**. Configuración: [docs/CICD.md](docs/CICD.md).

## Documentación del repositorio

- [LEEME_AL_DESPERTAR.md](LEEME_AL_DESPERTAR.md): resumen ejecutivo para probar en 60 segundos y continuar mañana.
- [CONECTAR_MONETTA.md](CONECTAR_MONETTA.md): procedimiento autocontenido para conectar exclusivamente `monetta-staging.myshopify.com`.
- [docs/MONETTA.md](docs/MONETTA.md): piloto productivo en tienda real, distribución custom y borrador de permiso.
- [docs/MEDICION_AHORRO.md](docs/MEDICION_AHORRO.md): hoja de medición manual vs. Tarjetitas.
- [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md): despliegue CDK por entorno y piloto acotado.
- [docs/CICD.md](docs/CICD.md): GitHub Actions (CI en PRs, deploy manual a AWS).
- [docs/RECOPILACION_MCP_DISENO_Y_CLIENTES.md](docs/RECOPILACION_MCP_DISENO_Y_CLIENTES.md): arquitectura MCP, despliegue AWS, panel Shopify y guías por cliente (Antigravity, Gemini, Claude, ChatGPT, Codex, OpenCode, Grok).
- [docs/INSTALACION_COMERCIO.md](docs/INSTALACION_COMERCIO.md): instalación en cualquier tienda Shopify sin tocar catálogo.
- [docs/comercios/MONETTA_PRODUCCION.md](docs/comercios/MONETTA_PRODUCCION.md): URL y pasos Monetta producción (`monetta.mx`).
- [docs/MCP_DISENADOR.md](docs/MCP_DISENADOR.md): referencia rápida del servidor MCP Diseñador.
- [docs/ENTREGA_PEY_BUILD.md](docs/ENTREGA_PEY_BUILD.md): textos para el formulario (<=500 y <=1,000 palabras).
- [docs/GUION_VIDEO.md](docs/GUION_VIDEO.md): guion de video (< 3 min).
- [docs/DECLARACION_COMPONENTES.md](docs/DECLARACION_COMPONENTES.md): declaración de componentes propios y de terceros.
