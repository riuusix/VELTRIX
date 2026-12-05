# 22 — Historical Data Integrity Audit (VELTRIX Phase 6.5.2)

**Audit Timestamp**: 2026-12-05 (Live Read-Only Query on Supabase `TrackerThings` / `gram_market`)

## 1. Live `gram_market` Measurements
| Metric | Verified Live Value | Status |
|---|---:|---|
| Active assets (`GRAM` native TON, `the-open-network`, `contract_address=NULL`) | `1` | **PASS** |
| Total `market_prices` rows | `9` | **PASS (Integrity)** / **INSUFFICIENT (ML)** |
| Invalid USD prices (`NULL` or `<= 0`) | `0` | **PASS** |
| Duplicate `(asset_id, source, bucket_at)` keys | `0` | **PASS** |
| Earliest / Latest snapshot (UTC) | `2026-12-01 19:48:00+00` → `2026-12-05 11:37:00+00` | **PASS** (UTC consistent) |
| Total historical span | `87.82 hours` | Sufficient for `1H`/`24H` span only; sparse (`4` gaps) |
| Completed `hourly_candles` (`snapshot_agg`, `sample_count >= 2`) | `2` (`0` invalid) | **PASS** |
| `collector_runs` | `12` total (`12` success, `0` failed — `100%`) | **PASS** |

## 2. Hourly Aggregation Verification (`collector-go/db.go` & `backend/app/db.py`)
- Uses `candle_type = 'snapshot_agg'` exclusively for completed UTC hours (`bucket_hour < date_trunc('hour', now())`).
- Requires `HAVING COUNT(*) >= 2` valid USD snapshots per hour.
- Idempotent `ON CONFLICT (asset_id, source, candle_type, bucket_hour) DO UPDATE`; never alters or deletes raw `market_prices`.

## 3. Root-Cause Distinction (Data vs Implementation)
| Horizon | Min Span | Feature Warmup (`>=50`) | Aligned Targets (`>=60`) | Purged Train (`>=45`) / Val (`>=12`) | Root Blocker |
|---|---:|---:|---:|---:|---|
| **1H** | `4.0h` (span `87.82h` ok) | `9 / 50` (**FAIL**) | `0 / 60` (**FAIL**) | `0 / 45`, `0 / 12` | **Insufficient continuous snapshots** (collector stopped between manual/test runs) |
| **24H** | `72.0h` (span `87.82h` ok) | `9 / 50` (**FAIL**) | `0 / 60` (**FAIL**) | `0 / 45`, `0 / 12` | **Insufficient continuous snapshots** |
| **7D** | `336.0h` (`87.82h` **FAIL**) | `9 / 50` (**FAIL**) | `0 / 60` (**FAIL**) | `0 / 45`, `0 / 12` | **Insufficient historical duration + snapshots** |

## 4. Collector Operational State (Phase 6.5 Section 15)
- Windows Task Scheduler `VELTRIX-Go-Collector` is currently **`Ready` (stopped, `ActiveProcessCount: 0`)**.
- To resume temporary local data accumulation safely (with PostgreSQL advisory lock): `.\scripts\collector-task.ps1 -Action start`.
- Note: Local Windows collection pauses whenever the PC is off; continuous 24/7 accumulation requires the Phase 8 Ubuntu VPS deployment.
