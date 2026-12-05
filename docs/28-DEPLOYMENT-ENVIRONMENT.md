# 28 — Deployment Environment & Security Inventory (VELTRIX Phase B1)

> **Security Rule**: Never commit `.env` files, never print secret values, and never place server-side secrets in `NEXT_PUBLIC_*` variables.

## 1. Environment Variable Inventory

| Variable | Component | Required | Visibility | Where to Configure |
|---|---|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | Frontend (`frontend/lib/api.ts`) | **Yes (Prod)** | **Public** | Vercel Frontend Project (Production & Preview) / local `frontend/.env.local` |
| `ENV` | Backend (`backend/app/config.py`) | Recommended (`production`) | Non-secret | Backend Host (Vercel Backend / VPS `/etc/veltrix/backend.env`) |
| `DATABASE_URL` | Backend & Go Collector | **Yes** | **Secret** | Backend Host & Collector Host (Supabase Pooler `sslmode=require`) |
| `CORS_ORIGINS` | Backend (`backend/app/main.py`) | **Yes (Prod)** | Non-secret | Backend Host (exact production frontend origin, e.g. `https://<app>.vercel.app`) |
| `API_RATE_LIMIT_PER_MINUTE` | Backend (`backend/app/main.py`) | Optional (`120`) | Non-secret | Backend Host |
| `COINGECKO_API_KEY` | Backend & Go Collector | Optional | **Secret** | Collector / Backend Host |
| `COINGECKO_BASE_URL` | Backend & Go Collector | Optional | Non-secret | Default `https://api.coingecko.com/api/v3` |
| `COLLECTOR_INTERVAL_SECONDS` | Backend & Go Collector | Optional (`60`) | Non-secret | Collector / Backend Host |
| `HTTP_TIMEOUT_SECONDS` | Backend & Go Collector | Optional (`15`) | Non-secret | Backend / Collector Host |
| `FX_BASE_URL` | Backend (`backend/app/currency.py`) | Optional | Non-secret | Default `https://api.frankfurter.dev/v1` |
| `FX_CACHE_TTL_SECONDS` | Backend (`backend/app/currency.py`) | Optional (`3600`) | Non-secret | Backend Host |
| `TELEGRAM_BOT_TOKEN` | Backend / Telegram Bot | **Yes (Bot)** | **Secret** | Backend Host (never in frontend or Git) |
| `TELEGRAM_ALLOWED_CHAT_IDS` | Backend / Telegram Bot | **Yes (Bot)** | **Secret** | Backend Host (empty = deny all) |
| `TELEGRAM_WEBHOOK_SECRET` | Backend (`POST /api/telegram/webhook`) | **Yes (Webhook)** | **Secret** | Backend Host + Telegram `setWebhook` |
| `TELEGRAM_ALERT_PRICE_CHANGE_PCT` | Backend / Alert Engine | Optional (`5.0`) | Non-secret | Backend Host |
| `TELEGRAM_ALERT_COOLDOWN_SECONDS` | Backend / Alert Engine | Optional (`1800`) | Non-secret | Backend Host |
| `TELEGRAM_REQUEST_TIMEOUT_SECONDS` | Backend / Telegram Bot | Optional (`20`) | Non-secret | Backend Host |

## 2. Verified Security Controls
- `.gitignore` ignores `.env`, `.env.local`, `.env.*.local`, `backend/artifacts/`, `collector-go/*.exe`.
- `frontend/` contains **zero** Supabase keys, DB URLs, or Telegram tokens; only `NEXT_PUBLIC_API_BASE_URL` is referenced.
- Database tables remain strictly isolated inside `gram_market` (RLS deny-by-default; `public` untouched).
- GRAM asset identity (`GRAM`, `network='ton'`, `contract_address=NULL`, `provider='coingecko'`, `provider_asset_id='the-open-network'`) is unchanged.
