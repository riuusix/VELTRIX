-- ============================================================================
-- VELTRIX — Phase 1: Database Foundation
-- Migration: 001_create_gram_market_schema.sql
--
-- Tujuan:
--   Membuat schema terisolasi `gram_market` beserta 4 tabel utama:
--   1. gram_market.assets
--   2. gram_market.market_prices
--   3. gram_market.hourly_candles
--   4. gram_market.collector_runs
--
-- Catatan Keamanan & Isolasi:
--   - Tidak menyentuh schema `public` (milik TrackerThings).
--   - Menggunakan IF NOT EXISTS agar aman terhadap eksekusi ulang jika belum
--     terjadi konflik struktur.
--   - Sebelum menjalankan di Supabase, jalankan query pre-flight inspection
--     pada docs/07-DATABASE.md untuk memastikan apakah schema/tabel sudah ada.
-- ============================================================================

BEGIN;

-- 1. Isolasi Schema
CREATE SCHEMA IF NOT EXISTS gram_market;

-- Cabut akses default dari PUBLIC agar tidak terbuka secara tidak sengaja
REVOKE ALL ON SCHEMA gram_market FROM PUBLIC;

-- 2. Tabel: assets
-- Menyimpan identitas aset kripto secara eksplisit (tidak hanya berdasarkan simbol)
CREATE TABLE IF NOT EXISTS gram_market.assets (
    id                BIGSERIAL PRIMARY KEY,
    symbol            TEXT        NOT NULL,
    name              TEXT        NOT NULL,
    network           TEXT,
    contract_address  TEXT,
    provider          TEXT        NOT NULL,
    provider_asset_id TEXT        NOT NULL,
    is_active         BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_assets_provider_identity
        UNIQUE (provider, provider_asset_id),
    CONSTRAINT ck_assets_symbol_nonempty
        CHECK (length(trim(symbol)) > 0),
    CONSTRAINT ck_assets_name_nonempty
        CHECK (length(trim(name)) > 0),
    CONSTRAINT ck_assets_provider_nonempty
        CHECK (length(trim(provider)) > 0),
    CONSTRAINT ck_assets_provider_asset_id_nonempty
        CHECK (length(trim(provider_asset_id)) > 0)
);

CREATE INDEX IF NOT EXISTS idx_assets_is_active
    ON gram_market.assets (is_active);

