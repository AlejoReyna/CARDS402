# Diseño de marca por tienda y por lote

Cada comercio puede hacer reconocibles sus regalos como propios sin tocar el
flujo financiero: el editor es solo presentación y el lote guarda una **copia
inmutable** del diseño al crearse. Cambiar la marca después nunca reescribe
lotes anteriores ni sus enlaces `/t/{token}`.

## Modelo de datos

- **Marca de la tienda** (`diseno` + `marca_version` en el ítem `TIENDA#`):
  nombre visible (separado del dominio canónico de Shopify), logo opcional,
  paleta de tres colores, tipografía, plantilla y fondo predeterminados.
  La **dedicatoria no se guarda aquí**: es exclusiva de cada lote.
- **Cabecera del panel** (Shopify embebido): **logo del comercio**, divisor y
  **CARDS402** (`TARJETITAS_TEXTOS.producto`). El acento (`--tt-brand`) sale de la
  paleta guardada (o borrador MCP). Sin título «Tarjetitas» ni subtítulo en cabecera.
- **Diseño de este lote** (borrador del panel): copia editable de la marca.
  «Usar en este lote» la fija para el próximo lote sin alterar la marca;
  «Descartar» vuelve a la marca guardada.
- **Snapshot del lote** (`diseno`, `diseno_version`, `marca_version_origen`,
  `dedicatoria` en el ítem `LOTE#`): se congela al confirmar la creación y es
  la única fuente para la página pública, WhatsApp y correo de ese lote.
- **Activos** (logo/fondo): ítems DynamoDB independientes
  `ACTIVO#{id}` con el binario (tope estricto **250 KiB**), tipo, tienda y
  versión. Nunca se incrustan en el lote (400 KiB por ítem) ni se duplican
  por destinatario; el lote solo guarda la referencia opaca `{activo_id}`.
  Se sirven en `GET /activos/{activo_id}` sin el token del regalo, con
  `Cache-Control: private, no-store` y `nosniff`.

Compatibilidad: tiendas/lotes antiguos con solo `nombre`/`color`/`logo_url`
siguen funcionando (`diseno_legacy`); el POST legado de marca se conserva.

## Seguridad e idempotencia (sin cambios a C1)

- La huella del diseño entra en el hash de la **cotización firmada** y en el
  hash de **intención/idempotencia**: cambiar el diseño tras revisar exige
  nueva revisión (sin generar otra solicitud de pago) y un reintento con la
  misma clave e intención recupera el mismo lote con su diseño original.
- Textos visibles validados por esquema (`tarjetitas/diseno.py`): sin HTML,
  CSS, `javascript:` ni URLs; listas cerradas de plantillas/tipografías;
  paleta `#RRGGBB` ×3; dedicatoria ≤ 90 caracteres.
- Contraste: la tinta (negro/blanco puros) se elige contra el color base,
  siempre ≥ 4.5:1, incluso con tres colores idénticos. Con foto de fondo el
  texto va sobre una capa protectora sólida del color base.
- El servidor valida cada activo (tamaño, firma PNG/JPEG/WebP y dimensiones
  ≤ 18 MP desde la cabecera) y rechaza SVG/HTML/ejecutables. Referencias a
  activos inexistentes o de otra tienda se degradan al nombre visible.

## Límites honestos de esta fase

1. **Sin Pillow en Lambda.** El bundle actual (`Code.from_asset`, Python 3.12
   ARM64) no incluye Pillow verificado y añadirlo exige layer/bundling aparte.
   Por eso la **normalización** (escalar a ≤1600 px y re-codificar sin
   metadatos) ocurre en el navegador con Canvas antes de subir, y el servidor
   valida sin decodificar píxeles. Una imagen con cabecera válida pero píxeles
   corruptos simplemente no se pinta: la tarjeta cae al nombre visible.
2. **Demo (`/demo`):** logo/fondo viven solo en `localStorage` acotado de ese
   navegador (clave por modo) y se limpian con «Reiniciar sesión». Un fondo
   local **no viaja a otro dispositivo**: la página `/demo/t/{token}` abierta
   en otro equipo mostrará la paleta/plantilla/dedicatoria del lote con el
   nombre visible en lugar del logo. Nunca se guarda base64 en el ítem de
   sesión de DynamoDB.
3. Las vistas previas del editor nunca solicitan ni contienen códigos: la
   móvil muestra `•••• EJEM` (en demo puede revelarse como `DEMO SIN VALOR`).
   La revelación real sigue siendo solo por POST explícito en el enlace
   individual válido; en `/demo` la página pública mantiene su aviso de
   simulación.
4. Esta fase es **software local**: no se conectó ninguna tienda ni se
   desplegó nada. La subida de activos en Shopify real está implementada y
   probada con moto, pero su verificación contra un proveedor real queda
   pendiente de un entorno autorizado.

## Experiencia

- Acceso «Diseñar tarjeta» con miniatura junto al lote, antes de revisar el
  pago; el botón de inicio rápido y el desglose saldo/tarifa/CoDi no cambian.
- Cuatro diseños (Órbita, Jardín, Fiesta, Sello) con miniaturas vivas, fondo
  propio con posición y modo limpio sin ornamentos; cinco paletas exactas
  editables por selector y hex; tipografías locales Elegante/Moderna/Editorial.
- «Extraer paleta del logo» ignora la transparencia, remueve el fondo neutro
  dominante cuando corresponde, deriva tonos en logos monocromos y sugiere
  base clara/oscura para el logo.
- Vistas Tarjeta/Móvil/Lote con selector de destinatario (importe y nombre
  exactos), un solo renderizador compartido y texto accesible para
  importe/moneda/saludo/controles en la página pública.

## Verificación reproducible

```bash
make test                                   # pytest + monetta offline + CDK synth
backend/.venv/bin/python -m pytest -q backend/tests/test_diseno_marca.py backend/tests/test_diseno_browser.py
backend/.venv/bin/python scripts/verify_marca_browser.py
TARJETITAS_CAPTURAS_DIR=docs/capturas-marca/verificacion-original backend/.venv/bin/python scripts/verify_browser.py
```

Las capturas nuevas viven en `docs/capturas-marca/` (dos marcas ficticias:
Café Nube sembrada y Panadería Sol editada); las previas de
`docs/capturas-redesign/` no se sobrescriben.
