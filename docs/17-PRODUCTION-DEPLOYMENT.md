# 17 — Production Deployment Guide (VELTRIX)

## 1. Prerequisites
- Ubuntu 24.04 LTS VPS (1–2 vCPU, 1–2 GB RAM, Singapore/AP-Southeast recommended) with SSH access.
- DNS `A` record: `api.yourdomain.com` → `<VPS_PUBLIC_IP>`.
- Vercel account connected to the VELTRIX Git repository (root directory: `frontend/`).
- Existing Supabase project (`TrackerThings`, schema `gram_market`).

## 2. VPS One-Time Bootstrap
```bash
# 1. Create non-root service user and install runtimes (Python 3, Go, Caddy)
sudo useradd --system --create-home --shell /usr/sbin/nologin veltrix
sudo apt update && sudo apt install -y python3 python3-venv golang-go caddy git curl

# 2. Clone repository into /opt/veltrix
sudo mkdir -p /opt/veltrix /etc/veltrix
sudo chown -R veltrix:veltrix /opt/veltrix
sudo -u veltrix git clone <YOUR_REPO_URL> /opt/veltrix

# 3. Create production environment file (NEVER commit this file)
sudo cp /opt/veltrix/backend/.env.example /etc/veltrix/backend.env
sudo chown veltrix:veltrix /etc/veltrix/backend.env
sudo chmod 600 /etc/veltrix/backend.env
sudo nano /etc/veltrix/backend.env
# Set: ENV=production, DATABASE_URL, CORS_ORIGINS=https://veltrix.yourdomain.com,
#      TELEGRAM_BOT_TOKEN, TELEGRAM_ALLOWED_CHAT_IDS, TELEGRAM_WEBHOOK_SECRET
```

## 3. Deploy Backend & Go Collector
```bash
cd /opt/veltrix
chmod +x deploy/scripts/deploy-vps.sh
./deploy/scripts/deploy-vps.sh
```
Verify local VPS health: `curl -fsS http://127.0.0.1:8000/health`

## 4. Configure HTTPS Reverse Proxy (Caddy)
```bash
sudo cp /opt/veltrix/deploy/caddy/Caddyfile /etc/caddy/Caddyfile
# Replace api.yourdomain.com with your real API domain
sudo nano /etc/caddy/Caddyfile
sudo systemctl enable --now caddy
sudo systemctl reload caddy
```
Verify public HTTPS: `curl -fsS https://api.yourdomain.com/health`

## 5. Enable Telegram Bot (Choose Exactly ONE Mode)
- **Option A — Webhook Mode (Recommended with HTTPS domain)**:
  Ensure `veltrix-telegram.service` is **stopped & disabled**, then register webhook:
  ```bash
  curl -fsS -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/setWebhook" \
    -d "url=https://api.yourdomain.com/api/telegram/webhook" \
    -d "secret_token=${TELEGRAM_WEBHOOK_SECRET}"
  ```
- **Option B — Long-Polling Fallback (No domain yet)**:
  Delete any webhook (`deleteWebhook`), then:
  ```bash
  sudo systemctl enable --now veltrix-telegram.service
  ```

## 6. Deploy Frontend on Vercel
1. Import repository in Vercel → set **Root Directory** to `frontend`.
2. Add Environment Variable: `NEXT_PUBLIC_API_BASE_URL=https://api.yourdomain.com`.
3. Deploy and attach custom domain (e.g. `veltrix.yourdomain.com`).
4. Ensure `CORS_ORIGINS` in `/etc/veltrix/backend.env` matches the exact Vercel/custom domain origin, then `sudo systemctl restart veltrix-backend`.
