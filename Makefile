# Auton Platform Makefile
# =======================
# Run 'make help' to see all available targets.

.PHONY: help setup test test-unit test-live test-e2e test-gpu test-install test-ui lint verify build sync-yamls clean

# Default target
help:
	@echo "Auton Platform - Test and Build Targets"
	@echo "========================================"
	@echo ""
	@echo "Test targets:"
	@echo "  make test          - Run unit tests only (no cluster required, default)"
	@echo "  make test-unit     - Alias for test"
	@echo "  make test-live     - Run live API tests (requires cluster + AUTON_LIVE_TESTS=1)"
	@echo "  make test-e2e      - Run E2E/destructive tests (creates workloads)"
	@echo "  make test-gpu      - Run GPU/Ollama tests (requires AMD GPU)"
	@echo "  make test-install  - Run install verification (requires helm, kubectl)"
	@echo "  make test-ui       - Run UI smoke tests (requires headless Chrome)"
	@echo "  make test-all      - Run all live tests (requires full cluster setup)"
	@echo ""
	@echo "Quality gates:"
	@echo "  make lint          - Run all linters (pre-commit, shellcheck, hadolint, yamllint)"
	@echo "  make verify        - Run verify checks (helm lint, chart sync)"
	@echo "  make check         - Run lint + verify + unit tests"
	@echo ""
	@echo "Build & Deploy:"
	@echo "  make build         - Build agent Docker image (auton:local)"
	@echo "  make sync-yamls    - Regenerate yamls/ from Helm chart"
	@echo "  make install       - Full cluster install (scripts/install.sh)"
	@echo ""
	@echo "Maintenance:"
	@echo "  make clean         - Clean test artifacts and caches"

# ---------------------------------------------------------------------------
# Test Targets
# ---------------------------------------------------------------------------

# Unit tests (hermetic, no cluster required)
test test-unit:
	cd mcp && /home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/ -q --ignore=tests/test_qa_comprehensive.py

# Live API tests - require running cluster with port-forwards and auth token
# Usage: make test-live AGENT_API_TOKEN=<token>  OR  export AGENT_API_TOKEN=<token> && make test-live
test-live:
	@test -n "$(AGENT_API_TOKEN)" || test -n "$$AGENT_API_TOKEN" || (echo "Error: AGENT_API_TOKEN required (set env var or pass as make arg)" && exit 1)
	cd mcp && AUTON_LIVE_TESTS=1 AGENT_API_TOKEN="$(or $(AGENT_API_TOKEN),$$AGENT_API_TOKEN)" \
		AGENT_WORKSPACE=/tmp/qa-workspace OLLAMA_HOST=http://localhost:11434 \
		AGENT_AUTH_DISABLED=0 \
		/home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/test_qa_comprehensive.py -v \
		-k "not agent and not e2e and not gpu and not ui"

# E2E/destructive tests - create/modify workloads in auton-apps
test-e2e:
	@test -n "$(AGENT_API_TOKEN)" || test -n "$$AGENT_API_TOKEN" || (echo "Error: AGENT_API_TOKEN required (set env var or pass as make arg)" && exit 1)
	cd mcp && AUTON_LIVE_TESTS=1 AGENT_API_TOKEN="$(or $(AGENT_API_TOKEN),$$AGENT_API_TOKEN)" \
		AGENT_WORKSPACE=/tmp/qa-workspace OLLAMA_HOST=http://localhost:11434 \
		AGENT_AUTH_DISABLED=0 \
		/home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/test_qa_comprehensive.py -v \
		-k "e2e"

# GPU tests - require AMD GPU and loaded Ollama model
test-gpu:
	@test -n "$(AGENT_API_TOKEN)" || test -n "$$AGENT_API_TOKEN" || (echo "Error: AGENT_API_TOKEN required (set env var or pass as make arg)" && exit 1)
	cd mcp && AUTON_LIVE_TESTS=1 AGENT_API_TOKEN="$(or $(AGENT_API_TOKEN),$$AGENT_API_TOKEN)" \
		AGENT_WORKSPACE=/tmp/qa-workspace OLLAMA_HOST=http://localhost:11434 \
		AGENT_AUTH_DISABLED=0 \
		/home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/test_qa_comprehensive.py -v \
		-k "gpu"

