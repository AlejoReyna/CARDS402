#!/usr/bin/env python3
"""Prueba grabada: diseño de tarjeta vía MCP en AWS (HTTP streamable).

Lee el token de MCP_HTTP_TOKEN o .tarjetitas-local/mcp-staging-http-token
Escribe docs/capturas-marca/PRUEBA_MCP_AWS_GROK.json
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "docs" / "capturas-marca" / "PRUEBA_MCP_AWS_GROK.json"
DEFAULT_URL = "https://zm93rnr8g4.execute-api.us-east-2.amazonaws.com/mcp"


def _token() -> str:
    if os.environ.get("MCP_HTTP_TOKEN", "").strip():
        return os.environ["MCP_HTTP_TOKEN"].strip()
    f = REPO / ".tarjetitas-local" / "mcp-staging-http-token"
    if f.is_file():
        return f.read_text(encoding="utf-8").strip()
    sys.exit("Define MCP_HTTP_TOKEN o crea .tarjetitas-local/mcp-staging-http-token")


def _rpc(url: str, token: str, method: str, params: dict, req_id: int) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode()
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def _tool(url: str, token: str, name: str, arguments: dict, req_id: int) -> dict:
    r = _rpc(url, token, "tools/call", {"name": name, "arguments": arguments}, req_id)
    content = r.get("result", {}).get("content") or []
    texts = [c.get("text") for c in content if c.get("type") == "text" and c.get("text")]
    parsed = None
    if texts:
        try:
            parsed = json.loads(texts[0])
        except json.JSONDecodeError:
            parsed = {"texto": texts[0]}
    return {"rpc": r, "parsed": parsed}


def main() -> None:
    url = os.environ.get("MCP_AWS_URL", DEFAULT_URL).rstrip("/")
    token = _token()
    tienda = os.environ.get("MCP_TIENDA", "monetta-staging.myshopify.com")

    evidencia: dict = {
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "mcp_url": url,
        "tienda": tienda,
        "agente": "Grok (diseño propuesto en esta prueba)",
        "pasos": [],
    }

    init = _rpc(
        url,
        token,
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "prueba-grok-tarjetitas", "version": "1"},
        },
        1,
    )
    evidencia["pasos"].append({"paso": "initialize", "server": init.get("result", {}).get("serverInfo")})

    tools = _rpc(url, token, "tools/list", {}, 2)
    nombres = [t["name"] for t in tools.get("result", {}).get("tools", [])]
    evidencia["pasos"].append({"paso": "tools/list", "herramientas": nombres})

    # Diseño «Monetta» propuesto por Grok: cálido, premium café-chocolate, plantilla sello.
    diseno_grok = {
        "nombre_visible": "Monetta",
        "plantilla": "sello",
        "tipografia": "elegante",
        "paleta": ["#2C1810", "#8B5A3C", "#F5E6D3"],
        "logo": {"presente": False, "activo_id": None, "base": "clara"},
        "fondo": {"presente": False, "activo_id": None, "pos_x": 50, "pos_y": 50, "limpio": True},
        "dedicatoria": "Gracias por elegirnos — un detalle para ti.",
    }
    brief = (
        "Tarjeta de regalo cálida para cafetería Monetta staging: tonos chocolate y crema, "
        "elegante, sin elementos navideños, dedicatoria corta."
    )
    evidencia["diseno_propuesto_grok"] = diseno_grok
    evidencia["brief"] = brief

    op = _tool(
        url,
        token,
        "opciones_diseno",
        {},
        3,
    )
    evidencia["pasos"].append({"paso": "opciones_diseno", "muestra": {"plantillas": op["parsed"].get("plantillas") if op["parsed"] else None}})

    prop = _tool(
        url,
        token,
        "proponer_diseno",
        {
            "tienda": tienda,
            "descripcion": brief,
            "propuestas": [diseno_grok],
        },
        4,
    )
    evidencia["pasos"].append({"paso": "proponer_diseno", "resultado": prop["parsed"]})

    val = _tool(
        url,
        token,
        "validar_diseno",
        {"diseno": diseno_grok, "tienda": tienda},
        5,
    )
    evidencia["pasos"].append({"paso": "validar_diseno", "resultado": val["parsed"]})

    borr = _tool(
        url,
        token,
        "guardar_borrador",
        {"tienda": tienda, "diseno": diseno_grok},
        6,
    )
    evidencia["pasos"].append({"paso": "guardar_borrador", "resultado": borr["parsed"]})

    evidencia["exito"] = bool(
        val.get("parsed", {}).get("ok")
        and prop.get("parsed", {}).get("variantes")
        and any(v.get("valido") for v in prop["parsed"]["variantes"])
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(evidencia, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Evidencia escrita en {OUT}")
    print(f"exito={evidencia['exito']}")
    if not evidencia["exito"]:
        sys.exit(1)


if __name__ == "__main__":
    main()