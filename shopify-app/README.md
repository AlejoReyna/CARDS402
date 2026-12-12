# Apps de Shopify de Tarjetitas

Son dos apps custom con el mismo código: `shopify.app.monetta.toml` y `shopify.app.segunda.toml`.
El panel no se compila: lo sirve la Lambda `app` en `/app/<client_id>`, con App Bridge y Polaris
desde el CDN de Shopify. Por eso aquí solo vive la configuración.

1. En el Dev Dashboard crea una app por tienda y elige distribución custom con esa tienda.
2. Copia el `client_id` y el secreto de cada una al secreto `tarjetitas/app` (ver el README principal).
3. Cambia `CLIENT_ID_...` y `API_URL` en su archivo `.toml`.
4. Sube la configuración: `shopify app deploy --config monetta` (y `--config segunda`).
5. Instala desde la liga de instalación del Dev Dashboard. Al abrir la app, el backend hace token
   exchange y guarda el token offline de la tienda; no hay pantalla de OAuth propia.
