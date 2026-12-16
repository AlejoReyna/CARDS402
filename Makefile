PYTHON := $(shell if [ -x backend/.venv/bin/python ]; then echo backend/.venv/bin/python; elif command -v python3.12 >/dev/null 2>&1; then command -v python3.12; else command -v python3; fi)
DEMO_PORT ?= 8765
MONETTA_CONFIRM ?=

REGION ?= us-east-2

.PHONY: help setup ci test verify demo mcp-disenador bundle-mcp-lambda deploy-sitio-publico deploy-mcp-staging deploy-produccion-instalacion deploy-produccion-piloto monetta-plan monetta-test monetta-connect monetta-stop comercio-alta comercio-aprobar-operador comercio-solicitudes comercio-listar

help:
	@echo "Comandos disponibles en Tarjetitas:"
	@echo "  make setup           Prepara entorno virtual aislado en backend/.venv"
	@echo "  make demo            Arranca servidor local en loopback (http://127.0.0.1:$(DEMO_PORT)/demo) sin AWS/Shopify/banco"
	@echo "  make mcp-disenador   Servidor MCP Diseñador de tarjetas (stdio)"
	@echo "  make bundle-mcp-lambda  Empaqueta deps de la Lambda MCP (sin Docker)"
	@echo "  make deploy-sitio-publico  Simulación AWS: landing /, /docs, /demo y cards402.xyz (requiere MCP_HTTP_TOKEN)"
	@echo "  make deploy-mcp-staging Despliega stack staging con MCP (requiere AWS y -c mcp_http_token=...)"
	@echo "  make deploy-produccion-piloto Producción con piloto CoDi/QR + MCP (ver variables abajo)"
	@echo "  make ci              Igual que GitHub Actions CI (Playwright + make test)"
	@echo "  make test            Ejecuta pytest completo, monetta-plan, monetta-test y síntesis CDK offline"
	@echo "  make monetta-plan    Diagnóstico offline de conexión a Monetta staging (sin red ni credenciales)"
	@echo "  make monetta-test    Ensaya el conector de staging con adaptadores simulados y red bloqueada"
	@echo "  make monetta-connect Conecta exclusivamente monetta-staging.myshopify.com (requiere activación explícita)"
	@echo "  make monetta-stop    Detiene el servidor local de staging y el túnel temporal"
	@echo "  make comercio-alta   Alta asistida de un comercio en DynamoDB (ENTORNO=... TIENDA=... CLIENT_ID=...)"
	@echo "  make comercio-aprobar-operador  Aprueba operador sin DevTools (ENTORNO=... TIENDA=... CODIGO=...|SUB=...)"
	@echo "  make comercio-solicitudes       Lista solicitudes pendientes de operador (TIENDA=...)"
	@echo "  make comercio-listar            Lista comercios registrados en DynamoDB"

setup:
	@if [ ! -x backend/.venv/bin/python ]; then \
		PY_BIN=$$(command -v python3.12 || command -v python3); \
		"$$PY_BIN" -m venv backend/.venv; \
	fi
	@backend/.venv/bin/pip install --disable-pip-version-check -q -r backend/requirements-dev.txt

monetta-plan:
	@$(PYTHON) scripts/monetta_connector.py plan

monetta-test:
	@$(PYTHON) scripts/monetta_connector.py test

monetta-connect:
	@$(PYTHON) scripts/monetta_connector.py connect $(MONETTA_CONFIRM)

monetta-stop:
	@$(PYTHON) scripts/monetta_connector.py stop

demo: setup
	@echo "Tarjetitas demo local en http://127.0.0.1:$(DEMO_PORT)/demo (Ctrl+C para detener)"
	@PYTHONPATH=backend/src backend/.venv/bin/python -m tarjetitas.servidor_local --modo demo --host 127.0.0.1 --port $(DEMO_PORT)

mcp-disenador: setup
	@PYTHONPATH=backend/src backend/.venv/bin/python -m tarjetitas.mcp_disenador

bundle-mcp-lambda: setup
	@bash scripts/bundle_mcp_lambda.sh

