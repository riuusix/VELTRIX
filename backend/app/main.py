"""VELTRIX FastAPI Backend (Phase 2: Market Data & Collector Monitoring)."""

import asyncio
from collections import deque
from collections.abc import Iterator
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hmac
import logging
import math
import threading
import time
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator

from app.analysis import analyze_market
from app.collector import ingest_market_quote
from app.config import get_settings
from app.currency import CurrencyRateService, FrankfurterRateProvider
from app.db import DatabaseNotConfiguredError, MarketRepository
from app.ml import DEFAULT_ARTIFACTS_DIR, list_model_manifests, predict_all_horizons
from app.providers.coingecko import MarketQuote
from app.readiness import assess_data_quality, assess_ml_readiness, build_prediction_monitoring
from app.telegram_bot import ActiveRequestRegistry, TelegramAPIError, TelegramBotClient, TelegramCommandHandler

logger = logging.getLogger("veltrix.api")
settings = get_settings()
_is_prod = settings.env == "production"

app = FastAPI(
    title="VELTRIX Market Intelligence API",
    version="1.0.0",
    description="Backend API VELTRIX untuk data pasar cryptocurrency dan monitoring collector.",
    docs_url=None if _is_prod else "/docs",
    redoc_url=None if _is_prod else "/redoc",
    openapi_url=None if _is_prod else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)


