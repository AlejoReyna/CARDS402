# Instalación de Tarjetitas en un comercio (Shopify)

Guía reutilizable para integrar el panel embebido en **cualquier tienda** sin modificar catálogo, productos, colecciones ni pedidos existentes. La app solo usa el alcance `write_gift_cards` y escribe en **DynamoDB + Secrets Manager** (instalación, marca, lotes, tarjetas).

**Monetta producción:** ver también [comercios/MONETTA_PRODUCCION.md](./comercios/MONETTA_PRODUCCION.md).

---

## Qué sí y qué no toca la integración

| Sí hace | No hace |
|---------|---------|
| Instalar app embebida en Admin | Crear, editar o borrar productos |
| Guardar marca (logo/colores/nombre visible) en backend | Cambiar temas, menús ni páginas de la tienda |
| Emitir **tarjetas de regalo nativas** tras cobro autorizado | `read_customers`, órdenes borrador masivas, inventario |
| Webhook `app/uninstalled` (limpia instalación en backend) | Acceso al catálogo vía API de productos |

---

## Alcance actual: qué se puede vender hoy

Cada comercio se da de alta **a mano**. No hay autoservicio.

| Caso | ¿Funciona hoy? |
|------|----------------|
| Tienda de **tu misma organización** de Shopify | Sí (probado en Monetta, 14 dic 2026) |
| Tienda de **otra organización** (un cliente tercero) | **No sin trabajo previo** (ver abajo). No se ha probado |
| Muchos comercios que se instalen solos | No. Requiere app pública revisada por Shopify |

Pendientes antes de vender a terceros:

