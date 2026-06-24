#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="${SERVICE_NAME:-twitch-recorder}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
SERVICE_USER="${SERVICE_USER:-${SUDO_USER:-$(id -un)}}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8765}"
DATA_DIR="${DATA_DIR:-$APP_DIR/data}"
START_SERVICE="${START_SERVICE:-1}"
VENV_PYTHON="${VENV_PYTHON:-$APP_DIR/.venv/bin/python}"

if [[ "$DATA_DIR" != /* ]]; then
  DATA_DIR="$APP_DIR/$DATA_DIR"
fi

if [[ ! -x "$VENV_PYTHON" ]]; then
  APP_DIR="$APP_DIR" bash "$SCRIPT_DIR/install.sh"
fi

run_as_root() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

systemd_quote() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//\"/\\\"}"
  printf '"%s"' "$value"
}

unit_file="$(mktemp)"
trap 'rm -f "$unit_file"' EXIT

cat > "$unit_file" <<UNIT
[Unit]
Description=Live Stream Recorder
Documentation=https://streamlink.github.io/
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=$SERVICE_USER
WorkingDirectory=$(systemd_quote "$APP_DIR")
Environment=PYTHONUNBUFFERED=1
ExecStart=$(systemd_quote "$VENV_PYTHON") -m twitch_recorder --host $(systemd_quote "$HOST") --port $(systemd_quote "$PORT") --data-dir $(systemd_quote "$DATA_DIR")
Restart=always
RestartSec=10
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
UNIT

run_as_root install -m 0644 "$unit_file" "/etc/systemd/system/$SERVICE_NAME.service"
run_as_root systemctl daemon-reload
run_as_root systemctl enable "$SERVICE_NAME.service"

if [[ "$START_SERVICE" == "1" ]]; then
  run_as_root systemctl restart "$SERVICE_NAME.service"
fi

echo "Installed systemd service $SERVICE_NAME.service"
echo "Dashboard URL: http://$HOST:$PORT"
echo "Status: sudo systemctl status $SERVICE_NAME.service"
echo "Logs:   sudo journalctl -u $SERVICE_NAME.service -f"
