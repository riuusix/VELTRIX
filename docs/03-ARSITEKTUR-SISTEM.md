# 03 — Arsitektur Sistem (VELTRIX)

## 1. Gambaran Umum
VELTRIX dirancang secara modular dan sederhana (prinsip Ponytail) dengan pemisahan tegas antara **data collector**, **backend API**, **database terisolasi**, dan **frontend dashboard**.

```text
[CoinGecko API]
       │ (polling berkala 60 detik, batch 1 request)
       ▼
[VELTRIX Collector]  ──►  [Supabase PostgreSQL: schema gram_market]
 (proses terpisah)               ▲
                                 │ (SQL read-only / server-side)
                          [FastAPI Backend]
                                 ▲
                                 │ (HTTP JSON)
                          [Next.js Dashboard — Phase 3]
```

## 2. Komponen Utama (Status Phase 3)
- **Database (`gram_market`)**: Berjalan di project Supabase yang sama dengan TrackerThings, terisolasi penuh dari schema `public`, dengan RLS *deny-by-default*.
- **Provider Adapter (`backend/app/providers/coingecko.py`)**: Mengambil data pasar dari CoinGecko `/api/v3/simple/price`, memvalidasi nilai numerik non-negatif, memisahkan `observed_at` vs `fetched_at`, dan menangani timeout/rate limit.
- **Data Collector (Hybrid Go + Python Fallback)**:
  - **Go Collector (`collector-go/`)**: Worker ingestion utama berbasis Go `1.26.2` + `github.com/jackc/pgx/v5` (`QueryExecModeSimpleProtocol`, `pg_try_advisory_xact_lock(hashtext('veltrix_collector_coingecko'))`), terverifikasi live via Windows Task Scheduler (`scripts/collector-task.ps1`, `10.55 MB`, RAM idle `19.11 MB`).
  - **Python Collector (`backend/app/collector.py`)**: Tetap dipertahankan utuh sebagai fallback; jangan menjalankan keduanya secara bersamaan.
- **Frontend Dashboard (`frontend/`)**: Next.js App Router + TypeScript + Tailwind CSS v4 + shadcn/ui + Recharts dengan Currency Selector (`USD | IDR`), auto-refresh otomatis 60 detik saat tab aktif (`Auto-refresh: ON` / `PAUSED`), monitoring freshness collector (`Active · Fresh` / `Stopped · Stale` / `Collector error`), Market Intelligence, dan panel ML Price Estimates. Browser **tidak pernah** mengakses Supabase secara langsung.
- **Seed Aset (`backend/app/seed_assets.py`)**: Upsert idempoten untuk aset native **Gram (`GRAM`)** (`network='ton'`, `contract_address=NULL`, `provider='coingecko'`, `provider_asset_id='the-open-network'`).
- **Backend API (`backend/app/main.py`)**: FastAPI dengan koneksi `psycopg` langsung ke `gram_market` untuk menyediakan endpoint health, aset, harga terbaru, riwayat harga, status collector, dan analisis pasar (`/api/analysis/*`).
- **Market Analysis Engine (`backend/app/analysis.py`)**: Modul pure-Python (tanpa dependency eksternal tambahan) untuk membersihkan/mengurutkan *periodic market snapshots*, menghitung SMA (7/20/50), EMA (7/20/50), RSI (14), MACD (12, 26, 9), klasifikasi Trend, Volatility, Momentum, serta Market Summary.
- **Dynamic Currency System (`backend/app/currency.py`)**: USD sebagai base currency; konversi IDR dihitung dinamis (`price_usd * usd_idr_rate`, presisi `Decimal`) menggunakan adapter **Frankfurter API (ECB)** dengan in-memory TTL cache (default 3600 detik) dan *stale fallback* (`fresh`, `stale`, `unavailable`).
- **ML Pipeline & Prediction Engine (`backend/app/ml.py`)**: Dataset supervised USD berbasis *periodic snapshots* bebas data leakage, 19 fitur kausal, perbandingan 4 model (Naive Baseline, Linear Regression, Random Forest, Gradient Boosting) dengan purged chronological 80/20 split, persistensi file di `backend/artifacts/ml/` terverifikasi SHA-256, metadata `qualification_status` + `baseline_comparison`, dan endpoint `/api/predictions/*` + `/api/ml/*`.
- **Informational Telegram Bot (`backend/app/telegram_bot.py` & `POST /api/telegram/webhook`)**: Pendamping monitoring read-only (`/start`, `/help`, `/price`, `/market`, `/predict`, `/status`, `/history`, `/analysis`) tanpa dependency tambahan (`httpx`), strict chat allowlist (`TELEGRAM_ALLOWED_CHAT_IDS`), verifikasi webhook secret (`hmac.compare_digest`), dan `AlertEvaluator` dengan cooldown/deduplikasi/stale-data guard.

## 3. Prinsip Keamanan & Reliabilitas
- Kredensial (`DATABASE_URL`, `COINGECKO_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`) hanya disimpan di environment variables (`.env` di-ignore oleh Git) dan tidak pernah diekspos ke frontend atau pesan error.
- Kegagalan provider (HTTP 429, 5xx, timeout, JSON tidak valid) dicatat di `collector_runs` dengan `status='failed'` tanpa menghentikan loop utama.
- Nilai yang tidak tersedia dari provider disimpan sebagai `NULL`, tidak pernah diisi angka palsu.
