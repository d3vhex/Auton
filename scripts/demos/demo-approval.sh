#!/bin/bash
# Approval-Gated Repair Demo
# Sets policy to require approval for tier 2, creates OOM workload,
# then shows the approval flow in the UI.

set -euo pipefail

NS="auton-apps"
export NAME="demo-approval"

if [[ -z "${AGENT_API_TOKEN:-}" ]]; then
    echo "AGENT_API_TOKEN not set. Run: export AGENT_API_TOKEN=\$(kubectl -n auton get secret auton-api-token -o jsonpath='{.data.token}' | base64 -d)"
    exit 1
fi

echo "=== Setting policy to require approval for tier 2 ==="
kubectl -n auton patch cm auton-policy --type merge -p '{"data":{"mode":"approval-required"}}'

echo "=== Creating OOM workload (will need approval) ==="
kubectl -n "$NS" apply -f - <<'EOF'
apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo-approval
  namespace: auton-apps
  labels:
    auton.io/demo: "true"
spec:
  replicas: 1
  selector:
    matchLabels: {app: demo-approval}
  template:
    metadata:
      labels: {app: demo-approval}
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
echo "=== Check Approvals tab → pending request → Approve → watch repair ==="
echo "=== After demo: ./scripts/demos/demo-cleanup.sh (restores policy to safe-auto) ==="