-- 3. Tabel: market_prices
-- Menyimpan snapshot harga pasar berkala (retensi 30 hari sebelum pruning pasca-agregasi)
CREATE TABLE IF NOT EXISTS gram_market.market_prices (
    id              BIGSERIAL   PRIMARY KEY,
    asset_id        BIGINT      NOT NULL REFERENCES gram_market.assets(id) ON DELETE RESTRICT,
    source          TEXT        NOT NULL,
    price_usd       NUMERIC(24, 10),
    price_idr       NUMERIC(24, 4),
    volume_24h_usd  NUMERIC(24, 4),
    market_cap_usd  NUMERIC(24, 4),
    bucket_at       TIMESTAMPTZ NOT NULL,
    fetched_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_market_prices_asset_source_bucket
        UNIQUE (asset_id, source, bucket_at),
    CONSTRAINT ck_market_prices_source_nonempty
        CHECK (length(trim(source)) > 0),
    CONSTRAINT ck_market_prices_price_usd_nonneg
        CHECK (price_usd IS NULL OR price_usd >= 0),
    CONSTRAINT ck_market_prices_price_idr_nonneg
        CHECK (price_idr IS NULL OR price_idr >= 0),
    CONSTRAINT ck_market_prices_volume_nonneg
        CHECK (volume_24h_usd IS NULL OR volume_24h_usd >= 0),
    CONSTRAINT ck_market_prices_mcap_nonneg
        CHECK (market_cap_usd IS NULL OR market_cap_usd >= 0),
    CONSTRAINT ck_market_prices_has_price
        CHECK (price_usd IS NOT NULL OR price_idr IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_market_prices_asset_bucket_desc
    ON gram_market.market_prices (asset_id, bucket_at DESC);

CREATE INDEX IF NOT EXISTS idx_market_prices_bucket_at
    ON gram_market.market_prices (bucket_at);

-- 4. Tabel: hourly_candles
-- Menyimpan agregasi OHLC per jam (membedakan snapshot_agg vs exchange_ohlcv)
CREATE TABLE IF NOT EXISTS gram_market.hourly_candles (
    id            BIGSERIAL       PRIMARY KEY,
    asset_id      BIGINT          NOT NULL REFERENCES gram_market.assets(id) ON DELETE RESTRICT,
    source        TEXT            NOT NULL,
    candle_type   TEXT            NOT NULL DEFAULT 'snapshot_agg',
    bucket_hour   TIMESTAMPTZ     NOT NULL,
    open_usd      NUMERIC(24, 10) NOT NULL,
    high_usd      NUMERIC(24, 10) NOT NULL,
    low_usd       NUMERIC(24, 10) NOT NULL,
    close_usd     NUMERIC(24, 10) NOT NULL,
    avg_price_usd NUMERIC(24, 10),
    sample_count  INTEGER         NOT NULL,
    created_at    TIMESTAMPTZ     NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ     NOT NULL DEFAULT NOW(),

    CONSTRAINT uq_hourly_candles_asset_source_type_hour
        UNIQUE (asset_id, source, candle_type, bucket_hour),
    CONSTRAINT ck_hourly_candles_source_nonempty
        CHECK (length(trim(source)) > 0),
    CONSTRAINT ck_hourly_candles_type_valid
        CHECK (candle_type IN ('snapshot_agg', 'exchange_ohlcv')),
    CONSTRAINT ck_hourly_candles_bucket_hour_aligned
        CHECK (
            EXTRACT(MINUTE FROM (bucket_hour AT TIME ZONE 'UTC')) = 0
            AND EXTRACT(SECOND FROM (bucket_hour AT TIME ZONE 'UTC')) = 0
        ),
    CONSTRAINT ck_hourly_candles_prices_nonneg
        CHECK (
            open_usd >= 0
            AND high_usd >= 0
            AND low_usd >= 0
            AND close_usd >= 0
            AND (avg_price_usd IS NULL OR avg_price_usd >= 0)
        ),
    CONSTRAINT ck_hourly_candles_ohlc_consistent
        CHECK (
            high_usd >= GREATEST(open_usd, close_usd, low_usd)
            AND low_usd <= LEAST(open_usd, close_usd, high_usd)
        ),
    CONSTRAINT ck_hourly_candles_sample_count_pos
        CHECK (sample_count >= 1)
);

CREATE INDEX IF NOT EXISTS idx_hourly_candles_asset_hour_desc
    ON gram_market.hourly_candles (asset_id, bucket_hour DESC);

-- 5. Tabel: collector_runs
-- Mencatat status eksekusi collector (running, success, failed)
CREATE TABLE IF NOT EXISTS gram_market.collector_runs (
    id            BIGSERIAL   PRIMARY KEY,
    source        TEXT        NOT NULL,
    started_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at   TIMESTAMPTZ,
    status        TEXT        NOT NULL DEFAULT 'running',
    records_saved INTEGER     NOT NULL DEFAULT 0,
    error_message TEXT,

    CONSTRAINT ck_collector_runs_source_nonempty
        CHECK (length(trim(source)) > 0),
    CONSTRAINT ck_collector_runs_status_valid
        CHECK (status IN ('running', 'success', 'failed')),
    CONSTRAINT ck_collector_runs_records_nonneg
        CHECK (records_saved >= 0),
    CONSTRAINT ck_collector_runs_time_order
        CHECK (finished_at IS NULL OR finished_at >= started_at),
    CONSTRAINT ck_collector_runs_status_finished_consistent
        CHECK (
            (status = 'running' AND finished_at IS NULL)
            OR (status IN ('success', 'failed') AND finished_at IS NOT NULL)
        )
);

CREATE INDEX IF NOT EXISTS idx_collector_runs_source_started_desc
    ON gram_market.collector_runs (source, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_collector_runs_status_started_desc
    ON gram_market.collector_runs (status, started_at DESC);

-- 6. Row Level Security (RLS) & Grants (Deny-by-default untuk publik)
ALTER TABLE gram_market.assets         ENABLE ROW LEVEL SECURITY;
ALTER TABLE gram_market.market_prices  ENABLE ROW LEVEL SECURITY;
ALTER TABLE gram_market.hourly_candles ENABLE ROW LEVEL SECURITY;
ALTER TABLE gram_market.collector_runs ENABLE ROW LEVEL SECURITY;

-- Hak akses khusus role Supabase (aman dilewati jika dijalankan di Postgres lokal biasa)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON SCHEMA gram_market FROM anon;
        REVOKE ALL ON ALL TABLES IN SCHEMA gram_market FROM anon;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA gram_market FROM anon;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON SCHEMA gram_market FROM authenticated;
        REVOKE ALL ON ALL TABLES IN SCHEMA gram_market FROM authenticated;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA gram_market FROM authenticated;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
        GRANT USAGE ON SCHEMA gram_market TO service_role;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA gram_market TO service_role;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA gram_market TO service_role;
    END IF;
END
$$;

COMMIT;
