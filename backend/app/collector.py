"""VELTRIX Market Data Collector (proses terpisah dari frontend).

Mendukung:
- Retry terbatas dengan backoff untuk error jaringan/timeout sementara (tidak retry agresif HTTP 429).
- Pencegahan overlap antar-proses menggunakan PostgreSQL advisory lock.
- Graceful shutdown via SIGINT/SIGTERM + Event.
- Agregasi opsional hourly_candles (candle_type='snapshot_agg') yang idempoten tanpa menghapus raw data.
"""

import argparse
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import signal
import threading
import time
from typing import Callable

from app.config import get_settings
from app.db import MarketRepository
from app.providers.coingecko import CoinGeckoProvider, MarketQuote, ProviderError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("veltrix.collector")

DEFAULT_MIN_HOURLY_SAMPLES = 2


@dataclass(frozen=True)
class CollectionResult:
    run_id: int
    source: str
    status: str
    records_saved: int
    candles_aggregated: int = 0
    error_message: str | None = None


def truncate_to_minute_utc(dt: datetime) -> datetime:
    """Membulatkan timestamp ke awal menit UTC untuk bucket observasi."""
    utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.replace(second=0, microsecond=0)


def fetch_with_retry(
    provider: CoinGeckoProvider,
    provider_asset_ids: list[str],
    *,
    max_retries: int = 2,
    backoff_seconds: float = 1.5,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[MarketQuote]:
    """Mengambil harga dengan retry terbatas untuk error sementara (skip retry jika HTTP 429)."""
    attempt = 0
    while True:
        try:
            return provider.fetch_prices(provider_asset_ids)
        except ProviderError as exc:
            msg = str(exc)
            # Jangan memukul ulang endpoint jika rate limit (HTTP 429) tercapai
            if "429" in msg or attempt >= max_retries:
                raise
            attempt += 1
            delay = backoff_seconds * (2 ** (attempt - 1))
            logger.warning(
                "Percobaan %s/%s gagal (%s); retry dalam %.1fs.",
                attempt,
                max_retries,
                msg,
                delay,
            )
            sleep_fn(delay)


def collect_once(
    repo: MarketRepository,
    provider: CoinGeckoProvider,
    *,
    max_retries: int = 2,
    run_hourly_aggregation: bool = True,
    min_hourly_samples: int = DEFAULT_MIN_HOURLY_SAMPLES,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> CollectionResult:
    """Menjalankan 1 siklus pengambilan data pasar secara aman (anti-overlap + idempoten)."""
    lock_key = f"veltrix_collector_{provider.source}"
    lock_ctx = (
        repo.advisory_lock(lock_key)
        if hasattr(repo, "advisory_lock")
        else nullcontext(True)
    )

    with lock_ctx as locked:
        if not locked:
            msg = f"Siklus collector '{provider.source}' dilewati karena proses lain sedang berjalan."
            logger.warning(msg)
            return CollectionResult(0, provider.source, "skipped_overlap", 0, 0, msg)

        started_at = datetime.now(timezone.utc)
        run_id = repo.start_collector_run(provider.source, started_at)

        try:
            assets = repo.list_assets(active_only=True, provider=provider.source)
            if not assets:
                finished_at = max(started_at, datetime.now(timezone.utc))
                msg = f"Tidak ada aset aktif untuk provider '{provider.source}'."
                repo.finish_collector_run(
                    run_id,
                    status="failed",
                    finished_at=finished_at,
                    records_saved=0,
                    error_message=msg,
                )
                logger.warning(msg)
                return CollectionResult(run_id, provider.source, "failed", 0, 0, msg)

            asset_by_provider_id = {a["provider_asset_id"]: a for a in assets}
            quotes = fetch_with_retry(
                provider,
                list(asset_by_provider_id.keys()),
                max_retries=max_retries,
                sleep_fn=sleep_fn,
            )

            saved = 0
            for quote in quotes:
                asset = asset_by_provider_id.get(quote.provider_asset_id)
                if asset is None:
                    continue

                observation_ts = quote.observed_at or quote.fetched_at
                bucket_at = truncate_to_minute_utc(observation_ts)

                repo.upsert_market_price(
                    asset_id=int(asset["id"]),
                    source=provider.source,
                    price_usd=quote.price_usd,
                    price_idr=quote.price_idr,
                    volume_24h_usd=quote.volume_24h_usd,
                    market_cap_usd=quote.market_cap_usd,
                    bucket_at=bucket_at,
                    fetched_at=quote.fetched_at,
                )
                saved += 1

            candles_agg = 0
            if run_hourly_aggregation and hasattr(repo, "aggregate_hourly_candles"):
                for asset in assets:
                    candles_agg += repo.aggregate_hourly_candles(
                        asset_id=int(asset["id"]),
                        source=provider.source,
                        min_samples=min_hourly_samples,
                    )

            finished_at = max(started_at, datetime.now(timezone.utc))
            repo.finish_collector_run(
                run_id,
                status="success",
                finished_at=finished_at,
                records_saved=saved,
                error_message=None,
            )
            logger.info(
                "Collector run #%s sukses: %s snapshot tersimpan, %s hourly_candles diperbarui.",
                run_id,
                saved,
                candles_agg,
            )
            return CollectionResult(run_id, provider.source, "success", saved, candles_agg, None)

        except (ProviderError, Exception) as exc:
            finished_at = max(started_at, datetime.now(timezone.utc))
            error_msg = str(exc)[:1000]
            repo.finish_collector_run(
                run_id,
                status="failed",
                finished_at=finished_at,
                records_saved=0,
                error_message=error_msg,
            )
            logger.error("Collector run #%s gagal: %s", run_id, error_msg)
            return CollectionResult(run_id, provider.source, "failed", 0, 0, error_msg)


def ingest_market_quote(
    repo: MarketRepository,
    quote: MarketQuote,
    *,
    source: str = "coingecko",
    run_hourly_aggregation: bool = True,
    min_hourly_samples: int = DEFAULT_MIN_HOURLY_SAMPLES,
) -> CollectionResult:
    """Menyimpan satu snapshot tervalidasi dari cloud collector dengan advisory lock & idempotensi."""
    lock_key = f"veltrix_collector_{source}"
    lock_ctx = (
        repo.advisory_lock(lock_key)
        if hasattr(repo, "advisory_lock")
        else nullcontext(True)
    )

    with lock_ctx as locked:
        if not locked:
            msg = f"Siklus collector '{source}' dilewati karena proses lain sedang berjalan."
            logger.warning(msg)
            return CollectionResult(0, source, "skipped_overlap", 0, 0, msg)

        started_at = datetime.now(timezone.utc)
        run_id = repo.start_collector_run(source, started_at)
        saved = 0
        candles_agg = 0

        try:
            assets = repo.list_assets(active_only=True, provider=source)
            asset = next(
                (a for a in assets if a["provider_asset_id"] == quote.provider_asset_id),
                None,
            )
            if not asset:
                raise ValueError(
                    f"Aset aktif '{quote.provider_asset_id}' untuk provider '{source}' tidak ditemukan."
                )

            bucket_at = truncate_to_minute_utc(quote.observed_at or quote.fetched_at)
            repo.upsert_market_price(
                asset_id=int(asset["id"]),
                source=source,
                bucket_at=bucket_at,
                price_usd=quote.price_usd,
                price_idr=quote.price_idr,
                volume_24h_usd=quote.volume_24h_usd,
                market_cap_usd=quote.market_cap_usd,
                fetched_at=quote.fetched_at,
            )
            saved = 1

            if run_hourly_aggregation and hasattr(repo, "aggregate_hourly_candles"):
                candles_agg = repo.aggregate_hourly_candles(
                    asset_id=int(asset["id"]),
                    source=source,
                    min_samples=min_hourly_samples,
                )

            finished_at = max(started_at, datetime.now(timezone.utc))
            repo.finish_collector_run(
                run_id,
                status="success",
                finished_at=finished_at,
                records_saved=saved,
                error_message=None,
            )
            return CollectionResult(run_id, source, "success", saved, candles_agg, None)
        except Exception as exc:
            finished_at = max(started_at, datetime.now(timezone.utc))
            error_msg = str(exc)[:1000]
            repo.finish_collector_run(
                run_id,
                status="failed",
                finished_at=finished_at,
                records_saved=saved,
                error_message=error_msg,
            )
            logger.error("Cloud collector run #%s gagal: %s", run_id, error_msg)
            return CollectionResult(run_id, source, "failed", saved, candles_agg, error_msg)


def run_forever(
    interval_seconds: int,
    repo: MarketRepository,
    provider: CoinGeckoProvider,
    *,
    stop_event: threading.Event | None = None,
) -> None:
    shutdown = stop_event or threading.Event()
    logger.info(
        "Memulai VELTRIX collector (provider=%s, interval=%ss).",
        provider.source,
        interval_seconds,
    )
    while not shutdown.is_set():
        cycle_start = time.monotonic()
        try:
            collect_once(repo, provider)
        except Exception as exc:
            logger.exception("Error tak terduga saat siklus collector: %s", exc)

        elapsed = time.monotonic() - cycle_start
        wait_seconds = max(1.0, interval_seconds - elapsed)
        shutdown.wait(timeout=wait_seconds)

    logger.info("VELTRIX collector berhenti dengan bersih (graceful shutdown).")


def main() -> None:
    parser = argparse.ArgumentParser(description="VELTRIX Market Data Collector")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Jalankan satu siklus pengambilan data lalu keluar.",
    )
    parser.add_argument(
        "--aggregate-only",
        action="store_true",
        help="Hanya jalankan agregasi hourly_candles dari snapshot yang sudah ada.",
    )
    args = parser.parse_args()

    settings = get_settings()
    repo = MarketRepository(settings.database_url)
    provider = CoinGeckoProvider(
        base_url=settings.coingecko_base_url,
        api_key=settings.coingecko_api_key,
        timeout=settings.http_timeout_seconds,
    )

    if args.aggregate_only:
        assets = repo.list_assets(active_only=True, provider=provider.source)
        total = 0
        for asset in assets:
            total += repo.aggregate_hourly_candles(
                asset_id=int(asset["id"]),
                source=provider.source,
                min_samples=DEFAULT_MIN_HOURLY_SAMPLES,
            )
        logger.info("Agregasi hourly_candles selesai: %s baris diperbarui.", total)
        return

    if args.once:
        result = collect_once(repo, provider)
        if result.status not in ("success", "skipped_overlap"):
            raise SystemExit(1)
        return

    stop_event = threading.Event()

    def _handle_signal(signum: int, _frame: object) -> None:
        logger.info("Menerima sinyal %s, menghentikan collector dengan bersih…", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    run_forever(settings.collector_interval_seconds, repo, provider, stop_event=stop_event)


if __name__ == "__main__":
    main()
