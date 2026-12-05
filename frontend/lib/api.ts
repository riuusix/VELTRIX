export interface HealthResponse {
  status: "ok" | "degraded";
  database: "connected" | "not_configured";
  app: string;
}

export interface Asset {
  id: number;
  symbol: string;
  name: string;
  network: string | null;
  contract_address: string | null;
  provider: string;
  provider_asset_id: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AssetsResponse {
  items: Asset[];
  count: number;
}

export interface MarketPriceRecord {
  id: number;
  asset_id: number;
  symbol?: string;
  name?: string;
  network?: string | null;
  source: string;
  price_usd: string | null;
  price_idr: string | null;
  volume_24h_usd: string | null;
  market_cap_usd: string | null;
  bucket_at: string;
  fetched_at: string;
}

export interface LatestPriceResponse {
  asset: Asset;
  available: boolean;
  data: MarketPriceRecord | null;
  message?: string;
}

export interface PriceHistoryResponse {
  asset: Asset;
  available: boolean;
  count: number;
  items: MarketPriceRecord[];
}

export interface CollectorRun {
  id: number;
  source: string;
  started_at: string;
  finished_at: string | null;
  status: "running" | "success" | "failed";
  records_saved: number;
  error_message: string | null;
}

export interface CollectorStatusResponse {
  available: boolean;
  latest_run: CollectorRun | null;
  recent_runs: CollectorRun[];
}

export interface IndicatorEntry<T = number> {
  status: "ok" | "insufficient_data";
  value: T | null;
  required_samples: number;
  available_samples: number;
}

export interface MacdValue {
  macd_line: number;
  signal_line: number;
  histogram: number;
}

export interface AnalysisSummaryResponse {
  asset: Asset;
  status: "ok" | "insufficient_data" | "unavailable";
  data_basis: string;
  source: string | null;
  sample_count: number;
  earliest_bucket_at: string | null;
  latest_bucket_at: string | null;
  analyzed_at: string;
  market_condition?: {
    status: "ok" | "insufficient_data";
    classification:
      | "Bullish"
      | "Bearish"
      | "Sideways"
      | "High Volatility"
      | "Low Volatility"
      | "Insufficient Data";
    basis: string;
  };
  indicators: {
    sma: Record<"7" | "20" | "50", IndicatorEntry<number>>;
    ema: Record<"7" | "20" | "50", IndicatorEntry<number>>;
    rsi_14: IndicatorEntry<number>;
    macd_12_26_9: IndicatorEntry<MacdValue>;
  };
  trend: {
    status: "ok" | "insufficient_data";
    classification: "Bullish" | "Bearish" | "Sideways" | "Insufficient Data";
    ema_spread_pct: number | null;
    required_samples: number;
    available_samples: number;
    basis: string;
  };
  volatility: {
    status: "ok" | "insufficient_data";
    level: "Low" | "Moderate" | "High" | "Insufficient Data";
    period_volatility_pct: number | null;
    price_range_pct: number | null;
    window_samples: number;
    required_samples: number;
    available_samples: number;
    basis: string;
  };
  momentum: {
    status: "ok" | "insufficient_data";
    classification: "Positive" | "Negative" | "Neutral" | "Insufficient Data";
    rsi_14: number | null;
    macd_histogram: number | null;
    required_samples: number;
    available_samples: number;
    basis: string;
  };
  summary: string;
}

export interface CurrencyRateResponse {
  base: string;
  quote: string;
  rate: string | null;
  source: string;
  status: "fresh" | "stale" | "unavailable";
  last_updated: string | null;
  fetched_at: string | null;
  cache: {
    hit: boolean;
    ttl_seconds: number;
    age_seconds: number | null;
  };
  error: string | null;
}

export interface HorizonPrediction {
  horizon: string;
  horizon_label: string;
  status: "ok" | "model_unavailable" | "insufficient_data";
  qualification_status?: "qualified" | "not_qualified";
  estimated_price_usd: number | null;
  reference_price_usd: number | null;
  model_name: string | null;
  model_version: string | null;
  trained_at?: string | null;
  predicted_at: string | null;
  target_at: string | null;
  uncertainty_enabled?: boolean;
  validation_rmse_usd: number | null;
  evaluation_metrics: {
    mae?: number;
    rmse?: number;
    smape_pct?: number;
    beats_baseline?: boolean;
  } | null;
  baseline_comparison?: {
    beats_baseline?: boolean | null;
    baseline_rmse?: number | null;
    selected_rmse?: number | null;
  } | null;
  data_coverage?: {
    available_samples: number;
    span_hours: number;
    min_span_hours: number;
  };
  limitations?: string;
  available_samples: number;
  required_samples_for_training?: number;
  required_samples_for_features?: number;
  reason: string | null;
}

export interface PredictionsLatestResponse {
  asset: Asset;
  status: "ok" | "model_unavailable" | "insufficient_data";
  base_currency: "USD";
  data_basis: string;
  disclaimer: string;
  generated_at: string;
  horizons: HorizonPrediction[];
}

export interface DataQualityResponse {
  asset: Asset;
  status: "healthy" | "degraded" | "insufficient_data" | "unavailable";
  data_basis: string;
  checked_at: string;
  snapshots: {
    total_rows: number;
    valid_usd_count: number;
    invalid_price_count: number;
    duplicate_count: number;
    earliest_bucket_at: string | null;
    latest_bucket_at: string | null;
    span_hours: number;
    expected_interval_seconds: number;
    gap_threshold_seconds: number;
    gap_count: number;
    largest_gap_seconds: number | null;
  };
  hourly_aggregation: {
    candle_type: string;
    status: "available" | "no_completed_hours_yet";
    total_candles: number;
    total_aggregated_samples: number;
    earliest_hour: string | null;
    latest_hour: string | null;
  };
  collector: {
    runs_evaluated: number;
    success_count: number;
    provider_error_count: number;
    success_rate_pct: number | null;
    last_successful_collection: string | null;
  };
}

export interface HorizonReadiness {
  horizon: string;
  horizon_label: string;
  readiness_status: "trained" | "ready_for_training" | "insufficient_data";
  sample_count: number;
  span_hours: number;
  missing_intervals: number;
  feature_ready: boolean;
  required_feature_warmup: number;
  aligned_target_count: number;
  required_aligned_samples: number;
  model_trained: boolean;
  model_name: string | null;
  model_version: string | null;
}

export interface MlReadinessResponse {
  asset: Asset;
  status: "trained" | "ready_for_training" | "insufficient_data";
  data_basis: string;
  checked_at: string;
  sample_count: number;
  span_hours: number;
  missing_intervals: number;
  horizons: HorizonReadiness[];
}

export interface DashboardSnapshot {
  health: HealthResponse | null;
  assets: AssetsResponse | null;
  latest: LatestPriceResponse | null;
  history: PriceHistoryResponse | null;
  collector: CollectorStatusResponse | null;
  analysis: AnalysisSummaryResponse | null;
  currency: CurrencyRateResponse | null;
  predictions: PredictionsLatestResponse | null;
  quality: DataQualityResponse | null;
  readiness: MlReadinessResponse | null;
  errors: Partial<
    Record<
      | "health"
      | "assets"
      | "latest"
      | "history"
      | "collector"
      | "analysis"
      | "currency"
      | "predictions"
      | "quality"
      | "readiness",
      string
    >
  >;
}

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000"
).replace(/\/+$/, "");

