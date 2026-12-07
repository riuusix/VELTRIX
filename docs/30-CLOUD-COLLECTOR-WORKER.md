# 30 — Cloud Market Collector (Cloudflare Worker — Phase B2)

## 1. Architecture Decision: Approach B (Cloudflare Worker → Authenticated Backend Ingestion)
Evaluated options on **Cloudflare Workers Free Plan**:
- **Approach A (Direct PostgreSQL from Worker)** — **Rejected**:
  - Cloudflare Hyperdrive requires **Workers Paid ($5/mo)**.
  - Pure-JS Postgres TLS + SCRAM-SHA-256 auth via `cloudflare:sockets` risks exceeding Workers Free **10 ms CPU limit** (`Error 1102`) and duplicates all SQL, advisory-lock, and hourly-aggregation logic.
- **Approach B (Selected — Cloudflare Worker + Authenticated `POST /api/internal/collect`)**:
  - Worker (`collector-worker/src/index.ts`, zero npm runtime deps, `< 2 ms` CPU) fetches CoinGecko (`the-open-network`), validates every field strictly, handles HTTP 429 (0 retry) and HTTP 5xx/network errors (bounded exponential backoff), and POSTs the validated snapshot to `POST /api/internal/collect` with `X-Collector-Secret`.
  - Backend (`backend/app/main.py` + `ingest_market_quote` in `backend/app/collector.py`) verifies `X-Collector-Secret` via `hmac.compare_digest`, re-validates payload at the trust boundary, acquires PostgreSQL `pg_try_advisory_xact_lock('veltrix_collector_coingecko')` (100% mutex with Go Collector & Python Collector), upserts idempotently into `gram_market.market_prices`, aggregates completed UTC `hourly_candles` (`snapshot_agg`, `>= 2` snapshots), and records `collector_runs` (`running` → `success`/`failed`).

## 2. Free-Tier Feasibility Estimates (`*/5 * * * *` — Every 5 Minutes UTC)
| Resource | 5-Min Cron (`*/5 * * * *`) | Free-Tier Limit | Utilization |
|---|---:|---:|---:|
| Cloudflare Worker invocations | `288 / day` (`8,640 / 30-day mo`) | `100,000 / day` | **0.29%** |
| Cloudflare Worker CPU time | `< 2 ms / invocation` (I/O wait excluded) | `10 ms / invocation` | **< 20%** |
| Cloudflare Cron Triggers | `1` | `5` per account | **20%** |
| CoinGecko Public/Demo API | `288 / day` (`8,640 / 30-day mo`) | Demo `10,000 / mo` (Public ~10–30/min) | **86.4%** of Demo free tier (safe) |
| Supabase Storage (`market_prices`) | `288 rows / day` (~40 KB/day) | `500 MB` Free | **~1.2 MB / month** |
| Vercel Hobby Invocations | `8,640 / 30-day mo` | `1,000,000 / mo` | **0.86%** |

## 3. Local Testing
```powershell
# 1. Worker unit tests (Node 24 native TypeScript + node:test, zero npm install)
cd collector-worker
npm test

# 2. Backend ingestion & full regression tests
cd backend
$env:PYTHONPATH="."; .\.venv\Scripts\pytest.exe -v
```

## 4. Cloud Deployment Steps (Requires User Approval & Cloudflare Account)
1. **Backend (Vercel `veltrix-backend`)**:
   - Generate a 32+ char random secret and set `COLLECTOR_CRON_SECRET` in Vercel Environment Variables (`veltrix-backend`), then deploy the updated backend (`POST /api/internal/collect`).
2. **Cloudflare Worker (`collector-worker/`)**:
   ```powershell
   cd collector-worker
   npx wrangler login
   npx wrangler secret put VELTRIX_API_URL        # https://veltrix-backend-weld.vercel.app
   npx wrangler secret put COLLECTOR_CRON_SECRET  # exact match with Vercel backend
   # Optional: npx wrangler secret put COINGECKO_API_KEY
   npx wrangler deploy
   ```
3. **Verify Live**:
   - Trigger one test run in Cloudflare Dashboard (or wait 1–2 minutes for Cron Trigger), then check `GET https://veltrix-backend-weld.vercel.app/api/collector/status?limit=5` to confirm `status: "success"`, `records_saved: 1`, and fresh `Last successful run`.
   - Stop the local Windows Task Scheduler collector (`.\scripts\collector-task.ps1 -Action stop`) once cloud collection is verified so only one collector runs routinely (advisory lock protects against accidental overlap).
