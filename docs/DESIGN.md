# Design Decisions

This document records the major architectural choices in Auton, the problem each addresses, alternatives considered, and the trade-offs accepted. It exists so that future maintainers (and reviewers) can understand *why* the system looks the way it does without reverse-engineering from code.

---

## 1. Deterministic Playbooks, Not LLM-Driven Repair

**Problem:** An LLM choosing `kubectl` commands is non-deterministic, unreviewable, and dangerous in production.

**Decision:** The repair path (scanner → worker) uses zero LLM calls. The scanner maps pod/Deployment/PVC symptoms to a fixed set of root causes (`oom`, `crashloop`, `stuck`, `rollout`, `replicas_zero`). Each cause has exactly one playbook in `playbooks.py` with a predetermined action (scale, patch limit, delete pod, rollout restart). The LLM is only in `auton-ops` for the *operator-facing* queue (chat, diagnostics, exploration).

**Alternatives considered:**
- LLM proposes plan, human approves → still non-deterministic, plan quality varies with prompt/model
- LLM with constrained tool set → prompt injection risk, hallucinated flags, no auditability

**Trade-off accepted:** New failure modes require a new playbook + test, not just a prompt change. This is intentional: the platform must not silently expand its blast radius.

**Where the LLM *is* used:**
- `/run` endpoint (operator chat, file ops, exploration)
- `/provider/test` (model health check)
- `n8n` webhook pipeline (async operator task)
- Optional advisory diagnosis (`AGENT_OPS_LLM_DIAGNOSIS=1`) — never gates a repair

---

## 2. RBAC Is the Security Boundary, Not Tool Code

**Problem:** Tool-level guards can be bypassed (bugs, prompt injection, direct `kubectl` exec).

**Decision:** Every mutation goes through `audit.begin()` → direct K8s API (or kubectl fallback) → `audit.finish()`. The *only* thing that prevents `auton-api` from deleting a pod is that its Role lacks `delete pods`. The *only* thing that prevents `auton-worker` from reading secrets is that its Role lacks `get secrets`. The Python code assumes the API server will enforce RBAC; it does not re-implement authorization.

**Evidence in code:**
- `k8s_tools.py`: namespace allowlist + `AGENT_K8S_WRITE` gate, but the real enforcement is the Role
- `audit.py`: fail-closed — if the audit record cannot be written, the mutation is refused *before* the API call
- `yamls/auton-rbac.yaml`: four ServiceAccounts, each with minimal verbs on minimal resources

**Trade-off accepted:** A bug in the tool code that tries an unauthorized verb returns `403 Forbidden` from the API server — the correct behavior. The tool code does not need to know *why* it's forbidden.

---

## 3. Fail-Closed Policy & Audit

**Problem:** A missing or malformed policy document should not default to "allow everything."

**Decision:** Policy document (`ConfigMap auton-policy`) is read **per decision** from a projected volume. If the volume is missing, unreadable, or the JSON is invalid (including an array where an object is expected), the effective mode is `disabled` and every decision is a denial. Same for audit: `audit.begin()` must succeed (JSONL append + fsync + SQLite index) before `kubectl` runs. If the audit directory is unwritable, the mutation is refused.

**Trade-off accepted:** A misconfigured policy or full audit disk stops all repairs. This is safer than silently operating without policy or audit trail.

---

## 4. Four Pod Roles, Four ServiceAccounts

**Problem:** A single over-privileged identity conflates "read cluster state" with "mutate workloads" with "run LLM."

**Decision:** Separate identities with non-overlapping verbs:

| Role | Pods | ServiceAccount | Verbs | Namespaces |
|------|------|----------------|-------|------------|
| API/UI | `auton` | `auton-api` | `patch` (3 named objects) | `auton` |
| Scanner | `auton-scanner` ×2 | `auton-scanner` | `get/list/watch` | `auton-apps` |
| Worker | `auton-worker` ×2 | `auton-worker` | read + `delete pods` + `patch/scale deployments` | `auton-apps` |
| LLM Executor | `auton-ops` ×1 | `auton-agent` | read-only (opt-in write) | `auton`, `auton-apps` |

The LLM executor is read-only by default (`agent.allowWrites=false`). Write scope is an explicit opt-in (`scripts/set-agent-writes.sh --enable`) that adds a Role + Binding **and** flips `AGENT_K8S_WRITE=1` on the Deployment. Both halves change atomically — either the executor can write (RBAC + env) or it cannot.

**Why not merge Scanner + Worker?**
- Scanner is read-only; Worker is the only writer. If they shared a ServiceAccount, a bug in the scanner could mutate.
- Two scanner replicas collapse duplicate findings via the queue's idempotency key.
- Two worker replicas repair *different* workloads in parallel; same workload is serialized by `auton:lock:{ns}/{resource}`.

**Why not merge API + Executor?**
- The API is a producer (enqueues tasks). The executor is a consumer (runs LLM). If the API pod is compromised, it cannot run arbitrary LLM tasks — it can only enqueue them.
- The executor shares `agent-workspace` PVC with workers so audit/incident files are the same ones the API reads.

