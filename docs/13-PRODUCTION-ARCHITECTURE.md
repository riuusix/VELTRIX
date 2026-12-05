# 13 — Production Architecture (VELTRIX)

## 1. Verified Component Inventory
| Layer | Stack & Version | Runtime / Dependency Footprint | Role |
|---|---|---|---|
| **Frontend** | Next.js `16.4.6` (App Router), React `19.3`, TypeScript `5`, Tailwind CSS `4.3`, Recharts `3.11`, shadcn/ui | Node.js `>=20` | Read-only institutional dashboard (`USD \| IDR`, 60s visibility-aware refresh, security headers). Never connects directly to Supabase. |
| **Backend API** | Python `3.13`, FastAPI `0.115.12`, Uvicorn `0.34.0`, `psycopg[binary] 3.2.6`, `httpx 0.28.1`, `scikit-learn 1.6.1` | Single-worker ASGI (`--workers 1`) | REST API, Market Analysis, Dynamic Currency (Frankfurter ECB), ML Readiness & Inference, Telegram Webhook (`POST /api/telegram/webhook`), rate limiter & security middleware. |
| **Market Collector** | Go `1.26.2`, `github.com/jackc/pgx/v5 v5.13.0` | Static native binary (`~10.5 MB`, ~19 MB RAM idle) | Persistent 60s CoinGecko ingestion (`the-open-network`), `pg_try_advisory_xact_lock`, idempotent upserts, completed-hour `hourly_candles` (`snapshot_agg`). |
| **Database** | Supabase PostgreSQL `17.11` (`TrackerThings`, `ap-southeast-2`, ref `uflnrwethcwkxjvsngqv`) | Managed Postgres + PgBouncer Transaction Pooler (port `6543`) | Isolated schema `gram_market` (`assets`, `market_prices`, `hourly_candles`, `collector_runs`), RLS deny-by-default. Schema `public` untouched. |
| **Telegram Bot** | Python `backend/app/telegram_bot.py` (`httpx`, zero extra deps) | **Webhook mode** (via FastAPI + Caddy HTTPS) OR **Polling fallback** (`veltrix-telegram.service`) | Informational intelligence assistant (8 commands, HTML UX, inline keyboards, single-active-request per chat, strict chat allowlist, alert engine). |

## 2. Production Topology
```text
                    [Users / Browser]
                           │ HTTPS
                           ▼
               [Vercel Edge (Next.js 16)]
                           │ HTTPS (GET /api/*, CORS allowlist)
                           ▼
[Telegram API] ──HTTPS──► [Caddy Reverse Proxy (Auto Let's Encrypt TLS)]
  (Webhook POST)           │ 127.0.0.1:8000
                           ▼
              ┌─────────────────────────────┐
              │   Single Ubuntu 24.04 VPS   │
              │  • veltrix-backend.service  │  (FastAPI + Telegram Webhook)
              │  • veltrix-collector.service│  (Go binary, 60s loop)
              └──────────────┬──────────────┘
                             │ TLS (sslmode=require, port 6543)
                             ▼
              [Supabase PostgreSQL (ap-southeast-2)]
                      schema: gram_market
```

## 3. Audit Findings Resolved in Phase 7
- **Localhost defaults**: `frontend/lib/api.ts` defaults to `http://localhost:8000` when `NEXT_PUBLIC_API_BASE_URL` is unset; production Vercel/host must set `NEXT_PUBLIC_API_BASE_URL=https://api.yourdomain.com`. `CORS_ORIGINS` must be set to the exact production frontend origin.
- **OpenAPI exposure**: FastAPI `/docs`, `/redoc`, `/openapi.json` are now automatically disabled when `ENV=production`.
- **Rate limiting & security headers**: Added sliding-window per-IP rate limiter (`API_RATE_LIMIT_PER_MINUTE=120`, bypassing `/health`) and security headers on both FastAPI and `frontend/next.config.ts`.
- **Single-worker design**: `--workers 1` keeps in-memory `ActiveRequestRegistry` (Telegram single-active-request lock), `_rate_limiter`, and `_currency_service` cache consistent without introducing Redis.
- **Immutable GRAM Identity**: Native `GRAM` (`network='ton'`, `contract_address=NULL`, `provider='coingecko'`, `provider_asset_id='the-open-network'`) preserved across all components.
