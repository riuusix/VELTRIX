# 19 — Production Operations Runbook (VELTRIX)

## 1. Quick Service Status & Logs (VPS)
```bash
# Check service states
sudo systemctl status veltrix-backend veltrix-collector caddy --no-pager

# Tail live logs (bounded by journald)
sudo journalctl -u veltrix-backend -f -n 50
sudo journalctl -u veltrix-collector -f -n 50

# Check API & DB health
curl -fsS https://api.yourdomain.com/health
curl -fsS "https://api.yourdomain.com/api/collector/status?limit=5"
```

## 2. Start / Stop / Restart Services
```bash
# Restart FastAPI backend (also serves Telegram webhook)
sudo systemctl restart veltrix-backend

# Restart Go collector (safe: advisory lock prevents duplicate writes)
sudo systemctl restart veltrix-collector

# Stop collector temporarily for maintenance
sudo systemctl stop veltrix-collector

# Telegram long-polling fallback ONLY (do NOT run if webhook is active)
sudo systemctl restart veltrix-telegram
```

## 3. Deploying Application Updates
```bash
cd /opt/veltrix
sudo -u veltrix git pull --ff-only
./deploy/scripts/deploy-vps.sh
```
Frontend updates deploy automatically on push via Vercel.

## 4. Troubleshooting Common Incidents
- **Stale market data (`Stopped · Stale`)**:
  1. Check `sudo systemctl status veltrix-collector`.
  2. Inspect `sudo journalctl -u veltrix-collector -n 50` for CoinGecko `HTTP 429` or DB timeouts.
  3. Restart with `sudo systemctl restart veltrix-collector` and verify a new row via `GET /api/collector/status`.
- **Telegram bot not replying**:
  1. Confirm `telegram_configured: true` in `GET /health`.
  2. In webhook mode, verify `getWebhookInfo` shows zero pending errors and `X-Telegram-Bot-Api-Secret-Token` matches `TELEGRAM_WEBHOOK_SECRET`.
  3. Confirm user's chat ID is listed in `TELEGRAM_ALLOWED_CHAT_IDS`.
- **ML forecasts show "Belum tersedia" / `Not qualified`**:
  1. Run `GET /api/ml/readiness?symbol=GRAM` to inspect snapshot count, aligned targets, and span hours (`1H >= 4h`, `24H >= 72h`, `7D >= 336h`).
  2. Once qualified, run training on VPS:
     ```bash
     cd /opt/veltrix/backend
     sudo -u veltrix .venv/bin/python -m app.train_models
     ```
- **Rotating secrets**: Follow `docs/15-SECURITY-OPERATIONS.md` Section 3.
- **Database backup & restore**: Follow `docs/16-MONITORING-AND-RECOVERY.md` Section 3.
