"""CLI training ter-gating untuk VELTRIX ML (hanya melatih jika dataset aktual memadai)."""

import json
import sys

from app.config import get_settings
from app.db import MarketRepository
from app.ml import DEFAULT_ARTIFACTS_DIR, HORIZON_SPECS, train_and_evaluate_horizon
from app.readiness import assess_ml_readiness


def main() -> None:
    symbol = sys.argv[1].upper() if len(sys.argv) > 1 else "GRAM"
    settings = get_settings()
    repo = MarketRepository(settings.database_url)

    asset = repo.get_asset_by_symbol(symbol)
    if not asset:
        print(f"Aset aktif '{symbol}' tidak ditemukan.")
        raise SystemExit(1)

    rows = repo.get_price_history(int(asset["id"]), limit=50000)
    readiness = assess_ml_readiness(
        asset=asset,
        raw_rows=rows,
        expected_interval_seconds=settings.collector_interval_seconds,
        artifacts_dir=DEFAULT_ARTIFACTS_DIR,
    )

    results = {}
    for item in readiness["horizons"]:
        horizon = item["horizon"]
        if item["readiness_status"] == "insufficient_data":
            results[horizon] = {
                "status": "skipped_insufficient_data",
                "sample_count": item["sample_count"],
                "aligned_target_count": item["aligned_target_count"],
                "required_aligned_samples": item["required_aligned_samples"],
            }
            continue

        results[horizon] = train_and_evaluate_horizon(
            rows,
            symbol=symbol,
            horizon=horizon,
            artifacts_dir=DEFAULT_ARTIFACTS_DIR,
        )

    print(json.dumps({"symbol": symbol, "horizons": results}, indent=2))


if __name__ == "__main__":
    main()
