# Auton — Self-Healing Kubernetes Platform

[![CI](https://github.com/d3vhex/Auton/actions/workflows/ci.yaml/badge.svg)](https://github.com/d3vhex/Auton/actions/workflows/ci.yaml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12+-blue.svg)](https://www.python.org/downloads/release/python-3120/)

**A self-hosted, single-node Kubernetes self-healing platform with an embedded LLM agent for operator interaction.**

Auton runs a local 7B model (Ollama + `qwen2.5-coder:7b-instruct`) on an AMD GPU inside a k3d cluster. It exposes an HTTP API and a self-contained web UI. The platform autonomously detects and repairs common Kubernetes failures (OOM, CrashLoop, stuck rollouts, replica loss) through deterministic playbooks — **not by asking the LLM what `kubectl` to run**. Every repair is policy-gated, audit-logged, and can require human approval. The LLM is only used for operator interactions (chat, diagnostics, exploration) and never for infrastructure mutations.

**Why this exists:** Most "AI ops" tools hand the model a shell and hope for the best. Auton separates *reasoning* (LLM) from *acting* (deterministic playbooks + RBAC). The result is a self-healing Kubernetes platform you can trust on a single box with an AMD GPU — no cloud, no external dependencies, no silent failures.

---

## Quick architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│  k3d cluster "ai-cluster" (single host, AMD GPU)                    │
│                                                                     │
│  ┌─────────────────┐    ┌───────────────────────────────────────┐  │
│  │  kube-system    │    │  auton (application)                  │  │
│  │  ├─ amdgpu-dp   │    │  ├─ ollama (GPU offload)             │  │
│  │  └─ Traefik     │    │  ├─ redis (queue + locks + budget)    │  │
│  │                 │    │  ├─ auton-api (HTTP + UI, producer)   │  │
│  └─────────────────┘    │  ├─ 2× auton-scanner (read-only)      │  │
│                         │  ├─ 2× auton-worker (playbooks, only  │  │
│                         │  │  writers, shares agent-workspace)   │  │
│                         │  ├─ auton-ops (LLM executor, read-only│  │
│                         │  │  by default, opt-in write scope)    │  │
│                         │  └─ n8n (workflow orchestration)      │  │
│                         └───────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
```

**Key separation of concerns:**

| Role | Pods | ServiceAccount | Can do |
|------|------|----------------|--------|
| API/UI | `auton` | `auton-api` | `patch` only `auton-model-config`, `auton-model`, `auton-policy` |
| Scanner | `auton-scanner` ×2 | `auton-scanner` | `get/list/watch` in `auton-apps` |
| Worker | `auton-worker` ×2 | `auton-worker` | Read + pod delete + Deployment patch/scale in `auton-apps` |
| LLM Executor | `auton-ops` ×1 | `auton-agent` | Read-only (opt-in write via `scripts/set-agent-writes.sh`) |

**RBAC is the security boundary.** No Python code can bypass it — none of the identities can read secrets, manage ServiceAccounts, touch Roles/RoleBindings, or delete PVCs/namespaces.

---

## Demo

> **Watch the self-healing loop:** Create an OOM workload → scanner detects → evidence collected → diagnosis generated → policy allows auto-repair → memory limit raised → workload healthy → incident `RESOLVED` → audit + learning recorded.

```bash
# 1. Start the cluster (or use existing)
./scripts/install.sh --create-cluster

# 2. Port-forward the API
kubectl -n auton port-forward svc/auton 8080:8080

# 3. Get the bearer token
TOKEN=$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)

# 4. Open the UI → http://localhost:8080/  (paste the token)

# 5. In another terminal, trigger the demo:
kubectl -n auton-apps apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-oom
  namespace: auton-apps
spec:
  replicas: 1
  selector:
    matchLabels: {app: demo-oom}
  template:
    metadata:
      labels: {app: demo-oom}
    spec:
      containers:
      - name: main
        image: busybox
        command: ["sh", "-c", "awk 'BEGIN {for(i=0;i<1000000000;i++) a[i]=i}'"]
        resources:
          limits:
            memory: "16Mi"
EOF

# 6. Watch the Incidents tab → auto-repair within ~30s
# 7. Clean up: kubectl -n auton-apps delete deploy demo-oom
```

![Incidents tab](docs/assets/incidents.png)
![Approvals tab](docs/assets/approvals.png)
![Tasks tab](docs/assets/tasks.png)

*(Screenshots are placeholders — replace with real captures from your run)*

---

## Quick start

```bash
# Fastest: idempotent installer with verification
./scripts/install.sh --create-cluster

# Or: just verify an existing cluster
./scripts/install.sh --verify
```

**What the installer does:**
1. Creates k3d cluster `ai-cluster` with GPU passthrough (`/dev/kfd`, `/dev/dri`)
2. Installs AMD GPU device plugin (`amd.com/gpu`)
3. Deploys namespaces, RBAC, Redis (password-protected queue), Ollama + model
4. Builds & imports `auton:local` image
5. Deploys API/UI, 2 scanners, 2 workers, LLM executor, n8n, Traefik ingress
6. Runs 29 verification checks (token, RBAC, provider, incidents, policy, learning, metrics, direct K8s transport)

**Manual steps** (if you want to see every layer): see [Manual sequence](#manual-sequence) below.

---

## Test results

| Test suite | Scope | Status |
|------------|-------|--------|
| **Unit tests** | 744 tests, no cluster | ✅ CI |
| **UI smoke** | Headless Chrome, no JS errors | ✅ CI |
| **Helm lint + chart sync** | Manifest drift prevention | ✅ CI |
| **Live API tests** | 45 tests, requires cluster + token | ✅ Local |
| **E2E (OOM self-heal)** | Creates real workload | ✅ Local |
| **GPU offload** | Requires AMD GPU + model | ✅ Local |
| **Install verify** | 29 checks on live cluster | ✅ Local |

> **Note:** The 63 live/E2E/GPU/install tests in `test_qa_comprehensive.py` require a running k3d cluster with AMD GPU, Ollama model, Redis, and auth token (`AUTON_LIVE_TESTS=1`). They are intentionally excluded from GitHub Actions CI (`--ignore=tests/test_qa_comprehensive.py`) because CI runners lack GPU and cluster infrastructure. Run them locally with `make test-live`, `make test-e2e`, etc.

Run locally:

```bash
# Unit tests only (no cluster, default)
make test

# Live API tests (requires running cluster + token)
export AGENT_API_TOKEN=$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)
make test-live

