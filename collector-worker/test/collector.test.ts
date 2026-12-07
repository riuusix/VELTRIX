import assert from "node:assert/strict";
import test from "node:test";
import { collectAndPersist, parseCoinGeckoPayload, type WorkerEnv } from "../src/index.ts";

const ENV: WorkerEnv = {
  VELTRIX_API_URL: "https://veltrix-backend-weld.vercel.app",
  COLLECTOR_CRON_SECRET: "super-secret-do-not-leak",
  COINGECKO_BASE_URL: "https://api.coingecko.com/api/v3",
  PROVIDER_ASSET_ID: "the-open-network",
};

const VALID_CG_PAYLOAD = {
  "the-open-network": {
    usd: 0.801234,
    idr: 14750.5,
    usd_24h_vol: 42670000,
    usd_market_cap: 2330000000,
    last_updated_at: 1796643300,
  },
};

const noSleep = async () => {};

test("parseCoinGeckoPayload accepts valid native GRAM payload with UTC timestamps", () => {
  const now = new Date("2026-12-07T11:36:12.000Z");
  const q = parseCoinGeckoPayload(VALID_CG_PAYLOAD, "the-open-network", now);
  assert.equal(q.provider, "coingecko");
  assert.equal(q.provider_asset_id, "the-open-network");
  assert.equal(q.price_usd, 0.801234);
  assert.equal(q.price_idr, 14750.5);
  assert.equal(q.fetched_at, "2026-12-07T11:36:12.000Z");
  assert.ok(q.observed_at?.endsWith("Z"));
});

test("parseCoinGeckoPayload rejects null, negative, NaN, Infinity, malformed, and wrong asset ID", () => {
  assert.throws(() => parseCoinGeckoPayload(null));
  assert.throws(() => parseCoinGeckoPayload([]));
  assert.throws(() => parseCoinGeckoPayload({ "the-open-network": { usd: 0 } }));
  assert.throws(() => parseCoinGeckoPayload({ "the-open-network": { usd: -1.5 } }));
  assert.throws(() => parseCoinGeckoPayload({ "the-open-network": { usd: Number.NaN } }));
  assert.throws(() => parseCoinGeckoPayload({ "the-open-network": { usd: Number.POSITIVE_INFINITY } }));
  assert.throws(() => parseCoinGeckoPayload({ "the-open-network": { usd: 1.0, usd_24h_vol: -10 } }));
  assert.throws(() => parseCoinGeckoPayload({ "the-open-network": { usd: 1.0, last_updated_at: -5 } }));
  assert.throws(() => parseCoinGeckoPayload({ "gram-2": { usd: 1.0 } }, "gram-2"));
});

test("collectAndPersist retries HTTP 5xx and succeeds cleanly", async () => {
  let cgCalls = 0;
  const mockFetch = (async (input: string | URL | Request, init?: RequestInit) => {
    const url = String(input);
    if (url.includes("coingecko.com")) {
      cgCalls += 1;
      if (cgCalls === 1) return new Response("upstream error", { status: 503 });
      return new Response(JSON.stringify(VALID_CG_PAYLOAD), { status: 200 });
    }
    assert.equal((init?.headers as Record<string, string>)["X-Collector-Secret"], ENV.COLLECTOR_CRON_SECRET);
    return new Response(
      JSON.stringify({ ok: true, run_id: 101, status: "success", records_saved: 1, candles_aggregated: 1 }),
      { status: 200 }
    );
  }) as typeof fetch;

  const res = await collectAndPersist(ENV, { fetchFn: mockFetch, sleepFn: noSleep });
  assert.equal(res.ok, true);
  assert.equal(cgCalls, 2);
  assert.equal(res.run_id, 101);
  assert.equal(res.records_saved, 1);
  assert.equal(res.candles_aggregated, 1);
});

test("collectAndPersist does NOT retry HTTP 429", async () => {
  let cgCalls = 0;
  const mockFetch = (async () => {
    cgCalls += 1;
    return new Response("Too Many Requests", { status: 429 });
  }) as typeof fetch;

  const res = await collectAndPersist(ENV, { fetchFn: mockFetch, sleepFn: noSleep });
  assert.equal(res.ok, false);
  assert.equal(res.status, "rate_limited");
  assert.equal(cgCalls, 1);
});

test("collectAndPersist handles timeout, backend failure, and duplicate overlap without leaking secrets", async () => {
  // 1. Timeout on CoinGecko
  const timeoutFetch = (async () => {
    throw new Error("The operation was aborted due to timeout");
  }) as typeof fetch;
  const resTimeout = await collectAndPersist(ENV, { fetchFn: timeoutFetch, sleepFn: noSleep });
  assert.equal(resTimeout.ok, false);
  assert.equal(resTimeout.status, "error");
  assert.ok(!JSON.stringify(resTimeout).includes(ENV.COLLECTOR_CRON_SECRET));

  // 2. Backend persistence failure (HTTP 502)
  const dbFailFetch = (async (input: string | URL | Request) => {
    if (String(input).includes("coingecko.com")) {
      return new Response(JSON.stringify(VALID_CG_PAYLOAD), { status: 200 });
    }
    return new Response(JSON.stringify({ detail: "Collector persistence failed." }), { status: 502 });
  }) as typeof fetch;
  const resDbFail = await collectAndPersist(ENV, { fetchFn: dbFailFetch, sleepFn: noSleep });
  assert.equal(resDbFail.ok, false);
  assert.equal(resDbFail.status, "persist_failed");

  // 3. Duplicate execution (advisory lock skipped_overlap)
  const overlapFetch = (async (input: string | URL | Request) => {
    if (String(input).includes("coingecko.com")) {
      return new Response(JSON.stringify(VALID_CG_PAYLOAD), { status: 200 });
    }
    return new Response(
      JSON.stringify({ ok: true, run_id: 0, status: "skipped_overlap", records_saved: 0, candles_aggregated: 0 }),
      { status: 200 }
    );
  }) as typeof fetch;
  const resOverlap = await collectAndPersist(ENV, { fetchFn: overlapFetch, sleepFn: noSleep });
  assert.equal(resOverlap.ok, true);
  assert.equal(resOverlap.status, "skipped_overlap");
  assert.equal(resOverlap.records_saved, 0);
});
