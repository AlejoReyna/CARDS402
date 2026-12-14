"""Fase marca: diseño versionado por tienda, snapshot inmutable por lote, activos.

Sin red, sin AWS real: moto + adaptadores falsos del conftest.
"""
from __future__ import annotations

import base64
import json
import struct
import time
import zlib

import pytest

from tarjetitas import diseno as dismod
from tarjetitas.activos import ActivoInvalido, validar_activo
from tarjetitas.codigos import token_enlace
from tarjetitas.entrega import mensaje_whatsapp
from tarjetitas.handlers import tarjeta as h_tarjeta
from conftest import TIENDA, evento_http
from test_flujo import api, emitir_pendientes, pago, webhook


def _png(ancho: int, alto: int, rgb=(200, 30, 30)) -> bytes:
    def chunk(tipo: bytes, datos: bytes) -> bytes:
        cuerpo = tipo + datos
        return struct.pack(">I", len(datos)) + cuerpo + struct.pack(">I", zlib.crc32(cuerpo) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", ancho, alto, 8, 2, 0, 0, 0)
    fila = b"\x00" + bytes(rgb) * ancho
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(fila * alto)) + chunk(b"IEND", b"")


def _diseno(**cambios) -> dict:
    d = {
        "version": 1,
        "nombre_visible": "Café Nube",
        "plantilla": "fiesta",
        "tipografia": "editorial",
        "paleta": ["#063E38", "#387962", "#DCF497"],
        "logo": {"presente": False, "activo_id": None, "base": "clara"},
        "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": False},
        "dedicatoria": "Gracias por venir.",
    }
    d.update(cambios)
    return d


def _crear_lote(ctx, diseno, idem="diseno-1", total="100", nombres=("Ana", "Luis", "Sofía")):
    payload = {
        "modo": "regalar", "n": len(nombres), "total": total, "reparto": "iguales",
        "telefono_pago": "8112345678",
        "destinatarios": [{"nombre": nm} for nm in nombres],
        "diseno": diseno,
    }
    st_prev, previa = api("POST", "/api/vista-previa", payload)
    assert st_prev == 200, previa
    st, r = api("POST", "/api/lotes", {**payload, "cotizacion_token": previa["cotizacion_token"]},
                headers={"Idempotency-Key": idem})
    assert st == 201, r
    return payload, previa, r


