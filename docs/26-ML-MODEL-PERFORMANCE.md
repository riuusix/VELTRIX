# 26 — Model Performance & Resource Benchmark (VELTRIX Phase 6.5.6 & 6.5.10)

## 1. Live GRAM Model Comparison Table (Actual Market Data)
Current `gram_market.market_prices` contains `9` valid snapshots (`0` aligned targets across all horizons). Live training is honestly gated (`skipped_insufficient_data`):

| Horizon | Model | Validation samples | MAE | RMSE | sMAPE | Baseline result | Qualification |
|---|---|---:|---:|---:|---:|---|---|
| **1H** | `naive_baseline` / `linear_regression` / `random_forest` / `gradient_boosting` | `0` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | **NOT QUALIFIED** (`9/50` warmup, `0/60` aligned) |
| **24H** | `naive_baseline` / `linear_regression` / `random_forest` / `gradient_boosting` | `0` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | **NOT QUALIFIED** (`9/50` warmup, `0/60` aligned) |
| **7D** | `naive_baseline` / `linear_regression` / `random_forest` / `gradient_boosting` | `0` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | `NOT ENOUGH DATA` | **NOT QUALIFIED** (`87.82h/336h` span, `9/50` warmup) |

## 2. Offline Pipeline Performance & Resource Benchmark (Synthetic 500-Row Fixture)
> **Note**: Measured on an isolated 500-row hourly synthetic fixture in a temporary directory (`450` aligned samples) solely to profile execution time and memory — **not** live GRAM predictive accuracy.

| Stage | Measured Time | Notes |
|---|---:|---|
| Dataset prep & 19-feature engineering (`build_supervised_dataset`) | `1,430.2 ms` | Pure Python, zero look-ahead |
| Full 4-model train + eval + SHA-256 artifact save (`train_and_evaluate_horizon`) | `9,258.0 ms` | Includes cold lazy-import of `scikit-learn` & `joblib` |
| Single-horizon inference (`predict_horizon` + SHA-256 verify + load) | `31.3 ms` | Fast enough for synchronous API delivery |
| Peak Python traced memory (`tracemalloc`) | `58.46 MB` | Safe for 1–2 GB Ubuntu VPS |

## 3. Operational Recommendation
- **Never train on API requests**: Keep training strictly in scheduled CLI runs (`python -m app.train_models`, e.g., daily cron/systemd timer after data qualifies) so training never impacts FastAPI or Go Collector (~19 MB RAM).
- **Accumulation requirement**: Resume continuous 60s collection (`.\scripts\collector-task.ps1 -Action start` temporarily on Windows, then `veltrix-collector.service` 24/7 on VPS) until each horizon independently clears warmup (`>=50`), span (`4h / 72h / 336h`), aligned targets (`>=60`), purged train (`>=45`), and validation (`>=12`).
