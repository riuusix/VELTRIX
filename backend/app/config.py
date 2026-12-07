"""Konfigurasi aplikasi VELTRIX berbasis environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv

_BACKEND_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(_BACKEND_ENV_PATH)


@dataclass(frozen=True)
class Settings:
    env: str
    database_url: str
    coingecko_api_key: str | None
    coingecko_base_url: str
    fx_base_url: str
    fx_cache_ttl_seconds: int
    collector_interval_seconds: int
    http_timeout_seconds: float
    cors_origins: list[str]
    api_rate_limit_per_minute: int
    telegram_bot_token: str | None
    telegram_allowed_chat_ids: frozenset[str]
    telegram_webhook_secret: str | None
    telegram_alert_price_change_pct: float
    telegram_alert_cooldown_seconds: int
    telegram_request_timeout_seconds: float
    collector_cron_secret: str | None


def get_settings() -> Settings:
    raw_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000")
    origins = [o.strip() for o in raw_origins.split(",") if o.strip()]

    interval = int(os.getenv("COLLECTOR_INTERVAL_SECONDS", "60"))
    if interval < 10:
        raise ValueError("COLLECTOR_INTERVAL_SECONDS harus >= 10 untuk mematuhi rate limit.")

    timeout = float(os.getenv("HTTP_TIMEOUT_SECONDS", "15"))
    if timeout <= 0:
        raise ValueError("HTTP_TIMEOUT_SECONDS harus > 0.")

    raw_chat_ids = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS") or os.getenv("TELEGRAM_CHAT_ID") or ""
    allowed_chats = frozenset(c.strip() for c in raw_chat_ids.split(",") if c.strip())

    return Settings(
        env=os.getenv("ENV", "development").strip().lower() or "development",
        database_url=os.getenv("DATABASE_URL", "").strip(),
        coingecko_api_key=os.getenv("COINGECKO_API_KEY", "").strip() or None,
        coingecko_base_url=os.getenv(
            "COINGECKO_BASE_URL", "https://api.coingecko.com/api/v3"
        ).rstrip("/"),
        fx_base_url=os.getenv(
            "FX_BASE_URL", "https://api.frankfurter.dev/v1"
        ).rstrip("/"),
        fx_cache_ttl_seconds=max(60, int(os.getenv("FX_CACHE_TTL_SECONDS", "3600"))),
        collector_interval_seconds=interval,
        http_timeout_seconds=timeout,
        cors_origins=origins,
        api_rate_limit_per_minute=max(10, int(os.getenv("API_RATE_LIMIT_PER_MINUTE", "120"))),
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip() or None,
        telegram_allowed_chat_ids=allowed_chats,
        telegram_webhook_secret=os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip() or None,
        telegram_alert_price_change_pct=max(
            0.5, float(os.getenv("TELEGRAM_ALERT_PRICE_CHANGE_PCT", "5.0"))
        ),
        telegram_alert_cooldown_seconds=max(
            60, int(os.getenv("TELEGRAM_ALERT_COOLDOWN_SECONDS", "1800"))
        ),
        telegram_request_timeout_seconds=max(
            1.0, float(os.getenv("TELEGRAM_REQUEST_TIMEOUT_SECONDS", "20"))
        ),
        collector_cron_secret=os.getenv("COLLECTOR_CRON_SECRET", "").strip() or None,
    )
