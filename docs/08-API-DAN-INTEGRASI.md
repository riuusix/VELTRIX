# 08 — API dan Integrasi Eksternal (VELTRIX)

## 1. Integrasi Provider Pasar: CoinGecko
- **Endpoint**: `GET https://api.coingecko.com/api/v3/simple/price`
- **Parameter**:
  - `ids`: daftar `provider_asset_id` aktif (aset awal: `the-open-network`, digabung dalam 1 batch request).
  - `vs_currencies`: `usd,idr`
  - `include_market_cap`: `true`
  - `include_24hr_vol`: `true`
  - `include_last_updated_at`: `true`
- **Header opsional**: `x-cg-demo-api-key` jika `COINGECKO_API_KEY` diisi di `.env`.
- **Verifikasi Live (2026-12-02)**: HTTP `200 OK` untuk `the-open-network` mengembalikan `usd`, `idr`, `usd_market_cap`, `usd_24h_vol`, dan `last_updated_at`.
- **Pemetaan Waktu**:
  - `bucket_at`: `last_updated_at` (dibulatkan ke menit UTC); fallback ke `fetched_at` (menit UTC) jika `last_updated_at` kosong.
  - `fetched_at`: waktu UTC aktual saat respons diterima collector.

## 2. Endpoint Backend FastAPI (`backend/app/main.py`)

| Method | Path | Deskripsi |
|--------|------|-----------|
| `GET` | `/health` | Cek status aplikasi & konektivitas database `gram_market`. |
| `GET` | `/api/assets?active_only=true` | Daftar aset terdaftar pada `gram_market.assets`. |
| `GET` | `/api/prices/latest?symbol=GRAM` | Snapshot harga terbaru; mengembalikan `available: false` jika belum ada data. |
| `GET` | `/api/prices/history?symbol=GRAM&limit=120` | Riwayat snapshot harga (terurut kronologis, maks `1440` baris). |
| `GET` | `/api/collector/status?limit=10` | Ringkasan eksekusi terbaru dan daftar riwayat dari `gram_market.collector_runs`. |
| `GET` | `/api/analysis/indicators?symbol=GRAM&limit=500` | SMA (7/20/50), EMA (7/20/50), Wilder's RSI (14), MACD (12, 26, 9) beserta `required_samples` & `available_samples`. |
| `GET` | `/api/analysis/trend?symbol=GRAM&limit=500` | Klasifikasi Trend (`Bullish`, `Bearish`, `Sideways`, `Insufficient Data`) berbasis spread EMA 7 vs EMA 20 (±0.25% deadband). |
| `GET` | `/api/analysis/volatility?symbol=GRAM&limit=500` | Volatilitas (`Low` <0.5%, `Moderate` <2.0%, `High` ≥2.0%) dari sample stdev return antar-snapshot (window hingga 50 snapshot). |
| `GET` | `/api/analysis/summary?symbol=GRAM&limit=500` | Gabungan lengkap indikator, trend, volatilitas, momentum (RSI 14 + konfirmasi histogram MACD), dan ringkasan pasar dalam 1 query. |
| `GET` | `/api/currency/rates?base=USD&quote=IDR` | Kurs USD/IDR dinamis via Frankfurter ECB (`frankfurter_ecb`), TTL cache 3600 detik, dan stale fallback (`fresh`, `stale`, `unavailable`). |
| `GET` | `/api/predictions/latest?symbol=GRAM` | Estimasi harga USD untuk horizon `1H`, `24H`, `7D` beserta metadata model; mengembalikan `model_unavailable` bila model live belum dilatih. |
| `GET` | `/api/predictions/history?symbol=GRAM` | Riwayat prediksi historis (saat ini `unavailable` hingga model live terlatih & dievaluasi). |
| `GET` | `/api/ml/models?symbol=GRAM` | Daftar manifest model tervalidasi yang tersimpan di `backend/artifacts/ml/`. |
| `GET` | `/api/ml/evaluation?symbol=GRAM` | Metrik evaluasi validasi kronologis (MAE, RMSE, sMAPE, perbandingan baseline) per horizon. |
| `GET` | `/api/data/quality?symbol=GRAM` | Monitoring kualitas data: jumlah snapshot valid/invalid, duplikasi, gap timestamp, agregasi `hourly_candles` (`snapshot_agg`), dan success rate collector. |
| `GET` | `/api/ml/readiness?symbol=GRAM` | Kesiapan dataset ML per horizon (`1H`, `24H`, `7D`) terpisah 4 tahap (`feature_ready`, `training_ready`, `validation_ready`, `evaluation_ready`), span minimum per horizon, purged split counts, dan distribusi target. |
| `GET` | `/api/ml/monitoring?symbol=GRAM` | Monitoring model ML: `model_version`, `staleness_hours`, `is_stale`, error validasi, status kualitas data, dan `uncertainty_enabled: false`. |