# Install verification - requires helm, kubectl, cluster access
test-install:
	@test -n "$(AGENT_API_TOKEN)" || test -n "$$AGENT_API_TOKEN" || (echo "Error: AGENT_API_TOKEN required (set env var or pass as make arg)" && exit 1)
	cd mcp && AUTON_LIVE_TESTS=1 AGENT_API_TOKEN="$(or $(AGENT_API_TOKEN),$$AGENT_API_TOKEN)" \
		AGENT_WORKSPACE=/tmp/qa-workspace OLLAMA_HOST=http://localhost:11434 \
		AGENT_AUTH_DISABLED=0 \
		/home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/test_qa_comprehensive.py -v \
		-k "install"

# UI smoke tests - requires headless Chrome
test-ui:
	@test -n "$(AGENT_API_TOKEN)" || test -n "$$AGENT_API_TOKEN" || (echo "Error: AGENT_API_TOKEN required (set env var or pass as make arg)" && exit 1)
	cd mcp && AUTON_LIVE_TESTS=1 AGENT_API_TOKEN="$(or $(AGENT_API_TOKEN),$$AGENT_API_TOKEN)" \
		AGENT_WORKSPACE=/tmp/qa-workspace OLLAMA_HOST=http://localhost:11434 \
		AGENT_AUTH_DISABLED=0 \
		/home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/test_qa_comprehensive.py -v \
		-k "ui"

# All live tests (slow, requires full setup)
test-all:
	@test -n "$(AGENT_API_TOKEN)" || test -n "$$AGENT_API_TOKEN" || (echo "Error: AGENT_API_TOKEN required (set env var or pass as make arg)" && exit 1)
	cd mcp && AUTON_LIVE_TESTS=1 AGENT_API_TOKEN="$(or $(AGENT_API_TOKEN),$$AGENT_API_TOKEN)" \
		AGENT_WORKSPACE=/tmp/qa-workspace OLLAMA_HOST=http://localhost:11434 \
		AGENT_AUTH_DISABLED=0 \
		/home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/test_qa_comprehensive.py -v

# ---------------------------------------------------------------------------
# Quality Gates
# ---------------------------------------------------------------------------

# Run all linters
lint:
	@echo "=== pre-commit hooks ==="
	cd mcp && /home/ogiv/.venvs/auton-agent/bin/python -m pre_commit run --all-files || true
	@echo "=== shellcheck (scripts/*.sh) ==="
	@if command -v shellcheck >/dev/null 2>&1; then \
		shellcheck scripts/*.sh; \
	else \
		echo "shellcheck not installed, skipping"; \
	fi
	@echo "=== hadolint (mcp/Dockerfile) ==="
	@if command -v hadolint >/dev/null 2>&1; then \
		hadolint mcp/Dockerfile; \
	else \
		echo "hadolint not installed, skipping"; \
	fi
	@echo "=== yamllint (yamls/) ==="
	@if command -v yamllint >/dev/null 2>&1; then \
		yamllint -c .yamllint.yaml yamls/; \
	else \
		echo "yamllint not installed, skipping"; \
	fi
	@echo "=== helm lint ==="
	@if command -v helm >/dev/null 2>&1; then \
		helm lint charts/auton-chart; \
	else \
		echo "helm not installed, skipping"; \
	fi

# Verify checks (manifest drift, etc.)
verify:
	@echo "=== helm lint ==="
	@if command -v helm >/dev/null 2>&1; then \
		helm lint charts/auton-chart; \
	else \
		echo "helm not installed, skipping"; \
	fi
	@echo "=== chart sync check ==="
	@if command -v helm >/dev/null 2>&1; then \
		bash scripts/sync-yamls.sh --check; \
	else \
		echo "helm not installed, skipping"; \
	fi

# Combined check (lint + verify + unit tests)
check: lint verify test-unit

# ---------------------------------------------------------------------------
# Build & Deploy
# ---------------------------------------------------------------------------

# Build agent Docker image
build:
	docker build -t auton:local ./mcp
	k3d image import auton:local -c ai-cluster

# Regenerate yamls/ from Helm chart
sync-yamls:
	bash scripts/sync-yamls.sh

# Full cluster install
install:
	bash scripts/install.sh

# ---------------------------------------------------------------------------
# Maintenance
# ---------------------------------------------------------------------------

clean:
	rm -rf mcp/.pytest_cache mcp/__pycache__ mcp/tests/__pycache__
	rm -rf /tmp/qa-workspace /tmp/agent-workspace-* /tmp/agent-audit-* /tmp/agent-learn-*
	docker system prune -f

# ---------------------------------------------------------------------------
# Variables with defaults
# ---------------------------------------------------------------------------

AGENT_API_TOKEN ?=
AGENT_WORKSPACE ?= /tmp/qa-workspace
OLLAMA_HOST ?= http://localhost:11434
AGENT_AUTH_DISABLED ?= 0
AUTON_LIVE_TESTS ?= 0