# Sitio público CARDS402 (/, /docs, /demo). Solo entorno=simulacion; no afecta Monetta prod (fy9aqt85jk…).
# DNS de cards402.xyz se gestiona aparte (scripts/cards402_finalizar_dominio.py); no pases sitio_dominio en cada deploy.
# Para CDK que cree zona/ certificado (solo bootstrap): SITIO_DOMINIO_CDK=1 SITIO_DOMINIO=cards402.xyz make deploy-sitio-publico
deploy-sitio-publico: bundle-mcp-lambda
	@test -n "$(MCP_HTTP_TOKEN)" || (echo "Define MCP_HTTP_TOKEN (Bearer del MCP HTTP en simulación; conserva el valor actual del stack)"; exit 1)
	@cd backend && CDK_DEFAULT_REGION=$(REGION) AWS_DEFAULT_REGION=$(REGION) PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 deploy -c entorno=simulacion \
		-c mcp_http_token="$(MCP_HTTP_TOKEN)" \
		$(if $(filter 1,$(SITIO_DOMINIO_CDK)),-c sitio_dominio="$(or $(SITIO_DOMINIO),cards402.xyz)",) \
		--require-approval never

deploy-mcp-staging: bundle-mcp-lambda
	@test -n "$(MCP_HTTP_TOKEN)" || (echo "Define MCP_HTTP_TOKEN en el entorno (secreto Bearer del MCP HTTP)"; exit 1)
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 deploy -c entorno=staging -c mcp_http_token="$(MCP_HTTP_TOKEN)" --require-approval never

# Comercios: stack producción para instalar la app (sin cobro ni emisión real).
# Sin valores por defecto a propósito. Ver docs/INSTALACION_COMERCIO.md.
# TIENDAS_AUTORIZADAS: dominios canónicos *.myshopify.com separados por coma (todos, no solo el nuevo).
# OPERADORES_AUTORIZADOS: `sub` de cada operador; puede ir vacío solo antes de la primera instalación.
deploy-produccion-instalacion: bundle-mcp-lambda
	@test -n "$(MCP_HTTP_TOKEN)" || (echo "Define MCP_HTTP_TOKEN (ej. .tarjetitas-local/mcp-produccion-http-token)"; exit 1)
	@test -n "$(TIENDAS_AUTORIZADAS)" || (echo "Define TIENDAS_AUTORIZADAS=tienda.myshopify.com (dominio canónico)"; exit 1)
	@test "$(origin OPERADORES_AUTORIZADOS)" != "undefined" || (echo "Define OPERADORES_AUTORIZADOS=<sub> (vacío solo antes de la primera instalación)"; exit 1)
	@cd backend && CDK_DEFAULT_REGION=$(REGION) AWS_DEFAULT_REGION=$(REGION) PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 deploy -c entorno=produccion \
		-c tiendas_autorizadas="$(TIENDAS_AUTORIZADAS)" \
		-c operadores_autorizados="$(OPERADORES_AUTORIZADOS)" \
		-c mcp_http_token="$(MCP_HTTP_TOKEN)" --require-approval never

# Producción con piloto real (CoDi, emisión, QR) y bundle MCP. No uses deploy-produccion-instalacion
# después del piloto sin estos flags: dejaría OPERACION_REAL y MCP_HTTP_TOKEN en cero/vacío.
# PILOTO_VIGENCIA_HASTA: ISO-8601 UTC (ej. 2026-12-31T23:59:59Z).
# PILOTO_TOPE_* en centavos; por defecto 5000 / 10000 / 10000 (Monetta piloto acotado).
PILOTO_TOPE_TARJETA ?= 5000
PILOTO_TOPE_LOTE ?= 10000
PILOTO_TOPE_ACUMULADO ?= 10000

deploy-produccion-piloto: bundle-mcp-lambda
	@test -n "$(MCP_HTTP_TOKEN)" || (echo "Define MCP_HTTP_TOKEN=\$$(cat .tarjetitas-local/mcp-produccion-http-token)"; exit 1)
	@test -n "$(TIENDAS_AUTORIZADAS)" || (echo "Define TIENDAS_AUTORIZADAS=fakcei-n9.myshopify.com"; exit 1)
	@test "$(origin OPERADORES_AUTORIZADOS)" != "undefined" || (echo "Define OPERADORES_AUTORIZADOS=<sub del operador Shopify>"; exit 1)
	@test -n "$(PILOTO_VIGENCIA_HASTA)" || (echo "Define PILOTO_VIGENCIA_HASTA=...Z fin del piloto (UTC)"; exit 1)
	@cd backend && CDK_DEFAULT_REGION=$(REGION) AWS_DEFAULT_REGION=$(REGION) PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 deploy -c entorno=produccion \
		-c tiendas_autorizadas="$(TIENDAS_AUTORIZADAS)" \
		-c operadores_autorizados="$(OPERADORES_AUTORIZADOS)" \
		-c mcp_http_token="$(MCP_HTTP_TOKEN)" \
		-c operacion_real_habilitada=1 \
		-c cobro_real_habilitado=1 \
		-c emision_real_habilitada=1 \
		-c piloto_habilitado=1 \
		-c piloto_vigencia_hasta="$(PILOTO_VIGENCIA_HASTA)" \
		-c qr_habilitado=1 \
		-c tarifa_centavos=0 \
		-c tope_tarjeta_centavos=$(PILOTO_TOPE_TARJETA) \
		-c tope_lote_centavos=$(PILOTO_TOPE_LOTE) \
		-c tope_acumulado_centavos=$(PILOTO_TOPE_ACUMULADO) \
		--require-approval never

