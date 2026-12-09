#!/usr/bin/env bash
# One-command local start: builds the dashboard once, then serves everything on http://127.0.0.1:8787
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null; then echo "python3 (3.11+) is required"; exit 1; fi
if ! command -v npm >/dev/null; then echo "node/npm (18+) is required to build the dashboard"; exit 1; fi

if [ ! -d backend/.venv ]; then
  echo "» Creating Python virtualenv"
  python3 -m venv backend/.venv
fi
# shellcheck disable=SC1091
source backend/.venv/bin/activate
pip install -q -e "./backend"

if [ ! -f frontend/dist/index.html ] || [ "${REBUILD:-0}" = "1" ]; then
  echo "» Building dashboard"
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi

export CLOUDWATCH_DATA_DIR="${CLOUDWATCH_DATA_DIR:-$PWD/data}"
echo "» CloudWatch on http://${CLOUDWATCH_HOST:-127.0.0.1}:${CLOUDWATCH_PORT:-8787}  (data in $CLOUDWATCH_DATA_DIR)"
exec python -m cloudwatch.main
