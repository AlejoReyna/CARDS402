# Léeme al despertar · Tarjetitas

> **Estado de seguridad nocturna:** esta noche **NO hubo conexión real** a Monetta (ni staging ni producción), no se usaron credenciales reales, no se abrieron túneles, no se desplegó infraestructura en AWS ni se crearon cobros o tarjetas reales.

---

## 1. Mañana: abre el agente en el repo de Tarjetitas, habilita el acceso y dile «conéctalo»

- **Rama local activa:** `neon/tarjetitas-bounty-ready` (creada desde `77ca2c4` sin push, sin PR y sin tocar otros repos).
- **Guía única y autocontenida para el agente:** [CONECTAR_MONETTA.md](CONECTAR_MONETTA.md) (referenciada al inicio de [README.md](README.md), [AGENTS.md](AGENTS.md) y [GEMINI.md](GEMINI.md)).
- **Resultado real de los comandos offline esta noche:**
  - `make monetta-plan`: **OK (código 0, 0 bloqueos locales)**. Verificó sin red ni credenciales `python3.12` (3.12.16), `@shopify/cli 5.2.0`, `node v26.13.0`, `cloudflared 2026.10.7`, plantilla exclusiva `shopify-app/shopify.app.monetta-staging.toml.template`, `.gitignore` y handlers.
  - `make monetta-test`: **12/12 escenarios aprobados (código 0, red externa bloqueada)**. Probó primer acceso, instalación existente, doble ejecución idempotente, cambio de URL HTTPS con resincronización de TOML, login interrumpido + reanudación, bloqueo con 0 escrituras ante tienda equivocada (`monetta.mx` y otra tienda), bloqueo de app de producción, scopes incompletos (`panel_conectado_con_limitaciones`), credenciales ausentes, token expirado, guarda obligatoria de activación explícita y garantía de que la simulación nunca declara conexión real.
  - `make monetta-connect` (sin activación explícita): **bloqueado de forma segura (código 2, `activacion_requerida`)**.
- **Pasos externos inevitables mañana (cuando el agente corra `make monetta-connect`):**
  1. Login / MFA en el navegador oficial de Shopify CLI si tu sesión expiró.
  2. Consentimiento humano de instalación de la app de desarrollo dedicada en `monetta-staging.myshopify.com` (y abrir el enlace del panel una vez para que App Bridge complete el primer token exchange).
  3. Confirmación en el Dev Dashboard si Shopify solicita seleccionar o aprobar la versión de la app dedicada de staging.
- **Bloqueos locales restantes:** ninguno. La preparación offline de staging quedó completa y ensayada.

---

## 2. Abrir y recorrer el producto localmente en 60 segundos

- **URL local comprobada:** `http://127.0.0.1:8765/demo`
- **Comando único para arrancar (o reiniciar desde cero):**
  ```bash
  make demo
  ```
- **Recorrido de 60 segundos (botones exactos):**
  1. Abre `http://127.0.0.1:8765/demo` (verás la barra persistente **«Simulación · sin cobro ni saldo real»**).
  2. Haz clic en **«Probar con tres regalos»** -> pega 3 filas ficticias, reparte `$100.00` en `$33.34`, `$33.33`, `$33.33` y separa **Saldo de tarjetas (`$100.00`)**, **Tarifa Tarjetitas (`$45.00`)** y **Cargo efectivo CoDi (`$45.00`)**.
  3. *(Función estrella)* Marca la casilla **«Escenario opcional: ¿Qué pasa si falla una tarjeta?»**.
  4. Haz clic en **«Generar solicitud CoDi (simulada)»** (puedes recargar la página y comprobar que retoma el lote activo).
  5. En el paso 2, haz clic en **«Aprobar pago CoDi»** -> corre el flujo real de verificación Standard Webhooks y termina en **2/3 (`Faltan tarjetas`)**.
  6. Haz clic en **«Recuperar tarjeta pendiente»** -> completa **3/3 (`Emitido`)** con el mismo cobro.
  7. Haz clic en **«Repetir webhook de pey (probar idempotencia)»** -> confirma `resultado "duplicado"`, `Cobros procesados: 1`, `Tarjetas distintas en Shopify: 3`.
  8. Pulsa **«Vista previa WhatsApp»** (comprueba que el texto incluye el enlace personal sin exponer el código completo) y luego **«Ver regalo»** (o pestaña **«Vista móvil del regalo»**) -> pulsa **«Revelar código»** y **«Copiar código»**.
  9. Opcional: prueba **«Revocar enlace»** o **«Repetir campaña»**.

---

## 3. Archivos y variables para ajustar la estética sin tocar pagos

