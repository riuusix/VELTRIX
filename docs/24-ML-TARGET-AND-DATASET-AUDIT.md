# 24 — Target Alignment & Dataset Construction Audit (VELTRIX Phase 6.5.4)

## 1. Horizon Specifications (`HORIZON_SPECS` in `backend/app/ml.py`)
| Horizon | Target Offset (`delta`) | Matching Tolerance | Min Historical Span | Min Aligned | Min Purged Train | Min Val |
|---|---:|---:|---:|---:|---:|---:|
| **1H** | `+1 hour` | `±10 minutes` | `4.0 hours` | `60` | `45` | `12` |
| **24H** | `+24 hours` | `±30 minutes` | `72.0 hours (3 days)` | `60` | `45` | `12` |
| **7D** | `+7 days` | `±2 hours` | `336.0 hours (14 days)` | `60` | `45` | `12` |

## 2. Matching Algorithm Audit (`build_supervised_dataset`)
- **Chronological Ordering**: Guaranteed by `prepare_price_series(raw_rows)` before scanning. No random shuffling occurs anywhere in the pipeline.
- **Future-Only Constraint**: Candidate index `k` strictly requires `k > i` and `points[k].bucket_at` within `[t_i + delta - tolerance, t_i + delta + tolerance]`, selecting minimum `|t_k - (t_i + delta)|`.
- **One-to-One Matching**: `used_target_indices: set[int]` ensures each future observation can serve as a target at most once (`duplicate_targets_prevented` counter verified by `test_duplicate_future_target_prevented_and_insufficient_span_rejected`).
- **Missing Future Observations**: Rows without an unused future observation inside tolerance are skipped — never interpolated or synthesized.

## 3. Purged Chronological Split (`purged_chronological_split`)
- Computes `split_idx = int(total * 0.8)` and `val_start_ts = dataset.timestamps[split_idx]`.
- Retains only training indices `i < split_idx` satisfying `dataset.target_timestamps[i] <= val_start_ts`.
- Any training sample whose future target crosses into the validation window is purged (`purged_overlap` recorded in manifest and readiness response).

## 4. Defect Fixed in Phase 6.5
- Enforced `aligned_count >= MIN_ALIGNED_SAMPLES (60)` explicitly in both `train_and_evaluate_horizon` and `assess_ml_readiness` (previously `45 + 12 = 57` could pass without reaching `60`).
