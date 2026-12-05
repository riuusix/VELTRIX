package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"
)

type MarketQuote struct {
	Provider        string
	ProviderAssetID string
	PriceUSD        *string
	PriceIDR        *string
	Volume24hUSD    *string
	MarketCapUSD    *string
	ObservedAt      *time.Time
	FetchedAt       time.Time
}

type RateLimitError struct {
	Message string
}

func (e *RateLimitError) Error() string { return e.Message }

type CoinGeckoClient struct {
	BaseURL        string
	APIKey         string
	HTTPClient     *http.Client
	MaxRetries     int
	BackoffBase    time.Duration
	SleepFunc      func(ctx context.Context, d time.Duration) error
	NowFunc        func() time.Time
}

func NewCoinGeckoClient(baseURL, apiKey string, timeout time.Duration) *CoinGeckoClient {
	return &CoinGeckoClient{
		BaseURL:     strings.TrimRight(baseURL, "/"),
		APIKey:      apiKey,
		HTTPClient:  &http.Client{Timeout: timeout},
		MaxRetries:  2,
		BackoffBase: 1500 * time.Millisecond,
		SleepFunc:   sleepWithContext,
		NowFunc:     func() time.Time { return time.Now().UTC() },
	}
}

func (c *CoinGeckoClient) Source() string { return "coingecko" }

func sleepWithContext(ctx context.Context, d time.Duration) error {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}

// FetchPrices mengambil harga batch dengan maksimal 2 retry (1.5s, 3s) untuk error sementara,
// dan tidak pernah me-retry HTTP 429.
func (c *CoinGeckoClient) FetchPrices(ctx context.Context, providerAssetIDs []string) ([]MarketQuote, error) {
	uniqueIDs := dedupeNonEmpty(providerAssetIDs)
	if len(uniqueIDs) == 0 {
		return nil, nil
	}

	attempt := 0
	for {
		quotes, err := c.fetchOnce(ctx, uniqueIDs)
		if err == nil {
			return quotes, nil
		}

		var rlErr *RateLimitError
		if errors.As(err, &rlErr) || errors.Is(err, context.Canceled) || attempt >= c.MaxRetries {
			return nil, err
		}

		attempt++
		delay := c.BackoffBase * time.Duration(1<<(attempt-1))
		if sleepErr := c.SleepFunc(ctx, delay); sleepErr != nil {
			return nil, sleepErr
		}
	}
}

func (c *CoinGeckoClient) fetchOnce(ctx context.Context, uniqueIDs []string) ([]MarketQuote, error) {
	params := url.Values{}
	params.Set("ids", strings.Join(uniqueIDs, ","))
	params.Set("vs_currencies", "usd,idr")
	params.Set("include_market_cap", "true")
	params.Set("include_24hr_vol", "true")
	params.Set("include_last_updated_at", "true")

	endpoint := c.BaseURL + "/simple/price?" + params.Encode()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint, nil)
	if err != nil {
		return nil, fmt.Errorf("gagal membuat request CoinGecko: %w", err)
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", "VELTRIX-Collector-Go/0.5")
	if c.APIKey != "" {
		req.Header.Set("x-cg-demo-api-key", c.APIKey)
	}

	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return nil, fmt.Errorf("kegagalan jaringan/timeout ke CoinGecko: %w", err)
	}
	defer resp.Body.Close()

	if resp.StatusCode == http.StatusTooManyRequests {
		return nil, &RateLimitError{Message: "CoinGecko rate limit tercapai (HTTP 429)"}
	}
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("CoinGecko mengembalikan HTTP %d", resp.StatusCode)
	}

	body, err := io.ReadAll(io.LimitReader(resp.Body, 2<<20))
	if err != nil {
		return nil, fmt.Errorf("gagal membaca body respons CoinGecko: %w", err)
	}

	now := time.Now().UTC()
	if c.NowFunc != nil {
		now = c.NowFunc().UTC()
	}
	quotes, err := ParseSimplePricePayload(body, uniqueIDs, now)
	if err != nil {
		return nil, err
	}
	if len(quotes) == 0 {
		return nil, fmt.Errorf("CoinGecko tidak mengembalikan data harga valid untuk: %s", strings.Join(uniqueIDs, ", "))
	}
	return quotes, nil
}

