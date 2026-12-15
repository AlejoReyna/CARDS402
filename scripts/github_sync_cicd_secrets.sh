#!/usr/bin/env bash
# Sincroniza secrets de GitHub Actions desde AWS (simulación) y .tarjetitas-local/ (staging/prod MCP).
# Uso: ./scripts/github_sync_cicd_secrets.sh [owner/repo]   (defecto: AlejoReyna/CARDS402)
set -euo pipefail

REPO="${1:-AlejoReyna/CARDS402}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOCAL="${ROOT}/.tarjetitas-local"
REGION="${REGION:-us-east-2}"

if ! command -v gh >/dev/null; then
  echo "Falta gh (GitHub CLI)" >&2
  exit 1
fi
if ! command -v aws >/dev/null; then
  echo "Falta aws CLI" >&2
  exit 1
fi

echo "==> Repo: ${REPO}"

fn_sim="$(aws lambda list-functions --region "$REGION" \
  --query "Functions[?contains(FunctionName, 'TarjetitasSimulacion') && contains(FunctionName, 'App')].FunctionName | [0]" \
  --output text)"
if [[ -z "$fn_sim" || "$fn_sim" == "None" ]]; then
  fn_sim="$(aws lambda list-functions --region "$REGION" \
    --query "Functions[?contains(FunctionName, 'TarjetitasSimulacion')].FunctionName | [0]" \
    --output text)"
fi
if [[ -z "$fn_sim" || "$fn_sim" == "None" ]]; then
  echo "No encontré Lambda TarjetitasSimulacion en ${REGION}" >&2
  exit 1
fi

token_sim="$(aws lambda get-function-configuration --region "$REGION" \
  --function-name "$fn_sim" --query 'Environment.Variables.MCP_HTTP_TOKEN' --output text)"
if [[ -z "$token_sim" || "$token_sim" == "None" ]]; then
  if [[ -f "${LOCAL}/mcp-simulacion-http-token" ]]; then
    token_sim="$(tr -d '[:space:]' < "${LOCAL}/mcp-simulacion-http-token")"
    echo "MCP_HTTP_TOKEN vacío en Lambda; uso ${LOCAL}/mcp-simulacion-http-token"
  else
    openssl rand -hex 22 | tr -d '[:space:]' > "${LOCAL}/mcp-simulacion-http-token"
    chmod 600 "${LOCAL}/mcp-simulacion-http-token"
    token_sim="$(cat "${LOCAL}/mcp-simulacion-http-token")"
    echo "Generé ${LOCAL}/mcp-simulacion-http-token (despliega simulación para aplicarlo en AWS)"
  fi
fi

gh secret set MCP_HTTP_TOKEN_SIMULACION --repo "$REPO" --body "$token_sim"
echo "OK MCP_HTTP_TOKEN_SIMULACION"

if [[ -f "${LOCAL}/mcp-staging-http-token" ]]; then
  gh secret set MCP_HTTP_TOKEN_STAGING --repo "$REPO" < "${LOCAL}/mcp-staging-http-token"
  echo "OK MCP_HTTP_TOKEN_STAGING"
fi
if [[ -f "${LOCAL}/mcp-produccion-http-token" ]]; then
  gh secret set MCP_HTTP_TOKEN_PRODUCTION --repo "$REPO" < "${LOCAL}/mcp-produccion-http-token"
  echo "OK MCP_HTTP_TOKEN_PRODUCTION"
fi

echo "Pendiente en GitHub (no automatizable aquí): AWS_ROLE_ARN u AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY."
echo "Variables opcionales: SITIO_PUBLICO_URL=https://cards402.xyz SITIO_DOMINIO=cards402.xyz"