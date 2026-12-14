# Prueba MCP Diseñador en AWS (diseño por Grok)

**Fecha:** generada por `scripts/prueba_mcp_aws_grok.py`  
**Endpoint:** `https://zm93rnr8g4.execute-api.us-east-2.amazonaws.com/mcp`  
**Tienda:** `monetta-staging.myshopify.com`  
**Entorno:** staging (`tarjetitas-staging`)

## Qué demostró esta corrida

1. Protocolo **MCP Streamable HTTP** en Lambda: `initialize` → `tools/list` → `tools/call`.
2. **Grok** (este agente) propuso un diseño Monetta: plantilla `sello`, tipografía `elegante`, paleta chocolate/crema, dedicatoria corta.
3. El servidor en AWS **validó** el JSON (`validar_diseno` / `proponer_diseno`) y **guardó borrador** en DynamoDB (`guardar_borrador`).
4. Dos ejecuciones seguidas del script (`exito=True` ambas) confirman que el arreglo de lifespan en Lambda soporta contenedor cálido.

## Diseño propuesto (Grok)

| Campo | Valor |
|--------|--------|
| Nombre visible | Monetta |
| Plantilla | sello |
| Tipografía | elegante |
| Paleta | `#2C1810`, `#8B5A3C`, `#F5E6D3` |
| Dedicatoria | Gracias por elegirnos — un detalle para ti. |

## Evidencia machine-readable

Detalle completo de respuestas JSON-RPC: [PRUEBA_MCP_AWS_GROK.json](./PRUEBA_MCP_AWS_GROK.json)

## Repetir localmente

```bash
# Token en .tarjetitas-local/mcp-staging-http-token (no versionar)
backend/.venv/bin/python scripts/prueba_mcp_aws_grok.py
```

## Nota

`vista_previa` (PNG con Playwright) sigue deshabilitada en Lambda; la prueba cubre diseño, validación y persistencia de borrador.