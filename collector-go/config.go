package main

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

type Config struct {
	DatabaseURL        string
	CoinGeckoBaseURL   string
	CoinGeckoAPIKey    string
	Interval           time.Duration
	HTTPTimeout        time.Duration
	MinHourlySamples   int
	EnableHourlyAgg    bool
}

// LoadConfig membaca konfigurasi dari OS environment dengan fallback opsional
// ke .env lokal atau ../backend/.env (OS env selalu memiliki prioritas lebih tinggi).
func LoadConfig(envPaths ...string) (Config, error) {
	fileVals := map[string]string{}
	if len(envPaths) == 0 {
		envPaths = []string{
			".env",
			filepath.Join("..", "backend", ".env"),
			filepath.Join("backend", ".env"),
		}
	}
	for _, p := range envPaths {
		if m, err := parseDotEnvFile(p); err == nil {
			for k, v := range m {
				if _, exists := fileVals[k]; !exists {
					fileVals[k] = v
				}
			}
		}
	}

	get := func(key, fallback string) string {
		if v := strings.TrimSpace(os.Getenv(key)); v != "" {
			return v
		}
		if v := strings.TrimSpace(fileVals[key]); v != "" {
			return v
		}
		return fallback
	}

	dbURL := get("DATABASE_URL", "")
	if dbURL == "" {
		return Config{}, errors.New("DATABASE_URL belum dikonfigurasi")
	}

	intervalStr := get("COLLECTOR_INTERVAL_SECONDS", "60")
	intervalSec, err := strconv.Atoi(intervalStr)
	if err != nil || intervalSec < 10 {
		return Config{}, fmt.Errorf("COLLECTOR_INTERVAL_SECONDS harus bilangan bulat >= 10 (diterima: %q)", intervalStr)
	}

	timeoutStr := get("HTTP_TIMEOUT_SECONDS", "15")
	timeoutSec, err := strconv.ParseFloat(timeoutStr, 64)
	if err != nil || timeoutSec <= 0 {
		return Config{}, fmt.Errorf("HTTP_TIMEOUT_SECONDS harus > 0 (diterima: %q)", timeoutStr)
	}

	baseURL := strings.TrimRight(get("COINGECKO_BASE_URL", "https://api.coingecko.com/api/v3"), "/")

	return Config{
		DatabaseURL:      dbURL,
		CoinGeckoBaseURL: baseURL,
		CoinGeckoAPIKey:  get("COINGECKO_API_KEY", ""),
		Interval:         time.Duration(intervalSec) * time.Second,
		HTTPTimeout:      time.Duration(timeoutSec * float64(time.Second)),
		MinHourlySamples: 2,
		EnableHourlyAgg:  true,
	}, nil
}

func parseDotEnvFile(path string) (map[string]string, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()

	out := map[string]string{}
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		idx := strings.IndexByte(line, '=')
		if idx <= 0 {
			continue
		}
		k := strings.TrimSpace(line[:idx])
		v := strings.TrimSpace(line[idx+1:])
		v = strings.Trim(v, `"'`)
		if k != "" {
			out[k] = v
		}
	}
	return out, sc.Err()
}