1. **IP fija de salida.** Shopify exige una [lista de IPs permitidas](https://shopify.dev/docs/apps/build/dev-dashboard/ip-allowlist) para apps custom instaladas fuera de tu organización (apps creadas desde el 20 nov 2026; todas desde el 1 ene 2027). El stack actual no tiene VPC ni NAT con IP elástica.
2. **Una app custom por comercio**, con [distribución personalizada](https://shopify.dev/docs/apps/launch/distribution) (una tienda, o varias de una misma organización Plus). La elección no se puede cambiar.
3. **Operadores globales.** `OPERADORES_AUTORIZADOS` es una sola lista para todo el stack, no por tienda.
4. **MCP Diseñador:** con varias tiendas opera sobre la primera de `TIENDAS_AUTORIZADAS`.
5. Para escalar sin alta manual: [distribución pública](https://shopify.dev/docs/apps/launch/distribution) (App Store).

---

## Alta de un comercio, paso a paso

**Solo en un entorno nuevo:** haz primero el paso 4 (crea el secreto y entrega `ApiUrl`) y después los pasos 1 a 3.

### 0. Datos que hay que reunir

| Dato | Cómo obtenerlo | Error común |
|------|----------------|-------------|
| Dominio canónico `*.myshopify.com` | `https://<dominio-público>/meta.json` → `myshopify_domain` | Usar el identificador de la URL del admin. En Monetta el admin dice `monetta-2` y el canónico es `fakcei-n9.myshopify.com` |
| Organización de la tienda | ¿Es la misma que la de tu app? | Define el camino de instalación (paso 4) |
| Persona que operará el panel | Su usuario de Shopify | Sin su `sub`, el panel rechaza todo |

### 1. Crear la app en el Dev Dashboard

1. <https://dev.shopify.com/dashboard> → **Apps** → **Crear app**.
2. Alcance: solo `write_gift_cards`.
3. Copiar `client_id` y `client_secret`. El secreto **nunca** va al repositorio ni a un chat.

### 2. Registrar el secreto en AWS

En la consola de AWS → Secrets Manager → `tarjetitas/produccion/app`, **agregar** la entrada sin borrar las existentes ni `llave_codigos`:

```json
{ "apps": { "<client_id>": "<client_secret>" } }
```

`pey` se agrega solo al habilitar cobro real.

### 3. Publicar la configuración de la app

Copia `shopify-app/shopify.app.monetta.toml.template` a `shopify-app/shopify.app.<comercio>.toml`, cambia `name` y sustituye `{{CLIENT_ID}}` y `{{API_URL_PROD}}` (salida `ApiUrl`).

```bash
cd shopify-app && shopify app deploy --config <comercio> --allow-updates
```

### 4. Desplegar el backend con la tienda autorizada

```bash
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-produccion-http-token)" \
TIENDAS_AUTORIZADAS="tienda-uno.myshopify.com,tienda-nueva.myshopify.com" \
OPERADORES_AUTORIZADOS="<sub ya autorizados, o vacío si es el primero>" \
CDK_DEFAULT_REGION=us-east-2 AWS_DEFAULT_REGION=us-east-2 \
make deploy-produccion-instalacion
```

- Las listas **reemplazan** a las anteriores. Incluye siempre todos los comercios activos.
- El despliegue devuelve a `0` cualquier opción que no se pase (cobro, emisión, piloto). Si hay un piloto activo, usa el comando completo de [DESPLIEGUE.md](./DESPLIEGUE.md).
- No edites variables a mano en la consola de Lambda: el siguiente despliegue las pisa.
- El token MCP se guarda una vez en `.tarjetitas-local/` (permisos `0600`).

La primera vez en un entorno nuevo, genera antes ese token:

```bash
mkdir -p .tarjetitas-local && (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > .tarjetitas-local/mcp-produccion-http-token)
```

### 5. Instalar en la tienda

**A. Misma organización** (probado): Dev Dashboard → la app → **Instalaciones** → instalar en la tienda → **Instalar**. **No** elijas método de distribución. ([Documentación](https://shopify.dev/docs/apps/launch/distribution/select-distribution-method))

**B. Otra organización** (no probado): configura primero la lista de IPs (app → Configuración → **Lista de direcciones IP permitidas**), elige distribución personalizada con el dominio canónico, genera el enlace y envíalo al dueño de la tienda.

Instala y acepta permisos **el dueño o un administrador autorizado**.

### 6. Autorizar al operador

1. El operador abre la app en su admin. Es normal ver «No hay operadores autorizados».
2. DevTools → Console → cambiar el contexto de `top` a `app-iframe` (el de `execute-api…`).
3. Ejecutar y copiar **solo el número**:
   ```js
   JSON.parse(atob((await shopify.idToken()).split('.')[1].replace(/-/g,'+').replace(/_/g,'/'))).sub
   ```
4. Repetir el paso 4 con ese número en `OPERADORES_AUTORIZADOS`.
5. Recargar la app.

### 7. Marca

Desde el panel: **Diseñar tarjeta** → nombre visible, paleta, logo → **Guardar marca**.

O sembrada por ti:

```bash
backend/.venv/bin/python scripts/sembrar_marca_tienda.py \
  --tabla tarjetitas-produccion \
  --tienda SU-TIENDA.myshopify.com \
  --archivo config/comercios/su-comercio.marca.json \
  --region us-east-2
```

### 8. Verificar sin cobrar

1. El panel abre sin avisos rojos y la lista de lotes termina de cargar.
2. Pegar destinatarios ficticios → **Ver reparto y tarifa**.
3. Confirmar que cobro, emisión y operación real siguen en `0`.

### 9. Piloto con dinero real (posterior)

Solo con autorización escrita del comercio. Ver [DESPLIEGUE.md](./DESPLIEGUE.md) y [MONETTA.md](./MONETTA.md).

---

## Problemas frecuentes

| Se ve | Causa | Solución |
|-------|-------|----------|
| «La tienda X no está autorizada en este entorno» | El dominio autorizado no es el canónico | Usa exactamente `X` en `TIENDAS_AUTORIZADAS` y redespliega |
| «No hay operadores autorizados…» o «El operador autenticado no está autorizado…» | Falta el `sub` | Paso 6 |
| «This store will be right back» en el Dev Dashboard | La ruta no existe (404) | Entra desde <https://dev.shopify.com/dashboard> navegando por los menús |
| `invalid_link` con un enlace `install_custom_app` armado a mano | El enlace no lo generó Shopify | Paso 5 |
| Error del token de sesión tras agregar un secreto | La Lambda aún tiene el secreto anterior en memoria | Redespliega cambiando la configuración (paso 4) |

---

## Cabecera del panel (white-label)

A partir de la marca guardada (o borrador MCP pendiente):

- Título = **nombre visible** del comercio.
- Ícono = **logo** (`logo_url` o activo subido).
- Acento UI = **primer color** de la paleta.
- En **producción** no aparece el aviso «staging solo lectura».
- El subtítulo genérico pasa a: *«Tarjetas de regalo con un solo pago CoDi.»* (sin nombre del producto).

---

## Checklist por comercio

- [ ] Dominio canónico tomado de `meta.json`
- [ ] `apps.{client_id}` en Secrets Manager
- [ ] `shopify app deploy` con `application_url` = `{ApiUrl}/app/{client_id}`
- [ ] `TIENDAS_AUTORIZADAS` incluye este y todos los comercios activos
- [ ] Instalación aceptada por el dueño o administrador
- [ ] `sub` del operador autorizado
- [ ] Marca guardada
- [ ] Confirmar con el comercio: **cero cambios en catálogo**

---

## Referencias

- [DISENO_MARCA.md](./DISENO_MARCA.md)
- [MCP_DISENADOR.md](./MCP_DISENADOR.md)
- [RECOPILACION_MCP_DISENO_Y_CLIENTES.md](./RECOPILACION_MCP_DISENO_Y_CLIENTES.md)