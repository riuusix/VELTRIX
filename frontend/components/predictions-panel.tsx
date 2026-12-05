"use client";

import { AlertTriangle, Cpu } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import type {
  CurrencyRateResponse,
  MlReadinessResponse,
  PredictionsLatestResponse,
} from "@/lib/api";
import {
  formatDisplayCurrency,
  formatTimestamp,
  formatUsd,
  parseNumeric,
  type DisplayCurrency,
} from "@/lib/format";

interface PredictionsPanelProps {
  predictions: PredictionsLatestResponse | null;
  readiness: MlReadinessResponse | null;
  currency: DisplayCurrency;
  fx: CurrencyRateResponse | null;
  loading: boolean;
  error: string | null;
}

export function PredictionsPanel({
  predictions,
  readiness,
  currency,
  fx,
  loading,
  error,
}: PredictionsPanelProps) {
  const fxRate = parseNumeric(fx?.rate);
  const readinessByHorizon = new Map(
    (readiness?.horizons ?? []).map((item) => [item.horizon, item])
  );

  return (
    <section
      aria-labelledby="predictions-heading"
      className="bg-[#101620] border border-[#1E2736] rounded-md"
    >
      <div className="px-5 py-3.5 border-b border-[#1E2736] flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Cpu className="h-4 w-4 text-[#38BDF8] shrink-0" aria-hidden="true" />
          <h2 id="predictions-heading" className="text-sm font-semibold text-[#E8EDF5]">
            ML Price Estimates (1H · 24H · 7D)
          </h2>
        </div>

        <span className="text-[11px] font-mono text-[#8A96A8]">
          {loading
            ? "Loading…"
            : error
            ? "Error"
            : predictions?.status === "ok"
            ? "Model active"
            : predictions?.status === "insufficient_data"
            ? "Insufficient data"
            : "Model unavailable"}
        </span>
      </div>

      {loading ? (
        <div className="p-5 grid grid-cols-1 md:grid-cols-3 gap-4" aria-busy="true">
          <Skeleton className="h-28 w-full bg-[#141C28]" />
          <Skeleton className="h-28 w-full bg-[#141C28]" />
          <Skeleton className="h-28 w-full bg-[#141C28]" />
        </div>
      ) : error ? (
        <div role="alert" className="p-5 flex items-start gap-2.5 text-xs text-red-300">
          <AlertTriangle className="h-4 w-4 text-red-400 shrink-0 mt-0.5" aria-hidden="true" />
          <div>
            <p className="font-medium text-[#E8EDF5]">Unable to load prediction status</p>
            <p className="text-[#8A96A8] mt-1">{error}</p>
          </div>
        </div>
      ) : !predictions ? (
        <div className="p-5 text-xs text-[#8A96A8]">Prediction service unavailable.</div>
      ) : (
        <div>
          <div className="grid grid-cols-1 md:grid-cols-3 divide-y md:divide-y-0 md:divide-x divide-[#1E2736]">
            {predictions.horizons.map((h) => (
              <div key={h.horizon} className="p-4 min-w-0">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-[#CBD5E1]">
                    Horizon {h.horizon_label}
                  </span>
                  <span
                    className={`font-mono text-[11px] px-2 py-0.5 rounded border ${
                      h.status === "ok"
                        ? "text-emerald-400 border-emerald-500/30 bg-emerald-500/10"
                        : "text-[#8A96A8] border-[#1E2736] bg-[#0A0E14]"
                    }`}
                  >
                    {h.status === "ok"
                      ? "Qualified"
                      : h.status === "insufficient_data"
                      ? "Insufficient data"
                      : "Not qualified"}
                  </span>
                </div>

                {h.status === "ok" && h.estimated_price_usd !== null ? (
                  <div className="mt-3 space-y-1.5">
                    <p className="font-mono text-lg font-semibold text-[#E8EDF5] tabular-nums">
                      {formatUsd(h.estimated_price_usd)}
                    </p>
                    {currency === "IDR" && (
                      <p className="font-mono text-xs text-[#38BDF8] tabular-nums">
                        {formatDisplayCurrency(h.estimated_price_usd, "IDR", fxRate)} (FX{" "}
                        {fx?.status ?? "unavailable"})
                      </p>
                    )}
                    <p className="text-[11px] text-[#8A96A8] font-mono tabular-nums">
                      Ref: {formatUsd(h.reference_price_usd)} · Target:{" "}
                      {formatTimestamp(h.target_at)}
                    </p>
                    <p className="text-[11px] text-[#64748B] font-mono">
                      {h.model_name} ({h.model_version})
                      {h.evaluation_metrics?.rmse !== undefined
                        ? ` · Val RMSE: $${h.evaluation_metrics.rmse.toFixed(5)}`
                        : ""}
                    </p>
                  </div>
                ) : (
                  <div className="mt-3 space-y-1.5">
                    <p className="font-mono text-sm text-[#8A96A8]">Unavailable</p>
                    <p className="text-[11px] text-[#64748B] leading-relaxed">
                      {h.reason ??
                        "Validated model not yet trained on sufficient live historical snapshots."}
                    </p>
                    <p className="text-[11px] font-mono text-[#64748B] tabular-nums">
                      {(() => {
                        const r = readinessByHorizon.get(h.horizon);
                        if (r) {
                          return `Features ${r.sample_count}/${r.required_feature_warmup} · Targets ${r.aligned_target_count}/${r.required_aligned_samples}`;
                        }
                        return `Samples: ${h.available_samples}${
                          h.required_samples_for_training
                            ? ` / ${h.required_samples_for_training} min`
                            : ""
                        }`;
                      })()}
                    </p>
                  </div>
                )}
              </div>
            ))}
          </div>

          <div className="px-5 py-3 border-t border-[#1E2736] bg-[#0D121A]/60 flex flex-wrap items-center justify-between gap-2 text-[11px] text-[#64748B]">
            <p>
              {predictions.disclaimer} Base target: <span className="font-mono">USD</span> (FX
              conversion applied only for display, never mixed into model training).
            </p>
            <span className="font-mono">Checked {formatTimestamp(predictions.generated_at)}</span>
          </div>
        </div>
      )}
    </section>
  );
}