---

## 5. Two Queues, Resource-Level Locks, Task Leases

**Problem:** A single queue mixes critical repairs with operator chats; a crashed worker loses its task; concurrent repairs on the same resource race.

**Decision:**
- **`repair` queue** (critical/normal streams) — scanner → worker. Critical findings (OOM, unschedulable) go to `repair:critical`; others to `repair:normal`.
- **`agent` queue** — API/n8n → executor. Operator tasks.
- **Per-resource lock** (`auton:lock:{ns}/{resource}`) serializes the same workload; different workloads run in parallel.
- **Task lease (300s)** — a crashed worker's task becomes recoverable via `TaskStore.recover()`.
- **Retry on same incident** — a repair retry reuses the incident ID; a new occurrence after resolution creates a new incident linked by `recurrence_ids`.

**No silent fallback:** `AGENT_QUEUE=redis` with unreachable Redis → API refuses to start. `AGENT_QUEUE=memory` is only for local dev/tests.

---

## 6. Direct Kubernetes API + Observable kubectl Fallback

**Problem:** `kubectl` fork per call is slow, leaks credentials in argv, and hides failures.

**Decision:** Every pod talks to the API server directly over HTTPS using `mcp/k8s_api.py` (stdlib `urllib` + `ssl` + `json`). No `kubernetes` client library, no forked process per call.

**Fallback rules (strict):**
1. RBAC is still the boundary — a `403` is the final answer, never retried with kubectl.
2. Fallback is **logged** (`[k8s] using kubectl for …`) and **counted** (`k8s_api.COUNTERS` → `/tasks/stats` → `watchers[].transport` and `auton_k8s_transport_total`).
3. Fallback is never silent — if you see the log line, something is wrong with the direct path.
4. `AGENT_K8S_DIRECT=0` forces the kubectl path (for testing the fallback).

**Why stdlib only?** The platform must not need a Python package to report that it is alive. The same transport is used by the watcher (`watcher.py`) for 5 streams per namespace.

---

## 7. Incident Manager v2: 13 States, Fingerprint, Lineage

**Problem:** Incident state machines in ops tools are often ad-hoc; recurrences and retries are conflated.

**Decision:** Explicit 13-state machine (`incidents.TRANSITIONS`):
```
detected → triage → diagnosing → planning → policy_check
    → (awaiting_approval | suppressed | queued)
    → executing → verifying → resolved
    → (failed | needs_human)
```
- `fingerprint` = SHA1(cluster|kind|ns|name|cause) — deduplicates same root cause on same resource.
- `occurrence_count` increments on each detection.
- `recurrence_ids` links new incidents after resolution.
- Repair retry reuses the **same** incident (reopens); new occurrence creates a **new** incident.
- `STATE_LABELS` maps internal names to spec uppercase (`triage` → `TRIAGING`).

**Timeline** is append-only; every transition records `ts`, `iso`, `to`, `by`.

---

## 8. Learning: Only More Cautious, Bounded, Audit-Gated

**Problem:** Auto-tuning that can lower thresholds or widen scope is a recipe for cascade failures.

**Decision:** Learning stage (`learning.py`) builds a profile per **(workload, cause)**. The workload is the Deployment (not the Pod) because an OOM kills a pod but the repair patches the Deployment.

**Allowlisted adaptations only:**
- `raise_oom_step` — increase memory limit step (25% → 50% → 100%)
- `raise_tier` — escalate policy tier (0 → 1 → 2 → 3)
- `raise_cooldown` — increase cooldown between repairs
- `lower_budget` — decrease hourly action budget
- `quarantine` — stop repairing this workload forever → `needs_human`

**Bounds:** `AGENT_LEARN_MAX_STEP`, `COOLDOWN_MAX`, `BUDGET_MIN`, `MAX_PROFILES=50`.

**Audit-gated:** Every adaptation writes `learn_adapt` audit record (begin/end). Learning disabled when policy is `disabled`/`observe-only` or `AGENT_LEARN_ENABLED=0`.

**Never:**
- Lowers a tier
- Changes the action
- Widens scope
- Exceeds bounds
- Runs without audit record

---

## 9. Queue Authentication: Password Required, Fail-Closed

**Problem:** An unauthenticated Redis allows any pod to enqueue/claim tasks.

**Decision:** Redis requires a password (Phase 5). The password:
- Lives in `Secret auton-redis` (key `password`)
- Mounted read-only at `/etc/auton-redis/password` by server and all clients
- Read via `AGENT_REDIS_PASSWORD_FILE` — never in argv, never in env, never in manifest
- Server refuses to start if password < 16 chars or invalid charset
- Clients **fail closed**: no password, wrong password, password against passwordless server → `QueueError`, pod refuses to start

**Verification:** `GET /health` reports `queue_auth: password`. `scripts/rotate-redis-password.sh` changes password, restarts server and every client, verifies old password rejected.

