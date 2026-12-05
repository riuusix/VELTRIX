package main

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"
)

func TestLoadConfigValidationAndDotEnvFallback(t *testing.T) {
	t.Setenv("DATABASE_URL", "")
	t.Setenv("COLLECTOR_INTERVAL_SECONDS", "")
	t.Setenv("HTTP_TIMEOUT_SECONDS", "")

	tmp := t.TempDir()
	envFile := filepath.Join(tmp, ".env")
	if err := os.WriteFile(envFile, []byte("DATABASE_URL=postgres://user:pass@localhost:5432/db\nCOLLECTOR_INTERVAL_SECONDS=60\nHTTP_TIMEOUT_SECONDS=12\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	cfg, err := LoadConfig(envFile)
	if err != nil {
		t.Fatalf("expected valid config, got %v", err)
	}
	if cfg.Interval != 60*time.Second {
		t.Fatalf("expected 60s interval, got %v", cfg.Interval)
	}
	if cfg.HTTPTimeout != 12*time.Second {
		t.Fatalf("expected 12s timeout, got %v", cfg.HTTPTimeout)
	}

	// Interval < 10 harus ditolak
	t.Setenv("COLLECTOR_INTERVAL_SECONDS", "5")
	if _, err := LoadConfig(envFile); err == nil {
		t.Fatal("expected error for interval < 10")
	}

	// Timeout <= 0 harus ditolak
	t.Setenv("COLLECTOR_INTERVAL_SECONDS", "60")
	t.Setenv("HTTP_TIMEOUT_SECONDS", "0")
	if _, err := LoadConfig(envFile); err == nil {
		t.Fatal("expected error for timeout <= 0")
	}

	// DATABASE_URL kosong tanpa fallback harus ditolak
	t.Setenv("HTTP_TIMEOUT_SECONDS", "15")
	if _, err := LoadConfig(filepath.Join(tmp, "missing.env")); err == nil {
		t.Fatal("expected error for missing DATABASE_URL")
	}
}

func TestParseSimplePricePayloadValidNullAndInvalid(t *testing.T) {
	fetchedAt := time.Date(2026, 12, 5, 10, 0, 15, 0, time.UTC)

	validJSON := []byte(`{
		"the-open-network": {
			"usd": 0.988752,
			"idr": 18165.8,
			"usd_24h_vol": 62465979.516,
			"usd_market_cap": 2870999378.6525,
			"last_updated_at": 1796154480
		}
	}`)
	quotes, err := ParseSimplePricePayload(validJSON, []string{"the-open-network"}, fetchedAt)
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if len(quotes) != 1 {
		t.Fatalf("expected 1 quote, got %d", len(quotes))
	}
	q := quotes[0]
	if q.PriceUSD == nil || *q.PriceUSD != "0.988752" {
		t.Fatalf("unexpected price_usd: %v", q.PriceUSD)
	}
	if q.PriceIDR == nil || *q.PriceIDR != "18165.8" {
		t.Fatalf("unexpected price_idr: %v", q.PriceIDR)
	}
	if q.ObservedAt == nil || q.ObservedAt.Unix() != 1796154480 {
		t.Fatalf("unexpected observed_at: %v", q.ObservedAt)
	}

	// Null optional fields tetap dipertahankan sebagai nil
	nullOptional := []byte(`{"the-open-network":{"usd":1.25,"idr":null,"usd_24h_vol":null,"usd_market_cap":null,"last_updated_at":null}}`)
	quotes, err = ParseSimplePricePayload(nullOptional, []string{"the-open-network"}, fetchedAt)
	if err != nil || len(quotes) != 1 {
		t.Fatalf("expected 1 quote with nil optional metrics, got len=%d err=%v", len(quotes), err)
	}
	if quotes[0].PriceIDR != nil || quotes[0].Volume24hUSD != nil || quotes[0].MarketCapUSD != nil || quotes[0].ObservedAt != nil {
		t.Fatal("expected nil optional fields")
	}

	// Nilai negatif, boolean, invalid JSON, non-object JSON harus ditolak
	badCases := [][]byte{
		[]byte(`{"the-open-network":{"usd":-1.5}}`),
		[]byte(`{"the-open-network":{"usd":true}}`),
		[]byte(`{"the-open-network":{"usd":"1.23"}}`),
		[]byte(`not-json`),
		[]byte(`[1,2,3]`),
	}
	for i, raw := range badCases {
		if _, err := ParseSimplePricePayload(raw, []string{"the-open-network"}, fetchedAt); err == nil {
			t.Fatalf("badCase[%d] expected error, got nil", i)
		}
	}
}

func TestCoinGeckoHTTP429NoRetryHTTP500RetryAndTimeout(t *testing.T) {
	// 1. HTTP 429: tidak boleh retry (hanya 1 request)
	var calls429 atomic.Int32
	srv429 := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls429.Add(1)
		w.WriteHeader(http.StatusTooManyRequests)
	}))
	defer srv429.Close()

	client := NewCoinGeckoClient(srv429.URL, "", 2*time.Second)
	var sleeps []time.Duration
	client.SleepFunc = func(_ context.Context, d time.Duration) error {
		sleeps = append(sleeps, d)
		return nil
	}
	if _, err := client.FetchPrices(context.Background(), []string{"the-open-network"}); err == nil {
		t.Fatal("expected error on HTTP 429")
	}
	if calls429.Load() != 1 {
		t.Fatalf("expected 1 call on HTTP 429 (no retry), got %d", calls429.Load())
	}
	if len(sleeps) != 0 {
		t.Fatalf("expected 0 sleeps on HTTP 429, got %v", sleeps)
	}

	// 2. HTTP 500 dua kali lalu 200 OK -> harus retry 2x dengan backoff 1.5s & 3s
	var calls500 atomic.Int32
	srv500 := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := calls500.Add(1)
		if n <= 2 {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(`{"the-open-network":{"usd":1.05,"last_updated_at":1796154480}}`))
	}))
	defer srv500.Close()

	client500 := NewCoinGeckoClient(srv500.URL, "", 2*time.Second)
	sleeps = nil
	client500.SleepFunc = func(_ context.Context, d time.Duration) error {
		sleeps = append(sleeps, d)
		return nil
	}
	quotes, err := client500.FetchPrices(context.Background(), []string{"the-open-network"})
	if err != nil || len(quotes) != 1 {
		t.Fatalf("expected success after 2 retries, got len=%d err=%v", len(quotes), err)
	}
	if calls500.Load() != 3 {
		t.Fatalf("expected 3 total calls, got %d", calls500.Load())
	}
	if len(sleeps) != 2 || sleeps[0] != 1500*time.Millisecond || sleeps[1] != 3000*time.Millisecond {
		t.Fatalf("expected [1.5s 3s] backoff, got %v", sleeps)
	}

	// 3. Network timeout
	srvSlow := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(200 * time.Millisecond)
		w.WriteHeader(http.StatusOK)
	}))
	defer srvSlow.Close()

	clientTimeout := NewCoinGeckoClient(srvSlow.URL, "", 40*time.Millisecond)
	clientTimeout.MaxRetries = 0
	if _, err := clientTimeout.FetchPrices(context.Background(), []string{"the-open-network"}); err == nil {
		t.Fatal("expected timeout error")
	}
}

