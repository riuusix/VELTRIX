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


def test_internal_collect_endpoint_auth_validation_idempotency_and_failure(monkeypatch):
    from contextlib import contextmanager
    from dataclasses import replace
    from fastapi.testclient import TestClient
    import app.main as app_main

    class _CloudFakeRepo(FakeRepo):
        def __init__(self, *, lock_acquired: bool = True, fail_upsert: bool = False, fail_agg: bool = False):
            super().__init__(
                assets=[{"id": 1, "provider": "coingecko", "provider_asset_id": "the-open-network"}]
            )
            self._lock_acquired = lock_acquired
            self._fail_upsert = fail_upsert
            self._fail_agg = fail_agg
            self.agg_calls: list[dict] = []

        @contextmanager
        def advisory_lock(self, key: str):
            yield self._lock_acquired

        def upsert_market_price(self, **kwargs):
            if self._fail_upsert:
                raise RuntimeError("DB write error")
            super().upsert_market_price(**kwargs)

        def aggregate_hourly_candles(self, *, asset_id: int, source: str = "coingecko", min_samples: int = 2) -> int:
            self.agg_calls.append({"asset_id": asset_id, "source": source, "min_samples": min_samples})
            if self._fail_agg:
                raise RuntimeError("Hourly aggregation error")
            return 1

    valid_payload = {
        "provider": "coingecko",
        "provider_asset_id": "the-open-network",
        "price_usd": 0.801234,
        "price_idr": 14750.5,
        "volume_24h_usd": 42670000,
        "market_cap_usd": 2330000000,
        "observed_at": "2026-12-07T11:35:45Z",
        "fetched_at": "2026-12-07T11:36:00Z",
    }

    repo = _CloudFakeRepo()
    app_main.app.dependency_overrides[app_main.get_repo] = lambda: repo
    try:
        client = TestClient(app_main.app)

        # 1. Missing server secret config -> 503
        monkeypatch.setattr(
            "app.main.settings",
            replace(app_main.settings, collector_cron_secret=None),
        )
        assert client.post("/api/internal/collect", json=valid_payload).status_code == 503

        # 2. Configure secret; missing/wrong header -> 403
        monkeypatch.setattr(
            "app.main.settings",
            replace(app_main.settings, collector_cron_secret="cron-secret-123"),
        )
        assert client.post("/api/internal/collect", json=valid_payload).status_code == 403
        assert (
            client.post(
                "/api/internal/collect",
                json=valid_payload,
                headers={"X-Collector-Secret": "wrong"},
            ).status_code
            == 403
        )

        # 3. Invalid payload (negative price / wrong asset ID) -> 422
        assert (
            client.post(
                "/api/internal/collect",
                json={**valid_payload, "price_usd": -1.0},
                headers={"X-Collector-Secret": "cron-secret-123"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/internal/collect",
                json={**valid_payload, "provider_asset_id": "gram-2"},
                headers={"X-Collector-Secret": "cron-secret-123"},
            ).status_code
            == 422
        )

        # 4. Valid authenticated request -> 200 + idempotent upsert + hourly aggregation
        r_ok = client.post(
            "/api/internal/collect",
            json=valid_payload,
            headers={"X-Collector-Secret": "cron-secret-123"},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["status"] == "success"
        assert body["records_saved"] == 1
        assert body["candles_aggregated"] == 1
        assert repo.agg_calls == [{"asset_id": 1, "source": "coingecko", "min_samples": 2}]
        assert repo.runs[body["run_id"]]["status"] == "success"
        assert repo.prices[0]["bucket_at"] == datetime(2026, 12, 7, 11, 35, 0, tzinfo=timezone.utc)

        # 5. Advisory lock contention -> 200 skipped_overlap
        app_main.app.dependency_overrides[app_main.get_repo] = lambda: _CloudFakeRepo(lock_acquired=False)
        r_ov = client.post(
            "/api/internal/collect",
            json=valid_payload,
            headers={"X-Collector-Secret": "cron-secret-123"},
        )
        assert r_ov.status_code == 200
        assert r_ov.json()["status"] == "skipped_overlap"

        # 6. DB write failure -> 502 and collector_runs recorded as failed
        fail_repo = _CloudFakeRepo(fail_upsert=True)
        app_main.app.dependency_overrides[app_main.get_repo] = lambda: fail_repo
        r_fail = client.post(
            "/api/internal/collect",
            json=valid_payload,
            headers={"X-Collector-Secret": "cron-secret-123"},
        )
        assert r_fail.status_code == 502
        assert fail_repo.runs[1]["status"] == "failed"

        # 7. Hourly aggregation error -> 502 and collector_runs recorded as failed (never silent success)
        agg_fail_repo = _CloudFakeRepo(fail_agg=True)
        app_main.app.dependency_overrides[app_main.get_repo] = lambda: agg_fail_repo
        r_agg_fail = client.post(
            "/api/internal/collect",
            json=valid_payload,
            headers={"X-Collector-Secret": "cron-secret-123"},
        )
        assert r_agg_fail.status_code == 502
        assert agg_fail_repo.runs[1]["status"] == "failed"
        assert agg_fail_repo.runs[1]["records_saved"] == 1
    finally:
        app_main.app.dependency_overrides.clear()


def test_advisory_lock_isolated_from_reusable_connection_across_ingestion(monkeypatch):
    """Membuktikan advisory_lock memakai koneksi terpisah & tetap terkunci selama seluruh ingest_market_quote."""
    from app.collector import ingest_market_quote
    from app.db import MarketRepository

    conns: list[object] = []
    lock_held_snapshots: list[tuple[str, bool, int, int]] = []
    fail_on_upsert = {"enabled": False}

    class _TrackedCursor:
        def __init__(self, conn):
            self.conn = conn
            self._result = None
            self.rowcount = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql: str, params=None):
            s = " ".join(sql.split()).lower()
            if "pg_try_advisory_xact_lock" in s:
                self._result = {"locked": True}
            elif "insert into gram_market.collector_runs" in s:
                lock_held_snapshots.append(("start_run", not conns[0].closed, conns[0].commits, conns[0].rollbacks))
                self._result = {"id": 42}
            elif "from gram_market.assets" in s:
                lock_held_snapshots.append(("list_assets", not conns[0].closed, conns[0].commits, conns[0].rollbacks))
                self._result = [{"id": 1, "provider": "coingecko", "provider_asset_id": "the-open-network"}]
            elif "insert into gram_market.market_prices" in s:
                lock_held_snapshots.append(("upsert_price", not conns[0].closed, conns[0].commits, conns[0].rollbacks))
                if fail_on_upsert["enabled"]:
                    raise RuntimeError("Simulated upsert error")
                self._result = {"id": 99}
            elif "insert into gram_market.hourly_candles" in s:
                lock_held_snapshots.append(("aggregate_hourly", not conns[0].closed, conns[0].commits, conns[0].rollbacks))
                self.rowcount = 2
            elif "update gram_market.collector_runs" in s:
                lock_held_snapshots.append(("finish_run", not conns[0].closed, conns[0].commits, conns[0].rollbacks))

        def fetchone(self):
            return self._result

        def fetchall(self):
            return self._result or []

    class _TrackedConn:
        def __init__(self):
            self.closed = False
            self.commits = 0
            self.rollbacks = 0

        def cursor(self):
            return _TrackedCursor(self)

        def commit(self):
            self.commits += 1

        def rollback(self):
            self.rollbacks += 1

        def close(self):
            self.closed = True

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()
            return False

    def _fake_connect(*args, **kwargs):
        c = _TrackedConn()
        conns.append(c)
        return c

    monkeypatch.setattr("app.db.psycopg.connect", _fake_connect)

    quote = MarketQuote(
        provider="coingecko",
        provider_asset_id="the-open-network",
        price_usd=Decimal("0.801234"),
        price_idr=Decimal("14750"),
        volume_24h_usd=Decimal("42670000"),
        market_cap_usd=Decimal("2330000000"),
        observed_at=datetime(2026, 12, 7, 11, 35, 0, tzinfo=timezone.utc),
        fetched_at=datetime(2026, 12, 7, 11, 35, 10, tzinfo=timezone.utc),
    )

    # 1. Success path with reuse_connection=True
    repo = MarketRepository("postgresql://unused", reuse_connection=True)
    res = ingest_market_quote(repo, quote, source="coingecko")
    repo.close()

    assert res.status == "success"
    assert res.candles_aggregated == 2
    assert len(conns) == 2  # conns[0] = dedicated lock conn, conns[1] = reusable data conn
    assert conns[0] is not conns[1]
    # Sepanjang seluruh 5 tahap kritis, lock connection TIDAK pernah commit/rollback/close
    assert [s[0] for s in lock_held_snapshots] == [
        "start_run",
        "list_assets",
        "upsert_price",
        "aggregate_hourly",
        "finish_run",
    ]
    assert all(is_open and commits == 0 and rollbacks == 0 for _, is_open, commits, rollbacks in lock_held_snapshots)
    # Setelah blok selesai, lock dilepas via rollback() dan koneksi lock ditutup
    assert conns[0].commits == 0
    assert conns[0].rollbacks == 1
    assert conns[0].closed is True
    assert conns[1].closed is True

    # 2. Failure path: lock tetap dilepas dan ditutup bersih
    conns.clear()
    lock_held_snapshots.clear()
    fail_on_upsert["enabled"] = True
    repo_fail = MarketRepository("postgresql://unused", reuse_connection=True)
    res_fail = ingest_market_quote(repo_fail, quote, source="coingecko")
    repo_fail.close()

    assert res_fail.status == "failed"
    assert len(conns) == 2
    assert conns[0].rollbacks == 1
    assert conns[0].closed is True
    assert conns[1].closed is True
