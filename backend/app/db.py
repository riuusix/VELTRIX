"""Akses database PostgreSQL (Supabase) khusus untuk schema gram_market."""

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from typing import Any, Iterator

import psycopg
from psycopg.rows import dict_row


class DatabaseNotConfiguredError(RuntimeError):
    """Dipicu jika DATABASE_URL belum disetel di environment."""


class MarketRepository:
    """Repository SQL tipis untuk 4 tabel utama pada schema gram_market."""

    def __init__(self, database_url: str, *, reuse_connection: bool = False) -> None:
        self.database_url = database_url
        self._reuse_connection = reuse_connection
        self._conn: psycopg.Connection[dict[str, Any]] | None = None

    def _open_connection(self) -> psycopg.Connection[dict[str, Any]]:
        if not self.database_url:
            raise DatabaseNotConfiguredError(
                "DATABASE_URL belum dikonfigurasi. Salin backend/.env.example ke backend/.env."
            )
        return psycopg.connect(
            self.database_url,
            row_factory=dict_row,
            connect_timeout=10,
            prepare_threshold=None,
        )

    def close(self) -> None:
        if self._conn is not None:
            try:
                if not self._conn.closed:
                    self._conn.close()
            finally:
                self._conn = None

    @contextmanager
    def _connect(self) -> Iterator[psycopg.Connection[dict[str, Any]]]:
        if not self._reuse_connection:
            with self._open_connection() as conn:
                yield conn
            return

        if self._conn is None or self._conn.closed:
            self._conn = self._open_connection()
        try:
            yield self._conn
            # Akhiri transaksi agar PgBouncer Transaction Pooler segera melepas slot backend
            self._conn.commit()
        except Exception:
            try:
                if self._conn is not None and not self._conn.closed:
                    self._conn.rollback()
            except Exception:
                self.close()
            raise

    def ping(self) -> bool:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                row = cur.fetchone()
                return bool(row and row["ok"] == 1)

    def upsert_asset(
        self,
        *,
        symbol: str,
        name: str,
        network: str | None,
        contract_address: str | None,
        provider: str,
        provider_asset_id: str,
        is_active: bool = True,
    ) -> dict[str, Any]:
        sql = """
            INSERT INTO gram_market.assets (
                symbol, name, network, contract_address,
                provider, provider_asset_id, is_active
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (provider, provider_asset_id) DO UPDATE
            SET
                symbol = EXCLUDED.symbol,
                name = EXCLUDED.name,
                network = EXCLUDED.network,
                contract_address = EXCLUDED.contract_address,
                is_active = EXCLUDED.is_active,
                updated_at = NOW()
            RETURNING
                id, symbol, name, network, contract_address,
                provider, provider_asset_id, is_active, created_at, updated_at
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        symbol,
                        name,
                        network,
                        contract_address,
                        provider,
                        provider_asset_id,
                        is_active,
                    ),
                )
                row = cur.fetchone()
            conn.commit()
        assert row is not None
        return row

    def list_assets(
        self,
        *,
        active_only: bool = False,
        provider: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if active_only:
            clauses.append("is_active = TRUE")
        if provider:
            clauses.append("provider = %s")
            params.append(provider)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT
                id, symbol, name, network, contract_address,
                provider, provider_asset_id, is_active, created_at, updated_at
            FROM gram_market.assets
            {where_sql}
            ORDER BY id ASC
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return list(cur.fetchall())

    def get_asset_by_symbol(self, symbol: str) -> dict[str, Any] | None:
        sql = """
            SELECT
                id, symbol, name, network, contract_address,
                provider, provider_asset_id, is_active, created_at, updated_at
            FROM gram_market.assets
            WHERE UPPER(symbol) = UPPER(%s) AND is_active = TRUE
            ORDER BY id ASC
            LIMIT 1
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (symbol,))
                return cur.fetchone()

    def upsert_market_price(
        self,
        *,
        asset_id: int,
        source: str,
        price_usd: Decimal | None,
        price_idr: Decimal | None,
        volume_24h_usd: Decimal | None,
        market_cap_usd: Decimal | None,
        bucket_at: datetime,
        fetched_at: datetime,
    ) -> dict[str, Any]:
        sql = """
            INSERT INTO gram_market.market_prices (
                asset_id, source, price_usd, price_idr,
                volume_24h_usd, market_cap_usd, bucket_at, fetched_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (asset_id, source, bucket_at) DO UPDATE
            SET
                price_usd = COALESCE(EXCLUDED.price_usd, gram_market.market_prices.price_usd),
                price_idr = COALESCE(EXCLUDED.price_idr, gram_market.market_prices.price_idr),
                volume_24h_usd = COALESCE(EXCLUDED.volume_24h_usd, gram_market.market_prices.volume_24h_usd),
                market_cap_usd = COALESCE(EXCLUDED.market_cap_usd, gram_market.market_prices.market_cap_usd),
                fetched_at = EXCLUDED.fetched_at
            RETURNING
                id, asset_id, source, price_usd, price_idr,
                volume_24h_usd, market_cap_usd, bucket_at, fetched_at
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    sql,
                    (
                        asset_id,
                        source,
                        price_usd,
                        price_idr,
                        volume_24h_usd,
                        market_cap_usd,
                        bucket_at,
                        fetched_at,
                    ),
                )
                row = cur.fetchone()
            conn.commit()
        assert row is not None
        return row

    def get_latest_price(self, asset_id: int) -> dict[str, Any] | None:
        sql = """
            SELECT
                mp.id, mp.asset_id, a.symbol, a.name, a.network,
                mp.source, mp.price_usd, mp.price_idr,
                mp.volume_24h_usd, mp.market_cap_usd,
                mp.bucket_at, mp.fetched_at
            FROM gram_market.market_prices mp
            JOIN gram_market.assets a ON a.id = mp.asset_id
            WHERE mp.asset_id = %s
            ORDER BY mp.bucket_at DESC
            LIMIT 1
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (asset_id,))
                return cur.fetchone()

    def get_price_history(
        self,
        asset_id: int,
        *,
        limit: int = 120,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT
                id, asset_id, source, price_usd, price_idr,
                volume_24h_usd, market_cap_usd, bucket_at, fetched_at
            FROM gram_market.market_prices
            WHERE asset_id = %s
            ORDER BY bucket_at DESC
            LIMIT %s
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (asset_id, limit))
                rows = list(cur.fetchall())
        rows.reverse()
        return rows

    def start_collector_run(self, source: str, started_at: datetime) -> int:
        sql = """
            INSERT INTO gram_market.collector_runs (source, started_at, status, records_saved)
            VALUES (%s, %s, 'running', 0)
            RETURNING id
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (source, started_at))
                row = cur.fetchone()
            conn.commit()
        assert row is not None
        return int(row["id"])

    def finish_collector_run(
        self,
        run_id: int,
        *,
        status: str,
        finished_at: datetime,
        records_saved: int = 0,
        error_message: str | None = None,
    ) -> None:
        sql = """
            UPDATE gram_market.collector_runs
            SET
                status = %s,
                finished_at = %s,
                records_saved = %s,
                error_message = %s
            WHERE id = %s
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (status, finished_at, records_saved, error_message, run_id))
            conn.commit()

    def get_recent_collector_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        sql = """
            SELECT
                id, source, started_at, finished_at, status, records_saved, error_message
            FROM gram_market.collector_runs
            ORDER BY started_at DESC
            LIMIT %s
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (limit,))
                return list(cur.fetchall())

    @contextmanager
    def advisory_lock(self, lock_key: str) -> Iterator[bool]:
        """Menahan PostgreSQL transaction-level advisory lock selama blok `with` aktif.

        Menggunakan `pg_try_advisory_xact_lock` pada koneksi khusus dengan transaksi
        terbuka sehingga konsisten pada Supabase Transaction Pooler (port 6543),
        Session Pooler (5432), maupun Direct Postgres (5432), dan otomatis terlepas
        saat blok selesai atau proses terhenti/crash.
        """
        # Selalu gunakan koneksi khusus (terpisah dari self._conn saat reuse_connection=True)
        # agar commit query data di dalam blok tidak melepas pg_try_advisory_xact_lock lebih awal.
        with self._open_connection() as lock_conn:
            with lock_conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_try_advisory_xact_lock(hashtext(%s)) AS locked",
                    (lock_key,),
                )
                row = cur.fetchone()
                locked = bool(row and row["locked"])
            try:
                yield locked
            finally:
                lock_conn.rollback()

    def aggregate_hourly_candles(
        self,
        *,
        asset_id: int,
        source: str,
        min_samples: int = 2,
    ) -> int:
        """Mengagregasi snapshot jam selesai ke hourly_candles (candle_type='snapshot_agg').

        Idempoten (ON CONFLICT DO UPDATE), tidak menghapus raw market_prices, dan
        hanya memproses jam selesai dengan jumlah sampel >= min_samples.
        """
        sql = """
            WITH completed_buckets AS (
                SELECT
                    asset_id,
                    source,
                    date_trunc('hour', bucket_at AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS bucket_hour,
                    price_usd,
                    bucket_at
                FROM gram_market.market_prices
                WHERE asset_id = %s
                  AND source = %s
                  AND price_usd IS NOT NULL
                  AND bucket_at < (date_trunc('hour', NOW() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
            ),
            aggregated AS (
                SELECT
                    asset_id,
                    source,
                    bucket_hour,
                    (ARRAY_AGG(price_usd ORDER BY bucket_at ASC))[1]  AS open_usd,
                    MAX(price_usd)                                   AS high_usd,
                    MIN(price_usd)                                   AS low_usd,
                    (ARRAY_AGG(price_usd ORDER BY bucket_at DESC))[1] AS close_usd,
                    AVG(price_usd)                                   AS avg_price_usd,
                    COUNT(*)::INTEGER                                AS sample_count
                FROM completed_buckets
                GROUP BY asset_id, source, bucket_hour
                HAVING COUNT(*) >= %s
            )
            INSERT INTO gram_market.hourly_candles (
                asset_id, source, candle_type, bucket_hour,
                open_usd, high_usd, low_usd, close_usd,
                avg_price_usd, sample_count, updated_at
            )
            SELECT
                asset_id, source, 'snapshot_agg', bucket_hour,
                open_usd, high_usd, low_usd, close_usd,
                avg_price_usd, sample_count, NOW()
            FROM aggregated
            ON CONFLICT (asset_id, source, candle_type, bucket_hour) DO UPDATE
            SET
                open_usd      = EXCLUDED.open_usd,
                high_usd      = EXCLUDED.high_usd,
                low_usd       = EXCLUDED.low_usd,
                close_usd     = EXCLUDED.close_usd,
                avg_price_usd = EXCLUDED.avg_price_usd,
                sample_count  = EXCLUDED.sample_count,
                updated_at    = NOW()
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (asset_id, source, max(1, min_samples)))
                affected = cur.rowcount or 0
            conn.commit()
        return affected

    def get_hourly_candle_stats(self, asset_id: int) -> dict[str, Any]:
        sql = """
            SELECT
                COUNT(*)::INTEGER AS total_candles,
                MIN(bucket_hour)  AS earliest_hour,
                MAX(bucket_hour)  AS latest_hour,
                COALESCE(SUM(sample_count), 0)::INTEGER AS total_aggregated_samples
            FROM gram_market.hourly_candles
            WHERE asset_id = %s AND candle_type = 'snapshot_agg'
        """
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (asset_id,))
                row = cur.fetchone()
        return row or {
            "total_candles": 0,
            "earliest_hour": None,
            "latest_hour": None,
            "total_aggregated_samples": 0,
        }