# E2E destructive tests
make test-e2e

# UI smoke tests
make test-ui

# All quality gates
make check
```

---

## Evaluation (7B model)

| Category | Tasks | Passed | Notes |
|----------|-------|--------|-------|
| Coding (Python, JS, HTML) | 8 | 6–7 | Varies per run; checks run produced code |
| K8s inspect | 1 | 1 | Requires live cluster |
| n8n list | 1 | 1 | Requires n8n API key |
| Pod triage | 1 | 1 | Creates/deletes bad Deployment |
| Deploy health | 1 | 1 | Requires live cluster |

Run: `cd mcp && python eval/run_eval.py` (wipes `eval-workspace/` per task).

---

## Documentation

| Document | Purpose |
|----------|---------|
| [DESIGN.md](docs/DESIGN.md) | Why deterministic playbooks, RBAC boundary, fail-closed, separate pods, no LLM in repair path |
| [LIMITATIONS.md](docs/LIMITATIONS.md) | Threat model: 7B risks, token storage, TLS, single-node, no rate limiting |
| [mcp/README.md](mcp/README.md) | Agent internals: MCP tools, audit, incidents, approvals, learning, policy, queue |
| [charts/auton-chart/README.md](charts/auton-chart/README.md) | Helm chart values, remote providers, multi-node, adoption |

---

## Manual sequence (for learning)

```bash
# 1. Cluster with GPU passthrough
k3d cluster create ai-cluster \
  -v /dev/kfd:/dev/kfd -v /dev/dri:/dev/dri \
  -p "80:80@loadbalancer"

# 2. GPU device plugin
kubectl apply -f yamls/k8s-ds-amdgpu-dp.yaml

