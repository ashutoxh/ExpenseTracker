#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

TMP_DATA_DIR="$(mktemp -d /tmp/finance_check_XXXXXX)"
trap 'rm -rf "$TMP_DATA_DIR"' EXIT

export FINANCE_DATA_DIR="$TMP_DATA_DIR"
export PYTHONPATH="$ROOT_DIR/backend"

echo "==> [1/5] Checking OpenAPI schema & TypeScript client drift..."
TMP_OPENAPI="$TMP_DATA_DIR/openapi.json"
TMP_SCHEMA_TS="$TMP_DATA_DIR/schema.d.ts"
"$ROOT_DIR/backend/.venv/bin/python" -c "
import json
from pathlib import Path
from app.main import create_app
Path('$TMP_OPENAPI').write_text(json.dumps(create_app().openapi(), indent=2) + '\n', encoding='utf-8')
"
diff -u "$ROOT_DIR/frontend/openapi.json" "$TMP_OPENAPI"
"$ROOT_DIR/frontend/node_modules/.bin/openapi-typescript" "$TMP_OPENAPI" -o "$TMP_SCHEMA_TS" >/dev/null
diff -u "$ROOT_DIR/frontend/src/api/schema.d.ts" "$TMP_SCHEMA_TS"

echo "==> [2/5] Running ruff format, ruff check, and pyright (strict)..."
"$ROOT_DIR/backend/.venv/bin/ruff" format --check "$ROOT_DIR/backend"
"$ROOT_DIR/backend/.venv/bin/ruff" check "$ROOT_DIR/backend"
"$ROOT_DIR/backend/.venv/bin/pyright" --project "$ROOT_DIR/backend/pyproject.toml"

echo "==> [3/5] Running backend pytest suite..."
"$ROOT_DIR/backend/.venv/bin/pytest" "$ROOT_DIR/backend/tests" -v

echo "==> [4/5] Running frontend prettier, eslint, tsc, vitest, and vite build..."
(
  cd "$ROOT_DIR/frontend"
  ./node_modules/.bin/prettier --check "src/**/*.{ts,tsx,css}" "tests/**/*.ts"
  ./node_modules/.bin/eslint . --max-warnings=0
  ./node_modules/.bin/tsc --noEmit
  ./node_modules/.bin/vitest run
  ./node_modules/.bin/vite build
)

echo "==> [5/5] Running Playwright against disposable local servers..."
(
  cd "$ROOT_DIR/frontend"
  ./node_modules/.bin/playwright test
)

echo "ALL CHECKS PASSED!"
