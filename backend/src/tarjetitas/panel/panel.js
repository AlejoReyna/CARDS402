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
  function aplicarPreviewMarca(nombre, color) {
    const limpioNombre = (nombre || "").trim() || (ES_DEMO ? "Café Nube" : "Tu tienda");
    const limpioColor = /^#[0-9A-Fa-f]{6}$/.test(color || "") ? color : "#C84B31";
    document.documentElement.style.setProperty("--tt-merchant", limpioColor);
    if ($("marca-preview-nombre")) $("marca-preview-nombre").textContent = limpioNombre;
    if ($("marca-preview-tienda")) $("marca-preview-tienda").textContent = limpioNombre;
    if ($("topbar-store-name")) $("topbar-store-name").textContent = limpioNombre;
    if ($("topbar-store-avatar")) $("topbar-store-avatar").textContent = iniciales(limpioNombre);
    document.querySelectorAll("[data-swatch]").forEach((el) => {
      el.classList.toggle("activo", el.dataset.swatch.toLowerCase() === limpioColor.toLowerCase());
    });
  }

  async function cargarEstado() {
    estadoServidor = await apiPanel("/estado");
    const t = estadoServidor.tienda || {};
    const nombre = t.nombre || (ES_DEMO ? "Café Nube" : t.tienda || "Tu tienda");
    const color = t.color || "#C84B31";
    if ($("marca-nombre")) $("marca-nombre").value = nombre;
    if ($("marca-color")) $("marca-color").value = color;
    if ($("marca-logo") && !ES_DEMO) $("marca-logo").value = t.logo_url || "";
    aplicarPreviewMarca(nombre, color);

    if ($("entorno-badge") && !ES_DEMO) {
      $("entorno-badge").textContent = estadoServidor.staging_solo_lectura
        ? "Staging · Solo lectura"
        : `Regalar · Push CoDi · ${estadoServidor.entorno}`;
    }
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
    if ($("titulo-app") && TXT.marca) $("titulo-app").textContent = TXT.marca;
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

    // Personalización de marca en vivo
    if ($("marca-nombre")) {
      $("marca-nombre").addEventListener("input", () => aplicarPreviewMarca($("marca-nombre").value, $("marca-color").value));
    }
    if ($("marca-color")) {
      $("marca-color").addEventListener("input", () => aplicarPreviewMarca($("marca-nombre").value, $("marca-color").value));
    }
    document.querySelectorAll("[data-swatch]").forEach((sw) => {
      sw.addEventListener("click", () => {
        $("marca-color").value = sw.dataset.swatch;
        aplicarPreviewMarca($("marca-nombre").value, sw.dataset.swatch);
      });
    });
    if ($("btn-marca")) {
      $("btn-marca").addEventListener("click", async () => {
        try {
          const body = {
            nombre: $("marca-nombre").value,
            color: $("marca-color").value,
            logo_url: ES_DEMO ? "" : ($("marca-logo") ? $("marca-logo").value.trim() : ""),
          };
          const res = await apiPanel("/marca", { method: "POST", body: JSON.stringify(body) });
          if (estadoServidor && res.tienda) estadoServidor.tienda = res.tienda;
          marcaVersion += 1;
          aplicarPreviewMarca(body.nombre, body.color);
          if (loteAbierto) await abrirLote(loteAbierto, false);
          aviso("Marca guardada y aplicada a las tarjetas del comercio.", "success");
        } catch (e) { aviso(e.message, "critical"); }
      });
    }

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