// ParseSimplePricePayload memvalidasi JSON CoinGecko secara ketat menggunakan json.Number
// agar tidak kehilangan presisi angka dan menolak boolean/negatif/NaN/Inf.
func ParseSimplePricePayload(raw []byte, providerAssetIDs []string, fetchedAt time.Time) ([]MarketQuote, error) {
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()

	var root any
	if err := dec.Decode(&root); err != nil {
		return nil, fmt.Errorf("respons CoinGecko bukan JSON valid: %w", err)
	}
	payload, ok := root.(map[string]any)
	if !ok {
		return nil, errors.New("respons CoinGecko bukan JSON object")
	}

	var quotes []MarketQuote
	for _, assetID := range providerAssetIDs {
		entryRaw, exists := payload[assetID]
		if !exists || entryRaw == nil {
			continue
		}
		entry, ok := entryRaw.(map[string]any)
		if !ok {
			continue
		}

		priceUSD, err := parseNonNegNumericString(entry["usd"], "usd")
		if err != nil {
			return nil, err
		}
		priceIDR, err := parseNonNegNumericString(entry["idr"], "idr")
		if err != nil {
			return nil, err
		}
		if priceUSD == nil && priceIDR == nil {
			continue
		}

		vol24h, err := parseNonNegNumericString(entry["usd_24h_vol"], "usd_24h_vol")
		if err != nil {
			return nil, err
		}
		mcap, err := parseNonNegNumericString(entry["usd_market_cap"], "usd_market_cap")
		if err != nil {
			return nil, err
		}
		observedAt, err := parseUnixTimestampUTC(entry["last_updated_at"])
		if err != nil {
			return nil, err
		}

		quotes = append(quotes, MarketQuote{
			Provider:        "coingecko",
			ProviderAssetID: assetID,
			PriceUSD:        priceUSD,
			PriceIDR:        priceIDR,
			Volume24hUSD:    vol24h,
			MarketCapUSD:    mcap,
			ObservedAt:      observedAt,
			FetchedAt:       fetchedAt.UTC(),
		})
	}
	return quotes, nil
}

func parseNonNegNumericString(val any, field string) (*string, error) {
	if val == nil {
		return nil, nil
	}
	switch v := val.(type) {
	case bool:
		return nil, fmt.Errorf("nilai boolean tidak valid untuk %s", field)
	case json.Number:
		s := strings.TrimSpace(v.String())
		f, err := strconv.ParseFloat(s, 64)
		if err != nil || math.IsNaN(f) || math.IsInf(f, 0) || f < 0 {
			return nil, fmt.Errorf("nilai %s tidak valid atau negatif: %q", field, s)
		}
		return &s, nil
	default:
		return nil, fmt.Errorf("tipe tidak valid untuk %s: %T", field, val)
	}
}

func parseUnixTimestampUTC(val any) (*time.Time, error) {
	if val == nil {
		return nil, nil
	}
	switch v := val.(type) {
	case bool:
		return nil, errors.New("timestamp last_updated_at boolean tidak valid")
	case json.Number:
		f, err := strconv.ParseFloat(v.String(), 64)
		if err != nil || math.IsNaN(f) || math.IsInf(f, 0) {
			return nil, fmt.Errorf("timestamp last_updated_at tidak valid: %q", v.String())
		}
		if f <= 0 {
			return nil, nil
		}
		sec, frac := math.Modf(f)
		t := time.Unix(int64(sec), int64(frac*1e9)).UTC()
		return &t, nil
	default:
		return nil, fmt.Errorf("tipe timestamp last_updated_at tidak valid: %T", val)
	}
}

func dedupeNonEmpty(ids []string) []string {
	seen := make(map[string]struct{}, len(ids))
	out := make([]string, 0, len(ids))
	for _, raw := range ids {
		id := strings.TrimSpace(raw)
		if id == "" {
			continue
		}
		if _, ok := seen[id]; ok {
			continue
		}
		seen[id] = struct{}{}
		out = append(out, id)
	}
	return out
}
