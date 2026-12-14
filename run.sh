#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ ! -f "frontend/dist/index.html" ]] ||
   [[ -n "$(find frontend/src frontend/public frontend/index.html frontend/vite.config.ts frontend/pnpm-lock.yaml -newer frontend/dist/index.html -print -quit)" ]]; then
  echo "Building frontend bundle..."
  (cd frontend && ./node_modules/.bin/vite build)
fi

PORT="${FINANCE_PORT:-8775}"
export PYTHONPATH="$ROOT_DIR/backend"
echo "Starting Personal Finance Dashboard at http://127.0.0.1:$PORT"
echo "Data directory: ${FINANCE_DATA_DIR:-$HOME/Library/Application Support/FinanceDashboard}"
exec "$ROOT_DIR/backend/.venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port "$PORT"
