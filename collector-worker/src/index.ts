/**
 * VELTRIX Phase B2 — Cloudflare Worker Cloud Market Collector.
 *
 * Fetches native GRAM (CoinGecko ID: `the-open-network`) on a UTC Cron Trigger,
 * strictly validates the payload, and persists via authenticated backend
 * `POST /api/internal/collect` (preserving PostgreSQL advisory lock, idempotent
 * upserts, collector_runs tracking, and hourly_candles aggregation).
 */

export interface WorkerEnv {
  VELTRIX_API_URL: string;
  COLLECTOR_CRON_SECRET: string;
  COINGECKO_BASE_URL?: string;
  COINGECKO_API_KEY?: string;
  PROVIDER_ASSET_ID?: string;
}

export interface ValidatedQuote {
  provider: "coingecko";
  provider_asset_id: "the-open-network";
  price_usd: number;
  price_idr: number | null;
  volume_24h_usd: number | null;
  market_cap_usd: number | null;
  observed_at: string | null;
  fetched_at: string;
}

export interface CollectSummary {
  ok: boolean;
  status: string;
  duration_ms: number;
  run_id?: number;
  records_saved?: number;
  candles_aggregated?: number;
  error?: string;
}

interface RetryOptions {
  maxRetries?: number;
  baseDelayMs?: number;
  maxDelayMs?: number;
  timeoutMs?: number;
  fetchFn?: typeof fetch;
  sleepFn?: (ms: number) => Promise<void>;
}

const DEFAULT_COINGECKO_BASE = "https://api.coingecko.com/api/v3";
const CANONICAL_ASSET_ID = "the-open-network";

function isFiniteNumber(val: unknown): val is number {
  return typeof val === "number" && Number.isFinite(val);
}

function parseOptionalNonNegative(val: unknown, field: string): number | null {
  if (val === undefined || val === null) return null;
  if (!isFiniteNumber(val) || val < 0) {
    throw new Error(`Invalid optional numeric field '${field}'`);
  }
  return val;
}

export function parseCoinGeckoPayload(
  raw: unknown,
  providerAssetId: string = CANONICAL_ASSET_ID,
  now: Date = new Date()
): ValidatedQuote {
  if (providerAssetId !== CANONICAL_ASSET_ID) {
    throw new Error(`Unsupported provider_asset_id '${providerAssetId}'`);
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error("CoinGecko payload must be a JSON object");
  }

  const entry = (raw as Record<string, unknown>)[providerAssetId];
  if (!entry || typeof entry !== "object" || Array.isArray(entry)) {
    throw new Error(`CoinGecko payload missing '${providerAssetId}' entry`);
  }

  const rec = entry as Record<string, unknown>;
  if (!isFiniteNumber(rec.usd) || rec.usd <= 0) {
    throw new Error("Invalid or non-positive 'usd' price");
  }

  const priceIdr = parseOptionalNonNegative(rec.idr, "idr");
  const vol24h = parseOptionalNonNegative(rec.usd_24h_vol, "usd_24h_vol");
  const mcap = parseOptionalNonNegative(rec.usd_market_cap, "usd_market_cap");

  let observedAt: string | null = null;
  if (rec.last_updated_at !== undefined && rec.last_updated_at !== null) {
    if (!isFiniteNumber(rec.last_updated_at) || rec.last_updated_at <= 0) {
      throw new Error("Invalid 'last_updated_at' timestamp");
    }
    const obsDate = new Date(rec.last_updated_at * 1000);
    if (Number.isNaN(obsDate.getTime())) {
      throw new Error("Unparseable 'last_updated_at' timestamp");
    }
    observedAt = obsDate.toISOString();
  }

  return {
    provider: "coingecko",
    provider_asset_id: CANONICAL_ASSET_ID,
    price_usd: rec.usd,
    price_idr: priceIdr,
    volume_24h_usd: vol24h,
    market_cap_usd: mcap,
    observed_at: observedAt,
    fetched_at: now.toISOString(),
  };
}

const defaultSleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export async function fetchWithRetry(
  url: string,
  init: RequestInit,
  opts: RetryOptions = {}
): Promise<Response> {
  const maxRetries = opts.maxRetries ?? 2;
  const baseDelayMs = opts.baseDelayMs ?? 500;
  const maxDelayMs = opts.maxDelayMs ?? 2000;
  const timeoutMs = opts.timeoutMs ?? 12000;
  const fetchFn = opts.fetchFn ?? fetch;
  const sleepFn = opts.sleepFn ?? defaultSleep;

  let attempt = 0;
  while (true) {
    try {
      const resp = await fetchFn(url, {
        ...init,
        signal: AbortSignal.timeout(timeoutMs),
      });

      // Never blindly retry HTTP 429 or client 4xx errors
      if (resp.status === 429 || (resp.status >= 400 && resp.status < 500)) {
        return resp;
      }
      if (resp.status >= 500 && attempt < maxRetries) {
        attempt += 1;
        const delay = Math.min(maxDelayMs, baseDelayMs * 2 ** (attempt - 1));
        await sleepFn(delay);
        continue;
      }
      return resp;
    } catch (err) {
      if (attempt >= maxRetries) {
        throw err;
      }
      attempt += 1;
      const delay = Math.min(maxDelayMs, baseDelayMs * 2 ** (attempt - 1));
      await sleepFn(delay);
    }
  }
}

