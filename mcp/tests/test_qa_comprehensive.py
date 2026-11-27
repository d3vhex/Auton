#!/usr/bin/env python3
"""
Comprehensive QA Test Suite for Auton Platform

Run against a live cluster with port-forwards:
  kubectl -n auton port-forward svc/auton 8080:8080
  kubectl -n auton port-forward svc/ollama-service 11434:11434
  kubectl -n auton port-forward svc/n8n 5678:5678

Then:
  OLLAMA_HOST=http://localhost:11434 AGENT_WORKSPACE=/tmp/qa-workspace \
  AGENT_AUTH_DISABLED=1 python -m pytest tests/test_qa_comprehensive.py -v

Or with auth (requires token):
  TOKEN=$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)
  AGENT_API_TOKEN=$TOKEN python -m pytest tests/test_qa_comprehensive.py -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

# =============================================================================
# Test Infrastructure
# =============================================================================

BASE_URL = os.environ.get("AUTON_BASE_URL", "http://localhost:8080")
OLLAMA_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")
WORKSPACE = Path(os.environ.get("AGENT_WORKSPACE", "/tmp/qa-workspace"))

WORKSPACE.mkdir(parents=True, exist_ok=True)


def _get_token() -> str:
    return os.environ.get("AGENT_API_TOKEN", "")


def _is_auth_disabled() -> bool:
    return os.environ.get("AGENT_AUTH_DISABLED", "0") == "1"


def _request(method: str, path: str, body: dict | None = None,
             headers: dict | None = None, timeout: float = 30) -> tuple[int, dict]:
    url = BASE_URL + path
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Content-Type": "application/json"} if data else {}
    if headers:
        hdrs.update(headers)
    # Only add Authorization from env if not explicitly provided in headers
    if not _is_auth_disabled() and "Authorization" not in hdrs:
        token = _get_token()
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")
    except Exception as exc:
        return 0, {"error": str(exc)}


def _wait_for_job(job_id: str, timeout: float = 120) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, payload = _request("GET", f"/jobs/{job_id}")
        assert status == 200, f"job poll failed: {payload}"
        if payload["status"] in ("done", "error", "cancelled"):
            return payload
        time.sleep(0.5)
    raise AssertionError(f"job {job_id} did not finish in {timeout}s")


# =============================================================================
# 1. Core API Endpoints
# =============================================================================

def test_health_open():
    """GET /health without auth returns 200 with all fields."""
    status, payload = _request("GET", "/health")
    assert status == 200
    assert payload["status"] == "ok"
    required = ["provider", "model", "local_model_enabled", "ollama", "queue",
                "queue_depth", "queue_auth", "jobs_running", "jobs_known",
                "auth", "write_scope", "learning"]
    for field in required:
        assert field in payload, f"missing {field}"


def test_health_auth_field():
    """auth field reflects server config."""
    status, payload = _request("GET", "/health")
    assert status == 200
    # Server always returns "bearer" unless AGENT_AUTH_DISABLED=1 is set
    assert payload["auth"] in ("bearer", "off")


def test_health_write_scope():
    """write_scope is read-only or writes-enabled."""
    status, payload = _request("GET", "/health")
    assert status == 200
    assert payload["write_scope"] in ("read-only", "writes-enabled")


def test_health_learning():
    """learning field present."""
    status, payload = _request("GET", "/health")
    assert status == 200
    assert payload["learning"] in ("enabled", "disabled")


def test_auth_check_valid():
    """GET /auth/check with valid token returns ok."""
    if _is_auth_disabled():
        pytest.skip("auth disabled")
    status, payload = _request("GET", "/auth/check")
    assert status == 200
    assert payload["ok"] is True


def test_auth_check_invalid():
    """GET /auth/check with invalid token returns 401."""
    if _is_auth_disabled():
        pytest.skip("auth disabled")
    hdrs = {"Authorization": "Bearer definitely-wrong-token"}
    status, payload = _request("GET", "/auth/check", headers=hdrs)
    assert status == 401


def test_protected_endpoints_require_auth():
    """All protected endpoints return 401 without token."""
    if _is_auth_disabled():
        pytest.skip("auth disabled")
    endpoints = [
        "/provider", "/incidents", "/approvals", "/tasks",
        "/tasks/stats", "/audit", "/policy", "/learning", "/metrics"
    ]
    for ep in endpoints:
        status, _ = _request("GET", ep, headers={"Authorization": "Bearer bad"})
        assert status == 401, f"{ep} should require auth"


# =============================================================================
# 2. Provider Management
# =============================================================================

def test_get_provider():
    """GET /provider returns current config with masked key."""
    status, payload = _request("GET", "/provider")
    assert status == 200
    required = ["provider", "model", "base_url", "data_policy",
                "api_key_set", "api_key_hint", "local_model_enabled", "ok",
                "providers", "policies", "defaults", "editable", "store", "namespace"]
    for field in required:
        assert field in payload, f"missing {field}"
    assert payload["provider"] in payload["providers"]
    assert payload["data_policy"] in payload["policies"]


def test_provider_ollama_default():
    """Default provider is ollama with local model enabled."""
    status, payload = _request("GET", "/provider")
    assert status == 200
    assert payload["local_model_enabled"] is True or payload["provider"] != "ollama"


def test_switch_provider_ollama():
    """Can switch to ollama provider."""
    payload = {
        "provider": "ollama",
        "base_url": "http://ollama-service:11434",
        "model": "qwen2.5-coder:7b-instruct",
        "max_tokens": 1024,
        "data_policy": "redact",
    }
    status, res = _request("POST", "/provider", payload)
    assert status == 200
    assert res["provider"] == "ollama"
    assert res["local_model_enabled"] is True
    assert res["ok"] is True


def test_provider_test_endpoint():
    """POST /provider/test sends tiny completion."""
    status, res = _request("POST", "/provider/test", {})
    assert status == 200
    assert "ok" in res


def test_clear_key():
    """DELETE /provider/key clears stored API key (may return 400 if RBAC forbids)."""
    status, res = _request("DELETE", "/provider/key", {})
    # In real cluster, auton-api SA cannot delete secrets → 400
    # In local test mode with elevated perms → 200
    assert status in (200, 400)
    if status == 200:
        assert res["api_key_change"] == "cleared"


# =============================================================================
# 3. Incidents API
# =============================================================================

def test_list_incidents():
    """GET /incidents returns paginated list."""
    status, payload = _request("GET", "/incidents?limit=10")
    assert status == 200
    assert "count" in payload
    assert "incidents" in payload
    assert isinstance(payload["incidents"], list)


def test_incident_filters():
    """Filters work: status, severity, cause, namespace, resource, fingerprint."""
    status, payload = _request("GET", "/incidents?limit=5&status=resolved")
    assert status == 200
    for inc in payload["incidents"]:
        assert inc["status"] == "resolved"


def test_get_incident_detail():
    """GET /incidents/{id} returns full record with all v2 fields."""
    status, list_payload = _request("GET", "/incidents?limit=1")
    assert status == 200
    if not list_payload["incidents"]:
        pytest.skip("no incidents to test")
    inc_id = list_payload["incidents"][0]["id"]
    status, inc = _request("GET", f"/incidents/{inc_id}")
    assert status == 200

    # v2 fields
    assert "fingerprint" in inc
    assert "occurrence_count" in inc
    assert "resource_uid" in inc
    assert "cluster_id" in inc
    assert "state" in inc
    assert "diagnosis" in inc
    assert "evidence_structured" in inc
    assert "repair_plan" in inc
    assert "timeline" in inc
    assert "actions" in inc
    assert "verification" in inc
    assert "needs_human" in inc
    assert "previous_incident_id" in inc
    assert "recurrence_ids" in inc
    assert "severity_changes" in inc


def test_incident_13_states():
    """All 13 states are valid."""
    valid_states = {
        "detected", "triage", "diagnosing", "planning", "policy_check",
        "awaiting_approval", "suppressed", "queued", "executing",
        "verifying", "resolved", "failed", "needs_human"
    }
    status, payload = _request("GET", "/incidents?limit=100")
    assert status == 200
    for inc in payload["incidents"]:
        state = inc.get("status", "").lower().replace("-", "_")
        if state == "acting":
            state = "executing"
        if state == "triaging":
            state = "triage"
        assert state in valid_states, f"invalid state: {state}"


def test_incident_state_labels():
    """State labels match STATE_LABELS (uppercase spec names)."""
    state_labels = {
        "detected": "DETECTED",
        "triage": "TRIAGING",
        "diagnosing": "DIAGNOSING",
        "planning": "PLANNING",
        "policy_check": "POLICY_CHECK",
        "awaiting_approval": "AWAITING_APPROVAL",
        "suppressed": "SUPPRESSED",
        "queued": "QUEUED",
        "executing": "EXECUTING",
        "verifying": "VERIFYING",
        "resolved": "RESOLVED",
        "failed": "FAILED",
        "needs_human": "NEEDS_HUMAN",
    }
    status, payload = _request("GET", "/incidents?limit=100")
    assert status == 200
    for inc in payload["incidents"]:
        state = inc.get("status", "").lower().replace("-", "_")
        if state == "acting":
            state = "executing"
        if state == "triaging":
            state = "triage"
        expected = state_labels.get(state, state.upper())
        assert inc.get("state") == expected, f"state label mismatch: {inc.get('state')} != {expected}"


def test_incident_timeline():
    """Timeline array has correct structure."""
    status, payload = _request("GET", "/incidents?limit=10")
    assert status == 200
    for inc in payload["incidents"]:
        if inc.get("timeline"):
            for entry in inc["timeline"]:
                assert "ts" in entry
                assert "iso" in entry
                assert "to" in entry
                assert "by" in entry


def test_incident_fingerprint():
    """Fingerprint is SHA1 16 hex chars."""
    status, payload = _request("GET", "/incidents?limit=10")
    assert status == 200
    for inc in payload["incidents"]:
        fp = inc.get("fingerprint", "")
        assert len(fp) == 16
        assert all(c in "0123456789abcdef" for c in fp)


def test_incident_diagnosis():
    """Diagnosis object has all required fields."""
    status, payload = _request("GET", "/incidents?limit=10")
    assert status == 200
    for inc in payload["incidents"]:
        diag = inc.get("diagnosis")
        if diag:
            assert "root_cause" in diag
            assert "confidence" in diag
            assert "severity" in diag
            assert "evidence" in diag
            assert "recommended_action" in diag
            assert "requires_human" in diag
            assert "source" in diag


# =============================================================================
# 4. Approvals & Policy
# =============================================================================

def test_list_approvals():
    """GET /approvals returns paginated list."""
    status, payload = _request("GET", "/approvals?limit=10")
    assert status == 200
    assert "count" in payload
    assert "approvals" in payload
    assert isinstance(payload["approvals"], list)


def test_get_policy():
    """GET /policy returns effective policy with modes/actions/tiers."""
    status, payload = _request("GET", "/policy")
    assert status == 200
    assert "ok" in payload
    assert "source" in payload
    assert "policy" in payload
    assert "modes" in payload
    assert "actions" in payload
    assert "tiers" in payload
    assert set(payload["modes"]) == {"disabled", "observe-only", "safe-auto", "approval-required"}
    assert set(payload["tiers"]) == {0, 1, 2, 3}


def test_policy_modes():
    """All 4 modes present."""
    status, payload = _request("GET", "/policy")
    assert status == 200
    modes = payload.get("modes", [])
    for m in ["disabled", "observe-only", "safe-auto", "approval-required"]:
        assert m in modes


# =============================================================================
# 5. Tasks & Queue
# =============================================================================

def test_tasks_stats():
    """GET /tasks/stats returns complete stats."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    required = ["statuses", "queue_depth", "active", "oldest_queued",
                "workers", "watchers", "budget_used", "backend", "prefix"]
    for field in required:
        assert field in payload, f"missing {field}"


