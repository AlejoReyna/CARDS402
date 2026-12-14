/* ==========================================================================
   Tarjetitas · Textos editables de interfaz (separados de la lógica)
   ========================================================================== */
window.TARJETITAS_TEXTOS = {
  producto: "CARDS402",
  marca: "Tarjetitas",
  subtitulo: "Emite tarjetas de regalo de Shopify en lote con un solo pago CoDi.",
  bannerDemo: "Simulación · Sin cobros ni saldo real",
  bannerDemoDetalle: "Lógica real de reparto, webhooks Standard Webhooks y recuperación con adaptadores simulados.",
  avisoDatosFicticios: "Usa solo nombres y números ficticios en esta demostración pública; los datos viven solo en tu sesión.",
  avisoRevocar: "Revocar el enlace impide abrir la liga de nuevo, pero no cancela una tarjeta cuyo código ya haya sido revelado.",
  avisoCsv: "El CSV enmascara los códigos completos por seguridad; maneja los enlaces individuales con cuidado.",
  estados: {
    pendiente_pago: "Esperando CoDi",
    cobro_incierto: "Cobro por conciliar",
    rechazado: "Rechazado",
    expirado: "Expirado",
    pagado: "Pagado",
    emitiendo: "Emitiendo",
    emitido: "Emitido",
    fallo_parcial: "Faltan tarjetas",
    revision_manual: "Revisión manual",
    pendiente: "Pendiente",
    emitida: "Emitida",
    fallo: "Falló",
  },
  tonos: {
    emitido: "success",
    emitida: "success",
    fallo_parcial: "critical",
    fallo: "critical",
    revision_manual: "critical",
    rechazado: "critical",
    pendiente_pago: "warning",
    cobro_incierto: "warning",
    pagado: "info",
    emitiendo: "info",
  },
  ejemploTresRegalos: {
    n: "3",
    total: "100",
    telefono: "8112345678",
    filas: [
      "Sofía Hernández, 8112345678, sofia@ejemplo.mx",
      "Diego Morales, 5587654321, diego@ejemplo.mx",
      "Valeria Cruz, 3311223344, valeria@ejemplo.mx",
    ].join("\n"),
  },
  ejemploNovecientos: {
    n: "3",
    total: "900",
    telefono: "8112345678",
    filas: [
      "Sofía Hernández, 8112345678, sofia@ejemplo.mx",
      "Diego Morales, 5587654321, diego@ejemplo.mx",
      "Valeria Cruz, 3311223344, valeria@ejemplo.mx",
    ].join("\n"),
  },
};
