"use client";

import { AlertTriangle, LineChart } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import type { AnalysisSummaryResponse, IndicatorEntry } from "@/lib/api";
import { formatDisplayCurrency, formatTimestamp, type DisplayCurrency } from "@/lib/format";

interface MarketIntelligenceProps {
  analysis: AnalysisSummaryResponse | null;
  currency: DisplayCurrency;
  usdIdrRate: number | null;
  loading: boolean;
  error: string | null;
}

function toneForLabel(label: string): string {
  switch (label) {
    case "Bullish":
    case "Positive":
    case "Low":
    case "Low Volatility":
      return "text-emerald-400 border-emerald-500/30 bg-emerald-500/10";
    case "Bearish":
    case "Negative":
    case "High":
    case "High Volatility":
      return "text-red-400 border-red-500/30 bg-red-500/10";
    case "Sideways":
    case "Neutral":
    case "Moderate":
      return "text-amber-300 border-amber-500/30 bg-amber-500/10";
    default:
      return "text-[#8A96A8] border-[#1E2736] bg-[#0A0E14]";
  }
}

function renderIndicatorValue(
  entry: IndicatorEntry<number>,
  formatter: (v: number) => string
): string {
  if (entry.status !== "ok" || entry.value === null) {
    return `Need ${entry.available_samples}/${entry.required_samples}`;
  }
  return formatter(entry.value);
}