Toda la presentación visual y los textos viven separados de la lógica financiera:

- **Estilos y variables del panel y de `/demo`:** [backend/src/tarjetitas/panel/tema.css](backend/src/tarjetitas/panel/tema.css)
  - Variables centralizadas en `:root`: `--tt-bg`, `--tt-surface`, `--tt-surface-alt`, `--tt-ink`, `--tt-muted`, `--tt-border`, `--tt-accent`, `--tt-accent-hover`, `--tt-accent-ink`, `--tt-accent-soft`, `--tt-success`, `--tt-warn`, `--tt-danger`, `--tt-wa`, `--tt-font-sans`, `--tt-font-mono`, `--tt-radius`, `--tt-radius-lg`, `--tt-shadow`, `--tt-max-width`.
- **Textos editables de toda la interfaz:** [backend/src/tarjetitas/panel/textos.js](backend/src/tarjetitas/panel/textos.js) (`window.TARJETITAS_TEXTOS`).
- **Estilos de la tarjeta móvil del destinatario (`/t/{token}`):** bloque `:root` (`--tt-brand`, `--tt-bg`, `--tt-ink`, `--tt-muted`, `--tt-radius`, `--tt-font`) en [backend/src/tarjetitas/handlers/tarjeta.py](backend/src/tarjetitas/handlers/tarjeta.py).
- **Estructura HTML:** [backend/src/tarjetitas/panel/demo.html](backend/src/tarjetitas/panel/demo.html) y [backend/src/tarjetitas/panel/index.html](backend/src/tarjetitas/panel/index.html).

---

## 4. Pruebas verificadas, capturas y matriz de la rúbrica

### Verificaciones ejecutadas (`make test` + navegador Chrome headless)

- **`pytest`:** **73 pruebas aprobadas** (subió de 48 a 73; cubre dominio, topes atómicos, idempotencia de doble clic y conflictos `409`, timeout/conciliación `GET /transaction/{id}`, webhook temprano/duplicado/tardío/monto incorrecto, caída entre pago e invocación del emisor, fallo intermedio en DynamoDB, workers concurrentes con lease, conciliación estricta en Shopify, entornos y piloto, apagado de emergencia, aislamiento entre tiendas, `app/uninstalled`, revocación/expiración de enlaces, servidor `/demo` y modo `staging`, conector de Monetta y síntesis CDK).
- **Síntesis CDK offline sin credenciales reales:** aprobada para `simulacion`, `staging` y `produccion` (`npx aws-cdk@2 synth -q -c entorno=...`).
- **Navegador real (escritorio `1280×800` y móvil `390×844`):** `scripts/verify_browser.py` aprobado con **0 errores de consola**, **0 errores de página**, **0 errores de red** y **0 salidas externas fuera de `127.0.0.1`**.

### Capturas guardadas (rutas relativas, sin secretos)

- [docs/capturas/01_demo_resumen_escritorio.png](docs/capturas/01_demo_resumen_escritorio.png) — 3 regalos, reparto exacto y separación Saldo / Tarifa / Cargo CoDi.
- [docs/capturas/02_demo_esperando_codi.png](docs/capturas/02_demo_esperando_codi.png) — Estado tras recargar página conservando lote activo.
- [docs/capturas/03_demo_fallo_parcial_2_de_3.png](docs/capturas/03_demo_fallo_parcial_2_de_3.png) — Fallo controlado en tarjeta #2 (`2/3`).
- [docs/capturas/04_demo_emitido_e_idempotencia.png](docs/capturas/04_demo_emitido_e_idempotencia.png) — Recuperación `3/3` + prueba de webhook repetido (1 cobro, 3 tarjetas).
- [docs/capturas/05_demo_whatsapp_preview.png](docs/capturas/05_demo_whatsapp_preview.png) — Vista previa WhatsApp sin envío externo ni código en claro.
- [docs/capturas/06_demo_regalo_movil_revelado.png](docs/capturas/06_demo_regalo_movil_revelado.png) — Vista móvil del regalo con revelación explícita.
- [docs/capturas/07_demo_movil_responsive.png](docs/capturas/07_demo_movil_responsive.png) — Demo móvil `390×844` sin desbordamiento horizontal.
- [docs/capturas/08_regalo_movil_directo.png](docs/capturas/08_regalo_movil_directo.png) — Página del destinatario directa en móvil.

### Matriz de la rúbrica oficial del Hackatón México 2026