func TestTruncateToMinuteUTC(t *testing.T) {
	wib := time.FixedZone("WIB", 7*3600)
	in := time.Date(2026, 12, 5, 17, 15, 49, 123456789, wib)
	got := TruncateToMinuteUTC(in)
	want := time.Date(2026, 12, 5, 10, 15, 0, 0, time.UTC)
	if !got.Equal(want) {
		t.Fatalf("got %v, want %v", got, want)
	}
}

type fakeRun struct {
	id           int64
	status       string
	recordsSaved int
	errMsg       *string
}

type fakeStore struct {
	lockAvailable      bool
	lockHeld           bool
	lockHeldOnUpsert   bool
	lockReleased       bool
	assets             []Asset
	runs               []fakeRun
	pricesByKey        map[string]MarketPriceInput
	aggCalls           int
	upsertErr          error
	aggErr             error
	finishErr          error
}

func newFakeStore(lockAvailable bool) *fakeStore {
	return &fakeStore{
		lockAvailable: lockAvailable,
		assets: []Asset{{
			ID:              1,
			Symbol:          "GRAM",
			Provider:        "coingecko",
			ProviderAssetID: "the-open-network",
		}},
		pricesByKey: map[string]MarketPriceInput{},
	}
}

func (f *fakeStore) AcquireAdvisoryLock(_ context.Context, _ string) (bool, func(), error) {
	if !f.lockAvailable {
		return false, func() {}, nil
	}
	f.lockHeld = true
	return true, func() {
		f.lockHeld = false
		f.lockReleased = true
	}, nil
}

