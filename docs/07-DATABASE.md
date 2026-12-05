# 07 — Database (VELTRIX)

## 1. Arsitektur & Isolasi Schema
- **Database**: Supabase PostgreSQL (menggunakan project Supabase yang sama dengan TrackerThings).
- **Schema khusus**: `gram_market`.
- **Isolasi TrackerThings**: Seluruh tabel, index, dan hak akses VELTRIX berada di dalam `gram_market`. Schema `public` tidak diubah atau disentuh sama sekali.
- **File Migration**: [`db/migrations/001_create_gram_market_schema.sql`](../db/migrations/001_create_gram_market_schema.sql).
- **Status Eksekusi**: **Sudah dijalankan dan terverifikasi live di Supabase (`TrackerThings`)** — seed aset native GRAM (`id=1`), snapshot pertama `market_prices`, dan log `collector_runs` sudah terverifikasi (jangan jalankan ulang migration 001 dan jangan mengubah struktur schema tanpa migration lanjutan yang terencana).
- **Kompatibilitas Driver (`backend/app/db.py`)**: Menggunakan `psycopg` dengan `prepare_threshold=None` agar aman digunakan baik melalui Supabase Direct/Session Pooler (port 5432) maupun Transaction Pooler / PgBouncer (port 6543).

## 2. Langkah Pemeriksaan Pre-Flight di Supabase (WAJIB Sebelum Eksekusi)
Jangan mengasumsikan schema `gram_market` belum ada di Supabase. Jalankan query baca (read-only) berikut di **Supabase SQL Editor** terlebih dahulu:

```sql
-- 1. Cek apakah schema gram_market sudah ada
SELECT schema_name
FROM information_schema.schemata
WHERE schema_name = 'gram_market';

-- 2. Cek apakah sudah ada tabel di dalam schema gram_market
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'gram_market'
ORDER BY table_name;

-- 3. Jika tabel sudah ada, cek kolom & constraint untuk menghindari konflik
SELECT table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'gram_market'
ORDER BY table_name, ordinal_position;
```

**Keputusan setelah inspeksi:**
- Jika query #1 dan #2 kosong (schema/tabel belum ada): `001_create_gram_market_schema.sql` aman dijalankan langsung.
- Jika schema atau sebagian tabel sudah ada: **jangan menimpa atau menghapus tabel lama**; bandingkan hasil query #3 dengan `001_create_gram_market_schema.sql`, lalu buat migration lanjutan (`002_...sql`) bila diperlukan.

## 3. Struktur 4 Tabel Utama

### A. `gram_market.assets`
Menyimpan identitas aset kripto secara eksplisit agar tidak bergantung pada `symbol` semata.
- `id` (`BIGSERIAL PK`)
- `symbol`, `name` (`TEXT NOT NULL`, non-empty)
- `network` (`TEXT`, nullable untuk coin native L1)
- `contract_address` (`TEXT`, nullable untuk coin native L1; wajib diisi untuk token/jetton saat diverifikasi)
- `provider` (`TEXT NOT NULL`, mis. `coingecko`, `geckoterminal`, `ccxt`)
- `provider_asset_id` (`TEXT NOT NULL`)
- `is_active` (`BOOLEAN NOT NULL DEFAULT FALSE`) — default nonaktif agar aset yang belum diverifikasi tidak otomatis di-poll collector.
- `created_at`, `updated_at` (`TIMESTAMPTZ NOT NULL DEFAULT NOW()`)
- **Constraint penting**: `UNIQUE (provider, provider_asset_id)`.

### B. `gram_market.market_prices`
Menyimpan snapshot harga pasar berkala.
- `id` (`BIGSERIAL PK`)
- `asset_id` (`BIGINT FK -> gram_market.assets(id) ON DELETE RESTRICT`)
- `source` (`TEXT NOT NULL`)
- `price_usd` (`NUMERIC(24, 10)`), `price_idr` (`NUMERIC(24, 4)`), `volume_24h_usd` (`NUMERIC(24, 4)`), `market_cap_usd` (`NUMERIC(24, 4)`) — semuanya memperbolehkan `NULL` jika tidak tersedia, namun dicegah bernilai negatif (`>= 0`).
- `bucket_at` (`TIMESTAMPTZ NOT NULL`) — waktu observasi pasar (dibulatkan ke bucket interval, mis. per menit).
- `fetched_at` (`TIMESTAMPTZ NOT NULL DEFAULT NOW()`) — waktu data berhasil diambil collector.
- **Constraint penting**:
  - `UNIQUE (asset_id, source, bucket_at)` untuk mencegah duplikasi.
  - `CHECK (price_usd IS NOT NULL OR price_idr IS NOT NULL)` agar tidak menyimpan baris harga kosong.
- **Index**:
  - `(asset_id, bucket_at DESC)` untuk pembacaan data historis & harga terbaru.
  - `(bucket_at)` untuk agregasi per jam dan retensi 30 hari.

