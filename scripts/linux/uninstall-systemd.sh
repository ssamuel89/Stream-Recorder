#!/usr/bin/env bash
set -euo pipefail

SERVICE_NAME="${SERVICE_NAME:-twitch-recorder}"

run_as_root() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

run_as_root systemctl stop "$SERVICE_NAME.service" || true
run_as_root systemctl disable "$SERVICE_NAME.service" || true
run_as_root rm -f "/etc/systemd/system/$SERVICE_NAME.service"
run_as_root systemctl daemon-reload

echo "Removed systemd service $SERVICE_NAME.service"