---

## 10. UI: Self-Contained, No Build, No External Assets

**Problem:** A UI that pulls from CDN or requires a build step cannot run in an air-gapped cluster.

**Decision:** Single `mcp/ui/index.html` served by `agent_service.py` at `/` and `/ui`.
- No bundler, no CDN, no web fonts, no external assets
- System fonts, inline SVG icons/charts
- Dark default with light toggle (persisted in `localStorage`)
- Auth flow explained, not hidden: modal says why token exists, prints `kubectl get secret` command, `GET /auth/check` validates before saving
- Bearer token in `localStorage`; any `401` re-opens modal
- Command palette (Ctrl+K), toast stack, skeletons, empty states
- ARIA roles, focus management, `prefers-reduced-motion`

**Trade-off accepted:** No TypeScript, no component framework, no hot reload. The UI is a single file that works in a pod with zero egress.

---

## 11. Image Pinning & Reproducibility

**Problem:** `:latest` tags break reproducibility and make rollback ambiguous.

**Decision:** All base images in the Helm chart are pinned to specific versions:
- `ollama/ollama:0.5.7`
- `redis:7.2-alpine`
- `docker.n8n.io/n8nio/n8n:1.78.1`
- `rocm/k8s-device-plugin@sha256:253ff589cf1e2ae5486fbbcc24e29b529f90d67732edfdaf582731652c42ad69` (there is no published `v1.0.0` tag; digests make the pin immutable)
- `rocm/rocm-terminal:v6.2`

The agent image is built locally as `auton:local` and imported to k3d. The chart version (`Chart.yaml`) is the single source of truth for `auton_build_info` metric.

---

## 12. PVC Strategy: local-path, Recreate, Data Survives Restarts

**Problem:** Rolling updates deadlock on `ReadWriteOnce` volumes; cluster deletion loses data.

**Decision:**
- `local-path` provisioner (k3s default)
- `ReadWriteOnce` on `agent-workspace` (5Gi) and `redis-data` (1Gi AOF)
- `strategy: Recreate` on all Deployments using these PVCs
- Data survives pod restarts and `k3d cluster stop/start`
- Data **does not** survive `k3d cluster delete`
- Model is pulled onto the Ollama PVC at runtime, not baked into the image
- `helm.sh/resource-policy: keep` on PVCs and API-token Secret

---

## 13. Observability: /metrics (Prometheus Text Format, Stdlib Only)

**Problem:** Adding a metrics library adds dependencies and potential failure modes.

**Decision:** `GET /metrics` serves hand-written Prometheus exposition format (`text/plain; version=0.0.4`). Three rules:
1. **No invented numbers** — unreadable source leaves family absent; readable but empty reports zero.
2. **No secrets** — counts, states, durations only.
3. **Bounded cardinality** — label values from closed sets + learned profiles (capped at 50).

**Families:** `auton_up`, `auton_build_info`, `auton_queue_depth`, `auton_watch_available`, `auton_incidents`, `auton_approvals`, `auton_learning_profiles`, `auton_policy_info`, `auton_jobs_running`, `auton_http_responses_total`, `process_*`.

**Auth required:** Same bearer token as other data endpoints.

---

## 14. What We Deliberately Did Not Build

| Capability | Reason |
|------------|--------|
| Secret reading in evidence collector | Would require broader RBAC; boolean "imagePullSecret configured" is sufficient |
| PVC deletion in tools | Data destruction is irreversible; not in any Role |
| Namespace deletion | Platform manages its own namespaces; user action |
| LLM choosing `kubectl` | Non-deterministic, unreviewable, prompt-injection vector |
| Memory fallback for Redis queue | Silent fallback hides misconfiguration; fail-closed forces fix |
| Rate limiting on API | Single-operator lab; add a reverse proxy if exposed |
| Multi-node HA for Redis/queue | Single-host lab; add Redis Sentinel/Cluster for production |
| TLS termination in-cluster | Traefik handles ingress TLS; in-cluster is mTLS via k3s |

---

## 15. Glossary

| Term | Meaning |
|------|---------|
| **Auton** | The platform (API + UI + autonomous ops) |
| **Scanner** | Read-only pod that watches `auton-apps` and enqueues repair tasks |
| **Worker** | Playbook executor; only writer in `auton-apps` |
| **Executor** | LLM consumer (`auton-ops`); runs `agent_worker.py` |
| **Incident** | Structured record of a detection → repair → verification cycle |
| **Playbook** | Deterministic repair procedure for one root cause |
| **Policy** | ConfigMap `auton-policy` (mode + `policy.json`) |
| **Approval** | Human decision gate for tier ≥ 2 actions |
| **Learning** | Outcome → profile → bounded adaptation loop |
| **Queue** | Redis streams + locks + cooldowns + budget + GPU slot |
| **Direct K8s** | HTTPS API calls from pod, no kubectl fork |

---

*Last updated: 2024. Each decision links to code/manifests — if code and doc disagree, trust the code.*
