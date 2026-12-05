"""VELTRIX Phase 5 (Part A) — Dynamic Currency Exchange Rate Provider & Cache.

USD adalah base currency. Konversi ke IDR dilakukan secara dinamis melalui
adapter provider kurs resmi (default: Frankfurter / European Central Bank)
dengan TTL cache dan stale fallback yang jujur.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
import httpx


class CurrencyProviderError(RuntimeError):
    """Error saat mengambil atau memvalidasi kurs dari provider eksternal."""


@dataclass(frozen=True)
class ExchangeRateQuote:
    base: str
    quote: str
    rate: Decimal
    source: str
    last_updated: str | None
    fetched_at: datetime


class RateProvider(Protocol):
    source: str

    def fetch_rate(self, base: str, quote: str) -> ExchangeRateQuote: ...


def convert_usd_to_quote(
    amount_usd: Decimal | str | float | int | None,
    rate: Decimal | None,
) -> Decimal | None:
    """Mengonversi USD ke mata uang target menggunakan presisi Decimal tanpa pembulatan dini."""
    if amount_usd is None or rate is None:
        return None
    if isinstance(amount_usd, bool):
        return None
    try:
        dec_usd = amount_usd if isinstance(amount_usd, Decimal) else Decimal(str(amount_usd))
    except (InvalidOperation, ValueError):
        return None
    if not dec_usd.is_finite() or not rate.is_finite() or rate <= 0:
        return None
    return dec_usd * rate


class FrankfurterRateProvider:
    """Adapter resmi Frankfurter API (European Central Bank reference rates).

    Dokumentasi: https://frankfurter.dev/
    """

    source = "frankfurter_ecb"

    def __init__(
        self,
        base_url: str = "https://api.frankfurter.dev/v1",
        timeout: float = 10.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def fetch_rate(self, base: str, quote: str) -> ExchangeRateQuote:
        base_code = base.strip().upper()
        quote_code = quote.strip().upper()
        url = f"{self.base_url}/latest"
        headers = {"Accept": "application/json", "User-Agent": "VELTRIX/0.5"}
        params = {"base": base_code, "symbols": quote_code}

        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.get(url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise CurrencyProviderError(
                f"Timeout saat mengakses Frankfurter API ({self.timeout}s)."
            ) from exc
        except httpx.HTTPError as exc:
            raise CurrencyProviderError(f"Kegagalan jaringan ke Frankfurter API: {exc}") from exc

        if response.status_code != 200:
            raise CurrencyProviderError(
                f"Frankfurter API mengembalikan HTTP {response.status_code}."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise CurrencyProviderError("Respons Frankfurter API bukan JSON valid.") from exc

        if not isinstance(payload, dict):
            raise CurrencyProviderError("Payload Frankfurter API bukan JSON object.")

        rates = payload.get("rates")
        if not isinstance(rates, dict) or quote_code not in rates:
            raise CurrencyProviderError(f"Kurs {base_code}/{quote_code} tidak ditemukan di respons.")

        raw_rate = rates[quote_code]
        if isinstance(raw_rate, bool):
            raise CurrencyProviderError("Nilai kurs boolean tidak valid.")
        try:
            dec_rate = Decimal(str(raw_rate))
        except (InvalidOperation, ValueError) as exc:
            raise CurrencyProviderError(f"Nilai kurs tidak valid: {raw_rate!r}") from exc

        if not dec_rate.is_finite() or dec_rate <= 0:
            raise CurrencyProviderError(f"Nilai kurs harus positif: {raw_rate!r}")

        provider_date = payload.get("date")
        last_updated = str(provider_date) if isinstance(provider_date, str) and provider_date else None

        return ExchangeRateQuote(
            base=base_code,
            quote=quote_code,
            rate=dec_rate,
            source=self.source,
            last_updated=last_updated,
            fetched_at=datetime.now(timezone.utc),
        )


class CurrencyRateService:
    """Cache kurs in-memory dengan TTL & stale fallback eksplisit."""

    def __init__(
        self,
        provider: RateProvider,
        cache_ttl_seconds: int = 3600,
    ) -> None:
        self.provider = provider
        self.cache_ttl_seconds = max(60, cache_ttl_seconds)
        self._cache: dict[tuple[str, str], ExchangeRateQuote] = {}

    def get_rate(
        self,
        base: str = "USD",
        quote: str = "IDR",
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        base_code = base.strip().upper()
        quote_code = quote.strip().upper()
        current_time = now or datetime.now(timezone.utc)

        if base_code == quote_code:
            return {
                "base": base_code,
                "quote": quote_code,
                "rate": "1",
                "source": "identity",
                "status": "fresh",
                "last_updated": current_time.date().isoformat(),
                "fetched_at": current_time.isoformat(),
                "cache": {
                    "hit": True,
                    "ttl_seconds": self.cache_ttl_seconds,
                    "age_seconds": 0,
                },
                "error": None,
            }

        key = (base_code, quote_code)
        cached = self._cache.get(key)
        if cached is not None:
            age = max(0.0, (current_time - cached.fetched_at).total_seconds())
            if age <= self.cache_ttl_seconds:
                return self._format_response(
                    cached,
                    status="fresh",
                    cache_hit=True,
                    age_seconds=int(age),
                    error=None,
                )

        try:
            fresh = self.provider.fetch_rate(base_code, quote_code)
            self._cache[key] = fresh
            return self._format_response(
                fresh,
                status="fresh",
                cache_hit=False,
                age_seconds=0,
                error=None,
            )
        except CurrencyProviderError as exc:
            if cached is not None:
                age = max(0.0, (current_time - cached.fetched_at).total_seconds())
                return self._format_response(
                    cached,
                    status="stale",
                    cache_hit=True,
                    age_seconds=int(age),
                    error=str(exc),
                )
            return {
                "base": base_code,
                "quote": quote_code,
                "rate": None,
                "source": self.provider.source,
                "status": "unavailable",
                "last_updated": None,
                "fetched_at": None,
                "cache": {
                    "hit": False,
                    "ttl_seconds": self.cache_ttl_seconds,
                    "age_seconds": None,
                },
                "error": str(exc),
            }

    def _format_response(
        self,
        quote: ExchangeRateQuote,
        *,
        status: str,
        cache_hit: bool,
        age_seconds: int,
        error: str | None,
    ) -> dict[str, Any]:
        return {
            "base": quote.base,
            "quote": quote.quote,
            "rate": str(quote.rate),
            "source": quote.source,
            "status": status,
            "last_updated": quote.last_updated,
            "fetched_at": quote.fetched_at.isoformat(),
            "cache": {
                "hit": cache_hit,
                "ttl_seconds": self.cache_ttl_seconds,
                "age_seconds": age_seconds,
            },
            "error": error,
        }
