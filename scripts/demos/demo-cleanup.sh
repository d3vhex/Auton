#!/bin/bash
# Cleanup all demo workloads and restore policy

set -euo pipefail

NS="auton-apps"

echo "=== Cleaning up all demo workloads ==="
kubectl -n "$NS" delete deploy -l auton.io/demo=true --ignore-not-found=true

echo "=== Restoring policy to safe-auto ==="
kubectl -n auton patch cm auton-policy --type merge -p '{"data":{"mode":"safe-auto"}}' 2>/dev/null || true

echo "=== Done ==="
