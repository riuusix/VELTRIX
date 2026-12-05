# 10 — Testing & Quality Assurance (VELTRIX)

## 1. Phase 1 — Validasi Statis SQL Migration
- **Tanggal**: 2026-12-02
- **Target**: `db/migrations/001_create_gram_market_schema.sql`
- **Hasil**: **LULUS** (`STATIC_SQL_VALIDATION_PASSED`) — pengecekan sintaks tanda kurung, dollar-quote `$$`, keberadaan 4 tabel di `gram_market`, RLS aktif pada 4 tabel, bebas referensi schema `public`, dan konsistensi branding `VELTRIX`.
- **Status DB**: Schema `gram_market` telah dimasukkan dan diverifikasi langsung oleh pemilik proyek di Supabase.

## 2. Phase 2 — Verifikasi Live Provider CoinGecko
- **Tanggal**: 2026-12-02
- **Perintah**:
  ```powershell
  Set-Location backend; $env:PYTHONPATH="."; .\.venv\Scripts\python.exe -c "from app.providers.coingecko import CoinGeckoProvider; q = CoinGeckoProvider().fetch_prices(['the-open-network']); print(q)"
  ```
- **Hasil**: **LULUS** (HTTP 200 OK). Berhasil mengambil dan mem-parse `MarketQuote` untuk `the-open-network` (`price_usd`, `price_idr`, `volume_24h_usd`, `market_cap_usd`, `observed_at`, `fetched_at`).

## 3. Phase 2 — Unit Tests Backend (`pytest`)
- **Tanggal**: 2026-12-02
- **Perintah**:
  ```powershell
  Set-Location backend; $env:PYTHONPATH="."; .\.venv\Scripts\pytest.exe -v
  ```
- **Hasil**: **11 passed in 2.78s**
  - `tests/test_api.py` (3/3 lulus): `/health`, `/api/assets`, `/api/prices/latest` saat data belum tersedia (`available: false`), dan `/api/collector/status`.
  - `tests/test_coingecko.py` (4/4 lulus): parsing payload `the-open-network`, metrik opsional `None`/`NULL`, penolakan harga negatif, dan penolakan payload non-object.
  - `tests/test_collector.py` (4/4 lulus): verifikasi identitas default native GRAM (`the-open-network`, `contract_address=None`), pembulatan `bucket_at` ke menit UTC, pencatatan `collector_runs` saat sukses, dan pencatatan `status='failed'` saat provider error tanpa crash.

## 4. Phase 2.1 — Audit Kode & Pengujian Integrasi Database
- **Tanggal**: 2026-12-02
- **Audit implementasi (`config.py`, `db.py`, `seed_assets.py`, `collector.py`, `main.py`)**:
  - `config.py`: Diperbarui agar selalu memuat `backend/.env` secara eksplisit relatif terhadap file modul (tidak bergantung pada working directory).
  - `db.py`: Menambahkan `prepare_threshold=None` pada `psycopg.connect` agar kompatibel dengan Supabase Transaction Pooler (PgBouncer port 6543) maupun koneksi direct/session (5432). Seluruh query terverifikasi cocok dengan kolom dan unique constraint pada `001_create_gram_market_schema.sql`.
  - `collector.py`: Menjamin `finished_at >= started_at` pada `collector_runs`.
  - `main.py`: Menghindari kebocoran detail exception koneksi database pada respons HTTP `/health`.
  - `.gitignore`: Terverifikasi mengabaikan `backend/.env` (`git check-ignore -v backend/.env`).
- **Uji ulang `pytest -v`**: **11 passed in 2.39s**.
- **Verifikasi Read-Only Live via Supabase MCP (`supabase_mcp`)**: **LULUS** pada project **TrackerThings** (`uflnrwethcwkxjvsngqv`, Postgres `17.11`, status `ACTIVE_HEALTHY`):
  - Schema `gram_market` ditemukan dengan 4 tabel: `assets`, `market_prices`, `hourly_candles`, `collector_runs` (semuanya `rls_enabled = true`, masing-masing 0 baris).
  - Seluruh kolom, tipe data, default, dan constraint (`uq_assets_provider_identity`, `uq_market_prices_asset_source_bucket`, `uq_hourly_candles_asset_source_type_hour`, `ck_collector_runs_*`, dll.) terverifikasi 100% cocok dengan `001_create_gram_market_schema.sql` dan `backend/app/db.py`.
  - Schema `public` TrackerThings tidak disentuh.
