# 04 — Fitur yang Sudah Diimplementasikan (VELTRIX)

> Fitur hanya dicatat sebagai **Selesai** setelah fungsi utamanya berjalan dan diuji.

## Phase 1 — Database Foundation
- [x] Schema terisolasi `gram_market` di Supabase (`assets`, `market_prices`, `hourly_candles`, `collector_runs`).
- [x] RLS *deny-by-default* pada seluruh tabel `gram_market` tanpa menyentuh schema `public` TrackerThings.
- [x] Verifikasi dan konfirmasi final identitas aset native **Gram (`GRAM`)** pada jaringan TON (`the-open-network`, `contract_address = NULL`).

## Phase 2 — Backend & Data Collector
- [x] Adapter CoinGecko (`/api/v3/simple/price`) terverifikasi live untuk `the-open-network` (USD, IDR, 24h volume, market cap, `last_updated_at`).
- [x] Skrip seed idempoten aset native GRAM (`backend/app/seed_assets.py`).
- [x] Data collector mandiri (`backend/app/collector.py`) dengan mode `--once` dan loop berkala (default 60 detik), idempotensi `ON CONFLICT (asset_id, source, bucket_at)`, dan pencatatan `collector_runs` (`running` -> `success`/`failed`).
- [x] Backend FastAPI (`backend/app/main.py`) dengan endpoint `/health`, `/api/assets`, `/api/prices/latest`, `/api/prices/history`, dan `/api/collector/status`.
- [x] Audit Phase 2.1: path eksplisit `backend/.env`, kompatibilitas Supabase PgBouncer (`prepare_threshold=None`), dan sanitasi pesan error `/health`.
- [x] Uji integrasi end-to-end live ke Supabase `gram_market` (`seed_assets`, `collector --once`, verifikasi tabel via Supabase MCP, dan 5 endpoint FastAPI live — seluruhnya lulus).

## Phase 3 — Dashboard Web (VELTRIX)
- [x] Scaffolding `frontend/` menggunakan Next.js App Router, TypeScript, Tailwind CSS v4, shadcn/ui (`button`, `badge`, `skeleton`), dan Recharts.
- [x] Klien API terketik (`frontend/lib/api.ts`) yang mengonsumsi 5 endpoint FastAPI (`/health`, `/api/assets`, `/api/prices/latest`, `/api/prices/history`, `/api/collector/status`) tanpa akses langsung ke Supabase dari browser.
- [x] Tampilan Dark Mode institusional **VELTRIX** (*Track. Analyze. Predict.*) dengan navigasi (`Overview` aktif; `Market`, `Analytics`, `Predictions`, `Portfolio`, `Settings` berstatus `Soon`/disabled).
- [x] Market Overview Strip (USD, IDR, 24h Change jujur/`Unavailable` jika histori < 20 jam, 24h Volume, Market Cap, timestamp snapshot, sumber data).
- [x] Market Chart (`PriceChart`) dengan selector rentang waktu (`1H`, `6H`, `24H`, `7D`, `ALL`), tooltip kustom, serta pembedaan tegas kondisi loading, error, empty, dan single-snapshot.
- [x] Panel `Market Intelligence` (`Unavailable` hingga Phase 4) dan `System Status` (koneksi Backend, Database `gram_market`, status Collector, last successful run, data source, serta tombol `Refresh data`).
- [x] Verifikasi penuh: `tsc --noEmit`, `npm run lint`, `npm run build`, serta uji UI live desktop (`1440×900`) dan mobile (`390×844`) via `browser` subagent (0 console error, 23/23 HTTP 200).

## Phase 4 — Market Analysis Engine
- [x] Engine analisis pure-Python (`backend/app/analysis.py`) tanpa dependency eksternal tambahan: pembersihan/pengurutan/deduplikasi seri harga, SMA (7/20/50), EMA (7/20/50), Wilder's RSI (14), MACD (12, 26, 9), klasifikasi Trend (`Bullish`/`Bearish`/`Sideways`/`Insufficient Data`), Volatility (`Low`/`Moderate`/`High`/`Insufficient Data`), Momentum (`Positive`/`Negative`/`Neutral`/`Insufficient Data`), dan Market Summary.
- [x] 4 endpoint FastAPI baru: `/api/analysis/indicators`, `/api/analysis/trend`, `/api/analysis/volatility`, dan `/api/analysis/summary` dengan metadata `data_basis: "periodic_market_snapshots"`, `sample_count`, `analyzed_at`, serta pembedaan tegas `ok`, `insufficient_data`, dan `unavailable`.
- [x] Integrasi panel **Market Intelligence** live pada dashboard (`frontend/components/market-intelligence.tsx`) dengan state loading, error, unavailable, dan insufficient-data yang jujur.
- [x] Verifikasi penuh: 18/18 unit tests backend (`pytest`), `tsc --noEmit`, `npm run lint`, `npm run build`, dan uji live browser desktop (`1440×900`) + mobile (`390×844`) (0 console error, 18/18 HTTP 200).

