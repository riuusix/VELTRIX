"""VELTRIX Phase 4 — Pure-Python Technical Indicators & Market Analysis Engine.

Seluruh perhitungan berbasis periodic market snapshots (bukan exchange OHLCV).
Tidak menggunakan dependency eksternal tambahan (hanya Python standard library).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
import statistics
from typing import Any

# Ambang minimum jumlah snapshot untuk setiap metrik
MIN_SMA_7 = 7
MIN_SMA_20 = 20
MIN_SMA_50 = 50
MIN_EMA_7 = 7
MIN_EMA_20 = 20
MIN_EMA_50 = 50
MIN_RSI_14 = 15  # 14 selisih harga membutuhkan 15 titik harga
MIN_MACD = 34    # EMA(26) mulai di indeks 25 + 9 titik untuk Signal EMA(9) = 34
MIN_TREND = 20   # Menggunakan EMA 7 vs EMA 20
MIN_VOLATILITY = 10  # 9 return antar-snapshot untuk sample stdev
MIN_MOMENTUM = 15    # Menggunakan RSI 14 (opsional dikuatkan MACD)

TREND_DEADBAND_PCT = 0.25  # ±0.25% spread EMA7 vs EMA20 untuk menghindari noise


@dataclass(frozen=True)
class PricePoint:
    bucket_at: datetime
    price: float
    source: str


def _parse_utc_timestamp(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _parse_positive_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num) or num <= 0:
        return None
    return num


def prepare_price_series(rows: list[dict[str, Any]]) -> list[PricePoint]:
    """Membersihkan, mengurutkan kronologis, dan mendeduplikasi snapshot harga."""
    deduped: dict[datetime, PricePoint] = {}
    for row in rows:
        ts = _parse_utc_timestamp(row.get("bucket_at"))
        price = _parse_positive_float(row.get("price_usd"))
        if ts is None or price is None:
            continue
        source = str(row.get("source") or "unknown")
        # Jika ada duplikasi bucket_at, pertahankan nilai terakhir (selaras upsert DB)
        deduped[ts] = PricePoint(bucket_at=ts, price=price, source=source)

    return [deduped[ts] for ts in sorted(deduped.keys())]


def compute_sma(prices: list[float], period: int) -> float | None:
    if period <= 0 or len(prices) < period:
        return None
    window = prices[-period:]
    return sum(window) / period


def compute_ema_series(prices: list[float], period: int) -> list[float]:
    """Menghitung seri EMA standar dengan seed SMA(period) dan k = 2 / (period + 1)."""
    if period <= 0 or len(prices) < period:
        return []
    k = 2.0 / (period + 1)
    ema = sum(prices[:period]) / period
    series = [ema]
    for price in prices[period:]:
        ema = (price * k) + (ema * (1.0 - k))
        series.append(ema)
    return series


def compute_ema(prices: list[float], period: int) -> float | None:
    series = compute_ema_series(prices, period)
    return series[-1] if series else None


def compute_rsi(prices: list[float], period: int = 14) -> float | None:
    """Menghitung Wilder's RSI(14). Membutuhkan minimal period + 1 titik harga."""
    if period <= 0 or len(prices) < period + 1:
        return None

    deltas = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(deltas)):
        avg_gain = ((avg_gain * (period - 1)) + gains[i]) / period
        avg_loss = ((avg_loss * (period - 1)) + losses[i]) / period

    if avg_gain == 0.0 and avg_loss == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_macd(
    prices: list[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> dict[str, float] | None:
    """Menghitung MACD(12, 26, 9): macd_line, signal_line, histogram."""
    min_needed = slow + signal - 1
    if len(prices) < min_needed:
        return None

    ema_fast_series = compute_ema_series(prices, fast)
    ema_slow_series = compute_ema_series(prices, slow)
    # Selaraskan indeks: ema_slow_series[0] ada di indeks (slow - 1),
    # sedangkan ema_fast_series[0] ada di indeks (fast - 1).
    offset = slow - fast
    macd_series = [
        ema_fast_series[offset + i] - ema_slow_series[i]
        for i in range(len(ema_slow_series))
    ]
    signal_series = compute_ema_series(macd_series, signal)
    if not signal_series:
        return None

    macd_val = macd_series[-1]
    signal_val = signal_series[-1]
    return {
        "macd_line": round(macd_val, 8),
        "signal_line": round(signal_val, 8),
        "histogram": round(macd_val - signal_val, 8),
    }


def _indicator_entry(value: Any, sample_count: int, required: int) -> dict[str, Any]:
    if value is None:
        return {
            "status": "insufficient_data",
            "value": None,
            "required_samples": required,
            "available_samples": sample_count,
        }
    return {
        "status": "ok",
        "value": round(value, 8) if isinstance(value, float) else value,
        "required_samples": required,
        "available_samples": sample_count,
    }


def compute_indicators(points: list[PricePoint]) -> dict[str, Any]:
    prices = [p.price for p in points]
    n = len(prices)

    sma_7 = compute_sma(prices, 7)
    sma_20 = compute_sma(prices, 20)
    sma_50 = compute_sma(prices, 50)
    ema_7 = compute_ema(prices, 7)
    ema_20 = compute_ema(prices, 20)
    ema_50 = compute_ema(prices, 50)
    rsi_14 = compute_rsi(prices, 14)
    macd = compute_macd(prices, 12, 26, 9)

    return {
        "sma": {
            "7": _indicator_entry(sma_7, n, MIN_SMA_7),
            "20": _indicator_entry(sma_20, n, MIN_SMA_20),
            "50": _indicator_entry(sma_50, n, MIN_SMA_50),
        },
        "ema": {
            "7": _indicator_entry(ema_7, n, MIN_EMA_7),
            "20": _indicator_entry(ema_20, n, MIN_EMA_20),
            "50": _indicator_entry(ema_50, n, MIN_EMA_50),
        },
        "rsi_14": _indicator_entry(rsi_14, n, MIN_RSI_14),
        "macd_12_26_9": _indicator_entry(macd, n, MIN_MACD),
    }


def classify_trend(points: list[PricePoint], indicators: dict[str, Any]) -> dict[str, Any]:
    n = len(points)
    ema_7 = indicators["ema"]["7"]["value"]
    ema_20 = indicators["ema"]["20"]["value"]

    if n < MIN_TREND or ema_7 is None or ema_20 is None or ema_20 == 0:
        return {
            "status": "insufficient_data",
            "classification": "Insufficient Data",
            "ema_spread_pct": None,
            "required_samples": MIN_TREND,
            "available_samples": n,
            "basis": "EMA 7 vs EMA 20 with ±0.25% deadband",
        }

    latest_price = points[-1].price
    spread_pct = ((ema_7 - ema_20) / ema_20) * 100.0

    if spread_pct > TREND_DEADBAND_PCT and latest_price >= ema_20:
        label = "Bullish"
    elif spread_pct < -TREND_DEADBAND_PCT and latest_price <= ema_20:
        label = "Bearish"
    else:
        label = "Sideways"

    return {
        "status": "ok",
        "classification": label,
        "ema_spread_pct": round(spread_pct, 4),
        "required_samples": MIN_TREND,
        "available_samples": n,
        "basis": "EMA 7 vs EMA 20 with ±0.25% deadband",
    }


def compute_volatility(points: list[PricePoint], window: int = 50) -> dict[str, Any]:
    n = len(points)
    if n < MIN_VOLATILITY:
        return {
            "status": "insufficient_data",
            "level": "Insufficient Data",
            "period_volatility_pct": None,
            "price_range_pct": None,
            "window_samples": n,
            "required_samples": MIN_VOLATILITY,
            "available_samples": n,
            "basis": "Sample stdev of snapshot-to-snapshot percentage returns",
        }

    recent = [p.price for p in points[-window:]]
    returns_pct = [
        ((recent[i] - recent[i - 1]) / recent[i - 1]) * 100.0
        for i in range(1, len(recent))
    ]
    vol_pct = statistics.stdev(returns_pct)
    min_p = min(recent)
    max_p = max(recent)
    range_pct = ((max_p - min_p) / min_p) * 100.0

    if vol_pct < 0.5:
        level = "Low"
    elif vol_pct < 2.0:
        level = "Moderate"
    else:
        level = "High"

    return {
        "status": "ok",
        "level": level,
        "period_volatility_pct": round(vol_pct, 4),
        "price_range_pct": round(range_pct, 4),
        "window_samples": len(recent),
        "required_samples": MIN_VOLATILITY,
        "available_samples": n,
        "basis": "Sample stdev of snapshot-to-snapshot percentage returns",
    }


def classify_momentum(points: list[PricePoint], indicators: dict[str, Any]) -> dict[str, Any]:
    n = len(points)
    rsi = indicators["rsi_14"]["value"]
    macd_val = indicators["macd_12_26_9"]["value"]
    histogram = macd_val["histogram"] if isinstance(macd_val, dict) else None

    if n < MIN_MOMENTUM or rsi is None:
        return {
            "status": "insufficient_data",
            "classification": "Insufficient Data",
            "rsi_14": None,
            "macd_histogram": None,
            "required_samples": MIN_MOMENTUM,
            "available_samples": n,
            "basis": "RSI(14) thresholds (<=45 Negative, >=55 Positive) confirmed by MACD histogram when available",
        }

    if rsi >= 55.0 and (histogram is None or histogram >= 0.0):
        label = "Positive"
    elif rsi <= 45.0 and (histogram is None or histogram <= 0.0):
        label = "Negative"
    else:
        label = "Neutral"

    return {
        "status": "ok",
        "classification": label,
        "rsi_14": round(rsi, 4),
        "macd_histogram": histogram,
        "required_samples": MIN_MOMENTUM,
        "available_samples": n,
        "basis": "RSI(14) thresholds (<=45 Negative, >=55 Positive) confirmed by MACD histogram when available",
    }


def build_market_summary(
    *,
    symbol: str,
    points: list[PricePoint],
    trend: dict[str, Any],
    volatility: dict[str, Any],
    momentum: dict[str, Any],
) -> str:
    n = len(points)
    if n == 0:
        return (
            f"No historical periodic snapshots are available for {symbol}. "
            "Run the collector to begin market analysis."
        )

    parts: list[str] = [
        f"Based on {n} periodic market snapshot{'s' if n != 1 else ''} for {symbol} "
        "(not exchange OHLCV):"
    ]

    if trend["status"] == "ok":
        parts.append(
            f"Trend is {trend['classification']} "
            f"(EMA 7 vs EMA 20 spread: {trend['ema_spread_pct']:+.2f}%)."
        )
    else:
        parts.append(f"Trend requires at least {MIN_TREND} snapshots ({n}/{MIN_TREND}).")

    if momentum["status"] == "ok":
        parts.append(
            f"Momentum is {momentum['classification']} (RSI 14: {momentum['rsi_14']:.1f})."
        )
    else:
        parts.append(f"Momentum requires at least {MIN_MOMENTUM} snapshots ({n}/{MIN_MOMENTUM}).")

    if volatility["status"] == "ok":
        parts.append(
            f"Volatility is {volatility['level']} "
            f"(snapshot return stdev: {volatility['period_volatility_pct']:.2f}%)."
        )
    else:
        parts.append(
            f"Volatility requires at least {MIN_VOLATILITY} snapshots ({n}/{MIN_VOLATILITY})."
        )

    return " ".join(parts)


def classify_market_condition(
    trend: dict[str, Any],
    volatility: dict[str, Any],
    momentum: dict[str, Any],
) -> dict[str, Any]:
    """Klasifikasi kondisi pasar deterministik berbasis indikator aktual (bukan kepastian).

    Prioritas aturan:
    1. High Volatility bila volatilitas return terukur 'High' (>= 2.0%).
    2. Bullish / Bearish bila trend EMA 7/20 terukur tegas.
    3. Low Volatility bila trend Sideways (atau belum cukup untuk EMA 20) dengan volatilitas 'Low' (< 0.5%).
    4. Sideways bila trend Sideways dengan volatilitas Moderate.
    5. Insufficient Data bila indikator belum memenuhi sampel minimum.
    """
    vol_ok = volatility["status"] == "ok"
    trend_ok = trend["status"] == "ok"
    vol_level = volatility.get("level")
    trend_label = trend.get("classification")

    if vol_ok and vol_level == "High":
        label = "High Volatility"
        status = "ok"
    elif trend_ok and trend_label in ("Bullish", "Bearish"):
        label = trend_label
        status = "ok"
    elif trend_ok and trend_label == "Sideways":
        label = "Low Volatility" if (vol_ok and vol_level == "Low") else "Sideways"
        status = "ok"
    elif vol_ok and vol_level == "Low":
        label = "Low Volatility"
        status = "ok"
    else:
        label = "Insufficient Data"
        status = "insufficient_data"

    return {
        "status": status,
        "classification": label,
        "signals_used": {
            "trend": trend_label,
            "volatility": vol_level,
            "momentum": momentum.get("classification"),
        },
        "basis": "Deterministic combination of Volatility (stdev), Trend (EMA 7/20), and Momentum (RSI 14)",
    }


def analyze_market(asset: dict[str, Any], raw_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Menjalankan seluruh analisis pasar dari 1 hasil query histori."""
    points = prepare_price_series(raw_rows)
    indicators = compute_indicators(points)
    trend = classify_trend(points, indicators)
    volatility = compute_volatility(points)
    momentum = classify_momentum(points, indicators)
    market_condition = classify_market_condition(trend, volatility, momentum)

    n = len(points)
    if n == 0:
        overall_status = "unavailable"
    elif (
        trend["status"] == "ok"
        and volatility["status"] == "ok"
        and momentum["status"] == "ok"
    ):
        overall_status = "ok"
    else:
        overall_status = "insufficient_data"

    summary_text = build_market_summary(
        symbol=str(asset.get("symbol", "GRAM")),
        points=points,
        trend=trend,
        volatility=volatility,
        momentum=momentum,
    )

    return {
        "asset": asset,
        "status": overall_status,
        "data_basis": "periodic_market_snapshots",
        "source": points[-1].source if points else asset.get("provider"),
        "sample_count": n,
        "earliest_bucket_at": points[0].bucket_at.isoformat() if points else None,
        "latest_bucket_at": points[-1].bucket_at.isoformat() if points else None,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "market_condition": market_condition,
        "indicators": indicators,
        "trend": trend,
        "volatility": volatility,
        "momentum": momentum,
        "summary": summary_text,
    }
