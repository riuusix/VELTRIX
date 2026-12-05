# 14 — Deployment Strategy & Hosting Comparison (VELTRIX)

## 1. Selected Production Allocation
| Component | Selected Host | Why Chosen | Est. Monthly Cost |
|---|---|---|---|
| **Frontend (Next.js 16)** | **Vercel (Hobby)** | Zero-config Next.js 16 App Router support, global CDN, automatic HTTPS, instant git rollbacks. | **$0 / mo** |
| **Backend + Go Collector + Telegram** | **Single Linux VPS** (Ubuntu 24.04 LTS, 1–2 vCPU, 1–2 GB RAM, **Singapore / AP-Southeast** region) | Supports persistent `systemd` background daemons (`collector`, `uvicorn`) without serverless sleep limits, low latency to Supabase `ap-southeast-2`, automatic HTTPS via Caddy, simple SSH/journald ops. | **~$5 – $6 / mo** (e.g. Vultr / DigitalOcean / Lightsail / Hetzner SG) |
| **Database** | **Existing Supabase** (`TrackerThings`, `ap-southeast-2`) | Already active (`ACTIVE_HEALTHY`), isolated `gram_market` schema, zero migration risk. | **$0 / mo** (current plan) |
| **Domain & DNS** | User-owned domain (e.g. `veltrix.yourdomain.com` + `api.yourdomain.com`) | Required for automatic Caddy Let's Encrypt TLS & Telegram Webhook mode. | **~$1 / mo** (~$10–12/yr) |
| **Total Estimated Cost** | | | **~$5 – $7 / mo** |

## 2. Alternatives Evaluated & Rejected
- **Serverless-only (Vercel Functions / Render Free / Railway Free) for Collector & Telegram**: Rejected because free/serverless tiers sleep after inactivity, breaking 60s continuous ingestion and risking duplicate polling instances on cold starts.
- **Docker Compose / Kubernetes**: Rejected under Ponytail FULL — `systemd` + native Go binary + Python `.venv` + Caddy uses `< 150 MB` total RAM with zero container registry or orchestration overhead.
- **Second Database / Redis**: Unjustified for single-user/low-traffic personal intelligence; single-worker FastAPI + Supabase PgBouncer is simpler and cheaper.

## 3. Telegram Update Mode Decision
- **Primary (Production with HTTPS domain)**: **Webhook mode** (`POST https://api.yourdomain.com/api/telegram/webhook`) protected by `TELEGRAM_WEBHOOK_SECRET` (`X-Telegram-Bot-Api-Secret-Token`). Zero extra process needed; runs inside `veltrix-backend.service`.
- **Fallback (Pre-domain / IP-only VPS)**: **Long-polling mode** via `veltrix-telegram.service`.
- **Strict Rule**: **NEVER** run `veltrix-telegram.service` while a Telegram webhook is registered for the same `TELEGRAM_BOT_TOKEN`.
- **Rollback**: To switch from webhook → polling, call `deleteWebhook`, then `sudo systemctl enable --now veltrix-telegram.service`. To switch from polling → webhook, run `sudo systemctl disable --now veltrix-telegram.service`, then call `setWebhook` with `secret_token`.

## 4. User Approvals Required Before Cloud Provisioning
1. Select & provision a Linux VPS (Ubuntu 24.04 LTS, Singapore/Sydney region) — paid ~$5–6/mo.
2. Provide or purchase a domain name (for `api.<domain>` and `<domain>`).
3. Connect Git repository to Vercel (free Hobby tier) and set `NEXT_PUBLIC_API_BASE_URL`.