comercio-alta: setup
	@test -n "$(ENTORNO)" || (echo "Define ENTORNO=staging o ENTORNO=produccion"; exit 1)
	@test -n "$(TIENDA)" || (echo "Define TIENDA=su-tienda.myshopify.com"; exit 1)
	@test -n "$(CLIENT_ID)" || (echo "Define CLIENT_ID=<client_id de la app>"; exit 1)
	@$(PYTHON) scripts/comercios.py alta \
		--entorno "$(ENTORNO)" \
		--region "$(REGION)" \
		--tienda "$(TIENDA)" \
		--client-id "$(CLIENT_ID)" \
		$(if $(COBRO),--cobro "$(COBRO)",) \
		$(if $(EMISION),--emision "$(EMISION)",) \
		$(if $(NOMBRE),--nombre "$(NOMBRE)",) \
		$(if $(OPERADORES),--operador "$(OPERADORES)",) \
		$(if $(TOPE_TARJETA),--tope-tarjeta "$(TOPE_TARJETA)",) \
		$(if $(TOPE_LOTE),--tope-lote "$(TOPE_LOTE)",) \
		$(if $(TOPE_ACUMULADO),--tope-acumulado "$(TOPE_ACUMULADO)",)

comercio-aprobar-operador: setup
	@test -n "$(ENTORNO)" || (echo "Define ENTORNO=staging o ENTORNO=produccion"; exit 1)
	@test -n "$(TIENDA)" || (echo "Define TIENDA=su-tienda.myshopify.com"; exit 1)
	@$(PYTHON) scripts/comercios.py aprobar-operador \
		--entorno "$(ENTORNO)" \
		--region "$(REGION)" \
		--tienda "$(TIENDA)" \
		$(if $(SUB),--sub "$(SUB)",) \
		$(if $(CODIGO),--codigo "$(CODIGO)",)

comercio-solicitudes: setup
	@test -n "$(ENTORNO)" || (echo "Define ENTORNO=staging o ENTORNO=produccion"; exit 1)
	@test -n "$(TIENDA)" || (echo "Define TIENDA=su-tienda.myshopify.com"; exit 1)
	@$(PYTHON) scripts/comercios.py solicitudes \
		--entorno "$(ENTORNO)" \
		--region "$(REGION)" \
		--tienda "$(TIENDA)"

comercio-listar: setup
	@test -n "$(ENTORNO)" || (echo "Define ENTORNO=staging o ENTORNO=produccion"; exit 1)
	@$(PYTHON) scripts/comercios.py listar --entorno "$(ENTORNO)" --region "$(REGION)"

ci: setup
	@backend/.venv/bin/playwright install chromium
	@$(MAKE) test

test: setup
	@echo "==> Bundle MCP Lambda (requerido por las pruebas del stack)"
	@$(MAKE) bundle-mcp-lambda
	@echo "==> 1/4 pytest (backend + Playwright C1/C2)"
	@cd backend && .venv/bin/python -c "import playwright.sync_api" 2>/dev/null || { echo "ERROR: falta playwright en backend/.venv"; exit 1; }
	@cd backend && EXIGIR_PLAYWRIGHT=1 .venv/bin/pytest -q
	@echo "==> 2/4 monetta-plan (offline)"
	@$(PYTHON) scripts/monetta_connector.py plan >/dev/null
	@echo "==> 3/4 monetta-test (simulado, red bloqueada)"
	@$(PYTHON) scripts/monetta_connector.py test >/dev/null
	@echo "==> 4/4 CDK synth offline (simulacion, staging, produccion)"
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 synth -q -c entorno=simulacion -c mcp_http_token=synth-local
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 synth -q -c entorno=staging -c mcp_http_token=synth-local
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 synth -q -c entorno=produccion -c mcp_http_token=synth-local
	@echo "Todas las verificaciones pasaron."

verify: test
