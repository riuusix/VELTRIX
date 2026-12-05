"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  Briefcase,
  Cpu,
  Database,
  LayoutDashboard,
  RefreshCw,
  Server,
  Settings,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { MarketIntelligence } from "@/components/market-intelligence";
import { PredictionsPanel } from "@/components/predictions-panel";
import { PriceChart } from "@/components/price-chart";
import {
  API_BASE_URL,
  fetchDashboardSnapshot,
  type DashboardSnapshot,
} from "@/lib/api";
import {
  compute24hChangePercent,
  formatDisplayCurrency,
  formatIdr,
  formatTimestamp,
  formatUsd,
  parseNumeric,
  type DisplayCurrency,
} from "@/lib/format";

const NAV_ITEMS = [
  { id: "overview", label: "Overview", icon: LayoutDashboard, enabled: true },
  { id: "market", label: "Market", icon: BarChart3, enabled: false },
  { id: "analytics", label: "Analytics", icon: Activity, enabled: false },
  { id: "predictions", label: "Predictions", icon: Cpu, enabled: false },
  { id: "portfolio", label: "Portfolio", icon: Briefcase, enabled: false },
  { id: "settings", label: "Settings", icon: Settings, enabled: false },
] as const;

const AUTO_REFRESH_INTERVAL_MS = 60_000;