- **Uji Integrasi Live End-to-End ke Supabase (`TrackerThings` / `gram_market`) — 2026-12-02**: **LULUS SEMUA**
  1. **Seed aset idempoten (`python -m app.seed_assets`)**: **LULUS** — tersimpan `id=1`, `symbol=GRAM`, `name=Gram`, `network=ton`, `contract_address=NULL`, `provider=coingecko`, `provider_asset_id=the-open-network`, `is_active=TRUE`.
  2. **Collector live (`python -m app.collector --once`)**: **LULUS** — `Collector run #1 sukses: 1 baris tersimpan` (HTTP 200 OK dari CoinGecko `the-open-network`).
  3. **Verifikasi langsung di Supabase via `supabase_mcp` (read-only)**: **LULUS**
     - `gram_market.assets`: 1 baris aktif (`GRAM`, `contract_address = NULL`).
     - `gram_market.market_prices`: 1 baris live (`price_usd = 0.9887520000`, `price_idr = 18165.8000`, `volume_24h_usd = 62465979.5160`, `market_cap_usd = 2870999378.6525`, `bucket_at = 2026-12-01 19:48:00+00`, `fetched_at = 2026-12-01 19:47:58.241315+00`).
     - `gram_market.collector_runs`: 1 baris (`id=1`, `source=coingecko`, `status=success`, `records_saved=1`, `error_message=NULL`).
     - Schema `public` TrackerThings tidak diubah dan migration tidak dijalankan ulang.
  4. **Verifikasi 5 Endpoint FastAPI Live (tanpa mock, koneksi langsung ke Supabase)**: **LULUS**
     - `GET /health` → `200 OK` (`status: "ok"`, `database: "connected"`, `app: "VELTRIX"`).
     - `GET /api/assets` → `200 OK` (`count: 1`, `provider_asset_id: "the-open-network"`, `contract_address: null`).
     - `GET /api/prices/latest?symbol=GRAM` → `200 OK` (`available: true`, data live GRAM).
     - `GET /api/prices/history?symbol=GRAM&limit=5` → `200 OK` (`available: true`, `count: 1`).
     - `GET /api/collector/status?limit=5` → `200 OK` (`available: true`, `latest_run.status: "success"`).

## 5. Phase 3 — Frontend Dashboard Verification
- **Tanggal**: 2026-12-02
- **TypeScript (`npx tsc --noEmit`)**: **LULUS** (0 error).
- **ESLint (`npm run lint`)**: **LULUS** (0 error, 0 warning — setelah memperbaiki rule `react-hooks/set-state-in-effect` menggunakan `AbortController` pada `dashboard-shell.tsx`).
- **Production Build (`npm run build` / Next.js 16.4.6 Turbopack)**: **LULUS** (kompilasi & prerender sukses tanpa error).
- **Uji UI Live via `browser` subagent** (`http://localhost:3000` tersambung ke FastAPI live `http://localhost:8000`): **LULUS SEMUA**
  - **Desktop (`1440×900`)**: Branding `VELTRIX` + tagline `Track. Analyze. Predict.`, navigasi (`Overview` aktif; 5 menu lain disabled dengan badge `Soon`), harga live GRAM (`$0.988752` / `Rp 18.166`), Volume 24j (`$62.47M`), Market Cap (`$2.87B`), 24h Change (`Unavailable`, *Needs ≥20h history*), Chart menampilkan kondisi jujur 1 snapshot tunggal + tombol rentang waktu (`1H`, `6H`, `24H`, `7D`, `ALL`) interaktif, Market Intelligence (`Unavailable`), System Status (`Backend API: Connected`, `Database (gram_market): Connected`, `Collector status: success`, `Data source: coingecko`).
  - **Interaksi Refresh**: Klik `Refresh data` memicu ulang 5 endpoint backend dan selesai dengan HTTP `200`.
  - **Mobile Responsive (`390×844`)**: 0 horizontal overflow (`innerWidth: 390`, `scrollWidth: 390`), tata letak bertumpuk rapi dan mudah dibaca.
  - **Console & Network**: **0 console error/warning**, **23/23 network requests HTTP 200**.

