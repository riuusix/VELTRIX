# 23 — Feature Engineering & Leakage Audit (VELTRIX Phase 6.5.3)

## 1. Mathematical Definitions (`backend/app/analysis.py` & `backend/app/ml.py`)
All 19 features are computed strictly from `points[:i + 1]` (observations at or before forecast timestamp `t_i`; minimum warmup = `50` snapshots):

| Group | Features | Formula & Warmup | Leakage Audit |
|---|---|---|---|
| **Spot & Returns** | `price_usd`, `ret_1_pct`, `ret_5_pct`, `ret_15_pct` | $p_t$, $\frac{p_t - p_{t-k}}{p_{t-k}} \times 100$ for $k \in \{1, 5, 15\}$ | Causal (`prices[-1]`, `[-2]`, `[-6]`, `[-16]`). Zero look-ahead. |
| **SMA** | `sma_7`, `sma_20`, `sma_50` | $\frac{1}{w}\sum_{j=t-w+1}^{t} p_j$ (returns `None` if `len < w`) | Causal rolling tail window. |
| **EMA** | `ema_7`, `ema_20`, `ema_50` | Seeded with `SMA(w)` on first $w$ points, then $\text{EMA}_t = p_t \cdot k + \text{EMA}_{t-1}(1-k)$ with $k = \frac{2}{w+1}$ | Strictly forward recursion from index 0 to $t$. |
| **Wilder RSI (14)** | `rsi_14` | Initial 14-period average gain/loss, Wilder smoothing $\text{avg}_t = \frac{13 \cdot \text{avg}_{t-1} + x_t}{14}$; flat market (`gain=0, loss=0`) $\to 50.0$; zero loss (`gain>0, loss=0`) $\to 100.0$ | Causal (`len >= 15`); safe against division by zero. |
| **MACD (12, 26, 9)** | `macd_line`, `macd_signal`, `macd_hist` | $\text{EMA}_{12} - \text{EMA}_{26}$, signal = $\text{EMA}_9(\text{MACD})$, hist = $\text{MACD} - \text{signal}$ (`len >= 34`) | Causal; aligned to final index $t$. |
| **Volatility** | `volatility_10_pct` | Sample `stdev` of last 10 step-to-step percentage returns (`prices[-11:]`) | Causal; non-destructive (no future imputation). |
| **Cyclic Time** | `hour_sin`, `hour_cos`, `dow_sin`, `dow_cos` | $\sin/\cos(2\pi \cdot \text{hour}/24)$ and $\sin/\cos(2\pi \cdot \text{dow}/7)$ from UTC `latest.bucket_at` | Deterministic timestamp encoding at $t_i$. |

## 2. Leakage & Missing-Value Verdict
- **Look-Ahead Bias**: **NONE DETECTED** (verified by `test_feature_leakage_prevention`: mutating `rows[-1]` to `999.0` leaves `ds.X[0]` bit-for-bit identical).
- **Missing Observations**: Never interpolated or backfilled with future values; if any indicator returns `None`, `compute_feature_vector` returns `None` and the row is excluded.
- **Known Limitation**: Returns and moving averages are indexed by snapshot step rather than fixed wall-clock minutes when sampling gaps exist; this is mitigated by `assess_data_quality` gap reporting and continuous 60s collection.