| Criterio (peso) | Evidencia actual en el repo | Qué falta para puntaje completo en vivo |
|---|---|---|
| **Uso de CoDi y API de pey (30%)** | `POST /codi/pn`, `GET /transaction/{id}` verificados contra `docs.pey.mx/openapi.json`, Standard Webhooks sobre bytes originales, idempotencia y pruebas ([pey.py](backend/src/tarjetitas/pey.py), [test_confiabilidad.py](backend/tests/test_confiabilidad.py)) | Ejecutar y grabar 1 push CoDi real en producción y su reacción automática |
| **Impacto y relevancia (25%)** | Historia clara de 30s (fidelización 3 clientes, $100 -> $33.34/$33.33/$33.33, tarifa transparente), hoja de medición ([docs/MEDICION_AHORRO.md](docs/MEDICION_AHORRO.md)) | Cronometrar tiempos reales manual vs. Tarjetitas en tienda autorizada |
| **Ejecución técnica (15%)** | Stack CDK (`simulacion`/`staging`/`produccion`), 4 Lambdas Python 3.12, HTTP API, DynamoDB con locks/topes atómicos, 73 pruebas, conector Monetta ([stack.py](backend/infra/stack.py)) | Comprobar `giftCardCreate` y despliegue productivo real en AWS |
| **Experiencia y diseño (15%)** | Demo interactiva `/demo` en 60s, pegado desde Sheets/Excel, recuperación `2/3 -> 3/3`, vista comercio ↔ móvil, `tema.css` y `textos.js` listos ([capturas](docs/capturas/01_demo_resumen_escritorio.png)) | Pulido visual final de Alexis y publicación de URL pública de `/demo` |
| **Originalidad (15%)** | Emisión de múltiples tarjetas nativas Shopify tras 1 autorización CoDi con recuperación demostrable y enlaces revocables enmascarados | Video < 3:00 abriendo directo con el flujo real ([docs/GUION_VIDEO.md](docs/GUION_VIDEO.md)) |

---

## 5. Qué funciona localmente vs. qué sigue sin verificar

| Componente | Estado |
|---|---|
| **Demo interactiva local (`/demo`)** | **Verificada localmente** (`http://127.0.0.1:8765/demo`, 73 pruebas + Playwright desktop/móvil). **Pendiente:** publicar URL pública accesible sin invitación para el jurado. |
| **Conector Monetta staging (`monetta-staging.myshopify.com`)** | **Preparado y ensayado offline** (`make monetta-plan` + `make monetta-test` 12/12). **Sin conexión real esta noche** (pendiente tu orden «conéctalo» mañana con acceso Shopify). |
| **Integración productiva (`monetta.mx` / AWS / pey real)** | **No verificada ni desplegada.** Pendiente: permiso escrito del dueño, prueba real de `giftCardCreate` en plan Basic, credenciales exclusivas de pey, despliegue `cdk deploy -c entorno=produccion`, 1 cobro CoDi real y video. |

---

## 6. Siguientes acciones humanas mínimas (en orden)

> **Primer bloqueo real externo:** habilitar tu acceso oficial a Shopify para conectar staging y obtener permiso escrito del dueño de Monetta (o tienda real autorizada) para confirmar `giftCardCreate` y canje real en checkout (recuerda que las tiendas de desarrollo de Shopify no admiten transacciones reales con tarjetas de regalo).

1. **Conectar Monetta staging (~10–15 min):** abre un agente aquí, habilita acceso a Shopify y dile **«conéctalo»** ([CONECTAR_MONETTA.md](CONECTAR_MONETTA.md)).
2. **Dirección visual en local (~20–30 min):** abre `http://127.0.0.1:8765/demo` y ajusta `tema.css` y `textos.js`.
3. **Permiso de tienda real y cuenta pey del proyecto (~15 min + espera):** envía el borrador por separado de [docs/MONETTA.md](docs/MONETTA.md) y confirma credenciales exclusivas de pey para Tarjetitas.
4. **Pre-vuelo `giftCardCreate` en tienda real (~10 min):** valida la mutación y desactiva la tarjeta de prueba inmediatamente (`giftCardDeactivate`).
5. **Despliegue productivo con topes + publicación de `/demo` (~30–45 min):** sigue [docs/DESPLIEGUE.md](docs/DESPLIEGUE.md).
6. **Piloto único, medición, video < 3:00 y limpieza a $0.00 (~60 min):** sigue [docs/CHECKLIST_DEMO.md](docs/CHECKLIST_DEMO.md), [docs/GUION_VIDEO.md](docs/GUION_VIDEO.md) y [docs/MEDICION_AHORRO.md](docs/MEDICION_AHORRO.md).
7. **Entrega en `pey.build` (~20 min):** rellena los marcadores `[pendiente]` en [docs/ENTREGA_PEY_BUILD.md](docs/ENTREGA_PEY_BUILD.md).