## 6. Phase 4 — Market Analysis Engine & Dashboard Integration Verification
- **Tanggal**: 2026-12-02
- **Audit data aktual Supabase (`gram_market`)**: `market_prices` = 1 baris valid (`2026-12-01 19:48:00+00`), `hourly_candles` = 0 baris.
- **Unit Tests Backend (`pytest -v`)**: **18 passed in 1.18s** (termasuk 7 test baru di `tests/test_analysis.py`):
  - Verifikasi matematis manual SMA(7) & EMA(7), RSI(14) pada kondisi naik (`100.0`), turun (`0.0`), datar (`50.0`), dan campuran (`66.6667`), serta MACD(12, 26, 9).
  - Edge cases: histori kosong (`unavailable`), histori 1 snapshot (`insufficient_data`), timestamp tidak berurutan, duplikasi `bucket_at`, missing/negative/NaN values, klasifikasi Bullish/Bearish/Sideways, dan 4 endpoint `/api/analysis/*`.
- **Frontend Checks**:
  - `npx tsc --noEmit`: **LULUS** (0 error).
  - `npm run lint`: **LULUS** (0 error, 0 warning).
  - `npm run build` (Next.js 16.4.6 Turbopack): **LULUS**.
- **Uji UI Live via `browser` subagent** (`http://localhost:3000` → FastAPI `http://localhost:8000`): **LULUS SEMUA**
  - `GET /api/analysis/summary?symbol=GRAM&limit=500` → **HTTP 200**.
  - Panel **Market Intelligence** menampilkan `Insufficient (1)`, ringkasan jujur, label `Periodic snapshots (not OHLCV) · Analyzed <timestamp>`, status `Insufficient Data` pada Trend (`1/20`), Volatility (`1/10`), Momentum (`1/15`), serta tabel SMA/EMA/RSI/MACD tanpa angka buatan.
  - Desktop (`1440×900`) & Mobile (`390×844`): **0 horizontal overflow**, **0 console error/warning**, **18/18 network requests HTTP 200**.

## 7. Phase 5 — Dynamic Currency System & ML Pipeline Verification
- **Tanggal**: 2026-12-02
- **Audit data aktual Supabase (`gram_market.market_prices`)**: `1` baris (`2026-12-01 19:48:00+00`) — tidak mencukupi untuk training model live; tidak dilakukan pemalsuan data.
- **Verifikasi Live FX Provider (`Frankfurter ECB`)**: `GET https://api.frankfurter.dev/v1/latest?base=USD&symbols=IDR` → **HTTP 200 OK** (`IDR: 18361`, `date: 2026-12-01`).
- **Backend Unit Tests (`pytest -v`)**: **30 passed in 13.78s**
  - `tests/test_currency.py` (5/5 lulus): presisi `Decimal` tanpa pembulatan dini, perubahan kurs mengubah IDR, TTL cache hit, *stale fallback* saat provider gagal, `unavailable` saat cache kosong, timeout & respons invalid Frankfurter, serta endpoint `/api/currency/rates`.
  - `tests/test_ml.py` (7/7 lulus — menggunakan fixture sintetis bertanda khusus pengujian): pengurutan kronologis, deduplikasi, missing/invalid values, target alignment, pencegahan data leakage, sMAPE zero-guard, penolakan training saat data kurang, training + persistensi + verifikasi SHA-256 tamper rejection + prediksi, serta 4 endpoint `/api/predictions/*` & `/api/ml/*`.
- **Frontend Checks**: `npx tsc --noEmit` (**LULUS**), `npm run lint` (**LULUS**, 0 error/warning), `npm run build` (**LULUS**, Next.js 16.4.6 Turbopack).
- **Uji UI Live via `browser` subagent** (`http://localhost:3000` → FastAPI `http://localhost:8000`): **LULUS SEMUA**
  - `GET /api/currency/rates?base=USD&quote=IDR` & `GET /api/predictions/latest?symbol=GRAM&limit=500` → **HTTP 200**.
  - FX Pill menampilkan `USD/IDR 18.361 fresh`.
  - Toggle `USD → IDR` mengonversi seluruh nilai secara konsisten: Spot `Rp 18.154` (`Base: $0.988752 · FX frankfurter_ecb (2026-12-01)`), Volume `Rp 1,15 T`, Market Cap `Rp 52,71 T`, Chart `GRAM Price History (IDR)` (`Rp 18.154`); toggle kembali ke `USD` mengembalikan seluruh angka USD dengan bersih.
  - Panel `ML Price Estimates (1H · 24H · 7D)` menampilkan `Model unavailable` (`1 / 110 min`) dan disclaimer jujur.
  - Desktop (`1440×900`) & Mobile (`390×844`): **0 horizontal overflow**, **0 console error/warning**, **21/21 network requests HTTP 200**.