export function DashboardShell() {
  const [snapshot, setSnapshot] = useState<DashboardSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshFailed, setRefreshFailed] = useState(false);
  const [autoRefreshActive, setAutoRefreshActive] = useState(true);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<string | null>(null);
  const [checkedNowMs, setCheckedNowMs] = useState<number | null>(null);
  const [currency, setCurrency] = useState<DisplayCurrency>("USD");

  const inFlightRef = useRef(false);
  const activeAbortRef = useRef<AbortController | null>(null);

  const refreshSnapshot = useCallback(async (isInitial = false) => {
    if (inFlightRef.current) return;
    inFlightRef.current = true;
    if (!isInitial) setRefreshing(true);

    const controller = new AbortController();
    activeAbortRef.current = controller;

    try {
      const data = await fetchDashboardSnapshot("GRAM", 1440, controller.signal);
      if (controller.signal.aborted) return;

      const hasAnySuccess = Boolean(
        data.health ||
          data.assets ||
          data.latest ||
          data.history ||
          data.collector ||
          data.analysis ||
          data.currency ||
          data.predictions ||
          data.quality ||
          data.readiness
      );

      if (hasAnySuccess) {
        setSnapshot(data);
        setRefreshFailed(Object.keys(data.errors).length > 0);
        setLastUpdatedAt(new Date().toISOString());
      } else {
        // Pertahankan data dashboard yang sudah ada jika seluruh request gagal
        setRefreshFailed(true);
      }
      setCheckedNowMs(Date.now());
    } catch {
      if (!controller.signal.aborted) {
        setRefreshFailed(true);
      }
    } finally {
      if (activeAbortRef.current === controller) {
        activeAbortRef.current = null;
      }
      inFlightRef.current = false;
      if (!controller.signal.aborted) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    let intervalId: ReturnType<typeof setInterval> | null = null;

    const startPolling = () => {
      if (intervalId !== null) return;
      intervalId = setInterval(() => {
        if (document.visibilityState === "visible") {
          void refreshSnapshot(false);
        }
      }, AUTO_REFRESH_INTERVAL_MS);
    };

    const stopPolling = () => {
      if (intervalId !== null) {
        clearInterval(intervalId);
        intervalId = null;
      }
    };

    const handleVisibilityChange = () => {
      const visible = document.visibilityState === "visible";
      setAutoRefreshActive(visible);
      if (visible) {
        startPolling();
        void refreshSnapshot(false);
      } else {
        stopPolling();
      }
    };

    const initialVisible = document.visibilityState === "visible";
    if (initialVisible) {
      startPolling();
    }
    const initialTimer = setTimeout(() => {
      void refreshSnapshot(true);
    }, 0);

    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      clearTimeout(initialTimer);
      stopPolling();
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      activeAbortRef.current?.abort();
      inFlightRef.current = false;
    };
  }, [refreshSnapshot]);

  const latestRecord = snapshot?.latest?.available ? snapshot.latest.data : null;
  const historyItems = snapshot?.history?.items ?? [];
  const change24h = compute24hChangePercent(historyItems);
  const lastRun = snapshot?.collector?.latest_run ?? null;
  const lastSuccessRun =
    snapshot?.collector?.recent_runs.find((r) => r.status === "success") ?? null;

  const backendOnline = snapshot?.health?.status === "ok";
  const dbConnected = snapshot?.health?.database === "connected";
  const fx = snapshot?.currency ?? null;
  const usdIdrRate = parseNumeric(fx?.rate);

  // Evaluasi freshness jujur dari timestamp aktual backend (3x interval = 180s stale threshold)
  const expectedIntervalSec = snapshot?.quality?.snapshots.expected_interval_seconds ?? 60;
  const staleThresholdMs = Math.max(180, expectedIntervalSec * 3) * 1000;
  const lastSuccessIso =
    snapshot?.quality?.collector.last_successful_collection ??
    lastSuccessRun?.finished_at ??
    null;
  const lastSuccessAgeMs =
    lastSuccessIso && checkedNowMs !== null
      ? Math.max(0, checkedNowMs - new Date(lastSuccessIso).getTime())
      : null;

  let collectorHealthLabel = "Unavailable";
  let collectorHealthTone = "text-[#8A96A8]";
  if (lastRun?.status === "failed") {
    collectorHealthLabel = "Collector error";
    collectorHealthTone = "text-red-400";
  } else if (lastSuccessAgeMs !== null) {
    if (lastSuccessAgeMs <= staleThresholdMs) {
      collectorHealthLabel = "Active · Fresh";
      collectorHealthTone = "text-emerald-400";
    } else {
      collectorHealthLabel = "Stopped · Stale";
      collectorHealthTone = "text-amber-300";
    }
  } else if (lastRun?.status === "running") {
    collectorHealthLabel = "Running";
    collectorHealthTone = "text-[#38BDF8]";
  }

  return (
    <div className="min-h-screen bg-[#0A0E14] text-[#E8EDF5] flex flex-col lg:flex-row">
      {/* Desktop Navigation Rail */}
      <aside className="lg:w-56 lg:shrink-0 border-b lg:border-b-0 lg:border-r border-[#1E2736] bg-[#0D121A] flex flex-col">
        <div className="px-5 py-4 border-b border-[#1E2736] flex items-center justify-between lg:block">
          <div>
            <div className="flex items-center gap-2">
              <span className="h-2 w-2 rounded-full bg-[#38BDF8]" aria-hidden="true" />
              <span
                translate="no"
                className="text-base font-semibold tracking-tight text-[#E8EDF5]"
              >
                VELTRIX
              </span>
            </div>
            <p className="text-xs text-[#8A96A8] mt-0.5">Track. Analyze. Predict.</p>
          </div>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void refreshSnapshot(false)}
            disabled={loading || refreshing}
            className="lg:hidden border-[#1E2736] bg-[#101620] text-[#E8EDF5] hover:bg-[#182334]"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 mr-1.5 ${refreshing ? "animate-spin" : ""}`}
              aria-hidden="true"
            />
            {refreshing ? "Refreshing…" : "Refresh"}
          </Button>
        </div>

        <nav
          aria-label="Primary navigation"
          className="flex lg:flex-col gap-1 overflow-x-auto px-3 py-2.5 lg:py-4"
        >
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            if (item.enabled) {
              return (
                <a
                  key={item.id}
                  href="#main-content"
                  aria-current="page"
                  className="inline-flex items-center justify-between gap-2 rounded px-3 py-2 text-sm font-medium bg-[#182334] text-[#38BDF8] shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#38BDF8]"
                >
                  <span className="inline-flex items-center gap-2.5">
                    <Icon className="h-4 w-4" aria-hidden="true" />
                    {item.label}
                  </span>
                </a>
              );
            }
            return (
              <button
                key={item.id}
                type="button"
                disabled
                aria-disabled="true"
                className="inline-flex items-center justify-between gap-2 rounded px-3 py-2 text-sm text-[#64748B] cursor-not-allowed shrink-0"
              >
                <span className="inline-flex items-center gap-2.5">
                  <Icon className="h-4 w-4" aria-hidden="true" />
                  {item.label}
                </span>
                <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-[#1E2736] text-[#64748B]">
                  Soon
                </span>
              </button>
            );
          })}
        </nav>

        <div className="hidden lg:block mt-auto px-5 py-4 border-t border-[#1E2736] text-xs text-[#64748B]">
          <p className="font-medium text-[#8A96A8]">Analysis only</p>
          <p className="mt-1 leading-relaxed">
            Read-only market intelligence. No private keys or automated trading.
          </p>
        </div>
      </aside>

      {/* Main Analytical Workspace */}
      <main id="main-content" className="flex-1 min-w-0 flex flex-col">
        {/* Top Bar */}
        <header className="px-5 lg:px-7 py-4 border-b border-[#1E2736] bg-[#0D121A]/80 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="flex items-center gap-2.5 flex-wrap">
              <h1 className="text-lg font-semibold text-[#E8EDF5] text-balance">
                <span translate="no">Gram (GRAM)</span> Market Overview
              </h1>
              <Badge
                variant="outline"
                className="border-[#1E2736] bg-[#101620] text-[#8A96A8] font-mono text-xs"
              >
                Native TON
              </Badge>
              <Badge
                variant="outline"
                className="border-[#1E2736] bg-[#101620] text-[#8A96A8] font-mono text-xs"
              >
                Periodic snapshot
              </Badge>
            </div>
            <p className="text-xs text-[#8A96A8] mt-1">
              Source: {latestRecord?.source ?? "coingecko"} · Asset ID:{" "}
              <span translate="no" className="font-mono text-[#CBD5E1]">
                {snapshot?.latest?.asset.provider_asset_id ?? "the-open-network"}
              </span>
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {/* Dynamic Currency Selector (USD base / IDR dynamic via FX) */}
            <div
              role="group"
              aria-label="Display currency"
              className="inline-flex items-center rounded border border-[#1E2736] bg-[#0A0E14] p-0.5"
            >
              {(["USD", "IDR"] as const).map((code) => {
                const active = currency === code;
                const disabled = code === "IDR" && usdIdrRate === null;
                return (
                  <button
                    key={code}
                    type="button"
                    aria-pressed={active}
                    disabled={disabled}
                    onClick={() => setCurrency(code)}
                    className={`px-2.5 py-1 text-xs font-mono rounded-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#38BDF8] ${
                      active
                        ? "bg-[#182334] text-[#38BDF8] font-medium"
                        : disabled
                        ? "text-[#475569] cursor-not-allowed"
                        : "text-[#8A96A8] hover:text-[#E8EDF5]"
                    }`}
                  >
                    {code}
                  </button>
                );
              })}
            </div>

            {/* FX Rate Pill */}
            <div className="inline-flex items-center gap-2 rounded border border-[#1E2736] bg-[#101620] px-2.5 py-1 text-xs font-mono">
              <span className="text-[#8A96A8]">USD/IDR</span>
              <span className="text-[#E8EDF5] tabular-nums">
                {loading
                  ? "…"
                  : usdIdrRate !== null
                  ? usdIdrRate.toLocaleString("id-ID")
                  : "Unavailable"}
              </span>
              {!loading && fx && (
                <span
                  className={
                    fx.status === "fresh"
                      ? "text-emerald-400"
                      : fx.status === "stale"
                      ? "text-amber-400"
                      : "text-red-400"
                  }
                >
                  {fx.status}
                </span>
              )}
            </div>

            <div className="hidden xl:flex items-center gap-2 text-xs font-mono">
              <span
                className={`px-2 py-0.5 rounded border ${
                  autoRefreshActive
                    ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-400"
                    : "border-amber-500/30 bg-amber-500/10 text-amber-300"
                }`}
              >
                {autoRefreshActive ? "Auto-refresh: ON" : "Auto-refresh: PAUSED"}
              </span>
              {refreshFailed && (
                <span className="px-2 py-0.5 rounded border border-red-500/30 bg-red-500/10 text-red-400">
                  Refresh failed
                </span>
              )}
              <span aria-live="polite" className="text-[#8A96A8]">
                {loading
                  ? "Loading…"
                  : refreshing
                  ? "Refreshing…"
                  : lastUpdatedAt
                  ? `Last updated: ${formatTimestamp(lastUpdatedAt)}`
                  : "No snapshot loaded"}
              </span>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void refreshSnapshot(false)}
              disabled={loading || refreshing}
              className="hidden lg:inline-flex border-[#1E2736] bg-[#101620] text-[#E8EDF5] hover:bg-[#182334] focus-visible:ring-2 focus-visible:ring-[#38BDF8]"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 mr-1.5 ${refreshing ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              {refreshing ? "Refreshing…" : "Refresh data"}
            </Button>
          </div>
        </header>

        <div className="p-5 lg:p-7 space-y-6">
          {/* Market Overview Strip */}
          <section
            aria-label="GRAM key market metrics"
            className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-5 border border-[#1E2736] rounded-md bg-[#101620] divide-y md:divide-y-0 md:divide-x divide-[#1E2736]"
          >
            {/* Primary Price Cell */}
            <div className="p-4 xl:col-span-2 min-w-0">
              <p className="text-xs text-[#8A96A8]">Spot price ({currency})</p>
              {loading ? (
                <div className="mt-2 space-y-2">
                  <Skeleton className="h-8 w-40 bg-[#182334]" />
                  <Skeleton className="h-4 w-32 bg-[#141C28]" />
                </div>
              ) : snapshot?.errors.latest ? (
                <p className="mt-2 text-sm text-red-400">Error: {snapshot.errors.latest}</p>
              ) : latestRecord ? (
                <div className="mt-1.5">
                  <p className="font-mono text-2xl lg:text-3xl font-semibold text-[#E8EDF5] tabular-nums">
                    {formatDisplayCurrency(latestRecord.price_usd, currency, usdIdrRate)}
                  </p>
                  <p className="mt-1 font-mono text-sm text-[#8A96A8] tabular-nums">
                    {currency === "USD"
                      ? usdIdrRate !== null
                        ? `${formatDisplayCurrency(latestRecord.price_usd, "IDR", usdIdrRate)} · FX ${fx?.source ?? ""}`
                        : formatIdr(latestRecord.price_idr)
                      : `Base: ${formatUsd(latestRecord.price_usd)} · FX ${fx?.source ?? "unavailable"} (${fx?.last_updated ?? "—"})`}
                  </p>
                </div>
              ) : (
                <p className="mt-2 font-mono text-sm text-[#8A96A8]">Unavailable</p>
              )}
            </div>

            {/* 24h Change */}
            <div className="p-4 min-w-0">
              <p className="text-xs text-[#8A96A8]">24h change</p>
              {loading ? (
                <Skeleton className="mt-2 h-6 w-24 bg-[#182334]" />
              ) : change24h !== null ? (
                <p
                  className={`mt-2 font-mono text-lg font-semibold tabular-nums ${
                    change24h >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  {change24h >= 0 ? "+" : ""}
                  {change24h.toFixed(2)}%
                </p>
              ) : (
                <div className="mt-2">
                  <p className="font-mono text-sm text-[#8A96A8]">Unavailable</p>
                  <p className="text-[11px] text-[#64748B] mt-0.5">Needs ≥20h history</p>
                </div>
              )}
            </div>

            {/* 24h Volume */}
            <div className="p-4 min-w-0">
              <p className="text-xs text-[#8A96A8]">24h volume ({currency})</p>
              {loading ? (
                <Skeleton className="mt-2 h-6 w-28 bg-[#182334]" />
              ) : (
                <div className="mt-2">
                  <p className="font-mono text-lg font-semibold text-[#E8EDF5] tabular-nums">
                    {formatDisplayCurrency(latestRecord?.volume_24h_usd, currency, usdIdrRate, true)}
                  </p>
                  <p className="text-[11px] text-[#64748B] mt-0.5 font-mono truncate">
                    {latestRecord?.source ?? "Unavailable"}
                  </p>
                </div>
              )}
            </div>

            {/* Market Cap */}
            <div className="p-4 min-w-0">
              <p className="text-xs text-[#8A96A8]">Market cap ({currency})</p>
              {loading ? (
                <Skeleton className="mt-2 h-6 w-28 bg-[#182334]" />
              ) : (
                <div className="mt-2">
                  <p className="font-mono text-lg font-semibold text-[#E8EDF5] tabular-nums">
                    {formatDisplayCurrency(latestRecord?.market_cap_usd, currency, usdIdrRate, true)}
                  </p>
                  <p className="text-[11px] text-[#64748B] mt-0.5 font-mono truncate">
                    {latestRecord ? formatTimestamp(latestRecord.bucket_at) : "No timestamp"}
                  </p>
                </div>
              )}
            </div>
          </section>

          {/* Main Analytical Grid: Chart + Predictions (2/3) + Intelligence & System Status (1/3) */}
          <div className="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
            <div className="xl:col-span-8 min-w-0 space-y-6">
              <PriceChart
                items={historyItems}
                currency={currency}
                usdIdrRate={usdIdrRate}
                loading={loading}
                error={snapshot?.errors.history ?? null}
              />

              <PredictionsPanel
                predictions={snapshot?.predictions ?? null}
                readiness={snapshot?.readiness ?? null}
                currency={currency}
                fx={fx}
                loading={loading}
                error={snapshot?.errors.predictions ?? null}
              />
            </div>

            <div className="xl:col-span-4 min-w-0 space-y-6">
              {/* Market Intelligence Panel */}
              <MarketIntelligence
                analysis={snapshot?.analysis ?? null}
                currency={currency}
                usdIdrRate={usdIdrRate}
                loading={loading}
                error={snapshot?.errors.analysis ?? null}
              />

              {/* System Status Panel */}
              <section
                aria-labelledby="status-heading"
                className="bg-[#101620] border border-[#1E2736] rounded-md"
              >
                <div className="px-5 py-3.5 border-b border-[#1E2736] flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <Server className="h-4 w-4 text-[#38BDF8]" aria-hidden="true" />
                    <h2 id="status-heading" className="text-sm font-semibold text-[#E8EDF5]">
                      System Status
                    </h2>
                  </div>
                  <span className="text-[11px] font-mono text-[#64748B] truncate max-w-[150px]">
                    {API_BASE_URL}
                  </span>
                </div>

                <dl className="divide-y divide-[#1E2736] text-sm">
                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8] inline-flex items-center gap-2">
                      <Server className="h-3.5 w-3.5" aria-hidden="true" />
                      Backend API
                    </dt>
                    <dd className="font-mono text-xs">
                      {loading ? (
                        <Skeleton className="h-4 w-16 bg-[#182334]" />
                      ) : snapshot?.errors.health ? (
                        <span className="text-red-400">Offline</span>
                      ) : backendOnline ? (
                        <span className="text-emerald-400">Connected</span>
                      ) : (
                        <span className="text-amber-400">Degraded</span>
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8] inline-flex items-center gap-2">
                      <Database className="h-3.5 w-3.5" aria-hidden="true" />
                      Database (gram_market)
                    </dt>
                    <dd className="font-mono text-xs">
                      {loading ? (
                        <Skeleton className="h-4 w-20 bg-[#182334]" />
                      ) : dbConnected ? (
                        <span className="text-emerald-400">Connected</span>
                      ) : (
                        <span className="text-red-400">Unavailable</span>
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Collector & freshness</dt>
                    <dd className="font-mono text-xs">
                      {loading ? (
                        <Skeleton className="h-4 w-24 bg-[#182334]" />
                      ) : (
                        <span className={collectorHealthTone}>{collectorHealthLabel}</span>
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Last successful run</dt>
                    <dd className="font-mono text-xs text-[#CBD5E1] tabular-nums text-right">
                      {loading ? (
                        <Skeleton className="h-4 w-32 bg-[#182334]" />
                      ) : lastSuccessRun?.finished_at ? (
                        formatTimestamp(lastSuccessRun.finished_at)
                      ) : (
                        "Unavailable"
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Data source</dt>
                    <dd className="font-mono text-xs text-[#CBD5E1]">
                      {lastRun?.source ?? latestRecord?.source ?? "coingecko"}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Snapshots & quality</dt>
                    <dd className="font-mono text-xs tabular-nums text-right">
                      {loading ? (
                        <Skeleton className="h-4 w-28 bg-[#182334]" />
                      ) : snapshot?.quality ? (
                        <span
                          className={
                            snapshot.quality.status === "healthy"
                              ? "text-emerald-400"
                              : snapshot.quality.status === "degraded"
                              ? "text-red-400"
                              : "text-amber-300"
                          }
                        >
                          {snapshot.quality.snapshots.valid_usd_count} valid ·{" "}
                          {snapshot.quality.status}
                        </span>
                      ) : (
                        <span className="text-[#8A96A8]">Unavailable</span>
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Collector success rate</dt>
                    <dd className="font-mono text-xs text-[#CBD5E1] tabular-nums">
                      {loading ? (
                        <Skeleton className="h-4 w-20 bg-[#182334]" />
                      ) : snapshot?.quality?.collector.success_rate_pct !== null &&
                        snapshot?.quality?.collector.success_rate_pct !== undefined ? (
                        `${snapshot.quality.collector.success_rate_pct.toFixed(0)}% (${snapshot.quality.collector.success_count}/${snapshot.quality.collector.runs_evaluated})`
                      ) : (
                        "Unavailable"
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Historical span</dt>
                    <dd className="font-mono text-xs text-[#CBD5E1] tabular-nums text-right">
                      {loading ? (
                        <Skeleton className="h-4 w-24 bg-[#182334]" />
                      ) : snapshot?.quality ? (
                        `${snapshot.quality.snapshots.span_hours.toFixed(2)}h · ${snapshot.quality.snapshots.gap_count} gaps`
                      ) : (
                        "Unavailable"
                      )}
                    </dd>
                  </div>

                  <div className="px-5 py-3 flex items-center justify-between gap-3">
                    <dt className="text-[#8A96A8]">Hourly candles</dt>
                    <dd className="font-mono text-xs text-[#CBD5E1] tabular-nums text-right">
                      {loading ? (
                        <Skeleton className="h-4 w-24 bg-[#182334]" />
                      ) : snapshot?.quality ? (
                        `${snapshot.quality.hourly_aggregation.total_candles} (snapshot_agg)`
                      ) : (
                        "Unavailable"
                      )}
                    </dd>
                  </div>
                </dl>
              </section>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}
