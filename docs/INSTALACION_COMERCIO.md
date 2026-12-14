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

Pendientes antes de vender a terceros (fuera de tu organización):

1. **IP fija de salida.** Shopify exige una [lista de IPs permitidas](https://shopify.dev/docs/apps/build/dev-dashboard/ip-allowlist) para apps custom instaladas fuera de tu organización (apps creadas desde el 20 nov 2026; todas desde el 1 ene 2027). El stack actual no tiene VPC ni NAT con IP elástica.
2. **Una app custom por comercio**, con [distribución personalizada](https://shopify.dev/docs/apps/launch/distribution) (una tienda, o varias de una misma organización Plus). La elección no se puede cambiar.
3. Para escalar sin alta manual: [distribución pública](https://shopify.dev/docs/apps/launch/distribution) (App Store).

Ya implementado en el backend (alta asistida en DynamoDB):

- **Registro por comercio en DynamoDB (`COMERCIO#<tienda>`):** dominio canónico, `client_id`, `estado` (`activo`/`suspendido`), `operadores` aislados por tienda, `topes` (`tarjeta`, `lote`, `acumulado`), `cobro_habilitado` y `emision_habilitada`.
- **Interruptores globales siguen mandando:** un comercio solo cobra o emite si lo permiten el interruptor global (`OPERACION_REAL_HABILITADA`, `COBRO_REAL_HABILITADO`, `EMISION_REAL_HABILITADA`, `PILOTO_HABILITADO`, `APAGADO_EMERGENCIA=0`) **y** su propio registro (`estado=activo`, `cobro_habilitado`, `emision_habilitada`), y sus topes efectivos quedan acotados por los topes globales.
- **Compatibilidad sin migrar:** mientras un comercio no tenga registro `COMERCIO#` en DynamoDB (por ejemplo Monetta antes de migrarlo), el backend sigue respetando `TIENDAS_AUTORIZADAS` y `OPERADORES_AUTORIZADOS`.
- **MCP Diseñador multi-comercio:** valida cada tienda contra `COMERCIO#<tienda>` en DynamoDB (o `TIENDAS_AUTORIZADAS` si aún no se migra) sin fijarse únicamente a la primera tienda.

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

### 4. Dar de alta el comercio en DynamoDB (un comando, sin redesplegar)

Si el stack ya está desplegado en `produccion`, registra el comercio directamente en DynamoDB (un comercio nuevo arranca activo, con cobro y emisión apagados; repetir el alta no cambia su estado ni sus interruptores):

```bash
make comercio-alta \
  ENTORNO=produccion \
  TIENDA=tienda-nueva.myshopify.com \
  CLIENT_ID=<client_id> \
  NOMBRE="Tienda Nueva"
```

Equivalente directo con opciones de topes e interruptores:

```bash
backend/.venv/bin/python scripts/comercios.py alta \
  --entorno produccion \
  --tienda tienda-nueva.myshopify.com \
  --client-id <client_id> \
  --nombre "Tienda Nueva" \
  --tope-tarjeta 50000 \
  --tope-lote 100000 \
  --tope-acumulado 200000
```

- Este paso **no** toca `TIENDAS_AUTORIZADAS` ni `OPERADORES_AUTORIZADOS` y **no** bloquea comercios aún no migrados (como Monetta).
- Solo la primera vez en un entorno AWS nuevo, despliega el stack base con `make deploy-produccion-instalacion` (y genera antes `.tarjetitas-local/mcp-produccion-http-token` con permisos `0600`):

```bash
mkdir -p .tarjetitas-local && (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > .tarjetitas-local/mcp-produccion-http-token)
```

- No edites variables a mano en la consola de Lambda: el siguiente despliegue de CDK las pisa.

### 5. Instalar en la tienda

**A. Misma organización** (probado): Dev Dashboard → la app → **Instalaciones** → instalar en la tienda → **Instalar**. **No** elijas método de distribución. ([Documentación](https://shopify.dev/docs/apps/launch/distribution/select-distribution-method))

**B. Otra organización** (no probado): configura primero la lista de IPs (app → Configuración → **Lista de direcciones IP permitidas**), elige distribución personalizada con el dominio canónico, genera el enlace y envíalo al dueño de la tienda.

Instala y acepta permisos **el dueño o un administrador autorizado**.

### 6. Autorizar al operador (sin DevTools)

1. El operador abre la app en su admin de Shopify. El servidor valida el token firmado de Shopify, registra automáticamente la solicitud pendiente y muestra en pantalla un código corto (ej. `OP-4F9A2C`).
2. Consulta solicitudes pendientes (opcional):
   ```bash
   make comercio-solicitudes ENTORNO=produccion TIENDA=tienda-nueva.myshopify.com
   ```
3. Aprueba al operador sin redesplegar ni usar DevTools:
   ```bash
   # Pide a la persona el código de SU pantalla por un canal que la identifique (no lo tomes de la lista):
   make comercio-aprobar-operador ENTORNO=produccion TIENDA=tienda-nueva.myshopify.com CODIGO=OP-4F9A2C
   ```
4. El operador recarga la app en Shopify Admin. Su acceso queda aislado únicamente a esa tienda.
5. Para revocar un operador de esa tienda:
   ```bash
   backend/.venv/bin/python scripts/comercios.py revocar-operador \
     --entorno produccion --tienda tienda-nueva.myshopify.com --sub <sub_operador>
   ```

### Token del MCP Diseñador (opcional)

Si el comercio va a usar el MCP, entrégale **su** token, limitado a su tienda:

```bash
backend/.venv/bin/python scripts/comercios.py token-mcp --entorno produccion --tienda tienda-nueva.myshopify.com
```

Se muestra una sola vez; generar otro invalida el anterior y `--revocar` lo anula. **Nunca** entregues `MCP_HTTP_TOKEN`: es interno y ve todas las tiendas.

### Migrar un comercio que hoy usa variables (Monetta)

Al registrarlo, `TIENDAS_AUTORIZADAS` y `OPERADORES_AUTORIZADOS` dejan de contar para él. Incluye a sus operadores en el mismo comando o quedarán fuera. Requiere que este código ya esté desplegado.

```bash
make comercio-alta ENTORNO=produccion TIENDA=fakcei-n9.myshopify.com \
  CLIENT_ID=6122a03d94f0e81070617ac6e9f71f4b OPERADORES=<sub>
```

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

Solo con autorización escrita del comercio. Recuerda que **mandan los interruptores globales y los del comercio**: deben estar habilitados tanto en el entorno ([DESPLIEGUE.md](./DESPLIEGUE.md)) como en el registro de esa tienda (`--cobro 1 --emision 1` con `scripts/comercios.py configurar`). Ver también [MONETTA.md](./MONETTA.md).

---

## Problemas frecuentes

| Se ve | Causa | Solución |
|-------|-------|----------|
| «La tienda X no está autorizada en este entorno» | El dominio no es el canónico, el comercio está suspendido o falta su alta en DynamoDB | Usa exactamente `X` (`myshopify_domain`) en `make comercio-alta` (o `TIENDAS_AUTORIZADAS` si aún no se migra) |
| «La app (…) no está autorizada para el comercio X» | El `client_id` del registro no coincide con la app instalada | Verifica `client_id` en `scripts/comercios.py configurar` |
| «No hay operadores autorizados…» o «El operador autenticado no está autorizado…» | Falta aprobar la solicitud del operador para esa tienda | Paso 6 (`make comercio-aprobar-operador`) |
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
- [ ] Registro `COMERCIO#<tienda>` creado con `make comercio-alta` (o incluido en `TIENDAS_AUTORIZADAS` si no se migra)
- [ ] Instalación aceptada por el dueño o administrador
- [ ] Operador aprobado para esa tienda con `make comercio-aprobar-operador` (sin DevTools)
- [ ] Marca guardada
- [ ] Confirmar con el comercio: **cero cambios en catálogo**

---

## Referencias

- [DISENO_MARCA.md](./DISENO_MARCA.md)
- [MCP_DISENADOR.md](./MCP_DISENADOR.md)
- [RECOPILACION_MCP_DISENO_Y_CLIENTES.md](./RECOPILACION_MCP_DISENO_Y_CLIENTES.md)