- **Belum tervalidasi**: Training dan evaluasi akurasi model ML pada data historis live GRAM (menunggu pengumpulan ≥110 snapshot ter-align).

## 8. Phase 5.1 — Collector Reliability, Hourly Aggregation & ML Readiness Verification
- **Tanggal**: 2026-12-02
- **Backend Unit Tests (`pytest -v`)**: **37 passed in 5.72s** (termasuk 7 test baru di `tests/test_reliability.py`):
  - Retry terbatas pada error jaringan/timeout sementara & skip retry pada HTTP 429.
  - Pencegahan overlap menggunakan PostgreSQL advisory lock (`skipped_overlap`).
  - Pelepasan lock (`finally`), pemicuan agregasi `hourly_candles`, dan *graceful shutdown* via `threading.Event`.
  - Deteksi gap timestamp, duplikasi, harga invalid, success rate, serta gating ML readiness per horizon (`1H`, `24H`, `7D`).
- **Verifikasi Live CLI ke Supabase (`gram_market`)**:
  - `python -m app.collector --aggregate-only`: **LULUS** (`0 baris diperbarui` — jujur menolak membuat candle dari 1 snapshot tunggal).
  - `python -m app.train_models`: **LULUS** (`skipped_insufficient_data` untuk seluruh 3 horizon `1h`, `24h`, `7d` dengan `sample_count: 1`, `aligned_target_count: 0`, `required_aligned_samples: 60`).
- **Frontend Checks**: `npx tsc --noEmit` (**LULUS**), `npm run lint` (**LULUS**), `npm run build` (**LULUS**).
- **Uji UI Live via `browser` subagent** (`http://localhost:3000` → FastAPI `http://localhost:8000`): **LULUS SEMUA**
  - `GET /api/data/quality?symbol=GRAM` & `GET /api/ml/readiness?symbol=GRAM` → **HTTP 200** (`23/23` requests HTTP 200, **0 console error/warning**).
  - System Status menampilkan `1 valid · insufficient_data`, `100% (1/1)`, dan `0 (snapshot_agg)`.
  - Panel ML Price Estimates menampilkan `Features 1/50 · Targets 0/60` pada seluruh 3 horizon (`1H`, `24H`, `7D`).
  - Desktop (`1440×900`) & Mobile (`390×844`): **0 horizontal overflow**.

## 9. Phase 5.2 — Collector Concurrency Hardening & Regression Verification
- **Tanggal**: 2026-12-02
- **Audit Koneksi PostgreSQL**: `DATABASE_URL` terdeteksi menggunakan `postgresql` port `6543` (`pooler`, Supabase **Transaction Pooler**).
- **Real Two-Process Concurrency Test Live (Supabase port `6543`)**: **LULUS**
  - Process A memperoleh `pg_try_advisory_xact_lock(hashtext('veltrix_collector_coingecko'))` (`PROC_A_LOCKED=True`).
  - Process B menjalankan `collect_once()` saat Process A masih memegang lock → memperoleh `PROC_B_STATUS=skipped_overlap RUN_ID=0` tanpa memanggil CoinGecko atau menulis baris duplikat.
  - Process A selesai dan melepas lock (`PROC_A_RELEASED`).
  - Process C langsung memperoleh lock kembali (`PROC_C_LOCKED=True`).
- **Backend Unit & Regression Tests (`pytest -v`)**: **38 passed in 5.47s** (termasuk regression test lifecycle lock saat sukses & gagal, serta `reliability_sample_sufficient`).
- **Frontend Checks**: `npx tsc --noEmit` (**LULUS**), `npm run lint` (**LULUS**), `npm run build` (**LULUS**).
- **Uji UI Live via `browser` subagent** (`http://localhost:3000` → FastAPI `http://localhost:8000`): **LULUS** (`23/23` HTTP 200, **0 console error/warning**, **0 horizontal overflow** di mobile `390×844`; grafik Recharts multi-titik live sudah tampil pada `4` snapshot aktual).

