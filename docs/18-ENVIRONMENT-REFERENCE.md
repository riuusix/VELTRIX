# 18 — Environment Variables Reference (VELTRIX)

> **Security Rule**: This document lists variable names and purposes only. Never place real secrets in Git, docs, or `NEXT_PUBLIC_*` frontend variables.

## Backend & Go Collector (`/etc/veltrix/backend.env` in Production, `backend/.env` Locally)

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `ENV` | Recommended | `development` | Set to `production` on VPS to disable public `/docs`, `/redoc`, `/openapi.json`. |
| `DATABASE_URL` | **Yes** | — | Supabase PostgreSQL connection string (`sslmode=require`, Transaction Pooler port `6543` or Direct `5432`). Shared by FastAPI and Go Collector. |
| `COINGECKO_API_KEY` | No | *(empty)* | Optional CoinGecko Demo API key for higher rate limits. |
| `COINGECKO_BASE_URL` | No | `https://api.coingecko.com/api/v3` | CoinGecko API base URL. |
| `COLLECTOR_INTERVAL_SECONDS` | No | `60` | Collection interval in seconds (minimum `10`). |
| `HTTP_TIMEOUT_SECONDS` | No | `15` | External HTTP request timeout in seconds. |
| `FX_BASE_URL` | No | `https://api.frankfurter.dev/v1` | Frankfurter ECB exchange-rate API base URL. |
| `FX_CACHE_TTL_SECONDS` | No | `3600` | In-memory TTL cache for USD/IDR rates (minimum `60`). |
| `CORS_ORIGINS` | **Yes (Prod)** | `http://localhost:3000` | Comma-separated allowed browser origins (exact production frontend URL). |
| `API_RATE_LIMIT_PER_MINUTE` | No | `120` | Per-IP sliding-window API rate limit per 60s (minimum `10`; `/health` exempt). |
| `TELEGRAM_BOT_TOKEN` | **Yes (Bot)** | — | Bot token from `@BotFather`. Server-side only; redacted from logs/errors. |
| `TELEGRAM_ALLOWED_CHAT_IDS` | **Yes (Bot)** | — | Comma-separated authorized Telegram chat IDs (empty = deny all). |
| `TELEGRAM_WEBHOOK_SECRET` | **Yes (Webhook)** | — | Random secret verified via `X-Telegram-Bot-Api-Secret-Token` on `POST /api/telegram/webhook`. |
| `TELEGRAM_ALERT_PRICE_CHANGE_PCT` | No | `5.0` | Percentage threshold for price-movement alerts (minimum `0.5`). |
| `TELEGRAM_ALERT_COOLDOWN_SECONDS` | No | `1800` | Cooldown window per alert key in seconds (minimum `60`). |
| `TELEGRAM_REQUEST_TIMEOUT_SECONDS` | No | `20` | Max execution timeout for a single Telegram market-data request (minimum `1.0`). |

## Frontend (Vercel Environment / `frontend/.env.local`)

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `NEXT_PUBLIC_API_BASE_URL` | **Yes (Prod)** | `http://localhost:8000` | Public HTTPS URL of the VELTRIX FastAPI backend (e.g. `https://api.yourdomain.com`). |
