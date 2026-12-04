#!/bin/bash
# CrashLoop Self-Healing Demo
# Creates a Deployment that crashes, then watches Auton repair it.

set -euo pipefail

NS="auton-apps"
export NAME="demo-crashloop"

if [[ -z "${AGENT_API_TOKEN:-}" ]]; then
    echo "AGENT_API_TOKEN not set. Run: export AGENT_API_TOKEN=\$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)"
    exit 1
fi

echo "=== Creating CrashLoop demo workload ==="
kubectl -n "$NS" apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-crashloop
  namespace: auton-apps
  labels:
    auton.io/demo: "true"
spec:
  replicas: 1
  selector:
    matchLabels: {app: demo-crashloop}
  template:
    metadata:
      labels: {app: demo-crashloop}
    spec:
      containers:
      - name: main
        image: busybox
        command: ["sh", "-c", "exit 1"]
EOF

echo ""
echo "=== Watch Incidents tab → crashloop detected → pod deleted → fresh start → RESOLVED ==="
echo ""
echo "To clean up: ./scripts/demos/demo-cleanup.sh"
