"""Unit tests untuk CoinGecko provider adapter."""

from datetime import datetime, timezone
from decimal import Decimal
import pytest

from app.providers.coingecko import ProviderError, parse_simple_price_response


def test_parse_valid_the_open_network_payload():
    fetched_at = datetime(2026, 12, 2, 1, 0, 15, tzinfo=timezone.utc)
    payload = {
        "the-open-network": {
            "usd": 0.989709,
            "idr": 18184.23,
            "usd_24h_vol": 63093668.8675,
            "usd_market_cap": 2871940815.48,
            "last_updated_at": 1796152261,
        }
    }

    quotes = parse_simple_price_response(payload, ["the-open-network"], fetched_at)
    assert len(quotes) == 1
    q = quotes[0]
    assert q.provider == "coingecko"
    assert q.provider_asset_id == "the-open-network"
    assert q.price_usd == Decimal("0.989709")
    assert q.price_idr == Decimal("18184.23")
    assert q.volume_24h_usd == Decimal("63093668.8675")
    assert q.market_cap_usd == Decimal("2871940815.48")
    assert q.observed_at == datetime.fromtimestamp(1796152261, tz=timezone.utc)
    assert q.fetched_at == fetched_at


def test_parse_allows_nullable_optional_metrics():
    fetched_at = datetime(2026, 12, 2, 1, 0, 15, tzinfo=timezone.utc)
    payload = {
        "the-open-network": {
            "usd": 1.25,
            "idr": None,
            "usd_24h_vol": None,
            "usd_market_cap": None,
            "last_updated_at": None,
        }
    }
    quotes = parse_simple_price_response(payload, ["the-open-network"], fetched_at)
    assert len(quotes) == 1
    assert quotes[0].price_usd == Decimal("1.25")
    assert quotes[0].price_idr is None
    assert quotes[0].volume_24h_usd is None
    assert quotes[0].market_cap_usd is None
    assert quotes[0].observed_at is None


def test_parse_rejects_negative_price():
    fetched_at = datetime(2026, 12, 2, 1, 0, 15, tzinfo=timezone.utc)
    payload = {"the-open-network": {"usd": -1.5}}
    with pytest.raises(ProviderError):
        parse_simple_price_response(payload, ["the-open-network"], fetched_at)


def test_parse_rejects_non_dict_payload():
    fetched_at = datetime(2026, 12, 2, 1, 0, 15, tzinfo=timezone.utc)
    with pytest.raises(ProviderError):
        parse_simple_price_response(["invalid"], ["the-open-network"], fetched_at)
