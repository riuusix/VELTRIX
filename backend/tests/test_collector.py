"""Unit tests untuk collector & seed identitas aset native GRAM."""

from datetime import datetime, timezone
from decimal import Decimal

from app.collector import collect_once, truncate_to_minute_utc
from app.providers.coingecko import MarketQuote, ProviderError
from app.seed_assets import DEFAULT_GRAM_ASSET


class FakeRepo:
    def __init__(self, assets):
        self.assets = assets
        self.runs = {}
        self.prices = []
        self._next_run_id = 1

    def start_collector_run(self, source, started_at):
        run_id = self._next_run_id
        self._next_run_id += 1
        self.runs[run_id] = {
            "source": source,
            "started_at": started_at,
            "finished_at": None,
            "status": "running",
            "records_saved": 0,
            "error_message": None,
        }
        return run_id

    def finish_collector_run(self, run_id, *, status, finished_at, records_saved=0, error_message=None):
        self.runs[run_id].update(
            {
                "status": status,
                "finished_at": finished_at,
                "records_saved": records_saved,
                "error_message": error_message,
            }
        )

    def list_assets(self, *, active_only=False, provider=None):
        return self.assets

    def upsert_market_price(self, **kwargs):
        self.prices.append(kwargs)
        return kwargs


class FakeProvider:
    source = "coingecko"

    def __init__(self, quotes=None, error=None):
        self.quotes = quotes or []
        self.error = error

    def fetch_prices(self, provider_asset_ids):
        if self.error:
            raise self.error
        return self.quotes


def test_default_gram_asset_identity_is_native_ton():
    assert DEFAULT_GRAM_ASSET["symbol"] == "GRAM"
    assert DEFAULT_GRAM_ASSET["name"] == "Gram"
    assert DEFAULT_GRAM_ASSET["network"] == "ton"
    assert DEFAULT_GRAM_ASSET["contract_address"] is None
    assert DEFAULT_GRAM_ASSET["provider"] == "coingecko"
    assert DEFAULT_GRAM_ASSET["provider_asset_id"] == "the-open-network"
    assert DEFAULT_GRAM_ASSET["is_active"] is True


def test_truncate_to_minute_utc():
    dt = datetime(2026, 12, 2, 2, 15, 47, 123456, tzinfo=timezone.utc)
    assert truncate_to_minute_utc(dt) == datetime(2026, 12, 2, 2, 15, 0, tzinfo=timezone.utc)


def test_collect_once_success_records_run_and_price():
    repo = FakeRepo(
        assets=[{"id": 1, "provider": "coingecko", "provider_asset_id": "the-open-network"}]
    )
    fetched_at = datetime(2026, 12, 2, 2, 15, 30, tzinfo=timezone.utc)
    observed_at = datetime(2026, 12, 2, 2, 14, 55, tzinfo=timezone.utc)
    provider = FakeProvider(
        quotes=[
            MarketQuote(
                provider="coingecko",
                provider_asset_id="the-open-network",
                price_usd=Decimal("1.02"),
                price_idr=Decimal("18500"),
                volume_24h_usd=Decimal("50000000"),
                market_cap_usd=Decimal("2800000000"),
                observed_at=observed_at,
                fetched_at=fetched_at,
            )
        ]
    )

    result = collect_once(repo, provider)
    assert result.status == "success"
    assert result.records_saved == 1
    assert repo.runs[result.run_id]["status"] == "success"
    assert repo.runs[result.run_id]["finished_at"] is not None
    assert len(repo.prices) == 1
    assert repo.prices[0]["bucket_at"] == datetime(2026, 12, 2, 2, 14, 0, tzinfo=timezone.utc)
    assert repo.prices[0]["fetched_at"] == fetched_at


def test_collect_once_provider_failure_is_logged_and_not_crashing():
    repo = FakeRepo(
        assets=[{"id": 1, "provider": "coingecko", "provider_asset_id": "the-open-network"}]
    )
    provider = FakeProvider(error=ProviderError("CoinGecko rate limit tercapai (HTTP 429)."))

    result = collect_once(repo, provider)
    assert result.status == "failed"
    assert result.records_saved == 0
    assert "429" in (result.error_message or "")
    assert repo.runs[result.run_id]["status"] == "failed"
    assert repo.runs[result.run_id]["finished_at"] is not None
    assert len(repo.prices) == 0
