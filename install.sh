#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/urnetwork-hy2-gateway"
ENV_DIR="/etc/urnetwork-gateway"
ENV_FILE="$ENV_DIR/gateway.env"

mkdir -p "$APP_DIR" "$ENV_DIR"
cp "$(dirname "$0")/app.py" "$APP_DIR/app.py"
chmod +x "$APP_DIR/app.py"

if [ ! -f "$ENV_FILE" ]; then
  cp "$(dirname "$0")/.env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "Created $ENV_FILE — please edit PANEL_PASSWORD and Hysteria2 settings before starting."
fi

cat << 'EOF' > /etc/systemd/system/urnetwork-gateway.service
[Unit]
Description=URnetwork Hysteria2 Gateway Web Control Panel
After=network-online.target hysteria-urnetwork.service
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile=/etc/urnetwork-gateway/gateway.env
ExecStart=/usr/bin/python3 /opt/urnetwork-hy2-gateway/app.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now urnetwork-gateway
systemctl status urnetwork-gateway --no-pager -l
