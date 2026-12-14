#!/usr/bin/env bash
# Empaqueta la Lambda MCP (mcp + mangum + pillow) sin Docker.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/backend/src"
OUT="$ROOT/backend/build/mcp-lambda"
PY="${ROOT}/backend/.venv/bin/python"
PIP="${ROOT}/backend/.venv/bin/pip"

if [[ ! -x "$PY" ]]; then
  echo "Ejecuta make setup primero." >&2
  exit 1
fi

rm -rf "$OUT"
mkdir -p "$OUT"
"$PIP" install --disable-pip-version-check -q \
  --platform manylinux2014_aarch64 \
  --implementation cp \
  --python-version 3.12 \
  --only-binary=:all: \
  -r "$SRC/requirements-mcp-lambda.txt" \
  -t "$OUT" || {
  echo "Reintentando bundle sin --only-binary..." >&2
  "$PIP" install --disable-pip-version-check -q \
    --platform manylinux2014_aarch64 \
    --implementation cp \
    --python-version 3.12 \
    -r "$SRC/requirements-mcp-lambda.txt" \
    -t "$OUT"
}
cp -R "$SRC/tarjetitas" "$OUT/"
echo "Bundle MCP listo en $OUT"