## 10. Phase 5.3 — Historical Data Accumulation & Dataset Validation
- **Tanggal**: 2026-12-02
- **Audit Live Supabase (`gram_market`)**:
  - `market_prices`: `4` baris live dari `coingecko` (`min_usd = 0.986585`, `max_usd = 0.988752`, `earliest = 2026-12-01 19:48:00+00`, `latest = 2026-12-01 20:37:00+00`, span `0.82 jam`, `1` gap > 120s).
  - Per-jam UTC: `19:00 UTC` = `1` sampel (tidak diagregasi karena `< 2`), `20:00 UTC` = `3` sampel (jam masih berjalan).
  - `hourly_candles`: `0` baris (`python -m app.collector --aggregate-only` → `0 baris diperbarui`).
  - `collector_runs`: `5/5` sukses (`100%`, `reliability_sample_sufficient = false` karena `< 10`).
  - Live training gate (`python -m app.train_models`): seluruh 3 horizon (`1h`, `24h`, `7d`) berstatus `skipped_insufficient_data` (`sample_count: 4`, `aligned_target_count: 0/60`).
- **Backend `pytest -v`**: **38 passed in 5.66s** (termasuk uji `distribution` & non-destructive 3×IQR outlier flagging).
- **Frontend Checks**: `npx tsc --noEmit` (**LULUS**), `npm run lint` (**LULUS**), `npm run build` (**LULUS**).
- **Uji UI Live via `browser` subagent**: `23/23` HTTP `200`, `Historical span` (`0.82h · 1 gaps`) tampil bersih, **0 console error/warning**, **0 horizontal overflow** di mobile `390×844`. Margin kanan chart dinaikkan ke `right: 36` untuk mencegah clipping label X-axis paling kanan.

## 11. Phase 5.4 — ML Dataset Qualification & Live Model Validation
- **Tanggal**: 2026-12-02
- **Backend Unit & Regression Tests (`pytest -v`)**: **41 passed in 6.05s** (3 regression tests baru di `tests/test_ml.py`):
  - Pencegahan duplikasi target masa depan (1-to-1 target matching) & penolakan training saat span waktu di bawah `min_span_hours` meski jumlah sampel ≥130.
  - Purged chronological split (0 target training yang menembus `val_start_ts`).
  - `evaluate_predictions_against_actuals` (mencocokkan prediksi matang & menghitung prediksi pending tanpa leakage) + pemisahan 4 tahap readiness + `/api/ml/monitoring`.
- **Live Gated Training (`python -m app.train_models`)**: Menolak training secara jujur (`skipped_insufficient_data`, `sample_count: 4`, `aligned_target_count: 0/60`) pada seluruh 3 horizon.
- **Frontend Checks**: `npx tsc --noEmit` (**LULUS**), `npm run lint` (**LULUS**), `npm run build` (**LULUS**).
- **Uji UI Live via `browser` subagent**: `23/23` HTTP `200`, **0 console error/warning**, **0 horizontal overflow** di mobile `390×844`. Margin kanan chart disesuaikan ke `right: 48` agar label X-axis paling kanan (`~42px` ke kanan) muat penuh.

## 12. Phase 5.4 Final Polish & Verification (2026-12-05)
- **Waktu Pemeriksaan**: `2026-12-05 10:01–10:04 UTC` (`17:01–17:04 WIB`).
- **Audit Dokumentasi & Chart**:
  - Penulisan satuan waktu pada `docs/09-MACHINE-LEARNING.md` dan `docs/12-CHANGELOG.md` diseragamkan (`4 jam`, `72 jam (3 hari)`, `336 jam (14 hari)`).
  - `docs/08-API-DAN-INTEGRASI.md` diperbarui agar mencerminkan `pg_try_advisory_xact_lock` dan memperbaiki penomoran heading `## 4.`.
  - `frontend/components/price-chart.tsx` terkonfirmasi memakai `margin={{ top: 8, right: 48, left: 4, bottom: 4 }}`.
- **Verifikasi Read-Only Supabase (`gram_market`)**: `assets = 1`, `market_prices = 4` (`2026-12-01 19:48:00+00` s/d `2026-12-01 20:37:00+00`, span `0.82 jam`), `hourly_candles = 0`, `collector_runs = 5/5` sukses. Schema `public` tidak disentuh.
- **Regression Tests**:
  - Backend `pytest -v`: **41 passed in 30.49s**.
  - Live `python -m app.train_models`: **LULUS** (tetap menolak training dengan `skipped_insufficient_data` pada ketiga horizon `1h`, `24h`, `7d`).
  - Frontend: `npx tsc --noEmit` (**LULUS**), `npm run lint` (**LULUS**), `npm run build` (**LULUS**, Next.js 16.4.6 Turbopack).