class _SlidingWindowRateLimiter:
    """Rate limiter per-IP ringan di memori (shortcut: single-process; upgrade ke reverse proxy limit bila multi-node)."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(ts)
            # Cegah pertumbuhan dict tak terbatas dari IP sekali pakai
            if len(self._hits) > 2000:
                stale = [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]
                for k in stale:
                    del self._hits[k]
            return True


_rate_limiter = _SlidingWindowRateLimiter(max_requests=settings.api_rate_limit_per_minute)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    if request.url.path != "/health":
        client_ip = (
            request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown")
        )
        if not _rate_limiter.allow(client_ip):
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many requests. Please slow down."},
            )

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled API exception: %s", type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal server error."})


def get_repo() -> Iterator[MarketRepository]:
    repo = MarketRepository(settings.database_url, reuse_connection=True)
    try:
        yield repo
    finally:
        repo.close()


_currency_service = CurrencyRateService(
    provider=FrankfurterRateProvider(
        base_url=settings.fx_base_url,
        timeout=settings.http_timeout_seconds,
    ),
    cache_ttl_seconds=settings.fx_cache_ttl_seconds,
)


def get_currency_service() -> CurrencyRateService:
    return _currency_service


@app.get("/health")
def health(repo: MarketRepository = Depends(get_repo)) -> dict:
    tg_configured = bool(settings.telegram_bot_token and settings.telegram_allowed_chat_ids)
    try:
        db_ok = repo.ping()
    except DatabaseNotConfiguredError:
        return {
            "status": "degraded",
            "backend": "online",
            "database": "not_configured",
            "telegram_configured": tg_configured,
            "environment": settings.env,
            "app": "VELTRIX",
        }
    except Exception:
        raise HTTPException(status_code=503, detail="Database tidak dapat dijangkau.")
    return {
        "status": "ok" if db_ok else "degraded",
        "backend": "online",
        "database": "connected" if db_ok else "unavailable",
        "telegram_configured": tg_configured,
        "environment": settings.env,
        "app": "VELTRIX",
    }


@app.get("/api/assets")
def list_assets(
    active_only: bool = Query(default=True),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        assets = repo.list_assets(active_only=active_only)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    return {"items": assets, "count": len(assets)}


@app.get("/api/prices/latest")
def get_latest_price(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    latest = repo.get_latest_price(int(asset["id"]))
    if not latest:
        return {
            "asset": asset,
            "available": False,
            "data": None,
            "message": "Data harga belum tersedia. Jalankan collector terlebih dahulu.",
        }

    return {"asset": asset, "available": True, "data": latest}


@app.get("/api/prices/history")
def get_price_history(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=120, ge=1, le=1440),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    rows = repo.get_price_history(int(asset["id"]), limit=limit)
    return {
        "asset": asset,
        "available": len(rows) > 0,
        "count": len(rows),
        "items": rows,
    }


@app.get("/api/collector/status")
def get_collector_status(
    limit: int = Query(default=10, ge=1, le=100),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        runs = repo.get_recent_collector_runs(limit=limit)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    latest_run = runs[0] if runs else None
    return {
        "available": latest_run is not None,
        "latest_run": latest_run,
        "recent_runs": runs,
    }


def _load_analysis(repo: MarketRepository, symbol: str, limit: int) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    rows = repo.get_price_history(int(asset["id"]), limit=limit)
    return analyze_market(asset, rows)


def _analysis_meta(full: dict, status: str) -> dict:
    return {
        "asset": full["asset"],
        "status": status,
        "data_basis": full["data_basis"],
        "source": full["source"],
        "sample_count": full["sample_count"],
        "earliest_bucket_at": full["earliest_bucket_at"],
        "latest_bucket_at": full["latest_bucket_at"],
        "analyzed_at": full["analyzed_at"],
    }


@app.get("/api/analysis/indicators")
def get_analysis_indicators(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=500, ge=1, le=2000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    full = _load_analysis(repo, symbol, limit)
    ind = full["indicators"]
    statuses = [
        ind["sma"]["7"]["status"],
        ind["sma"]["20"]["status"],
        ind["sma"]["50"]["status"],
        ind["ema"]["7"]["status"],
        ind["ema"]["20"]["status"],
        ind["ema"]["50"]["status"],
        ind["rsi_14"]["status"],
        ind["macd_12_26_9"]["status"],
    ]
    if full["sample_count"] == 0:
        status = "unavailable"
    elif all(s == "ok" for s in statuses):
        status = "ok"
    else:
        status = "insufficient_data"
    return {**_analysis_meta(full, status), "indicators": ind}


@app.get("/api/analysis/trend")
def get_analysis_trend(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=500, ge=1, le=2000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    full = _load_analysis(repo, symbol, limit)
    status = "unavailable" if full["sample_count"] == 0 else full["trend"]["status"]
    return {**_analysis_meta(full, status), "trend": full["trend"]}


@app.get("/api/analysis/volatility")
def get_analysis_volatility(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=500, ge=1, le=2000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    full = _load_analysis(repo, symbol, limit)
    status = "unavailable" if full["sample_count"] == 0 else full["volatility"]["status"]
    return {**_analysis_meta(full, status), "volatility": full["volatility"]}


@app.get("/api/analysis/summary")
def get_analysis_summary(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=500, ge=1, le=2000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    return _load_analysis(repo, symbol, limit)


@app.get("/api/currency/rates")
def get_currency_rates(
    base: str = Query(default="USD", min_length=3, max_length=5),
    quote: str = Query(default="IDR", min_length=3, max_length=5),
    service: CurrencyRateService = Depends(get_currency_service),
) -> dict:
    return service.get_rate(base=base, quote=quote)


@app.get("/api/predictions/latest")
def get_predictions_latest(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=500, ge=1, le=2000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    rows = repo.get_price_history(int(asset["id"]), limit=limit)
    return predict_all_horizons(asset, rows, artifacts_dir=DEFAULT_ARTIFACTS_DIR)


@app.get("/api/predictions/history")
def get_predictions_history(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    # shortcut: belum menyimpan log prediksi historis ke DB sampai model live terlatih & dievaluasi
    return {
        "asset": asset,
        "status": "unavailable",
        "count": 0,
        "items": [],
        "message": "Riwayat prediksi belum tersedia sebelum model tervalidasi pada data aktual.",
    }


@app.get("/api/ml/models")
def get_ml_models(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
) -> dict:
    manifests = list_model_manifests(symbol=symbol, artifacts_dir=DEFAULT_ARTIFACTS_DIR)
    return {
        "symbol": symbol.upper(),
        "status": "ok" if manifests else "model_unavailable",
        "count": len(manifests),
        "models": [
            {
                "horizon": m["horizon"],
                "model_name": m["model_name"],
                "model_version": m["model_version"],
                "trained_at": m["trained_at"],
                "dataset_fingerprint": m["dataset_fingerprint"],
                "data_basis": m["data_basis"],
                "samples": m["samples"],
            }
            for m in manifests
        ],
    }


@app.get("/api/ml/evaluation")
def get_ml_evaluation(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
) -> dict:
    manifests = list_model_manifests(symbol=symbol, artifacts_dir=DEFAULT_ARTIFACTS_DIR)
    return {
        "symbol": symbol.upper(),
        "status": "ok" if manifests else "model_unavailable",
        "count": len(manifests),
        "evaluations": [
            {
                "horizon": m["horizon"],
                "model_name": m["model_name"],
                "model_version": m["model_version"],
                "trained_at": m["trained_at"],
                "dataset_period": m["dataset_period"],
                "samples": m["samples"],
                "evaluation": m["evaluation"],
                "limitations": m["limitations"],
            }
            for m in manifests
        ],
    }


@app.get("/api/data/quality")
def get_data_quality(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=2000, ge=1, le=5000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    asset_id = int(asset["id"])
    rows = repo.get_price_history(asset_id, limit=limit)
    runs = repo.get_recent_collector_runs(limit=100)
    hourly_stats = repo.get_hourly_candle_stats(asset_id)
    return assess_data_quality(
        asset=asset,
        raw_rows=rows,
        collector_runs=runs,
        hourly_stats=hourly_stats,
        expected_interval_seconds=settings.collector_interval_seconds,
    )


@app.get("/api/ml/readiness")
def get_ml_readiness(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    limit: int = Query(default=5000, ge=1, le=20000),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    rows = repo.get_price_history(int(asset["id"]), limit=limit)
    return assess_ml_readiness(
        asset=asset,
        raw_rows=rows,
        expected_interval_seconds=settings.collector_interval_seconds,
        artifacts_dir=DEFAULT_ARTIFACTS_DIR,
    )


@app.get("/api/ml/monitoring")
def get_ml_monitoring(
    symbol: str = Query(default="GRAM", min_length=1, max_length=20),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    try:
        asset = repo.get_asset_by_symbol(symbol)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    if not asset:
        raise HTTPException(status_code=404, detail=f"Aset aktif '{symbol.upper()}' tidak ditemukan.")

    asset_id = int(asset["id"])
    rows = repo.get_price_history(asset_id, limit=2000)
    runs = repo.get_recent_collector_runs(limit=100)
    hourly_stats = repo.get_hourly_candle_stats(asset_id)
    quality = assess_data_quality(
        asset=asset,
        raw_rows=rows,
        collector_runs=runs,
        hourly_stats=hourly_stats,
        expected_interval_seconds=settings.collector_interval_seconds,
    )
    return build_prediction_monitoring(
        asset=asset,
        data_quality_status=quality["status"],
        artifacts_dir=DEFAULT_ARTIFACTS_DIR,
    )


_telegram_request_registry = ActiveRequestRegistry(
    timeout_seconds=settings.telegram_request_timeout_seconds,
)


def get_telegram_client() -> TelegramBotClient:
    return TelegramBotClient(
        settings.telegram_bot_token,
        timeout=settings.http_timeout_seconds,
    )


@app.post("/api/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    repo: MarketRepository = Depends(get_repo),
    currency_svc: CurrencyRateService = Depends(get_currency_service),
    tg_client: TelegramBotClient = Depends(get_telegram_client),
) -> dict:
    if settings.telegram_webhook_secret:
        if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
            x_telegram_bot_api_secret_token, settings.telegram_webhook_secret
        ):
            raise HTTPException(status_code=403, detail="Invalid webhook secret.")

    try:
        payload = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.")

    handler = TelegramCommandHandler(
        repo=repo,
        currency_service=currency_svc,
        allowed_chat_ids=settings.telegram_allowed_chat_ids,
        expected_interval_seconds=settings.collector_interval_seconds,
    )
    result = await asyncio.to_thread(
        handler.process_update,
        payload,
        tg_client,
        registry=_telegram_request_registry,
        timeout_seconds=settings.telegram_request_timeout_seconds,
    )
    return {"ok": True, **result}


class CollectorSnapshotPayload(BaseModel):
    provider: str = "coingecko"
    provider_asset_id: str = "the-open-network"
    price_usd: float
    price_idr: float | None = None
    volume_24h_usd: float | None = None
    market_cap_usd: float | None = None
    observed_at: datetime | None = None
    fetched_at: datetime | None = None

    @field_validator("provider")
    @classmethod
    def _validate_provider(cls, v: str) -> str:
        if v.strip().lower() != "coingecko":
            raise ValueError("Hanya provider 'coingecko' yang didukung.")
        return "coingecko"

    @field_validator("provider_asset_id")
    @classmethod
    def _validate_asset_id(cls, v: str) -> str:
        if v.strip() != "the-open-network":
            raise ValueError("Hanya identitas native GRAM ('the-open-network') yang diizinkan.")
        return "the-open-network"

    @field_validator("price_usd")
    @classmethod
    def _validate_price_usd(cls, v: float) -> float:
        if not math.isfinite(v) or v <= 0:
            raise ValueError("price_usd harus finite dan > 0.")
        return v

    @field_validator("price_idr", "volume_24h_usd", "market_cap_usd")
    @classmethod
    def _validate_optional_non_negative(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if not math.isfinite(v) or v < 0:
            raise ValueError("Nilai numerik opsional harus finite dan >= 0.")
        return v


def _to_decimal(val: float | None) -> Decimal | None:
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except InvalidOperation as exc:
        raise HTTPException(status_code=422, detail="Nilai desimal tidak valid.") from exc


@app.post("/api/internal/collect")
def ingest_cloud_collector_snapshot(
    payload: CollectorSnapshotPayload,
    x_collector_secret: str | None = Header(default=None),
    repo: MarketRepository = Depends(get_repo),
) -> dict:
    if not settings.collector_cron_secret:
        raise HTTPException(status_code=503, detail="Cloud collector ingestion belum dikonfigurasi.")
    if not x_collector_secret or not hmac.compare_digest(
        x_collector_secret, settings.collector_cron_secret
    ):
        raise HTTPException(status_code=403, detail="Invalid collector secret.")

    now_utc = datetime.now(timezone.utc)
    fetched = (payload.fetched_at or now_utc).astimezone(timezone.utc)
    observed = payload.observed_at.astimezone(timezone.utc) if payload.observed_at else None

    quote = MarketQuote(
        provider=payload.provider,
        provider_asset_id=payload.provider_asset_id,
        price_usd=_to_decimal(payload.price_usd) or Decimal("0"),
        price_idr=_to_decimal(payload.price_idr),
        volume_24h_usd=_to_decimal(payload.volume_24h_usd),
        market_cap_usd=_to_decimal(payload.market_cap_usd),
        observed_at=observed,
        fetched_at=fetched,
    )
    try:
        result = ingest_market_quote(repo, quote, source=payload.provider)
    except DatabaseNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception:
        logger.exception("Gagal memproses cloud collector snapshot.")
        raise HTTPException(status_code=500, detail="Collector ingestion failed.")

    if result.status == "failed":
        raise HTTPException(status_code=502, detail="Collector persistence failed.")

    return {
        "ok": True,
        "run_id": result.run_id,
        "source": result.source,
        "status": result.status,
        "records_saved": result.records_saved,
        "candles_aggregated": result.candles_aggregated,
    }
