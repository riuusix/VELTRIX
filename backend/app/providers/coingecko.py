"""Adapter CoinGecko API untuk mengambil snapshot harga pasar."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import httpx


class ProviderError(RuntimeError):
    """Error saat mengambil atau memvalidasi data dari provider pasar."""


@dataclass(frozen=True)
class MarketQuote:
    provider: str
    provider_asset_id: str
    price_usd: Decimal | None
    price_idr: Decimal | None
    volume_24h_usd: Decimal | None
    market_cap_usd: Decimal | None
    observed_at: datetime | None
    fetched_at: datetime


def _to_nonneg_decimal(value: object, field_name: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ProviderError(f"Nilai boolean tidak valid untuk {field_name}.")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ProviderError(f"Nilai numerik tidak valid untuk {field_name}: {value!r}") from exc
    if not dec.is_finite() or dec < 0:
        raise ProviderError(f"Nilai {field_name} tidak boleh negatif/non-finite: {value!r}")
    return dec


def _to_utc_datetime(unix_ts: object) -> datetime | None:
    if unix_ts is None:
        return None
    if isinstance(unix_ts, bool) or not isinstance(unix_ts, (int, float)):
        raise ProviderError(f"Timestamp last_updated_at tidak valid: {unix_ts!r}")
    if unix_ts <= 0:
        return None
    return datetime.fromtimestamp(unix_ts, tz=timezone.utc)


def parse_simple_price_response(
    payload: object,
    provider_asset_ids: list[str],
    fetched_at: datetime,
) -> list[MarketQuote]:
    """Memvalidasi dan mengubah payload CoinGecko /simple/price menjadi list MarketQuote."""
    if not isinstance(payload, dict):
        raise ProviderError("Respons CoinGecko bukan JSON object.")

    quotes: list[MarketQuote] = []
    for asset_id in provider_asset_ids:
        entry = payload.get(asset_id)
        if not isinstance(entry, dict):
            continue

        price_usd = _to_nonneg_decimal(entry.get("usd"), "usd")
        price_idr = _to_nonneg_decimal(entry.get("idr"), "idr")
        if price_usd is None and price_idr is None:
            continue

        quotes.append(
            MarketQuote(
                provider="coingecko",
                provider_asset_id=asset_id,
                price_usd=price_usd,
                price_idr=price_idr,
                volume_24h_usd=_to_nonneg_decimal(entry.get("usd_24h_vol"), "usd_24h_vol"),
                market_cap_usd=_to_nonneg_decimal(entry.get("usd_market_cap"), "usd_market_cap"),
                observed_at=_to_utc_datetime(entry.get("last_updated_at")),
                fetched_at=fetched_at,
            )
        )
    return quotes


class CoinGeckoProvider:
    source = "coingecko"

    def __init__(
        self,
        base_url: str = "https://api.coingecko.com/api/v3",
        api_key: str | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def fetch_prices(self, provider_asset_ids: list[str]) -> list[MarketQuote]:
        unique_ids = list(dict.fromkeys(i.strip() for i in provider_asset_ids if i.strip()))
        if not unique_ids:
            return []

        headers = {
            "Accept": "application/json",
            "User-Agent": "VELTRIX/0.2",
        }
        if self.api_key:
            headers["x-cg-demo-api-key"] = self.api_key

        params = {
            "ids": ",".join(unique_ids),
            "vs_currencies": "usd,idr",
            "include_market_cap": "true",
            "include_24hr_vol": "true",
            "include_last_updated_at": "true",
        }

        url = f"{self.base_url}/simple/price"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.get(url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Timeout saat mengakses CoinGecko ({self.timeout}s).") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Kegagalan jaringan ke CoinGecko: {exc}") from exc

        if response.status_code == 429:
            raise ProviderError("CoinGecko rate limit tercapai (HTTP 429).")
        if response.status_code != 200:
            raise ProviderError(f"CoinGecko mengembalikan HTTP {response.status_code}.")

        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Respons CoinGecko bukan JSON yang valid.") from exc

        fetched_at = datetime.now(timezone.utc)
        quotes = parse_simple_price_response(payload, unique_ids, fetched_at)
        if not quotes:
            raise ProviderError(
                f"CoinGecko tidak mengembalikan data harga valid untuk: {', '.join(unique_ids)}"
            )
        return quotes
