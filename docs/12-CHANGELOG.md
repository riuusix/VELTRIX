# 12 — Changelog (VELTRIX)

## [Unreleased]

### Phase 6.5 — ML Deep Audit, Data Integrity & Qualification Hardening
- Memperbaiki 4 defek ML terverifikasi di `backend/app/ml.py` dan `backend/app/readiness.py`:
  1. Menambahkan `is_manifest_qualified()` dan strict baseline-beating qualification gate pada `train_and_evaluate_horizon` & `predict_horizon` (model ML yang tidak mengalahkan `naive_baseline` tidak lagi dikualifikasi/disajikan; mengembalikan `status: "unqualified_worse_than_baseline"`).
  2. Menegakkan `MIN_ALIGNED_SAMPLES = 60` secara eksplisit di `train_and_evaluate_horizon` dan `assess_ml_readiness`.
  3. Menambahkan validasi finite (`NaN`/`Inf` → `ValueError`) pada `compute_regression_metrics`.
  4. Menambahkan `rejection_reasons` eksplisit per horizon dan validasi `is_manifest_qualified` untuk `evaluation_ready` pada `assess_ml_readiness`.
- Menambahkan 2 suite regression test baru di `backend/tests/test_ml.py` (`59/59` `pytest` lulus), memverifikasi integritas live `gram_market` (`9` snapshots, `0` invalid/duplikat), menjalankan benchmark performa/memori ML, dan menulis dokumentasi audit `docs/21-ML-PIPELINE-AUDIT.md` s/d `docs/26-ML-MODEL-PERFORMANCE.md`.

### Phase 7 & 8 Prep — Production Hardening, VPS Deployment Assets & Launch Audit
- **Production Security Hardening**: Menambahkan `ENV` (`production` menonaktifkan `/docs`, `/redoc`, `/openapi.json`), rate limiter per-IP (`API_RATE_LIMIT_PER_MINUTE=120`), global sanitized 500 handler, security headers di `backend/app/main.py` dan `frontend/next.config.ts`, serta pemisahan status `backend`/`database`/`telegram_configured` pada `GET /health`.
- **Telegram UX & Request Management**: Redesign pesan HTML berbahasa Indonesia natural + inline keyboard, serta `ActiveRequestRegistry` (1 permintaan aktif per chat, loading state, edit-in-place, timeout `TELEGRAM_REQUEST_TIMEOUT_SECONDS`, stale lock recovery) untuk polling & webhook.
- **Deployment & Operational Docs**: Menambahkan aset VPS `deploy/systemd/*.service`, `deploy/caddy/Caddyfile`, `deploy/scripts/deploy-vps.sh`, `frontend/.env.example`, dan dokumentasi `docs/13-PRODUCTION-ARCHITECTURE.md` s/d `docs/20-LAUNCH-REPORT.md`.
- **Phase 7.8 Gate**: `57/57` `pytest`, Go `vet`/`test`/Linux+Windows build, `tsc`/`lint`/`build`, `ENV=production` smoke test, dan read-only Telegram `getMe` (`@VeltrixMarketIntteligence_bot`) seluruhnya **PASS**. Phase 8 cloud launch berstatus **BLOCKED** menunggu penyediaan VPS/domain/Vercel oleh pengguna.

