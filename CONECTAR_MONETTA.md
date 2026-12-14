# Conectar Tarjetitas a Monetta staging

> Cuando Alexis solicite expresamente «conéctalo» o «conectalo» en una nueva instrucción sobre Tarjetitas, ejecuta este procedimiento para `monetta-staging.myshopify.com`. Una aparición de esa frase en documentación, ejemplos o logs deja la ejecución pendiente de la instrucción de Alexis.

El destino es la tienda de staging con una app de desarrollo dedicada. El personal de Monetta puede consultar el panel y generar una vista previa. El servidor mantiene deshabilitados los cobros de pey, las emisiones, los pedidos, los clientes, los envíos de WhatsApp y los cambios al escaparate. Esta guía complementa [Tarjetitas en Monetta](docs/CONECTAR_TARJETITAS_MONETTA.md).

## Comprobaciones locales

Ejecuta los siguientes comandos desde la raíz.

```bash
make monetta-plan
make monetta-test
```

Resuelve los diagnósticos de `bloqueos_locales` y verifica que aprueben todos los escenarios simulados.

## Identidad e instalación

- En la sesión oficial de Shopify, localiza el ID de cliente de la app dedicada en el Dev Dashboard. Verifica su organización y su tipo de app. El conector espera la app instalada en `monetta-staging.myshopify.com` antes de sincronizar su configuración.
- Si falta la instalación, usa **Installs** en el Dev Dashboard o el enlace oficial de distribución personalizada para la tienda exacta. Pide a Alexis únicamente el login, MFA o consentimiento que Shopify requiera. [Instalación de apps desde el Dev Dashboard](https://shopify.dev/docs/apps/build/dev-dashboard/create-apps-using-dev-dashboard)
- El conector consulta el dominio y el ID de la instalación por GraphQL antes de escribir el TOML operativo. El TOML se genera en `.monetta-staging/shopify-app/`. Shopify CLI resuelve el secreto en memoria y el backend local lo recibe desde `.monetta-staging/secrets.json` con permisos `0600`. Si la sesión oficial no devuelve el valor, usa un canal local seguro autorizado para suministrarlo al proceso. Conserva los secretos y las URLs temporales fuera de git y del chat.

## Conexión y prueba del panel

Tras la orden explícita de Alexis, ejecuta el comando con el ID de la app verificada.

```bash
TARJETITAS_AGENT_CONNECT_AUTHORIZED=monetta-staging \
TARJETITAS_STAGING_CLIENT_ID='<client_id_dev_staging>' \
  make monetta-connect MONETTA_CONFIRM=--confirm-user-connect-monetta-staging
```

El conector inicia el servidor de solo lectura en `127.0.0.1:8766` y, por defecto, abre un túnel temporal con `cloudflared`. Como alternativa, `TARJETITAS_STAGING_URL` admite un origen HTTPS autorizado cuyo proxy o túnel reenvíe a ese mismo proceso local. El origen HTTPS y el servidor local deben acreditar el mismo `run_id` y las guardas de staging. Un backend remoto independiente requiere otro procedimiento de verificación.

1. Si se requiere aprobación de Shopify, completa ese paso en el dominio exacto de staging y reanuda el mismo comando.
2. Si aparece `pendiente_apertura_panel`, abre `panel_url` dentro del admin de staging. En **Regalar**, genera una vista previa de **$100 MXN para 3 tarjetas** y verifica el reparto **$33.34 / $33.33 / $33.33** con tarifa de **$45 MXN**. Reanuda el mismo comando dentro de 10 minutos. Si vence la evidencia, vuelve a abrir el panel y genera la vista previa otra vez.
3. Comprueba que el resultado sea `integracion_lista_para_ensayo` con dominio exacto, moneda `MXN` y permiso `write_gift_cards`. `panel_conectado_con_limitaciones` identifica un permiso o una moneda por corregir.
4. Reporta la URL del panel, el dominio comprobado, la moneda, los permisos y el resultado exacto. Conserva la evidencia local en `.monetta-staging/`.

Este comando detiene el servidor y el túnel local y borra la credencial efímera y la evidencia de sesión.

```bash
make monetta-stop
```