## 3. Strategi Scheduled Collection & Opsi Deployment (Phase 5.1–5.2)
Collector dirancang sebagai proses mandiri yang idempoten dan anti-overlap (menggunakan PostgreSQL transaction-level advisory lock `pg_try_advisory_xact_lock(hashtext('veltrix_collector_coingecko'))` pada koneksi transaksi khusus agar konsisten di Transaction Pooler port `6543`, Session Pooler `5432`, maupun Direct Postgres):
- **Lokal (Windows / Linux — proses tunggal)**:
  `.\.venv\Scripts\python.exe -m app.collector` (interval dikontrol `COLLECTOR_INTERVAL_SECONDS=60`, berhenti bersih via `Ctrl+C` / `SIGTERM`).
- **Windows Task Scheduler / Linux Cron (mode `--once`)**:
  Jalankan `python -m app.collector --once` setiap 1–5 menit. Jika siklus sebelumnya belum selesai, advisory lock mencegah overlap secara otomatis.
- **Deployment Produksi (VPS / Railway / Render Worker / systemd)**:
  Jalankan 1 worker service terpisah (`python -m app.collector`) dengan environment `DATABASE_URL` dan `COLLECTOR_INTERVAL_SECONDS=60` (jangan jalankan di serverless Vercel).
- **Training Ter-Gating**:
  `.\.venv\Scripts\python.exe -m app.train_models` — hanya melatih horizon yang memenuhi syarat dataset (otomatis melewati horizon yang `insufficient_data`).

### Metode & Batasan Perhitungan Market Analysis (`backend/app/analysis.py`)
- **Basis data**: `data_basis = "periodic_market_snapshots"` (bukan exchange OHLCV); tidak ada interpolasi untuk histori yang hilang.
- **Kebutuhan minimum sampel**:
  - SMA 7 / EMA 7: `7` · SMA 20 / EMA 20 / Trend: `20` · SMA 50 / EMA 50: `50`
  - Volatility: `10` (9 return antar-snapshot) · RSI(14) / Momentum: `15` (14 selisih harga) · MACD(12, 26, 9): `34`
- **Status respons**: `ok` (cukup data), `insufficient_data` (histori ada tetapi belum memenuhi ambang minimum), `unavailable` (0 snapshot valid).

## 4. Menjalankan Go Collector (`collector-go/`) & Windows Task Scheduler (Phase 5.5.1–5.5.3)

> **Catatan Deployment Lokal**: Task Scheduler (`VELTRIX-Go-Collector`) dijalankan pada level user lokal (`AtLogOn`, `RunLevel: Limited`, tanpa hak administrator, tanpa menyimpan kredensial di skrip). Collector lokal **hanya aktif ketika komputer menyala dan user login ke Windows**. Untuk operasional 24/7 tanpa PC menyala, gunakan Linux VPS / managed worker di tahap produksi nanti.

### Build & Konfigurasi
- **Build binary (Windows)**:
  ```powershell
  cd collector-go
  go build -trimpath -ldflags="-s -w" -o collector.exe .
  ```
- **Konfigurasi**: Membaca OS environment (`DATABASE_URL`, `COLLECTOR_INTERVAL_SECONDS=60`, `HTTP_TIMEOUT_SECONDS=15`, `COINGECKO_API_KEY` opsional), dengan fallback otomatis ke `.env` lokal atau `../backend/.env`.

### Mengelola Windows Task Scheduler (`scripts/collector-task.ps1`)
- **Install task**: `.\scripts\collector-task.ps1 -Action install`
- **Mulai collector persisten**: `.\scripts\collector-task.ps1 -Action start`
- **Cek status & jumlah proses**: `.\scripts\collector-task.ps1 -Action status`
- **Hentikan collector**: `.\scripts\collector-task.ps1 -Action stop`
- **Hapus task dari Task Scheduler**: `.\scripts\collector-task.ps1 -Action uninstall`

### Menjalankan Manual & Membaca Status Collector
- **Satu siklus (`--once`)**: `cd collector-go; .\collector.exe --once`
- **Hanya agregasi hourly (`--aggregate-only`)**: `cd collector-go; .\collector.exe --aggregate-only`
- **Daemon terminal manual**: `cd collector-go; .\collector.exe` (hentikan bersih dengan `Ctrl+C` / `SIGTERM`).
- **Status Freshness di Dashboard (`System Status` → `Collector & freshness`)**:
  - `Active · Fresh`: eksekusi sukses terakhir ≤ 180 detik (3× interval 60s).
  - `Stopped · Stale`: eksekusi sukses terakhir > 180 detik (collector sedang berhenti).
  - `Collector error`: eksekusi terakhir gagal (`status = 'failed'`).
  - `Unavailable`: belum ada riwayat eksekusi.