export async function collectAndPersist(
  env: WorkerEnv,
  deps: { fetchFn?: typeof fetch; sleepFn?: (ms: number) => Promise<void>; now?: Date } = {}
): Promise<CollectSummary> {
  const started = Date.now();
  const apiBase = (env.VELTRIX_API_URL || "").trim().replace(/\/+$/, "");
  const secret = (env.COLLECTOR_CRON_SECRET || "").trim();
  const assetId = (env.PROVIDER_ASSET_ID || CANONICAL_ASSET_ID).trim();

  if (!apiBase || !secret) {
    return {
      ok: false,
      status: "misconfigured",
      duration_ms: Date.now() - started,
      error: "VELTRIX_API_URL or COLLECTOR_CRON_SECRET is not configured",
    };
  }

  try {
    const cgBase = (env.COINGECKO_BASE_URL || DEFAULT_COINGECKO_BASE).trim().replace(/\/+$/, "");
    const params = new URLSearchParams({
      ids: assetId,
      vs_currencies: "usd,idr",
      include_market_cap: "true",
      include_24hr_vol: "true",
      include_last_updated_at: "true",
    });
    const cgHeaders: Record<string, string> = { Accept: "application/json" };
    if (env.COINGECKO_API_KEY?.trim()) {
      cgHeaders["x-cg-demo-api-key"] = env.COINGECKO_API_KEY.trim();
    }

    const cgResp = await fetchWithRetry(
      `${cgBase}/simple/price?${params.toString()}`,
      { method: "GET", headers: cgHeaders },
      { fetchFn: deps.fetchFn, sleepFn: deps.sleepFn }
    );

    if (cgResp.status === 429) {
      return {
        ok: false,
        status: "rate_limited",
        duration_ms: Date.now() - started,
        error: "CoinGecko returned HTTP 429; skipping until next schedule",
      };
    }
    if (!cgResp.ok) {
      return {
        ok: false,
        status: "provider_error",
        duration_ms: Date.now() - started,
        error: `CoinGecko returned HTTP ${cgResp.status}`,
      };
    }

    const rawBody = await cgResp.json();
    const quote = parseCoinGeckoPayload(rawBody, assetId, deps.now ?? new Date());

    const ingestResp = await fetchWithRetry(
      `${apiBase}/api/internal/collect`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Collector-Secret": secret,
        },
        body: JSON.stringify(quote),
      },
      { maxRetries: 1, fetchFn: deps.fetchFn, sleepFn: deps.sleepFn }
    );

    if (!ingestResp.ok) {
      return {
        ok: false,
        status: "persist_failed",
        duration_ms: Date.now() - started,
        error: `Backend ingestion returned HTTP ${ingestResp.status}`,
      };
    }

    const ingestBody = (await ingestResp.json()) as Record<string, unknown>;
    const summary: CollectSummary = {
      ok: true,
      status: String(ingestBody.status ?? "success"),
      duration_ms: Date.now() - started,
      run_id: typeof ingestBody.run_id === "number" ? ingestBody.run_id : undefined,
      records_saved: typeof ingestBody.records_saved === "number" ? ingestBody.records_saved : undefined,
      candles_aggregated:
        typeof ingestBody.candles_aggregated === "number" ? ingestBody.candles_aggregated : undefined,
    };
    console.log(JSON.stringify({ event: "veltrix_cloud_collect", ...summary }));
    return summary;
  } catch (err) {
    const rawMsg = err instanceof Error ? err.message : "Unexpected collector error";
    const safeMsg = rawMsg.slice(0, 300);
    const summary: CollectSummary = {
      ok: false,
      status: "error",
      duration_ms: Date.now() - started,
      error: safeMsg,
    };
    console.error(JSON.stringify({ event: "veltrix_cloud_collect_error", ...summary }));
    return summary;
  }
}

const worker = {
  async scheduled(_controller: unknown, env: WorkerEnv, ctx: { waitUntil(p: Promise<unknown>): void }) {
    ctx.waitUntil(collectAndPersist(env));
  },
};

export default worker;