- **Verifikasi Visual Browser (`right: 48`, Desktop `1440×900` & Mobile `390×844`)**: **TERBLOKIR (Belum dijalankan)** — `browser` subagent gagal terhubung ke Chrome (`Could not find DevToolsActivePort`). Menunggu Chrome aktif dengan remote debugging agar verifikasi visual `right: 48` dapat dijalankan dan diverifikasi secara nyata.

## 13. Phase 5.5.1 — Go Collector Implementation (Offline Tests & Build)
- **Tanggal**: 2026-12-05
- **Toolchain & Dependency**: `go1.26.2 windows/amd64`, satu-satunya dependency langsung `github.com/jackc/pgx/v5 v5.13.0`.
- **`go vet ./...`**: **LULUS** (0 warning/error).
- **`go test -v ./...`**: **5/5 PASS in 2.999s** (seluruhnya offline menggunakan `httptest` & `fakeStore`, nol penulisan ke Supabase):
  - `TestLoadConfigValidationAndDotEnvFallback` (validasi `DATABASE_URL`, interval `< 10`, timeout `<= 0`, fallback `.env`).
  - `TestParseSimplePricePayloadValidNullAndInvalid` (valid `the-open-network`, null optional fields, tolak negatif/boolean/string/invalid JSON/non-object).
  - `TestCoinGeckoHTTP429NoRetryHTTP500RetryAndTimeout` (HTTP 429 = 0 retry, HTTP 500 = 2 retry backoff `1.5s` & `3s`, timeout).
  - `TestTruncateToMinuteUTC` (pembulatan menit UTC).
  - `TestCollectorAdvisoryLockIdempotentUpsertRollbackAndShutdown` (contention `skipped_overlap`, idempotent upsert, pelepasan lock saat DB error, graceful shutdown via cancelled context).
- **Build & Ukuran Binary**: `go build -trimpath -ldflags="-s -w" -o collector.exe .` → **LULUS**, ukuran aktual `11,064,320 bytes` (**10.55 MB**).
- **Integrasi Live Supabase**: **BELUM DIJALANKAN** (menunggu persetujuan eksplisit pada Safety Gate).

## 14. Phase 5.5.2 — Go Collector Live Integration, Concurrency & Browser Verification (2026-12-05)
- **Live `--once` (`collector-go/collector.exe --once`)**: **PASS**
  - Output: `run_id=6 source=coingecko records_saved=1 candles_aggregated=1` (exit code `0`).
  - Resource aktual: durasi `4215 ms`, CPU `156.25 ms`, peak working set RAM `57.04 MB`, binary `10.55 MB`.
- **Verifikasi Supabase Before/After**: **PASS**
  - `market_prices`: `4 → 5` (baris baru `id=6`, `price_usd=0.7183080000`, `price_idr=13206.9500`, `bucket_at=2026-12-05 10:29:00+00`, 0 duplikat).
  - `hourly_candles`: `0 → 1` (`id=1`, `candle_type='snapshot_agg'`, `bucket_hour=2026-12-01 20:00:00+00`, `sample_count=3`, `avg_price_usd=0.9867383333`, raw tetap utuh).
  - `collector_runs`: `5 → 6` (`id=6`, `status='success'`, `records_saved=1`, `error_message=NULL`).
- **Two-Process Concurrency Test (Python Process A + Go `collector.exe --once` Process B)**: **PASS**
  - `PROC_A_LOCKED=True` → `PROC_B_EXIT=0` (`skipped_overlap`) → `PROC_A_RELEASED` → `PROC_C_LOCKED=True`, helper sementara dihapus (`TEMP_HELPER_DELETED=True`), 0 efek samping (`mp_count=5`, `hc_count=1`, `cr_count=6`).
