.PHONY: test test-live test-e2e test-ui test-gpu test-install check demo-oom demo-crashloop demo-approval demo-protected demo-cleanup lint

# Default: unit tests only (no cluster needed)
test:
	cd mcp && /home/ogiv/.venvs/auton-agent/bin/python -m pytest tests/ -q --ignore=tests/test_qa_comprehensive.py

PY := /home/ogiv/.venvs/auton-agent/bin/python

# Live API tests (requires running cluster + token)
test-live:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	cd mcp && $(PY) -m pytest tests/test_qa_comprehensive.py -q -m "live and not e2e and not gpu and not install"

# E2E destructive tests (creates real workloads)
test-e2e:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	cd mcp && $(PY) -m pytest tests/test_qa_comprehensive.py -q -m "e2e"

# GPU tests
test-gpu:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	cd mcp && $(PY) -m pytest tests/test_qa_comprehensive.py -q -m "gpu"

# Install verification tests
test-install:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	cd mcp && $(PY) -m pytest tests/test_qa_comprehensive.py -q -m "install"

# UI contract tests (headless Chrome)
test-ui:
	cd mcp && $(PY) -m pytest tests/test_ui_smoke.py -v

# All quality gates
check:
	cd mcp && $(PY) -m pre_commit run --all-files
	shellcheck -x scripts/*.sh
	yamllint -c .yamllint.yaml yamls/
	helm lint charts/auton-chart
	scripts/sync-yamls.sh --check

# Demo scenarios (require cluster + token)
demo-oom:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	./scripts/demos/demo-oom.sh

demo-crashloop:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	./scripts/demos/demo-crashloop.sh

demo-approval:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	./scripts/demos/demo-approval.sh

demo-protected:
	@test -n "$(AGENT_API_TOKEN)" || (echo "AGENT_API_TOKEN not set" && exit 1)
	./scripts/demos/demo-protected.sh

demo-cleanup:
	./scripts/demos/demo-cleanup.sh

# Run eval harness (requires live Ollama)
eval:
	cd mcp && python eval/run_eval.py

# Lint only
lint:
	cd mcp && python -m pre_commit run --all-files
	shellcheck -x scripts/*.sh
	yamllint -c .yamllint.yaml yamls/

# Rebuild and import agent image
build-image:
	docker build -t auton:local ./mcp
	k3d image import auton:local -c ai-cluster
	kubectl -n auton rollout restart deploy/auton deploy/auton-ops deploy/auton-scanner deploy/auton-worker

# Port-forward helper
port-forward:
	kubectl -n auton port-forward svc/auton 8080:8080

# Get token helper
get-token:
	@kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d

# Install with cluster creation
install:
	./scripts/install.sh --create-cluster

# Verify existing cluster
verify:
	./scripts/install.sh --verify

# Sync manifests from chart
sync-yamls:
	./scripts/sync-yamls.sh

# Check manifest drift
check-drift:
	./scripts/sync-yamls.sh --check