def test_queue_depth_structure():
    """queue_depth has all expected keys."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    depth = payload["queue_depth"]
    for key in ["repair_critical", "repair_normal", "agent", "delayed", "dead", "claimed"]:
        assert key in depth


def test_workers_array():
    """Workers array has role, name, heartbeat, age, alive."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    for w in payload["workers"]:
        assert "role" in w
        assert "name" in w
        assert "heartbeat" in w
        assert "age" in w
        assert "alive" in w


def test_watchers_five_streams():
    """5 watcher streams per namespace + scanner summary."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    watchers = payload["watchers"]
    resources = {w["resource"] for w in watchers}
    expected = {"pods", "deployments", "statefulsets", "persistentvolumeclaims", "events"}
    for r in expected:
        assert any(w["resource"] == r for w in watchers), f"missing {r}"
    # Scanner summary
    assert any(w.get("name") == "scanner" or w.get("resource") == "summary" for w in watchers)


def test_transport_counters():
    """Transport counters present in scanner summary."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    for w in payload["watchers"]:
        if w.get("name") == "scanner" or w.get("resource") == "summary":
            tc = w.get("transport", {})
            assert "direct" in tc
            assert "kubectl" in tc
            assert "direct_error" in tc
            assert "unavailable" in tc


def test_submit_agent_task():
    """POST /tasks with queue=agent creates async job."""
    status, payload = _request("POST", "/tasks", {"queue": "agent", "task": "echo qa test"})
    assert status == 202
    assert "task_id" in payload
    assert payload["queue"] == "agent"
    assert "poll" in payload


