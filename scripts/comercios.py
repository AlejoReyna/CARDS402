#!/usr/bin/env python3
"""Alta asistida y administración de comercios y operadores en DynamoDB (sin DevTools ni redespliegue)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend" / "src"))

from tarjetitas import comercios as cmod  # noqa: E402
from tarjetitas import dominio as d  # noqa: E402
from tarjetitas.config import ENTORNOS_VALIDOS  # noqa: E402
from tarjetitas.repo import Repo  # noqa: E402


def _bool_flag(valor: str | None) -> bool | None:
    if valor is None:
        return None
    limpio = str(valor).strip().lower()
    if limpio in {"1", "true", "si", "sí", "yes"}:
        return True
    if limpio in {"0", "false", "no"}:
        return False
    raise d.ErrorValidacion(f"Valor booleano inválido: {valor!r} (usa 0 o 1).")


def _parse_operadores(valores: list[str] | None) -> list[str]:
    salida: list[str] = []
    for raw in valores or ():
        for pieza in str(raw).split(","):
            limpia = pieza.strip()
            if limpia:
                salida.append(limpia)
    return salida


def _tabla_de_args(args) -> str:
    if getattr(args, "tabla", None):
        return str(args.tabla).strip()
    entorno = str(getattr(args, "entorno", "") or "").strip().lower()
    if not entorno:
        raise d.ErrorValidacion("Indica --entorno (simulacion, staging o produccion) o --tabla.")
    if entorno not in ENTORNOS_VALIDOS:
        raise d.ErrorValidacion(f"Entorno inválido: {entorno!r}; valores permitidos: {ENTORNOS_VALIDOS}.")
    return f"tarjetitas-{entorno}"


def _abrir_repo(tabla: str, region: str) -> Repo:
    import boto3

    return Repo(tabla, boto3.resource("dynamodb", region_name=region))


def _publico(comercio: dict) -> dict:
    """El hash del token MCP no se imprime; solo si existe uno."""
    limpio = {k: v for k, v in comercio.items() if k != "mcp_token_hash"}
    limpio["mcp_token"] = bool(comercio.get("mcp_token_hash"))
    return limpio


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="comando", required=True)

    def _comunes(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--entorno", default=None, choices=ENTORNOS_VALIDOS, help="Obligatorio salvo con --tabla")
        sp.add_argument("--tabla", default="", help="Nombre explícito de tabla DynamoDB (anula --entorno)")
        sp.add_argument("--region", default="us-east-2")

    # alta
    sp_alta = sub.add_parser("alta", help="Da de alta o actualiza un comercio en DynamoDB")
    _comunes(sp_alta)
    sp_alta.add_argument("--tienda", required=True, help="Dominio canónico *.myshopify.com")
    sp_alta.add_argument("--client-id", required=True, help="client_id de la app Shopify del comercio")
    sp_alta.add_argument("--nombre", default=None, help="Nombre descriptivo interno")
    sp_alta.add_argument("--estado", default=None, choices=cmod.ESTADOS_COMERCIO)
    sp_alta.add_argument("--operador", action="append", default=[], help="sub de operador (repetible o CSV)")
    sp_alta.add_argument("--tope-tarjeta", type=int, default=None, help="Tope por tarjeta en centavos")
    sp_alta.add_argument("--tope-lote", type=int, default=None, help="Tope por lote en centavos")
    sp_alta.add_argument("--tope-acumulado", type=int, default=None, help="Tope acumulado en centavos")
    sp_alta.add_argument("--cobro", default=None, help="Cobro CoDi del comercio (0 o 1; si se omite, no cambia)")
    sp_alta.add_argument("--emision", default=None, help="Emisión del comercio (0 o 1; si se omite, no cambia)")
    sp_alta.add_argument("--dry-run", action="store_true", help="Valida e imprime el registro sin escribir en AWS")

    # configurar
    sp_cfg = sub.add_parser("configurar", help="Actualiza estado, topes o interruptores de un comercio")
    _comunes(sp_cfg)
    sp_cfg.add_argument("--tienda", required=True)
    sp_cfg.add_argument("--client-id", default=None)
    sp_cfg.add_argument("--nombre", default=None)
    sp_cfg.add_argument("--estado", default=None, choices=cmod.ESTADOS_COMERCIO)
    sp_cfg.add_argument("--tope-tarjeta", type=int, default=None)
    sp_cfg.add_argument("--tope-lote", type=int, default=None)
    sp_cfg.add_argument("--tope-acumulado", type=int, default=None)
    sp_cfg.add_argument("--cobro", default=None, help="0 o 1")
    sp_cfg.add_argument("--emision", default=None, help="0 o 1")

    # solicitudes
    sp_sol = sub.add_parser("solicitudes", help="Lista solicitudes pendientes de operadores (sin DevTools)")
    _comunes(sp_sol)
    sp_sol.add_argument("--tienda", required=True)

    # aprobar-operador
    sp_apr = sub.add_parser("aprobar-operador", help="Aprueba un operador sin DevTools ni redespliegue")
    _comunes(sp_apr)
    sp_apr.add_argument("--tienda", required=True)
    sp_apr.add_argument("--sub", default=None, help="sub explícito de Shopify (opcional si hay solicitud)")
    sp_apr.add_argument("--codigo", default=None, help="Código corto mostrado en el panel (ej. OP-A1B2C3)")

    # revocar-operador
    sp_rev = sub.add_parser("revocar-operador", help="Revoca un operador en ese comercio")
    _comunes(sp_rev)
    sp_rev.add_argument("--tienda", required=True)
    sp_rev.add_argument("--sub", required=True)

    # token-mcp
    sp_tok = sub.add_parser("token-mcp", help="Genera (o revoca) el token MCP limitado a una tienda")
    _comunes(sp_tok)
    sp_tok.add_argument("--tienda", required=True)
    sp_tok.add_argument("--revocar", action="store_true")

    # ver
    sp_ver = sub.add_parser("ver", help="Muestra el estado completo de un comercio")
    _comunes(sp_ver)
    sp_ver.add_argument("--tienda", required=True)

    # listar
    sp_lst = sub.add_parser("listar", help="Lista todos los comercios registrados en DynamoDB")
    _comunes(sp_lst)

    return p


def main(argv: list[str] | None = None, *, repo=None) -> int:
    args = _parser().parse_args(argv)
    try:
        tabla = _tabla_de_args(args)
        if args.comando == "alta" and args.dry_run:
            payload = {
                "accion": "alta_comercio",
                "tabla": tabla,
                "tienda": cmod.normalizar_tienda(args.tienda),
                "client_id": cmod.normalizar_client_id(args.client_id),
                "nombre": (args.nombre or args.tienda).strip()[:80],
                "estado": cmod.normalizar_estado(args.estado or "activo"),
                "operadores": cmod.normalizar_operadores(_parse_operadores(args.operador)),
                "topes": cmod.normalizar_topes(args.tope_tarjeta, args.tope_lote, args.tope_acumulado),
                "cobro_habilitado": bool(_bool_flag(args.cobro)),
                "emision_habilitada": bool(_bool_flag(args.emision)),
            }
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        r = repo or _abrir_repo(tabla, args.region)

        if args.comando == "alta":
            res = cmod.dar_de_alta_comercio(
                r,
                tienda=args.tienda,
                client_id=args.client_id,
                nombre=args.nombre,
                estado=args.estado,
                operadores=_parse_operadores(args.operador),
                tope_tarjeta=args.tope_tarjeta,
                tope_lote=args.tope_lote,
                tope_acumulado=args.tope_acumulado,
                cobro_habilitado=_bool_flag(args.cobro),
                emision_habilitada=_bool_flag(args.emision),
            )
            print(json.dumps({"ok": True, "tabla": tabla, "comercio": _publico(res)}, ensure_ascii=False, indent=2))
            return 0

        if args.comando == "configurar":
            res = cmod.configurar_comercio(
                r,
                tienda=args.tienda,
                client_id=args.client_id,
                nombre=args.nombre,
                estado=args.estado,
                tope_tarjeta=args.tope_tarjeta,
                tope_lote=args.tope_lote,
                tope_acumulado=args.tope_acumulado,
                cobro_habilitado=_bool_flag(args.cobro),
                emision_habilitada=_bool_flag(args.emision),
            )
            print(json.dumps({"ok": True, "tabla": tabla, "comercio": _publico(res)}, ensure_ascii=False, indent=2))
            return 0

        if args.comando == "solicitudes":
            dom = cmod.normalizar_tienda(args.tienda)
            sols = r.solicitudes_operador(dom)
            print(json.dumps({"ok": True, "tienda": dom, "solicitudes": sols}, ensure_ascii=False, indent=2))
            return 0

        if args.comando == "aprobar-operador":
            res = cmod.aprobar_operador_comercio(
                r,
                tienda=args.tienda,
                sub=args.sub,
                codigo=args.codigo,
            )
            if "comercio" in res:
                res["comercio"] = _publico(res["comercio"])
            print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
            return 0

        if args.comando == "revocar-operador":
            res = cmod.revocar_operador_comercio(r, tienda=args.tienda, sub=args.sub)
            if "comercio" in res:
                res["comercio"] = _publico(res["comercio"])
            print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
            return 0

        if args.comando == "token-mcp":
            if args.revocar:
                cmod.revocar_token_mcp(r, tienda=args.tienda)
                print(json.dumps({"ok": True, "revocado": True}))
            else:
                token = cmod.emitir_token_mcp(r, tienda=args.tienda)
                print(f"Token MCP de {cmod.normalizar_tienda(args.tienda)} (no se volverá a mostrar):\n{token}")
            return 0

        if args.comando == "ver":
            res = cmod.resumen_comercio(r, args.tienda)
            if "comercio" in res:
                res["comercio"] = _publico(res["comercio"])
            print(json.dumps({"ok": True, **res}, ensure_ascii=False, indent=2))
            return 0

        if args.comando == "listar":
            lista = r.listar_comercios()
            print(json.dumps({"ok": True, "tabla": tabla, "comercios": [_publico(c) for c in lista]}, ensure_ascii=False, indent=2))
            return 0

    except d.ErrorValidacion as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
