# CI/CD (GitHub Actions)

Automatización en [.github/workflows](../.github/workflows/):

| Workflow | Cuándo | Qué hace |
|----------|--------|----------|
| **CI** (`ci.yml`) | Cada PR y push a `main` | `make ci` (= Playwright Chromium + `make test`) |
| **Deploy sitio público** (`deploy-sitio-publico.yml`) | Tras **CI verde** en `main` (solo si cambió panel/stack del sitio) o manual | `make deploy-sitio-publico` → `TarjetitasSimulacion` / [cards402.xyz](https://cards402.xyz) |
| **Deploy AWS** (`deploy.yml`) | Manual (*Actions → Deploy AWS*) | `sitio-publico`, `staging` o `produccion-piloto` |

La landing **no** vive en la API de Monetta (`fy9aqt85jk…`). No hay deploy automático a producción piloto ni `make monetta-connect` en CI.

### Bootstrap de secrets (una vez, local)

Con `aws login` y `gh` autenticado:

```bash
./scripts/github_sync_cicd_secrets.sh AlejoReyna/CARDS402
```

Copia el `MCP_HTTP_TOKEN` actual de la Lambda de simulación y los tokens locales de staging/producción a secrets del repo. **AWS** (`AWS_ROLE_ARN` u keys) debes crearlos en GitHub a mano u OIDC (abajo).

## Configurar GitHub

### 1. Entornos (recomendado)

En el repo: **Settings → Environments**

- **`staging`**: sin aprobación obligatoria (o con revisores opcionales).
- **`production`**: activar **Required reviewers** antes de desplegar piloto real.

### 2. Secrets del repositorio

| Secret | Uso |
|--------|-----|
| `MCP_HTTP_TOKEN_STAGING` | Bearer interno MCP en staging (mismo valor que `.tarjetitas-local/mcp-staging-http-token`) |
| `MCP_HTTP_TOKEN_SIMULACION` | Bearer MCP del stack **simulación** (landing `/`, `/docs`, `/demo` y dominio cards402.xyz) |
| `MCP_HTTP_TOKEN_PRODUCTION` | Bearer interno MCP en producción |
| `AWS_ROLE_ARN` | *(recomendado)* Rol IAM para OIDC de GitHub Actions |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | Alternativa si aún no usas OIDC |

### 3. Variables del repositorio

| Variable | Ejemplo | Uso |
|----------|---------|-----|
| `SITIO_DOMINIO` | `cards402.xyz` | Opcional; dominio CDK en deploy sitio público |
| `SITIO_PUBLICO_URL` | `https://cards402.xyz` | Smoke opcional del HTML tras deploy automático |
| `STAGING_API_URL` | `https://zm93rnr8g4.execute-api.us-east-2.amazonaws.com` | Smoke `GET /health/mcp` tras deploy staging |
| `PRODUCTION_API_URL` | `https://fy9aqt85jk.execute-api.us-east-2.amazonaws.com` | Smoke post-deploy prod |
| `TIENDAS_AUTORIZADAS_PRODUCTION` | `fakcei-n9.myshopify.com` | Deploy piloto |
| `OPERADORES_AUTORIZADOS_PRODUCTION` | `95658770583` | `sub` Shopify del operador |
| `PILOTO_VIGENCIA_HASTA` | `2026-12-31T23:59:59Z` | Fin del piloto (UTC) |
| `PILOTO_TOPE_TARJETA` | `5000` | Opcional (centavos); defecto en Makefile 5000 |
| `PILOTO_TOPE_LOTE` | `10000` | Opcional |
| `PILOTO_TOPE_ACUMULADO` | `10000` | Opcional |

Las variables de topes pueden omitirse; el workflow usa los defectos del Makefile si están vacías (configúralas en GitHub o exporta en el job).

### 4. OIDC AWS (recomendado)

1. En AWS IAM: proveedor OIDC `token.actions.githubusercontent.com` y rol con confianza restringida al repo `AlejoReyna/CARDS402` (antes `AlejoReyna/tarjetitas`; tras renombrar el repo hay que actualizar la condición o AWS rechaza `sts:AssumeRoleWithWebIdentity`). Como los jobs usan environments, la condición `token.actions.githubusercontent.com:sub` debe aceptar:
   - `repo:AlejoReyna/CARDS402:environment:staging` (Deploy sitio público y Deploy a staging)
   - `repo:AlejoReyna/CARDS402:environment:production` (Deploy a producción piloto)

   GitHub puede emitir el `sub` con IDs fijos de dueño y repo, por ejemplo `repo:AlejoReyna@99472437/CARDS402@1494028860:environment:staging`. Si CloudTrail muestra ese formato en un `AssumeRoleWithWebIdentity` rechazado, la condición también debe aceptar `repo:AlejoReyna@99472437/CARDS402@1494028860:*`.
2. Política mínima: `cloudformation:*`, `lambda:*`, `apigateway:*`, `dynamodb:*`, `iam:PassRole`, `s3:*` sobre recursos del stack CDK bootstrap y `Tarjetitas*`, más `sts:AssumeRole` del bootstrap CDK.
3. Guarda el ARN del rol en `AWS_ROLE_ARN`.

Guía general: [Configuring OpenID Connect in Amazon Web Services](https://docs.github.com/en/actions/deployment/security-hardening-your-deployments/configuring-openid-connect-in-amazon-web-services).

## Uso local

```bash
make ci          # Misma verificación que el workflow CI
make test        # Sin instalar Chromium si ya lo tienes
```

## Desplegar desde GitHub

1. **Actions → Deploy AWS → Run workflow**
2. Elige `staging` o `produccion-piloto`
3. Revisa el job en el environment correspondiente

Equivalente local (con credenciales AWS en tu máquina):

```bash
MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-staging-http-token)" make deploy-mcp-staging

MCP_HTTP_TOKEN="$(cat .tarjetitas-local/mcp-produccion-http-token)" \
TIENDAS_AUTORIZADAS=fakcei-n9.myshopify.com \
OPERADORES_AUTORIZADOS=95658770583 \
PILOTO_VIGENCIA_HASTA=2026-12-31T23:59:59Z \
make deploy-produccion-piloto
```

## Qué no incluye el pipeline

- Publicar `shopify app deploy` (sigue manual desde `shopify-app/`)
- Rotación de secretos en Secrets Manager (`apps`, `pey`)
- Conexión Monetta staging (`make monetta-connect`)
- Cobros ni emisión de prueba contra tiendas reales (solo despliega infra y código)