package main

import (
	"context"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

type Asset struct {
	ID              int64
	Symbol          string
	Provider        string
	ProviderAssetID string
}

type MarketPriceInput struct {
	AssetID      int64
	Source       string
	PriceUSD     *string
	PriceIDR     *string
	Volume24hUSD *string
	MarketCapUSD *string
	BucketAt     time.Time
	FetchedAt    time.Time
}

type Store interface {
	AcquireAdvisoryLock(ctx context.Context, lockKey string) (locked bool, release func(), err error)
	StartCollectorRun(ctx context.Context, source string, startedAt time.Time) (int64, error)
	FinishCollectorRun(ctx context.Context, runID int64, status string, finishedAt time.Time, recordsSaved int, errMsg *string) error
	ListActiveAssets(ctx context.Context, provider string) ([]Asset, error)
	UpsertMarketPrice(ctx context.Context, in MarketPriceInput) error
	AggregateHourlyCandles(ctx context.Context, assetID int64, source string, minSamples int) (int64, error)
}

type PGStore struct {
	pool *pgxpool.Pool
}

// NewPGStore membuka pgxpool dengan SimpleProtocol agar kompatibel penuh dengan
// Supabase Transaction Pooler (PgBouncer port 6543) tanpa prepared statement conflict.
func NewPGStore(ctx context.Context, databaseURL string) (*PGStore, error) {
	cfg, err := pgxpool.ParseConfig(databaseURL)
	if err != nil {
		return nil, fmt.Errorf("konfigurasi DATABASE_URL tidak valid")
	}
	cfg.ConnConfig.DefaultQueryExecMode = pgx.QueryExecModeSimpleProtocol
	cfg.ConnConfig.ConnectTimeout = 10 * time.Second
	cfg.MaxConns = 3
	cfg.MinConns = 0

	pool, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		return nil, fmt.Errorf("gagal menginisialisasi koneksi PostgreSQL")
	}
	return &PGStore{pool: pool}, nil
}

func (s *PGStore) Close() {
	if s.pool != nil {
		s.pool.Close()
	}
}

// AcquireAdvisoryLock membuka transaksi khusus dan menahan pg_try_advisory_xact_lock
// selama fungsi release() belum dipanggil. Otomatis terlepas saat rollback atau crash.
func (s *PGStore) AcquireAdvisoryLock(ctx context.Context, lockKey string) (bool, func(), error) {
	tx, err := s.pool.Begin(ctx)
	if err != nil {
		return false, nil, fmt.Errorf("gagal memulai transaksi advisory lock: %w", err)
	}

	var locked bool
	err = tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock(hashtext($1))", lockKey).Scan(&locked)
	if err != nil {
		_ = tx.Rollback(context.Background())
		return false, nil, fmt.Errorf("gagal memeriksa advisory lock: %w", err)
	}

	if !locked {
		_ = tx.Rollback(context.Background())
		return false, func() {}, nil
	}

	release := func() {
		rollbackCtx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = tx.Rollback(rollbackCtx)
	}
	return true, release, nil
}

func (s *PGStore) StartCollectorRun(ctx context.Context, source string, startedAt time.Time) (int64, error) {
	const q = `
		INSERT INTO gram_market.collector_runs (source, started_at, status, records_saved)
		VALUES ($1, $2, 'running', 0)
		RETURNING id
	`
	var id int64
	if err := s.pool.QueryRow(ctx, q, source, startedAt.UTC()).Scan(&id); err != nil {
		return 0, err
	}
	return id, nil
}

func (s *PGStore) FinishCollectorRun(
	ctx context.Context,
	runID int64,
	status string,
	finishedAt time.Time,
	recordsSaved int,
	errMsg *string,
) error {
	const q = `
		UPDATE gram_market.collector_runs
		SET status = $1, finished_at = $2, records_saved = $3, error_message = $4
		WHERE id = $5
	`
	_, err := s.pool.Exec(ctx, q, status, finishedAt.UTC(), recordsSaved, errMsg, runID)
	return err
}

