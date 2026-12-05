package main

import (
	"context"
	"fmt"
	"log/slog"
	"time"
)

const AdvisoryLockKey = "veltrix_collector_coingecko"

type PriceProvider interface {
	Source() string
	FetchPrices(ctx context.Context, providerAssetIDs []string) ([]MarketQuote, error)
}

type CollectionResult struct {
	RunID             int64
	Source            string
	Status            string
	RecordsSaved      int
	CandlesAggregated int64
	ErrorMessage      string
}

type Collector struct {
	Store            Store
	Provider         PriceProvider
	MinHourlySamples int
	EnableHourlyAgg  bool
	NowFunc          func() time.Time
	Logger           *slog.Logger
}

func TruncateToMinuteUTC(t time.Time) time.Time {
	u := t.UTC()
	return time.Date(u.Year(), u.Month(), u.Day(), u.Hour(), u.Minute(), 0, 0, time.UTC)
}

func (c *Collector) now() time.Time {
	if c.NowFunc != nil {
		return c.NowFunc().UTC()
	}
	return time.Now().UTC()
}

func (c *Collector) log() *slog.Logger {
	if c.Logger != nil {
		return c.Logger
	}
	return slog.Default()
}

// RunOnce menjalankan 1 siklus collector terproteksi advisory lock, idempoten,
// dan selalu mencatat status akhir di gram_market.collector_runs.
func (c *Collector) RunOnce(ctx context.Context) CollectionResult {
	source := c.Provider.Source()
	locked, release, err := c.Store.AcquireAdvisoryLock(ctx, AdvisoryLockKey)
	if err != nil {
		msg := truncateErr(err.Error())
		c.log().Error("gagal memperoleh advisory lock", "source", source, "error", msg)
		return CollectionResult{Source: source, Status: "failed", ErrorMessage: msg}
	}
	if !locked {
		msg := fmt.Sprintf("siklus collector '%s' dilewati karena proses lain sedang berjalan", source)
		c.log().Warn(msg)
		return CollectionResult{Source: source, Status: "skipped_overlap", ErrorMessage: msg}
	}
	defer release()

	startedAt := c.now()
	cycleStart := time.Now()
	runID, err := c.Store.StartCollectorRun(ctx, source, startedAt)
	if err != nil {
		msg := truncateErr(err.Error())
		c.log().Error("gagal mencatat awal collector_runs", "source", source, "error", msg)
		return CollectionResult{Source: source, Status: "failed", ErrorMessage: msg}
	}

	failRun := func(errMsg string, recordsSaved int) CollectionResult {
		errMsg = truncateErr(errMsg)
		finishedAt := maxTime(startedAt, c.now())
		durationMs := time.Since(cycleStart).Milliseconds()
		finishCtx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()
		_ = c.Store.FinishCollectorRun(finishCtx, runID, "failed", finishedAt, recordsSaved, &errMsg)
		c.log().Error(
			"collector run gagal",
			"run_id", runID,
			"source", source,
			"records_saved", recordsSaved,
			"duration_ms", durationMs,
			"error", errMsg,
		)
		return CollectionResult{
			RunID:        runID,
			Source:       source,
			Status:       "failed",
			RecordsSaved: recordsSaved,
			ErrorMessage: errMsg,
		}
	}

	assets, err := c.Store.ListActiveAssets(ctx, source)
	if err != nil {
		return failRun(err.Error(), 0)
	}
	if len(assets) == 0 {
		return failRun(fmt.Sprintf("tidak ada aset aktif untuk provider '%s'", source), 0)
	}

	assetByProviderID := make(map[string]Asset, len(assets))
	providerIDs := make([]string, 0, len(assets))
	for _, a := range assets {
		assetByProviderID[a.ProviderAssetID] = a
		providerIDs = append(providerIDs, a.ProviderAssetID)
	}

	quotes, err := c.Provider.FetchPrices(ctx, providerIDs)
	if err != nil {
		return failRun(err.Error(), 0)
	}

	saved := 0
	for _, q := range quotes {
		asset, ok := assetByProviderID[q.ProviderAssetID]
		if !ok {
			continue
		}
		obs := q.FetchedAt
		if q.ObservedAt != nil {
			obs = *q.ObservedAt
		}
		err := c.Store.UpsertMarketPrice(ctx, MarketPriceInput{
			AssetID:      asset.ID,
			Source:       source,
			PriceUSD:     q.PriceUSD,
			PriceIDR:     q.PriceIDR,
			Volume24hUSD: q.Volume24hUSD,
			MarketCapUSD: q.MarketCapUSD,
			BucketAt:     TruncateToMinuteUTC(obs),
			FetchedAt:    q.FetchedAt.UTC(),
		})
		if err != nil {
			return failRun(err.Error(), saved)
		}
		saved++
	}

	var aggCount int64
	if c.EnableHourlyAgg {
		minSamples := c.MinHourlySamples
		if minSamples < 1 {
			minSamples = 2
		}
		for _, a := range assets {
			n, err := c.Store.AggregateHourlyCandles(ctx, a.ID, source, minSamples)
			if err != nil {
				return failRun(fmt.Sprintf("agregasi hourly_candles gagal: %v", err), saved)
			}
			aggCount += n
		}
	}

	finishedAt := maxTime(startedAt, c.now())
	durationMs := time.Since(cycleStart).Milliseconds()
	if err := c.Store.FinishCollectorRun(ctx, runID, "success", finishedAt, saved, nil); err != nil {
		msg := truncateErr(err.Error())
		c.log().Error(
			"gagal mencatat status sukses collector_runs",
			"run_id", runID,
			"records_saved", saved,
			"duration_ms", durationMs,
			"error", msg,
		)
		return CollectionResult{
			RunID:             runID,
			Source:            source,
			Status:            "failed",
			RecordsSaved:      saved,
			CandlesAggregated: aggCount,
			ErrorMessage:      msg,
		}
	}

	c.log().Info(
		"collector run sukses",
		"run_id", runID,
		"source", source,
		"records_saved", saved,
		"candles_aggregated", aggCount,
		"duration_ms", durationMs,
	)
	return CollectionResult{
		RunID:             runID,
		Source:            source,
		Status:            "success",
		RecordsSaved:      saved,
		CandlesAggregated: aggCount,
	}
}

