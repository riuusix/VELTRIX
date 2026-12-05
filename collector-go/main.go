package main

import (
	"context"
	"flag"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
)

func main() {
	once := flag.Bool("once", false, "Jalankan satu siklus pengambilan data lalu keluar")
	aggregateOnly := flag.Bool("aggregate-only", false, "Hanya jalankan agregasi hourly_candles dari snapshot yang ada")
	flag.Parse()

	logger := slog.New(slog.NewTextHandler(os.Stdout, &slog.HandlerOptions{Level: slog.LevelInfo}))

	cfg, err := LoadConfig()
	if err != nil {
		logger.Error("konfigurasi tidak valid", "error", err.Error())
		os.Exit(1)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	store, err := NewPGStore(ctx, cfg.DatabaseURL)
	if err != nil {
		logger.Error("gagal menyiapkan koneksi database", "error", err.Error())
		os.Exit(1)
	}
	defer store.Close()

	provider := NewCoinGeckoClient(cfg.CoinGeckoBaseURL, cfg.CoinGeckoAPIKey, cfg.HTTPTimeout)
	collector := &Collector{
		Store:            store,
		Provider:         provider,
		MinHourlySamples: cfg.MinHourlySamples,
		EnableHourlyAgg:  cfg.EnableHourlyAgg,
		Logger:           logger,
	}

	if *aggregateOnly {
		total, err := collector.RunAggregateOnly(ctx)
		if err != nil {
			logger.Error("agregasi hourly_candles gagal", "error", err.Error())
			os.Exit(1)
		}
		logger.Info("agregasi hourly_candles selesai", "candles_updated", total)
		return
	}

	if *once {
		res := collector.RunOnce(ctx)
		if res.Status != "success" && res.Status != "skipped_overlap" {
			os.Exit(1)
		}
		return
	}

	collector.RunLoop(ctx, cfg.Interval)
}