- **Browser Verification (`http://localhost:3000` → FastAPI `http://localhost:8000`)**: **PASS**
  - Seluruh 10 endpoint backend HTTP `200`, data live cocok persis (`$0.718308`, `Rp 13.222`, `5 valid`, `1 (snapshot_agg)`, `100% (6/6)`, `24h change -27.19%`).
  - Grafik `ALL` (`Samples: 5`) menampilkan label X-axis paling kanan (`05 Dec, 17:29`) **sepenuhnya tidak terpotong** (`right: 48` terverifikasi visual).
  - Manual refresh (`Refresh data`) lulus, **0 console error/warning**, **0 horizontal overflow** di mobile `390×844`.
- **Regression Go**: `go vet ./...`, `go test -v ./...` (5/5 PASS), `go build` **PASS**; Python backend utuh tanpa perubahan.

## 15. Phase 5.5.3 — Automated Data Collection & 60s Dashboard Auto-Refresh (2026-12-05)
### Offline Tests
- **Go**: `go vet ./...` **PASS**, `go test -v ./...` **6/6 PASS** (termasuk `TestCollectorPartialFailureRecordsSavedAccuracy` untuk 4 skenario partial failure), `go build` **PASS** (`10.55 MB`).
- **Python**: `pytest -v` **41/41 PASS** (nol perubahan pada backend Python).
- **Frontend**: `npx tsc --noEmit` **PASS**, `npm run lint` **PASS** (0 error/warning), `npm run build` **PASS**.

### Live Integration & Browser Verification
- **Windows Task Scheduler (`scripts/collector-task.ps1`)**: **PASS**
  - `install` (`AtLogOn BUDY\Budy`, `RunLevel: Limited`, `MultipleInstances: IgnoreNew`) → `start` → `status`: `TaskState: Running`, `ActiveProcessCount: 1` (`PID 6412`, idle RAM `19.11 MB`, CPU `171.88 ms`).
  - Selama uji terkendali ~4 menit, collector otomatis mengumpulkan snapshot baru (`market_prices`: `5 → 8`, `collector_runs`: `6 → 11` seluruhnya `success`).
  - `stop` → `status`: `TaskState: Ready`, `ActiveProcessCount: 0` (berhenti bersih).
- **Browser Verification (`http://localhost:3000` → FastAPI `http://localhost:8000`)**: **PASS**
  - Initial load: `Auto-refresh: ON`, `Last updated: 05 Dec 2026, 17:51:56`, `Collector & freshness: Active · Fresh`.
  - **60s Auto-refresh aktual (tanpa klik/reload)**: Terpicu otomatis pada `17:52:45` → selesai `17:52:51` (`Network 23 → 33`, `+10` backend calls HTTP `200`, 0 overlapping batch).
  - **Tab visibility**: `hidden` → `Auto-refresh: PAUSED`; kembali `visible` → `Auto-refresh: ON` (mengambil snapshot live baru `$0.725079`).
  - **Manual refresh (`Refresh data`)**: **PASS** (`+10` HTTP `200`).
  - **Mobile (`390×844`) & Console**: **0 horizontal overflow**, **0 console error/warning**.

## 16. Phase 5.6–6 — Full Regression, Multi-Viewport E2E, Security & Telegram Tests (2026-12-05)
### Unit & Build Tests
- **Backend Python (`pytest -v`)**: **49/49 PASS in 10.19s** (penambahan `test_classify_market_condition_all_regimes`, verifikasi metadata kualifikasi di `test_ml.py`, dan `7` suite test baru di `tests/test_telegram.py` berbasis mock penuh tanpa panggilan HTTP eksternal).
- **Go Collector (`collector-go/`)**: `go vet ./...` **PASS**, `go test -v ./...` **6/6 PASS**, `go build -trimpath -ldflags="-s -w" -o collector.exe .` **PASS** (`10.55 MB`).
- **Frontend (`frontend/`)**: `npx tsc --noEmit` **PASS**, `npm run lint` **PASS**, `npm run build` **PASS** (Next.js 16.4.6 Turbopack).

