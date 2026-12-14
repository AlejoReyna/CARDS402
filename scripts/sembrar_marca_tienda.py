#!/usr/bin/env python3
"""Sembra solo la marca de una tienda en DynamoDB (ítem TIENDA#). No toca Shopify ni catálogo."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "backend" / "src"))

from tarjetitas import diseno as dmod  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tabla", required=True)
    p.add_argument("--tienda", required=True, help="dominio *.myshopify.com")
    p.add_argument("--archivo", required=True, type=Path)
    p.add_argument("--region", default="us-east-2")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    tienda = args.tienda.strip().lower()
    if not tienda.endswith(".myshopify.com"):
        print("Error: --tienda debe ser *.myshopify.com", file=sys.stderr)
        return 1

    datos = json.loads(args.archivo.read_text(encoding="utf-8"))
    logo_url = str(datos.pop("logo_url", "") or "").strip()
    notas = datos.pop("notas", None)

    base = dmod.diseno_desde_tienda({"tienda": tienda, "nombre": datos.get("nombre_visible") or tienda})
    diseno = dmod.normalizar_diseno(datos, base=base)
    diseno = dmod.sin_dedicatoria(diseno)
    color = diseno["paleta"][0]
    nombre = diseno["nombre_visible"] or tienda

    if logo_url and not logo_url.startswith("https://"):
        print("Error: logo_url debe ser https://", file=sys.stderr)
        return 1

    payload = {
        "accion": "guardar_marca",
        "tienda": tienda,
        "nombre_visible": nombre,
        "color": color,
        "logo_url": logo_url,
        "diseno": diseno,
        "marca_version": "incrementa_si_existe",
    }
    if notas:
        payload["notas_archivo"] = notas

    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    import boto3

    ddb = boto3.resource("dynamodb", region_name=args.region)
    tabla = ddb.Table(args.tabla)
    cur = tabla.get_item(Key={"PK": f"TIENDA#{tienda}", "SK": "META"}).get("Item")
    if not cur:
        print(
            f"Error: no hay instalación para {tienda}. "
            "Instala la app en Shopify y abre el panel una vez antes de sembrar.",
            file=sys.stderr,
        )
        return 2

    mv = int(cur.get("marca_version") or 0) + 1
    expr = "SET nombre = :n, color = :c, logo_url = :l, diseno = :d, marca_version = :mv"
    vals = {":n": nombre, ":c": color, ":l": logo_url, ":d": diseno, ":mv": mv}
    tabla.update_item(
        Key={"PK": f"TIENDA#{tienda}", "SK": "META"},
        UpdateExpression=expr,
        ExpressionAttributeValues=vals,
    )
    print(f"Marca actualizada para {tienda} (marca_version={mv}). Catálogo Shopify no modificado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())