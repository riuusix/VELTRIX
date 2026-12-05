"""Seed idempoten untuk aset awal terkonfirmasi VELTRIX (Native GRAM pada TON)."""

from app.config import get_settings
from app.db import MarketRepository

# Identitas final terkonfirmasi (https://gram.org):
# Native cryptocurrency TON (sebelumnya Toncoin), BUKAN Gram PoW Jetton (gram-2).
DEFAULT_GRAM_ASSET = {
    "symbol": "GRAM",
    "name": "Gram",
    "network": "ton",
    "contract_address": None,
    "provider": "coingecko",
    "provider_asset_id": "the-open-network",
    "is_active": True,
}


def seed_default_assets(repo: MarketRepository) -> dict:
    return repo.upsert_asset(**DEFAULT_GRAM_ASSET)


def main() -> None:
    settings = get_settings()
    repo = MarketRepository(settings.database_url)
    asset = seed_default_assets(repo)
    print(
        f"Aset tersimpan: id={asset['id']} symbol={asset['symbol']} "
        f"network={asset['network']} contract_address={asset['contract_address']} "
        f"provider={asset['provider']} provider_asset_id={asset['provider_asset_id']} "
        f"is_active={asset['is_active']}"
    )


if __name__ == "__main__":
    main()
