#!/usr/bin/env bash
# Minimal idempotent deployment script for Ubuntu 24.04 VPS (/opt/veltrix).
# Secrets live ONLY in /etc/veltrix/backend.env (chmod 600, owned by veltrix:veltrix).
set -euo pipefail

APP_DIR="/opt/veltrix"

echo "[1/4] Updating Python backend virtualenv..."
cd "$APP_DIR/backend"
if [ ! -d ".venv" ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q

echo "[2/4] Building Go collector binary..."
cd "$APP_DIR/collector-go"
go build -trimpath -ldflags="-s -w" -o collector .

echo "[3/4] Installing systemd unit files..."
sudo cp "$APP_DIR/deploy/systemd/veltrix-backend.service" /etc/systemd/system/
sudo cp "$APP_DIR/deploy/systemd/veltrix-collector.service" /etc/systemd/system/
sudo cp "$APP_DIR/deploy/systemd/veltrix-telegram.service" /etc/systemd/system/
sudo systemctl daemon-reload

echo "[4/4] Restarting core services..."
sudo systemctl enable --now veltrix-backend.service
sudo systemctl enable --now veltrix-collector.service
sudo systemctl restart veltrix-backend.service veltrix-collector.service

echo "Health check:"
curl -fsS http://127.0.0.1:8000/health
echo ""
echo "Done. Configure Caddyfile for HTTPS webhook mode, OR enable veltrix-telegram.service for polling mode (never both)."