### C. `gram_market.hourly_candles`
Menyimpan candle per jam untuk analisis historis dan machine learning.
- `id` (`BIGSERIAL PK`)
- `asset_id` (`BIGINT FK -> gram_market.assets(id) ON DELETE RESTRICT`)
- `source` (`TEXT NOT NULL`)
- `candle_type` (`TEXT NOT NULL DEFAULT 'snapshot_agg'`) — membedakan `'snapshot_agg'` (hasil agregasi snapshot harga berkala) dengan `'exchange_ohlcv'` (OHLCV asli dari exchange).
- `bucket_hour` (`TIMESTAMPTZ NOT NULL`) — harus tepat di awal jam UTC (`menit = 0`, `detik = 0`).
- `open_usd`, `high_usd`, `low_usd`, `close_usd` (`NUMERIC(24, 10) NOT NULL`, `>= 0`).
- `avg_price_usd` (`NUMERIC(24, 10)`, nullable, `>= 0`).
- `sample_count` (`INTEGER NOT NULL`, `>= 1`).
- **Constraint penting**:
  - `UNIQUE (asset_id, source, candle_type, bucket_hour)`
  - Konsistensi OHLC: `high_usd >= GREATEST(open_usd, close_usd, low_usd)` dan `low_usd <= LEAST(open_usd, close_usd, high_usd)`.

### D. `gram_market.collector_runs`
Mencatat riwayat eksekusi dan kesehatan proses collector.
- `id` (`BIGSERIAL PK`)
- `source` (`TEXT NOT NULL`)
- `started_at` (`TIMESTAMPTZ NOT NULL DEFAULT NOW()`)
- `finished_at` (`TIMESTAMPTZ`, nullable saat `running`)
- `status` (`TEXT NOT NULL`, nilai valid: `'running'`, `'success'`, `'failed'`)
- `records_saved` (`INTEGER NOT NULL DEFAULT 0`, `>= 0`)
- `error_message` (`TEXT`, nullable)
- **Constraint penting**:
  - `finished_at >= started_at`
  - Konsistensi status: `running` wajib `finished_at IS NULL`; `success`/`failed` wajib `finished_at IS NOT NULL`.

## 4. Keamanan, RLS, dan Hak Akses
- `REVOKE ALL ON SCHEMA gram_market FROM PUBLIC;`
- `ROW LEVEL SECURITY` diaktifkan pada keempat tabel tanpa policy untuk `anon` atau `authenticated` (*deny-by-default*).
- Hak akses `USAGE` dan DML (`SELECT, INSERT, UPDATE, DELETE`) diberikan secara eksplisit ke `service_role` (jika role ada di instance PostgreSQL) atau digunakan langsung oleh backend melalui koneksi server-side `postgres`.
- Schema `gram_market` **tidak perlu** ditambahkan ke Exposed Schemas PostgREST agar tidak terbuka ke klien publik.

## 5. Kebijakan Retensi Data
- Raw snapshot di `gram_market.market_prices` direncanakan disimpan selama **30 hari**.
- Data historis diagregasikan menjadi `gram_market.hourly_candles` (`candle_type = 'snapshot_agg'`).
- **Belum ada** job penghapusan otomatis pada Phase 1. Mekanisme pruning hanya akan dibuat setelah pipeline agregasi dan pemulihan kegagalan diuji tuntas.

## 6. Identitas Aset Awal Terkonfirmasi: Native GRAM (TON)
Aset utama yang dipantau VELTRIX telah **dikonfirmasi secara final**:

| Field | Nilai |
|-------|-------|
| Nama Aset (`name`) | `Gram` |
| Simbol (`symbol`) | `GRAM` |
| Jaringan (`network`) | `ton` (The Open Network) |
| Jenis Aset | Native cryptocurrency (sebelumnya bernama Toncoin / TON) |
| Website Resmi | `https://gram.org` |
| Contract Address (`contract_address`) | `NULL` (native coin tidak memiliki Jetton Master Address) |
| Provider (`provider`) | `coingecko` |
| Provider Asset ID (`provider_asset_id`) | `the-open-network` |
| Status (`is_active`) | `TRUE` |

**Larangan eksplisit agar data tidak tertukar:**
- **DILARANG** menggunakan Gram PoW Jetton dengan CoinGecko ID `gram-2`.
- **DILARANG** menggunakan Jetton contract address `EQC47093oX5Xhb0xuk2lCr2RhS8rj-vul61u4W2UH5ORmG_O`.

Struktur tabel `gram_market.assets` yang sudah ada di Supabase **sudah mendukung** `contract_address = NULL`, sehingga **tidak diperlukan migration baru**.

### SQL Seed Idempoten (Konfigurasi Aset Native GRAM)
Dijalankan secara aman melalui backend (`python -m app.seed_assets`) atau manual bila diperlukan:

```sql
INSERT INTO gram_market.assets (
    symbol, name, network, contract_address, provider, provider_asset_id, is_active
)
VALUES (
    'GRAM', 'Gram', 'ton', NULL, 'coingecko', 'the-open-network', TRUE
)
ON CONFLICT (provider, provider_asset_id) DO UPDATE
SET
    symbol = EXCLUDED.symbol,
    name = EXCLUDED.name,
    network = EXCLUDED.network,
    contract_address = NULL,
    is_active = TRUE,
    updated_at = NOW();
```
