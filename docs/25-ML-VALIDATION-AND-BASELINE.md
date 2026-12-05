# 25 — Validation Methodology, Baseline & Metrics Audit (VELTRIX Phase 6.5.5)

## 1. Candidate Models & Reproducibility
| Model | Configuration | Deterministic |
|---|---|---|
| `naive_baseline` | Persistence forecast: $\hat{y}_{t+h} = p_t$ (feature index `0`) | Yes |
| `linear_regression` | `sklearn.linear_model.LinearRegression()` | Yes |
| `random_forest` | `RandomForestRegressor(n_estimators=50, max_depth=6, random_state=42)` | Yes |
| `gradient_boosting` | `GradientBoostingRegressor(n_estimators=50, max_depth=3, learning_rate=0.05, random_state=42)` | Yes |

## 2. Baseline & Qualification Gate (Hardened in Phase 6.5)
- **Baseline Validity**: For price-level regression on short/medium crypto horizons, persistence ($\hat{y} = p_t$) is the standard, hardest-to-beat zero-skill benchmark.
- **Qualification Rule (Fixed)**:
  - A model is qualified **if and only if** it is a non-baseline ML model (`linear_regression`, `random_forest`, or `gradient_boosting`) whose validation RMSE is finite, non-negative, and **strictly lower** than `naive_baseline` RMSE (`rmse < baseline_rmse`).
  - If no ML model beats `naive_baseline`, `train_and_evaluate_horizon` returns `status: "unqualified_worse_than_baseline"`, `qualified: False`, and writes **no** active forecast manifest.
  - `predict_horizon` and `assess_ml_readiness` enforce `is_manifest_qualified(manifest)` before serving any prediction.

## 3. Regression Metrics Audit (`compute_regression_metrics`)
- **MAE**: Average absolute USD error; directly interpretable in USD, less sensitive to single spikes.
- **RMSE**: Penalizes large forecast misses quadratically; used as the primary model selection criterion.
- **sMAPE (%)**: Scale-independent percentage error with zero-denominator guard (`abs(a) + abs(b) > 0`).
- **Hardening Added**: Non-finite inputs (`NaN` / `Inf`) now raise `ValueError` instead of propagating invalid metrics.

## 4. Known Validation Limitation
- Current validation uses a single purged 80/20 chronological split. Once live history exceeds several weeks (`>= 500` aligned targets per horizon), upgrading to multi-fold expanding-window (walk-forward) validation is recommended to measure stability across regimes.
