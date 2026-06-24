#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"

cd "$APP_DIR"
docker compose run --rm --no-deps twitch-recorder python -W default -m unittest discover -s tests