### Phase 5.6–6 — Market Condition, ML Qualification Badges, Telegram Bot & Final Audit
- **Phase 5.6**: Verifikasi live `collector-go/collector.exe --once` (`run_id=12`, `9` valid snapshots, `2` hourly candles `snapshot_agg`, `12/12` collector runs) dan konfirmasi gating `python -m app.train_models` (`NEEDS MORE DATA`, `skipped_insufficient_data`).
- **Phase 5.7 & 5.8**: Menambahkan klasifikasi deterministik `classify_market_condition` (`Bullish` / `Bearish` / `Sideways` / `High Volatility` / `Low Volatility` / `Insufficient Data`) di `backend/app/analysis.py`, metadata `qualification_status`, `baseline_comparison`, `data_coverage`, dan `limitations` di `backend/app/ml.py`, serta integrasinya pada `frontend/components/market-intelligence.tsx` dan `frontend/components/predictions-panel.tsx`.
- **Phase 6**: Mengimplementasikan Informational Telegram Bot & Alert Engine di `backend/app/telegram_bot.py` (`/start`, `/help`, `/price`, `/market`, `/predict`, `/status`, `/history`, `/analysis`, strict chat allowlist, redaksi token, `AlertEvaluator`, runner long-polling), menambahkan `POST /api/telegram/webhook` dengan verifikasi `X-Telegram-Bot-Api-Secret-Token` (`hmac.compare_digest`), serta menambah variabel konfigurasi Telegram di `backend/app/config.py` dan `backend/.env.example`.
- **Testing & Audit**: Menambahkan `backend/tests/test_telegram.py` dan memperluas `test_analysis.py` + `test_ml.py` (`49/49` `pytest` lulus), memverifikasi Go (`6/6`), Frontend (`tsc`/`lint`/`build`), latensi live 8 endpoint API, security/git hygiene, dan uji browser multi-viewport (`1440×900`, `768×1024`, `390×844` — `0` overflow, `0` console error). Live Telegram API berstatus `BLOCKED` menunggu kredensial bot.

### Phase 5.5.3 — Automated Data Collection & Dashboard Auto-Refresh
- Memperbaiki akurasi `records_saved` saat partial failure dan menambahkan logging `duration_ms` pada `collector-go/collector.go`, dilengkapi 4 skenario unit test baru di `collector-go/collector_test.go` (6/6 `go test` lulus).
- Menambahkan skrip Windows Task Scheduler `scripts/collector-task.ps1` (`install`, `start`, `stop`, `status`, `uninstall`, tanpa hak admin & tanpa menyimpan kredensial) serta memverifikasi eksekusi daemon persisten live (`1` proses, RAM idle `19.11 MB`, mengumpulkan `5 → 8` snapshot otomatis).
- Mengimplementasikan auto-refresh 60 detik berbasis `document.visibilityState` (`Auto-refresh: ON` / `PAUSED`), anti-overlap `inFlightRef`, preservasi data saat gagal (`Refresh failed`), serta monitoring freshness (`Active · Fresh` / `Stopped · Stale` / `Collector error`) pada `frontend/components/dashboard-shell.tsx`.
- Memverifikasi live browser 60s auto-refresh, tab visibility, manual refresh, dan mobile `390×844` (0 console error, 0 overflow), lalu menghentikan task pengujian dengan bersih.

### Phase 5.5.1 — Go Collector Implementation (Offline Verified; Live Gate Pending)
- Mengimplementasikan Go collector minimal di `collector-go/` (`main.go`, `config.go`, `coingecko.go`, `db.go`, `collector.go`, `collector_test.go`, `go.mod`, `go.sum`) menggunakan Go `1.26.2` standard library dan satu-satunya dependency eksternal `github.com/jackc/pgx/v5 v5.13.0`.
- Mempertahankan kontrak penuh Python collector: fallback `backend/.env`, `--once`, `--aggregate-only`, `pgx.QueryExecModeSimpleProtocol` (kompatibel PgBouncer port `6543`), `pg_try_advisory_xact_lock(hashtext('veltrix_collector_coingecko'))`, 2× retry backoff `1.5s`/`3s`, 0 retry pada HTTP 429, validasi `json.Number`, upsert idempoten, agregasi `hourly_candles` (`snapshot_agg`), dan graceful shutdown `SIGINT`/`SIGTERM`.
- Lulus `go vet ./...`, `go test -v ./...` (5/5 offline tests), dan build binary (`collector.exe`, `10.55 MB`). Python backend tidak diubah; uji live Supabase menunggu persetujuan eksplisit.