async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    method: "GET",
    headers: { Accept: "application/json" },
    cache: "no-store",
    signal,
  });

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      // keep HTTP status fallback
    }
    throw new Error(detail);
  }

  return (await res.json()) as T;
}

export async function fetchDashboardSnapshot(
  symbol = "GRAM",
  historyLimit = 1440,
  signal?: AbortSignal
): Promise<DashboardSnapshot> {
  const [
    health,
    assets,
    latest,
    history,
    collector,
    analysis,
    currency,
    predictions,
    quality,
    readiness,
  ] = await Promise.allSettled([
    fetchJson<HealthResponse>("/health", signal),
    fetchJson<AssetsResponse>("/api/assets?active_only=true", signal),
    fetchJson<LatestPriceResponse>(`/api/prices/latest?symbol=${encodeURIComponent(symbol)}`, signal),
    fetchJson<PriceHistoryResponse>(
      `/api/prices/history?symbol=${encodeURIComponent(symbol)}&limit=${historyLimit}`,
      signal
    ),
    fetchJson<CollectorStatusResponse>("/api/collector/status?limit=10", signal),
    fetchJson<AnalysisSummaryResponse>(
      `/api/analysis/summary?symbol=${encodeURIComponent(symbol)}&limit=500`,
      signal
    ),
    fetchJson<CurrencyRateResponse>("/api/currency/rates?base=USD&quote=IDR", signal),
    fetchJson<PredictionsLatestResponse>(
      `/api/predictions/latest?symbol=${encodeURIComponent(symbol)}&limit=500`,
      signal
    ),
    fetchJson<DataQualityResponse>(`/api/data/quality?symbol=${encodeURIComponent(symbol)}`, signal),
    fetchJson<MlReadinessResponse>(`/api/ml/readiness?symbol=${encodeURIComponent(symbol)}`, signal),
  ]);

  const errors: DashboardSnapshot["errors"] = {};
  const unwrap = <T,>(
    key: keyof DashboardSnapshot["errors"],
    result: PromiseSettledResult<T>
  ): T | null => {
    if (result.status === "fulfilled") return result.value;
    errors[key] = result.reason instanceof Error ? result.reason.message : "Request failed";
    return null;
  };

  return {
    health: unwrap("health", health),
    assets: unwrap("assets", assets),
    latest: unwrap("latest", latest),
    history: unwrap("history", history),
    collector: unwrap("collector", collector),
    analysis: unwrap("analysis", analysis),
    currency: unwrap("currency", currency),
    predictions: unwrap("predictions", predictions),
    quality: unwrap("quality", quality),
    readiness: unwrap("readiness", readiness),
    errors,
  };
}