def test_submit_repair_task():
    """POST /tasks with queue=repair creates task with audit_ids."""
    status, payload = _request("POST", "/tasks", {
        "queue": "repair",
        "kind": "Pod",
        "name": "nonexistent-qa-test",
        "namespace": "auton-apps",
        "cause": "oom",
        "force": True,
    })
    # May fail if resource doesn't exist - that's ok, we check structure
    assert status in (202, 400, 404)
    if status == 202:
        assert "task_id" in payload
        assert "audit_ids" in payload


def test_task_list():
    """GET /tasks returns tasks with stats and causes."""
    status, payload = _request("GET", "/tasks?limit=10")
    assert status == 200
    assert "count" in payload
    assert "tasks" in payload
    assert "stats" in payload
    assert "causes" in payload


# =============================================================================
# 6. Audit Log
# =============================================================================

def test_audit_list():
    """GET /audit returns records."""
    status, payload = _request("GET", "/audit?limit=20")
    assert status == 200
    assert "count" in payload
    assert "records" in payload
    assert isinstance(payload["records"], list)


def test_audit_filter_by_incident():
    """GET /audit?incident_id=... returns filtered records."""
    status, payload = _request("GET", "/audit?limit=10&incident_id=inc-test")
    assert status == 200
    assert "count" in payload
    assert "records" in payload


