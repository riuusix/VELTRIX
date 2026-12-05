import type { MarketPriceRecord } from "@/lib/api";

export function parseNumeric(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

export function formatUsd(value: string | number | null | undefined, compact = false): string {
  const n = parseNumeric(value);
  if (n === null) return "Unavailable";
  if (compact) {
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
      notation: "compact",
      maximumFractionDigits: 2,
    }).format(n);
  }
  const maxDigits = n < 1 ? 6 : n < 100 ? 4 : 2;
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: maxDigits,
  }).format(n);
}

export type DisplayCurrency = "USD" | "IDR";

export function formatIdr(value: string | number | null | undefined, compact = false): string {
  const n = parseNumeric(value);
  if (n === null) return "Unavailable";
  if (compact) {
    return new Intl.NumberFormat("id-ID", {
      style: "currency",
      currency: "IDR",
      notation: "compact",
      maximumFractionDigits: 2,
    }).format(n);
  }
  return new Intl.NumberFormat("id-ID", {
    style: "currency",
    currency: "IDR",
    maximumFractionDigits: 0,
  }).format(n);
}

/**
 * Mengonversi nilai base USD ke mata uang display (USD atau IDR dinamis via kurs FX).
 * Tidak melakukan pembulatan sebelum formatting.
 */
export function convertUsdValue(
  usdValue: string | number | null | undefined,
  currency: DisplayCurrency,
  usdIdrRate: number | null
): number | null {
  const usd = parseNumeric(usdValue);
  if (usd === null) return null;
  if (currency === "USD") return usd;
  if (usdIdrRate === null || usdIdrRate <= 0) return null;
  return usd * usdIdrRate;
}

export function formatDisplayCurrency(
  usdValue: string | number | null | undefined,
  currency: DisplayCurrency,
  usdIdrRate: number | null,
  compact = false
): string {
  const converted = convertUsdValue(usdValue, currency, usdIdrRate);
  if (converted === null) return "Unavailable";
  return currency === "USD" ? formatUsd(converted, compact) : formatIdr(converted, compact);
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "Unavailable";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Unavailable";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(d);
}

export function formatShortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

/**
 * Menghitung perubahan harga 24 jam secara jujur hanya jika data historis
 * mencakup rentang >= 20 jam (tidak mengarang angka dari 1 snapshot).
 */
export function compute24hChangePercent(items: MarketPriceRecord[]): number | null {
  if (items.length < 2) return null;
  const latest = items[items.length - 1];
  const latestPrice = parseNumeric(latest.price_usd);
  const latestTs = new Date(latest.bucket_at).getTime();
  if (latestPrice === null || Number.isNaN(latestTs)) return null;

  const targetTs = latestTs - 24 * 60 * 60 * 1000;
  const minSpanMs = 20 * 60 * 60 * 1000;

  let baseline: MarketPriceRecord | null = null;
  let smallestDiff = Infinity;
  for (const item of items) {
    const ts = new Date(item.bucket_at).getTime();
    if (Number.isNaN(ts)) continue;
    if (latestTs - ts < minSpanMs) continue;
    const diff = Math.abs(ts - targetTs);
    if (diff < smallestDiff) {
      smallestDiff = diff;
      baseline = item;
    }
  }

  if (!baseline) return null;
  const basePrice = parseNumeric(baseline.price_usd);
  if (basePrice === null || basePrice <= 0) return null;

  return ((latestPrice - basePrice) / basePrice) * 100;
}
