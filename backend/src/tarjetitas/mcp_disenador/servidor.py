"""Herramientas MCP del diseñador (solo presentación)."""
from __future__ import annotations

import base64
import copy
import re

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from .. import diseno as dmod
from ..activos import ActivoInvalido, validar_activo
from .almacen import TiendaNoAutorizada, obtener_almacen
from .imagen import obtener_proveedor, recodificar_fondo, rechazar_prompt_inseguro
from .paleta import paleta_desde_base64, paleta_desde_bytes
from .destinatarios_texto import parsear_destinatarios_texto
from .operacion import (
    autorizar_cobro_codi,
    consultar_panel,
    consultar_regalo,
    cotizar_regalo,
    exportar_entregas_csv,
    listar_regalos,
)
from .previa import generar_png_previa

_HERRAMIENTAS_PERMITIDAS = frozenset({
    "opciones_diseno",
    "validar_diseno",
    "proponer_diseno",
    "paleta_desde_imagen",
    "vista_previa",
    "generar_fondo",
    "guardar_borrador",
    "consultar_panel",
    "parsear_destinatarios",
    "cotizar_regalo",
    "autorizar_cobro_codi",
    "listar_regalos",
    "consultar_regalo",
    "exportar_entregas_csv",
})

_NAVIDEÑA = re.compile(r"navid|fiesta|invierno|diciembre|nochebuena", re.I)
_CALIDA = re.compile(r"c[aá]lida|caf[eé]|acogedor|hogar", re.I)
_ELEGANTE = re.compile(r"elegante|premium|formal|minimal", re.I)


def _reporte_contraste(dis: dict) -> dict:
    base = dis["paleta"][0]
    tinta = dmod.color_texto_para(base)
    ratio = round(dmod.contraste(base, tinta), 2)
    return {
        "color_base": base,
        "tinta": tinta,
        "ratio": ratio,
        "cumple_wcag_aa": ratio >= 4.5,
    }


def _ajustes_diseno(crudo: dict, normalizado: dict) -> list[str]:
    notas: list[str] = []
    for clave in ("nombre_visible", "plantilla", "tipografia", "dedicatoria"):
        if clave in crudo and str(crudo.get(clave) or "") != str(normalizado.get(clave) or ""):
            notas.append(f"Se ajustó «{clave}» para cumplir límites y texto seguro.")
    if "paleta" in crudo:
        ant = [str(c).upper() for c in (crudo.get("paleta") or [])]
        nue = normalizado.get("paleta") or []
        if ant != nue:
            notas.append("Se normalizaron colores de la paleta a formato #RRGGBB.")
    return notas


def _variantes_desde_brief(descripcion: str, base: dict) -> list[dict]:
    """Variantes deterministas (1–3) sin llamar a ningún LLM."""
    texto = dmod.limpiar_texto_visible(descripcion, 200)
    variantes: list[dict] = []
    marca = base.get("nombre_visible") or "Tu tienda"

    if _NAVIDEÑA.search(texto):
        variantes.append({
            **copy.deepcopy(base),
            "plantilla": "fiesta",
            "tipografia": "elegante",
            "paleta": list(dmod.PALETAS["bosque"]),
            "dedicatoria": dmod.limpiar_texto_visible("¡Felices fiestas!", dmod.MAX_DEDICATORIA),
        })
        variantes.append({
            **copy.deepcopy(base),
            "plantilla": "sello",
            "tipografia": "editorial",
            "paleta": list(dmod.PALETAS["noche"]),
            "dedicatoria": "",
        })
    elif _CALIDA.search(texto):
        variantes.append({
            **copy.deepcopy(base),
            "plantilla": "jardin",
            "tipografia": "elegante",
            "paleta": list(dmod.PALETAS["arena"]),
            "nombre_visible": marca,
        })
        variantes.append({
            **copy.deepcopy(base),
            "plantilla": "orbita",
            "paleta": list(dmod.PALETAS["ciruela"]),
        })
    elif _ELEGANTE.search(texto):
        variantes.append({
            **copy.deepcopy(base),
            "plantilla": "sello",
            "tipografia": "editorial",
            "paleta": list(dmod.PALETAS["ciruela"]),
        })
    if not variantes:
        variantes.append({**copy.deepcopy(base), "plantilla": "orbita", "tipografia": "moderna"})
        variantes.append({**copy.deepcopy(base), "plantilla": "jardin", "paleta": list(dmod.PALETAS["petalo"])})
    return variantes[:3]


