#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
TWITCH_RECORDER_HOST_PORT="${TWITCH_RECORDER_HOST_PORT:-8765}"

cd "$APP_DIR"
export TWITCH_RECORDER_HOST_PORT
docker compose up --build "$@"