func (c *Collector) RunAggregateOnly(ctx context.Context) (int64, error) {
	source := c.Provider.Source()
	assets, err := c.Store.ListActiveAssets(ctx, source)
	if err != nil {
		return 0, err
	}
	minSamples := c.MinHourlySamples
	if minSamples < 1 {
		minSamples = 2
	}
	var total int64
	for _, a := range assets {
		n, err := c.Store.AggregateHourlyCandles(ctx, a.ID, source, minSamples)
		if err != nil {
			return total, err
		}
		total += n
	}
	return total, nil
}

func (c *Collector) RunLoop(ctx context.Context, interval time.Duration) {
	c.log().Info("memulai VELTRIX Go collector", "source", c.Provider.Source(), "interval", interval.String())
	for {
		if ctx.Err() != nil {
			break
		}
		cycleStart := time.Now()
		c.RunOnce(ctx)

		wait := interval - time.Since(cycleStart)
		if wait < time.Second {
			wait = time.Second
		}
		timer := time.NewTimer(wait)
		select {
		case <-ctx.Done():
			timer.Stop()
			c.log().Info("VELTRIX Go collector berhenti dengan bersih (graceful shutdown)")
			return
		case <-timer.C:
		}
	}
	c.log().Info("VELTRIX Go collector berhenti dengan bersih (graceful shutdown)")
}

func maxTime(a, b time.Time) time.Time {
	if b.Before(a) {
		return a
	}
	return b
}

func truncateErr(s string) string {
	if len(s) > 1000 {
		return s[:1000]
	}
	return s
}
