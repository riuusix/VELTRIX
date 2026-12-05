# 06 — Fitur Belum Tersedia (VELTRIX)

Daftar fitur yang direncanakan namun **belum aktif secara live** hingga akhir Phase 6:

## Unavailable Due to Insufficient Live Data (`NEEDS MORE DATA`)
- **Model ML Terlatih Live (1H, 24H, 7D) & Prediksi Harga Aktual**: Pipeline training, evaluasi, purged chronological split, persistensi SHA-256, API, dan UI sudah siap & teruji pada fixture sintetis, tetapi `gram_market.market_prices` saat ini baru memiliki `9` valid snapshots (membutuhkan minimal `50` warmup, `60` pasangan ter-align, serta span minimum `4 jam` / `72 jam (3 hari)` / `336 jam (14 hari)`).
- **Riwayat Prediksi Live (`/api/predictions/history`)**: Baru akan diaktifkan setelah model live terlatih dan terkualifikasi.

## Blocked by External Credentials (`BLOCKED`)
- **Koneksi Live Telegram Bot**: Implementasi `backend/app/telegram_bot.py`, webhook `POST /api/telegram/webhook`, access control, dan alert engine sudah selesai & teruji via mock, namun belum dapat diuji secara live karena `TELEGRAM_BOT_TOKEN` dan `TELEGRAM_ALLOWED_CHAT_IDS` belum disetel di `backend/.env`.

## Navigasi Dashboard (Status: Coming Soon / Disabled)
- **Market**: Daftar multi-aset, perbandingan aset, dan filter pasar.
- **Analytics (halaman khusus)**: Halaman analitik mendalam terpisah (ringkasan indikator & `Market condition` sudah aktif di panel **Market Intelligence** pada `Overview`).
- **Predictions (halaman khusus)**: Panel ringkasan 1H/24H/7D beserta badge kualifikasi sudah tampil pada `Overview`; halaman evaluasi model mendalam menunggu model live terlatih.
- **Portfolio**: Pencatatan kepemilikan aset dan valuasi portofolio sederhana.
- **Settings**: Pengaturan preferensi tampilan, interval refresh, dan alert.

## Backend & Pipeline Data
- Kebijakan pruning 30 hari pada `market_prices` pasca-validasi agregasi jangka panjang (agregasi otomatis `hourly_candles` dengan `candle_type = 'snapshot_agg'` sudah aktif dan terverifikasi live).
