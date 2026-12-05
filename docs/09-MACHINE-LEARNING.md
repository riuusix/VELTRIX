# 09 — Machine Learning & Prediksi (VELTRIX)

## 1. Status Implementasi & Validasi

| Komponen | Status |
|----------|--------|
| Dataset preparation, feature engineering, model comparison, SHA-256 persistence (`backend/app/ml.py`) | **Implemented & Tested** (pada fixture sintetis unit test) |
| Prediction & ML API (`/api/predictions/latest`, `/api/predictions/history`, `/api/ml/models`, `/api/ml/evaluation`) | **Implemented & Tested** |
| Dashboard Predictions Panel (`frontend/components/predictions-panel.tsx`) | **Implemented & Verified Live** (menampilkan `Model unavailable` secara jujur) |
| **Live Model Training & Live Evaluation (`1H`, `24H`, `7D`)** | **Unavailable due to insufficient data** (pemeriksaan `2026-12-05 10:01 UTC`: `gram_market.market_prices` memiliki `4` snapshot dengan rentang `0.82 jam`) |
| **Production Readiness** | **Belum production-ready** — akurasi aktual model pada data pasar live GRAM belum tervalidasi |

## 2. Dataset Preparation & Pencegahan Data Leakage
- **Sumber**: `gram_market.market_prices` (basis: `periodic_market_snapshots`, **bukan** exchange OHLCV).
- **Target**: Harga masa depan dalam **USD** (`price_usd`). IDR hasil konversi kurs dinamis **tidak pernah** dijadikan target model.
- **Pembersihan**: Urut kronologis `bucket_at` UTC ascending, deduplikasi timestamp (ambil terakhir), buang nilai `NULL`/negatif/non-finite tanpa interpolasi.
- **Kualifikasi Dataset per Horizon (Phase 5.4)**:

| Horizon | Target Offset | Toleransi | Minimum span | Min Train | Min Validation |
|---------|---------------|-----------|-------------:|----------:|---------------:|
| `1H` | `t + 1 jam` | `±10 menit` | `4 jam` | `45` | `12` |
| `24H` | `t + 24 jam` | `±30 menit` | `72 jam (3 hari)` | `45` | `12` |
| `7D` | `t + 7 hari` | `±2 jam` | `336 jam (14 hari)` | `45` | `12` |

  - **1-to-1 Target Matching**: Setiap observasi masa depan hanya boleh dipakai maksimal 1 kali sebagai target (`duplicate_targets_prevented`). Jika tidak ada observasi nyata dalam toleransi, baris dilewati tanpa interpolasi.
- **Zero Leakage & Purged Chronological Split**: Fitur pada indeks `i` dihitung murni dari `points[:i + 1]`, dan split kronologis 80/20 menerapkan **purge** terhadap setiap baris training yang `target_timestamp`-nya menembus batas awal validasi (`target_ts <= val_start_ts`).
- **4 Tahap Kesiapan Terpisah**: `feature_ready` → `training_ready` → `validation_ready` → `evaluation_ready`.
- **Verifikasi Prediksi vs Aktual**: `evaluate_predictions_against_actuals` membandingkan estimasi terhadap observasi aktual hanya setelah `target_at` terlewati; `uncertainty_enabled` dipertahankan `false` hingga metode estimasi interval tervalidasi.

## 3. Feature List (19 Fitur Kausal)
`price_usd`, `ret_1_pct`, `ret_5_pct`, `ret_15_pct`, `sma_7`, `sma_20`, `sma_50`, `ema_7`, `ema_20`, `ema_50`, `rsi_14`, `macd_line`, `macd_signal`, `macd_hist`, `volatility_10_pct`, `hour_sin`, `hour_cos`, `dow_sin`, `dow_cos`.

## 4. Perbandingan Model & Metrik Evaluasi
Empat model dibandingkan pada split validasi kronologis yang sama:
1. `naive_baseline` ($\hat{y}_{t+h} = P_t$)
2. `linear_regression` (`scikit-learn`)
3. `random_forest` (`n_estimators=50`, `max_depth=6`, `random_state=42`)
4. `gradient_boosting` (`n_estimators=50`, `max_depth=3`, `learning_rate=0.05`, `random_state=42`)

Metrik validasi: **MAE**, **RMSE**, **sMAPE** (aman terhadap nol), dan flag `beats_baseline`. Model dipilih berdasarkan **validation RMSE terendah**, bukan training score.

## 5. Persistensi Model & Keamanan
- Artifact model disimpan di `backend/artifacts/ml/` (di-ignore Git): file `.joblib` + manifest JSON (`{symbol}_{horizon}_latest.json`) berisi `model_version`, `trained_at`, `dataset_fingerprint` (SHA-256), `feature_names`, `evaluation`, dan `artifact_sha256`.
- Sebelum memuat `.joblib`, service memverifikasi **checksum SHA-256** terhadap manifest agar file yang dimodifikasi/tidak tepercaya ditolak.