func (s *PGStore) ListActiveAssets(ctx context.Context, provider string) ([]Asset, error) {
	const q = `
		SELECT id, symbol, provider, provider_asset_id
		FROM gram_market.assets
		WHERE is_active = TRUE AND provider = $1
		ORDER BY id ASC
	`
	rows, err := s.pool.Query(ctx, q, provider)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var out []Asset
	for rows.Next() {
		var a Asset
		if err := rows.Scan(&a.ID, &a.Symbol, &a.Provider, &a.ProviderAssetID); err != nil {
			return nil, err
		}
		out = append(out, a)
	}
	return out, rows.Err()
}

func (s *PGStore) UpsertMarketPrice(ctx context.Context, in MarketPriceInput) error {
	const q = `
		INSERT INTO gram_market.market_prices (
			asset_id, source, price_usd, price_idr,
			volume_24h_usd, market_cap_usd, bucket_at, fetched_at
		)
		VALUES ($1, $2, $3::numeric, $4::numeric, $5::numeric, $6::numeric, $7, $8)
		ON CONFLICT (asset_id, source, bucket_at) DO UPDATE
		SET
			price_usd      = COALESCE(EXCLUDED.price_usd, gram_market.market_prices.price_usd),
			price_idr      = COALESCE(EXCLUDED.price_idr, gram_market.market_prices.price_idr),
			volume_24h_usd = COALESCE(EXCLUDED.volume_24h_usd, gram_market.market_prices.volume_24h_usd),
			market_cap_usd = COALESCE(EXCLUDED.market_cap_usd, gram_market.market_prices.market_cap_usd),
			fetched_at     = EXCLUDED.fetched_at
	`
	_, err := s.pool.Exec(
		ctx,
		q,
		in.AssetID,
		in.Source,
		in.PriceUSD,
		in.PriceIDR,
		in.Volume24hUSD,
		in.MarketCapUSD,
		in.BucketAt.UTC(),
		in.FetchedAt.UTC(),
	)
	return err
}

func (s *PGStore) AggregateHourlyCandles(ctx context.Context, assetID int64, source string, minSamples int) (int64, error) {
	if minSamples < 1 {
		minSamples = 1
	}
	const q = `
		WITH completed_buckets AS (
			SELECT
				asset_id,
				source,
				date_trunc('hour', bucket_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS bucket_hour,
				price_usd,
				bucket_at
			FROM gram_market.market_prices
			WHERE asset_id = $1
			  AND source = $2
			  AND price_usd IS NOT NULL
			  AND bucket_at < (date_trunc('hour', NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
		),
		aggregated AS (
			SELECT
				asset_id,
				source,
				bucket_hour,
				(ARRAY_AGG(price_usd ORDER BY bucket_at ASC))[1]  AS open_usd,
				MAX(price_usd)                                   AS high_usd,
				MIN(price_usd)                                   AS low_usd,
				(ARRAY_AGG(price_usd ORDER BY bucket_at DESC))[1] AS close_usd,
				AVG(price_usd)                                   AS avg_price_usd,
				COUNT(*)::INTEGER                                AS sample_count
			FROM completed_buckets
			GROUP BY asset_id, source, bucket_hour
			HAVING COUNT(*) >= $3
		)
		INSERT INTO gram_market.hourly_candles (
			asset_id, source, candle_type, bucket_hour,
			open_usd, high_usd, low_usd, close_usd,
			avg_price_usd, sample_count, updated_at
		)
		SELECT
			asset_id, source, 'snapshot_agg', bucket_hour,
			open_usd, high_usd, low_usd, close_usd,
			avg_price_usd, sample_count, NOW()
		FROM aggregated
		ON CONFLICT (asset_id, source, candle_type, bucket_hour) DO UPDATE
		SET
			open_usd      = EXCLUDED.open_usd,
			high_usd      = EXCLUDED.high_usd,
			low_usd       = EXCLUDED.low_usd,
			close_usd     = EXCLUDED.close_usd,
			avg_price_usd = EXCLUDED.avg_price_usd,
			sample_count  = EXCLUDED.sample_count,
			updated_at    = NOW()
	`
	tag, err := s.pool.Exec(ctx, q, assetID, source, minSamples)
	if err != nil {
		return 0, err
	}
	return tag.RowsAffected(), nil
}