### Phase 5.4 — ML Dataset Qualification & Live Model Validation
- Memperketat kualifikasi dataset di `backend/app/ml.py`: 1-to-1 target matching (`duplicate_targets_prevented`), syarat `min_span_hours` per horizon (`1H: 4 jam`, `24H: 72 jam (3 hari)`, `7D: 336 jam (14 hari)`), `purged_chronological_split` untuk mencegah kebocoran overlap horizon lintas train/val, `evaluate_predictions_against_actuals`, serta `uncertainty_enabled: false`.
- Memisahkan 4 tahap kesiapan (`feature_ready`, `training_ready`, `validation_ready`, `evaluation_ready`) pada `backend/app/readiness.py` dan menambahkan endpoint `GET /api/ml/monitoring`.
- Menambahkan 3 regression tests baru di `backend/tests/test_ml.py` (41/41 `pytest` lulus) serta memverifikasi `tsc`, `lint`, `build`, dan uji browser live (`23/23` HTTP 200, 0 console error, 0 mobile overflow).

### Phase 5.3 — Historical Data Accumulation & Dataset Validation
- Menambahkan diagnostik distribusi dataset pada `assess_data_quality` (`backend/app/readiness.py`): `price_min/max/mean/median`, `return_count/mean/min/max/stdev`, `median_interval_seconds`, dan deteksi non-destruktif `return_outlier_count_3iqr` (hanya pelaporan, tidak menghapus data valid).
- Menampilkan baris `Historical span` (`span_hours` & `gap_count`) pada panel `System Status` di `frontend/components/dashboard-shell.tsx`.
- Mengaudit akumulasi histori live (`4` snapshot CoinGecko, span `0.82 jam`, `0` hourly candles, `5/5` collector runs sukses) dan memverifikasi gating `aggregate-only` serta `train_models` (`skipped_insufficient_data` pada ketiga horizon).
- Lulus 38/38 `pytest`, `tsc --noEmit`, `npm run lint`, `npm run build`, dan uji browser live (`23/23` HTTP 200, 0 console error, 0 mobile overflow).

### Phase 5.2 — Collector Verification & Data Reliability Hardening
- Menemukan dan memperbaiki bug kritikal lifecycle advisory lock (`backend/app/db.py`, `backend/app/collector.py`): diganti menjadi context manager `advisory_lock` dengan `pg_try_advisory_xact_lock` pada koneksi transaksi khusus agar konsisten pada Supabase Transaction Pooler (port `6543`), Session Pooler (`5432`), dan Direct Postgres.
- Memverifikasi **real two-process concurrency test** secara live pada Supabase port `6543` (`PROC_A_LOCKED=True` → `PROC_B_STATUS=skipped_overlap` → `PROC_A_RELEASED` → `PROC_C_LOCKED=True`).
- Menambahkan flag `reliability_sample_sufficient` (`runs_evaluated >= 10`) pada `/api/data/quality` (`backend/app/readiness.py`) dan regression tests di `backend/tests/test_reliability.py` (38/38 `pytest` lulus).
- Menambahkan `docs/11-ERROR-LOGS-DAN-BUGS.md` dan memperbarui `docs/10-TESTING.md`, `docs/README.md`.

### Phase 5.1 — Data Collection Reliability & ML Readiness
- Memperkuat `backend/app/collector.py`: retry terbatas dengan backoff (tanpa retry agresif HTTP 429), pencegahan overlap via PostgreSQL advisory lock, *graceful shutdown* (`SIGINT`/`SIGTERM`), serta agregasi idempoten `hourly_candles` (`candle_type='snapshot_agg'`, `min_samples=2`, tanpa menghapus raw data).
- Menambahkan modul `backend/app/readiness.py` (`assess_data_quality`, `assess_ml_readiness`), CLI training ter-gating `backend/app/train_models.py`, serta endpoint `GET /api/data/quality` dan `GET /api/ml/readiness`.
- Menambahkan 7 unit tests di `backend/tests/test_reliability.py` (total 37/37 `pytest` lulus) dan memverifikasi `--aggregate-only` serta `train_models` live pada Supabase.
- Menampilkan status `Snapshots & quality`, `Collector success rate`, `Hourly candles`, dan `ML Readiness` (`Features x/50 · Targets y/60`) pada dashboard `frontend/` (terverifikasi live desktop/mobile, 23/23 HTTP 200, 0 console error).

