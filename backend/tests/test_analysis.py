"""Unit tests untuk Market Analysis Engine (indikator teknikal, edge cases, dan endpoint)."""

from datetime import datetime, timedelta, timezone
import math
import pytest
from fastapi.testclient import TestClient

from app.analysis import (
    analyze_market,
    classify_market_condition,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
    prepare_price_series,
)
from app.main import app, get_repo

ASSET = {
    "id": 1,
    "symbol": "GRAM",
    "name": "Gram",
    "network": "ton",
    "contract_address": None,
    "provider": "coingecko",
    "provider_asset_id": "the-open-network",
    "is_active": True,
}


def _make_rows(prices: list[float], start: datetime | None = None) -> list[dict]:
    base = start or datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    return [
        {
            "bucket_at": base + timedelta(minutes=i),
            "price_usd": p,
            "source": "coingecko",
        }
        for i, p in enumerate(prices)
    ]


def test_sma_and_ema_manual_verification():
    # Dataset 7 titik: [10, 11, 12, 13, 14, 15, 16] -> SMA(7) = 13.0, EMA(7) seed = 13.0
    prices_7 = [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0]
    assert compute_sma(prices_7, 7) == pytest.approx(13.0)
    assert compute_ema(prices_7, 7) == pytest.approx(13.0)

    # Tambah titik ke-8 = 20.0 -> k = 2/(7+1) = 0.25 -> EMA = 20*0.25 + 13*0.75 = 14.75
    prices_8 = prices_7 + [20.0]
    assert compute_sma(prices_8, 7) == pytest.approx(sum(prices_8[-7:]) / 7)
    assert compute_ema(prices_8, 7) == pytest.approx(14.75)

    # Data kurang dari periode -> None
    assert compute_sma(prices_7[:6], 7) is None
    assert compute_ema(prices_7[:6], 7) is None


def test_rsi_rising_falling_flat_and_mixed():
    # Kurang dari 15 titik -> None
    assert compute_rsi([1.0] * 14, 14) is None

    # Selalu naik (15 titik) -> RSI = 100.0
    rising = [10.0 + i for i in range(15)]
    assert compute_rsi(rising, 14) == pytest.approx(100.0)

    # Selalu turun (15 titik) -> RSI = 0.0
    falling = [30.0 - i for i in range(15)]
    assert compute_rsi(falling, 14) == pytest.approx(0.0)

    # Datar / tidak berubah (15 titik) -> RSI = 50.0
    flat = [1.0] * 15
    assert compute_rsi(flat, 14) == pytest.approx(50.0)

    # Campuran terverifikasi manual: 7 naik (+2) dan 7 turun (-1)
    # avg_gain = 14/14 = 1.0, avg_loss = 7/14 = 0.5 -> RS = 2.0 -> RSI = 100 - 100/3 = 66.6667
    mixed = [100.0]
    for i in range(14):
        mixed.append(mixed[-1] + (2.0 if i % 2 == 0 else -1.0))
    assert compute_rsi(mixed, 14) == pytest.approx(100.0 - (100.0 / 3.0), rel=1e-6)


def test_macd_minimum_samples_and_values():
    # Kurang dari 34 titik -> None
    assert compute_macd([1.0 + i * 0.01 for i in range(33)]) is None

    # Harga datar (34 titik) -> MACD = 0, Signal = 0, Histogram = 0
    flat_macd = compute_macd([2.0] * 34)
    assert flat_macd is not None
    assert flat_macd["macd_line"] == pytest.approx(0.0)
    assert flat_macd["signal_line"] == pytest.approx(0.0)
    assert flat_macd["histogram"] == pytest.approx(0.0)

    # Tren naik linear (50 titik) -> EMA12 > EMA26 -> MACD > 0, Signal > 0
    uptrend = [1.0 + i * 0.05 for i in range(50)]
    up_macd = compute_macd(uptrend)
    assert up_macd is not None
    assert up_macd["macd_line"] > 0
    assert up_macd["signal_line"] > 0


def test_prepare_series_sorts_deduplicates_and_skips_invalid():
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 12, 1, 10, 1, tzinfo=timezone.utc)
    t2 = datetime(2026, 12, 1, 10, 2, tzinfo=timezone.utc)

    dirty_rows = [
        {"bucket_at": t2, "price_usd": "1.20", "source": "coingecko"},
        {"bucket_at": t0, "price_usd": "1.00", "source": "coingecko"},
        {"bucket_at": t1, "price_usd": None, "source": "coingecko"},          # missing
        {"bucket_at": t1, "price_usd": -0.5, "source": "coingecko"},          # negative
        {"bucket_at": t1, "price_usd": math.nan, "source": "coingecko"},      # NaN
        {"bucket_at": t1, "price_usd": "1.10", "source": "coingecko"},        # valid
        {"bucket_at": t1, "price_usd": "1.15", "source": "coingecko"},        # duplicate -> keep latest
    ]

    points = prepare_price_series(dirty_rows)
    assert [p.bucket_at for p in points] == [t0, t1, t2]
    assert [p.price for p in points] == [1.0, 1.15, 1.2]