## Phase 5 — Dynamic Currency System & Machine Learning Infrastructure
### Implemented & Tested
- [x] **Dynamic Currency System** (`backend/app/currency.py` + `GET /api/currency/rates`): Adapter Frankfurter ECB (`frankfurter_ecb`), presisi `Decimal`, TTL cache 1 jam, *stale fallback* (`fresh`/`stale`/`unavailable`), 5 unit tests lulus, dan terverifikasi live (`USD/IDR 18.361 fresh`).
- [x] **Currency Selector UI (`USD | IDR`)**: Konversi dinamis konsisten untuk Spot price, 24h volume, Market cap, Price History chart, SMA/EMA, dan estimasi prediksi tanpa mengubah base USD.
- [x] **ML Pipeline & Prediction API** (`backend/app/ml.py` + `/api/predictions/latest`, `/api/predictions/history`, `/api/ml/models`, `/api/ml/evaluation`): Dataset preparation bebas leakage, 19 fitur kausal, 4 model (`naive_baseline`, `linear_regression`, `random_forest`, `gradient_boosting`), chronological split, MAE/RMSE/sMAPE, persistensi SHA-256, dan 7 unit tests pada fixture sintetis lulus.
- [x] **Predictions Panel UI** (`frontend/components/predictions-panel.tsx`): Menampilkan status jujur `Model unavailable` (1/110 min samples) beserta disclaimer model.

### Unavailable Due to Insufficient Data / Blocked by External Credentials
- [ ] **Live ML Model Training & Live Evaluation (`NEEDS MORE DATA`)**: Pipeline training, purged chronological split, evaluasi, dan gating sudah teruji penuh, namun `gram_market.market_prices` saat ini memiliki `9` valid snapshots (dibutuhkan `≥50` warmup, `≥60` pasangan ter-align, serta span minimum `4 jam` / `72 jam` / `336 jam`).
- [ ] **Live Prediction History Persistence**: Baru diaktifkan setelah model live terlatih dan terkualifikasi.
- [ ] **Live Telegram Bot Connectivity (`BLOCKED`)**: Kode bot, webhook, polling runner, access control, dan alert engine sudah selesai & teruji via mock; koneksi live ke Telegram API menunggu `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_ALLOWED_CHAT_IDS` di `backend/.env`.

## Phase 5.5.1–5.9 — Hybrid Go Collector, Automation, Market Condition & Qualification
- [x] **Go Collector (`collector-go/`)**: Ingestion worker utama berbasis Go (`pgx/v5` `SimpleProtocol`, `pg_try_advisory_xact_lock`, retry 5xx/no-retry 429, agregasi `hourly_candles`, perbaikan partial failure `records_saved`, binary `collector.exe` `10.55 MB`).
- [x] **Windows Task Scheduler (`scripts/collector-task.ps1`)**: Manajemen otomatis `VELTRIX-Go-Collector` (`install`, `start`, `stop`, `status`, `uninstall`) tanpa hak admin.
- [x] **Dashboard 60s Auto-Refresh & Freshness**: Polling 60 detik *tab-visible only* (`Auto-refresh: ON/PAUSED`) dan badge freshness (`Active · Fresh` / `Stopped · Stale` / `Collector error`).
- [x] **Deterministic Market Condition & ML Qualification**: Klasifikasi `market_condition` (`Bullish` / `Bearish` / `Sideways` / `High Volatility` / `Low Volatility` / `Insufficient Data`) di `backend/app/analysis.py` & UI, serta metadata `qualification_status`, `baseline_comparison`, `data_coverage`, dan `limitations` di `backend/app/ml.py` & `predictions-panel.tsx`.
- [x] **Multi-Viewport Browser & Regression Verification**: `49/49` `pytest`, `6/6` Go tests, `tsc`/`lint`/`build`, dan verifikasi live desktop (`1440×900`), tablet (`768×1024`), dan mobile (`390×844`) dengan `0` overflow dan `0` console error.

## Phase 6 — Informational Telegram Bot & Alert Engine
- [x] **Telegram Bot Core (`backend/app/telegram_bot.py`)**: Perintah `/start`, `/help`, `/price`, `/market`, `/predict`, `/status`, `/history`, `/analysis` tanpa dependency tambahan (menggunakan `httpx`), strict chat allowlist (`TELEGRAM_ALLOWED_CHAT_IDS`), sanitasi error (token tidak pernah bocor), dan runner `python -m app.telegram_bot` (long-polling).
- [x] **Telegram Webhook Endpoint (`POST /api/telegram/webhook`)**: Verifikasi header `X-Telegram-Bot-Api-Secret-Token` dengan `hmac.compare_digest`.
- [x] **Informational Alert Engine (`AlertEvaluator`)**: Threshold perubahan harga (`TELEGRAM_ALERT_PRICE_CHANGE_PCT`), perubahan `market_condition`, status collector/stale data, newly qualified ML horizon, cooldown (`TELEGRAM_ALERT_COOLDOWN_SECONDS`), deduplikasi, dan stale-data guard.
- [x] **Unit & Mock Tests (`backend/tests/test_telegram.py`)**: `7` suite test mencakup parsing, access control, seluruh perintah, redaksi token, alert cooldown/dedup/stale-guard, dan verifikasi secret webhook.