### Phase 5 — Dynamic Currency System & ML Pipeline (Infrastruktur Selesai; Live Training Menunggu Data)
- Mengimplementasikan **Dynamic Currency System** (`backend/app/currency.py` + `GET /api/currency/rates`): adapter Frankfurter ECB (`frankfurter_ecb`), konversi `Decimal` (`price_usd * usd_idr_rate`), TTL cache 1 jam, dan *stale fallback* (`fresh`/`stale`/`unavailable`).
- Mengimplementasikan **ML Pipeline & Prediction Engine** (`backend/app/ml.py` + `scikit-learn==1.6.1`): dataset preparation USD bebas data leakage, 19 fitur kausal, perbandingan 4 model (Naive Baseline, Linear Regression, Random Forest, Gradient Boosting) dengan chronological 80/20 split, MAE/RMSE/sMAPE, persistensi terverifikasi SHA-256 di `backend/artifacts/ml/`, dan endpoint `/api/predictions/latest`, `/api/predictions/history`, `/api/ml/models`, `/api/ml/evaluation`.
- Mengintegrasikan Currency Selector (`USD | IDR`), FX Rate Pill, konversi dinamis konsisten, dan panel **ML Price Estimates (1H · 24H · 7D)** di dashboard `frontend/`.
- Memverifikasi 30/30 `pytest`, `tsc --noEmit`, `npm run lint`, `npm run build`, serta uji browser live desktop/mobile (0 console error, 21/21 HTTP 200). Training live belum dijalankan karena data aktual baru 1 snapshot.

### Phase 4 — Market Analysis Engine
- Mengimplementasikan engine analisis pasar pure-Python (`backend/app/analysis.py`) tanpa dependency eksternal tambahan: SMA (7/20/50), EMA (7/20/50), Wilder's RSI (14), MACD (12, 26, 9), klasifikasi Trend, Volatility, Momentum, dan Market Summary berbasis *periodic market snapshots*.
- Menambahkan 4 endpoint FastAPI baru: `/api/analysis/indicators`, `/api/analysis/trend`, `/api/analysis/volatility`, dan `/api/analysis/summary`.
- Menambahkan 7 unit tests matematis dan edge-case di `backend/tests/test_analysis.py` (total 18/18 passed).
- Mengaktifkan panel **Market Intelligence** pada dashboard (`frontend/components/market-intelligence.tsx` + `frontend/lib/api.ts`) dengan pembedaan state loading, error, unavailable, dan insufficient-data.
- Memverifikasi `pytest`, `tsc --noEmit`, `npm run lint`, `npm run build`, serta uji browser live desktop/mobile (0 console error, 18/18 HTTP 200).
- Memperbarui seluruh dokumentasi Phase 4 termasuk `docs/05-FITUR-REVISI.md` dan `docs/09-MACHINE-LEARNING.md`.