def _emitir(ctx, lote_id):
    assert webhook("tarjetitas", pago(ctx.repo.lote(lote_id)[0]))[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["estado"] == "emitido"
    return lote, tarjetas


# ---------------------------------------------------------------------------
# Esquema, paletas y contraste
# ---------------------------------------------------------------------------
def test_paletas_iniciales_exactas_y_normalizacion_estricta():
    assert dismod.PALETAS["ciruela"] == ("#29243B", "#604455", "#EFCA91")
    assert dismod.PALETAS["bosque"] == ("#063E38", "#387962", "#DCF497")
    assert dismod.PALETAS["petalo"] == ("#FFDDD8", "#F7A9AE", "#9F2548")
    assert dismod.PALETAS["noche"] == ("#182454", "#385EAE", "#91E7FB")
    assert dismod.PALETAS["arena"] == ("#FAF0D8", "#E6C697", "#9E4D29")
    for nombre, pal in dismod.PALETAS.items():
        d = dismod.normalizar_diseno({"paleta": list(pal)})
        assert d["paleta"] == [c.upper() for c in pal], nombre
    with pytest.raises(ValueError):
        dismod.normalizar_diseno({"plantilla": "hackeada"})
    with pytest.raises(ValueError):
        dismod.normalizar_diseno({"tipografia": "comic-sans"})
    with pytest.raises(ValueError):
        dismod.normalizar_diseno({"paleta": ["#123456", "rojo", "#000000"]})
    with pytest.raises(ValueError):
        dismod.normalizar_diseno({"paleta": ["#123456"]} )


def test_texto_visible_limpia_html_css_y_conserva_tildes():
    d = dismod.normalizar_diseno({
        "nombre_visible": "  Café <b>Nube</b> {x} javascript:alert(1) url(evil) ",
        "dedicatoria": "¡Gracias, María José! <script>alert(1)</script>",
    })
    assert "<" not in d["nombre_visible"] and "{" not in d["nombre_visible"]
    assert "javascript:" not in d["nombre_visible"] and "alert" in d["nombre_visible"]
    assert "María José" in d["dedicatoria"] and "<" not in d["dedicatoria"]
    largo = dismod.normalizar_diseno({"dedicatoria": "á" * 200})
    assert len(largo["dedicatoria"]) == 90
    # Referencias de activos: jamás URLs arbitrarias
    d2 = dismod.normalizar_diseno({"logo": {"presente": True, "activo_id": "https://evil.example/x.png"}})
    assert d2["logo"] == {"presente": False, "activo_id": None, "base": "clara"}


def test_contraste_siempre_legible_incluso_con_colores_identicos():
    bases = [c for pal in dismod.PALETAS.values() for c in pal]
    bases += [f"#{v:02X}{v:02X}{v:02X}" for v in range(0, 256, 17)]
    bases += ["#808080", "#7F7F7F", "#767676"]
    for base in bases:
        tinta = dismod.color_texto_para(base)
        assert tinta in ("#000000", "#FFFFFF")
        assert dismod.contraste(base, tinta) >= 4.5, base
    identico = dismod.normalizar_diseno({"paleta": ["#3A7CA5"] * 3})
    assert identico["paleta"] == ["#3A7CA5"] * 3
    assert dismod.contraste(identico["paleta"][0], dismod.color_texto_para(identico["paleta"][0])) >= 4.5


# ---------------------------------------------------------------------------
# Activos: validación en servidor
# ---------------------------------------------------------------------------
def test_validacion_activos_firma_tamano_y_dimensiones():
    png = _png(12, 8)
    ok = validar_activo(base64.b64encode(png).decode(), "logo")
    assert ok["content_type"] == "image/png" and ok["ancho"] == 12 and ok["bytes"] == len(png)
    # data URL también aceptada (formato del panel)
    ok2 = validar_activo("data:image/png;base64," + base64.b64encode(png).decode(), "fondo")
    assert ok2["tipo"] == "fondo"
    with pytest.raises(ActivoInvalido):
        validar_activo(base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>").decode(), "logo")
    with pytest.raises(ActivoInvalido):
        validar_activo(base64.b64encode(b"<html><script>1</script></html>").decode(), "logo")
    with pytest.raises(ActivoInvalido):
        validar_activo(base64.b64encode(b"MZ\x90\x00 ejecutable").decode(), "fondo")
    with pytest.raises(ActivoInvalido):  # > 250 KiB
        validar_activo(base64.b64encode(png + b"\x00" * (260 * 1024)).decode(), "logo")
    with pytest.raises(ActivoInvalido):  # > 18 megapíxeles en cabecera
        validar_activo(base64.b64encode(_png(6000, 4000)).decode(), "fondo")
    with pytest.raises(ActivoInvalido):  # PNG dañado (firma sin IHDR válido)
        validar_activo(base64.b64encode(b"\x89PNG\r\n\x1a\nXXXX").decode(), "logo")
    with pytest.raises(ActivoInvalido):
        validar_activo(base64.b64encode(png).decode(), "banner")


def test_subida_activo_real_y_servicio_por_tienda(ctx):
    """En piloto producción: sube, queda aislado por tienda y se sirve sin token de regalo."""
    from test_fase_c1_regresiones import _activar_piloto

    _activar_piloto(ctx)
    png = _png(20, 10, rgb=(10, 62, 56))
    st, r = api("POST", "/api/marca/activo", {"tipo": "logo", "datos": "data:image/png;base64," + base64.b64encode(png).decode()})
    assert st == 201, r
    activo_id = r["activo_id"]
    guardado = ctx.repo.activo(activo_id)
    assert guardado["tienda"] == TIENDA and guardado["tipo"] == "logo" and guardado["binario"] == png
    # Servido por la lambda de tarjeta: sin token de regalo en la referencia.
    resp = h_tarjeta.handler(evento_http("GET", f"/activos/{activo_id}", path_params={"activo_id": activo_id}))
    assert resp["statusCode"] == 200 and resp["headers"]["Content-Type"] == "image/png"
    assert resp["headers"]["Cache-Control"] == "private, no-store"
    assert base64.b64decode(resp["body"]) == png
    # SVG rechazado por la API
    st_svg, r_svg = api("POST", "/api/marca/activo", {"tipo": "logo", "datos": base64.b64encode(b"<svg></svg>").decode()})
    assert st_svg == 400 and "PNG" in r_svg["error"]


def test_referencia_activo_ajena_o_inexistente_se_degrada_sin_bloquear(ctx):
    ctx.repo.guardar_activo("activoajeno123", "otra-tienda.myshopify.com", "logo", _png(4, 4), "image/png", 4, 4)
    ajeno = _diseno(logo={"presente": True, "activo_id": "activoajeno123", "base": "clara"})
    limpio = dismod.referencias_activos_validas(ajeno, ctx.repo, TIENDA)
    assert limpio["logo"]["presente"] is False and limpio["logo"]["activo_id"] is None
    inexistente = _diseno(logo={"presente": True, "activo_id": "noexiste12345", "base": "clara"})
    limpio2 = dismod.referencias_activos_validas(inexistente, ctx.repo, TIENDA)
    assert limpio2["logo"]["presente"] is False
    # El lote con referencia ajena se crea igualmente (degradado al nombre visible)
    payload, _previa, r = _crear_lote(ctx, ajeno, idem="diseno-ajeno-1", nombres=("Ana",))
    lote, _ = ctx.repo.lote(r["lote"]["lote_id"])
    assert lote["diseno"]["logo"]["presente"] is False


# ---------------------------------------------------------------------------
# Marca versionada + snapshot inmutable por lote
# ---------------------------------------------------------------------------
def test_guardar_marca_versionada_separa_dedicatoria_y_mantiene_legado(ctx):
    st, r = api("POST", "/api/marca", {"diseno": _diseno(
        nombre_visible="Tostadora Lú", dedicatoria="NO DEBE GUARDARSE COMO MARCA")})
    assert st == 200, r
    assert r["tienda"]["marca_version"] == 1
    assert r["tienda"]["color"] == "#063E38"  # compat: color = base de la paleta
    assert r["tienda"]["diseno"]["nombre_visible"] == "Tostadora Lú"
    assert r["tienda"]["diseno"]["dedicatoria"] == ""
    assert ctx.repo.tienda(TIENDA)["nombre"] == "Tostadora Lú"
    st2, r2 = api("POST", "/api/marca", {"diseno": _diseno(plantilla="sello")})
    assert st2 == 200 and r2["tienda"]["marca_version"] == 2
    # Legado {nombre,color,logo_url} sigue funcionando
    st3, r3 = api("POST", "/api/marca", {"nombre": "Pan Sol", "color": "#1F6F50", "logo_url": "https://cdn.ejemplo/logo.png"})
    assert st3 == 200 and r3["tienda"]["diseno"]["paleta"] == ["#1F6F50"] * 3
    assert r3["tienda"]["diseno"]["logo"]["url_legada"] == "https://cdn.ejemplo/logo.png"


def test_lote_conserva_diseno_aunque_cambie_la_marca_despues(ctx):
    _payload, _previa, r = _crear_lote(ctx, _diseno(), idem="diseno-snap-1")
    lote_id = r["lote"]["lote_id"]
    _emitir(ctx, lote_id)

    # La tienda cambia su marca por completo DESPUÉS de emitido el lote.
    st_m, rm = api("POST", "/api/marca", {"diseno": _diseno(
        nombre_visible="Otra Marca", plantilla="orbita", tipografia="moderna",
        paleta=["#182454", "#385EAE", "#91E7FB"], dedicatoria="")})
    assert st_m == 200, rm

    lote, tarjetas = ctx.repo.lote(lote_id)
    assert lote["diseno"]["nombre_visible"] == "Café Nube"
    assert lote["diseno"]["plantilla"] == "fiesta"
    assert lote["diseno"]["dedicatoria"] == "Gracias por venir."

    st_det, det = api("GET", f"/api/lotes/{lote_id}")
    primera = det["tarjetas"][0]["entrega"]
    assert "Gracias por venir." in primera["mensaje_whatsapp"]
    assert det["lote"]["diseno"]["nombre_visible"] == "Café Nube"

    tok = primera["token_tarjeta"]
    pagina = h_tarjeta.handler(evento_http("GET", f"/t/{tok}", path_params={"token": tok}))
    assert pagina["statusCode"] == 200
    assert "Café Nube" in pagina["body"] and "Otra Marca" not in pagina["body"]
    assert "Gracias por venir." in pagina["body"]
    assert "#063E38" in pagina["body"]  # base Bosque del snapshot, no la nueva
    assert "$33.34" in pagina["body"]


def test_dos_campanas_misma_tienda_con_aspecto_distinto_y_reintento_fiel(ctx):
    _p1, _pr1, r1 = _crear_lote(ctx, _diseno(), idem="campana-uno")
    diseno2 = _diseno(nombre_visible="Café Nube", plantilla="orbita", tipografia="elegante",
                      paleta=["#29243B", "#604455", "#EFCA91"], dedicatoria="Segunda campaña")
    _p2, _pr2, r2 = _crear_lote(ctx, diseno2, idem="campana-dos")
    l1, _ = ctx.repo.lote(r1["lote"]["lote_id"])
    l2, _ = ctx.repo.lote(r2["lote"]["lote_id"])
    assert l1["diseno"]["plantilla"] == "fiesta" and l1["diseno"]["dedicatoria"] == "Gracias por venir."
    assert l2["diseno"]["plantilla"] == "orbita" and l2["diseno"]["dedicatoria"] == "Segunda campaña"
    assert l1["diseno"]["paleta"] != l2["diseno"]["paleta"]

    # Reintento misma intención (misma clave) recupera el MISMO lote, sin 2º push.
    cobros_antes = len(ctx.pey_falso.cobros)
    st_retry, r_retry = api("POST", "/api/lotes", {**_p1, "cotizacion_token": "token.expirado"},
                            headers={"Idempotency-Key": "campana-uno"})
    assert st_retry == 200 and r_retry["idempotente"] is True
    assert r_retry["lote"]["lote_id"] == r1["lote"]["lote_id"]
    assert r_retry["lote"]["diseno"]["plantilla"] == "fiesta"
    assert len(ctx.pey_falso.cobros) == cobros_antes
    # Misma clave pero diseño distinto = conflicto, tampoco cobra.
    _p_distinta = {**_p1, "diseno": diseno2}
    st_conf, _r_conf = api("POST", "/api/lotes", _p_distinta, headers={"Idempotency-Key": "campana-uno"})
    assert st_conf == 409 and len(ctx.pey_falso.cobros) == cobros_antes


def test_cambiar_diseno_despues_de_revisar_exige_nueva_revision(ctx):
    payload = {
        "modo": "regalar", "n": 1, "total": "100", "reparto": "iguales",
        "telefono_pago": "8112345678", "destinatarios": [{"nombre": "Ana"}],
        "diseno": _diseno(),
    }
    st_prev, previa = api("POST", "/api/vista-previa", payload)
    assert st_prev == 200 and previa["diseno"]["plantilla"] == "fiesta"
    cambiado = {**payload, "diseno": _diseno(plantilla="sello")}
    st, r = api("POST", "/api/lotes", {**cambiado, "cotizacion_token": previa["cotizacion_token"]},
                headers={"Idempotency-Key": "diseno-cambia-1"})
    assert st == 400 and len(ctx.pey_falso.cobros) == 0
    # Con nueva revisión del diseño cambiado sí puede crearse (una sola solicitud).
    st_prev2, previa2 = api("POST", "/api/vista-previa", cambiado)
    st2, r2 = api("POST", "/api/lotes", {**cambiado, "cotizacion_token": previa2["cotizacion_token"]},
                  headers={"Idempotency-Key": "diseno-cambia-2"})
    assert st2 == 201 and len(ctx.pey_falso.cobros) == 1


def test_editor_no_cambia_importes_ni_cobro(ctx):
    sin_diseno = {"modo": "regalar", "n": 3, "total": "100", "reparto": "iguales", "telefono_pago": "8112345678"}
    con_diseno = {**sin_diseno, "diseno": _diseno()}
    _, a = api("POST", "/api/vista-previa", sin_diseno)
    _, b = api("POST", "/api/vista-previa", con_diseno)
    assert a["montos"] == b["montos"] == [3334, 3333, 3333]
    assert a["cobro"] == b["cobro"] == 4500 and a["tarifa"] == b["tarifa"] == 4500
    _, c = api("POST", "/api/vista-previa", {**con_diseno, "total": "900", "diseno": _diseno(plantilla="sello")})
    assert c["montos"] == [30000, 30000, 30000] and c["cobro"] == 4500


def test_compat_lote_antiguo_sin_diseno_y_legado_tienda():
    tienda_legada = {"tienda": "vieja.myshopify.com", "nombre": "Vieja Tienda",
                     "color": "#1F6F50", "logo_url": "https://cdn.ejemplo/l.png"}
    efectivo = dismod.diseno_efectivo_lote({"lote_id": "abc"}, tienda_legada)
    assert efectivo["paleta"][0] == "#1F6F50"
    assert efectivo["logo"]["url_legada"] == "https://cdn.ejemplo/l.png"
    assert efectivo["plantilla"] == "orbita"


def test_pagina_publica_nombres_largos_tildes_sin_nombre_y_miles(ctx):
    from dataclasses import replace

    ctx.cfg = replace(ctx.cfg, tope_tarjeta_centavos=500_000, tope_lote_centavos=500_000,
                      tope_acumulado_centavos=5_000_000)
    nombre_largo = "María José Fernández de la Torre y del Río"
    _p, _pr, r = _crear_lote(ctx, _diseno(), idem="diseno-nombres-1", total="4501.50",
                             nombres=(nombre_largo, "", "Ana"))
    lote_id = r["lote"]["lote_id"]
    _emitir(ctx, lote_id)
    _lote, tarjetas = ctx.repo.lote(lote_id)
    for t in tarjetas:
        st_det, det = api("GET", f"/api/lotes/{lote_id}")
        tok = det["tarjetas"][t["indice"]]["entrega"]["token_tarjeta"]
        pagina = h_tarjeta.handler(evento_http("GET", f"/t/{tok}", path_params={"token": tok}))
        assert pagina["statusCode"] == 200
        assert "$1,500.50" in pagina["body"]  # miles con separador, exacto en centavos
        if t["indice"] == 0:
            assert "María José Fernández de la Torre y del Río" in pagina["body"]
        if t["indice"] == 1:
            assert "Recibiste un regalo:" in pagina["body"]


def test_pagina_revocada_y_expirada_con_diseno(ctx):
    _p, _pr, r = _crear_lote(ctx, _diseno(), idem="diseno-rev-1", nombres=("Ana",))
    lote_id = r["lote"]["lote_id"]
    _emitir(ctx, lote_id)
    _l, tarjetas = ctx.repo.lote(lote_id)
    tarjeta = tarjetas[0]
    llave = ctx.secretos.llave_codigos()
    tok_ok = token_enlace(llave, lote_id, 0, tarjeta["enlace_id"], tarjeta["enlace_expira"])
    ok = h_tarjeta.handler(evento_http("GET", f"/t/{tok_ok}", path_params={"token": tok_ok}))
    assert ok["statusCode"] == 200
    # Expirado: token firmado con expiración pasada
    tok_exp = token_enlace(llave, lote_id, 0, tarjeta["enlace_id"], int(time.time()) - 10)
    exp = h_tarjeta.handler(evento_http("GET", f"/t/{tok_exp}", path_params={"token": tok_exp}))
    assert exp["statusCode"] == 410
    # Revocado: la API lo revoca y la página responde 410 sin filtrar el diseño útil
    st_rev, _rr = api("POST", f"/api/lotes/{lote_id}/tarjetas/0/revocar", {})
    assert st_rev == 200
    rev = h_tarjeta.handler(evento_http("GET", f"/t/{tok_ok}", path_params={"token": tok_ok}))
    assert rev["statusCode"] == 410


def test_mensaje_whatsapp_con_dedicatoria_y_sin_nombre():
    txt = mensaje_whatsapp("María", "Café Nube", 3334, "https://x/t/abc", "https://tienda.mx",
                           dedicatoria="Gracias por venir.")
    assert "¡Hola María!" in txt and "Gracias por venir." in txt
    assert "Café Nube te envió una tarjeta de regalo de $33.34" in txt
    txt2 = mensaje_whatsapp(None, "Café Nube", 10000, "https://x/t/abc", "https://tienda.mx")
    assert txt2.startswith("¡Hola! Café Nube te envió")


def test_stack_expone_ruta_de_activos():
    import aws_cdk as cdk
    from aws_cdk.assertions import Template

    from infra.stack import TarjetitasStack

    app_cdk = cdk.App(context={"entorno": "produccion"})
    t = Template.from_stack(TarjetitasStack(app_cdk, "MarcaActivos",
                                            env=cdk.Environment(account="123456789012", region="us-east-2")))
    rutas = [r["Properties"]["RouteKey"] for r in t.find_resources("AWS::ApiGatewayV2::Route").values()]
    assert "GET /activos/{activo_id}" in rutas


def test_render_tarjeta_variables_css_revelado_bloqueos_y_parcial_2_de_3(ctx):
    from tarjetitas import dominio as d
    from tarjetitas.emisores import ResultadoEmision

    # 1) Valores validados del editor (Arena claro -> tinta #000000, tipografía editorial)
    dis_arena = _diseno(
        plantilla="sello",
        tipografia="editorial",
        paleta=list(dismod.PALETAS["arena"]),
        dedicatoria="Con cariño",
    )
    _p, _pr, r1 = _crear_lote(ctx, dis_arena, idem="marca-css-1", nombres=("Ana",))
    lid1 = r1["lote"]["lote_id"]
    _emitir(ctx, lid1)
    _, det1 = api("GET", f"/api/lotes/{lid1}")
    tok1 = det1["tarjetas"][0]["entrega"]["token_tarjeta"]
    get1 = h_tarjeta.handler(evento_http("GET", f"/t/{tok1}", path_params={"token": tok1}))
    assert get1["statusCode"] == 200
    body1 = get1["body"]
    assert "--tt-brand: #FAF0D8;" in body1
    assert "--tt-alt: #E6C697;" in body1
    assert "--tt-accent: #9E4D29;" in body1
    assert "--tt-card-ink: #000000;" in body1
    assert "--tt-font: Georgia, 'Times New Roman', serif;" in body1
    assert "••••" in body1
    rev1 = h_tarjeta.handler(evento_http("POST", f"/t/{tok1}/revelar", path_params={"token": tok1}))
    assert rev1["statusCode"] == 200
    assert len(json.loads(rev1["body"])["codigo"]) == 16

    # 2) Valores predeterminados del editor (sin payload `diseno` explícito) + entrega parcial 2 de 3
    payload_def = {
        "modo": "regalar", "n": 3, "total": "100", "reparto": "iguales",
        "telefono_pago": "8112345678",
        "destinatarios": [{"nombre": "Ana"}, {"nombre": "Luis"}, {"nombre": "Sofía"}],
    }
    st_vp, vp = api("POST", "/api/vista-previa", payload_def)
    assert st_vp == 200
    st_cr, r2 = api("POST", "/api/lotes", {**payload_def, "cotizacion_token": vp["cotizacion_token"]},
                    headers={"Idempotency-Key": "marca-parcial-2-3"})
    assert st_cr == 201
    lid2 = r2["lote"]["lote_id"]
    ctx.shop_falsa.fallar.add(2)
    assert webhook("tarjetitas", pago(ctx.repo.lote(lid2)[0]))[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    _, det2 = api("GET", f"/api/lotes/{lid2}")
    assert det2["lote"]["estado"] == d.FALLO_PARCIAL
    assert det2["tarjetas"][0]["entrega"]["lista"] is True
    assert det2["tarjetas"][1]["entrega"]["lista"] is True
    assert det2["tarjetas"][2]["entrega"]["lista"] is False
    tok2_0 = det2["tarjetas"][0]["entrega"]["token_tarjeta"]
    get2 = h_tarjeta.handler(evento_http("GET", f"/t/{tok2_0}", path_params={"token": tok2_0}))
    assert get2["statusCode"] == 200
    assert "--tt-alt: #C84B31;" in get2["body"] and "--tt-card-ink: #FFFFFF;" in get2["body"]
    assert "--tt-font: Inter," in get2["body"]
    assert h_tarjeta.handler(evento_http("POST", f"/t/{tok2_0}/revelar", path_params={"token": tok2_0}))["statusCode"] == 200

    # Enlace revocado queda bloqueado tanto en GET como en POST /revelar
    assert api("POST", f"/api/lotes/{lid2}/tarjetas/1/revocar", {})[0] == 200
    tok2_1 = det2["tarjetas"][1]["entrega"]["token_tarjeta"]
    assert h_tarjeta.handler(evento_http("GET", f"/t/{tok2_1}", path_params={"token": tok2_1}))["statusCode"] == 410
    assert h_tarjeta.handler(evento_http("POST", f"/t/{tok2_1}/revelar", path_params={"token": tok2_1}))["statusCode"] == 410

    # 3) GID duplicado en tarjetas bloquea apertura y revelación
    class GidRepetido:
        def emitir(self, t):
            return ResultadoEmision("gid://shopify/GiftCard/777", t.codigo[-4:])

    ctx.fabrica_emisor = lambda _t: GidRepetido()
    _p3, _pr3, r3 = _crear_lote(ctx, _diseno(), idem="marca-gid-dup", nombres=("A", "B"))
    lid3 = r3["lote"]["lote_id"]
    assert webhook("tarjetitas", pago(ctx.repo.lote(lid3)[0]))[1]["resultado"] == "emitir"
    emitir_pendientes(ctx)
    _, ts3 = ctx.repo.lote(lid3, consistente=True)
    tok3 = token_enlace(ctx.secretos.llave_codigos(), lid3, 0, ts3[0].get("enlace_id") or "e0", int(ts3[0].get("enlace_expira") or (int(time.time()) + 3600)))
    assert h_tarjeta._resolver_tarjeta(ctx, tok3)[-1] == "no_lista"
    assert h_tarjeta.handler(evento_http("GET", f"/t/{tok3}", path_params={"token": tok3}))["statusCode"] == 404
    assert h_tarjeta.handler(evento_http("POST", f"/t/{tok3}/revelar", path_params={"token": tok3}))["statusCode"] == 404
