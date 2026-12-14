PYTHON := $(shell if [ -x backend/.venv/bin/python ]; then echo backend/.venv/bin/python; elif command -v python3.12 >/dev/null 2>&1; then command -v python3.12; else command -v python3; fi)
DEMO_PORT ?= 8765
MONETTA_CONFIRM ?=

.PHONY: help setup test verify demo monetta-plan monetta-test monetta-connect monetta-stop

help:
	@echo "Comandos disponibles en Tarjetitas:"
	@echo "  make setup           Prepara entorno virtual aislado en backend/.venv"
	@echo "  make demo            Arranca servidor local en loopback (http://127.0.0.1:$(DEMO_PORT)/demo) sin AWS/Shopify/banco"
	@echo "  make test            Ejecuta pytest completo, monetta-plan, monetta-test y síntesis CDK offline"
	@echo "  make monetta-plan    Diagnóstico offline de conexión a Monetta staging (sin red ni credenciales)"
	@echo "  make monetta-test    Ensaya el conector de staging con adaptadores simulados y red bloqueada"
	@echo "  make monetta-connect Conecta exclusivamente monetta-staging.myshopify.com (requiere activación explícita)"
	@echo "  make monetta-stop    Detiene el servidor local de staging y el túnel temporal"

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

test: setup
	@echo "==> 1/4 pytest (backend + Playwright C1/C2)"
	@cd backend && .venv/bin/python -c "import playwright.sync_api" 2>/dev/null || { echo "ERROR: falta playwright en backend/.venv"; exit 1; }
	@cd backend && EXIGIR_PLAYWRIGHT=1 .venv/bin/pytest -q
	@echo "==> 2/4 monetta-plan (offline)"
	@$(PYTHON) scripts/monetta_connector.py plan >/dev/null
	@echo "==> 3/4 monetta-test (simulado, red bloqueada)"
	@$(PYTHON) scripts/monetta_connector.py test >/dev/null
	@echo "==> 4/4 CDK synth offline (simulacion, staging, produccion)"
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 synth -q -c entorno=simulacion
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 synth -q -c entorno=staging
	@cd backend && PATH="$$PWD/.venv/bin:$$PATH" npx --yes aws-cdk@2 synth -q -c entorno=produccion
	@echo "Todas las verificaciones pasaron."

verify: test
