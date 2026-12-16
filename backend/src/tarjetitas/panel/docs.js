/* ==========================================================================
   CARDS402 · Documentación (/docs) · 12 secciones + Inspector 15 nodos
   ========================================================================== */
(() => {
  const ui = window.CARDS402_UI || {
    showToast: () => {},
    bindRipples: () => {},
    updateReadingProgress: () => {},
  };

  function esc(txt) {
    return String(txt)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function codeBlock(label, code) {
    return `
      <div class="docs-code-box">
        <div class="docs-code-head">
          <span>${esc(label)}</span>
          <button type="button" class="docs-copy-btn" data-copy="${esc(code)}">Copiar</button>
        </div>
        <pre><code>${esc(code)}</code></pre>
      </div>
    `;
  }

  // ==================== 15 NODOS OFICIALES DE ARQUITECTURA AWS ====================
  const ARCH_NODES = [
    {
      id: 'n1', num: '01', group: 'Externo · Shopify', color: '#008060',
      name: 'Shopify Admin (App Bridge)',
      sub: 'Panel embebido · JWT sesión',
      source: 'backend/src/tarjetitas/panel/index.html + panel.js',
      desc: 'Interfaz embebida dentro de admin.shopify.com mediante App Bridge. Autentica cada llamada con JWT firmado por Shopify y solicita el intercambio OAuth offline al instalarse.',
      inOut: 'Entrada: operador Shopify → Salida: GET /app/{client_id} y /api/* hacia API Gateway.',
      guard: 'Sin acceso al catálogo de productos, temas, menús ni clientes. Sólo scope write_gift_cards.',
      neighbors: ['n6', 'n9'],
    },
    {
      id: 'n2', num: '02', group: 'Externo · Shopify', color: '#008060',
      name: 'Shopify Admin API (GraphQL 2026-10)',
      sub: 'giftCardCreate · MXN',
      source: 'backend/src/tarjetitas/shopify.py + emisores.py',
      desc: 'Ejecuta la mutación nativa giftCardCreate usando el token offline de la tienda y valida moneda MXN y permisos antes de cobrar.',
      inOut: 'Entrada: Lambda Emisor / Lambda App → Salida: tarjeta nativa con GID, últimos 4 dígitos y estado.',
      guard: 'Nunca crea órdenes borrador falsas ni marca pedidos pagados a mano. Concilia por nota, últimos 4 y monto.',
      neighbors: ['n11', 'n9'],
    },
    {
      id: 'n3', num: '03', group: 'Externo · Banco CoDi', color: '#157A42',
      name: 'pey API (CoDi)',
      sub: 'POST /codi/pn · Standard Webhooks',
      source: 'backend/src/tarjetitas/pey.py + webhooks.py',
      desc: 'Procesa el único push CoDi en MXN vía pey (POST /codi/pn) con 0% de comisión (tarifa_centavos = 0; cobro == saldo total del lote), permite conciliación explícita (GET /transaction/{id}) ante cobro_incierto y envía codi.pn.payment_received.',
      inOut: 'Entrada: Lambda App → Salida: webhook firmado hacia API Gateway → Lambda PeyWebhook.',
      guard: 'Fondeo directo 1:1 en MXN con 0% comisión en piloto real (tarifa_centavos = 0). Webhook verificado por firma HMAC Standard Webhooks y monto exacto.',
      neighbors: ['n9', 'n6', 'n10'],
    },
    {
      id: 'n4', num: '04', group: 'Externo · Móvil', color: '#09090b',
      name: 'Destinatario móvil (/t/{token})',
      sub: 'WhatsApp asistido · Sin código en URL',
      source: 'backend/src/tarjetitas/entrega.py',
      desc: 'El cliente abre el enlace individual enviado manualmente por WhatsApp desde el panel del comercio y pulsa «Revelar código» en su navegador móvil.',
      inOut: 'Entrada: GET /t/{token} y POST /t/{token}/revelar → API Gateway → Lambda Tarjeta.',
      guard: 'WhatsApp es entrega asistida (no afirma envío ni lectura automática). El código completo nunca va en la URL.',
      neighbors: ['n6', 'n12'],
    },
    {
      id: 'n5', num: '05', group: 'Externo · Asistentes IA', color: '#8C4FFF',
      name: 'Clientes MCP (Gemini · ChatGPT · Grok)',
      sub: 'Streamable HTTP · OAuth 2.1 + PKCE · ?token=',
      source: 'docs/MCP_DISENADOR.md',
      desc: 'Asistentes externos (Google Gemini web y móvil con @CARDS402, ChatGPT / Codex, Grok Bot, Antigravity, Claude, Cursor y OpenCode) que cotizan, diseñan y proponen borradores usando las herramientas MCP.',
      inOut: 'Entrada: prompt del comercio → Salida: OAuth 2.1 + PKCE (/oauth/*) y POST /mcp (Bearer o ?token= de tienda; GET /mcp -> 405) → API Gateway.',
      guard: 'Aislados por tienda (mcp_token_hash SHA-256). Nunca pueden crear lotes, cobrar CoDi ni emitir tarjetas.',
      neighbors: ['n6', 'n13'],
    },
    {
      id: 'n6', num: '06', group: 'AWS · Edge HTTP', color: '#E7157B',
      name: 'Amazon API Gateway (HTTP API)',
      sub: 'tarjetitas-{entorno} · TLS 1.3',
      source: 'backend/infra/stack.py (apigw.HttpApi)',
      desc: 'Punto de entrada único en us-east-2 con rutas aisladas por entorno (simulacion, staging, produccion). Las rutas públicas /, /docs y /demo solo existen cuando entorno=simulacion.',
      inOut: 'Entrada: Shopify, pey, móvil y MCP → Salida: enruta a las 5 funciones AWS Lambda.',
      guard: 'En staging y produccion las rutas /demo no se registran en API Gateway (bloqueo en infraestructura).',
      neighbors: ['n1', 'n3', 'n4', 'n5', 'n9', 'n10', 'n12', 'n13'],
    },
    {
      id: 'n7', num: '07', group: 'AWS · Secretos App', color: '#C71F37',
      name: 'Secrets Manager (tarjetitas/{entorno}/app)',
      sub: 'apps · pey · llave_codigos',
      source: 'backend/src/tarjetitas/secretos.py',
      desc: 'Almacena el mapa JSON de client_secret por client_id de Shopify, las credenciales de pey (api_key, webhook_secret whsec_, bank_account_id) y la llave_codigos HMAC.',
      inOut: 'Leído por Lambdas App, PeyWebhook, Emisor y McpDisenador (con caché invalidable).',
      guard: 'Cero secretos versionados en git ni guardados en DynamoDB.',
      neighbors: ['n9', 'n10', 'n11', 'n13'],
    },
    {
      id: 'n8', num: '08', group: 'AWS · Secretos Tienda', color: '#E5485B',
      name: 'Secrets Manager (tarjetitas/{entorno}/tienda/*)',
      sub: 'Token OAuth offline por tienda',
      source: 'backend/src/tarjetitas/secretos.py + handlers/app.py',
      desc: 'Guarda el access_token y refresh_token offline de cada tienda Shopify en un secreto separado por dominio canónico, con versión AWSPREVIOUS y lock distribuido en rotación.',
      inOut: 'Escrito por App y Emisor; leído por App y Emisor.',
      guard: 'Al recibir app/uninstalled vía HMAC, el token offline se invalida de inmediato.',
      neighbors: ['n9', 'n11'],
    },
    {
      id: 'n9', num: '09', group: 'AWS · Lambda (20s)', color: '#D86613',
      name: 'Lambda App (handlers/app.py)',
      sub: 'Panel, API, CSP, alta y demo',
      source: 'backend/src/tarjetitas/handlers/app.py',
      desc: 'Sirve /app/{client_id} con CSP frame-ancestors dinámico, autentica JWT App Bridge, valida COMERCIO#<tienda>, calcula reparto exacto en centavos, dispara POST /codi/pn e invoca a Emisor en reintentos.',
      inOut: 'Conecta API Gateway ↔ DynamoDB ↔ Secrets Manager ↔ pey /codi/pn ↔ Lambda Emisor.',
      guard: 'Respeta doble candado (entorno + COMERCIO#) y genera código corto OP-XXXXXX (TTL 7 días) para operadores pendientes.',
      neighbors: ['n6', 'n14', 'n7', 'n8', 'n3', 'n11', 'n2'],
    },
    {
      id: 'n10', num: '10', group: 'AWS · Lambda (15s)', color: '#D86613',
      name: 'Lambda PeyWebhook (handlers/pey_webhook.py)',
      sub: 'Standard Webhooks · Bytes originales',
      source: 'backend/src/tarjetitas/handlers/pey_webhook.py',
      desc: 'Valida firma Standard Webhooks sobre los bytes originales del cuerpo HTTP, coteja cuenta, referencia, transacción y monto exacto en centavos, y ejecuta TransactWrite atómico antes de invocar a Emisor.',
      inOut: 'Entrada: API Gateway POST /webhooks/pey/{cuenta} → Salida: DynamoDB + Lambda Emisor.',
      guard: 'Ante fallos transitorios de DynamoDB devuelve HTTP 500 para reintento seguro; conserva webhooks tempranos como pendiente_cotejo.',
      neighbors: ['n6', 'n7', 'n14', 'n11', 'n3'],
    },
    {
      id: 'n11', num: '11', group: 'AWS · Lambda (300s)', color: '#F58536',
      name: 'Lambda Emisor (handlers/emisor.py)',
      sub: 'Lease 360s · Fencing · giftCardCreate',
      source: 'backend/src/tarjetitas/handlers/emisor.py + emisores.py',
      desc: 'Emite las tarjetas nativas en Shopify una por una con reclamo atómico, lease de 360 s (> timeout de 300 s) y fencing worker_id. Recupera fallo_parcial sin regenerar códigos ni volver a cobrar.',
      inOut: 'Invocada por PeyWebhook o App (/reintentar) → lee Secrets tienda → llama Shopify giftCardCreate → actualiza DynamoDB.',
      guard: 'Ante error incierto de red concilia en Shopify por nota, últimos 4 dígitos, monto y moneda MXN antes de reintentar.',
      neighbors: ['n10', 'n9', 'n8', 'n7', 'n2', 'n14'],
    },
    {
      id: 'n12', num: '12', group: 'AWS · Lambda (5s)', color: '#F58536',
      name: 'Lambda Tarjeta (handlers/tarjeta.py)',
      sub: '/t/{token} · /revelar · /activos/{id}',
      source: 'backend/src/tarjetitas/handlers/tarjeta.py',
      desc: 'Sirve la vista pública móvil usando el snapshot inmutable del lote en DynamoDB, revela el código completo solo bajo POST explícito y entrega imágenes ACTIVO#{id} (≤ 250 KiB) con nosniff.',
      inOut: 'Entrada: API Gateway (/t/{token}, /activos/{id}) → lee DynamoDB → responde HTML/JSON.',
      guard: 'Cabeceras obligatorias Cache-Control: no-store, Referrer-Policy: no-referrer y X-Robots-Tag: noindex, nofollow.',
      neighbors: ['n6', 'n14', 'n4'],
    },
    {
      id: 'n13', num: '13', group: 'AWS · Lambda (60s)', color: '#8C4FFF',
      name: 'Lambda McpDisenador (handlers/mcp_disenador.py)',
      sub: '7 herramientas · Solo MCP_BORRADOR',
      source: 'backend/src/tarjetitas/handlers/mcp_disenador.py',
      desc: 'Expone el servidor Streamable HTTP MCP (GET|POST|DELETE /mcp y GET /health/mcp). Valida Bearer interno o token por tienda y guarda únicamente borradores visuales en DynamoDB.',
      inOut: 'Entrada: API Gateway /mcp → valida secreto/hash → lee TIENDA#/ACTIVO# y escribe MCP_BORRADOR en DynamoDB.',
      guard: 'Sin permisos IAM ni código para invocar Emisor, leer secretos de tienda ni llamar a pey o Shopify.',
      neighbors: ['n6', 'n7', 'n14', 'n5'],
    },
    {
      id: 'n14', num: '14', group: 'AWS · Persistencia', color: '#2E27AD',
      name: 'Amazon DynamoDB (tarjetitas-{entorno})',
      sub: 'Tabla única PK/SK + GSI1 + TTL + PITR',
      source: 'backend/src/tarjetitas/repo.py',
      desc: 'Almacena LOTE#, TARJETA#, COBRO#, TOPE#, COMERCIO#, SOLICITUD_OP#, TIENDA#, MCP_BORRADOR, ACTIVO# y DEMO_SESION# (con TTL 24h y versión optimista).',
      inOut: 'Transacciones atómicas (TransactWriteItems) compartidas por las 5 Lambdas.',
      guard: 'Idempotency-Key por tienda e intención; tope acumulado atómico y Point-in-Time Recovery habilitado.',
      neighbors: ['n9', 'n10', 'n11', 'n12', 'n13', 'n15'],
    },
    {
      id: 'n15', num: '15', group: 'AWS · Observabilidad & Red', color: '#00A4A6',
      name: 'CloudWatch Logs + VPC / NAT IP fija',
      sub: 'Retención 14 días · IP elástica opcional',
      source: 'backend/infra/stack.py + docs/INSTALACION_COMERCIO.md',
      desc: 'Cada Lambda escribe logs estructurados en CloudWatch (sin códigos completos ni secretos). Para tiendas de otra organización Shopify se añade VPC + NAT Gateway con IP elástica fija.',
      inOut: 'Recibe trazas sanitizadas de las 5 Lambdas y da IP de salida declarable en Shopify IP allowlist.',
      guard: 'Los códigos completos de gift cards y tokens offline jamás aparecen en logs.',
      neighbors: ['n9', 'n10', 'n11', 'n12', 'n13', 'n14'],
    },
  ];

  // ==================== 12 SECCIONES DE DOCUMENTACIÓN ====================
  const DOC_SECTIONS = [
    {
      id: 'introduccion',
      path: '/docs/introduccion',
      group: 'Plataforma',
      title: '01 · Introducción a CARDS402',
      shortTitle: '01 · Introducción',
      keywords: 'introduccion cards402 codi pey giftCardCreate write_gift_cards saldo tarifa demo',
      lead: 'Emite tarjetas de regalo nativas de Shopify en lote con 0% de comisión y fondeo directo en MXN mediante un solo push o QR CoDi vía pey, desde Shopify Admin o desde Gemini, ChatGPT y Grok vía MCP.',
      render: () => `
        <div class="docs-callout ok">
          <strong>Modelo económico en producción (0% comisión · MXN directo)</strong>
          En el piloto real activo con <strong>Monetta</strong> (<code>monetta.mx</code>, dueño Miguel Fuentes), <code>tarifa_centavos = 0</code>: si emites 1 tarjeta de <code>$10.00 MXN</code> o 3 tarjetas de <code>$100.00 MXN</code> (<code>$33.34 + $33.33 + $33.33</code>), el cobro CoDi equivale exactamente al saldo del lote (<code>cobro == total_centavos</code>), con <strong>$0.00 de comisión</strong>.
        </div>

        <h2 class="docs-h2">Qué resuelve en menos de 60 segundos</h2>
        <p class="docs-p">En el administrador estándar de Shopify, las tarjetas de regalo se crean una por una. Si un comercio quiere reconocer a tres o diez clientes frecuentes, termina calculando montos a mano y redactando mensajes individuales con riesgo de cruzar destinatarios o códigos.</p>
        <ol class="docs-list">
          <li><strong>Pegar desde Sheets o Excel:</strong> dentro de Shopify App Bridge se pegan filas <code>Nombre, WhatsApp, Correo [, Importe]</code>.</li>
          <li><strong>Reparto exacto en centavos:</strong> el servidor opera siempre en centavos enteros de MXN con <code>tarifa_centavos = 0</code> (0% comisión).</li>
          <li><strong>Un solo push o QR CoDi vía pey:</strong> el cliente o comercio autoriza una única solicitud <code>POST /codi/pn</code> en MXN sin comisiones bancarias.</li>
          <li><strong>Emisión nativa con <code>giftCardCreate</code>:</strong> al verificar el webhook firmado de pey, CARDS402 emite tarjetas nativas reales (solo scope <code>write_gift_cards</code>).</li>
          <li><strong>Entrega asistida por WhatsApp y enlace <code>/t/{token}</code>:</strong> el comercio copia o abre mensajes personales; el destinatario revela el código bajo demanda con <code>no-store</code> y <code>noindex</code>.</li>
        </ol>

        <h2 class="docs-h2">Qué hace el MCP Diseñador (sin permisos financieros)</h2>
        <p class="docs-p">El servidor <strong>MCP Diseñador</strong> expone 7 herramientas exclusivas de presentación visual (paleta, tipografía, plantilla, dedicatoria y fondos seguros). Solo escribe borradores en <code>MCP_BORRADOR</code>: <strong>no</strong> crea lotes, <strong>no</strong> cobra CoDi, <strong>no</strong> emite tarjetas y <strong>no</strong> modifica Shopify.</p>

        <div class="docs-callout warn">
          <strong>Nota honesta sobre la demo pública</strong>
          La demo en <a href="/demo" target="_blank" rel="noopener noreferrer" style="text-decoration:underline;font-weight:700;">/demo</a> (producción simulada en <a href="https://cards402.xyz/demo" rel="noopener noreferrer">cards402.xyz</a>; en local con <code>make demo</code> → <code>http://127.0.0.1:8765/demo</code>) ejecuta la lógica real de reparto, firmas Standard Webhooks y recuperación parcial usando adaptadores simulados de banco y Shopify, sin cobros ni saldo real.
        </div>
      `,
    },
    {
      id: 'arquitectura',
      path: '/docs/arquitectura',
      group: 'Plataforma',
      title: '02 · Arquitectura AWS e Inspector de 15 Nodos',
      shortTitle: '02 · Arquitectura AWS (15 nodos)',
      keywords: 'arquitectura aws cdk api gateway lambda dynamodb secrets manager vpc nat 15 nodos',
      lead: 'Stack serverless en AWS CDK (us-east-2, Python 3.12 ARM64) con 5 Lambdas desacopladas, tabla única DynamoDB con transacciones atómicas y separación total entre simulacion, staging y produccion.',
      render: () => renderArquitecturaSection(),
      afterMount: mountArquitecturaInspector,
    },
    {
      id: 'instalacion-comercio',
      path: '/docs/instalacion-comercio',
      group: 'Plataforma',
      title: '03 · Instalación en un comercio y Alta asistida',
      shortTitle: '03 · Instalación en comercio',
      keywords: 'instalacion comercio alta asistida op-xxxxxx doble candado nat ip fija dynamodb',
      lead: 'Un solo backend multi-tienda donde cada comercio se valida por su dominio canónico *.myshopify.com, con permiso único write_gift_cards, aprobación sin DevTools y doble candado para dinero real.',
      render: () => `
        <h2 class="docs-h2">Qué sí y qué no toca la integración</h2>
        <div class="docs-table-wrap">
          <table class="docs-table">
            <thead><tr><th>Sí hace</th><th>No hace</th></tr></thead>
            <tbody>
              <tr><td>Embebida en Shopify Admin vía App Bridge</td><td>Crear, editar o borrar productos o colecciones</td></tr>
              <tr><td>Guardar marca, lotes y activos en DynamoDB + Secrets Manager</td><td>Modificar temas, menús, scripts o páginas de la tienda</td></tr>
              <tr><td>Emitir tarjetas nativas vía <code>giftCardCreate</code> tras cobro CoDi</td><td><code>read_customers</code> ni órdenes borrador masivas</td></tr>
              <tr><td>Webhook <code>app/uninstalled</code> vía HMAC para revocar tokens</td><td>Acceso al catálogo vía API de productos</td></tr>
            </tbody>
          </table>
        </div>

        <h2 class="docs-h2">Alta asistida y aprobación OP-XXXXXX (sin redesplegar AWS)</h2>
        <p class="docs-p">Cada tienda se registra en DynamoDB bajo la clave <code>COMERCIO#&lt;tienda&gt;</code> arrancando con <code>cobro_habilitado=false</code> y <code>emision_habilitada=false</code>:</p>
        ${codeBlock('CLI · Alta y aprobación de operador', `make comercio-alta \\
  ENTORNO=produccion \\
  TIENDA=tienda-nueva.myshopify.com \\
  CLIENT_ID=<client_id> \\
  NOMBRE="Tienda Nueva"

# El operador abre la app y recibe en pantalla un código corto (TTL 7 días), ej. OP-4F9A2C:
make comercio-aprobar-operador ENTORNO=produccion TIENDA=tienda-nueva.myshopify.com CODIGO=OP-4F9A2C

# Token MCP exclusivo y aislado para esa tienda (se muestra una sola vez):
backend/.venv/bin/python scripts/comercios.py token-mcp --entorno produccion --tienda tienda-nueva.myshopify.com`)}

        <h2 class="docs-h2">Doble candado y topes por defecto</h2>
        <p class="docs-p">Un comercio solo puede cobrar CoDi y emitir tarjetas si <strong>ambos</strong> candados están activos: los interruptores globales del entorno (<code>OPERACION_REAL_HABILITADA=1</code>, <code>COBRO_REAL_HABILITADO=1</code>, <code>EMISION_REAL_HABILITADA=1</code>, <code>APAGADO_EMERGENCIA=0</code>) y su propio registro <code>COMERCIO#&lt;tienda&gt;</code> (<code>estado="activo"</code>, <code>cobro_habilitado=true</code>, <code>emision_habilitada=true</code>). Sus topes efectivos quedan acotados por el entorno (<code>50000¢</code> tarjeta / <code>100000¢</code> lote / <code>200000¢</code> acumulado).</p>

        <div class="docs-callout warn">
          <strong>Tiendas de otra organización (NAT Elastic IP)</strong>
          Para apps custom instaladas en tiendas fuera de tu organización de Shopify, Shopify exige una lista de IPs permitidas de salida. Antes de atender clientes externos, las Lambdas deben salir detrás de VPC + NAT Gateway con IP elástica fija y enlace de distribución personalizada.
        </div>
      `,
    },
    {
      id: 'diseno-marca',
      path: '/docs/diseno-marca',
      group: 'Plataforma',
      title: '04 · Diseño de marca, lotes y activos',
      shortTitle: '04 · Diseño de marca y activos',
      keywords: 'diseno marca activos 250 kib wcag contraste snapshot inmutable dedicatoria plantillas paletas',
      lead: 'El editor visual es exclusivamente de presentación: cada lote congela una copia inmutable del diseño al crearse, de modo que cambiar la marca nunca altera tarjetas ni enlaces anteriores.',
      render: () => `
        <h2 class="docs-h2">Cuatro estados de diseño bien separados</h2>
        <div class="docs-table-wrap">
          <table class="docs-table">
            <thead><tr><th>Concepto</th><th>Clave DynamoDB</th><th>Comportamiento</th></tr></thead>
            <tbody>
              <tr><td><strong>Marca guardada</strong></td><td><code>TIENDA#{dom} / META</code></td><td>Incluye <code>diseno</code> v1 y <code>marca_version</code>. No almacena dedicatoria.</td></tr>
              <tr><td><strong>Borrador MCP</strong></td><td><code>TIENDA#{dom} / MCP_BORRADOR</code></td><td>Propuesta temporal creada por asistentes IA; no altera marca ni lotes.</td></tr>
              <tr><td><strong>Borrador del panel</strong></td><td>Estado UI del comercio</td><td>Permite ajustar «Usar en este lote» o «Descartar» sin tocar la marca.</td></tr>
              <tr><td><strong>Snapshot del lote</strong></td><td><code>LOTE#{id}</code></td><td>Copia inmutable (<code>diseno</code> + <code>dedicatoria</code> ≤ 90 chars). Única fuente para <code>/t/{token}</code>.</td></tr>
            </tbody>
          </table>
        </div>

        <h2 class="docs-h2">Catálogo cerrado, contraste WCAG y activos ≤ 250 KiB</h2>
        <ul class="docs-list">
          <li><strong>Plantillas cerradas:</strong> <code>orbita</code>, <code>jardin</code>, <code>fiesta</code>, <code>sello</code>.</li>
          <li><strong>Tipografías locales:</strong> <code>elegante</code>, <code>moderna</code>, <code>editorial</code>.</li>
          <li><strong>5 paletas base:</strong> <code>ciruela</code>, <code>bosque</code>, <code>petalo</code>, <code>noche</code>, <code>arena</code> (editables en formato <code>#RRGGBB × 3</code>).</li>
          <li><strong>Contraste automático:</strong> la tinta (#000000 o #FFFFFF) se calcula por luminancia relativa contra el color base garantizando ratio WCAG AA ≥ 4.5:1.</li>
          <li><strong>Activos (<code>ACTIVO#{id}</code>):</strong> el navegador normaliza con Canvas sin metadatos (sin Pillow en Lambda); el servidor valida firma mágica PNG/JPEG/WebP, ≤ 18 MP y ≤ 250 KiB. Rechaza SVG, HTML y ejecutables.</li>
        </ul>
      `,
    },
    {
      id: 'mcp-herramientas',
      path: '/docs/mcp/herramientas',
      group: 'MCP Diseñador (7 guías)',
      title: '05 · Las 7 herramientas MCP y esquema JSON',
      shortTitle: '05 · 7 Herramientas y esquema',
      keywords: 'mcp herramientas opciones_diseno validar_diseno proponer_diseno paleta_desde_imagen vista_previa generar_fondo guardar_borrador',
      lead: 'El asistente arma el JSON de diseño y el servidor MCP valida, normaliza y verifica contraste. Ninguna herramienta tiene acceso a dinero, clientes ni Shopify Admin API.',
      render: () => `
        <h2 class="docs-h2">Inventario de las 7 herramientas</h2>
        <div class="docs-table-wrap">
          <table class="docs-table">
            <thead><tr><th>Herramienta</th><th>Propósito</th><th>Disponibilidad AWS Lambda</th></tr></thead>
            <tbody>
              <tr><td><code>opciones_diseno</code></td><td>Primera lectura: plantillas, tipografías, paletas preset y límites.</td><td>Activa</td></tr>
              <tr><td><code>validar_diseno</code></td><td>Normaliza un JSON <code>diseno</code> y calcula reporte WCAG AA.</td><td>Activa</td></tr>
              <tr><td><code>proponer_diseno</code></td><td>Valida 1–3 variantes generadas por el cliente o deterministas por brief.</td><td>Activa</td></tr>
              <tr><td><code>paleta_desde_imagen</code></td><td>Extrae 3 hex y sugiere base clara/oscura desde <code>activo_id</code> o base64.</td><td>Activa</td></tr>
              <tr><td><code>vista_previa</code></td><td>Renderiza PNG 1200×750 con marca <code>VISTA PREVIA</code> y <code>•••• EJEM</code>.</td><td>Solo local (<code>TARJETITAS_MCP_VISTA_PREVIA=0</code>)</td></tr>
              <tr><td><code>generar_fondo</code></td><td>Genera fondo abstracto seguro vía Gemini Imagen y crea <code>ACTIVO#</code>.</td><td>Solo local con <code>TARJETITAS_MCP_IMAGEN=1</code></td></tr>
              <tr><td><code>guardar_borrador</code></td><td>Persiste la propuesta únicamente en <code>MCP_BORRADOR</code>.</td><td>Activa</td></tr>
            </tbody>
          </table>
        </div>

        <h2 class="docs-h2">Esquema de diseño v1</h2>
        ${codeBlock('JSON · Esquema normalizado v1', `{
  "version": 1,
  "nombre_visible": "Café Nube",
  "plantilla": "orbita",
  "tipografia": "elegante",
  "paleta": ["#29243B", "#604455", "#EFCA91"],
  "base_logo": "oscura",
  "dedicatoria": "Gracias por ser parte de nuestra historia.",
  "logo": { "presente": false, "activo_id": null },
  "fondo": { "presente": false, "activo_id": null, "pos_x": 50, "pos_y": 50 }
}`)}
      `,
    },
    {
      id: 'mcp-local',
      path: '/docs/mcp/local',
      group: 'MCP Diseñador (7 guías)',
      title: '06 · MCP en modo local (stdio + demo Café Nube)',
      shortTitle: '06 · Modo local (stdio + demo)',
      keywords: 'mcp local stdio cafe-nube-demo make mcp-disenador vista_previa playwright',
      lead: 'Arranca el servidor MCP Diseñador por stdio sobre la tienda ficticia Café Nube en memoria, ideal para probar las 7 herramientas incluyendo vista_previa PNG con Playwright.',
      render: () => `
        <h2 class="docs-h2">Arranque en un comando</h2>
        ${codeBlock('Terminal · Local stdio demo', `make setup
make mcp-disenador
# Equivalente:
# cd backend && PYTHONPATH=src .venv/bin/python -m tarjetitas.mcp_disenador`)}
        <h2 class="docs-h2">Comportamiento en modo demo</h2>
        <ul class="docs-list">
          <li><strong>Tienda permitida por defecto:</strong> <code>cafe-nube-demo.myshopify.com</code> (<code>TARJETITAS_MCP_ENTORNO=demo</code>).</li>
          <li><strong>Persistencia:</strong> <code>RepoMemoria</code> en RAM (no requiere DynamoDB ni credenciales AWS).</li>
          <li><strong>Vista previa PNG:</strong> requiere Chromium instalado (<code>playwright install chromium</code>) y genera un PNG marcado como <strong>VISTA PREVIA</strong> con código ficticio <code>•••• EJEM</code>.</li>
        </ul>
      `,
    },
    {
      id: 'mcp-puente-monetta',
      path: '/docs/mcp/puente-monetta',
      group: 'MCP Diseñador (7 guías)',
      title: '07 · Puente loopback para Monetta staging',
      shortTitle: '07 · Puente Monetta staging',
      keywords: 'puente monetta staging loopback 127.0.0.1 8766 mcp-bridge.json monetta-connect',
      lead: 'Permite que el servidor MCP local por stdio comparta estado en memoria con el backend local de staging en 127.0.0.1:8766 sin pasar por el túnel público ni habilitar pagos.',
      render: () => `
        <h2 class="docs-h2">Cómo opera el puente loopback</h2>
        <p class="docs-p">Cuando se ejecuta <code>make monetta-connect</code> (únicamente bajo instrucción explícita del usuario), el orquestador escribe el archivo efímero <code>.monetta-staging/mcp-bridge.json</code> (permisos <code>0600</code>, ignorado por git) con un Bearer efímero válido solo en <code>http://127.0.0.1:8766</code>.</p>
        ${codeBlock('JSON · Configuración MCP apuntando al puente', `{
  "mcpServers": {
    "tarjetitas-disenador": {
      "command": "backend/.venv/bin/python",
      "args": ["-m", "tarjetitas.mcp_disenador"],
      "cwd": ".",
      "env": {
        "PYTHONPATH": "backend/src",
        "TARJETITAS_MCP_BRIDGE_FILE": ".monetta-staging/mcp-bridge.json",
        "TARJETITAS_MCP_ENTORNO": "staging"
      }
    }
  }
}`)}
        <div class="docs-callout ok">
          <strong>Seguridad del puente</strong>
          El puente comparte únicamente marca guardada, borradores y activos visuales de <code>monetta-staging.myshopify.com</code>. Los cobros CoDi, emisión real y cambios al escaparate permanecen bloqueados en el servidor. Al ejecutar <code>make monetta-stop</code>, el túnel y el secreto efímero se eliminan.
        </div>
      `,
    },
    {
      id: 'mcp-aws',
      path: '/docs/mcp/aws',
      group: 'MCP Diseñador (7 guías)',
      title: '08 · MCP Diseñador en AWS (Streamable HTTP + OAuth 2.1)',
      shortTitle: '08 · MCP en AWS (OAuth 2.1)',
      keywords: 'mcp aws lambda oauth 2.1 pkce s256 rfc 7591 dcr 405 bearer token streamable http health',
      lead: 'La quinta Lambda McpDisenador expone Streamable HTTP en POST /mcp con OAuth 2.1 + PKCE (S256) + Dynamic Client Registration (RFC 7591), Bearer y ?token= aislado por tienda, respaldada por DynamoDB.',
      render: () => `
        <div class="docs-callout ok">
          <strong>Endpoint de producción activo (us-east-2)</strong>
          <code>https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp</code> · Piloto real activo en <strong>Monetta</strong> (<code>fakcei-n9.myshopify.com</code>) con <code>tarifa_centavos=0</code>.
        </div>

        <h2 class="docs-h2">OAuth 2.1 + PKCE (S256) + RFC 7591 DCR</h2>
        <p class="docs-p">Para soportar clientes web y móviles oficiales (<strong>Google Gemini Connected Apps</strong> y <strong>ChatGPT / Codex</strong>), <code>backend/src/tarjetitas/mcp_disenador/oauth.py</code> implementa el flujo completo de autorización MCP sobre API Gateway y DynamoDB:</p>
        <div class="docs-table-wrap">
          <table class="docs-table">
            <thead>
              <tr><th>Ruta HTTP</th><th>Función</th><th>Almacenamiento DynamoDB</th></tr>
            </thead>
            <tbody>
              <tr><td><code>GET /.well-known/oauth-protected-resource</code></td><td>Discovery RFC 9728 del recurso <code>/mcp</code></td><td>Estático</td></tr>
              <tr><td><code>GET /.well-known/oauth-authorization-server</code></td><td>Metadata OAuth 2.1 + PKCE S256</td><td>Estático</td></tr>
              <tr><td><code>POST /oauth/register</code></td><td>Dynamic Client Registration (RFC 7591, <code>201</code>)</td><td><code>OAUTH_CLIENT#&lt;id&gt;</code></td></tr>
              <tr><td><code>GET / POST /oauth/authorize</code></td><td>Consentimiento con token del comercio + PKCE</td><td><code>OAUTH_CODE#&lt;sha256&gt;</code></td></tr>
              <tr><td><code>POST /oauth/token</code></td><td>Canje de código PKCE por Bearer access token</td><td><code>OAUTH_TOKEN#&lt;sha256&gt;</code></td></tr>
              <tr><td><code>GET /mcp</code></td><td>Rechazo inmediato <code>405 Method Not Allowed</code> (<code>Allow: POST, DELETE</code>)</td><td>Evita espera SSE de 60 s</td></tr>
            </tbody>
          </table>
        </div>

        <h2 class="docs-h2">Tres modos de autenticación en <code>servidor_aws.py</code></h2>
        <ul class="docs-list">
          <li><strong>OAuth 2.1 + PKCE (Gemini y ChatGPT/Codex):</strong> al recibir <code>401</code> con header <code>WWW-Authenticate: Bearer resource_metadata=...</code>, el cliente descubre las rutas, se registra vía <code>/oauth/register</code> y el comercio autoriza con su token de tienda (<code>ttm_...</code>).</li>
          <li><strong>Token por comercio (<code>Authorization: Bearer</code> o <code>?token=</code>):</strong> generado con <code>scripts/comercios.py token-mcp --entorno produccion --tienda fakcei-n9.myshopify.com</code> y guardado como hash SHA-256 (<code>mcp_token_hash</code>). Fija <code>TIENDA_DEL_TOKEN</code> para aislar al asistente; <code>?token=</code> permite conectar Grok Bot y clientes sin headers propios.</li>
          <li><strong>Token interno <code>MCP_HTTP_TOKEN</code>:</strong> exclusivo para smoke tests internos; nunca se acepta por query string <code>?token=</code>.</li>
          <li><strong>Log seguro en CloudWatch:</strong> cada respuesta registra <code>MCP &lt;METHOD&gt; &lt;PATH&gt; -&gt; &lt;STATUS&gt;</code> usando solo <code>request.url.path</code> (sin query strings, tokens ni headers).</li>
          <li><strong>Salud sin secreto:</strong> <code>GET /health/mcp</code> devuelve <code>{"ok": true, "servicio": "tarjetitas-mcp-disenador"}</code>.</li>
        </ul>

        <h2 class="docs-h2">Empaquetado ARM64 sin Docker y despliegue</h2>
        ${codeBlock('Terminal · Bundle y despliegue producción piloto', `# 1. Empaquetar dependencias MCP (mcp, mangum, starlette...) para Python 3.12 ARM64
make bundle-mcp-lambda

# 2. Desplegar stack TarjetitasProduccion en us-east-2
make deploy-produccion-piloto

# 3. Revisar logs seguros en CloudWatch (sin exponer tokens)
aws logs tail "$(aws logs describe-log-groups --region us-east-2 \
  --query 'logGroups[?contains(logGroupName, \`McpDisenador\`)].logGroupName | [0]' \
  --output text)" --region us-east-2 --since 5m`)}
      `,
    },
    {
      id: 'mcp-panel-shopify',
      path: '/docs/mcp/panel-shopify',
      group: 'MCP Diseñador (7 guías)',
      title: '09 · Integración MCP → Panel embebido Shopify',
      shortTitle: '09 · Integración panel Shopify',
      keywords: 'panel shopify asistente_diseno mcp_borrador descartar recargar app',
      lead: 'Cómo viaja una propuesta guardada por el asistente IA hasta el editor visual dentro de Shopify Admin sin promoverse automáticamente a marca definitiva.',
      render: () => `
        <h2 class="docs-h2">Ciclo de vida del borrador</h2>
        <ol class="docs-list">
          <li>El asistente IA llama <code>guardar_borrador(tienda=..., diseno=...)</code> en la Lambda <code>McpDisenador</code>.</li>
          <li>La Lambda valida y persiste el JSON en <code>PK=TIENDA#{dom}, SK=MCP_BORRADOR</code> dentro de DynamoDB.</li>
          <li>El comercio abre o recarga la app en Shopify Admin; el panel invoca <code>GET /api/estado</code>.</li>
          <li><code>handlers/app.py</code> lee <code>meta_mcp_borrador</code>, valida referencias a activos de esa tienda y adjunta <code>asistente_diseno</code> en la respuesta.</li>
          <li><code>integrarAsistenteDiseno</code> en <code>panel.js</code> aplica el borrador al canvas del editor y muestra el banner verde con opción de ajustar, guardar como marca o llamar <code>POST /api/diseno/asistente/descartar</code>.</li>
        </ol>
        <div class="docs-callout ok">
          <strong>Control humano explícito</strong>
          El borrador MCP jamás sobrescribe la marca guardada ni los lotes existentes por sí solo. El comercio decide explícitamente si pulsa «Guardar marca» o «Usar en este lote».
        </div>
      `,
    },
    {
      id: 'mcp-clientes',
      path: '/docs/mcp/clientes',
      group: 'MCP Diseñador (7 guías)',
      title: '10 · Guías de configuración por cliente IA',
      shortTitle: '10 · Guías por cliente IA',
      keywords: 'antigravity chatgpt grokbot cursor claude codex opencode clientes mcp',
      lead: 'Guías verificadas en vivo con video paso a paso para conectar Google Gemini (web y móvil @CARDS402), ChatGPT / Codex y Grok Bot, además de plantillas para Antigravity, Cursor, Claude y OpenCode.',
      render: () => renderClientesSection(),
      afterMount: mountClientesTabs,
    },
    {
      id: 'mcp-limites',
      path: '/docs/mcp/limites',
      group: 'MCP Diseñador (7 guías)',
      title: '11 · Límites legales, técnicos y de seguridad MCP',
      shortTitle: '11 · Límites legales y técnicos',
      keywords: 'limites celebridades rostros 250 kib 18 mp imagen.py secretos privacidad',
      lead: 'Reglas estrictas para proteger propiedad intelectual, privacidad, peso de ítems en DynamoDB y aislamiento de credenciales.',
      render: () => `
        <h2 class="docs-h2">Filtros en generación de fondos (<code>imagen.py</code>)</h2>
        <ul class="docs-list">
          <li><strong>Cero personas reales o celebridades:</strong> el filtro rechaza prompts con nombres de personas públicas, rostros identificables, marcas o logos de terceros y texto incrustado en imagen.</li>
          <li><strong>Activos acotados:</strong> cada activo normalizado tiene un tope de <strong>250 KiB</strong> y <strong>18 MP</strong> (PNG, JPEG o WebP), almacenado como ítem independiente <code>ACTIVO#{id}</code> para no exceder el límite de 400 KiB de DynamoDB por lote.</li>
          <li><strong>Deshabilitado por defecto en AWS Lambda:</strong> tanto <code>TARJETITAS_MCP_IMAGEN</code> como <code>TARJETITAS_MCP_VISTA_PREVIA</code> valen <code>0</code> en <code>stack.py</code> para mantener el bundle ligero sin Pillow ni Chromium.</li>
          <li><strong>Cero secretos en repo o URLs públicas:</strong> <code>MCP_HTTP_TOKEN</code>, llaves de pey, tokens offline Shopify y <code>GEMINI_API_KEY</code> nunca se versionan.</li>
        </ul>
      `,
    },
    {
      id: 'evidencias',
      path: '/docs/evidencias',
      group: 'Verificación',
      title: '12 · Evidencias, pruebas y verificación reproducible',
      shortTitle: '12 · Evidencias y pruebas',
      keywords: 'evidencias pruebas pytest playwright cdk synth monetta-test verify_browser capturas',
      lead: 'Suite automatizada de pruebas de confiabilidad financiera, navegador real Playwright (escritorio y móvil), ensayos offline de Monetta staging y síntesis CDK para los tres entornos.',
      render: () => `
        <h2 class="docs-h2">Comando único de verificación completa</h2>
        ${codeBlock('Terminal · Suite completa', `make test
# Ejecuta en orden:
# 1/4 pytest completo con EXIGIR_PLAYWRIGHT=1 (flujo, confiabilidad, C1/C2, diseño y navegador)
# 2/4 make monetta-plan (diagnóstico offline)
# 3/4 make monetta-test (12 escenarios con red externa bloqueada)
# 4/4 make bundle-mcp-lambda + cdk synth para simulacion, staging y produccion`)}

        <div class="docs-callout ok">
          <strong>Smoke en vivo post-deploy · TarjetitasProduccion (us-east-2)</strong>
          Piloto real activo en <strong>Monetta</strong> (<code>monetta.mx</code> / <code>fakcei-n9.myshopify.com</code>, dueño Miguel Fuentes): <code>GET /mcp</code> responde <code>405 Method Not Allowed</code> (<code>Allow: POST, DELETE</code>) en <strong>0.77 s</strong>; <code>POST /mcp</code> con <code>cotizar_regalo</code> (1 tarjeta, $10) devuelve <code>saldo_tarjetas=1000</code>, <code>tarifa=0</code>, <code>cobro=1000</code> (<code>$10.00</code>). Conectado y probado en vivo en <strong>Gemini</strong>, <strong>ChatGPT / Codex</strong> y <strong>Grok Bot</strong>.
        </div>

        <h2 class="docs-h2">Escenarios críticos cubiertos</h2>
        <div class="docs-cards-2">
          <div class="docs-mini-card">
            <strong>Idempotencia y concurrencia</strong>
            <p>Doble clic con misma <code>Idempotency-Key</code> (200), conflicto con intención distinta (409), <code>cobro_incierto</code> y conciliación explícita contra <code>GET /transaction/{id}</code>.</p>
          </div>
          <div class="docs-mini-card">
            <strong>Webhooks y recuperación 2/3 → 3/3</strong>
            <p>Firma Standard Webhooks sobre bytes originales, rechazo por monto incorrecto, replay duplicado con 1 cobro y 3 tarjetas distintas, lease de 360 s y fencing.</p>
          </div>
          <div class="docs-mini-card">
            <strong>Diseño, marca y MCP</strong>
            <p>Inmutabilidad del snapshot de lote, contraste WCAG, validación de binarios sin Pillow, 7 herramientas MCP, puente loopback y aislamiento por tienda.</p>
          </div>
          <div class="docs-mini-card">
            <strong>Demo pública interactiva</strong>
            <p>Sesiones aisladas en DynamoDB con TTL de 24 h y reintento optimista ante conflictos concurrentes, verificadas en Chrome headless desktop y móvil 390×844.</p>
          </div>
        </div>
      `,
    },
  ];

  function renderArquitecturaSection() {
    const pills = ARCH_NODES.map((n) => `
      <button type="button" class="arch-pill" data-node="${n.id}">${n.num} · ${esc(n.name.split(' (')[0])}</button>
    `).join('');

    return `
      <p class="docs-p">Haz clic sobre cualquier nodo del diagrama AWS o en los 15 botones inferiores para inspeccionar su código fuente, flujo de entrada/salida y guardas de seguridad.</p>
      <div class="arch-shell">
        <div class="arch-head">
          <h3>Diagrama de servicios AWS · 15 nodos interactivos</h3>
          <button type="button" class="arch-pill" id="arch-clear">Ver todos los nodos</button>
        </div>
        <div class="arch-svg-box">
          <svg class="arch-svg" id="arch-svg" viewBox="0 0 1120 560" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Diagrama interactivo de 15 nodos de arquitectura CARDS402 en AWS">
            <defs>
              <linearGradient id="dg-apigw" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#E7157B"/><stop offset="100%" stop-color="#C925D1"/></linearGradient>
              <linearGradient id="dg-lambda" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#F58536"/><stop offset="100%" stop-color="#D86613"/></linearGradient>
              <linearGradient id="dg-ddb" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#4B61D1"/><stop offset="100%" stop-color="#2E27AD"/></linearGradient>
              <linearGradient id="dg-sec" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#E5485B"/><stop offset="100%" stop-color="#C71F37"/></linearGradient>
            </defs>

            <!-- AWS Cloud + Region -->
            <rect x="232" y="20" width="654" height="522" rx="16" fill="#FFFFFF" stroke="#18181b" stroke-width="1.8"/>
            <text x="248" y="44" font-family="Instrument Sans, sans-serif" font-size="13" font-weight="700" fill="#18181b">AWS Cloud · CDK (tarjetitas-simulacion | staging | produccion)</text>
            <rect x="246" y="56" width="626" height="474" rx="12" fill="#f7fcfc" stroke="#00A4A6" stroke-width="1.5" stroke-dasharray="6 4"/>
            <text x="262" y="75" font-family="JetBrains Mono, monospace" font-size="10" font-weight="600" fill="#007A7C">Region: us-east-2 (Ohio)</text>

            <!-- Edges -->
            <path class="arch-edge" data-nodes="n1 n6" d="M 196 122 L 260 122" stroke="#008060" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n4 n6" d="M 196 346 L 260 346" stroke="#09090b" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n5 n6" d="M 196 426 L 260 426" stroke="#8C4FFF" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n6 n9" d="M 374 122 L 434 122" stroke="#E7157B" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n6 n10" d="M 374 196 L 434 196" stroke="#157A42" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n6 n12" d="M 374 346 L 434 346" stroke="#E7157B" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n6 n13" d="M 374 426 L 434 426" stroke="#8C4FFF" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n10 n11" d="M 526 226 L 526 248" stroke="#D86613" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n9 n14" d="M 618 122 L 680 122" stroke="#2E27AD" stroke-width="1.8" fill="none"/>
            <path class="arch-edge" data-nodes="n10 n14" d="M 618 190 L 680 164" stroke="#2E27AD" stroke-width="1.8" fill="none"/>
            <path class="arch-edge" data-nodes="n11 n14" d="M 618 266 L 680 198" stroke="#2E27AD" stroke-width="1.8" fill="none"/>
            <path class="arch-edge" data-nodes="n12 n14" d="M 618 346 L 664 346 L 664 210 L 680 210" stroke="#2E27AD" stroke-width="1.6" fill="none"/>
            <path class="arch-edge" data-nodes="n13 n14" d="M 618 426 L 672 426 L 672 222 L 680 222" stroke="#8C4FFF" stroke-width="1.8" fill="none"/>
            <path class="arch-edge" data-nodes="n9 n7" d="M 618 136 L 652 136 L 652 292 L 680 292" stroke="#C71F37" stroke-width="1.4" stroke-dasharray="4 3" fill="none"/>
            <path class="arch-edge" data-nodes="n10 n7" d="M 618 206 L 646 206 L 646 300 L 680 300" stroke="#C71F37" stroke-width="1.4" stroke-dasharray="4 3" fill="none"/>
            <path class="arch-edge" data-nodes="n13 n7" d="M 618 412 L 656 412 L 656 312 L 680 312" stroke="#C71F37" stroke-width="1.4" stroke-dasharray="4 3" fill="none"/>
            <path class="arch-edge" data-nodes="n11 n8" d="M 618 286 L 640 286 L 640 388 L 680 388" stroke="#E5485B" stroke-width="1.4" stroke-dasharray="4 3" fill="none"/>
            <path class="arch-edge" data-nodes="n9 n3" d="M 526 92 L 526 70 L 898 70 L 898 118 L 916 118" stroke="#157A42" stroke-width="2" fill="none"/>
            <path class="arch-edge" data-nodes="n3 n6" d="M 1008 90 L 1008 32 L 317 32 L 317 94" stroke="#157A42" stroke-width="1.9" stroke-dasharray="5 4" fill="none"/>
            <path class="arch-edge" data-nodes="n11 n2" d="M 618 274 L 916 274" stroke="#008060" stroke-width="2.1" fill="none"/>
            <path class="arch-edge" data-nodes="n14 n15" d="M 768 456 L 768 468" stroke="#00A4A6" stroke-width="1.6" fill="none"/>

            <!-- 15 Clickable SVG Nodes -->
            <g class="arch-node" data-node="n1"><rect class="node-frame" x="18" y="92" width="178" height="60" rx="11" fill="#ffffff" stroke="#008060" stroke-width="1.5"/><text x="30" y="116" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">01 · Shopify Admin</text><text x="30" y="133" font-family="JetBrains Mono, monospace" font-size="9" fill="#52525b">App Bridge + JWT</text></g>
            <g class="arch-node" data-node="n4"><rect class="node-frame" x="18" y="316" width="178" height="60" rx="11" fill="#ffffff" stroke="#09090b" stroke-width="1.5"/><text x="30" y="340" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">04 · Destinatario</text><text x="30" y="357" font-family="JetBrains Mono, monospace" font-size="9" fill="#52525b">/t/{token} · WhatsApp</text></g>
            <g class="arch-node" data-node="n5"><rect class="node-frame" x="18" y="396" width="178" height="60" rx="11" fill="#ffffff" stroke="#8C4FFF" stroke-width="1.5"/><text x="30" y="420" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">05 · Clientes MCP</text><text x="30" y="437" font-family="JetBrains Mono, monospace" font-size="9" fill="#52525b">ChatGPT·Grok·Antig.</text></g>

            <g class="arch-node" data-node="n6"><rect class="node-frame" x="260" y="94" width="114" height="366" rx="12" fill="#fafafa" stroke="#E7157B" stroke-width="1.7"/><rect x="300" y="220" width="34" height="34" rx="8" fill="url(#dg-apigw)"/><text x="317" y="274" text-anchor="middle" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">06 · API GW</text><text x="317" y="290" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.8" fill="#E7157B">HTTP API</text></g>

            <g class="arch-node" data-node="n9"><rect class="node-frame" x="434" y="94" width="184" height="56" rx="10" fill="#FFFFFF" stroke="#D86613" stroke-width="1.5"/><rect x="444" y="106" width="30" height="30" rx="7" fill="url(#dg-lambda)"/><text x="483" y="119" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">09 · Lambda App</text><text x="483" y="134" font-family="JetBrains Mono, monospace" font-size="8.6" fill="#52525b">/app, /api/*, /demo</text></g>
            <g class="arch-node" data-node="n10"><rect class="node-frame" x="434" y="168" width="184" height="56" rx="10" fill="#FFFFFF" stroke="#D86613" stroke-width="1.5"/><rect x="444" y="180" width="30" height="30" rx="7" fill="url(#dg-lambda)"/><text x="483" y="193" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">10 · PeyWebhook</text><text x="483" y="208" font-family="JetBrains Mono, monospace" font-size="8.6" fill="#52525b">Standard Webhooks</text></g>
            <g class="arch-node" data-node="n11"><rect class="node-frame" x="434" y="248" width="184" height="56" rx="10" fill="#FFFFFF" stroke="#F58536" stroke-width="1.5"/><rect x="444" y="260" width="30" height="30" rx="7" fill="url(#dg-lambda)"/><text x="483" y="273" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">11 · Lambda Emisor</text><text x="483" y="288" font-family="JetBrains Mono, monospace" font-size="8.6" fill="#52525b">giftCardCreate 360s</text></g>
            <g class="arch-node" data-node="n12"><rect class="node-frame" x="434" y="318" width="184" height="56" rx="10" fill="#FFFFFF" stroke="#F58536" stroke-width="1.5"/><rect x="444" y="330" width="30" height="30" rx="7" fill="url(#dg-lambda)"/><text x="483" y="343" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">12 · Lambda Tarjeta</text><text x="483" y="358" font-family="JetBrains Mono, monospace" font-size="8.6" fill="#52525b">/t/{tok}, /activos</text></g>
            <g class="arch-node" data-node="n13"><rect class="node-frame" x="434" y="398" width="184" height="56" rx="10" fill="#FFFFFF" stroke="#8C4FFF" stroke-width="1.5"/><rect x="444" y="410" width="30" height="30" rx="7" fill="#8C4FFF"/><text x="483" y="423" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">13 · McpDisenador</text><text x="483" y="438" font-family="JetBrains Mono, monospace" font-size="8.6" fill="#52525b">POST /mcp · 7 tools</text></g>

            <g class="arch-node" data-node="n14"><rect class="node-frame" x="680" y="94" width="176" height="148" rx="12" fill="#f4f4f5" stroke="#2E27AD" stroke-width="1.7"/><rect x="752" y="106" width="32" height="32" rx="8" fill="url(#dg-ddb)"/><text x="768" y="156" text-anchor="middle" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#09090b">14 · DynamoDB</text><text x="768" y="172" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.6" fill="#2E27AD">tarjetitas-{entorno}</text><text x="768" y="190" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.2" fill="#52525b">LOTE# · COMERCIO#</text><text x="768" y="205" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.2" fill="#52525b">MCP_BORRADOR · ACTIVO#</text><text x="768" y="220" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.2" fill="#52525b">GSI1 + TTL + PITR</text></g>

            <g class="arch-node" data-node="n7"><rect class="node-frame" x="680" y="260" width="176" height="82" rx="11" fill="#fafafa" stroke="#C71F37" stroke-width="1.5"/><rect x="692" y="274" width="26" height="26" rx="6" fill="url(#dg-sec)"/><text x="726" y="286" font-family="Instrument Sans, sans-serif" font-size="11" font-weight="700" fill="#09090b">07 · Secreto App</text><text x="726" y="301" font-family="JetBrains Mono, monospace" font-size="8.2" fill="#C71F37">apps · pey · códigos</text><text x="692" y="328" font-family="JetBrains Mono, monospace" font-size="8" fill="#52525b">tarjetitas/{ent}/app</text></g>

            <g class="arch-node" data-node="n8"><rect class="node-frame" x="680" y="356" width="176" height="82" rx="11" fill="#fafafa" stroke="#E5485B" stroke-width="1.5"/><rect x="692" y="370" width="26" height="26" rx="6" fill="url(#dg-sec)"/><text x="726" y="382" font-family="Instrument Sans, sans-serif" font-size="11" font-weight="700" fill="#09090b">08 · Secreto Tienda</text><text x="726" y="397" font-family="JetBrains Mono, monospace" font-size="8.2" fill="#C71F37">OAuth offline + lock</text><text x="692" y="424" font-family="JetBrains Mono, monospace" font-size="8" fill="#52525b">tarjetitas/{ent}/tienda/*</text></g>

            <g class="arch-node" data-node="n15"><rect class="node-frame" x="260" y="470" width="596" height="46" rx="10" fill="#f7fcfc" stroke="#00A4A6" stroke-width="1.4"/><text x="558" y="490" text-anchor="middle" font-family="Instrument Sans, sans-serif" font-size="11.5" font-weight="700" fill="#18181b">15 · CloudWatch Logs (14 días, sin secretos) + VPC / NAT Elastic IP opcional</text><text x="558" y="505" text-anchor="middle" font-family="JetBrains Mono, monospace" font-size="8.5" fill="#007A7C">IP fija declarable en Shopify IP allowlist para tiendas de otra organización</text></g>

            <!-- Right External -->
            <g class="arch-node" data-node="n3"><rect class="node-frame" x="916" y="92" width="184" height="80" rx="11" fill="#ffffff" stroke="#157A42" stroke-width="1.6"/><text x="930" y="118" font-family="Instrument Sans, sans-serif" font-size="12" font-weight="700" fill="#09090b">03 · pey API (CoDi)</text><text x="930" y="135" font-family="JetBrains Mono, monospace" font-size="8.8" fill="#157A42">POST /codi/pn</text><text x="930" y="152" font-family="JetBrains Mono, monospace" font-size="8.4" fill="#52525b">GET /transaction + WH</text></g>
            <g class="arch-node" data-node="n2"><rect class="node-frame" x="916" y="236" width="184" height="80" rx="11" fill="#ffffff" stroke="#008060" stroke-width="1.6"/><text x="930" y="262" font-family="Instrument Sans, sans-serif" font-size="12" font-weight="700" fill="#09090b">02 · Shopify Admin API</text><text x="930" y="279" font-family="JetBrains Mono, monospace" font-size="8.8" fill="#008060">giftCardCreate</text><text x="930" y="296" font-family="JetBrains Mono, monospace" font-size="8.4" fill="#52525b">GraphQL 2026-10 · MXN</text></g>
          </svg>
        </div>

        <div class="arch-pills" id="arch-pills">${pills}</div>

        <div class="arch-inspector" id="arch-inspector" aria-live="polite"></div>
      </div>

      <h2 class="docs-h2">Claves principales en DynamoDB</h2>
      <div class="docs-table-wrap">
        <table class="docs-table">
          <thead><tr><th>PK</th><th>SK</th><th>Contenido</th></tr></thead>
          <tbody>
            <tr><td><code>COMERCIO#{tienda}</code></td><td><code>META</code></td><td>Estado, <code>client_id</code>, operadores, topes, cobro/emisión, <code>mcp_token_hash</code></td></tr>
            <tr><td><code>TIENDA#{tienda}</code></td><td><code>META</code></td><td>Instalación, nombre visible, diseño de marca guardado, <code>marca_version</code></td></tr>
            <tr><td><code>TIENDA#{tienda}</code></td><td><code>MCP_BORRADOR</code></td><td>Borrador visual generado por asistente MCP</td></tr>
            <tr><td><code>LOTE#{lote_id}</code></td><td><code>META</code> / <code>T#{idx}</code></td><td>Lote, montos en centavos, snapshot inmutable de diseño y tarjetas</td></tr>
            <tr><td><code>ACTIVO#{activo_id}</code></td><td><code>META</code></td><td>Imagen normalizada (≤ 250 KiB) aislada por tienda</td></tr>
            <tr><td><code>DEMO_SESION#{sid}</code></td><td><code>ESTADO</code></td><td>Estado aislado de demo pública con <code>ttl</code> (24 h) y control optimista</td></tr>
          </tbody>
        </table>
      </div>
    `;
  }

  function mountArquitecturaInspector() {
    const svg = document.getElementById('arch-svg');
    const pills = document.querySelectorAll('#arch-pills .arch-pill');
    const nodes = document.querySelectorAll('#arch-svg .arch-node');
    const edges = document.querySelectorAll('#arch-svg .arch-edge');
    const inspector = document.getElementById('arch-inspector');
    const clearBtn = document.getElementById('arch-clear');
    if (!svg || !inspector) return;

    function selectNode(nodeId) {
      if (!nodeId) {
        svg.classList.remove('has-selection');
        nodes.forEach((n) => n.classList.remove('is-selected', 'is-neighbor'));
        edges.forEach((e) => e.classList.remove('is-active'));
        pills.forEach((p) => p.classList.remove('active'));
        inspector.innerHTML = `
          <div>
            <div class="arch-ins-kicker"><span class="arch-ins-dot" style="background:var(--brand)"></span><span>Vista general · 15 nodos</span></div>
            <h4>Selecciona cualquiera de los 15 nodos</h4>
            <p>Toca una caja del diagrama o uno de los botones superiores para inspeccionar responsabilidades, código fuente en el repositorio, dependencias e invariantes de seguridad.</p>
          </div>
          <div class="arch-ins-meta">
            <div class="arch-meta-box"><small>Stack CDK</small><span><code>backend/infra/stack.py</code> · 3 entornos aislados</span></div>
            <div class="arch-meta-box"><small>Cómputo</small><span>5 Lambdas Python 3.12 ARM64 + HTTP API Gateway</span></div>
          </div>
        `;
        return;
      }

      const info = ARCH_NODES.find((x) => x.id === nodeId);
      if (!info) return;
      svg.classList.add('has-selection');
      nodes.forEach((n) => {
        const nid = n.dataset.node;
        n.classList.toggle('is-selected', nid === nodeId);
        n.classList.toggle('is-neighbor', nid !== nodeId && info.neighbors.includes(nid));
      });
      edges.forEach((e) => {
        const list = (e.dataset.nodes || '').split(' ');
        e.classList.toggle('is-active', list.includes(nodeId));
      });
      pills.forEach((p) => p.classList.toggle('active', p.dataset.node === nodeId));

      inspector.innerHTML = `
        <div>
          <div class="arch-ins-kicker"><span class="arch-ins-dot" style="background:${info.color}"></span><span>Nodo ${info.num} de 15 · ${esc(info.group)}</span></div>
          <h4>${esc(info.name)}</h4>
          <p>${esc(info.desc)}</p>
          <div class="mono" style="font-size:11px;color:var(--brand);">${esc(info.sub)}</div>
        </div>
        <div class="arch-ins-meta">
          <div class="arch-meta-box"><small>Archivo / Recurso</small><code>${esc(info.source)}</code></div>
          <div class="arch-meta-box"><small>Flujo Entrada / Salida</small><span>${esc(info.inOut)}</span></div>
          <div class="arch-meta-box"><small>Guarda e invariante</small><span>${esc(info.guard)}</span></div>
        </div>
      `;
    }

    nodes.forEach((n) => n.addEventListener('click', () => selectNode(n.dataset.node)));
    pills.forEach((p) => p.addEventListener('click', () => selectNode(p.dataset.node)));
    if (clearBtn) clearBtn.addEventListener('click', () => selectNode(null));
    selectNode('n9');
  }

  const CLIENT_CONFIGS = {
    gemini: {
      label: 'Google Gemini (Web & Móvil)',
      badge: 'OAuth 2.1 + PKCE · Verificado en vivo',
      video: '/assets/videos/gemini-setup.mp4',
      note: 'Conecta CARDS402 una sola vez en gemini.google.com (Apps conectadas → Agregar conector MCP personalizado) usando OAuth 2.1. Al autorizar con tu token de tienda, queda disponible también en la app móvil de Gemini invocando @CARDS402.',
      codeLabel: 'URL del servidor MCP en gemini.google.com',
      code: `https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp

# Autenticación: OAuth 2.1 automático (PKCE S256 + DCR)
# En la pantalla de autorización ingresa el token del comercio:
# ttm_fakcei-n9_<token_de_la_tienda>
# Después úsalo en web o celular con: @CARDS402 cotiza 1 tarjeta de $10 MXN`,
    },
    chatgpt: {
      label: 'ChatGPT / Codex',
      badge: 'OAuth 2.1 o ?token= · Verificado en vivo',
      video: '/assets/videos/codex-setup.mp4',
      note: 'En ChatGPT (Plugins / Connectors → Add custom MCP server) soporta tanto OAuth 2.1 automático con /mcp como el token aislado de la tienda en ?token=TOKEN_DE_LA_TIENDA (el token interno nunca se acepta en URL).',
      codeLabel: 'URL en ChatGPT / Codex → Add custom MCP server',
      code: `# Opción 1 · OAuth 2.1 automático (recomendado):
https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp

# Opción 2 · Token aislado de tienda en query string:
https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp?token=TOKEN_DE_LA_TIENDA`,
    },
    grokbot: {
      label: 'Grok Bot (xAI)',
      badge: 'URL con ?token= · Verificado en vivo',
      video: '/assets/videos/grok-setup.mp4',
      note: 'En Connect apps → Add a custom connector (Remote HTTPS), pega la URL con ?token=TOKEN_DE_LA_TIENDA sin agregar headers adicionales. El servidor valida el hash SHA-256 de la tienda y responde Connected al instante.',
      codeLabel: 'Conector remoto HTTPS · Grok Bot',
      code: `Server URL: https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp?token=TOKEN_DE_LA_TIENDA
Headers: (dejar vacío)`,
    },
    antigravity: {
      label: 'Antigravity (CLI / IDE)',
      badge: 'Streamable HTTP + Bearer',
      note: 'Archivo global ~/.gemini/config/mcp_config.json usando clave serverUrl y Bearer de tienda (no MCP_HTTP_TOKEN).',
      codeLabel: '~/.gemini/config/mcp_config.json',
      code: `{
  "mcpServers": {
    "cards402-disenador": {
      "serverUrl": "https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp",
      "headers": {
        "Authorization": "Bearer TOKEN_DE_LA_TIENDA"
      }
    }
  }
}`,
    },
    cursor: {
      label: 'Cursor',
      badge: 'HTTP remoto o stdio',
      note: 'Admite tanto transporte HTTP remoto en AWS como stdio local en modo demo o puente Monetta.',
      codeLabel: '.cursor/mcp.json',
      code: `{
  "mcpServers": {
    "cards402-aws": {
      "url": "https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com/mcp",
      "headers": {
        "Authorization": "Bearer TOKEN_DE_LA_TIENDA"
      }
    }
  }
}`,
    },
    claude: {
      label: 'Claude Desktop / Code',
      badge: 'stdio local',
      note: 'Transporte stdio local apuntando a backend/.venv/bin/python con PYTHONPATH=backend/src.',
      codeLabel: 'claude_desktop_config.json',
      code: `{
  "mcpServers": {
    "cards402-disenador": {
      "command": "/ruta/al/repo/backend/.venv/bin/python",
      "args": ["-m", "tarjetitas.mcp_disenador"],
      "env": {
        "PYTHONPATH": "/ruta/al/repo/backend/src",
        "TARJETITAS_MCP_ENTORNO": "demo"
      }
    }
  }
}`,
    },
    codex: {
      label: 'OpenAI Codex CLI',
      badge: 'stdio / HTTP',
      note: 'Configuración en ~/.codex/config.toml usando command/args/env para stdio o endpoint HTTP remoto.',
      codeLabel: '~/.codex/config.toml',
      code: `[mcp_servers.cards402]
command = "/ruta/al/repo/backend/.venv/bin/python"
args = ["-m", "tarjetitas.mcp_disenador"]
cwd = "/ruta/al/repo"

[mcp_servers.cards402.env]
PYTHONPATH = "backend/src"
TARJETITAS_MCP_ENTORNO = "demo"`,
    },
    opencode: {
      label: 'OpenCode',
      badge: 'stdio local',
      note: 'Archivo opencode.json en la raíz del workspace con transporte stdio.',
      codeLabel: 'opencode.json',
      code: `{
  "mcp": {
    "cards402-disenador": {
      "type": "stdio",
      "command": ["backend/.venv/bin/python", "-m", "tarjetitas.mcp_disenador"],
      "cwd": ".",
      "env": {
        "PYTHONPATH": "backend/src",
        "TARJETITAS_MCP_ENTORNO": "demo"
      }
    }
  }
}`,
    },
  };

  function renderClientesSection() {
    const keys = Object.keys(CLIENT_CONFIGS);
    const tabs = keys.map((k, idx) => `
      <button type="button" class="client-tab${idx === 0 ? ' active' : ''}" data-client="${k}">${esc(CLIENT_CONFIGS[k].label)}</button>
    `).join('');
    return `
      <p class="docs-p">Todos los clientes operan sobre el mismo endpoint <code>/mcp</code> en AWS. Genera el token aislado del comercio con <code>scripts/comercios.py token-mcp --entorno produccion --tienda &lt;tienda&gt;</code> y revócalo con <code>--revocar</code> cuando termines.</p>
      <div class="client-tabs" id="client-tabs">${tabs}</div>
      <div id="client-panel"></div>
    `;
  }

  function mountClientesTabs() {
    const tabs = document.querySelectorAll('#client-tabs .client-tab');
    const panel = document.getElementById('client-panel');
    if (!panel || !tabs.length) return;

    function showClient(key) {
      const cfg = CLIENT_CONFIGS[key];
      if (!cfg) return;
      tabs.forEach((t) => t.classList.toggle('active', t.dataset.client === key));
      const videoHtml = cfg.video ? `
        <div class="docs-video-card">
          <div class="docs-video-head">
            <span>Guía en video · ${esc(cfg.label)}</span>
            <span class="docs-video-badge">● ${esc(cfg.badge || 'Verificado')}</span>
          </div>
          <div class="docs-video-wrap">
            <video controls playsinline muted preload="metadata" src="${esc(cfg.video)}"></video>
          </div>
        </div>
      ` : '';
      panel.innerHTML = `
        <div class="docs-callout">${esc(cfg.note)}</div>
        ${videoHtml}
        ${codeBlock(cfg.codeLabel, cfg.code)}
      `;
      bindCopyButtons(panel);
      ui.bindRipples(panel);
    }

    tabs.forEach((t) => t.addEventListener('click', () => showClient(t.dataset.client)));
    showClient('gemini');
  }

  function bindCopyButtons(root = document) {
    root.querySelectorAll('.docs-copy-btn').forEach((btn) => {
      if (btn.dataset.copyBound === '1') return;
      btn.dataset.copyBound = '1';
      btn.addEventListener('click', () => {
        const text = btn.getAttribute('data-copy') || '';
        navigator.clipboard?.writeText(text).catch(() => {});
        ui.showToast('Código copiado al portapapeles');
      });
    });
  }

  // ==================== ROUTING & SIDEBAR LIVE SEARCH ====================
  const navEl = document.getElementById('docs-nav');
  const searchEl = document.getElementById('docs-search');
  const countEl = document.getElementById('docs-count');
  const articleEl = document.getElementById('docs-article');
  const sidebarEl = document.getElementById('docs-sidebar');
  const mobileBtn = document.getElementById('docs-mobile-toggle');

  function normalizePath(p) {
    const clean = (p || '/docs').replace(/\/+$/, '') || '/docs';
    return clean === '/docs' ? '/docs/introduccion' : clean;
  }

  function findSectionByPath(pathname) {
    const norm = normalizePath(pathname);
    return DOC_SECTIONS.find((s) => s.path === norm) || DOC_SECTIONS[0];
  }

  // Portada y guías son vistas separadas: el hero solo se muestra en la raíz
  // (/ en docs.cards402.xyz, o /docs); al abrir una guía se oculta y el
  // workspace (índice + artículo) ocupa la pantalla bajo el header fijo.
  function aplicarVista(pathname) {
    const clean = (pathname || '/').replace(/\/+$/, '') || '/';
    const esPortada = clean === '/' || clean === '/docs';
    document.body.classList.toggle('docs-view-cover', esPortada);
    document.body.classList.toggle('docs-view-guide', !esPortada);
    return esPortada;
  }

  function renderSidebar(filterText = '', activeId = 'introduccion') {
    if (!navEl) return;
    const q = filterText.trim().toLowerCase();
    const filtered = DOC_SECTIONS.filter((s) => {
      if (!q) return true;
      return (
        s.title.toLowerCase().includes(q) ||
        s.shortTitle.toLowerCase().includes(q) ||
        s.path.toLowerCase().includes(q) ||
        s.lead.toLowerCase().includes(q) ||
        s.keywords.toLowerCase().includes(q)
      );
    });

    if (countEl) {
      countEl.textContent = filtered.length === DOC_SECTIONS.length
        ? '12 secciones'
        : `${filtered.length} de 12`;
    }

    if (!filtered.length) {
      navEl.innerHTML = `<div class="docs-nav-empty">Sin coincidencias para «${esc(filterText)}». Prueba con <code>mcp</code>, <code>codi</code>, <code>dynamo</code> o <code>nat</code>.</div>`;
      return;
    }

    const groups = [];
    filtered.forEach((s) => {
      let g = groups.find((x) => x.name === s.group);
      if (!g) {
        g = { name: s.group, items: [] };
        groups.push(g);
      }
      g.items.push(s);
    });

    navEl.innerHTML = groups.map((g) => `
      <div class="docs-nav-group">
        <div class="docs-group-title">${esc(g.name)}</div>
        ${g.items.map((s) => `
          <button type="button" class="docs-nav-item${s.id === activeId ? ' active' : ''}" data-doc-path="${s.path}">
            <span class="dni-top"><span>${esc(s.shortTitle)}</span></span>
            <span class="dni-path">${esc(s.path)}</span>
          </button>
        `).join('')}
      </div>
    `).join('');

    navEl.querySelectorAll('.docs-nav-item').forEach((btn) => {
      btn.addEventListener('click', () => {
        navigateTo(btn.dataset.docPath, true);
        if (sidebarEl) sidebarEl.classList.remove('open');
        if (mobileBtn) mobileBtn.setAttribute('aria-expanded', 'false');
      });
    });
    ui.bindRipples(navEl);
  }

  function renderArticle(section) {
    if (!articleEl || !section) return;
    const idx = DOC_SECTIONS.findIndex((s) => s.id === section.id);
    const prev = idx > 0 ? DOC_SECTIONS[idx - 1] : null;
    const next = idx < DOC_SECTIONS.length - 1 ? DOC_SECTIONS[idx + 1] : null;

    articleEl.innerHTML = `
      <div class="docs-crumb">
        <span>Documentación</span>
        <span>/</span>
        <span>${esc(section.group)}</span>
        <span class="docs-route-pill">${esc(section.path)}</span>
      </div>
      <h1>${esc(section.title)}</h1>
      <p class="docs-lead">${esc(section.lead)}</p>
      ${section.render()}
      <div class="docs-pager">
        ${prev
          ? `<button type="button" class="docs-pager-btn prev" data-doc-path="${prev.path}"><small>← Anterior</small><strong>${esc(prev.shortTitle)}</strong></button>`
          : '<div></div>'}
        ${next
          ? `<button type="button" class="docs-pager-btn next" data-doc-path="${next.path}"><small>Siguiente →</small><strong>${esc(next.shortTitle)}</strong></button>`
          : '<div></div>'}
      </div>
    `;

    document.title = `${section.shortTitle} · Docs · CARDS402`;
    if (typeof section.afterMount === 'function') section.afterMount();
    bindCopyButtons(articleEl);
    articleEl.querySelectorAll('.docs-pager-btn').forEach((btn) => {
      btn.addEventListener('click', () => navigateTo(btn.dataset.docPath, true));
    });
    ui.bindRipples(articleEl);
    ui.updateReadingProgress();
  }

  let currentSection = findSectionByPath(window.location.pathname);

  function navigateTo(path, push = true) {
    const sec = findSectionByPath(path);
    currentSection = sec;
    const esPortada = aplicarVista(path);
    if (push && window.location.pathname !== sec.path) {
      window.history.pushState({ docId: sec.id }, '', sec.path);
    }
    renderSidebar(searchEl ? searchEl.value : '', sec.id);
    renderArticle(sec);
    if (esPortada) {
      window.scrollTo({ top: 0, behavior: 'auto' });
    } else {
      // Guía: aterrizar en el contenido (workspace), no de vuelta en el hero.
      const ws = document.getElementById('docs-workspace');
      if (ws) ws.scrollIntoView({ block: 'start', behavior: 'auto' });
      else window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }

  if (searchEl) {
    searchEl.addEventListener('input', () => renderSidebar(searchEl.value, currentSection.id));
    document.addEventListener('keydown', (e) => {
      if (e.key === '/' && document.activeElement !== searchEl && !/input|textarea/i.test(document.activeElement?.tagName || '')) {
        e.preventDefault();
        searchEl.focus();
      }
    });
  }

  if (mobileBtn && sidebarEl) {
    mobileBtn.addEventListener('click', () => {
      const open = sidebarEl.classList.toggle('open');
      mobileBtn.setAttribute('aria-expanded', String(open));
    });
  }

  window.addEventListener('popstate', () => navigateTo(window.location.pathname, false));

  aplicarVista(window.location.pathname);
  renderSidebar('', currentSection.id);
  renderArticle(currentSection);

  // ==================== PORTADA INTERACTIVA (docs.cards402.xyz) ====================
  (function initPortalHero() {
    const tabBtns = document.querySelectorAll('[data-cpc-tab]');
    const viewOk = document.getElementById('cpc-view-ok');
    const viewOauth = document.getElementById('cpc-view-oauth');
    tabBtns.forEach((btn) => {
      btn.addEventListener('click', () => {
        const target = btn.getAttribute('data-cpc-tab');
        tabBtns.forEach((b) => {
          const on = b === btn;
          b.classList.toggle('active', on);
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        if (viewOk) viewOk.hidden = target !== 'ok';
        if (viewOauth) viewOauth.hidden = target !== 'oauth';
      });
    });

    document.querySelectorAll('[data-jump-doc]').forEach((link) => {
      link.addEventListener('click', (e) => {
        const docPath = link.getAttribute('data-jump-doc');
        if (!docPath) return;
        e.preventDefault();
        const navItem = document.querySelector(`.docs-nav-item[data-doc-path="${docPath}"]`);
        // navigateTo ya aterriza en el workspace (vista guía, hero oculto).
        if (navItem) navItem.click();
        else navigateTo(docPath, true);
      });
    });
  })();

})();
