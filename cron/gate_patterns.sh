#!/usr/bin/env bash
# Weekly gate-pattern check (monitoring only; read-only over private ledgers).
# Silent unless a safety-gate pattern recurs; one SYSTEM_FAILURE line and exit 3 if it cannot run.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${TRADEY_PYTHON-$HOME/.local/share/tradey/venv-linux/bin/python}"
cd "$ROOT"
exec "$PYTHON" "$ROOT/cron_failure_relay.py" gate_patterns "$ROOT/gate_patterns.py" --scheduled "$@"