export function MarketIntelligence({
  analysis,
  currency,
  usdIdrRate,
  loading,
  error,
}: MarketIntelligenceProps) {
  return (
    <section
      aria-labelledby="intel-heading"
      className="bg-[#101620] border border-[#1E2736] rounded-md"
    >
      <div className="px-5 py-3.5 border-b border-[#1E2736] flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <LineChart className="h-4 w-4 text-[#38BDF8] shrink-0" aria-hidden="true" />
          <h2 id="intel-heading" className="text-sm font-semibold text-[#E8EDF5] truncate">
            Market Intelligence
          </h2>
        </div>

        <span className="shrink-0 text-[11px] font-mono text-[#8A96A8]">
          {loading
            ? "Loading…"
            : error
            ? "Error"
            : analysis?.status === "ok"
            ? `${analysis.sample_count} snapshots`
            : analysis?.status === "insufficient_data"
            ? `Insufficient (${analysis.sample_count})`
            : "Unavailable"}
        </span>
      </div>

      {loading ? (
        <div className="p-5 space-y-3" aria-busy="true" aria-label="Loading market analysis">
          <Skeleton className="h-14 w-full bg-[#141C28]" />
          <Skeleton className="h-24 w-full bg-[#141C28]" />
          <Skeleton className="h-28 w-full bg-[#141C28]" />
        </div>
      ) : error ? (
        <div role="alert" className="p-5 flex items-start gap-2.5 text-xs text-red-300">
          <AlertTriangle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
          <div>
            <p className="font-medium text-[#E8EDF5]">Analysis request failed</p>
            <p className="text-[#8A96A8] mt-1">{error}</p>
          </div>
        </div>
      ) : !analysis || analysis.status === "unavailable" ? (
        <div className="p-5 text-xs text-[#8A96A8] leading-relaxed">
          <p className="font-medium text-[#CBD5E1]">Unavailable</p>
          <p className="mt-1">
            No historical snapshots recorded yet. Analysis activates automatically once periodic
            snapshots are stored.
          </p>
        </div>
      ) : (
        <div className="divide-y divide-[#1E2736]">
          {/* Market Summary */}
          <div className="px-5 py-3.5 bg-[#0D121A]/60">
            <p className="text-xs text-[#CBD5E1] leading-relaxed">{analysis.summary}</p>
            <p className="mt-2 text-[11px] font-mono text-[#64748B]">
              Periodic snapshots (not OHLCV) · Analyzed {formatTimestamp(analysis.analyzed_at)}
            </p>
          </div>

          {/* Core Classifications: Market Condition, Trend, Volatility, Momentum */}
          <dl className="divide-y divide-[#1E2736]">
            {analysis.market_condition && (
              <div className="px-5 py-3 flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <dt className="text-sm font-medium text-[#E8EDF5]">Market condition</dt>
                  <dd className="text-[11px] text-[#64748B] mt-0.5 truncate">
                    {analysis.market_condition.basis}
                  </dd>
                </div>
                <span
                  className={`shrink-0 font-mono text-xs px-2 py-0.5 rounded border ${toneForLabel(
                    analysis.market_condition.classification
                  )}`}
                >
                  {analysis.market_condition.classification}
                </span>
              </div>
            )}

            <div className="px-5 py-3 flex items-center justify-between gap-3">
              <div className="min-w-0">
                <dt className="text-sm text-[#CBD5E1]">Trend</dt>
                <dd className="text-[11px] text-[#64748B] mt-0.5">
                  {analysis.trend.status === "ok" && analysis.trend.ema_spread_pct !== null
                    ? `EMA 7/20 spread: ${analysis.trend.ema_spread_pct >= 0 ? "+" : ""}${analysis.trend.ema_spread_pct.toFixed(2)}%`
                    : `Requires ${analysis.trend.required_samples} snapshots (${analysis.trend.available_samples}/${analysis.trend.required_samples})`}
                </dd>
              </div>
              <span
                className={`shrink-0 font-mono text-xs px-2 py-0.5 rounded border ${toneForLabel(
                  analysis.trend.classification
                )}`}
              >
                {analysis.trend.classification}
              </span>
            </div>

            <div className="px-5 py-3 flex items-center justify-between gap-3">
              <div className="min-w-0">
                <dt className="text-sm text-[#CBD5E1]">Volatility</dt>
                <dd className="text-[11px] text-[#64748B] mt-0.5">
                  {analysis.volatility.status === "ok" &&
                  analysis.volatility.period_volatility_pct !== null
                    ? `Return stdev: ${analysis.volatility.period_volatility_pct.toFixed(2)}% · Range: ${analysis.volatility.price_range_pct?.toFixed(2)}%`
                    : `Requires ${analysis.volatility.required_samples} snapshots (${analysis.volatility.available_samples}/${analysis.volatility.required_samples})`}
                </dd>
              </div>
              <span
                className={`shrink-0 font-mono text-xs px-2 py-0.5 rounded border ${toneForLabel(
                  analysis.volatility.level
                )}`}
              >
                {analysis.volatility.level}
              </span>
            </div>

            <div className="px-5 py-3 flex items-center justify-between gap-3">
              <div className="min-w-0">
                <dt className="text-sm text-[#CBD5E1]">Momentum</dt>
                <dd className="text-[11px] text-[#64748B] mt-0.5">
                  {analysis.momentum.status === "ok" && analysis.momentum.rsi_14 !== null
                    ? `RSI(14): ${analysis.momentum.rsi_14.toFixed(2)}`
                    : `Requires ${analysis.momentum.required_samples} snapshots (${analysis.momentum.available_samples}/${analysis.momentum.required_samples})`}
                </dd>
              </div>
              <span
                className={`shrink-0 font-mono text-xs px-2 py-0.5 rounded border ${toneForLabel(
                  analysis.momentum.classification
                )}`}
              >
                {analysis.momentum.classification}
              </span>
            </div>
          </dl>

          {/* Technical Indicators Table */}
          <div className="px-5 py-3.5">
            <p className="text-xs font-medium text-[#8A96A8] mb-2.5">Technical indicators</p>
            <table className="w-full text-xs">
              <tbody className="divide-y divide-[#1E2736]/70 font-mono tabular-nums">
                <tr>
                  <td className="py-1.5 text-[#8A96A8] font-sans">SMA 7 / 20 / 50</td>
                  <td className="py-1.5 text-right text-[#CBD5E1]">
                    {analysis.indicators.sma["7"].status === "ok"
                      ? `${formatDisplayCurrency(analysis.indicators.sma["7"].value, currency, usdIdrRate)} / ${
                          analysis.indicators.sma["20"].status === "ok"
                            ? formatDisplayCurrency(analysis.indicators.sma["20"].value, currency, usdIdrRate)
                            : "—"
                        } / ${
                          analysis.indicators.sma["50"].status === "ok"
                            ? formatDisplayCurrency(analysis.indicators.sma["50"].value, currency, usdIdrRate)
                            : "—"
                        }`
                      : `Insufficient (${analysis.sample_count}/7·20·50)`}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[#8A96A8] font-sans">EMA 7 / 20 / 50</td>
                  <td className="py-1.5 text-right text-[#CBD5E1]">
                    {analysis.indicators.ema["7"].status === "ok"
                      ? `${formatDisplayCurrency(analysis.indicators.ema["7"].value, currency, usdIdrRate)} / ${
                          analysis.indicators.ema["20"].status === "ok"
                            ? formatDisplayCurrency(analysis.indicators.ema["20"].value, currency, usdIdrRate)
                            : "—"
                        } / ${
                          analysis.indicators.ema["50"].status === "ok"
                            ? formatDisplayCurrency(analysis.indicators.ema["50"].value, currency, usdIdrRate)
                            : "—"
                        }`
                      : `Insufficient (${analysis.sample_count}/7·20·50)`}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[#8A96A8] font-sans">RSI (14)</td>
                  <td className="py-1.5 text-right text-[#CBD5E1]">
                    {renderIndicatorValue(analysis.indicators.rsi_14, (v) => v.toFixed(2))}
                  </td>
                </tr>
                <tr>
                  <td className="py-1.5 text-[#8A96A8] font-sans">MACD (12, 26, 9)</td>
                  <td className="py-1.5 text-right text-[#CBD5E1]">
                    {analysis.indicators.macd_12_26_9.status === "ok" &&
                    analysis.indicators.macd_12_26_9.value
                      ? `${analysis.indicators.macd_12_26_9.value.macd_line.toFixed(5)} / ${analysis.indicators.macd_12_26_9.value.signal_line.toFixed(5)} (${analysis.indicators.macd_12_26_9.value.histogram >= 0 ? "+" : ""}${analysis.indicators.macd_12_26_9.value.histogram.toFixed(5)})`
                      : `Need ${analysis.indicators.macd_12_26_9.available_samples}/${analysis.indicators.macd_12_26_9.required_samples}`}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}
