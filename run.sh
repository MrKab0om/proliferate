#!/usr/bin/env bash
# Convenience launcher for the MTG Deck Manager.
# Run from the project root: ./run.sh
set -euo pipefail
cd "$(dirname "$0")/backend"

if [ -d "../.venv" ]; then
  # shellcheck disable=SC1091
  source ../.venv/bin/activate
fi

exec python -m uvicorn app.main:app --host 0.0.0.0 --port "${APP_PORT:-8420}"