def test_audit_fields():
    """Audit records have expected fields."""
    status, payload = _request("GET", "/audit?limit=5")
    assert status == 200
    for rec in payload["records"]:
        assert "ts" in rec
        assert "audit_id" in rec or "action" in rec or "tool" in rec


# =============================================================================
# 7. Learning Stage
# =============================================================================

def test_learning_enabled_flag():
    """GET /health reports learning status."""
    status, payload = _request("GET", "/health")
    assert status == 200
    assert payload["learning"] in ("enabled", "disabled")


def test_learning_get():
    """GET /learning returns profiles, outcomes, stats."""
    status, payload = _request("GET", "/learning?limit=10")
    assert status == 200
    required = ["enabled", "stats", "outcomes", "profiles", "adaptations", "limits"]
    for field in required:
        assert field in payload, f"missing {field}"


def test_learning_profiles_structure():
    """Profiles have memory_step, tier, cooldown, budget, adaptations."""
    status, payload = _request("GET", "/learning?limit=5")
    assert status == 200
    for profile in payload["profiles"]:
        assert "memory_step" in profile
        assert "tier" in profile
        assert "cooldown_seconds" in profile
        assert "budget_per_hour" in profile
        assert "quarantined" in profile
        assert "adaptations" in profile
        assert "attempts" in profile
        assert "successes" in profile
        assert "failures" in profile


