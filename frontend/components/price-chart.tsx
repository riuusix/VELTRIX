"use client";

import { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, Clock } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import type { MarketPriceRecord } from "@/lib/api";
import {
  convertUsdValue,
  formatDisplayCurrency,
  formatShortTime,
  formatTimestamp,
  formatUsd,
  parseNumeric,
  type DisplayCurrency,
} from "@/lib/format";

type TimeRange = "1H" | "6H" | "24H" | "7D" | "ALL";

const RANGE_MS: Record<Exclude<TimeRange, "ALL">, number> = {
  "1H": 60 * 60 * 1000,
  "6H": 6 * 60 * 60 * 1000,
  "24H": 24 * 60 * 60 * 1000,
  "7D": 7 * 24 * 60 * 60 * 1000,
};

interface PriceChartProps {
  items: MarketPriceRecord[];
  currency: DisplayCurrency;
  usdIdrRate: number | null;
  loading: boolean;
  error: string | null;
}

interface ChartPoint {
  bucketAt: string;
  label: string;
  priceUsd: number;
  displayPrice: number;
  source: string;
}

export function PriceChart({ items, currency, usdIdrRate, loading, error }: PriceChartProps) {
  const [range, setRange] = useState<TimeRange>("24H");

  const points = useMemo<ChartPoint[]>(() => {
    const valid = items
      .map((item) => {
        const usd = parseNumeric(item.price_usd);
        if (usd === null) return null;
        const display = convertUsdValue(usd, currency, usdIdrRate);
        if (display === null) return null;
        return {
          bucketAt: item.bucket_at,
          label: formatShortTime(item.bucket_at),
          priceUsd: usd,
          displayPrice: display,
          source: item.source,
        };
      })
      .filter((p): p is ChartPoint => p !== null);

    if (range === "ALL" || valid.length === 0) return valid;

    const latestTs = new Date(valid[valid.length - 1].bucketAt).getTime();
    const cutoff = latestTs - RANGE_MS[range];
    return valid.filter((p) => new Date(p.bucketAt).getTime() >= cutoff);
  }, [items, range, currency, usdIdrRate]);

  const rangeStats = useMemo(() => {
    if (points.length === 0) return null;
    const prices = points.map((p) => p.priceUsd);
    return {
      min: Math.min(...prices),
      max: Math.max(...prices),
      count: points.length,
    };
  }, [points]);

  return (
    <section
      aria-labelledby="chart-heading"
      className="flex flex-col bg-[#101620] border border-[#1E2736] rounded-md"
    >
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-[#1E2736]">
        <div className="min-w-0">
          <h2 id="chart-heading" className="text-sm font-semibold text-[#E8EDF5]">
            GRAM Price History ({currency})
          </h2>
          <p className="text-xs text-[#8A96A8] mt-0.5">
            Periodic snapshots recorded by VELTRIX collector — not exchange tick candles
          </p>
        </div>

        <div
          role="group"
          aria-label="Chart time range"
          className="inline-flex items-center rounded border border-[#1E2736] bg-[#0A0E14] p-0.5"
        >
          {(["1H", "6H", "24H", "7D", "ALL"] as const).map((option) => {
            const active = range === option;
            return (
              <button
                key={option}
                type="button"
                aria-pressed={active}
                onClick={() => setRange(option)}
                className={`px-2.5 py-1 text-xs font-mono rounded-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#38BDF8] ${
                  active
                    ? "bg-[#182334] text-[#38BDF8] font-medium"
                    : "text-[#8A96A8] hover:text-[#E8EDF5]"
                }`}
              >
                {option}
              </button>
            );
          })}
        </div>
      </div>

      <div className="p-5">
        {loading ? (
          <div className="space-y-3" aria-busy="true" aria-label="Loading chart data">
            <Skeleton className="h-5 w-48 bg-[#182334]" />
            <Skeleton className="h-[300px] w-full bg-[#141C28]" />
          </div>
        ) : error ? (
          <div
            role="alert"
            className="flex h-[320px] flex-col items-center justify-center rounded border border-red-500/30 bg-red-500/5 px-6 text-center"
          >
            <AlertTriangle className="h-5 w-5 text-red-400 mb-2" aria-hidden="true" />
            <p className="text-sm font-medium text-[#E8EDF5]">Unable to load price history</p>
            <p className="text-xs text-[#8A96A8] mt-1 max-w-md">
              {error}. Verify FastAPI is running and click Refresh data.
            </p>
          </div>
        ) : points.length === 0 ? (
          <div className="flex h-[320px] flex-col items-center justify-center rounded border border-dashed border-[#1E2736] bg-[#0A0E14]/60 px-6 text-center">
            <Clock className="h-5 w-5 text-[#8A96A8] mb-2" aria-hidden="true" />
            <p className="text-sm font-medium text-[#E8EDF5]">No historical snapshots yet</p>
            <p className="text-xs text-[#8A96A8] mt-1 max-w-md">
              Run the VELTRIX collector to record periodic GRAM market snapshots.
            </p>
          </div>
        ) : points.length === 1 ? (
          <div className="flex h-[320px] flex-col items-center justify-center rounded border border-[#1E2736] bg-[#0A0E14]/70 px-6 text-center">
            <p className="text-xs text-[#8A96A8]">Single recorded snapshot</p>
            <p className="mt-2 font-mono text-2xl font-semibold text-[#38BDF8] tabular-nums">
              {formatDisplayCurrency(points[0].priceUsd, currency, usdIdrRate)}
            </p>
            <p className="mt-1 font-mono text-xs text-[#8A96A8] tabular-nums">
              Base {formatUsd(points[0].priceUsd)} · {formatTimestamp(points[0].bucketAt)}
            </p>
            <p className="mt-4 max-w-md text-xs text-[#8A96A8] leading-relaxed">
              Only 1 historical snapshot is stored so far. A continuous price curve requires at
              least 2 periodic snapshots—keep the collector running to populate history.
            </p>
          </div>
        ) : (
          <div className="space-y-3">
            {rangeStats && (
              <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-xs text-[#8A96A8]">
                <span>
                  Range low:{" "}
                  <strong className="font-mono text-[#E8EDF5] tabular-nums">
                    {formatDisplayCurrency(rangeStats.min, currency, usdIdrRate)}
                  </strong>
                </span>
                <span>
                  Range high:{" "}
                  <strong className="font-mono text-[#E8EDF5] tabular-nums">
                    {formatDisplayCurrency(rangeStats.max, currency, usdIdrRate)}
                  </strong>
                </span>
                <span>
                  Samples:{" "}
                  <strong className="font-mono text-[#E8EDF5] tabular-nums">
                    {rangeStats.count}
                  </strong>
                </span>
              </div>
            )}

            <div className="h-[320px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={points} margin={{ top: 8, right: 48, left: 4, bottom: 4 }}>
                  <defs>
                    <linearGradient id="gramPriceFill" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="#38BDF8" stopOpacity={0.22} />
                      <stop offset="100%" stopColor="#38BDF8" stopOpacity={0.01} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid stroke="#1E2736" strokeDasharray="2 4" vertical={false} />
                  <XAxis
                    dataKey="label"
                    stroke="#64748B"
                    tick={{ fill: "#8A96A8", fontSize: 11, fontFamily: "var(--font-ibm-mono)" }}
                    tickLine={false}
                    axisLine={{ stroke: "#1E2736" }}
                    minTickGap={32}
                  />
                  <YAxis
                    domain={["auto", "auto"]}
                    stroke="#64748B"
                    tick={{ fill: "#8A96A8", fontSize: 11, fontFamily: "var(--font-ibm-mono)" }}
                    tickLine={false}
                    axisLine={false}
                    width={84}
                    tickFormatter={(v: number) =>
                      currency === "USD" ? `$${v.toFixed(4)}` : `Rp${Math.round(v).toLocaleString("id-ID")}`
                    }
                  />
                  <Tooltip
                    content={({ active, payload }) => {
                      if (!active || !payload?.length) return null;
                      const pt = payload[0].payload as ChartPoint;
                      return (
                        <div className="rounded border border-[#2B374B] bg-[#0A0E14] px-3 py-2 text-xs shadow-lg">
                          <p className="font-mono text-[#8A96A8]">{formatTimestamp(pt.bucketAt)}</p>
                          <p className="mt-1 font-mono text-sm font-semibold text-[#E8EDF5] tabular-nums">
                            {formatDisplayCurrency(pt.priceUsd, currency, usdIdrRate)}
                          </p>
                          <p className="font-mono text-[#8A96A8] tabular-nums">
                            Base: {formatUsd(pt.priceUsd)}
                          </p>
                          <p className="mt-1 text-[11px] text-[#64748B]">Source: {pt.source}</p>
                        </div>
                      );
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="displayPrice"
                    stroke="#38BDF8"
                    strokeWidth={2}
                    fill="url(#gramPriceFill)"
                    isAnimationActive={false}
                    dot={points.length <= 24 ? { r: 2.5, fill: "#38BDF8", strokeWidth: 0 } : false}
                    activeDot={{ r: 4, fill: "#38BDF8", stroke: "#0A0E14", strokeWidth: 2 }}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
