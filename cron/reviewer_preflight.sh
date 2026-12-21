#!/usr/bin/env bash
# Pre-open reviewer readiness probe (fixed health-check prompt through the exact
# production reviewer argv; no evidence, broker access or ledger writes).
# Silent on pass/holidays; one SYSTEM_FAILURE line and exit 3 if a reviewer is unreachable.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${TRADEY_PYTHON-$HOME/.local/share/tradey/venv-linux/bin/python}"
cd "$ROOT"
exec "$PYTHON" "$ROOT/cron_failure_relay.py" reviewer_preflight "$ROOT/scripts/check_reviewer_readiness.py" --scheduled "$@"
