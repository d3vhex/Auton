#!/bin/bash
# Protected Resource Demo
# Creates an OOM workload with auton.io/protect=true label.
# Auton should detect but NEVER repair it.

set -euo pipefail

NS="auton-apps"
export NAME="demo-protected"

if [[ -z "${AGENT_API_TOKEN:-}" ]]; then
    echo "AGENT_API_TOKEN not set. Run: export AGENT_API_TOKEN=\$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)"
    exit 1
fi

echo "=== Creating protected workload (should NEVER be repaired) ==="
kubectl -n "$NS" apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-protected
  namespace: auton-apps
  labels:
    auton.io/demo: "true"
    auton.io/protect: "true"
spec:
  replicas: 1
  selector:
    matchLabels: {app: demo-protected}
  template:
    metadata:
      labels: {app: demo-protected}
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
echo "=== Verify: incident goes to NEEDS_HUMAN, no repair, no audit entries ==="
echo ""
echo "To clean up: ./scripts/demos/demo-cleanup.sh"
