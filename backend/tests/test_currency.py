"""Unit tests untuk Dynamic Currency System (konversi, cache, stale fallback, error, API)."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import httpx
import pytest
from fastapi.testclient import TestClient

from app.currency import (
    CurrencyProviderError,
    CurrencyRateService,
    ExchangeRateQuote,
    FrankfurterRateProvider,
    convert_usd_to_quote,
)
from app.main import app, get_currency_service


class StubRateProvider:
    source = "stub_fx"

    def __init__(self, rate: Decimal | None = Decimal("16500"), error: Exception | None = None):
        self.rate = rate
        self.error = error
        self.calls = 0

    def fetch_rate(self, base: str, quote: str) -> ExchangeRateQuote:
        self.calls += 1
        if self.error:
            raise self.error
        assert self.rate is not None
        return ExchangeRateQuote(
            base=base,
            quote=quote,
            rate=self.rate,
            source=self.source,
            last_updated="2026-12-01",
            fetched_at=datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc),
        )


def test_usd_conversion_precision_and_rate_change():
    # Tanpa pembulatan dini: 0.988752 * 18361 = 18154.475472
    idr_1 = convert_usd_to_quote(Decimal("0.988752"), Decimal("18361"))
    assert idr_1 == Decimal("18154.475472")

    # Perubahan kurs mengubah hasil IDR tanpa mengubah base USD
    idr_2 = convert_usd_to_quote(Decimal("0.988752"), Decimal("17000"))
    assert idr_2 == Decimal("16808.784000")
    assert idr_1 != idr_2

    # Input None / invalid -> None
    assert convert_usd_to_quote(None, Decimal("18000")) is None
    assert convert_usd_to_quote(Decimal("1.0"), None) is None
    assert convert_usd_to_quote(Decimal("1.0"), Decimal("-1")) is None


def test_cache_freshness_and_stale_fallback():
    provider = StubRateProvider(rate=Decimal("18361"))
    svc = CurrencyRateService(provider=provider, cache_ttl_seconds=3600)

    t0 = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
    r1 = svc.get_rate("USD", "IDR", now=t0)
    assert r1["status"] == "fresh"
    assert r1["rate"] == "18361"
    assert r1["cache"]["hit"] is False
    assert provider.calls == 1

    # Dalam TTL -> cache hit, tidak memanggil provider ulang
    r2 = svc.get_rate("USD", "IDR", now=t0 + timedelta(minutes=30))
    assert r2["status"] == "fresh"
    assert r2["cache"]["hit"] is True
    assert provider.calls == 1

    # Lewat TTL dan provider gagal -> stale fallback (BUKAN fresh)
    provider.error = CurrencyProviderError("Timeout provider")
    r3 = svc.get_rate("USD", "IDR", now=t0 + timedelta(hours=2))
    assert r3["status"] == "stale"
    assert r3["rate"] == "18361"
    assert r3["cache"]["hit"] is True
    assert "Timeout" in r3["error"]
    assert provider.calls == 2


def test_unavailable_when_no_cache_and_provider_fails():
    provider = StubRateProvider(error=CurrencyProviderError("HTTP 503"))
    svc = CurrencyRateService(provider=provider, cache_ttl_seconds=3600)

    res = svc.get_rate("USD", "IDR")
    assert res["status"] == "unavailable"
    assert res["rate"] is None
    assert "503" in res["error"]


def test_frankfurter_provider_timeout_and_invalid_response(monkeypatch):
    def fake_timeout(*args, **kwargs):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr(httpx.Client, "get", fake_timeout)
    provider = FrankfurterRateProvider(timeout=1.0)
    with pytest.raises(CurrencyProviderError, match="Timeout"):
        provider.fetch_rate("USD", "IDR")

    class BadResponse:
        status_code = 200

        def json(self):
            return {"base": "USD", "rates": {"IDR": -100}}

    monkeypatch.setattr(httpx.Client, "get", lambda *a, **k: BadResponse())
    with pytest.raises(CurrencyProviderError, match="positif"):
        provider.fetch_rate("USD", "IDR")


def test_currency_rates_api_endpoint():
    svc = CurrencyRateService(provider=StubRateProvider(rate=Decimal("18361")))
    app.dependency_overrides[get_currency_service] = lambda: svc
    try:
        client = TestClient(app)
        res = client.get("/api/currency/rates?base=USD&quote=IDR")
        assert res.status_code == 200
        body = res.json()
        assert body["base"] == "USD"
        assert body["quote"] == "IDR"
        assert body["rate"] == "18361"
        assert body["status"] == "fresh"
        assert body["source"] == "stub_fx"
    finally:
        app.dependency_overrides.clear()