func (f *fakeStore) StartCollectorRun(_ context.Context, _ string, _ time.Time) (int64, error) {
	id := int64(len(f.runs) + 1)
	f.runs = append(f.runs, fakeRun{id: id, status: "running"})
	return id, nil
}

func (f *fakeStore) FinishCollectorRun(_ context.Context, runID int64, status string, _ time.Time, recordsSaved int, errMsg *string) error {
	if f.finishErr != nil {
		return f.finishErr
	}
	f.runs[runID-1].status = status
	f.runs[runID-1].recordsSaved = recordsSaved
	f.runs[runID-1].errMsg = errMsg
	return nil
}

func (f *fakeStore) ListActiveAssets(_ context.Context, _ string) ([]Asset, error) {
	return f.assets, nil
}

func (f *fakeStore) UpsertMarketPrice(_ context.Context, in MarketPriceInput) error {
	f.lockHeldOnUpsert = f.lockHeld
	if f.upsertErr != nil {
		return f.upsertErr
	}
	key := in.Source + ":" + in.BucketAt.Format(time.RFC3339)
	f.pricesByKey[key] = in
	return nil
}

func (f *fakeStore) AggregateHourlyCandles(_ context.Context, _ int64, _ string, _ int) (int64, error) {
	f.aggCalls++
	if f.aggErr != nil {
		return 0, f.aggErr
	}
	return 1, nil
}

type stubProvider struct {
	quotes []MarketQuote
	err    error
	calls  int
}

func (p *stubProvider) Source() string { return "coingecko" }
func (p *stubProvider) FetchPrices(_ context.Context, _ []string) ([]MarketQuote, error) {
	p.calls++
	if p.err != nil {
		return nil, p.err
	}
	return p.quotes, nil
}

func TestCollectorAdvisoryLockIdempotentUpsertRollbackAndShutdown(t *testing.T) {
	usd := "0.99"
	obs := time.Date(2026, 12, 5, 10, 14, 52, 0, time.UTC)
	fetched := time.Date(2026, 12, 5, 10, 15, 2, 0, time.UTC)
	prov := &stubProvider{
		quotes: []MarketQuote{{
			Provider:        "coingecko",
			ProviderAssetID: "the-open-network",
			PriceUSD:        &usd,
			ObservedAt:      &obs,
			FetchedAt:       fetched,
		}},
	}

	// 1. Advisory lock contention -> skipped_overlap, 0 provider calls, 0 runs
	busy := newFakeStore(false)
	cBusy := &Collector{Store: busy, Provider: prov, EnableHourlyAgg: true}
	res := cBusy.RunOnce(context.Background())
	if res.Status != "skipped_overlap" || prov.calls != 0 || len(busy.runs) != 0 {
		t.Fatalf("expected skipped_overlap with 0 calls, got %+v calls=%d runs=%d", res, prov.calls, len(busy.runs))
	}

	// 2. Sukses + idempotent upsert (2x pada bucket yang sama tetap 1 baris)
	store := newFakeStore(true)
	c := &Collector{Store: store, Provider: prov, EnableHourlyAgg: true, MinHourlySamples: 2}
	r1 := c.RunOnce(context.Background())
	r2 := c.RunOnce(context.Background())
	if r1.Status != "success" || r2.Status != "success" {
		t.Fatalf("expected both runs success, got %+v %+v", r1, r2)
	}
	if !store.lockHeldOnUpsert || store.lockHeld || !store.lockReleased {
		t.Fatal("lock lifecycle mismatch: must be held during upsert and released after")
	}
	if len(store.pricesByKey) != 1 {
		t.Fatalf("expected idempotent 1 bucket entry, got %d", len(store.pricesByKey))
	}

	// 3. Rollback / pelepasan lock tetap terjadi saat provider atau DB gagal
	errStore := newFakeStore(true)
	errStore.upsertErr = errors.New("db write error")
	cErr := &Collector{Store: errStore, Provider: prov, EnableHourlyAgg: true}
	rFail := cErr.RunOnce(context.Background())
	if rFail.Status != "failed" || errStore.lockHeld || !errStore.lockReleased {
		t.Fatalf("expected failed run with released lock, got %+v held=%v released=%v", rFail, errStore.lockHeld, errStore.lockReleased)
	}
	if len(errStore.runs) != 1 || errStore.runs[0].status != "failed" {
		t.Fatalf("expected failed status recorded in collector_runs, got %+v", errStore.runs)
	}

	// 4. Graceful shutdown saat context sudah dibatalkan
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	callsBefore := prov.calls
	c.RunLoop(ctx, 60*time.Second)
	if prov.calls != callsBefore {
		t.Fatal("RunLoop should not execute after cancelled context")
	}
}

