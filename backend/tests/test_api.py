"""Unit tests untuk endpoint FastAPI VELTRIX."""

from fastapi.testclient import TestClient

from app.main import _SlidingWindowRateLimiter, app, get_repo


class MockRepo:
    def __init__(self, latest_price=None, history=None, runs=None):
        self._latest_price = latest_price
        self._history = history or []
        self._runs = runs or []
        self._asset = {
            "id": 1,
            "symbol": "GRAM",
            "name": "Gram",
            "network": "ton",
            "contract_address": None,
            "provider": "coingecko",
            "provider_asset_id": "the-open-network",
            "is_active": True,
        }

    def ping(self):
        return True

    def list_assets(self, *, active_only=False, provider=None):
        return [self._asset]

    def get_asset_by_symbol(self, symbol):
        return self._asset if symbol.upper() == "GRAM" else None

    def get_latest_price(self, asset_id):
        return self._latest_price

    def get_price_history(self, asset_id, *, limit=120):
        return self._history

    def get_recent_collector_runs(self, *, limit=10):
        return self._runs


def test_health_and_assets_endpoints():
    app.dependency_overrides[get_repo] = lambda: MockRepo()
    try:
        client = TestClient(app)
        res_health = client.get("/health")
        assert res_health.status_code == 200
        health_body = res_health.json()
        assert health_body["status"] == "ok"
        assert health_body["backend"] == "online"
        assert health_body["database"] == "connected"
        assert health_body["app"] == "VELTRIX"
        assert "telegram_configured" in health_body
        assert res_health.headers["x-content-type-options"] == "nosniff"
        assert res_health.headers["x-frame-options"] == "DENY"

        res_assets = client.get("/api/assets")
        assert res_assets.status_code == 200
        assert res_assets.headers["cache-control"] == "no-store"
        body = res_assets.json()
        assert body["count"] == 1
        assert body["items"][0]["provider_asset_id"] == "the-open-network"
        assert body["items"][0]["contract_address"] is None
    finally:
        app.dependency_overrides.clear()


def test_latest_price_unavailable_returns_clean_status():
    app.dependency_overrides[get_repo] = lambda: MockRepo(latest_price=None)
    try:
        client = TestClient(app)
        res = client.get("/api/prices/latest?symbol=GRAM")
        assert res.status_code == 200
        body = res.json()
        assert body["available"] is False
        assert body["data"] is None
    finally:
        app.dependency_overrides.clear()


def test_collector_status_endpoint():
    mock_runs = [
        {
            "id": 10,
            "source": "coingecko",
            "status": "success",
            "records_saved": 1,
            "error_message": None,
        }
    ]
    app.dependency_overrides[get_repo] = lambda: MockRepo(runs=mock_runs)
    try:
        client = TestClient(app)
        res = client.get("/api/collector/status")
        assert res.status_code == 200
        body = res.json()
        assert body["available"] is True
        assert body["latest_run"]["status"] == "success"
    finally:
        app.dependency_overrides.clear()


def test_rate_limiter_enforces_limit_and_resets_window(monkeypatch):
    limiter = _SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)
    assert limiter.allow("1.2.3.4", now=100.0) is True
    assert limiter.allow("1.2.3.4", now=101.0) is True
    assert limiter.allow("1.2.3.4", now=102.0) is False
    assert limiter.allow("5.6.7.8", now=102.0) is True  # isolated per IP
    assert limiter.allow("1.2.3.4", now=161.0) is True  # window expired

    monkeypatch.setattr("app.main._rate_limiter", _SlidingWindowRateLimiter(max_requests=1, window_seconds=60.0))
    app.dependency_overrides[get_repo] = lambda: MockRepo()
    try:
        client = TestClient(app)
        assert client.get("/api/assets").status_code == 200
        assert client.get("/api/assets").status_code == 429
        # /health bypasses rate limiter for uptime monitors
        assert client.get("/health").status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_market_repository_per_request_connection_reuse_and_cleanup(monkeypatch):
    from app.db import MarketRepository

    class _FakeCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self.sql = sql

        def fetchone(self):
            return {"ok": 1}

    class _FakeConn:
        def __init__(self):
            self.closed = False
            self.commits = 0
            self.rollbacks = 0

        def cursor(self):
            return _FakeCursor()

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

    opened: list[_FakeConn] = []

    def _fake_connect(*args, **kwargs):
        assert kwargs.get("prepare_threshold") is None
        conn = _FakeConn()
        opened.append(conn)
        return conn

    monkeypatch.setattr("app.db.psycopg.connect", _fake_connect)

    # Mode reuse_connection=True (FastAPI per-request): 4 queries share 1 connection & commit each
    repo = MarketRepository("postgresql://unused", reuse_connection=True)
    for _ in range(4):
        assert repo.ping() is True
    assert len(opened) == 1
    assert opened[0].commits == 4
    assert opened[0].closed is False
    repo.close()
    assert opened[0].closed is True

    # Mode default (reuse_connection=False): setiap query membuka & menutup koneksi sendiri
    repo_default = MarketRepository("postgresql://unused")
    assert repo_default.ping() is True
    assert repo_default.ping() is True
    assert len(opened) == 3
    assert opened[1].closed is True and opened[2].closed is True
