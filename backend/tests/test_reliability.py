"""Unit tests untuk Phase 5.1: collector reliability, retry, overlap prevention,
graceful shutdown, hourly aggregation, data quality, dan ML readiness.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import threading
import pytest
from fastapi.testclient import TestClient

from app.collector import collect_once, fetch_with_retry, run_forever
from app.main import app, get_repo
from app.providers.coingecko import MarketQuote, ProviderError
from app.readiness import assess_data_quality, assess_ml_readiness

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


class FlakyProvider:
    source = "coingecko"

    def __init__(self, failures_before_ok: int = 1, error_msg: str = "Timeout sementara"):
        self.failures_before_ok = failures_before_ok
        self.error_msg = error_msg
        self.calls = 0

    def fetch_prices(self, ids):
        self.calls += 1
        if self.calls <= self.failures_before_ok:
            raise ProviderError(self.error_msg)
        return [
            MarketQuote(
                provider="coingecko",
                provider_asset_id="the-open-network",
                price_usd=Decimal("1.0"),
                price_idr=Decimal("18000"),
                volume_24h_usd=Decimal("1000"),
                market_cap_usd=Decimal("10000"),
                observed_at=datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc),
                fetched_at=datetime(2026, 12, 1, 20, 0, 5, tzinfo=timezone.utc),
            )
        ]


class LockableRepo:
    def __init__(self, *, lock_available: bool = True):
        self.lock_available = lock_available
        self.lock_held = False
        self.lock_held_during_upsert = False
        self.lock_released = False
        self.runs = []
        self.prices = []
        self.agg_calls = 0

    @contextmanager
    def advisory_lock(self, key: str):
        if self.lock_available:
            self.lock_held = True
        try:
            yield self.lock_available
        finally:
            if self.lock_available:
                self.lock_held = False
                self.lock_released = True

    def start_collector_run(self, source, started_at):
        self.runs.append({"source": source, "status": "running"})
        return len(self.runs)

    def finish_collector_run(self, run_id, *, status, finished_at, records_saved=0, error_message=None):
        self.runs[run_id - 1].update(
            {"status": status, "records_saved": records_saved, "error_message": error_message}
        )

    def list_assets(self, *, active_only=False, provider=None):
        return [ASSET]

    def upsert_market_price(self, **kwargs):
        self.lock_held_during_upsert = self.lock_held
        self.prices.append(kwargs)
        return kwargs

    def aggregate_hourly_candles(self, *, asset_id, source, min_samples=2):
        self.agg_calls += 1
        return 1


def test_retry_succeeds_on_transient_error_and_skips_429():
    flaky = FlakyProvider(failures_before_ok=2, error_msg="Timeout jaringan")
    sleeps = []
    quotes = fetch_with_retry(
        flaky, ["the-open-network"], max_retries=2, backoff_seconds=1.0, sleep_fn=sleeps.append
    )
    assert len(quotes) == 1
    assert flaky.calls == 3
    assert sleeps == [1.0, 2.0]

    # HTTP 429 tidak boleh di-retry agresif
    rate_limited = FlakyProvider(failures_before_ok=5, error_msg="HTTP 429 rate limit")
    with pytest.raises(ProviderError, match="429"):
        fetch_with_retry(
            rate_limited, ["the-open-network"], max_retries=2, sleep_fn=lambda _: None
        )
    assert rate_limited.calls == 1


def test_overlap_prevention_via_advisory_lock():
    busy_repo = LockableRepo(lock_available=False)
    provider = FlakyProvider(failures_before_ok=0)
    res = collect_once(busy_repo, provider, sleep_fn=lambda _: None)
    assert res.status == "skipped_overlap"
    assert provider.calls == 0
    assert busy_repo.runs == []


def test_collect_once_triggers_hourly_aggregation_and_releases_lock():
    repo = LockableRepo(lock_available=True)
    provider = FlakyProvider(failures_before_ok=0)
    res = collect_once(repo, provider, run_hourly_aggregation=True, sleep_fn=lambda _: None)
    assert res.status == "success"
    assert res.records_saved == 1
    assert res.candles_aggregated == 1
    assert repo.agg_calls == 1
    assert repo.lock_held_during_upsert is True
    assert repo.lock_held is False
    assert repo.lock_released is True


def test_advisory_lock_released_even_when_provider_fails():
    repo = LockableRepo(lock_available=True)
    provider = FlakyProvider(failures_before_ok=5, error_msg="HTTP 429 rate limit")
    res = collect_once(repo, provider, sleep_fn=lambda _: None)
    assert res.status == "failed"
    assert repo.lock_held is False
    assert repo.lock_released is True


def test_graceful_shutdown_stops_loop_cleanly():
    repo = LockableRepo(lock_available=True)
    provider = FlakyProvider(failures_before_ok=0)
    stop_event = threading.Event()
    stop_event.set()  # Sudah diminta berhenti sebelum iterasi
    run_forever(60, repo, provider, stop_event=stop_event)
    assert provider.calls == 0


def test_data_quality_detects_gaps_duplicates_and_invalid_prices():
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    rows = [
        {"bucket_at": t0, "price_usd": "1.00", "source": "coingecko"},
        {"bucket_at": t0, "price_usd": "1.01", "source": "coingecko"},  # duplicate
        {"bucket_at": t0 + timedelta(minutes=1), "price_usd": None, "source": "coingecko"},  # invalid
        {"bucket_at": t0 + timedelta(minutes=10), "price_usd": "1.05", "source": "coingecko"},  # gap > 120s
    ]
    runs = [
        {"status": "success", "finished_at": t0 + timedelta(minutes=10)},
        {"status": "failed", "finished_at": t0 + timedelta(minutes=5)},
    ]
    hourly = {"total_candles": 0, "earliest_hour": None, "latest_hour": None, "total_aggregated_samples": 0}

    q = assess_data_quality(
        asset=ASSET,
        raw_rows=rows,
        collector_runs=runs,
        hourly_stats=hourly,
        expected_interval_seconds=60,
    )
    assert q["status"] == "degraded"
    assert q["snapshots"]["valid_usd_count"] == 2
    assert q["snapshots"]["duplicate_count"] == 1
    assert q["snapshots"]["invalid_price_count"] == 1
    assert q["snapshots"]["gap_count"] == 1
    assert q["snapshots"]["largest_gap_seconds"] == 600
    assert q["collector"]["success_rate_pct"] == 50.0
    assert q["collector"]["reliability_sample_sufficient"] is False
    assert q["hourly_aggregation"]["status"] == "no_completed_hours_yet"
    assert q["snapshots"]["median_interval_seconds"] == 600
    assert q["distribution"]["price_min_usd"] == pytest.approx(1.01)
    assert q["distribution"]["price_max_usd"] == pytest.approx(1.05)
    assert q["distribution"]["return_count"] == 1
    assert q["distribution"]["return_outlier_count_3iqr"] == 0


def test_ml_readiness_gating_per_horizon(tmp_path):
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    # 1 snapshot -> semua horizon insufficient_data
    one_row = [{"bucket_at": t0, "price_usd": "0.99", "source": "coingecko"}]
    r_one = assess_ml_readiness(asset=ASSET, raw_rows=one_row, artifacts_dir=tmp_path)
    assert r_one["status"] == "insufficient_data"
    assert all(h["readiness_status"] == "insufficient_data" for h in r_one["horizons"])
    assert all(h["feature_ready"] is False for h in r_one["horizons"])

    # 130 snapshot per jam -> horizon 1H siap training, 7D belum cukup
    many_rows = [
        {"bucket_at": t0 + timedelta(hours=i), "price_usd": str(1.0 + i * 0.001), "source": "test"}
        for i in range(130)
    ]
    r_many = assess_ml_readiness(asset=ASSET, raw_rows=many_rows, artifacts_dir=tmp_path)
    by_h = {h["horizon"]: h for h in r_many["horizons"]}
    assert by_h["1h"]["readiness_status"] == "ready_for_training"
    assert by_h["1h"]["feature_ready"] is True
    assert by_h["7d"]["readiness_status"] == "insufficient_data"


def test_quality_and_readiness_api_endpoints():
    class MockRepo:
        def get_asset_by_symbol(self, symbol):
            return ASSET if symbol.upper() == "GRAM" else None

        def get_price_history(self, asset_id, *, limit=2000):
            return [
                {
                    "bucket_at": datetime(2026, 12, 1, 19, 48, tzinfo=timezone.utc),
                    "price_usd": "0.988752",
                    "source": "coingecko",
                }
            ]

        def get_recent_collector_runs(self, *, limit=100):
            return [
                {
                    "id": 1,
                    "source": "coingecko",
                    "status": "success",
                    "finished_at": datetime(2026, 12, 1, 19, 48, tzinfo=timezone.utc),
                }
            ]

        def get_hourly_candle_stats(self, asset_id):
            return {
                "total_candles": 0,
                "earliest_hour": None,
                "latest_hour": None,
                "total_aggregated_samples": 0,
            }

    app.dependency_overrides[get_repo] = lambda: MockRepo()
    try:
        client = TestClient(app)
        rq = client.get("/api/data/quality?symbol=GRAM")
        assert rq.status_code == 200
        assert rq.json()["status"] == "insufficient_data"
        assert rq.json()["collector"]["success_rate_pct"] == 100.0

        rr = client.get("/api/ml/readiness?symbol=GRAM")
        assert rr.status_code == 200
        assert rr.json()["status"] == "insufficient_data"
        assert len(rr.json()["horizons"]) == 3
    finally:
        app.dependency_overrides.clear()