def crear_servidor() -> MCPServer:
    mcp = MCPServer(
        "tarjetitas-disenador",
        instructions=(
            "Tarjetitas CARDS402: diseño y flujo de regalo en lote como la app Shopify embebida. "
            "Diseño: opciones_diseno → proponer_diseno/validar_diseno → guardar_borrador → el comercio recarga la app. "
            "Operación: consultar_panel → parsear_destinatarios (pega CSV/TSV, no subas archivo) → "
            "cotizar_regalo (obligatorio antes del cobro) → autorizar_cobro_codi con cotizacion_token e idempotency_key. "
            "Tras emisión: consultar_regalo (enlaces y mensajes) y exportar_entregas_csv. "
            "Si cobro sin celular y qr_habilitado, devuelve qr_svg y qr_string para CoDi. "
            "vista_previa PNG requiere Playwright (local); en AWS usa cotizar_regalo + urls_activos. "
            "El pago CoDi vía pey fondea exactamente el saldo de las tarjetas, con 0% de comisión."
        ),
    )

    @mcp.tool(name="opciones_diseno")
    def opciones_diseno() -> dict:
        """Plantillas, tipografías, paletas con hex, bases de logo y límites cerrados."""
        return {
            "plantillas": list(dmod.PLANTILLAS),
            "tipografias": list(dmod.TIPOGRAFIAS),
            "bases_logo": list(dmod.BASES_LOGO),
            "paletas": {k: list(v) for k, v in dmod.PALETAS.items()},
            "limites": {
                "max_nombre_visible": dmod.MAX_NOMBRE_VISIBLE,
                "max_dedicatoria": dmod.MAX_DEDICATORIA,
                "max_activo_bytes": dmod.MAX_ACTIVO_BYTES,
                "max_activo_pixeles": dmod.MAX_ACTIVO_PIXELES,
                "formatos_activo": ["image/png", "image/jpeg", "image/webp"],
                "contraste_minimo": 4.5,
            },
            "tienda_demo": __import__("tarjetitas.servidor_local", fromlist=["DEMO_TIENDA"]).DEMO_TIENDA,
        }

    @mcp.tool(name="validar_diseno")
    def validar_diseno(diseno: dict, tienda: str) -> dict:
        """Normaliza un diseño o devuelve errores en español y reporte de contraste."""
        almacen = obtener_almacen()
        try:
            t = almacen.verificar_tienda(tienda)
        except TiendaNoAutorizada as exc:
            raise ToolError(str(exc)) from exc
        base = almacen.marca_guardada(t)
        try:
            normalizado = dmod.normalizar_diseno(diseno, base=base)
            normalizado = dmod.referencias_activos_validas(normalizado, almacen.repo, t)
        except ValueError as exc:
            return {"ok": False, "errores": [str(exc)]}
        return {
            "ok": True,
            "diseno": normalizado,
            "ajustes": _ajustes_diseno(diseno if isinstance(diseno, dict) else {}, normalizado),
            "contraste": _reporte_contraste(normalizado),
        }

    @mcp.tool(name="proponer_diseno")
    def proponer_diseno(
        tienda: str,
        descripcion: str,
        propuestas: list[dict] | None = None,
    ) -> dict:
        """Valida propuestas del LLM cliente (1–3) o arma variantes deterministas del brief."""
        almacen = obtener_almacen()
        try:
            t = almacen.verificar_tienda(tienda)
        except TiendaNoAutorizada as exc:
            raise ToolError(str(exc)) from exc
        base = almacen.marca_guardada(t)
        crudas = propuestas if propuestas else _variantes_desde_brief(descripcion, base)
        if len(crudas) > 3:
            raise ToolError("Envía como máximo tres variantes de diseño.")
        salida = []
        for cruda in crudas[:3]:
            if not isinstance(cruda, dict):
                raise ToolError("Cada propuesta debe ser un objeto JSON de diseño.")
            entrada = cruda.get("diseno") if "diseno" in cruda and isinstance(cruda.get("diseno"), dict) else cruda
            try:
                norm = dmod.normalizar_diseno(entrada, base=base)
                norm = dmod.referencias_activos_validas(norm, almacen.repo, t)
            except ValueError as exc:
                salida.append({"valido": False, "errores": [str(exc)]})
                continue
            salida.append({
                "valido": True,
                "diseno": norm,
                "ajustes": _ajustes_diseno(entrada, norm),
                "contraste": _reporte_contraste(norm),
            })
        validas = [v for v in salida if v.get("valido")]
        if not validas:
            raise ToolError("Ninguna variante pasó la validación; revisa plantilla, tipografía y paleta.")
        return {
            "descripcion": dmod.limpiar_texto_visible(descripcion, 200),
            "variantes": salida,
            "nota": "El servidor no invocó ningún LLM; solo validó y normalizó las propuestas.",
        }

    @mcp.tool(name="paleta_desde_imagen")
    def paleta_desde_imagen(
        tienda: str,
        activo_id: str | None = None,
        imagen_base64: str | None = None,
    ) -> dict:
        """Extrae tres colores hex y base de logo sugerida (como «Extraer paleta del logo»)."""
        if bool(activo_id) == bool(imagen_base64):
            raise ToolError("Indica solo activo_id o solo imagen_base64.")
        almacen = obtener_almacen()
        try:
            t = almacen.verificar_tienda(tienda)
        except TiendaNoAutorizada as exc:
            raise ToolError(str(exc)) from exc
        try:
            if activo_id:
                act = almacen.activo_de_tienda(t, activo_id.strip().lower())
                if not act or act.get("tipo") not in ("logo", "fondo"):
                    raise ToolError("El activo no existe o no pertenece a esta tienda.")
                raw = act.get("binario") or b""
                if isinstance(raw, str):
                    raw = base64.b64decode(raw)
                extraida = paleta_desde_bytes(raw)
            else:
                extraida = paleta_desde_base64(imagen_base64 or "")
        except ActivoInvalido as exc:
            raise ToolError(str(exc)) from exc
        return {
            "paleta": extraida["paleta"],
            "base_logo_sugerida": extraida["base_logo"],
            "contraste_sobre_base": _reporte_contraste({"paleta": extraida["paleta"]}),
        }

    @mcp.tool(name="vista_previa")
    def vista_previa(
        diseno: dict,
        tienda: str | None = None,
        nombre_destinatario: str | None = None,
        importe_centavos: int | None = None,
    ) -> dict:
        """PNG del renderizador del panel con marca VISTA PREVIA y código •••• EJEM."""
        import os

        from ..servidor_local import DEMO_TIENDA

        if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") and os.environ.get("TARJETITAS_MCP_VISTA_PREVIA", "0") != "1":
            raise ToolError(
                "vista_previa no está habilitada en el MCP desplegado (sin Chromium). "
                "Usa el panel, make mcp-disenador local, o habilita contenedor con Playwright."
            )
        almacen = obtener_almacen()
        t = almacen.verificar_tienda(tienda or DEMO_TIENDA)
        try:
            png = generar_png_previa(
                diseno,
                almacen=almacen,
                tienda=t,
                nombre_destinatario=nombre_destinatario,
                importe_centavos=importe_centavos,
            )
        except Exception as exc:  # noqa: BLE001
            raise ToolError(f"No se pudo generar la vista previa: {exc}") from exc
        return {
            "formato": "image/png",
            "ancho_canvas": 1200,
            "alto_canvas": 750,
            "aviso": "VISTA PREVIA · •••• EJEM · Sin código real",
            "imagen_base64": base64.b64encode(png).decode("ascii"),
        }

    @mcp.tool(name="generar_fondo")
    def generar_fondo(tienda: str, prompt: str, estilo: str | None = None) -> dict:
        """Genera fondo con IA (solo si TARJETITAS_MCP_IMAGEN=1) y guarda activo tipo fondo."""
        import os

        if os.environ.get("TARJETITAS_MCP_IMAGEN", "").strip() != "1":
            raise ToolError("La generación de imágenes está deshabilitada (TARJETITAS_MCP_IMAGEN≠1).")
        almacen = obtener_almacen()
        try:
            t = almacen.verificar_tienda(tienda)
        except TiendaNoAutorizada as exc:
            raise ToolError(str(exc)) from exc
        texto = dmod.limpiar_texto_visible(prompt, 300)
        if estilo:
            texto = f"{texto} ({dmod.limpiar_texto_visible(estilo, 80)})"
        try:
            rechazar_prompt_inseguro(texto)
            proveedor = obtener_proveedor()
            raw = proveedor.generar(texto, 1600, 1000)
            png, mime = recodificar_fondo(raw)
            meta = validar_activo(base64.b64encode(png).decode("ascii"), "fondo")
        except ActivoInvalido as exc:
            raise ToolError(str(exc)) from exc
        activo_id = almacen.guardar_activo_fondo(t, png, mime, meta["ancho"], meta["alto"])
        return {
            "activo_id": activo_id,
            "tipo": "fondo",
            "bytes": len(png),
            "nota": "Imagen validada y almacenada solo para esta tienda.",
        }

    @mcp.tool(name="guardar_borrador")
    def guardar_borrador(tienda: str, diseno: dict, titulo: str = "", origen: str = "") -> dict:
        """Guarda solo el borrador «Diseño de este lote»; no modifica la marca ni lotes emitidos."""
        almacen = obtener_almacen()
        try:
            t = almacen.verificar_tienda(tienda)
        except TiendaNoAutorizada as exc:
            raise ToolError(str(exc)) from exc
        base = almacen.marca_guardada(t)
        try:
            normalizado = dmod.normalizar_diseno(diseno, base=base)
            normalizado = dmod.referencias_activos_validas(normalizado, almacen.repo, t)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        meta = {}
        if titulo:
            meta["titulo"] = titulo
        if origen:
            meta["origen"] = origen
        guardado = almacen.guardar_borrador_lote(t, normalizado, meta or None)
        return {
            "ok": True,
            "borrador": guardado,
            "marca_version": int((almacen.repo.tienda(t) or {}).get("marca_version") or 0),
            "nota": "Marca guardada y lotes existentes no se modificaron.",
        }

    @mcp.tool(name="consultar_panel")
    def consultar_panel_tool(tienda: str) -> dict:
        """Estado del comercio: topes, comisión (0%), QR CoDi, borrador MCP y si staging es solo lectura."""
        return consultar_panel(tienda)

    @mcp.tool(name="parsear_destinatarios")
    def parsear_destinatarios_tool(texto: str) -> dict:
        """Valida filas pegadas (nombre, WhatsApp, correo opcional, importe opcional). Para ChatGPT: pega el CSV como texto."""
        return parsear_destinatarios_texto(texto)

    @mcp.tool(name="cotizar_regalo")
    def cotizar_regalo_tool(
        tienda: str,
        n: int,
        total: str,
        reparto: str = "iguales",
        montos: list[str] | None = None,
        destinatarios: list[dict] | None = None,
        texto_destinatarios: str | None = None,
        diseno: dict | None = None,
        telefono_pago: str = "",
    ) -> dict:
        """Calcula reparto, saldo/cargo CoDi con 0% de comisión y cotizacion_token (equivale a «Ver reparto y tarifa» del panel)."""
        return cotizar_regalo(
            tienda,
            n=n,
            total=total,
            reparto=reparto,
            montos=montos,
            destinatarios=destinatarios,
            texto_destinatarios=texto_destinatarios,
            diseno=diseno,
            telefono_pago=telefono_pago,
        )

    @mcp.tool(name="autorizar_cobro_codi")
    def autorizar_cobro_codi_tool(
        tienda: str,
        n: int,
        total: str,
        cotizacion_token: str,
        idempotency_key: str,
        reparto: str = "iguales",
        montos: list[str] | None = None,
        destinatarios: list[dict] | None = None,
        texto_destinatarios: str | None = None,
        diseno: dict | None = None,
        telefono_pago: str = "",
    ) -> dict:
        """Crea el regalo y solicita el único push o QR CoDi por el saldo total de las tarjetas (0% comisión). Exige cotizar_regalo antes."""
        return autorizar_cobro_codi(
            tienda,
            n=n,
            total=total,
            cotizacion_token=cotizacion_token,
            idempotency_key=idempotency_key,
            reparto=reparto,
            montos=montos,
            destinatarios=destinatarios,
            texto_destinatarios=texto_destinatarios,
            diseno=diseno,
            telefono_pago=telefono_pago,
        )

    @mcp.tool(name="listar_regalos")
    def listar_regalos_tool(tienda: str) -> dict:
        """Lista regalos (lotes) del comercio con estados y referencias."""
        return listar_regalos(tienda)

    @mcp.tool(name="consultar_regalo")
    def consultar_regalo_tool(tienda: str, regalo_id: str) -> dict:
        """Detalle de un regalo emitido: tarjetas, enlaces /t/..., mensajes para entrega asistida y QR pendiente si aplica."""
        return consultar_regalo(tienda, regalo_id)

    @mcp.tool(name="exportar_entregas_csv")
    def exportar_entregas_csv_tool(tienda: str, regalo_id: str) -> dict:
        """Devuelve el CSV de entregas en texto (sin adjunto). Códigos enmascarados por defecto."""
        return exportar_entregas_csv(tienda, regalo_id)

    # Garantía de superficie mínima en pruebas
    mcp._herramientas_permitidas = _HERRAMIENTAS_PERMITIDAS  # type: ignore[attr-defined]
    return mcp


def listar_herramientas_registradas(servidor: MCPServer) -> list[str]:
    return sorted(t.name for t in servidor._tool_manager.list_tools())  # noqa: SLF001


def herramienta(servidor: MCPServer, nombre: str):
    """Acceso de pruebas al callable registrado."""
    tool = servidor._tool_manager.get_tool(nombre)  # noqa: SLF001
    if not tool:
        raise KeyError(nombre)
    return tool.fn