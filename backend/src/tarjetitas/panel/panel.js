/* ==========================================================================
   Tarjetitas · Controlador compartido (Shopify App Bridge y /demo aislada)
   - Cero duplicación de reglas financieras: todos los importes vienen del backend.
   - Sin HTML inseguro: todo dato dinámico se escapa con `esc()`.
   - Controles de simulación estrictamente aislados a `mode === "demo"`.
   ========================================================================== */
(function () {
  "use strict";

  const CFG = window.TARJETITAS_CONFIG || { mode: "shopify", apiBase: "/api", giftPrefix: "/t/" };
  const TXT = window.TARJETITAS_TEXTOS || {};
  const ES_DEMO = CFG.mode === "demo";
  const STORAGE_KEY = `tt_lote_activo_${CFG.mode}`;
  const STORAGE_IDEM_KEY = `tt_idem_pendiente_${CFG.mode}`;

  const $ = (id) => document.getElementById(id);
  const mxn = (c) => "$" + (Number(c || 0) / 100).toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const esc = (v) => {
    const s = document.createElement("span");
    s.textContent = v == null ? "" : String(v);
    return s.innerHTML;
  };
  const fechaCorta = (iso) => {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      return d.toLocaleTimeString("es-MX", { hour: "2-digit", minute: "2-digit" });
    } catch (_e) {
      return String(iso).slice(11, 16);
    }
  };
  const iniciales = (nombre) => {
    const partes = String(nombre || "TT").trim().split(/\s+/).filter(Boolean);
    if (!partes.length) return "TT";
    return (partes.length === 1 ? partes[0].slice(0, 2) : partes[0][0] + partes[1][0]).toUpperCase();
  };

  let estadoServidor = null;
  let loteAbierto = null;
  let loteActualDetalle = null;
  let tarjetaSeleccionadaIdx = 0;
  let tabAsideActual = "wa"; // "wa" | "correo" | "tarjeta" | "csv"
  let csvCache = { clave: "", texto: "" };
  let sondeoTimer = null;
  let sondeoIntentos = 0;
  let seqDetalle = 0;
  let vistaPreviaSeq = 0;
  let cotizacionRevisada = null;
  let idempotencyKeyActual = sessionStorage.getItem(STORAGE_IDEM_KEY) || generarIdempotencyKey();
  let cobroEnCurso = false;
  let marcaVersion = 0;

  function generarIdempotencyKey() {
    if (window.crypto && crypto.randomUUID) return "idem-" + crypto.randomUUID();
    return "idem-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  }

  function aviso(texto, tono = "info") {
    const el = $("aviso");
    if (!el) return;
    el.textContent = texto || "";
    el.className = `tt-banner ${tono}` + (texto ? "" : " oculto");
  }

  function badge(estado) {
    const etiqueta = (TXT.estados && TXT.estados[estado]) || estado;
    const tono = (TXT.tonos && TXT.tonos[estado]) || "info";
    return `<span class="tt-badge ${tono}">${esc(etiqueta)}</span>`;
  }

  async function api(ruta, opciones = {}) {
    const headers = { "Content-Type": "application/json", ...(opciones.headers || {}) };
    if (!ES_DEMO) {
      if (!window.shopify || !window.shopify.idToken) {
        throw new Error("Abre Tarjetitas dentro del admin de Shopify para autenticar la sesión.");
      }
      const token = await window.shopify.idToken();
      headers.Authorization = "Bearer " + token;
    }
    const url = ruta.startsWith("/") ? ruta : `${CFG.apiBase}/${ruta}`;
    const r = await fetch(url, { ...opciones, headers, credentials: "same-origin" });
    if (url.endsWith("/csv") && r.ok) return r.text();
    const datos = await r.json().catch(() => ({}));
    if (!r.ok) {
      const err = new Error(datos.error || `Error HTTP ${r.status}`);
      err.status = r.status;
      err.codigo = datos.codigo;
      throw err;
    }
    return datos;
  }

  const apiPanel = (sub, op = {}) => api(CFG.apiBase + (sub.startsWith("/") ? sub : "/" + sub), op);
  const apiSim = (sub, op = {}) => {
    if (!ES_DEMO || !CFG.simBase) throw new Error("Simulación no disponible fuera de /demo");
    return api(CFG.simBase + (sub.startsWith("/") ? sub : "/" + sub), op);
  };

  /* ------------------------------------------------------------------------
     Parseo seguro de filas pegadas desde Excel / Google Sheets (TSV o CSV)
     ------------------------------------------------------------------------ */
  function normalizarTelefonoLocal(raw) {
    const d = String(raw || "").replace(/\D/g, "");
    if (!d) return { ok: true, valor: "" };
    let limpio = d;
    if (limpio.length === 13 && limpio.startsWith("521")) limpio = limpio.slice(3);
    else if (limpio.length === 12 && limpio.startsWith("52")) limpio = limpio.slice(2);
    if (limpio.length !== 10) {
      return { ok: false, error: "WhatsApp debe tener 10 dígitos mexicanos (puedes incluir +52)" };
    }
    return { ok: true, valor: limpio };
  }

  function parsearFilasPegadas(texto) {
    const lineas = String(texto || "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const filas = [];
    const errores = [];
    const montosDetectados = [];
    const telsVistos = new Map();
    const correosVistos = new Map();

    lineas.forEach((linea, idx) => {
      const sep = linea.includes("\t") ? "\t" : ",";
      const cols = linea.split(sep).map((c) => c.trim());
      if (idx === 0 && /^(nombre|cliente|destinatario)/i.test(cols[0] || "")) return;

      const filaNum = filas.length + 1;
      const nombre = (cols[0] || "").slice(0, 60);
      const telRes = normalizarTelefonoLocal(cols[1] || "");
      const correo = cols[2] || "";
      const montoStr = cols[3] || "";

      if (!telRes.ok) {
        errores.push(`Fila ${filaNum} (${nombre || "sin nombre"}): ${telRes.error}`);
      } else if (telRes.valor) {
        if (telsVistos.has(telRes.valor)) {
          errores.push(`Fila ${filaNum}: WhatsApp ${telRes.valor} duplicado con fila ${telsVistos.get(telRes.valor)}`);
        } else {
          telsVistos.set(telRes.valor, filaNum);
        }
      }
      if (correo && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(correo)) {
        errores.push(`Fila ${filaNum} (${nombre || "sin nombre"}): correo inválido (${correo})`);
      } else if (correo) {
        const cl = correo.toLowerCase();
        if (correosVistos.has(cl)) {
          errores.push(`Fila ${filaNum}: correo ${correo} duplicado con fila ${correosVistos.get(cl)}`);
        } else {
          correosVistos.set(cl, filaNum);
        }
      }
      if (montoStr) {
        const cleanM = montoStr.replace(/[$,\s]/g, "");
        if (!/^\d+(\.\d{1,2})?$/.test(cleanM) || Number(cleanM) <= 0) {
          errores.push(`Fila ${filaNum} (${nombre || "sin nombre"}): importe inválido (${montoStr})`);
        } else {
          montosDetectados.push(cleanM);
        }
      }
      filas.push({ nombre, whatsapp: telRes.ok ? telRes.valor : (cols[1] || ""), correo, montoStr });
    });

    return { filas, errores, montosDetectados };
  }

  function mostrarErroresFilas(errores) {
    const caja = $("errores-filas");
    if (!caja) return;
    if (!errores.length) {
      caja.classList.add("oculto");
      caja.innerHTML = "";
      return;
    }
    caja.innerHTML = `<strong>Corrige antes de cobrar (cada fila conserva su posición):</strong><ul>` +
      errores.map((e) => `<li>${esc(e)}</li>`).join("") + `</ul>`;
    caja.classList.remove("oculto");
  }

  function datosFormulario() {
    const parsed = parsearFilasPegadas($("destinatarios").value);
    mostrarErroresFilas(parsed.errores);
    const nVal = parseInt($("n").value, 10);
    const reparto = $("reparto").value;
    let montos = $("montos").value.split(",").map((x) => x.trim()).filter(Boolean);
    if (reparto === "manual" && !montos.length && parsed.montosDetectados.length === parsed.filas.length) {
      montos = parsed.montosDetectados;
    }
    return {
      erroresLocales: parsed.errores,
      payload: {
        modo: "regalar",
        n: Number.isFinite(nVal) ? nVal : 0,
        total: $("total").value.trim(),
        reparto,
        montos,
        destinatarios: parsed.filas.map(({ nombre, whatsapp, correo }) => ({ nombre, whatsapp, correo })),
        telefono_pago: $("telefono").value.trim(),
        // Diseño aplicado a ESTE lote (nunca el borrador sin confirmar).
        diseno: typeof disenoParaPayload === "function" ? disenoParaPayload() : undefined,
      },
    };
  }

  function invalidarVistaPrevia() {
    vistaPreviaSeq += 1;
    cotizacionRevisada = null;
    idempotencyKeyActual = generarIdempotencyKey();
    try { sessionStorage.setItem(STORAGE_IDEM_KEY, idempotencyKeyActual); } catch (_e) { /* sin storage */ }
    const btnPrevia = $("btn-previa");
    if (btnPrevia) btnPrevia.disabled = false;
    const resumen = $("resumen");
    if (resumen) resumen.classList.add("oculto");
    const btnCobrar = $("btn-cobrar");
    if (btnCobrar) {
      btnCobrar.disabled = true;
      btnCobrar.textContent = ES_DEMO ? "Simular cobro CoDi" : "Autorizar cobro con CoDi";
    }
  }

  /* ------------------------------------------------------------------------
     Vista previa estructurada (destinatario <-> importe) + Resumen económico
     ------------------------------------------------------------------------ */
  async function vistaPrevia() {
    const { erroresLocales, payload } = datosFormulario();
    if (erroresLocales.length) {
      invalidarVistaPrevia();
      aviso("Corrige los errores por fila antes de calcular el reparto y el cobro.", "critical");
      return;
    }
    const miSeq = ++vistaPreviaSeq;
    const payloadSnapshot = JSON.parse(JSON.stringify(payload));
    const idemParaEstaCotizacion = idempotencyKeyActual;
    cotizacionRevisada = null;
    $("btn-cobrar").disabled = true;
    $("btn-previa").disabled = true;
    try {
      const r = await apiPanel("/vista-previa", { method: "POST", body: JSON.stringify(payloadSnapshot) });
      // Descartar respuestas obsoletas si el usuario editó el formulario mientras viajaba la petición
      if (miSeq !== vistaPreviaSeq) return;
      const repartoTxt = r.reparto.map((g) => g.texto).join(" + ");
      const filasHtml = (r.montos || []).map((montoCents, idx) => {
        const dest = (r.destinatarios && r.destinatarios[idx]) || {};
        const contacto = [dest.whatsapp, dest.correo].filter(Boolean).join(" · ") || "Sin contacto capturado";
        return `
          <li>
            <div class="tt-preview-person">
              <strong>${idx + 1}. ${esc(dest.nombre || `Destinatario #${idx + 1}`)}</strong>
              <small>${esc(contacto)}</small>
            </div>
            <span class="tt-preview-amt">${mxn(montoCents)}</span>
          </li>`;
      }).join("");

      const cupoTxt = r.topes && r.topes.disponible != null
        ? `Cupo disponible en este entorno: ${mxn(r.topes.disponible)}.`
        : "";

      $("resumen").innerHTML = `
        <div class="tt-preview-panel">
          <div class="tt-preview-list-box">
            <div class="tt-preview-list-title">
              <span>Asignación verificada (${r.n} tarjetas)</span>
              <span>${esc(repartoTxt)}</span>
            </div>
            <ul class="tt-preview-rows">${filasHtml}</ul>
          </div>
          <div class="tt-ledger" aria-label="Resumen económico">
            <div class="tt-ledger-row">
              <span>Saldo de tarjetas</span>
              <strong>${esc(r.saldo_tarjetas_texto || mxn(r.saldo_tarjetas))}</strong>
            </div>
            <div class="tt-ledger-row">
              <span>Tarifa de emisión (${r.n} × ${mxn(r.tarifa_por_tarjeta)})</span>
              <strong>${esc(r.tarifa_texto || mxn(r.tarifa))}</strong>
            </div>
            <div class="tt-ledger-divider"></div>
            <div class="tt-ledger-row total">
              <span>Cargo CoDi</span>
              <strong>${esc(r.cobro_texto || mxn(r.cobro))}</strong>
            </div>
            <p class="tt-ledger-note">
              Tu tienda respalda los <strong>${esc(r.saldo_tarjetas_texto || mxn(r.saldo_tarjetas))}</strong> en regalos.
              Solo pagas <strong>${esc(r.cobro_texto || mxn(r.cobro))}</strong> por la emisión del lote.
            </p>
            ${cupoTxt ? `<div class="tt-hint" style="margin:0">${esc(cupoTxt)}</div>` : ""}
          </div>
        </div>`;
      $("resumen").classList.remove("oculto");

      cotizacionRevisada = {
        payload: payloadSnapshot,
        cotizacion_token: r.cotizacion_token || "",
        idempotencyKey: idemParaEstaCotizacion,
        cobro: r.cobro,
      };
      try { sessionStorage.setItem(STORAGE_IDEM_KEY, idemParaEstaCotizacion); } catch (_e) { /* sin storage */ }

      const soloLectura = Boolean(estadoServidor && estadoServidor.staging_solo_lectura);
      const cobroLabel = r.cobro_texto || mxn(r.cobro);
      $("btn-cobrar").textContent = ES_DEMO
        ? `Simular cobro CoDi de ${cobroLabel}`
        : `Autorizar ${cobroLabel} con CoDi`;
      $("btn-cobrar").disabled = soloLectura;

      if (soloLectura) {
        aviso("Vista previa verificada sin escrituras. Este entorno staging está en modo solo lectura.", "info");
      } else {
        aviso("");
      }
    } catch (e) {
      if (miSeq !== vistaPreviaSeq) return;
      cotizacionRevisada = null;
      $("btn-cobrar").disabled = true;
      aviso(e.message, "critical");
    } finally {
      if (miSeq === vistaPreviaSeq) {
        $("btn-previa").disabled = false;
      }
    }
  }

  async function cobrar() {
    if (cobroEnCurso) return;
    if (!cotizacionRevisada) {
      aviso("El formulario cambió; revisa nuevamente «Ver reparto y tarifa» antes de autorizar el cobro.", "warning");
      $("btn-cobrar").disabled = true;
      return;
    }
    const intencion = cotizacionRevisada;
    const cuerpoEnvio = {
      ...intencion.payload,
      cotizacion_token: intencion.cotizacion_token,
    };
    cobroEnCurso = true;
    const btn = $("btn-cobrar");
    const txtOriginal = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Generando solicitud CoDi…";
    try {
      if (ES_DEMO) {
        const activarFallo = Boolean($("chk-fallo-demo") && $("chk-fallo-demo").checked);
        await apiSim("/fallo-tarjeta", { method: "POST", body: JSON.stringify({ activar: activarFallo }) });
      }
      const r = await apiPanel("/lotes", {
        method: "POST",
        headers: { "Idempotency-Key": intencion.idempotencyKey },
        body: JSON.stringify(cuerpoEnvio),
      });
      if (r.lote && r.lote.lote_id) {
        sessionStorage.setItem(STORAGE_KEY, r.lote.lote_id);
        // Al registrarse el lote, rotar clave para el próximo lote distinto
        invalidarVistaPrevia();
        tarjetaSeleccionadaIdx = 0;
        csvCache = { clave: "", texto: "" };
        await cargarLotes();
        await abrirLote(r.lote.lote_id, !ES_DEMO);
        if (r.lote.estado === "cobro_incierto") {
          aviso("La respuesta de pey fue ambigua. No se reenvió otro push; usa «Conciliar cobro».", "warning");
        } else if (ES_DEMO) {
          aviso("Solicitud CoDi generada. Aprueba o rechaza en la notificación bancaria simulada.", "info");
          const simEl = $("simulador-codi");
          if (simEl) simEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
        } else {
          aviso("Solicitud CoDi push enviada al celular. Acéptala en tu aplicación bancaria.", "info");
        }
      }
    } catch (e) {
      if (e && e.status === 409 && e.codigo === "conflicto_sesion_demo") {
        aviso("La sesión de demostración se actualizó en paralelo; pulsa de nuevo para reintentar.", "warning");
      } else if (e && e.status === 409 && e.codigo === "conflicto_idempotencia") {
        invalidarVistaPrevia();
        aviso("La clave de solicitud ya se usó con otra intención; vuelve a revisar «Ver reparto y tarifa».", "warning");
      } else {
        aviso(e.message, "critical");
      }
      btn.disabled = !cotizacionRevisada;
      btn.textContent = txtOriginal;
    } finally {
      cobroEnCurso = false;
    }
  }

  /* ------------------------------------------------------------------------
     Personalización de marca con vista previa inmediata
     ------------------------------------------------------------------------ */
  function _colorMarcaHex(color) {
    return /^#[0-9A-Fa-f]{6}$/.test(color || "") ? String(color).toUpperCase() : "#C84B31";
  }

  function _mostrarLogoCabecera(url, nombreFallback) {
    const img = $("app-mark-logo");
    const marcaIniciales = $("app-mark-iniciales");
    const mark = $("app-mark");
    if (!mark) return;
    const mostrarIniciales = () => {
      if (img) {
        img.classList.add("oculto");
        img.removeAttribute("src");
      }
      if (marcaIniciales) {
        marcaIniciales.textContent = iniciales(nombreFallback || "TT");
        marcaIniciales.classList.remove("oculto");
      }
      mark.style.background = "var(--tt-brand)";
    };
    if (!img || !url) {
      mostrarIniciales();
      return;
    }
    img.onload = () => {
      img.classList.remove("oculto");
      if (marcaIniciales) marcaIniciales.classList.add("oculto");
      mark.style.background = "transparent";
    };
    img.onerror = () => mostrarIniciales();
    img.src = url;
  }

  /** Cabecera: logo del comercio | CARDS402; acento desde paleta de marca. */
  function aplicarCabeceraComercio(dis, metaTienda) {
    const disUse = dis || {};
    const nombre = (disUse.nombre_visible || "").trim()
      || ((metaTienda && (metaTienda.nombre || metaTienda.tienda)) || "").trim()
      || (ES_DEMO ? "Café Nube" : "Tu tienda");
    const color = _colorMarcaHex((disUse.paleta && disUse.paleta[0]) || (metaTienda && metaTienda.color));
    const producto = (TXT.producto || "CARDS402").trim();
    document.documentElement.style.setProperty("--tt-brand", color);
    document.documentElement.style.setProperty("--tt-merchant", color);
    if ($("producto-nombre")) $("producto-nombre").textContent = producto;
    if ($("titulo-app")) $("titulo-app").textContent = producto;
    if ($("app-mark")) $("app-mark").setAttribute("aria-label", `Logo de ${nombre}`);
    aplicarPreviewMarca(nombre, color);
    let logoUrl = "";
    if (disUse.logo && disUse.logo.url_legada) logoUrl = disUse.logo.url_legada;
    else if (metaTienda && metaTienda.logo_url) logoUrl = metaTienda.logo_url;
    else if (disUse.logo && disUse.logo.activo_id && !ES_DEMO) logoUrl = `/activos/${disUse.logo.activo_id}`;
    else if (ES_DEMO && leerLogoMarcaDemo()) logoUrl = leerLogoMarcaDemo().datos;
    _mostrarLogoCabecera(logoUrl || null, nombre);
  }

  function aplicarPreviewMarca(nombre, color) {
    const limpioNombre = (nombre || "").trim() || (ES_DEMO ? "Café Nube" : "Tu tienda");
    const limpioColor = _colorMarcaHex(color);
    document.documentElement.style.setProperty("--tt-merchant", limpioColor);
    if ($("topbar-store-name")) $("topbar-store-name").textContent = limpioNombre;
    if ($("topbar-store-avatar")) $("topbar-store-avatar").textContent = iniciales(limpioNombre);
  }

  /* ======================================================================
     Editor de marca y diseño de tarjeta (compartido Shopify / demo)
     - Marca guardada (tienda) ≠ diseño aplicado a este lote ≠ borrador.
     - Un lote creado nunca se actualiza desde el editor.
     - Las vistas previas jamás piden ni contienen un código real.
     ====================================================================== */
  const DISENO_PLANTILLAS = [
    { id: "orbita", nombre: "Órbita" },
    { id: "jardin", nombre: "Jardín" },
    { id: "fiesta", nombre: "Fiesta" },
    { id: "sello", nombre: "Sello" },
  ];
  const DISENO_PALETAS = [
    ["Ciruela", "#29243B", "#604455", "#EFCA91"],
    ["Bosque", "#063E38", "#387962", "#DCF497"],
    ["Pétalo", "#FFDDD8", "#F7A9AE", "#9F2548"],
    ["Noche", "#182454", "#385EAE", "#91E7FB"],
    ["Arena", "#FAF0D8", "#E6C697", "#9E4D29"],
  ];
  const DISENO_STORAGE_KEY = `tt_diseno_local_${CFG.mode}`;
  let disenoGuardado = null;
  let disenoLote = null;
  let disenoBorrador = null;
  let asistenteDisenoPack = null;
  let logoImg = null;
  let fondoImg = null;
  let logoActivoId = null;
  let fondoActivoId = null;
  let paletaExtraidaLogo = null;
  let vistaDiseno = "card";
  let personaDisenoIdx = 0;
  let revelarEjemplo = false;
  let editorDisenoListo = false;
  const disenoSeq = { logo: 0, fondo: 0 };

  function hexValido(v) {
    const s = String(v || "").trim();
    return /^#[0-9A-Fa-f]{6}$/.test(s) ? s.toUpperCase() : null;
  }
  function clonarDiseno(d) { return d ? JSON.parse(JSON.stringify(d)) : null; }
  function disenoPorDefecto(nombre) {
    return {
      version: 1,
      nombre_visible: nombre || "",
      plantilla: "orbita",
      tipografia: "elegante",
      paleta: DISENO_PALETAS[0].slice(1),
      logo: { presente: false, activo_id: null, base: "clara", url_legada: "" },
      fondo: { presente: false, activo_id: null, pos_x: 50, pos_y: 50, limpio: false },
      dedicatoria: "",
    };
  }
  function normalizarDisenoCliente(crudo, nombreDefecto) {
    const d = disenoPorDefecto(nombreDefecto);
    if (!crudo || typeof crudo !== "object") return d;
    if (typeof crudo.nombre_visible === "string") d.nombre_visible = crudo.nombre_visible.slice(0, 60);
    if (DISENO_PLANTILLAS.some((p) => p.id === crudo.plantilla)) d.plantilla = crudo.plantilla;
    if (["elegante", "moderna", "editorial"].includes(crudo.tipografia)) d.tipografia = crudo.tipografia;
    if (Array.isArray(crudo.paleta)) d.paleta = [0, 1, 2].map((i) => hexValido(crudo.paleta[i]) || d.paleta[i]);
    if (crudo.logo && typeof crudo.logo === "object") {
      d.logo.presente = !!crudo.logo.presente;
      d.logo.activo_id = crudo.logo.activo_id || null;
      d.logo.base = crudo.logo.base === "oscura" ? "oscura" : "clara";
      d.logo.url_legada = typeof crudo.logo.url_legada === "string" ? crudo.logo.url_legada : "";
    }
    if (crudo.fondo && typeof crudo.fondo === "object") {
      d.fondo.presente = !!crudo.fondo.presente;
      d.fondo.activo_id = crudo.fondo.activo_id || null;
      const clamp = (v) => { const n = Math.round(Number(v)); return Number.isFinite(n) ? Math.max(0, Math.min(100, n)) : 50; };
      d.fondo.pos_x = clamp(crudo.fondo.pos_x);
      d.fondo.pos_y = clamp(crudo.fondo.pos_y);
      d.fondo.limpio = !!crudo.fondo.limpio;
    }
    if (typeof crudo.dedicatoria === "string") d.dedicatoria = crudo.dedicatoria.slice(0, 90);
    return d;
  }
  function serializarDisenoPuro(d) {
    const c = normalizarDisenoCliente(d, "");
    return {
      version: 1,
      nombre_visible: c.nombre_visible,
      plantilla: c.plantilla,
      tipografia: c.tipografia,
      paleta: c.paleta.map((x) => x.toUpperCase()),
      logo: { presente: !!c.logo.presente, activo_id: c.logo.activo_id || null, base: c.logo.base },
      fondo: {
        presente: !!c.fondo.presente, activo_id: c.fondo.activo_id || null,
        pos_x: c.fondo.pos_x, pos_y: c.fondo.pos_y, limpio: !!c.fondo.limpio,
      },
      dedicatoria: c.dedicatoria,
    };
  }
  function igualDiseno(a, b) {
    return JSON.stringify(serializarDisenoPuro(a)) === JSON.stringify(serializarDisenoPuro(b));
  }
  function disenoParaPayload() {
    return serializarDisenoPuro(disenoLote || disenoBorrador || disenoPorDefecto(""));
  }

  function leerBorradorDiseno() {
    const d = clonarDiseno(disenoBorrador) || disenoPorDefecto("");
    d.nombre_visible = (($("marca-nombre") && $("marca-nombre").value) || "").trim().slice(0, 60);
    if ($("diseno-tipografia")) d.tipografia = $("diseno-tipografia").value;
    d.paleta = [0, 1, 2].map((i) => {
      const picker = $(`paleta-${i}`) ? $(`paleta-${i}`).value : "";
      const hex = $(`paleta-hex-${i}`) ? $(`paleta-hex-${i}`).value : "";
      return hexValido(hex) || hexValido(picker) || d.paleta[i];
    });
    const logoPresente = ES_DEMO ? !!logoImg : !!logoActivoId;
    d.logo = {
      presente: logoPresente || (!!d.logo.url_legada && !logoImg && !logoActivoId),
      activo_id: logoActivoId || null,
      base: $("logo-base") && $("logo-base").value === "oscura" ? "oscura" : "clara",
      url_legada: d.logo.url_legada || "",
    };
    d.fondo = {
      presente: ES_DEMO ? !!fondoImg : !!fondoActivoId,
      activo_id: fondoActivoId || null,
      pos_x: $("fondo-pos-x") ? Math.max(0, Math.min(100, Math.round(Number($("fondo-pos-x").value) || 0))) : 50,
      pos_y: $("fondo-pos-y") ? Math.max(0, Math.min(100, Math.round(Number($("fondo-pos-y").value) || 0))) : 50,
      limpio: !!($("fondo-limpio") && $("fondo-limpio").checked),
    };
    d.dedicatoria = (($("diseno-dedicatoria") && $("diseno-dedicatoria").value) || "").slice(0, 90);
    return normalizarDisenoCliente(d, d.nombre_visible);
  }

  function personasEditor() {
    const totalTxt = String($("total") ? $("total").value : "").replace(/[$,\s]/g, "");
    const totalC = /^\d+(\.\d{1,2})?$/.test(totalTxt) ? Math.round(Number(totalTxt) * 100) : 10000;
    const parsed = parsearFilasPegadas($("destinatarios") ? $("destinatarios").value : "");
    let montos = [];
    const manualTxt = ($("montos") && $("montos").value ? $("montos").value.split(",").map((x) => x.trim()).filter(Boolean) : []);
    const manual = manualTxt.length ? manualTxt : parsed.montosDetectados;
    if ($("reparto") && $("reparto").value === "manual" && manual.length) {
      montos = manual.map((m) => Math.round(Number(m) * 100));
    }
    const nPorInput = parseInt($("n") ? $("n").value : "3", 10);
    const n = parsed.filas.length || (Number.isFinite(nPorInput) && nPorInput > 0 ? nPorInput : 3);
    if (montos.length !== n) {
      const baseM = Math.floor(totalC / n);
      const residuo = totalC - baseM * n;
      montos = Array.from({ length: n }, (_, i) => baseM + (i < residuo ? 1 : 0));
    }
    const ejemplos = ["Sofía Hernández", "Diego Morales", "Valeria Cruz"];
    const nombres = parsed.filas.length
      ? parsed.filas.map((f) => f.nombre || "")
      : Array.from({ length: n }, (_, i) => ejemplos[i] || `Destinatario ${i + 1}`);
    return nombres.map((nombre, i) => ({ nombre, monto: montos[i] || 0 }));
  }

  function luminanciaHex(color) {
    const canales = [1, 3, 5].map((i) => {
      const v = parseInt(color.slice(i, i + 2), 16) / 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return 0.2126 * canales[0] + 0.7152 * canales[1] + 0.0722 * canales[2];
  }
  function tintaParaBase(base) {
    // #000/#FFF puros: cualquier base queda >= 4.5:1 (peor caso ~4.58:1).
    return luminanciaHex(base) < 0.179 ? "#FFFFFF" : "#000000";
  }

  function dibujarTarjeta(canvas, dis, persona, opciones = {}) {
    if (!canvas) return;
    const g = canvas.getContext("2d");
    const [base, alt, accent] = dis.paleta;
    const ink = tintaParaBase(base);
    const font = dis.tipografia === "moderna" ? "Arial, Helvetica, sans-serif" : "Georgia, 'Times New Roman', serif";
    const mini = !!opciones.mini;
    g.save();
    g.scale(canvas.width / 1200, canvas.height / 750);
    g.fillStyle = base;
    g.fillRect(0, 0, 1200, 750);
    const grad = g.createLinearGradient(570, 0, 1150, 730);
    grad.addColorStop(0, base);
    grad.addColorStop(1, alt);
    g.fillStyle = grad;
    g.fillRect(0, 0, 1200, 750);
    const fondoRaw = opciones.fondoImg || null;
    if (fondoRaw && fondoRaw.width && fondoRaw.height) {
      const esc = Math.max(1200 / fondoRaw.width, 750 / fondoRaw.height);
      const w = fondoRaw.width * esc;
      const h = fondoRaw.height * esc;
      const dx = (1200 - w) * ((dis.fondo.pos_x ?? 50) / 100);
      const dy = (750 - h) * ((dis.fondo.pos_y ?? 50) / 100);
      g.drawImage(fondoRaw, dx, dy, w, h);
      // Capa protectora sobre la foto: el texto siempre va sobre superficie sólida.
      const veloFoto = g.createLinearGradient(0, 0, 1200, 0);
      veloFoto.addColorStop(0, base);
      veloFoto.addColorStop(0.55, base);
      veloFoto.addColorStop(0.85, base + "00");
      g.globalAlpha = 0.88;
      g.fillStyle = veloFoto;
      g.fillRect(0, 0, 1200, 750);
      g.globalAlpha = 1;
    }
    if (!dis.fondo.limpio) {
      g.save();
      g.strokeStyle = accent;
      g.fillStyle = accent;
      g.lineWidth = mini ? 6 : 2.5;
      const circulo = (x, y, r) => { g.beginPath(); g.arc(x, y, r, 0, Math.PI * 2); g.fill(); };
      if (dis.plantilla === "orbita") {
        g.translate(1010, 365);
        g.rotate(-0.58);
        for (let i = 0; i < 30; i++) {
          const z = i / 29;
          g.globalAlpha = 0.35 + 0.62 * z;
          g.beginPath();
          g.ellipse(0, 0, 200 + 240 * z, 416 - 115 * z, z * 1.9, 0, Math.PI * 2);
          g.stroke();
        }
        g.globalAlpha = 1;
        circulo(-224, -185, 13); circulo(96, -280, 8); circulo(-178, 278, 6);
      } else if (dis.plantilla === "jardin") {
        for (const [x, y, r, t] of [[995, 210, 237, 0.18], [849, 570, 195, -0.13], [1200, 619, 145, 0.37]]) {
          g.save();
          g.translate(x, y);
          g.rotate(t);
          for (let k = 0; k < 9; k++) {
            g.rotate((2 * Math.PI) / 9);
            g.beginPath();
            g.ellipse(0, -r * 0.58, r * 0.21, r * 0.52, 0, 0, 2 * Math.PI);
            g.globalAlpha = 0.82;
            g.fill();
            g.globalAlpha = 0.8;
            g.strokeStyle = base;
            g.stroke();
          }
          g.fillStyle = base; circulo(0, 0, r * 0.24);
          g.fillStyle = accent; circulo(0, 0, r * 0.11);
          g.restore();
        }
      } else if (dis.plantilla === "fiesta") {
        for (let i = 0; i < 36; i++) {
          g.save();
          g.translate(680 + ((i * 191) % 575), (i * 283) % 780);
          g.rotate(i * 2.061);
          g.globalAlpha = 0.5 + (0.48 * (i % 4)) / 3;
          g.fillStyle = i % 3 ? accent : ink;
          if (i % 3 === 0) circulo(0, 0, 9 + (i % 20));
          else if (i % 3 === 1) {
            g.beginPath();
            for (let j = 0; j < 8; j++) {
              const a = (j * Math.PI) / 4;
              const r = j % 2 ? 16 : 49;
              g.lineTo(r * Math.cos(a), r * Math.sin(a));
            }
            g.closePath();
            g.fill();
          } else g.fillRect(-12, -32, 24, 75);
          g.restore();
        }
      } else if (dis.plantilla === "sello") {
        g.translate(960, 380);
        g.rotate(-0.18);
        for (const r of [245, 226, 207]) { g.beginPath(); g.arc(0, 0, r, 0, Math.PI * 2); g.stroke(); }
        for (let j = 0; j < 60; j++) { g.rotate(Math.PI / 30); g.fillRect(0, 210, 4, j % 5 ? 6 : 14); }
        g.font = "italic 270px Georgia, serif";
        g.textAlign = "center";
        g.fillStyle = accent;
        g.fillText((Array.from(dis.nombre_visible || "T").find((ch) => /[\p{L}\p{N}]/u.test(ch)) || "T").toUpperCase(), 0, 87, 310);
        g.textAlign = "left";
      }
      g.restore();
    }
    if (!fondoRaw) {
      const veil = g.createLinearGradient(0, 0, 1200, 0);
      veil.addColorStop(0, base);
      veil.addColorStop(0.46, base);
      veil.addColorStop(0.72, base + "00");
      g.fillStyle = veil;
      g.fillRect(0, 0, 1200, 750);
    }
    g.strokeStyle = accent;
    g.lineWidth = 2;
    g.globalAlpha = 0.65;
    g.beginPath();
    if (g.roundRect) g.roundRect(26, 26, 1148, 698, 35); else g.rect(26, 26, 1148, 698);
    g.stroke();
    g.globalAlpha = 1;
    if (!mini) {
      function write(txt, x, y, size, max, f = font, weight = "400") {
        let px = size;
        const make = () => { g.font = `${weight} ${px}px ${f}`; };
        make();
        while (px > 30 && g.measureText(txt).width > max) { px -= 2; make(); }
        g.fillStyle = ink;
        g.fillText(txt, x, y, max);
      }
      const logoRaw = opciones.logoImg || null;
      if (logoRaw && logoRaw.width && logoRaw.height) {
        const m = Math.min(370 / logoRaw.width, 102 / logoRaw.height);
        const w = logoRaw.width * m;
        const h = logoRaw.height * m;
        g.fillStyle = dis.logo.base === "oscura" ? "#1E2430" : "#FFFFFF";
        g.beginPath();
        if (g.roundRect) g.roundRect(83, 70, w + 32, h + 28, 15); else g.rect(83, 70, w + 32, h + 28);
        g.fill();
        g.drawImage(logoRaw, 99, 84, w, h);
      } else {
        const label = dis.tipografia === "editorial" ? dis.nombre_visible.toUpperCase() : dis.nombre_visible;
        const partes = Array.from(label);
        if (partes.length > 17) {
          let at = -1;
          for (let i = partes.length - 1; i >= 0; i--) {
            if (partes[i] === " " && i >= partes.length * 0.33 && i <= partes.length * 0.64) { at = i; break; }
          }
          if (at < 1) at = Math.ceil(partes.length / 2);
          write(partes.slice(0, at).join(""), 85, 122, 56, 460);
          write(partes.slice(at).join("").trim(), 85, 182, 56, 460);
        } else {
          write(label, 85, 160, 86, 465, font, dis.tipografia === "editorial" ? "italic" : "500");
        }
      }
      g.fillStyle = accent;
      g.fillRect(86, 273, 98, 5);
      write("Tarjeta de regalo", 86, 347, 52, 465, "Arial, sans-serif", "500");
      write(mxn(persona.monto), 78, 487, 135, 470, font, dis.tipografia === "moderna" ? "600" : "400");
      write("MXN", 87, 565, 52, 200, "Arial, sans-serif");
      write(persona.nombre ? `Para ${persona.nombre}` : "Para ti", 85, 665, 60, 453, font, dis.tipografia === "moderna" ? "500" : "italic");
      canvas.setAttribute("aria-label", `${dis.nombre_visible || "Tu tienda"}, tarjeta de regalo de ${mxn(persona.monto)} para ${persona.nombre || "ti"}, diseño ${dis.plantilla}`);
    }
    g.restore();
  }

  function analizarPaletaLogo(canvas) {
    let data;
    try { data = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data; }
    catch (_e) { return null; }
    const grupos = new Map();
    let count = 0;
    let brillo = 0;
    for (let i = 0; i < data.length; i += 4) {
      if (data[i + 3] < 96) continue; // ignora transparencia
      const r = data[i]; const gg = data[i + 1]; const b = data[i + 2];
      const k = (r >> 5) * 64 + (gg >> 5) * 8 + (b >> 5);
      const grp = grupos.get(k) || [0, 0, 0, 0];
      count++; brillo += 0.2126 * r + 0.7152 * gg + 0.0722 * b;
      grp[0] += r; grp[1] += gg; grp[2] += b; grp[3]++;
      grupos.set(k, grp);
    }
    if (!count) return null;
    const hex = (rgb) => "#" + rgb.map((x) => Math.round(x).toString(16).padStart(2, "0")).join("").toUpperCase();
    const todos = [...grupos.values()]
      .map((g) => ({ rgb: g.slice(0, 3).map((x) => x / g[3]), n: g[3] }))
      .sort((a, b) => b.n - a.n);
    const sat = (g) => Math.max(...g.rgb) - Math.min(...g.rgb);
    let cand = todos;
    // Remueve el fondo neutro dominante cuando hay colores reales detrás.
    if (sat(todos[0]) <= 26 && todos[0].n / count >= 0.35 && todos.some((g) => sat(g) > 26)) {
      cand = todos.filter((g) => !(sat(g) <= 26 && g.n / count >= 0.2));
      if (!cand.length) cand = todos;
    }
    const a = (cand.find((g) => sat(g) > 26) || cand[0]).rgb;
    // Monocromo: deriva tonos tintando hacia negro/blanco según su luminosidad.
    const shade = luminanciaHex(hex(a)) > 0.24 ? 0 : 255;
    const tint = (p) => a.map((x) => x * (1 - p) + p * shade);
    const dist = (x, y) => Math.hypot(...x.map((z, i) => z - y[i]));
    const b = (cand.find((q) => dist(q.rgb, a) > 90 && sat(q) > 26) || { rgb: tint(0.28) }).rgb;
    const d = (cand.find((q) => dist(a, q.rgb) > 155 && dist(b, q.rgb) > 105) || { rgb: tint(0.83) }).rgb;
    return {
      paleta: [a, b, d].map(hex),
      base: brillo / count > 164 ? "oscura" : "clara",
    };
  }

  function actualizarEstadoDiseno() {
    if (!editorDisenoListo) return;
    const sinAplicar = !igualDiseno(disenoBorrador, disenoLote);
    const estado = $("diseno-estado");
    if (estado) {
      estado.textContent = sinAplicar
        ? "Cambios sin aplicar: este lote todavía usará el diseño anterior. Pulsa «Usar en este lote» para adoptarlos."
        : "Este lote usará el diseño que se muestra en la vista previa.";
    }
    const badge = $("diseno-estado-lote");
    if (badge) {
      badge.textContent = sinAplicar ? "Cambios sin aplicar" : "En este lote: diseño aplicado";
      badge.className = `tt-badge ${sinAplicar ? "warning" : "info"}`;
    }
    const acceso = $("diseno-acceso-estado");
    if (acceso) acceso.textContent = sinAplicar ? "· Cambios sin aplicar" : "";
  }

  function actualizarVisibilidadActivos() {
    const hayLogo = !!logoImg || !!logoActivoId || !!((disenoBorrador || {}).logo || {}).url_legada;
    const hayFondo = !!fondoImg || !!fondoActivoId;
    if ($("btn-quitar-logo")) $("btn-quitar-logo").hidden = !hayLogo;
    if ($("btn-extraer-paleta")) $("btn-extraer-paleta").hidden = !logoImg;
    if ($("logo-base-wrap")) $("logo-base-wrap").hidden = !hayLogo;
    if ($("btn-subir-logo")) $("btn-subir-logo").textContent = hayLogo ? "Cambiar logo" : "Subir logo";
    if ($("btn-quitar-fondo")) $("btn-quitar-fondo").hidden = !hayFondo;
    if ($("fondo-pos-wrap")) $("fondo-pos-wrap").hidden = !hayFondo;
    if ($("btn-subir-fondo")) $("btn-subir-fondo").textContent = hayFondo ? "Cambiar fondo" : "Usar mi imagen de fondo";
  }

  function renderPersonasDiseno() {
    const wrap = $("diseno-personas");
    if (!wrap) return;
    const personas = personasEditor();
    if (personaDisenoIdx >= personas.length) personaDisenoIdx = Math.max(0, personas.length - 1);
    wrap.innerHTML = "";
    personas.forEach((p, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "tt-btn sm";
      b.setAttribute("aria-pressed", String(i === personaDisenoIdx));
      b.textContent = `${p.nombre || `Destinatario ${i + 1}`} · ${mxn(p.monto)}`;
      b.addEventListener("click", () => {
        personaDisenoIdx = i;
        revelarEjemplo = false;
        renderDiseno();
        const mismo = wrap.querySelectorAll("button")[i];
        if (mismo) mismo.focus();
      });
      wrap.appendChild(b);
    });
  }

  function renderDisenoLoteVista(personaActual) {
    const cont = $("diseno-lote");
    if (!cont) return;
    cont.replaceChildren();
    const disLote = serializarDisenoPuro(disenoLote || disenoBorrador);
    const mismoQueBorrador = igualDiseno(disenoLote, disenoBorrador);
    const aviso = document.createElement("p");
    aviso.className = "tt-hint";
    aviso.style.margin = "0";
    aviso.textContent = mismoQueBorrador
      ? "Así recibirá cada persona este lote (diseño aplicado)."
      : "Este lote conservará el diseño aplicado; tienes cambios sin aplicar en el editor.";
    cont.appendChild(aviso);
    personasEditor().forEach((p, i) => {
      const row = document.createElement("div");
      row.className = "tt-editor-lote-item";
      const c = document.createElement("canvas");
      c.width = 600; c.height = 375;
      c.setAttribute("role", "img");
      c.setAttribute("aria-label", `Regalo de ${mxn(p.monto)} para ${p.nombre || "ti"}`);
      dibujarTarjeta(c, disLote, p, {
        logoImg: mismoQueBorrador ? logoImg : null,
        fondoImg: mismoQueBorrador ? fondoImg : null,
      });
      const txt = document.createElement("div");
      const fuerte = document.createElement("strong");
      fuerte.textContent = `${p.nombre || `Destinatario ${i + 1}`} · ${mxn(p.monto)} MXN`;
      txt.appendChild(fuerte);
      if (disLote.dedicatoria) {
        txt.appendChild(document.createElement("br"));
        txt.appendChild(document.createTextNode(disLote.dedicatoria));
      }
      row.append(c, txt);
      cont.appendChild(row);
    });
  }

  function renderDiseno() {
    if (!editorDisenoListo || !$("diseno-canvas")) return;
    const personas = personasEditor();
    if (personaDisenoIdx >= personas.length) personaDisenoIdx = Math.max(0, personas.length - 1);
    const persona = personas[personaDisenoIdx] || { nombre: "", monto: 10000 };
    const borrador = serializarDisenoPuro(disenoBorrador);
    dibujarTarjeta($("diseno-canvas"), borrador, persona, { logoImg, fondoImg });
    document.querySelectorAll("#diseno-plantillas button").forEach((b, i) => {
      const id = DISENO_PLANTILLAS[i].id;
      b.setAttribute("aria-pressed", String(borrador.plantilla === id));
      const c = b.querySelector("canvas");
      if (c) dibujarTarjeta(c, { ...borrador, plantilla: id }, persona, { mini: true, logoImg, fondoImg });
    });
    if ($("diseno-miniatura")) {
      const loteSer = serializarDisenoPuro(disenoLote || borrador);
      dibujarTarjeta($("diseno-miniatura"), loteSer, persona, {
        mini: true,
        logoImg: igualDiseno(disenoLote, disenoBorrador) ? logoImg : null,
        fondoImg: igualDiseno(disenoLote, disenoBorrador) ? fondoImg : null,
      });
    }
    document.querySelectorAll("#diseno-paletas button").forEach((b, i) => {
      const pal = DISENO_PALETAS[i].slice(1).map((x) => x.toUpperCase());
      b.setAttribute("aria-pressed", String(JSON.stringify(pal) === JSON.stringify(borrador.paleta)));
    });
    document.querySelectorAll("[data-diseno-vista]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.disenoVista === vistaDiseno));
    });
    const device = $("diseno-device");
    if (device) device.classList.toggle("es-movil", vistaDiseno === "mobile");
    if ($("diseno-movil-saludo")) {
      $("diseno-movil-saludo").hidden = vistaDiseno !== "mobile";
      $("diseno-movil-saludo").textContent = persona.nombre ? `¡Un regalo para ti, ${persona.nombre}!` : "¡Un regalo para ti!";
    }
    if ($("diseno-movil-extra")) $("diseno-movil-extra").hidden = vistaDiseno !== "mobile";
    if ($("diseno-movil-dedicatoria")) $("diseno-movil-dedicatoria").textContent = borrador.dedicatoria || "";
    if ($("btn-diseno-revelar-ejemplo")) {
      $("btn-diseno-revelar-ejemplo").hidden = !ES_DEMO;
      $("btn-diseno-revelar-ejemplo").textContent = revelarEjemplo ? "Ocultar código de prueba" : "Revelar código de prueba";
    }
    if ($("diseno-codigo-ejemplo")) {
      $("diseno-codigo-ejemplo").textContent = revelarEjemplo && ES_DEMO ? "DEMO SIN VALOR" : "•••• •••• •••• EJEM";
    }
    if ($("diseno-personas")) $("diseno-personas").hidden = vistaDiseno === "batch";
    if (device) device.hidden = vistaDiseno === "batch";
    if ($("diseno-lote")) {
      $("diseno-lote").hidden = vistaDiseno !== "batch";
      if (vistaDiseno === "batch") renderDisenoLoteVista(persona);
    }
    if ($("diseno-caption")) {
      $("diseno-caption").textContent = vistaDiseno === "batch"
        ? "Lote · Vista previa con el diseño aplicado"
        : "Vista previa · Sin saldo real · Nunca contiene un código verdadero";
    }
    if ($("diseno-paletas")) {
      document.querySelectorAll("#diseno-paletas button").forEach((b, i) => {
        b.setAttribute("aria-label", `Paleta ${DISENO_PALETAS[i][0]}: ${DISENO_PALETAS[i].slice(1).join(", ")}`);
      });
    }
    actualizarVisibilidadActivos();
    actualizarEstadoDiseno();
  }

  function tocarBorradorDiseno() {
    disenoBorrador = leerBorradorDiseno();
    renderDiseno();
  }

  function escribirControlesDiseno(d) {
    const dis = normalizarDisenoCliente(d, "");
    if ($("marca-nombre")) $("marca-nombre").value = dis.nombre_visible;
    if ($("diseno-tipografia")) $("diseno-tipografia").value = dis.tipografia;
    [0, 1, 2].forEach((i) => {
      if ($(`paleta-${i}`)) $(`paleta-${i}`).value = dis.paleta[i];
      if ($(`paleta-hex-${i}`)) $(`paleta-hex-${i}`).value = dis.paleta[i];
    });
    if ($("logo-base")) $("logo-base").value = dis.logo.base;
    if ($("fondo-pos-x")) $("fondo-pos-x").value = String(dis.fondo.pos_x);
    if ($("fondo-pos-y")) $("fondo-pos-y").value = String(dis.fondo.pos_y);
    if ($("fondo-limpio")) $("fondo-limpio").checked = !!dis.fondo.limpio;
    if ($("diseno-dedicatoria")) $("diseno-dedicatoria").value = dis.dedicatoria;
    if ($("diseno-dedicatoria-contador")) $("diseno-dedicatoria-contador").textContent = `${dis.dedicatoria.length}/90`;
  }

  /** Data URL de un canvas o de un <img> ya cargado (los restaurados son <img>). */
  function imagenADataUrl(img, tipo, calidad) {
    if (!img) return "";
    if (typeof img.toDataURL === "function") return img.toDataURL(tipo, calidad);
    const c = document.createElement("canvas");
    c.width = img.naturalWidth || img.width || 1;
    c.height = img.naturalHeight || img.height || 1;
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    return c.toDataURL(tipo, calidad);
  }

  /* Demo: las imágenes nunca salen del navegador, así que el logo de la MARCA
     guardada vive en localStorage (separado del borrador del editor). */
  const MARCA_LOGO_DEMO_KEY = `tt_marca_logo_${CFG.mode}`;
  function leerLogoMarcaDemo() {
    if (!ES_DEMO) return null;
    try {
      const v = JSON.parse(localStorage.getItem(MARCA_LOGO_DEMO_KEY) || "null");
      if (v && typeof v.datos === "string" && v.datos.startsWith("data:image/png;base64,")) {
        return { datos: v.datos, base: v.base === "oscura" ? "oscura" : "clara" };
      }
    } catch (_e) { /* sin storage */ }
    return null;
  }
  function guardarLogoMarcaDemo(img, base) {
    if (!ES_DEMO) return;
    try {
      if (img) {
        localStorage.setItem(MARCA_LOGO_DEMO_KEY, JSON.stringify({
          datos: imagenADataUrl(img, "image/png"), base: base === "oscura" ? "oscura" : "clara",
        }));
      } else {
        localStorage.removeItem(MARCA_LOGO_DEMO_KEY);
      }
    } catch (_e) { /* cuota excedida: la marca sigue en memoria */ }
  }

  function persistirDisenoLocal() {
    if (!ES_DEMO) return;
    try {
      const datos = {
        diseno: serializarDisenoPuro(disenoBorrador),
        lote: serializarDisenoPuro(disenoLote || disenoBorrador),
        logoData: logoImg ? imagenADataUrl(logoImg, "image/png") : "",
        fondoData: fondoImg ? imagenADataUrl(fondoImg, "image/jpeg", 0.85) : "",
      };
      const total = (datos.logoData.length + datos.fondoData.length);
      if (total > 1800000) { datos.logoData = ""; datos.fondoData = ""; }
      localStorage.setItem(DISENO_STORAGE_KEY, JSON.stringify(datos));
    } catch (_e) { /* cuota excedida: la vista previa sigue en memoria */ }
  }

  function cargarImagenDesdeDatos(tipo, datosUrl) {
    return new Promise((resolve) => {
      if (!datosUrl) return resolve(false);
      const img = new Image();
      img.onload = () => {
        if (tipo === "logo") logoImg = img; else fondoImg = img;
        resolve(true);
      };
      img.onerror = () => resolve(false);
      img.src = datosUrl;
    });
  }

  async function restaurarDisenoLocalDemo() {
    if (!ES_DEMO) return;
    let guardado = null;
    try { guardado = JSON.parse(localStorage.getItem(DISENO_STORAGE_KEY) || "null"); } catch (_e) { guardado = null; }
    if (!guardado || !guardado.diseno) return;
    disenoBorrador = normalizarDisenoCliente(guardado.diseno, disenoBorrador ? disenoBorrador.nombre_visible : "");
    disenoLote = normalizarDisenoCliente(guardado.lote || guardado.diseno, disenoBorrador.nombre_visible);
    await cargarImagenDesdeDatos("logo", guardado.logoData);
    await cargarImagenDesdeDatos("fondo", guardado.fondoData);
    escribirControlesDiseno(disenoBorrador);
    renderDiseno();
  }

  /**
   * Validación y normalización de imágenes compartida por el editor y el paso de
   * bienvenida: formato PNG/JPG/WebP, hasta 4 MB y 18 MP, re-codificada en un
   * canvas (sin metadatos) con lado máximo de 800 px (logo) o 1600 px (fondo).
   * El servidor vuelve a validar firma, tamaño y dimensiones en /api/marca/activo.
   */
  const MSG_IMAGEN_FORMATO = "Usa PNG, JPG o WebP de hasta 4 MB y 18 megapíxeles. Si la imagen falla, tu tarjeta seguirá mostrando el nombre de la tienda.";
  async function prepararImagenArchivo(tipo, archivo) {
    if (!archivo) throw new Error(MSG_IMAGEN_FORMATO);
    if (archivo.size > 4000000 || !["image/png", "image/jpeg", "image/webp"].includes(archivo.type)) {
      throw new Error(MSG_IMAGEN_FORMATO);
    }
    let bitmap;
    try { bitmap = await createImageBitmap(archivo); }
    catch (_e) { throw new Error("No pudimos leer esa imagen. Tu tarjeta seguirá mostrando el nombre de la tienda, sin bloquear el regalo."); }
    if (!bitmap.width || !bitmap.height || bitmap.width * bitmap.height > 18000000) {
      bitmap.close();
      throw new Error("La imagen supera 18 megapíxeles o está dañada.");
    }
    const tamMax = tipo === "logo" ? 800 : 1600;
    const z = Math.min(1, tamMax / Math.max(bitmap.width, bitmap.height));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(bitmap.width * z));
    c.height = Math.max(1, Math.round(bitmap.height * z));
    c.getContext("2d").drawImage(bitmap, 0, 0, c.width, c.height);
    bitmap.close();
    return c;
  }

  async function cargarImagenArchivo(tipo, archivo) {
    const msg = $(tipo === "logo" ? "logo-msg" : "fondo-msg");
    if (!archivo) return;
    const seq = ++disenoSeq[tipo];
    const falla = (texto) => { if (msg && seq === disenoSeq[tipo]) msg.textContent = texto; };
    if (archivo.size > 4000000 || !["image/png", "image/jpeg", "image/webp"].includes(archivo.type)) {
      falla(MSG_IMAGEN_FORMATO);
      return;
    }
    if (msg) msg.textContent = "Preparando imagen…";
    try {
      let c;
      try { c = await prepararImagenArchivo(tipo, archivo); }
      catch (e) { falla(e.message); return; }
      if (seq !== disenoSeq[tipo]) return;
      if (tipo === "logo") {
        logoImg = c;
        logoActivoId = null;
        if (disenoBorrador && disenoBorrador.logo) disenoBorrador.logo.url_legada = "";
        paletaExtraidaLogo = analizarPaletaLogo(c);
        if (paletaExtraidaLogo && $("logo-base")) $("logo-base").value = paletaExtraidaLogo.base;
        if (msg) msg.textContent = "Logo listo. Puedes extraer su paleta o ajustar la base clara/oscura.";
      } else {
        fondoImg = c;
        fondoActivoId = null;
        if (msg) msg.textContent = "Fondo listo. Ajusta su posición; el texto irá sobre una capa protectora.";
      }
      tocarBorradorDiseno();
      persistirDisenoLocal();
    } catch (_e) {
      falla("No pudimos leer esa imagen. Tu tarjeta seguirá mostrando el nombre de la tienda, sin bloquear el regalo.");
    }
  }

  async function subirActivoActual(tipo) {
    const img = tipo === "logo" ? logoImg : fondoImg;
    if (!img) return tipo === "logo" ? logoActivoId : fondoActivoId;
    if (tipo === "logo" && logoActivoId) return logoActivoId;
    if (tipo === "fondo" && fondoActivoId) return fondoActivoId;
    const datos = img.toDataURL(tipo === "logo" ? "image/png" : "image/jpeg", 0.85);
    const res = await apiPanel("/marca/activo", { method: "POST", body: JSON.stringify({ tipo, datos }) });
    if (tipo === "logo") logoActivoId = res.activo_id; else fondoActivoId = res.activo_id;
    return res.activo_id;
  }

  async function asegurarSubidasDiseno() {
    if (ES_DEMO) return;
    for (const tipo of ["logo", "fondo"]) {
      const img = tipo === "logo" ? logoImg : fondoImg;
      const ya = tipo === "logo" ? logoActivoId : fondoActivoId;
      if (img && !ya) {
        try { await subirActivoActual(tipo); }
        catch (_e) { aviso(`No se pudo subir ${tipo === "logo" ? "el logo" : "el fondo"}; se aplicará el nombre visible como respaldo.`, "warning"); }
      }
    }
  }

  async function guardarMarcaTienda() {
    disenoBorrador = leerBorradorDiseno();
    if (!disenoBorrador.nombre_visible) {
      aviso("Escribe el nombre visible de la tienda antes de guardar la marca.", "warning");
      if ($("marca-nombre")) $("marca-nombre").focus();
      return;
    }
    await asegurarSubidasDiseno();
    disenoBorrador = leerBorradorDiseno();
    const paraGuardar = serializarDisenoPuro({ ...disenoBorrador, dedicatoria: "" });
    const body = { diseno: paraGuardar };
    if (disenoBorrador.logo.url_legada && !logoActivoId && !logoImg) body.logo_url = disenoBorrador.logo.url_legada;
    try {
      const res = await apiPanel("/marca", { method: "POST", body: JSON.stringify(body) });
      if (res.tienda) {
        estadoServidor.tienda = res.tienda;
        disenoGuardado = { ...normalizarDisenoCliente(res.tienda.diseno || paraGuardar, paraGuardar.nombre_visible), dedicatoria: "" };
      } else {
        disenoGuardado = clonarDiseno(paraGuardar);
      }
      if (ES_DEMO) {
        guardarLogoMarcaDemo(logoImg, disenoBorrador.logo.base);
        disenoGuardado.logo = { presente: !!logoImg, activo_id: null, base: disenoBorrador.logo.base, url_legada: "" };
      }
      marcaVersion += 1;
      aplicarCabeceraComercio(disenoGuardado, estadoServidor && estadoServidor.tienda);
      if (loteAbierto) await abrirLote(loteAbierto, false);
      renderDiseno();
      evaluarBienvenidaLogo();
      aviso("Marca guardada para lotes futuros. El lote ya creado conserva su diseño.", "success");
    } catch (e) { aviso(e.message, "critical"); }
  }

  async function usarDisenoEnEsteLote() {
    const anterior = disenoLote;
    disenoBorrador = leerBorradorDiseno();
    await asegurarSubidasDiseno();
    disenoBorrador = leerBorradorDiseno();
    disenoLote = clonarDiseno(disenoBorrador);
    persistirDisenoLocal();
    renderDiseno();
    if (cotizacionRevisada && !igualDiseno(anterior, disenoLote)) {
      invalidarVistaPrevia();
      aviso("Diseño aplicado a este lote. Como cambió respecto a la revisión, vuelve a pulsar «Ver reparto y tarifa». No se generó ningún cobro.", "warning");
    } else {
      aviso("Este lote usará el diseño actual. La marca guardada de la tienda no cambió.", "success");
    }
  }

  function descartarDiseno() {
    const anterior = disenoLote;
    const guardado = clonarDiseno(disenoGuardado) || disenoPorDefecto("");
    if (!ES_DEMO) {
      if (!guardado.logo.activo_id && !guardado.logo.url_legada) { logoImg = null; logoActivoId = null; }
      else if (guardado.logo.activo_id) {
        logoActivoId = guardado.logo.activo_id;
        cargarImagenDesdeDatos("logo", `/activos/${guardado.logo.activo_id}`).then(() => renderDiseno());
      }
      if (!guardado.fondo.activo_id) { fondoImg = null; fondoActivoId = null; }
      else {
        fondoActivoId = guardado.fondo.activo_id;
        cargarImagenDesdeDatos("fondo", `/activos/${guardado.fondo.activo_id}`).then(() => renderDiseno());
      }
    } else if (!guardado.logo.presente) {
      logoImg = null; logoActivoId = null;
    }
    if (ES_DEMO && !guardado.fondo.presente) { fondoImg = null; fondoActivoId = null; }
    disenoBorrador = { ...clonarDiseno(guardado), dedicatoria: "" };
    disenoLote = clonarDiseno(disenoBorrador);
    escribirControlesDiseno(disenoBorrador);
    persistirDisenoLocal();
    renderDiseno();
    if (cotizacionRevisada && !igualDiseno(anterior, disenoLote)) {
      invalidarVistaPrevia();
      aviso("Volviste a la marca guardada. Revisa de nuevo el reparto antes de cobrar.", "warning");
    } else {
      aviso("Cambios descartados: volviste a la marca guardada.", "info");
    }
  }

  /* ======================================================================
     Paso de bienvenida: el comercio pone su logo al abrir la app por primera vez.
     - Se muestra si la tienda no tiene logo guardado (y no lo pospuso en esta sesión).
     - Reusa la validación del editor (prepararImagenArchivo), la subida
       POST /api/marca/activo y POST /api/marca. No crea otro almacenamiento.
     - Solo toca presentación: nunca importes, cobro ni emisión.
     ====================================================================== */
  let bienvenidaLogo = null;
  let bienvenidaBase = "clara";
  let bienvenidaSeq = 0;
  let bienvenidaGuardando = false;
  const BIENVENIDA_PERSONA = { nombre: "Sofía", monto: 50000 };

  function claveBienvenidaPospuesta() {
    const tienda = (estadoServidor && estadoServidor.tienda && estadoServidor.tienda.tienda) || "";
    return `tt_bienvenida_logo_${CFG.mode}_${tienda}`;
  }
  function bienvenidaPospuesta() {
    try { return sessionStorage.getItem(claveBienvenidaPospuesta()) === "1"; } catch (_e) { return false; }
  }
  function nombreTiendaActual() {
    const t = (estadoServidor && estadoServidor.tienda) || {};
    return ((disenoGuardado && disenoGuardado.nombre_visible) || t.nombre || t.tienda || (ES_DEMO ? "Café Nube" : "Tu tienda")).trim();
  }
  function tieneLogoGuardado() {
    if (ES_DEMO) return !!leerLogoMarcaDemo();
    const logo = (disenoGuardado && disenoGuardado.logo) || {};
    const t = (estadoServidor && estadoServidor.tienda) || {};
    return !!(logo.activo_id || logo.url_legada || t.logo_url);
  }
  /** Marca guardada + el logo elegido en la bienvenida (sin dedicatoria). */
  function disenoBienvenida() {
    const d = clonarDiseno(disenoGuardado) || disenoPorDefecto(nombreTiendaActual());
    if (!d.nombre_visible) d.nombre_visible = nombreTiendaActual().slice(0, 60);
    d.dedicatoria = "";
    d.logo = { presente: !!bienvenidaLogo, activo_id: null, base: bienvenidaBase, url_legada: "" };
    return d;
  }
  function renderBienvenida() {
    const canvas = $("bienvenida-canvas");
    if (canvas) {
      const dis = serializarDisenoPuro(disenoBienvenida());
      dibujarTarjeta(canvas, dis, BIENVENIDA_PERSONA, {
        logoImg: bienvenidaLogo,
        fondoImg: dis.fondo.presente ? fondoImg : null,
      });
      canvas.setAttribute(
        "aria-label",
        bienvenidaLogo
          ? `Vista previa de la tarjeta de ${dis.nombre_visible} con tu logo`
          : `Vista previa de la tarjeta de ${dis.nombre_visible}, todavía sin logo`,
      );
    }
    if ($("btn-bienvenida-guardar")) $("btn-bienvenida-guardar").disabled = !bienvenidaLogo || bienvenidaGuardando;
    if ($("btn-bienvenida-subir")) {
      $("btn-bienvenida-subir").textContent = bienvenidaLogo ? "Elegir otra imagen" : "Subir logo";
      $("btn-bienvenida-subir").disabled = bienvenidaGuardando;
    }
  }
  function evaluarBienvenidaLogo() {
    const sec = $("bienvenida-logo");
    if (!sec) return;
    const soloLectura = !!(estadoServidor && estadoServidor.staging_solo_lectura);
    const mostrar = !!estadoServidor && !soloLectura && !tieneLogoGuardado() && !bienvenidaPospuesta();
    sec.classList.toggle("oculto", !mostrar);
    if (mostrar) renderBienvenida();
  }
  async function cargarLogoBienvenida(archivo) {
    const msg = $("bienvenida-msg");
    if (!archivo) return;
    const seq = ++bienvenidaSeq;
    if (msg) msg.textContent = "Preparando imagen…";
    try {
      const c = await prepararImagenArchivo("logo", archivo);
      if (seq !== bienvenidaSeq) return;
      bienvenidaLogo = c;
      const extraida = analizarPaletaLogo(c);
      bienvenidaBase = extraida && extraida.base === "oscura" ? "oscura" : "clara";
      if (msg) msg.textContent = "Así se verá tu logo en cada tarjeta. Pulsa «Guardar logo» para usarlo en tu tienda.";
    } catch (e) {
      if (seq !== bienvenidaSeq) return;
      bienvenidaLogo = null;
      if (msg) msg.textContent = e.message;
    }
    renderBienvenida();
  }
  async function guardarLogoBienvenida() {
    if (!bienvenidaLogo || bienvenidaGuardando) return;
    const msg = $("bienvenida-msg");
    bienvenidaGuardando = true;
    renderBienvenida();
    if (msg) msg.textContent = "Guardando tu logo…";
    try {
      let activoId = null;
      if (!ES_DEMO) {
        const subida = await apiPanel("/marca/activo", {
          method: "POST",
          body: JSON.stringify({ tipo: "logo", datos: bienvenidaLogo.toDataURL("image/png") }),
        });
        activoId = subida.activo_id;
      }
      const anterior = clonarDiseno(disenoGuardado);
      const nuevo = disenoBienvenida();
      nuevo.logo = { presente: true, activo_id: activoId, base: bienvenidaBase };
      const paraGuardar = serializarDisenoPuro(nuevo);
      const res = await apiPanel("/marca", { method: "POST", body: JSON.stringify({ diseno: paraGuardar }) });
      if (res.tienda && estadoServidor) estadoServidor.tienda = res.tienda;
      disenoGuardado = {
        ...normalizarDisenoCliente((res.tienda && res.tienda.diseno) || paraGuardar, paraGuardar.nombre_visible),
        dedicatoria: "",
      };
      if (ES_DEMO) {
        guardarLogoMarcaDemo(bienvenidaLogo, bienvenidaBase);
        disenoGuardado.logo = { presente: true, activo_id: null, base: bienvenidaBase, url_legada: "" };
      } else if (!disenoGuardado.logo.activo_id) {
        throw new Error("Shopify no confirmó el logo guardado. Intenta de nuevo.");
      }
      marcaVersion += 1;

      // El editor adopta el logo si no tenía cambios propios (o no tenía logo).
      const borradorIgual = !!anterior && igualDiseno(disenoBorrador, anterior);
      const loteIgual = !!anterior && igualDiseno(disenoLote, anterior);
      const loteAntes = clonarDiseno(disenoLote);
      if (borradorIgual || (!logoImg && !logoActivoId)) {
        logoImg = bienvenidaLogo;
        logoActivoId = activoId;
        paletaExtraidaLogo = analizarPaletaLogo(bienvenidaLogo);
        if (borradorIgual) {
          disenoBorrador = { ...clonarDiseno(disenoGuardado), dedicatoria: (disenoBorrador && disenoBorrador.dedicatoria) || "" };
        } else if (disenoBorrador) {
          disenoBorrador.logo = clonarDiseno(disenoGuardado.logo);
        }
        if (loteIgual) {
          disenoLote = { ...clonarDiseno(disenoGuardado), dedicatoria: (disenoLote && disenoLote.dedicatoria) || "" };
        }
        escribirControlesDiseno(disenoBorrador);
      }
      persistirDisenoLocal();
      aplicarCabeceraComercio(disenoGuardado, estadoServidor && estadoServidor.tienda);
      renderDiseno();
      if (cotizacionRevisada && !igualDiseno(loteAntes, disenoLote)) invalidarVistaPrevia();
      if (msg) msg.textContent = "";
      evaluarBienvenidaLogo();
      aviso(
        ES_DEMO
          ? "Logo guardado en este navegador (demo). Ya aparece en la cabecera y en la vista previa de la tarjeta."
          : "Logo guardado. Ya aparece en la cabecera, en la vista previa y en la página de cada tarjeta que envíes.",
        "success",
      );
    } catch (e) {
      if (msg) msg.textContent = e.message || "No se pudo guardar el logo. Intenta de nuevo.";
    } finally {
      bienvenidaGuardando = false;
      renderBienvenida();
    }
  }
  function posponerBienvenida() {
    try { sessionStorage.setItem(claveBienvenidaPospuesta(), "1"); } catch (_e) { /* sin storage */ }
    bienvenidaSeq++;
    bienvenidaLogo = null;
    if ($("bienvenida-msg")) $("bienvenida-msg").textContent = "";
    evaluarBienvenidaLogo();
    aviso("Puedes poner tu logo cuando quieras desde «Diseñar tarjeta».", "info");
  }
  function initBienvenidaLogo() {
    const input = $("bienvenida-archivo");
    if (input) {
      input.addEventListener("change", () => {
        const f = input.files[0];
        input.value = "";
        cargarLogoBienvenida(f);
      });
    }
    if ($("btn-bienvenida-subir")) $("btn-bienvenida-subir").addEventListener("click", () => input && input.click());
    if ($("btn-bienvenida-guardar")) $("btn-bienvenida-guardar").addEventListener("click", () => { guardarLogoBienvenida(); });
    if ($("btn-bienvenida-despues")) $("btn-bienvenida-despues").addEventListener("click", posponerBienvenida);
  }

  function initDisenoEditor() {
    if (editorDisenoListo || !$("diseno-canvas")) return;
    editorDisenoListo = true;
    disenoGuardado = disenoPorDefecto(ES_DEMO ? "Café Nube" : "Tu tienda");
    disenoLote = clonarDiseno(disenoGuardado);
    disenoBorrador = clonarDiseno(disenoGuardado);
    const thumbs = $("diseno-plantillas");
    if (thumbs) {
      DISENO_PLANTILLAS.forEach((p) => {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("aria-pressed", "false");
        const c = document.createElement("canvas");
        c.width = 144; c.height = 90;
        c.setAttribute("aria-hidden", "true");
        b.appendChild(c);
        b.appendChild(document.createTextNode(p.nombre));
        b.addEventListener("click", () => {
          if (!disenoBorrador) disenoBorrador = leerBorradorDiseno();
          disenoBorrador.plantilla = p.id;
          tocarBorradorDiseno();
        });
        thumbs.appendChild(b);
      });
    }
    const strips = $("diseno-paletas");
    if (strips) {
      DISENO_PALETAS.forEach((pal) => {
        const b = document.createElement("button");
        b.type = "button";
        b.setAttribute("aria-label", `Paleta ${pal[0]}`);
        pal.slice(1).forEach((color) => {
          const s = document.createElement("span");
          s.style.background = color;
          b.appendChild(s);
        });
        b.addEventListener("click", () => {
          [0, 1, 2].forEach((i) => {
            if ($(`paleta-${i}`)) $(`paleta-${i}`).value = pal[i + 1];
            if ($(`paleta-hex-${i}`)) $(`paleta-hex-${i}`).value = pal[i + 1];
          });
          tocarBorradorDiseno();
        });
        strips.appendChild(b);
      });
    }
    if ($("marca-nombre")) {
      $("marca-nombre").addEventListener("input", () => {
        tocarBorradorDiseno();
        aplicarPreviewMarca($("marca-nombre").value, (disenoBorrador.paleta || [])[0]);
      });
    }
    [0, 1, 2].forEach((i) => {
      const picker = $(`paleta-${i}`);
      const hex = $(`paleta-hex-${i}`);
      if (picker) picker.addEventListener("input", () => { if (hex) hex.value = picker.value.toUpperCase(); tocarBorradorDiseno(); });
      if (hex) hex.addEventListener("change", () => {
        const v = hexValido(hex.value);
        if (v && picker) { picker.value = v; hex.value = v; }
        else if (hex) hex.value = (leerBorradorDiseno().paleta[i] || "").toUpperCase();
        tocarBorradorDiseno();
      });
    });
    if ($("diseno-tipografia")) $("diseno-tipografia").addEventListener("change", tocarBorradorDiseno);
    if ($("diseno-dedicatoria")) {
      $("diseno-dedicatoria").addEventListener("input", () => {
        if ($("diseno-dedicatoria-contador")) {
          $("diseno-dedicatoria-contador").textContent = `${$("diseno-dedicatoria").value.length}/90`;
        }
        tocarBorradorDiseno();
      });
    }
    if ($("logo-base")) $("logo-base").addEventListener("change", tocarBorradorDiseno);
    if ($("fondo-pos-x")) $("fondo-pos-x").addEventListener("input", tocarBorradorDiseno);
    if ($("fondo-pos-y")) $("fondo-pos-y").addEventListener("input", tocarBorradorDiseno);
    if ($("fondo-limpio")) $("fondo-limpio").addEventListener("change", tocarBorradorDiseno);
    if ($("archivo-logo")) {
      $("archivo-logo").addEventListener("change", () => {
        const f = $("archivo-logo").files[0];
        $("archivo-logo").value = "";
        cargarImagenArchivo("logo", f);
      });
    }
    if ($("archivo-fondo")) {
      $("archivo-fondo").addEventListener("change", () => {
        const f = $("archivo-fondo").files[0];
        $("archivo-fondo").value = "";
        cargarImagenArchivo("fondo", f);
      });
    }
    if ($("btn-subir-logo")) $("btn-subir-logo").addEventListener("click", () => $("archivo-logo") && $("archivo-logo").click());
    if ($("btn-subir-fondo")) $("btn-subir-fondo").addEventListener("click", () => $("archivo-fondo") && $("archivo-fondo").click());
    if ($("btn-quitar-logo")) {
      $("btn-quitar-logo").addEventListener("click", () => {
        disenoSeq.logo++;
        logoImg = null; logoActivoId = null; paletaExtraidaLogo = null;
        if (disenoBorrador && disenoBorrador.logo) disenoBorrador.logo.url_legada = "";
        if ($("logo-msg")) $("logo-msg").textContent = "";
        tocarBorradorDiseno();
        persistirDisenoLocal();
      });
    }
    if ($("btn-quitar-fondo")) {
      $("btn-quitar-fondo").addEventListener("click", () => {
        disenoSeq.fondo++;
        fondoImg = null; fondoActivoId = null;
        if ($("fondo-msg")) $("fondo-msg").textContent = "";
        tocarBorradorDiseno();
        persistirDisenoLocal();
      });
    }
    if ($("btn-extraer-paleta")) {
      $("btn-extraer-paleta").addEventListener("click", () => {
        if (!logoImg) return;
        const extraida = analizarPaletaLogo(logoImg);
        if (!extraida) {
          if ($("logo-msg")) $("logo-msg").textContent = "No pudimos leer colores de ese logo; edita la paleta manualmente.";
          return;
        }
        paletaExtraidaLogo = extraida;
        [0, 1, 2].forEach((i) => {
          if ($(`paleta-${i}`)) $(`paleta-${i}`).value = extraida.paleta[i];
          if ($(`paleta-hex-${i}`)) $(`paleta-hex-${i}`).value = extraida.paleta[i];
        });
        if ($("logo-base")) $("logo-base").value = extraida.base;
        if ($("logo-msg")) {
          $("logo-msg").textContent = `Paleta extraída del logo (base ${extraida.base}). Puedes editar cada color.`;
        }
        tocarBorradorDiseno();
        persistirDisenoLocal();
      });
    }
    document.querySelectorAll("[data-diseno-vista]").forEach((b) => {
      b.addEventListener("click", () => {
        vistaDiseno = b.dataset.disenoVista;
        revelarEjemplo = false;
        renderDiseno();
      });
    });
    if ($("btn-diseno-revelar-ejemplo")) {
      $("btn-diseno-revelar-ejemplo").addEventListener("click", () => {
        revelarEjemplo = !revelarEjemplo;
        renderDiseno();
      });
    }
    if ($("btn-marca")) $("btn-marca").addEventListener("click", guardarMarcaTienda);
    if ($("btn-usar-lote")) $("btn-usar-lote").addEventListener("click", usarDisenoEnEsteLote);
    if ($("btn-descartar-diseno")) $("btn-descartar-diseno").addEventListener("click", descartarDiseno);
    if ($("btn-asistente-ver")) {
      $("btn-asistente-ver").addEventListener("click", () => {
        const dest = $("diseno-vista") || $("diseno-canvas");
        if (dest) dest.scrollIntoView({ behavior: "smooth", block: "nearest" });
      });
    }
    if ($("btn-asistente-descartar")) {
      $("btn-asistente-descartar").addEventListener("click", () => { descartarAsistenteDiseno(); });
    }
    escribirControlesDiseno(disenoBorrador);
    renderPersonasDiseno();
    renderDiseno();
  }

  function ocultarBannerAsistente() {
    if ($("asistente-diseno-banner")) $("asistente-diseno-banner").classList.add("oculto");
  }

  function mostrarBannerAsistente(pack) {
    const banner = $("asistente-diseno-banner");
    const texto = $("asistente-diseno-texto");
    if (!banner || !texto || !pack || !pack.diseno) return;
    const d = pack.diseno;
    const plantilla = (DISENO_PLANTILLAS.find((p) => p.id === d.plantilla) || {}).nombre || d.plantilla;
    texto.textContent =
      `Tu asistente (Grok u otro vía MCP) dejó un borrador: «${d.nombre_visible || "sin nombre"}», plantilla «${plantilla}». ` +
      "La vista previa de abajo ya lo refleja; ajústalo aquí o descártalo para volver a la marca guardada.";
    banner.classList.remove("oculto");
  }

  function integrarAsistenteDiseno(pack) {
    if (!pack || !pack.diseno || !editorDisenoListo) return;
    asistenteDisenoPack = pack;
    const nombre = pack.diseno.nombre_visible
      || (estadoServidor && estadoServidor.tienda && (estadoServidor.tienda.nombre || estadoServidor.tienda.tienda))
      || "";
    const desdeAsistente = normalizarDisenoCliente(pack.diseno, nombre);
    disenoBorrador = clonarDiseno(desdeAsistente);
    disenoLote = clonarDiseno(desdeAsistente);
    logoActivoId = desdeAsistente.logo.activo_id || null;
    fondoActivoId = desdeAsistente.fondo.activo_id || null;
    logoImg = null;
    fondoImg = null;
    if (logoActivoId && !ES_DEMO) {
      cargarImagenDesdeDatos("logo", `/activos/${logoActivoId}`).then((ok) => {
        if (!ok && $("logo-msg")) $("logo-msg").textContent = "No se pudo cargar el logo del borrador del asistente.";
        renderDiseno();
      });
    }
    if (fondoActivoId && !ES_DEMO) {
      cargarImagenDesdeDatos("fondo", `/activos/${fondoActivoId}`).then(() => renderDiseno());
    }
    escribirControlesDiseno(disenoBorrador);
    renderPersonasDiseno();
    renderDiseno();
    mostrarBannerAsistente(pack);
    aplicarCabeceraComercio(disenoBorrador, estadoServidor && estadoServidor.tienda);
  }

  async function descartarAsistenteDiseno() {
    ocultarBannerAsistente();
    asistenteDisenoPack = null;
    if (estadoServidor) delete estadoServidor.asistente_diseno;
    try {
      if (!ES_DEMO) await apiPanel("/diseno/asistente/descartar", { method: "POST" });
    } catch (e) {
      aviso(e.message, "critical");
      return;
    }
    descartarDiseno();
    aviso("Sugerencia del asistente descartada; volviste a la marca guardada.", "info");
  }

  async function cargarEstado() {
    estadoServidor = await apiPanel("/estado");
    const t = estadoServidor.tienda || {};
    const nombre = t.nombre || (ES_DEMO ? "Café Nube" : t.tienda || "Tu tienda");
    const color = t.color || "#C84B31";
    // Marca versionada del servidor (o derivada legada nombre/color/logo_url).
    // Sin diseño del servidor ni marca elegida, se usa la paleta completa por defecto:
    // tres colores iguales dejan Órbita, Jardín, Fiesta y Sello como un color liso.
    const colorElegido = t.color && String(t.color).toUpperCase() !== "#C84B31";
    const desdeServidor = normalizarDisenoCliente(
      t.diseno || {
        ...disenoPorDefecto(nombre),
        ...(colorElegido ? { tipografia: "moderna", paleta: [color, color, color] } : {}),
        logo: t.logo_url ? { presente: true, activo_id: null, base: "clara", url_legada: t.logo_url } : { presente: false, activo_id: null, base: "clara" },
      },
      nombre,
    );
    disenoGuardado = { ...desdeServidor, dedicatoria: "" };
    const logoMarcaDemo = leerLogoMarcaDemo();
    if (logoMarcaDemo) disenoGuardado.logo = { presente: true, activo_id: null, base: logoMarcaDemo.base, url_legada: "" };
    disenoLote = clonarDiseno(disenoGuardado);
    disenoBorrador = clonarDiseno(disenoGuardado);
    logoActivoId = desdeServidor.logo.activo_id || null;
    fondoActivoId = desdeServidor.fondo.activo_id || null;
    logoImg = null;
    fondoImg = null;
    if (logoActivoId && !ES_DEMO) {
      cargarImagenDesdeDatos("logo", `/activos/${logoActivoId}`).then((ok) => {
        if (!ok && $("logo-msg")) $("logo-msg").textContent = "No se pudo cargar el logo guardado; se mostrará el nombre.";
        renderDiseno();
      });
    } else if (desdeServidor.logo.url_legada && !ES_DEMO) {
      const imgLegada = new Image();
      imgLegada.crossOrigin = "anonymous";
      imgLegada.onload = () => { logoImg = imgLegada; renderDiseno(); };
      imgLegada.onerror = () => { if ($("logo-msg")) $("logo-msg").textContent = "No se pudo cargar el logo; se mostrará el nombre."; };
      imgLegada.src = desdeServidor.logo.url_legada;
    }
    if (fondoActivoId && !ES_DEMO) {
      cargarImagenDesdeDatos("fondo", `/activos/${fondoActivoId}`).then(() => renderDiseno());
    }
    escribirControlesDiseno(disenoBorrador);
    aplicarPreviewMarca(nombre, color);
    if (ES_DEMO) await restaurarDisenoLocalDemo();
    if (logoMarcaDemo && !logoImg && disenoBorrador && disenoBorrador.logo.presente) {
      await cargarImagenDesdeDatos("logo", logoMarcaDemo.datos);
    }
    renderDiseno();

    if ($("entorno-badge") && !ES_DEMO) {
      if (estadoServidor.staging_solo_lectura) {
        $("entorno-badge").textContent = "Staging · Solo lectura";
      } else if (estadoServidor.entorno === "produccion") {
        $("entorno-badge").textContent = "Tarjetas de regalo";
        $("entorno-badge").className = "tt-badge success";
      } else {
        $("entorno-badge").textContent = `Regalar · Push CoDi · ${estadoServidor.entorno}`;
        $("entorno-badge").className = "tt-badge info";
      }
    }
    if (estadoServidor.asistente_diseno) {
      integrarAsistenteDiseno(estadoServidor.asistente_diseno);
    } else {
      ocultarBannerAsistente();
    }

    aplicarCabeceraComercio(
      estadoServidor.asistente_diseno ? disenoBorrador : disenoGuardado,
      t,
    );
    evaluarBienvenidaLogo();

    if (estadoServidor.staging_solo_lectura) {
      aviso("Entorno staging en modo solo lectura: panel autenticado y vista previa listos; cobros y emisión real deshabilitados.", "info");
    } else if (estadoServidor.apagado_emergencia) {
      aviso("Apagado de emergencia activo: cobros y emisiones pausados en servidor.", "critical");
    }
  }

  /* ------------------------------------------------------------------------
     Tabla administrativa de lotes
     ------------------------------------------------------------------------ */
  async function cargarLotes() {
    const { lotes } = await apiPanel("/lotes");
    const tbody = $("lotes");
    if (!tbody) return;
    if (!lotes.length) {
      tbody.innerHTML = `<tr><td colspan="8" style="color:#616161">Todavía no hay lotes. ${ES_DEMO ? "Usa «Probar con tres regalos» arriba para iniciar en un clic." : "Arma tu primer lote arriba."}</td></tr>`;
      return;
    }
    tbody.innerHTML = lotes.map((l) => `
      <tr class="clickable ${l.lote_id === loteAbierto ? "seleccionada" : ""}">
        <td class="mono"><strong>#${esc(l.num_ref)}</strong></td>
        <td>${esc(fechaCorta(l.creado))}</td>
        <td>${esc(l.n)}</td>
        <td class="mono">${mxn(l.total)}</td>
        <td class="mono">${mxn(l.tarifa)}</td>
        <td class="mono"><strong>${mxn(l.monto_cobro)}</strong></td>
        <td>
          ${badge(l.estado)}
          ${l.alerta ? `<div style="font-size:11.5px;color:#8e0b21;margin-top:3px">${esc(l.alerta)}</div>` : ""}
        </td>
        <td><button type="button" class="tt-btn sm" data-abrir-lote="${esc(l.lote_id)}">Ver</button></td>
      </tr>`).join("");

    tbody.querySelectorAll("[data-abrir-lote]").forEach((btn) => {
      btn.addEventListener("click", () => {
        sessionStorage.setItem(STORAGE_KEY, btn.dataset.abrirLote);
        tarjetaSeleccionadaIdx = 0;
        abrirLote(btn.dataset.abrirLote, false);
      });
    });
  }

  function detenerSondeo() {
    if (sondeoTimer) {
      clearInterval(sondeoTimer);
      sondeoTimer = null;
    }
    sondeoIntentos = 0;
  }

  /* ------------------------------------------------------------------------
     Registro visual "Qué pasa por dentro" (solo /demo, eventos reales)
     ------------------------------------------------------------------------ */
  function renderConsolaBackend(simMeta) {
    if (!ES_DEMO) return;
    const panel = $("panel-backend");
    const lista = $("console-eventos");
    if (!panel || !lista) return;
    const eventos = (simMeta && simMeta.eventos) || [];
    if (!eventos.length) {
      panel.classList.add("oculto");
      return;
    }
    panel.classList.remove("oculto");
    const iconos = { ok: "✓", err: "✕", warn: "⚠", info: "•" };
    lista.innerHTML = eventos.map((ev) => {
      const ico = iconos[ev.tono] || "•";
      const tagTxt = ev.origen === "backend" ? "backend real" : "simulador";
      return `
        <li class="tt-console-item ${esc(ev.tono || "info")}">
          <span aria-hidden="true">${ico}</span>
          <span style="color:#8a8a8a">${esc(ev.ts || "")}</span>
          <span class="tt-console-tag ${esc(ev.origen || "backend")}">${tagTxt}</span>
          <span>${esc(ev.texto)}</span>
        </li>`;
    }).join("");
  }

  /* ------------------------------------------------------------------------
     Controles de escenario del jurado + Tarjeta de prueba memorable
     ------------------------------------------------------------------------ */
  function actualizarEscenariosJurado(lote, simMeta) {
    if (!ES_DEMO) return;
    const esperando = Boolean(lote && ["pendiente_pago", "cobro_incierto"].includes(lote.estado));
    const pagadoOFin = Boolean(lote && ["emitido", "fallo_parcial", "pagado"].includes(lote.estado));

    if ($("btn-sim-repetir-wh")) $("btn-sim-repetir-wh").disabled = !pagadoOFin;
    if ($("btn-sim-rechazar-esc")) $("btn-sim-rechazar-esc").disabled = !esperando;
    if ($("btn-sim-monto-malo")) $("btn-sim-monto-malo").disabled = !esperando;

    const simBox = $("simulador-codi");
    if (simBox) {
      simBox.classList.toggle("oculto", !esperando);
      if (esperando && lote) {
        $("bank-monto").textContent = `${mxn(lote.monto_cobro)} MXN`;
        $("bank-concepto").textContent = `Tarjetitas · Lote #${lote.num_ref}`;
        $("bank-ref").textContent = `Saldo en tarjetas: ${mxn(lote.total)} (${lote.n} regalos)`;
        $("bank-estado-badge").textContent = (TXT.estados && TXT.estados[lote.estado]) || "Pendiente";
        const alertaCodi = $("sim-alerta-codi");
        if (lote.alerta) {
          alertaCodi.textContent = `Protección activa: ${lote.alerta}. No se emitió ninguna tarjeta.`;
          alertaCodi.classList.remove("oculto");
        } else {
          alertaCodi.classList.add("oculto");
        }
      }
    }

    const banner = $("banner-verificado");
    if (banner) {
      const mostrar = Boolean(lote && lote.estado === "emitido");
      banner.classList.toggle("oculto", !mostrar);
      if (mostrar && simMeta) {
        const dupBloq = Number(simMeta.duplicados_bloqueados || 0);
        $("proof-titulo").textContent = dupBloq > 0
          ? `✓ Lote #${lote.num_ref} completado · Idempotencia comprobada`
          : `✓ Lote #${lote.num_ref} completado`;
        $("proof-sub").textContent = dupBloq > 0
          ? `Se bloquearon ${dupBloq} webhook(s) repetido(s) conservando un único cobro y ${simMeta.tarjetas_lote} tarjetas distintas.`
          : `Contadores verificados del lote #${lote.num_ref} (${lote.emision_ms ? `${lote.emision_ms} ms` : "emisión completa"}).`;
        $("proof-cobros").textContent = String(simMeta.cobros_lote ?? 0);
        $("proof-tarjetas").textContent = String(simMeta.tarjetas_lote ?? 0);
        $("proof-duplicados").textContent = String(Math.max(0, Number(simMeta.tarjetas_lote || 0) - Number(lote.n || 0)));
      }
    }
  }

  /* ------------------------------------------------------------------------
     Vista previa lateral de entrega (WhatsApp / Correo / Tarjeta / CSV)
     ------------------------------------------------------------------------ */
  function renderVistaPreviaLateral() {
    const cont = $("aside-contenido");
    const labelEl = $("aside-selected-label");
    if (!cont || !loteActualDetalle) return;

    document.querySelectorAll("[data-aside-tab]").forEach((b) => {
      b.setAttribute("aria-selected", String(b.dataset.asideTab === tabAsideActual));
    });

    const lote = loteActualDetalle.lote;
    const tarjetas = loteActualDetalle.tarjetas || [];
    const t = tarjetas.find((x) => x.indice === tarjetaSeleccionadaIdx) || tarjetas[0];

    if (tabAsideActual === "csv") {
      if (labelEl) labelEl.textContent = `Lote #${lote.num_ref}`;
      const emitCount = tarjetas.filter((x) => x.estado === "emitida").length;
      const revCount = tarjetas.filter((x) => x.enlace_revocado).length;
      const claveCsv = `${lote.lote_id}:${lote.estado}:${emitCount}:${revCount}`;
      if (csvCache.clave !== claveCsv) {
        cont.innerHTML = `<p class="tt-hint">Cargando CSV enmascarado del servidor…</p>`;
        apiPanel(`/lotes/${lote.lote_id}/csv`).then((txt) => {
          csvCache = { clave: claveCsv, texto: txt };
          renderVistaPreviaLateral();
        }).catch((e) => {
          cont.innerHTML = `<p class="tt-hint" style="color:#8e0b21">${esc(e.message)}</p>`;
        });
        return;
      }
      cont.innerHTML = `
        <div class="tt-hint" style="margin:0">${esc(TXT.avisoCsv || "Códigos enmascarados por seguridad.")}</div>
        <pre class="tt-csv-pre">${esc(csvCache.texto)}</pre>
        <div class="tt-actions" style="margin-top:4px">
          <button id="btn-descargar-csv-aside" class="tt-btn sm" type="button">Descargar tarjetitas-${esc(lote.lote_id)}.csv</button>
        </div>`;
      $("btn-descargar-csv-aside").addEventListener("click", descargarCsvActual);
      return;
    }

    if (!t || t.estado !== "emitida" || !t.entrega || !t.entrega.lista) {
      if (labelEl) labelEl.textContent = "";
      cont.innerHTML = `<p class="tt-hint" style="margin:0">Cuando se emita el lote, selecciona una tarjeta para ver su mensaje de WhatsApp, correo o tarjeta móvil aquí.</p>`;
      return;
    }

    const e = t.entrega;
    if (labelEl) labelEl.textContent = `#${t.indice + 1} · ${t.nombre || "Destinatario"}`;

    if (e.enlace_revocado) {
      cont.innerHTML = `
        <div class="tt-banner critical">
          <div>
            <strong>Enlace revocado</strong><br>
            <span>${esc(TXT.avisoRevocar)}</span>
          </div>
        </div>`;
      return;
    }

    if (tabAsideActual === "wa") {
      const accionWa = ES_DEMO
        ? `<button id="btn-copiar-wa-aside" class="tt-btn sm wa" type="button">Copiar mensaje</button>`
        : `<a class="tt-btn sm wa" target="_blank" rel="noopener noreferrer" href="${esc(e.whatsapp)}">Abrir WhatsApp</a>
           <button id="btn-copiar-wa-aside" class="tt-btn sm" type="button">Copiar</button>
           ${t.whatsapp_enviado_en
             ? `<span class="tt-badge success">Enviado</span>`
             : `<button id="btn-marcar-env-aside" class="tt-btn sm" type="button">Marcar enviado</button>`}`;
      cont.innerHTML = `
        <div class="tt-wa-chat">
          <div class="tt-wa-header">
            <span>${esc(t.nombre || "Destinatario")}</span>
            <small>${esc(t.whatsapp || "WhatsApp asistido")}</small>
          </div>
          <div class="tt-wa-body">
            <div class="tt-wa-bubble">${esc(e.mensaje_whatsapp)}</div>
          </div>
        </div>
        <div class="tt-wa-meta">
          <span>Envío asistido · El código completo nunca viaja en el texto.</span>
          <span class="mono">${esc(e.enmascarado)}</span>
        </div>
        <div class="tt-actions" style="margin-top:4px">
          ${accionWa}
          <button id="btn-ir-tarjeta-aside" class="tt-btn sm" type="button">Ver regalo móvil</button>
        </div>`;

      $("btn-copiar-wa-aside").addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(e.mensaje_whatsapp);
          aviso("Mensaje de WhatsApp copiado (contiene enlace individual, sin código en claro).", "success");
        } catch (_err) {
          aviso("Selecciona el mensaje manualmente para copiarlo.", "warning");
        }
      });
      $("btn-ir-tarjeta-aside").addEventListener("click", () => {
        tabAsideActual = "tarjeta";
        renderVistaPreviaLateral();
      });
      if ($("btn-marcar-env-aside")) {
        $("btn-marcar-env-aside").addEventListener("click", async () => {
          try {
            await apiPanel(`/lotes/${lote.lote_id}/tarjetas/${t.indice}/enviado`, { method: "POST" });
            await abrirLote(lote.lote_id, false);
            aviso("Tarjeta marcada como enviada por WhatsApp.", "success");
          } catch (err) { aviso(err.message, "critical"); }
        });
      }
      return;
    }

    if (tabAsideActual === "correo") {
      const nombreTienda = (estadoServidor && estadoServidor.tienda && estadoServidor.tienda.nombre) || "Tu tienda";
      cont.innerHTML = `
        <div class="tt-mail-box">
          <div><strong>Para:</strong> ${esc(t.correo || "(sin correo capturado)")}</div>
          <div><strong>Asunto:</strong> Tu tarjeta de regalo de ${esc(nombreTienda)}</div>
          <div class="tt-mail-body">${esc(e.mensaje_whatsapp)}</div>
        </div>
        <div class="tt-actions" style="margin-top:4px">
          ${ES_DEMO
            ? `<button id="btn-copiar-mail-aside" class="tt-btn sm" type="button">Copiar texto del correo</button>`
            : `<a class="tt-btn sm" href="${esc(e.correo)}">Abrir en app de correo</a>`}
        </div>`;
      if ($("btn-copiar-mail-aside")) {
        $("btn-copiar-mail-aside").addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(e.mensaje_whatsapp);
            aviso("Texto de correo copiado.", "success");
          } catch (_err) { /* sin clipboard */ }
        });
      }
      return;
    }

    if (tabAsideActual === "tarjeta") {
      const src = e.url_tarjeta + (marcaVersion ? `?v=${marcaVersion}` : "");
      cont.innerHTML = `
        <div class="tt-phone-frame">
          <iframe id="iframe-regalo" title="Tarjeta móvil del destinatario" src="${esc(src)}"></iframe>
        </div>
        <div class="tt-actions" style="margin-top:4px;justify-content:space-between">
          <a id="link-abrir-regalo" class="tt-btn sm" target="_blank" rel="noopener noreferrer" href="${esc(e.url_tarjeta)}">Abrir pantalla completa</a>
          <button id="btn-revocar-aside" class="tt-btn sm danger" type="button">Revocar enlace</button>
        </div>
        <div class="tt-hint" style="margin:0">${esc(TXT.avisoRevocar)}</div>`;
      $("btn-revocar-aside").addEventListener("click", () => revocarTarjeta(lote.lote_id, t.indice));
    }
  }

  async function revocarTarjeta(loteId, indice) {
    try {
      const res = await apiPanel(`/lotes/${loteId}/tarjetas/${indice}/revocar`, { method: "POST" });
      aviso(res.aviso || TXT.avisoRevocar, "warning");
      csvCache = { clave: "", texto: "" };
      await abrirLote(loteId, false);
    } catch (e) {
      aviso(e.message, "critical");
    }
  }

  async function descargarCsvActual() {
    if (!loteAbierto) return;
    try {
      const l = loteActualDetalle && loteActualDetalle.lote;
      const tjs = (loteActualDetalle && loteActualDetalle.tarjetas) || [];
      const claveCsv = l
        ? `${l.lote_id}:${l.estado}:${tjs.filter((x) => x.estado === "emitida").length}:${tjs.filter((x) => x.enlace_revocado).length}`
        : loteAbierto;
      const csvTxt = csvCache.clave === claveCsv && csvCache.texto
        ? csvCache.texto
        : await apiPanel(`/lotes/${loteAbierto}/csv`);
      csvCache = { clave: claveCsv, texto: csvTxt };
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([csvTxt], { type: "text/csv;charset=utf-8" }));
      a.download = `tarjetitas-${loteAbierto}.csv`;
      a.click();
    } catch (e) { aviso(e.message, "critical"); }
  }

  /* ------------------------------------------------------------------------
     Detalle del lote (estado, acciones contextuales, tabla y panel lateral)
     ------------------------------------------------------------------------ */
  async function abrirLote(loteId, seguir = false) {
    loteAbierto = loteId;
    detenerSondeo();

    const pintar = async () => {
      const miSeq = ++seqDetalle;
      const r = await apiPanel(`/lotes/${loteId}`);
      if (miSeq !== seqDetalle) return;
      loteActualDetalle = r;
      const l = r.lote;
      const simMeta = r.sim_meta || null;

      $("detalle").classList.remove("oculto");
      const emitidasCount = r.tarjetas.filter((t) => t.estado === "emitida").length;
      const tiempoTxt = l.emision_ms ? ` · ${l.emision_ms} ms` : "";
      $("h-detalle").textContent = `Tarjetas del lote #${l.num_ref}`;
      $("detalle-sub").textContent = `${emitidasCount}/${l.n} tarjetas emitidas · Saldo ${mxn(l.total)} · Tarifa/CoDi ${mxn(l.monto_cobro)}${tiempoTxt}`;
      $("detalle-badge").innerHTML = badge(l.estado);

      const elAlerta = $("detalle-alerta");
      if (l.alerta) {
        elAlerta.textContent = l.alerta;
        elAlerta.classList.remove("oculto");
      } else {
        elAlerta.classList.add("oculto");
      }

      // Acciones contextuales: mostrar SOLO las que corresponden al estado actual
      const recuperable = ["fallo_parcial", "pagado", "emitiendo"].includes(l.estado);
      const esperandoPago = ["pendiente_pago", "cobro_incierto"].includes(l.estado);
      const emitido = l.estado === "emitido";
      $("btn-reintentar").classList.toggle("oculto", !recuperable);
      $("btn-conciliar").classList.toggle("oculto", !esperandoPago);
      $("btn-refrescar").classList.toggle("oculto", !(esperandoPago || l.estado === "emitiendo"));
      $("btn-repetir-campana").classList.toggle("oculto", !emitido);
      $("btn-csv").classList.toggle("oculto", !(emitido || l.estado === "fallo_parcial"));

      if (!ES_DEMO) {
        if ($("codi-real-estado")) $("codi-real-estado").classList.toggle("oculto", !esperandoPago);
        if ($("banner-verificado")) {
          $("banner-verificado").classList.toggle("oculto", !emitido);
          if (emitido) {
            $("proof-cobros").textContent = l.pagado ? "1" : "0";
            $("proof-tarjetas").textContent = String(emitidasCount);
          }
        }
      }

      actualizarEscenariosJurado(l, simMeta);
      renderConsolaBackend(simMeta);

      // Asegurar selección válida en la tabla
      const emitidasList = r.tarjetas.filter((t) => t.estado === "emitida");
      if (!r.tarjetas.some((t) => t.indice === tarjetaSeleccionadaIdx && t.estado === "emitida") && emitidasList.length) {
        tarjetaSeleccionadaIdx = emitidasList[0].indice;
      }

      $("tarjetas").innerHTML = r.tarjetas.map((t) => {
        const e = t.entrega || {};
        const seleccionada = t.indice === tarjetaSeleccionadaIdx && t.estado === "emitida";
        const para = [t.nombre, t.whatsapp, t.correo].filter(Boolean).map(esc).join("<br>") || "Sin destinatario";
        const refTxt = e.enmascarado || (t.ultimos ? `•••• ${t.ultimos}` : "Pendiente");
        let acciones = "";
        if (e.lista && e.enlace_revocado) {
          acciones = `<span class="tt-badge critical">Revocado</span>`;
        } else if (e.lista) {
          acciones = `
            <div class="tt-row-actions">
              <button type="button" class="tt-btn xs wa" data-sel-canal="wa" data-idx="${t.indice}">WhatsApp</button>
              <button type="button" class="tt-btn xs" data-sel-canal="tarjeta" data-idx="${t.indice}">Regalo</button>
              <button type="button" class="tt-btn xs danger" data-revocar-row="${t.indice}" title="Revocar enlace individual">Revocar</button>
            </div>`;
        }
        return `
          <tr class="clickable ${seleccionada ? "seleccionada" : ""}" data-row-idx="${t.indice}">
            <td>${t.indice + 1}</td>
            <td>${para}</td>
            <td class="tt-nowrap">
              <strong class="mono">${mxn(t.monto)}</strong><br>
              <small class="mono tt-nowrap" style="color:#616161">${esc(refTxt)}</small>
            </td>
            <td>
              ${badge(t.estado)}
              ${t.recuperada ? `<div style="font-size:11px;color:#0c5132;margin-top:2px">Recuperada sin duplicar</div>` : ""}
              ${t.error ? `<div style="font-size:11px;color:#8e0b21;margin-top:2px">${esc(t.error)}</div>` : ""}
            </td>
            <td>${acciones}</td>
          </tr>`;
      }).join("");

      $("tarjetas").querySelectorAll("[data-sel-canal]").forEach((btn) => {
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          tarjetaSeleccionadaIdx = Number(btn.dataset.idx);
          tabAsideActual = btn.dataset.selCanal;
          marcarFilaSeleccionada();
          renderVistaPreviaLateral();
        });
      });
      $("tarjetas").querySelectorAll("[data-revocar-row]").forEach((btn) => {
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          revocarTarjeta(l.lote_id, Number(btn.dataset.revocarRow));
        });
      });
      $("tarjetas").querySelectorAll("tr[data-row-idx]").forEach((tr) => {
        tr.addEventListener("click", () => {
          tarjetaSeleccionadaIdx = Number(tr.dataset.rowIdx);
          marcarFilaSeleccionada();
          renderVistaPreviaLateral();
        });
      });

      renderVistaPreviaLateral();
      await cargarLotes();

      if (["emitido", "fallo_parcial", "rechazado", "expirado", "revision_manual"].includes(l.estado)) {
        detenerSondeo();
      }
    };

    await pintar();
    if (seguir) {
      sondeoTimer = setInterval(() => {
        sondeoIntentos += 1;
        // 120 × 3s = 360s (6 min, alineado con la expiración oficial de CoDi push)
        if (sondeoIntentos > 120) {
          detenerSondeo();
          aviso("Se pausó la actualización automática tras 6 minutos; usa «Actualizar estado» o «Conciliar cobro».", "warning");
          return;
        }
        pintar().catch((e) => aviso(e.message, "critical"));
      }, 3000);
    }
  }

  function marcarFilaSeleccionada() {
    document.querySelectorAll("#tarjetas tr[data-row-idx]").forEach((tr) => {
      tr.classList.toggle("seleccionada", Number(tr.dataset.rowIdx) === tarjetaSeleccionadaIdx);
    });
  }

  /* ------------------------------------------------------------------------
     Presets rápidos (demo) y Repetir campaña
     ------------------------------------------------------------------------ */
  function cargarEjemplo(ej) {
    if (!ej) return;
    $("n").value = ej.n;
    $("total").value = ej.total;
    $("reparto").value = "iguales";
    $("caja-montos").classList.add("oculto");
    $("montos").value = "";
    $("destinatarios").value = ej.filas;
    $("telefono").value = ej.telefono;
    invalidarVistaPrevia();
    if (typeof renderPersonasDiseno === "function") renderPersonasDiseno();
    if (typeof renderDiseno === "function") renderDiseno();
    vistaPrevia();
  }

  function repetirCampana() {
    if (!loteActualDetalle || !loteActualDetalle.lote) return;
    const l = loteActualDetalle.lote;
    const montosPesos = (loteActualDetalle.tarjetas || []).map((t) => (t.monto / 100).toFixed(2));
    $("n").value = String(l.n);
    $("total").value = (l.total / 100).toFixed(2);
    $("reparto").value = "manual";
    $("caja-montos").classList.remove("oculto");
    $("montos").value = montosPesos.join(", ");
    $("destinatarios").value = "";
    $("telefono").value = ES_DEMO ? "8112345678" : "";
    invalidarVistaPrevia();
    $("resumen").classList.add("oculto");
    window.scrollTo({ top: 0, behavior: "smooth" });
    aviso("Campaña lista con importes editables. Destinatarios, enlaces y cobro se limpiaron por seguridad.", "info");
  }

  /* ------------------------------------------------------------------------
     Enlace de eventos
     ------------------------------------------------------------------------ */
  function enlazarEventos() {
    if ($("subtitulo-app") && TXT.subtitulo) $("subtitulo-app").textContent = TXT.subtitulo;
    if ($("hint-destinatarios") && ES_DEMO) $("hint-destinatarios").textContent = TXT.avisoDatosFicticios;

    if ($("btn-toggle-sidebar") && $("sh-sidebar")) {
      $("btn-toggle-sidebar").addEventListener("click", () => {
        const abierto = $("sh-sidebar").classList.toggle("abierto");
        $("btn-toggle-sidebar").setAttribute("aria-expanded", String(abierto));
      });
    }

    document.querySelectorAll("[data-aside-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        tabAsideActual = btn.dataset.asideTab;
        renderVistaPreviaLateral();
      });
    });

    if ($("btn-ejemplo-3")) $("btn-ejemplo-3").addEventListener("click", () => cargarEjemplo(TXT.ejemploTresRegalos));
    if ($("btn-ejemplo-900")) $("btn-ejemplo-900").addEventListener("click", () => cargarEjemplo(TXT.ejemploNovecientos));
    if ($("btn-crear-propio")) {
      $("btn-crear-propio").addEventListener("click", () => {
        $("destinatarios").value = "";
        $("n").value = "3";
        $("total").value = "100";
        $("reparto").value = "iguales";
        $("caja-montos").classList.add("oculto");
        $("resumen").classList.add("oculto");
        invalidarVistaPrevia();
        $("destinatarios").focus();
        aviso("Pega tus filas desde Excel o Google Sheets y revisa el reparto.", "info");
      });
    }

    $("reparto").addEventListener("change", () => {
      $("caja-montos").classList.toggle("oculto", $("reparto").value !== "manual");
      invalidarVistaPrevia();
    });

    ["n", "total", "montos", "destinatarios", "telefono"].forEach((id) => {
      $(id).addEventListener("input", () => {
        invalidarVistaPrevia();
        if (id === "destinatarios") {
          const parsed = parsearFilasPegadas($("destinatarios").value);
          mostrarErroresFilas(parsed.errores);
          if (parsed.filas.length > 0 && parsed.filas.length <= 100) {
            $("n").value = String(parsed.filas.length);
            if (parsed.montosDetectados.length === parsed.filas.length) {
              $("reparto").value = "manual";
              $("caja-montos").classList.remove("oculto");
              $("montos").value = parsed.montosDetectados.join(", ");
              const suma = parsed.montosDetectados.reduce((acc, v) => acc + Math.round(Number(v) * 100), 0);
              $("total").value = (suma / 100).toFixed(2);
            }
          }
        }
        if (typeof renderPersonasDiseno === "function") renderPersonasDiseno();
        if (typeof renderDiseno === "function") renderDiseno();
      });
    });

    $("btn-previa").addEventListener("click", vistaPrevia);
    $("btn-cobrar").addEventListener("click", cobrar);
    $("btn-refrescar").addEventListener("click", () => loteAbierto && abrirLote(loteAbierto, false).catch((e) => aviso(e.message, "critical")));
    $("btn-repetir-campana").addEventListener("click", repetirCampana);
    $("btn-csv").addEventListener("click", () => {
      tabAsideActual = "csv";
      renderVistaPreviaLateral();
    });

    $("btn-reintentar").addEventListener("click", async () => {
      $("btn-reintentar").disabled = true;
      aviso("Solicitando recuperación únicamente para las tarjetas pendientes (sin volver a cobrar)…", "info");
      try {
        csvCache = { clave: "", texto: "" };
        await apiPanel(`/lotes/${loteAbierto}/reintentar`, { method: "POST" });
        await abrirLote(loteAbierto, !ES_DEMO);
        const estAct = loteActualDetalle && loteActualDetalle.lote && loteActualDetalle.lote.estado;
        if (estAct === "emitido") {
          aviso("Recuperación completada: todas las tarjetas emitidas con el mismo cobro CoDi.", "success");
        } else {
          aviso("Recuperación solicitada; siguiendo el estado de las tarjetas pendientes.", "info");
        }
      } catch (e) {
        aviso(e.message, "critical");
      } finally {
        $("btn-reintentar").disabled = false;
      }
    });

    $("btn-conciliar").addEventListener("click", async () => {
      try {
        const res = await apiPanel(`/lotes/${loteAbierto}/conciliar`, { method: "POST" });
        await abrirLote(loteAbierto, false);
        aviso(`Conciliación completada: ${res.resultado} (${res.estado}).`, "info");
      } catch (e) { aviso(e.message, "critical"); }
    });

    // Editor de marca/diseño (compartido): marca guardada, este lote y borrador separados.
    initDisenoEditor();

    // Controles EXCLUSIVOS de /demo
    if (ES_DEMO) {
      if ($("chk-fallo-demo")) {
        $("chk-fallo-demo").addEventListener("change", () => {
          $("lbl-fallo-demo").classList.toggle("activo", $("chk-fallo-demo").checked);
        });
      }

      const ejecutarRechazo = async () => {
        if (!loteAbierto) return;
        try {
          await apiSim(`/rechazar/${loteAbierto}`, { method: "POST" });
          await abrirLote(loteAbierto, false);
          aviso("Solicitud CoDi rechazada en el banco simulado. 0 tarjetas emitidas y cupo liberado.", "warning");
        } catch (e) { aviso(e.message, "critical"); }
      };

      const ejecutarMontoIncorrecto = async () => {
        if (!loteAbierto) return;
        try {
          const r = await apiSim(`/monto-incorrecto/${loteAbierto}`, { method: "POST" });
          await abrirLote(loteAbierto, false);
          aviso(
            `Webhook rechazado (${r.resultado}): llegaron ${mxn(r.monto_recibido)} y se esperaban ${mxn(r.monto_esperado)}. No se emitió ninguna tarjeta.`,
            "critical",
          );
        } catch (e) { aviso(e.message, "critical"); }
      };

      $("btn-sim-aprobar").addEventListener("click", async () => {
        $("btn-sim-aprobar").disabled = true;
        try {
          const r = await apiSim(`/aprobar/${loteAbierto}`, { method: "POST" });
          await abrirLote(loteAbierto, false);
          if (r.estado === "fallo_parcial") {
            aviso("Pago verificado. La 2ª tarjeta falló intencionalmente (2/3). Pulsa «Recuperar tarjeta pendiente» para cerrar en 3/3 con el mismo pago.", "warning");
          } else {
            aviso("Pago verificado con Standard Webhooks y tarjetas emitidas en Shopify.", "success");
          }
        } catch (e) {
          aviso(e.message, "critical");
        } finally {
          $("btn-sim-aprobar").disabled = false;
        }
      });

      $("btn-sim-rechazar").addEventListener("click", ejecutarRechazo);
      if ($("btn-sim-rechazar-esc")) $("btn-sim-rechazar-esc").addEventListener("click", ejecutarRechazo);
      if ($("btn-sim-monto-malo")) $("btn-sim-monto-malo").addEventListener("click", ejecutarMontoIncorrecto);
      if ($("btn-sim-monto-malo-inline")) $("btn-sim-monto-malo-inline").addEventListener("click", ejecutarMontoIncorrecto);

      $("btn-sim-repetir-wh").addEventListener("click", async () => {
        if (!loteAbierto) return;
        try {
          const r = await apiSim(`/repetir-webhook/${loteAbierto}`, { method: "POST" });
          await abrirLote(loteAbierto, false);
          const sm = r.sim_meta || {};
          aviso(
            `Webhook repetido → resultado «${r.resultado}». Se conservan ${sm.cobros_lote ?? r.cobros_procesados} cobro CoDi y ${sm.tarjetas_lote ?? r.tarjetas_shopify} tarjetas distintas (0 duplicados).`,
            "success",
          );
        } catch (e) { aviso(e.message, "critical"); }
      });

      $("btn-reiniciar-demo").addEventListener("click", async () => {
        try {
          await apiSim("/reiniciar", { method: "POST" });
          sessionStorage.removeItem(STORAGE_KEY);
          sessionStorage.removeItem(STORAGE_IDEM_KEY);
          try { localStorage.removeItem(DISENO_STORAGE_KEY); } catch (_e) { /* sin storage */ }
          try { localStorage.removeItem(MARCA_LOGO_DEMO_KEY); } catch (_e) { /* sin storage */ }
          try { sessionStorage.removeItem(claveBienvenidaPospuesta()); } catch (_e) { /* sin storage */ }
          bienvenidaLogo = null; bienvenidaBase = "clara";
          if ($("bienvenida-msg")) $("bienvenida-msg").textContent = "";
          logoImg = null; fondoImg = null; logoActivoId = null; fondoActivoId = null;
          paletaExtraidaLogo = null; revelarEjemplo = false;
          loteAbierto = null;
          loteActualDetalle = null;
          csvCache = { clave: "", texto: "" };
          $("detalle").classList.add("oculto");
          $("simulador-codi").classList.add("oculto");
          $("banner-verificado").classList.add("oculto");
          $("panel-backend").classList.add("oculto");
          $("resumen").classList.add("oculto");
          $("destinatarios").value = "";
          if ($("btn-sim-repetir-wh")) $("btn-sim-repetir-wh").disabled = true;
          if ($("btn-sim-rechazar-esc")) $("btn-sim-rechazar-esc").disabled = true;
          if ($("btn-sim-monto-malo")) $("btn-sim-monto-malo").disabled = true;
          if ($("chk-fallo-demo")) {
            $("chk-fallo-demo").checked = false;
            $("lbl-fallo-demo").classList.remove("activo");
          }
          invalidarVistaPrevia();
          await cargarEstado();
          await cargarLotes();
          aviso("Sesión de demostración reiniciada.", "info");
        } catch (e) { aviso(e.message, "critical"); }
      });
    }
  }

  async function iniciar() {
    enlazarEventos();
    initBienvenidaLogo();
    try {
      await cargarEstado();
      await cargarLotes();
      const guardado = sessionStorage.getItem(STORAGE_KEY);
      if (guardado) {
        await abrirLote(guardado, false).catch(() => sessionStorage.removeItem(STORAGE_KEY));
        const est = loteActualDetalle && loteActualDetalle.lote && loteActualDetalle.lote.estado;
        if (!ES_DEMO && ["pendiente_pago", "cobro_incierto", "pagado", "emitiendo"].includes(est)) {
          await abrirLote(guardado, true);
        }
      }
    } catch (e) {
      aviso(e.message, "critical");
    }
  }

  iniciar();
})();