func TestCollectorPartialFailureRecordsSavedAccuracy(t *testing.T) {
	usd := "0.72"
	obs := time.Date(2026, 12, 5, 11, 0, 12, 0, time.UTC)
	fetched := time.Date(2026, 12, 5, 11, 0, 15, 0, time.UTC)
	prov := &stubProvider{
		quotes: []MarketQuote{{
			Provider:        "coingecko",
			ProviderAssetID: "the-open-network",
			PriceUSD:        &usd,
			ObservedAt:      &obs,
			FetchedAt:       fetched,
		}},
	}

	// 1. Upsert sukses + agregasi sukses -> status=success, records_saved=1
	okStore := newFakeStore(true)
	rOK := (&Collector{Store: okStore, Provider: prov, EnableHourlyAgg: true}).RunOnce(context.Background())
	if rOK.Status != "success" || rOK.RecordsSaved != 1 || okStore.runs[0].recordsSaved != 1 {
		t.Fatalf("case 1 failed: res=%+v run=%+v", rOK, okStore.runs[0])
	}

	// 2. Upsert gagal -> status=failed, records_saved=0
	upFail := newFakeStore(true)
	upFail.upsertErr = errors.New("upsert failed")
	rUpFail := (&Collector{Store: upFail, Provider: prov, EnableHourlyAgg: true}).RunOnce(context.Background())
	if rUpFail.Status != "failed" || rUpFail.RecordsSaved != 0 || upFail.runs[0].recordsSaved != 0 {
		t.Fatalf("case 2 failed: res=%+v run=%+v", rUpFail, upFail.runs[0])
	}

	// 3. Upsert sukses + agregasi gagal -> status=failed, records_saved=1 (akurat!)
	aggFail := newFakeStore(true)
	aggFail.aggErr = errors.New("aggregation timeout")
	rAggFail := (&Collector{Store: aggFail, Provider: prov, EnableHourlyAgg: true}).RunOnce(context.Background())
	if rAggFail.Status != "failed" || rAggFail.RecordsSaved != 1 {
		t.Fatalf("case 3 result mismatch: %+v", rAggFail)
	}
	if aggFail.runs[0].status != "failed" || aggFail.runs[0].recordsSaved != 1 || aggFail.runs[0].errMsg == nil {
		t.Fatalf("case 3 collector_runs mismatch: %+v", aggFail.runs[0])
	}

	// 4. Kegagalan saat update final collector_runs -> status=failed, records_saved=1
	finFail := newFakeStore(true)
	finFail.finishErr = errors.New("db disconnect on finish")
	rFinFail := (&Collector{Store: finFail, Provider: prov, EnableHourlyAgg: true}).RunOnce(context.Background())
	if rFinFail.Status != "failed" || rFinFail.RecordsSaved != 1 {
		t.Fatalf("case 4 mismatch: %+v", rFinFail)
	}
}