# 3. Namespaces, API token, RBAC, model config
kubectl apply -f yamls/namespace.yaml
kubectl apply -f yamls/auton-apps.yaml
kubectl -n auton create secret generic auton-api-token \
  --from-literal=token="$(openssl rand -hex 24)"
kubectl apply -f yamls/auton-rbac.yaml
kubectl apply -f yamls/auton-model.yaml

# 4. Ollama + model (GPU offload)
kubectl apply -f yamls/ollama-deployment.yaml
kubectl -n auton rollout status deploy/ollama
kubectl -n auton exec deploy/ollama -- ollama pull qwen2.5-coder:7b-instruct

# 5. Build + import agent image, deploy queue, API, scanners, workers, executor
docker build -t auton:local ./mcp
k3d image import auton:local -c ai-cluster
kubectl apply -f yamls/redis.yaml
kubectl apply -f yamls/agent-deployment.yaml
kubectl apply -f yamls/auton-ops-deployment.yaml
kubectl apply -f yamls/auton-scanner-deployment.yaml
kubectl apply -f yamls/auton-worker-deployment.yaml
kubectl -n auton rollout status deploy/redis
kubectl -n auton rollout status deploy/auton
kubectl -n auton rollout status deploy/auton-ops
kubectl -n auton rollout status deploy/auton-scanner
kubectl -n auton rollout status deploy/auton-worker

# 6. n8n + ingress
kubectl apply -f yamls/n8n-deployment.yaml
kubectl apply -f yamls/ingress.yaml
```

---

## The chart is the source of truth

`charts/auton-chart` describes every Kubernetes object; `yamls/` is the **generated** artifact. Edit the chart, not the manifests.

```bash
# Change charts/auton-chart/templates/*.yaml or values.yaml, then:
./scripts/sync-yamls.sh          # Rewrite yamls/ from the chart (needs helm)
./scripts/sync-yamls.sh --check  # Fail if yamls/ drifted from the chart
```

Each generated file starts with a `GENERATED — DO NOT EDIT` banner, and `yamls/.chart-stamp` records the checksum of the chart inputs and every generated file. Three things keep the two in sync:
- `mcp/tests/test_manifests.py` fails when chart changed without regeneration
- `scripts/install.sh` refuses to install drifted manifests (`--sync` regenerates first)
- Layout is a single source of truth in `scripts/sync-yamls.py`

`charts/auton-chart/values-k3d.yaml` is the lab overlay (`auton:local`, `local-path`, Ollama/n8n/ingress enabled, resource requests). Two files in `yamls/` are **not** generated: `k8s-ds-amdgpu-dp.yaml` (AMD GPU device plugin) and `gpu-test.yaml` (one-shot `rocminfo` smoke test).

---

## Helm (Docker Hub images)

```bash
helm install auton oci://registry-1.docker.io/d3vhec/auton-chart \
  --version 0.3.0 --namespace auton --create-namespace \
  --set agent.auth.token="$(openssl rand -hex 24)"
