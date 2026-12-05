# 21 — Complete ML Pipeline Audit (VELTRIX Phase 6.5.1)

## 1. Pipeline Architecture & Code Map
| Stage | File & Function | Responsibility |
|---|---|---|
| 1. Data Retrieval | `backend/app/db.py` (`get_price_history`, `get_hourly_candle_stats`, `get_recent_collector_runs`) | Reads raw `gram_market.market_prices` (USD base) & `hourly_candles`. |
| 2. Cleaning & Dedup | `backend/app/analysis.py` (`prepare_price_series`) | Parses UTC timestamps, rejects `NULL`/`<=0`/non-finite prices, sorts chronologically, deduplicates identical timestamps keeping latest. |
| 3. Feature Engineering | `backend/app/ml.py` (`compute_feature_vector`, `FEATURE_NAMES`) | 19 strictly causal features (`price_usd`, `ret_1/5/15_pct`, `sma_7/20/50`, `ema_7/20/50`, `rsi_14`, `macd_line/signal/hist`, `volatility_10_pct`, cyclic `hour`/`dow` sin/cos). Warmup = `50`. |
| 4. Target Alignment | `backend/app/ml.py` (`build_supervised_dataset`) | Two-pointer scan with 1-to-1 target matching (`used_target_indices`) within horizon tolerance (`1H: ±10m`, `24H: ±30m`, `7D: ±2h`). |
| 5. Purged Split | `backend/app/ml.py` (`purged_chronological_split`) | Chronological 80/20 split purging any training row whose `target_timestamp > val_start_ts`. |
| 6. Training & Qualification | `backend/app/ml.py` (`train_and_evaluate_horizon`, `is_manifest_qualified`) & `backend/app/train_models.py` | Compares `naive_baseline`, `linear_regression`, `random_forest` (`n=50, depth=6, seed=42`), `gradient_boosting` (`n=50, depth=3, lr=0.05, seed=42`). Qualifies **only** ML models strictly beating `naive_baseline` on finite validation RMSE. |
| 7. Persistence & Verification | `backend/app/ml.py` (`_load_verified_model`, `_file_sha256`) | Saves `.joblib` + `*_latest.json` manifest in `backend/artifacts/ml/` with SHA-256 verification before inference. |
| 8. Readiness & Monitoring | `backend/app/readiness.py` (`assess_ml_readiness`, `build_prediction_monitoring`) & `backend/app/ml.py` (`evaluate_predictions_against_actuals`) | 4-stage readiness (`feature_ready`, `training_ready`, `validation_ready`, `evaluation_ready`), explicit `rejection_reasons`, staleness monitoring, and prediction-vs-actual verification. |
| 9. API Delivery | `backend/app/main.py` (`/api/predictions/latest`, `/api/predictions/history`, `/api/ml/models`, `/api/ml/evaluation`, `/api/ml/readiness`, `/api/ml/monitoring`) | Read-only JSON delivery; never trains on API requests; `uncertainty_enabled: false`. |

## 2. Verified Defects Found & Fixed in Phase 6.5
1. **Unqualified / Naive Model Qualification Bug (Fixed)**: Previously `min(evaluations)` could select `naive_baseline` and save a `"status": "trained"` manifest that `predict_horizon` served as `"qualification_status": "qualified"`. Fixed via `is_manifest_qualified()` and strict baseline-beating gate (`status: "unqualified_worse_than_baseline"` when no ML model beats baseline).
2. **`MIN_ALIGNED_SAMPLES = 60` Not Enforced (Fixed)**: `45 train + 12 val = 57` previously bypassed the documented `60` aligned sample floor. Now enforced in both `train_and_evaluate_horizon` and `assess_ml_readiness`.
3. **Non-Finite Metric Guard Missing (Fixed)**: `compute_regression_metrics` now rejects `NaN`/`Inf` inputs with `ValueError`.
4. **Readiness Evaluation & Rejection Reasons (Fixed)**: `assess_ml_readiness` now validates `is_manifest_qualified(manifest)` for `evaluation_ready` and exposes explicit `rejection_reasons`.

## 3. Areas Already Working Correctly vs Needing Data
- **Working correctly**: Zero look-ahead feature computation, 1-to-1 target matching, purged chronological split, SHA-256 tamper rejection, honest `uncertainty_enabled: false`, and GRAM identity isolation (`the-open-network`).
- **Needs more live data**: Current `gram_market.market_prices` has `9` valid snapshots — insufficient for live training on any horizon (`1H`, `24H`, `7D`).
