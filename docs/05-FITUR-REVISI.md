# 05 — Fitur Revisi (VELTRIX)

Catatan revisi penting pada fitur yang sudah diimplementasikan:

1. **Identitas Aset Awal (`assets`) — Phase 1 → Phase 2**
   - Sebelumnya belum diaktifkan karena ambiguitas nama GRAM di Telegram Wallet.
   - Direvisi sesuai konfirmasi final: native **Gram (`GRAM`)** pada jaringan TON (`https://gram.org`, `contract_address = NULL`, `provider = 'coingecko'`, `provider_asset_id = 'the-open-network'`).
2. **Konfigurasi Koneksi Database (`backend/app/config.py`, `db.py`) — Phase 2 → Phase 2.1**
   - Path `.env` diperketat ke `backend/.env` secara eksplisit dan `prepare_threshold=None` ditambahkan pada `psycopg.connect` agar kompatibel penuh dengan Supabase PgBouncer Transaction Pooler.
3. **Panel Market Intelligence (`frontend/components/dashboard-shell.tsx` → `market-intelligence.tsx`) — Phase 3 → Phase 4**
   - Slot statis `Unavailable` pada Phase 3 direvisi menjadi panel dinamis yang terhubung ke `GET /api/analysis/summary`, menampilkan Trend, Volatility, Momentum, SMA/EMA/RSI/MACD, dan Market Summary secara aktual (dengan status `insufficient_data` jujur saat histori belum cukup).
4. **Konversi IDR Display (`frontend/lib/format.ts`, `dashboard-shell.tsx`, `price-chart.tsx`) — Phase 3 → Phase 5**
   - Sebelumnya tampilan IDR bergantung pada kolom `price_idr` dari CoinGecko. Direvisi menjadi konversi dinamis berbasis **USD sebagai base currency** dikalikan kurs resmi **Frankfurter ECB** (`/api/currency/rates?base=USD&quote=IDR`) dengan provenance & freshness eksplisit, sehingga tidak mencampur kurs CoinGecko dengan kurs FX eksternal.