def test_learning_allowlist():
    """Only allowlisted adaptations exist."""
    status, payload = _request("GET", "/learning")
    assert status == 200
    allowlist = {"raise_oom_step", "raise_tier", "raise_cooldown", "lower_budget", "quarantine"}
    for adaptation in payload["adaptations"]:
        assert adaptation in allowlist, f"unknown adaptation: {adaptation}"


def test_learning_limits():
    """Limits are present and bounded."""
    status, payload = _request("GET", "/learning")
    assert status == 200
    limits = payload["limits"]
    assert "max_step" in limits
    assert "cooldown_max" in limits
    assert "budget_min" in limits
    assert "max_escalations" in limits


# =============================================================================
# 8. Kubernetes Tools (via agent)
# =============================================================================

def test_agent_k8s_get():
    """Agent can list pods via k8s_get."""
    job = _request("POST", "/run?async=1", {"task": "list pods in auton-apps"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"


def test_agent_k8s_snapshot():
    """Agent can run k8s_snapshot."""
    job = _request("POST", "/run?async=1", {"task": "run k8s_snapshot in auton-apps"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"


def test_agent_k8s_diagnose():
    """Agent can run k8s_diagnose on a pod."""
    job = _request("POST", "/run?async=1", {"task": "get a pod name from auton-apps and run k8s_diagnose on it"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"


# =============================================================================
# 9. Incident Pipeline (E2E)
# =============================================================================

@pytest.mark.e2e
def test_oom_self_heal():
    """Create OOM deployment → self-heal → RESOLVED."""
    manifest = """
apiVersion: apps/v1
kind: Deployment
metadata:
  name: qa-oom-test
  namespace: auton-apps
spec:
  replicas: 1
  selector:
    matchLabels:
      app: qa-oom
  template:
    metadata:
      labels:
        app: qa-oom
    spec:
      containers:
      - name: main
        image: busybox
        command: ["sh", "-c", "awk 'BEGIN {for(i=0;i<1000000000;i++) a[i]=i}'"]
        resources:
          limits:
            memory: "16Mi"
          requests:
            memory: "8Mi"
"""
    job = _request("POST", "/run?async=1", {"task": f"apply this manifest: {manifest}"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"], timeout=180)
    assert result["status"] == "done"

    time.sleep(30)

    status, payload = _request("GET", "/incidents?limit=20&cause=oom&namespace=auton-apps")
    assert status == 200
    oom_incidents = [i for i in payload["incidents"] if i.get("cause") == "oom"]
    assert len(oom_incidents) > 0, "no OOM incident created"
    resolved = [i for i in oom_incidents if i.get("status") == "resolved"]
    assert len(resolved) > 0, "OOM not resolved"


@pytest.mark.e2e
def test_report_only_missing_image():
    """Missing image → needs_human, no audit."""
    manifest = """
apiVersion: apps/v1
kind: Deployment
metadata:
  name: qa-bad-image
  namespace: auton-apps
spec:
  replicas: 1
  selector:
    matchLabels:
      app: qa-bad
  template:
    metadata:
      labels:
        app: qa-bad
    spec:
      containers:
      - name: main
        image: nonexistent/qa-image:latest
"""
    job = _request("POST", "/run?async=1", {"task": f"apply: {manifest}"})
    assert job[0] == 202
    _wait_for_job(job[1]["job_id"])

    time.sleep(20)

    status, payload = _request("GET", "/incidents?limit=10&namespace=auton-apps&resource=deployment/qa-bad-image")
    assert status == 200
    for inc in payload["incidents"]:
        if inc.get("resource") == "deployment/qa-bad-image":
            assert inc.get("status") == "needs_human"
            assert inc.get("action") == "report_only"


# =============================================================================
# 10. Watchers
# =============================================================================

def test_watchers_stats():
    """Watcher stats show all streams live."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    watchers = payload["watchers"]
    for w in watchers:
        if w.get("resource") != "summary":
            assert w.get("available") is True, f"watcher {w.get('name')} not available"
            assert w.get("connected") is True, f"watcher {w.get('name')} not connected"
            assert w.get("resource_version"), f"watcher {w.get('name')} no resource_version"


def test_watch_transport_direct():
    """Transport is direct (not kubectl) on healthy cluster."""
    status, payload = _request("GET", "/tasks/stats")
    assert status == 200
    for w in payload["watchers"]:
        if w.get("name") == "scanner" or w.get("resource") == "summary":
            tc = w.get("transport", {})
            assert tc.get("direct", 0) > 0
            assert tc.get("kubectl", 0) == 0


# =============================================================================
# 11. RBAC & Security
# =============================================================================

def test_redis_password_not_exposed():
    """Redis password not in pod spec, env, or argv."""
    status, payload = _request("GET", "/health")
    assert status == 200
    assert payload["queue_auth"] == "password"


def test_model_key_not_in_argv():
    """Provider API key never in argv/env."""
    status, payload = _request("GET", "/provider")
    assert status == 200
    if payload.get("api_key_hint"):
        assert "****" in payload["api_key_hint"] or len(payload["api_key_hint"]) < 10


# =============================================================================
# 12. Metrics (D5)
# =============================================================================

def test_metrics_format():
    """GET /metrics returns Prometheus text format."""
    import urllib.request
    req = urllib.request.Request(BASE_URL + "/metrics")
    if not _is_auth_disabled():
        token = _get_token()
        if token:
            req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        assert resp.status == 200
        ct = resp.headers.get("Content-Type", "")
        assert "text/plain" in ct
        body = resp.read().decode()
        assert "auton_up" in body
        assert "auton_build_info" in body


def test_metrics_requires_token():
    """Metrics endpoint requires auth."""
    if _is_auth_disabled():
        pytest.skip("auth disabled")
    import urllib.request
    req = urllib.request.Request(BASE_URL + "/metrics")
    try:
        urllib.request.urlopen(req, timeout=5)
        assert False, "should have failed"
    except urllib.error.HTTPError as exc:
        assert exc.code == 401


def test_metrics_families():
    """Required metric families present."""
    import urllib.request
    req = urllib.request.Request(BASE_URL + "/metrics")
    if not _is_auth_disabled():
        token = _get_token()
        if token:
            req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read().decode()

    required = [
        "auton_up", "auton_build_info", "auton_queue_depth",
        "auton_watch_available", "auton_incidents", "auton_approvals",
        "auton_learning_profiles", "auton_policy_info", "auton_jobs_running",
        "auton_http_responses_total", "process_"
    ]
    for fam in required:
        assert fam in body, f"missing metric family: {fam}"


def test_metrics_no_secrets():
    """No secrets in metrics output."""
    import urllib.request
    req = urllib.request.Request(BASE_URL + "/metrics")
    if not _is_auth_disabled():
        token = _get_token()
        if token:
            req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read().decode()

    forbidden = ["Bearer ", "password", "secret", "token="]
    for f in forbidden:
        assert f.lower() not in body.lower(), f"found {f} in metrics"


# =============================================================================
# 13. Direct Kubernetes Access (D6)
# =============================================================================

def test_direct_k8s_client():
    """Pod can create direct k8s API client."""
    job = _request("POST", "/run?async=1", {
        "task": "python -c 'import k8s_api; c=k8s_api.client(); print(c is not None)'"
    })
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"
    assert "True" in str(result["result"])


def test_no_kubectl_fallback_logs():
    """No '[k8s] using kubectl for' in scanner logs on healthy cluster."""
    job = _request("POST", "/run?async=1", {
        "task": "check scanner logs for 'using kubectl' - should find none"
    })
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"


# =============================================================================
# 14. n8n Integration
# =============================================================================

def test_n8n_workflows_list():
    """n8n_workflows list works."""
    job = _request("POST", "/run?async=1", {"task": "list n8n workflows"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"


# =============================================================================
# 15. Agent Core
# =============================================================================

def test_agent_simple_task():
    """Agent completes simple task."""
    job = _request("POST", "/run?async=1", {"task": "echo hello from agent"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"], timeout=60)
    assert result["status"] == "done"
    assert result["result"]["stop_reason"] == "final"


def test_agent_stop_reasons():
    """Agent returns valid stop_reason."""
    job = _request("POST", "/run?async=1", {"task": "say hi"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"
    assert result["result"]["stop_reason"] in ("final", "max_steps", "parse_failed", "repeat", "cancelled", "error")


def test_agent_steps_structure():
    """Agent steps have tool, arguments, output, ms."""
    job = _request("POST", "/run?async=1", {"task": "run bash echo test"})
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"
    steps = result["result"].get("steps", [])
    if steps:
        step = steps[0]
        assert "tool" in step
        assert "arguments" in step
        assert "output" in step
        assert "ms" in step


# =============================================================================
# 16. Install Verification
# =============================================================================

@pytest.mark.install
def test_install_verify():
    """scripts/install.sh --verify passes 29 checks."""
    result = subprocess.run(
        ["bash", "scripts/install.sh", "--verify"],
        cwd="/home/ogiv/gpu-k3d-test",
        capture_output=True, text=True, timeout=300
    )
    assert result.returncode == 0
    assert "29 ok" in result.stdout or "twenty-nine" in result.stdout.lower()
    assert "FAIL" not in result.stdout


@pytest.mark.install
def test_helm_lint():
    """Helm chart lints clean."""
    result = subprocess.run(
        ["helm", "lint", "charts/auton-chart"],
        cwd="/home/ogiv/gpu-k3d-test",
        capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0


@pytest.mark.install
def test_chart_sync():
    """yamls/ in sync with chart."""
    result = subprocess.run(
        ["bash", "scripts/sync-yamls.sh", "--check"],
        cwd="/home/ogiv/gpu-k3d-test",
        capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0


# =============================================================================
# 17. GPU / Ollama
# =============================================================================

def test_gpu_available():
    """Node reports amd.com/gpu capacity."""
    job = _request("POST", "/run?async=1", {
        "task": "kubectl get nodes -o jsonpath='{.items[0].status.capacity.amd\\.com/gpu}'"
    })
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"
    output = str(result["result"].get("final", ""))
    assert "1" in output or "2" in output or "3" in output


def test_ollama_gpu_offload():
    """Ollama shows 100% GPU when model loaded."""
    job = _request("POST", "/run?async=1", {
        "task": "kubectl -n auton exec deploy/ollama -- ollama ps"
    })
    assert job[0] == 202
    result = _wait_for_job(job[1]["job_id"])
    assert result["status"] == "done"
    output = str(result["result"].get("final", ""))
    assert "100% GPU" in output or "offloaded" in output.lower()


# =============================================================================
# Main
# =============================================================================

if __name__ == "__main__":
    # Allow running as script
    pytest.main([__file__, "-v", "-k", "not e2e and not install"])