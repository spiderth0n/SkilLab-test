PY ?= python3
VENV ?= .venv
BIN := $(VENV)/bin

.PHONY: help install test lint cov run demo site mcp chat replin-demo baselines clean

help: ## show this help
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

install: ## venv + editable install + dev tools
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q -e ".[dev]"

test: ## run the test suite (offline)
	$(BIN)/pytest -q

cov: ## tests with coverage
	$(BIN)/pytest -q --cov=skillab_test --cov-report=term

lint: ## ruff
	$(BIN)/ruff check .

run: ## HTTP API + dashboard on http://127.0.0.1:8787
	$(BIN)/skillab-test serve

demo: ## offline demo: test the examples and build the dashboard in skillab-demo/
	$(BIN)/skillab-test demo --out skillab-demo

site: ## dashboard for the monorepo Pages site (publish site/ under /test/)
	$(BIN)/skillab-test demo --examples examples --out site

chat: ## conversational mode
	$(BIN)/skillab-test chat

mcp: ## MCP server on stdio
	$(BIN)/skillab-test-mcp

baselines: ## regenerate examples/baselines (used by the action self-test)
	$(BIN)/python scripts/make_baselines.py

replin-demo: ## package the MCP server with Replin (needs the replin CLI)
	for t in claude_desktop generic_mcp android_shell ios_shell; do \
		replin convert replin/sample-manifest.json --target $$t --out replin-out || exit 1; \
	done

clean: ## remove generated output
	rm -rf .skillab skillab-report skillab-demo demo-out site replin-out build dist *.egg-info .pytest_cache .ruff_cache .coverage
