#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8765}"
DATA_DIR="${DATA_DIR:-data}"
VENV_PYTHON="${VENV_PYTHON:-$APP_DIR/.venv/bin/python}"

if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "Virtual environment is missing. Run bash scripts/linux/install.sh first." >&2
  exit 1
fi

cd "$APP_DIR"
exec "$VENV_PYTHON" -m twitch_recorder --host "$HOST" --port "$PORT" --data-dir "$DATA_DIR"