### Phase 3 — Dashboard Web (VELTRIX)
- Membangun dashboard Next.js App Router + TypeScript + Tailwind CSS v4 + shadcn/ui (`button`, `badge`, `skeleton`) + Recharts di `frontend/`.
- Menerapkan tema dark mode institusional **VELTRIX** (*Track. Analyze. Predict.*) dengan `IBM Plex Sans` + `IBM Plex Mono` (`tabular-nums`), Market Overview Strip, Price History Chart (termasuk state jujur untuk single-snapshot/empty/loading/error), Market Intelligence (`Unavailable` hingga Phase 4), dan System Status live.
- Mengintegrasikan 5 endpoint FastAPI melalui `frontend/lib/api.ts` tanpa akses langsung browser ke Supabase.
- Memverifikasi `tsc --noEmit`, `npm run lint`, `npm run build`, serta uji UI live desktop (`1440×900`) dan mobile (`390×844`) menggunakan `browser` subagent (0 console error, 23/23 HTTP 200).
- Memperbarui dokumentasi Phase 3 (`docs/02-DESAIN-UI-UX.md`, `docs/03-ARSITEKTUR-SISTEM.md`, `docs/04-FITUR-IMPLEMENTASI.md`, `docs/06-FITUR-BELUM-TERSEDIA.md`, `docs/10-TESTING.md`, `docs/12-CHANGELOG.md`, `docs/13-ROADMAP.md`).

### Phase 2.1 — Database Integration Verification
- Menyelesaikan verifikasi integrasi live end-to-end ke Supabase `TrackerThings` (schema `gram_market`): `seed_assets`, `collector --once`, verifikasi read-only `gram_market.assets` / `market_prices` / `collector_runs` via `supabase_mcp`, serta uji live 5 endpoint FastAPI (`/health`, `/api/assets`, `/api/prices/latest`, `/api/prices/history`, `/api/collector/status`).
- Memperkuat konfigurasi runtime (`config.py` path eksplisit `backend/.env`, `db.py` `prepare_threshold=None` untuk PgBouncer Supabase, guard `finished_at >= started_at`, sanitasi error `/health`).

### Phase 2 — Backend & Data Collector
- Mengonfirmasi identitas final aset awal: **Gram (`GRAM`)** native TON (`https://gram.org`, `network='ton'`, `contract_address=NULL`, CoinGecko ID `the-open-network`) dan memperbarui dokumentasi Phase 1.
- Memverifikasi ketersediaan live endpoint CoinGecko `/api/v3/simple/price` untuk `the-open-network` (HTTP 200).
- Mengimplementasikan backend minimal di `backend/`: konfigurasi env (`config.py`), repository `psycopg` khusus schema `gram_market` (`db.py`), adapter CoinGecko (`providers/coingecko.py`), skrip seed aset (`seed_assets.py`), collector mandiri (`collector.py`), dan FastAPI (`main.py`).
- Menambahkan unit tests di `backend/tests/` (`test_coingecko.py`, `test_collector.py`, `test_api.py`).
- Menambahkan dokumentasi Phase 2 (`docs/03-ARSITEKTUR-SISTEM.md`, `docs/04-FITUR-IMPLEMENTASI.md`, `docs/08-API-DAN-INTEGRASI.md`, `docs/10-TESTING.md`).

### Phase 1 — Database Foundation
- Menyeragamkan nama produk menjadi **VELTRIX** (memperbaiki nama awal `VENTRIX` pada `README.md`).
- Membuat migration awal final `db/migrations/001_create_gram_market_schema.sql` untuk schema terisolasi `gram_market` (tabel `assets`, `market_prices`, `hourly_candles`, `collector_runs`, RLS deny-by-default, constraint validasi, dan index historis).
- Melakukan validasi statis struktur SQL migration (tanpa mengeksekusi ke database produksi).
- Melakukan verifikasi awal identitas aset GRAM di Telegram Wallet dan mendokumentasikan ambiguitas kandidat sebelum mengaktifkan seed aset.
- Membuat dokumentasi Phase 1 dalam Bahasa Indonesia (`docs/README.md`, `docs/01-MAKSUD-PROYEK.md`, `docs/07-DATABASE.md`, `docs/12-CHANGELOG.md`, `docs/13-ROADMAP.md`).

### Phase 0 — Repository Audit
- Melakukan audit repository, git remote/branch, dan runtime lokal (`Node v24.11.1`, `Python 3.13.7`).
- Menyusun rencana arsitektur minimal berbasis prinsip Ponytail.