def test_analyze_market_empty_and_insufficient_data():
    empty = analyze_market(ASSET, [])
    assert empty["status"] == "unavailable"
    assert empty["sample_count"] == 0
    assert empty["data_basis"] == "periodic_market_snapshots"

    single = analyze_market(ASSET, _make_rows([0.988752]))
    assert single["status"] == "insufficient_data"
    assert single["sample_count"] == 1
    assert single["trend"]["classification"] == "Insufficient Data"
    assert single["volatility"]["level"] == "Insufficient Data"
    assert single["momentum"]["classification"] == "Insufficient Data"
    assert single["indicators"]["sma"]["7"]["status"] == "insufficient_data"
    assert single["indicators"]["rsi_14"]["status"] == "insufficient_data"
    assert single["indicators"]["macd_12_26_9"]["status"] == "insufficient_data"


def test_analyze_market_bullish_and_bearish_full_dataset():
    bullish_prices = [1.0 + i * 0.02 for i in range(60)]
    res_bull = analyze_market(ASSET, _make_rows(bullish_prices))
    assert res_bull["status"] == "ok"
    assert res_bull["trend"]["classification"] == "Bullish"
    assert res_bull["momentum"]["classification"] == "Positive"
    assert res_bull["volatility"]["status"] == "ok"
    assert res_bull["indicators"]["sma"]["50"]["status"] == "ok"
    assert res_bull["indicators"]["macd_12_26_9"]["status"] == "ok"

    bearish_prices = [3.0 - i * 0.02 for i in range(60)]
    res_bear = analyze_market(ASSET, _make_rows(bearish_prices))
    assert res_bear["status"] == "ok"
    assert res_bear["trend"]["classification"] == "Bearish"
    assert res_bear["momentum"]["classification"] == "Negative"

    sideways_prices = [1.0 + (0.0005 if i % 2 == 0 else -0.0005) for i in range(60)]
    res_side = analyze_market(ASSET, _make_rows(sideways_prices))
    assert res_side["status"] == "ok"
    assert res_side["trend"]["classification"] == "Sideways"
    assert res_side["volatility"]["level"] == "Low"
    assert res_side["market_condition"]["classification"] == "Low Volatility"
    assert res_bull["market_condition"]["classification"] == "Bullish"
    assert res_bear["market_condition"]["classification"] == "Bearish"


def test_classify_market_condition_all_regimes():
    assert classify_market_condition(
        {"status": "insufficient_data", "classification": "Insufficient Data"},
        {"status": "insufficient_data", "level": "Insufficient Data"},
        {"status": "insufficient_data", "classification": "Insufficient Data"},
    )["classification"] == "Insufficient Data"
    assert classify_market_condition(
        {"status": "ok", "classification": "Bullish"},
        {"status": "ok", "level": "High"},
        {"status": "ok", "classification": "Positive"},
    )["classification"] == "High Volatility"
    assert classify_market_condition(
        {"status": "ok", "classification": "Bullish"},
        {"status": "ok", "level": "Moderate"},
        {"status": "ok", "classification": "Positive"},
    )["classification"] == "Bullish"
    assert classify_market_condition(
        {"status": "ok", "classification": "Bearish"},
        {"status": "ok", "level": "Moderate"},
        {"status": "ok", "classification": "Negative"},
    )["classification"] == "Bearish"
    assert classify_market_condition(
        {"status": "ok", "classification": "Sideways"},
        {"status": "ok", "level": "Low"},
        {"status": "ok", "classification": "Neutral"},
    )["classification"] == "Low Volatility"
    assert classify_market_condition(
        {"status": "ok", "classification": "Sideways"},
        {"status": "ok", "level": "Moderate"},
        {"status": "ok", "classification": "Neutral"},
    )["classification"] == "Sideways"


class _MockAnalysisRepo:
    def __init__(self, rows):
        self._rows = rows

    def get_asset_by_symbol(self, symbol):
        return ASSET if symbol.upper() == "GRAM" else None

    def get_price_history(self, asset_id, *, limit=500):
        return self._rows


def test_analysis_api_endpoints():
    app.dependency_overrides[get_repo] = lambda: _MockAnalysisRepo(_make_rows([0.99]))
    try:
        client = TestClient(app)
        for path in [
            "/api/analysis/indicators?symbol=GRAM",
            "/api/analysis/trend?symbol=GRAM",
            "/api/analysis/volatility?symbol=GRAM",
            "/api/analysis/summary?symbol=GRAM",
        ]:
            r = client.get(path)
            assert r.status_code == 200
            body = r.json()
            assert body["status"] == "insufficient_data"
            assert body["data_basis"] == "periodic_market_snapshots"
            assert body["sample_count"] == 1
    finally:
        app.dependency_overrides.clear()