### Live Integration & Performance (Supabase `gram_market`)
- **Go Collector `--once`**: **PASS** (`run_id=12`, `records_saved=1`, `candles_aggregated=2`, `duration_ms=2620`). DB aktual: `9` valid snapshots (`SMA 7` & `EMA 7` aktif), `2` completed hourly candles (`snapshot_agg`), `12/12` runs sukses.
- **Gated ML Training (`python -m app.train_models`)**: **`NEEDS MORE DATA`** — jujur melewati seluruh 3 horizon (`skipped_insufficient_data`, `sample_count=9`, `aligned_target_count=0/60`).
- **Latensi Live 8 Endpoint FastAPI (via `TestClient` ke Supabase `ap-southeast-2`)**: seluruhnya HTTP `200` (`/health`: `2405.8 ms`, `/api/prices/latest`: `2371.7 ms`, `/api/analysis/summary`: `2358.3 ms`, `/api/currency/rates`: `2197.9 ms`, `/api/predictions/latest`: `2298.0 ms`, `/api/data/quality`: `4671.3 ms`, `/api/ml/readiness`: `3041.8 ms`, `/api/ml/monitoring`: `5860.1 ms`).
- **Live Telegram Bot API**: **`BLOCKED`** — `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_ALLOWED_CHAT_IDS` belum disetel di `backend/.env`.

### Multi-Viewport Browser Verification (`http://localhost:3000` → `http://localhost:8000`)
- **Desktop (`1440×900`)**, **Tablet (`768×1024`)**, dan **Mobile (`390×844`)**: **PASS** (`0` horizontal overflow pada ketiga viewport, `0` console error, `0` failed network requests, `23/23` sukses).
- **Data Live Terverifikasi**: Spot `$0.727354` (`Rp 13.388` via `frankfurter_ecb`), `9 valid · insufficient_data`, `2 (snapshot_agg)`, `SMA 7` (`$0.797743`) & `EMA 7` (`$0.808018`) tampil terhitung, baris `Market condition` tampil, ketiga horizon ML menampilkan badge `Not qualified` secara jujur, dan switcher `USD` ↔ `IDR` lulus.

### Security & Repo Hygiene
- `git check-ignore`: `backend/.env` dan `frontend/.env.local` terkonfirmasi di-ignore Git.
- Audit `frontend/`: satu-satunya variabel `NEXT_PUBLIC_*` adalah `NEXT_PUBLIC_API_BASE_URL`; tidak ada kredensial database/API/bot di sisi klien.

## 17. Phase 7.8 — Pre-Deployment Acceptance Gate & Production Hardening (2026-12-05)
- **Backend Python (`pytest -v`)**: **PASS — 57/57 passed in 8.63s** (mencakup Telegram HTML UX redesign, `ActiveRequestRegistry` single-active-request per chat, timeout/stale cleanup, rate limiter `429`, security headers, dan `/health`).
- **Production Mode Smoke Test (`ENV=production`)**: **PASS** — `GET /health` HTTP `200` (`status: ok`, `backend: online`, `database: connected`, `telegram_configured: True`, `environment: production`); `GET /docs` HTTP `404`.
- **Go Collector (`collector-go/`)**: **PASS** — `go vet ./...`, `go test -v ./...` (`6/6`), `GOOS=linux GOARCH=amd64 go build`, dan build `collector.exe` lulus.
- **Frontend (`frontend/`)**: **PASS** — `npx tsc --noEmit`, `npm run lint`, dan `npm run build` (dengan security headers di `next.config.ts`) lulus.
- **Live Read-Only Telegram `getMe`**: **PASS** — `@VeltrixMarketIntteligence_bot` (`ok: True`, nol pesan dikirim).
- **Phase 8 Cloud Deployment & Soak Test**: **BLOCKED** — menunggu penyediaan VPS, domain, dan Vercel oleh pengguna.

## 18. Phase 6.5 — ML Deep Audit, Qualification Fixes & Benchmark (2026-12-05)
- **Backend Python (`pytest -v`)**: **PASS — 59/59 passed in 8.20s** (penambahan `test_metrics_rejects_non_finite_and_enforces_min_aligned_samples` dan `test_worse_than_baseline_model_not_qualified_and_reproducibility`).
- **Live `gram_market` Integrity Audit (Read-Only SQL)**: `1` active GRAM asset (`the-open-network`, `contract_address=NULL`), `9` valid snapshots (`0` invalid, `0` duplicates, span `87.82h`), `2` hourly candles (`0` invalid, `snapshot_agg`), `12/12` collector runs sukses.
- **Offline ML Benchmark (500-row synthetic fixture)**: prep `1430.2 ms`, train+eval `9258.0 ms`, predict `31.3 ms`, peak traced memory `58.46 MB`.
- **Frontend & Go**: Tidak dimodifikasi pada Phase 6.5 (terakhir lulus penuh pada Phase 7.8 gate).