### Troubleshooting Singkat & Fallback Python
- `DATABASE_URL belum dikonfigurasi`: Pastikan `backend/.env` ada atau set OS env `DATABASE_URL`.
- `siklus collector 'coingecko' dilewati`: Proses collector lain (Go atau Python) sedang memegang lock `veltrix_collector_coingecko`.
- `HTTP 429`: Rate limit CoinGecko tercapai; collector sengaja **tidak** melakukan retry langsung dan menunggu siklus berikutnya.
- **Fallback ke Python**: Hentikan Go task (`.\scripts\collector-task.ps1 -Action stop`), lalu jalankan `cd backend; .\.venv\Scripts\python.exe -m app.collector --once`.

## 5. Menjalankan Backend Python Secara Lokal
```powershell
# 1. Salin konfigurasi environment dan isi DATABASE_URL Supabase
Copy-Item backend\.env.example backend\.env

# 2. Seed aset native GRAM (idempoten)
cd backend
.\.venv\Scripts\python.exe -m app.seed_assets

# 3. Jalankan 1 siklus collector untuk verifikasi
.\.venv\Scripts\python.exe -m app.collector --once

# 4. Jalankan collector berkala (terpisah dari frontend)
.\.venv\Scripts\python.exe -m app.collector

# 5. Jalankan FastAPI server
.\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

## 6. Telegram Bot & Alert Engine (Phase 6)
VELTRIX menyediakan bot Telegram **informasional & monitoring** (`backend/app/telegram_bot.py`) — bukan trading bot, tidak menyimpan private key, dan tidak mengeksekusi transaksi.

### Setup BotFather & Environment Variables (`backend/.env`)
1. Buat bot baru melalui `@BotFather` (`/newbot`) untuk memperoleh `TELEGRAM_BOT_TOKEN`.
2. Dapatkan chat ID pribadi Anda (mis. via `@userinfobot` atau `getUpdates`) lalu masukkan ke `TELEGRAM_ALLOWED_CHAT_IDS` (pisahkan koma jika lebih dari satu).
3. Tambahkan ke `backend/.env` (jangan pernah commit ke Git):
   - `TELEGRAM_BOT_TOKEN=<token dari BotFather>`
   - `TELEGRAM_ALLOWED_CHAT_IDS=<chat_id_anda>` (wajib; jika kosong, semua chat ditolak *deny-by-default*)
   - `TELEGRAM_WEBHOOK_SECRET=<random secret>` (opsional, direkomendasikan bila memakai mode webhook)
   - `TELEGRAM_ALERT_PRICE_CHANGE_PCT=5.0` (ambang perubahan harga %)
   - `TELEGRAM_ALERT_COOLDOWN_SECONDS=1800` (cooldown anti-spam per jenis alert)

### Daftar Perintah yang Didukung
| Perintah | Deskripsi |
|---|---|
| `/start` | Ringkasan identitas VELTRIX & disclaimer non-financial advice |
| `/help` | Daftar seluruh perintah yang tersedia |
| `/price` | Harga GRAM terkini (USD & IDR dinamis) + timestamp & status freshness |
| `/market` | Market condition, Trend, Momentum, Volatility, RSI(14), MACD(12,26,9) |
| `/predict` | Estimasi ML per horizon (`1H`, `24H`, `7D`) beserta status kualifikasi jujur |
| `/status` | Status backend, freshness collector, jumlah snapshot, candle, dan ML readiness |
| `/history` | Ringkasan histori snapshot, span waktu, rentang harga, dan hourly candles |
| `/analysis` | Ringkasan analitis berbasis indikator (SMA 7, EMA 7, market summary) |

### Menjalankan Bot: Polling Lokal vs Webhook
- **Mode Long-Polling (direkomendasikan untuk penggunaan lokal tanpa HTTPS publik)**:
  ```powershell
  cd backend
  .\.venv\Scripts\python.exe -m app.telegram_bot
  ```
- **Mode Webhook (`POST /api/telegram/webhook`)**:
  - Endpoint FastAPI memverifikasi header `X-Telegram-Bot-Api-Secret-Token` menggunakan `hmac.compare_digest` bila `TELEGRAM_WEBHOOK_SECRET` disetel (mengembalikan HTTP `403` jika tidak cocok).
  - Browser CORS tetap `allow_methods=["GET"]`; webhook dipanggil server-to-server oleh Telegram.

### Catatan Keamanan
- Akses dibatasi ketat ke `TELEGRAM_ALLOWED_CHAT_IDS`; chat tidak dikenal menerima `Access denied`.
- `TelegramBotClient` tidak pernah menyertakan `TELEGRAM_BOT_TOKEN` di pesan error maupun log.
- `AlertEvaluator` menahan alert harga/kondisi pasar saat data berstatus stale untuk mencegah alarm palsu.
