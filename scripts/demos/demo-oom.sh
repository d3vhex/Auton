#!/bin/bash
# OOM Self-Healing Demo
# Creates a Deployment that OOMs, then watches Auton repair it.

set -euo pipefail

NS="auton-apps"
export NAME="demo-oom"

if [[ -z "${AGENT_API_TOKEN:-}" ]]; then
    echo "AGENT_API_TOKEN not set. Run: export AGENT_API_TOKEN=\$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)"
    exit 1
fi

echo "=== Creating OOM demo workload ==="
kubectl -n "$NS" apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-oom
  namespace: auton-apps
  labels:
    auton.io/demo: "true"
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

echo ""
echo "=== Watch Incidents tab at http://localhost:8080/ ==="
echo "=== Expected: incident detected → repair → memory raised 25% → RESOLVED ==="
echo ""
echo "To clean up: ./scripts/demos/demo-cleanup.sh"