```

From a checkout: `helm install auton ./charts/auton-chart ...` works the same way.
The chart creates namespaces, RBAC, audit PVC, queue, API, scanners, repair workers, LLM executor, and optionally Ollama (with model-pull Job), n8n and ingress.

To publish your own build:
```bash
DOCKERHUB_USER=<user> DOCKERHUB_TOKEN=<token> ./scripts/publish.sh
```
`--no-push` only builds the image and packages the chart (`dist/`).

---

## Architecture details

See the [Architecture](#architecture-details) section above for the ASCII diagram and component table.

**Four identities, one per pod role** (`yamls/auton-rbac.yaml`):

| ServiceAccount | May do |
|---|---|
| `auton-api` | `patch` exactly `configmaps/auton-model-config` + `configmaps/auton-policy` + `secrets/auton-model` |
| `auton-scanner` | `get/list/watch` in `auton-apps` |
| `auton-worker` | Read + delete pods + patch/scale Deployments in `auton-apps` |
| `auton-agent` | Read in `auton` + `auton-apps` + cluster read-only (opt-in write) |

**RBAC, not the Python code, is the boundary.** None of them can read `secrets`, manage `serviceaccounts`, touch Roles/RoleBindings or delete PVCs/namespaces.

**Direct Kubernetes API over HTTPS** (`mcp/k8s_api.py`, stdlib only) — no `kubectl` fork per call. kubectl stays as a **logged, counted fallback**: if the direct path fails, the call falls back and says so (`[k8s] using kubectl for …` in pod logs, counters in `/tasks/stats` and `auton_k8s_transport_total`). A refusal (`403`) is never retried with kubectl.

---

## Components

| Manifest (`yamls/`) | Namespace | What it creates | Image | Service |
|---|---|---|---|---|
| `k8s-ds-amdgpu-dp.yaml` | `kube-system` | `amdgpu-device-plugin-daemonset` (registers `amd.com/gpu`) | `rocm/k8s-device-plugin@sha256:253ff589cf1e2ae5486fbbcc24e29b529f90d67732edfdaf582731652c42ad69` | — |
| `gpu-test.yaml` | `auton` | One-shot `rocminfo` pod (GPU smoke test) | `rocm/rocm-terminal:v6.2` | — |
| `namespace.yaml` | — | `auton` namespace | — | — |
| `auton-apps.yaml` | — | `auton-apps` namespace + quota + LimitRange | — | — |
| `auton-rbac.yaml` | `auton`, `auton-apps` | 4 SAs + Roles/Bindings + cluster read-only | — | — |
| `auton-rbac-write.yaml` | `auton`, `auton-apps` | Executor's write Role + bindings — **opt-in** | — | — |
| `auton-policy.yaml` | `auton` | Repair policy ConfigMap `auton-policy` (mode + `policy.json`) | — | — |
| `ollama-deployment.yaml` | `auton` | Ollama Deployment + PVC + **ClusterIP** | `ollama/ollama:0.5.7` | `ollama-service:11434` |
| `redis.yaml` | `auton` | Queue Deployment (password required) + AOF PVC + **ClusterIP** | `redis:7.2-alpine` | `redis:6379` |
| `agent-deployment.yaml` | `auton` | API + UI Deployment + workspace PVC + **ClusterIP** | `auton:local` (built from `mcp/`) | `auton:8080` |
| `auton-scanner-deployment.yaml` | `auton` | 2 read-only scanners (K8s watch + polling fallback) | `auton:local` | — |
| `auton-worker-deployment.yaml` | `auton` | 2 repair workers (shares `agent-workspace`) | `auton:local` | — |
| `auton-ops-deployment.yaml` | `auton` | LLM executor `agent_worker.py` (shares `agent-workspace`) | `auton:local` | — |
| `n8n-deployment.yaml` | `auton` | n8n Deployment + PVC + **ClusterIP** | `docker.n8n.io/n8nio/n8n:1.78.1` | `n8n:5678` |
| `ingress.yaml` | `auton` | Traefik `IngressRoute` (`auton`/`agent`, `ollama`, `n8n`) | — | 80 |

All PVCs use the k3s `local-path` provisioner (survives pod restarts, not cluster deletion). Every Deployment uses `strategy: Recreate` because `agent-workspace` and `redis-data` are `ReadWriteOnce`.

---

## Secrets

| Secret | Key | Used by | Notes |
|---|---|---|---|
| `auton-api-token` | `token` | API, scanners, workers, executor, n8n | Bearer token for all protected endpoints; passed to n8n, workers, executor |
| `auton-redis` | `password` | Queue server + all clients | **Required** (≥16 chars, `[A-Za-z0-9_-]`); mounted at `/etc/auton-redis/password`, never in argv/env; `scripts/rotate-redis-password.sh` |
| `n8n-api` | `api-key` | Executor | n8n public-API key; read per call, rotation needs no restart |
| `auton-model` | `api-key` | Executor, API `/provider/test` | Key for active remote provider (empty for Ollama); written by `scripts/set-provider.sh`, read per call |

---

## Repository layout

```
.
├── .github/workflows/ci.yaml      # CI pipeline
├── AGENTS.md                      # Runbook for this repo (authoritative)
├── LICENSE                        # MIT
├── Makefile                       # make test, test-live, test-e2e, lint, verify, build...
├── README.md                      # This file
├── charts/
│   └── auton-chart/               # Helm chart (source of truth)
│       ├── Chart.yaml
│       ├── values.yaml
│       ├── values-k3d.yaml        # Lab overlay
│       ├── templates/             # All K8s objects
│       └── README.md
├── docs/
│   ├── DESIGN.md                  # Design decisions & rationale
│   ├── LIMITATIONS.md             # Threat model & known limits
│   └── assets/                    # Screenshots, diagrams
├── mcp/
│   ├── agent_service.py           # HTTP API + UI server
│   ├── agent_core.py              # Agent loop + MCP client
│   ├── agent_server.py            # MCP stdio server (34 tools)
│   ├── agent_worker.py            # LLM executor (ops queue consumer)
│   ├── k8s_api.py                 # Direct K8s HTTPS transport
│   ├── k8s_ops.py                 # K8s vocabulary (get/patch/scale/exec/...)
│   ├── k8s_tools.py               # MCP tools with audit gate
│   ├── ops_controller.py          # Autonomous ops loop (scanner → worker)
│   ├── playbooks.py               # Deterministic repair playbooks
│   ├── incidents.py               # Incident Manager v2 (13 states)
│   ├── approvals.py               # Approval store (pending/approved/...)
│   ├── policy.py                  # Policy engine (modes, tiers, actions)
│   ├── learning.py                # Learning stage (outcomes → profiles → adaptations)
│   ├── metrics.py                 # Prometheus /metrics (stdlib only)
│   ├── provider_admin.py          # Provider CRUD + validation
│   ├── audit.py                   # Write-ahead audit log (JSONL + SQLite)
│   ├── evidence.py                # Evidence collector (no secret reads)
│   ├── diagnosis.py               # 18 deterministic root causes
│   ├── planner.py                 # Repair plan generator
│   ├── task_store.py              # Redis queue (repair/agent, locks, lease)
│   ├── watcher.py                 # K8s watch streams (stdlib)
│   ├── ops_queue.py               # Queue abstraction (redis/memory)
│   ├── ops_scanner.py             # Scanner logic
│   ├── ops_worker.py              # Worker logic
│   ├── n8n_tools.py               # n8n API client (stdlib HTTP)
│   ├── llm.py                     # Provider layer (ollama/openai/gemini/anthropic/custom)
│   ├── approvals.py               # Approval store
│   ├── audit.py                   # Audit log
│   ├── UI/
│   │   └── index.html             # Self-contained UI (no bundler, no CDN)
│   ├── tests/                     # 744 unit + 67 live tests
│   ├── requirements.txt
│   └── Dockerfile
├── scripts/
│   ├── install.sh                 # Idempotent installer + --verify
│   ├── sync-yamls.sh              # Chart → yamls/ generator
│   ├── set-provider.sh            # Switch provider (ollama/openai/...)
│   ├── set-agent-writes.sh        # Opt-in executor write scope
│   ├── rotate-redis-password.sh   # Rotate queue password
│   ├── rotate-n8n-api-key.sh      # Rotate n8n API key
│   └── publish.sh                 # Build/push image + chart to Docker Hub
├── yamls/                         # Generated manifests (do not edit)
│   ├── .chart-stamp               # Checksum of chart + generated files
│   ├── k8s-ds-amdgpu-dp.yaml      # Hand-written: GPU device plugin
│   └── gpu-test.yaml              # Hand-written: rocminfo smoke test
└── .pre-commit-config.yaml        # Linting hooks
```

---

## Contributing

1. Run `make check` locally (lint + verify + unit tests).
2. For live tests: `AUTON_LIVE_TESTS=1` + running cluster with port-forwards.
3. Never edit `yamls/` directly — change the Helm chart and run `./scripts/sync-yamls.sh`.
3. Add tests for new behavior; don't weaken existing assertions to make them pass.
4. UI stays self-contained: no bundler, no CDN, no external assets.

---

## License

MIT — see [LICENSE](LICENSE).
