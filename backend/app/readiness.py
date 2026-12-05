"""VELTRIX Phase 5.1 — Data Quality Monitoring & ML Readiness Assessment."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import statistics
from typing import Any

from app.analysis import _parse_positive_float, _parse_utc_timestamp, prepare_price_series
from app.ml import (
    DEFAULT_ARTIFACTS_DIR,
    HORIZON_SPECS,
    MIN_ALIGNED_SAMPLES,
    MIN_FEATURE_WARMUP,
    build_supervised_dataset,
    is_manifest_qualified,
    list_model_manifests,
    purged_chronological_split,
)


def assess_data_quality(
    *,
    asset: dict[str, Any],
    raw_rows: list[dict[str, Any]],
    collector_runs: list[dict[str, Any]],
    hourly_stats: dict[str, Any],
    expected_interval_seconds: int = 60,
) -> dict[str, Any]:
    """Menilai kualitas snapshot historis, gap timestamp, dan kesehatan collector."""
    invalid_price_count = 0
    seen_buckets: set[datetime] = set()
    duplicate_count = 0

    for row in raw_rows:
        ts = _parse_utc_timestamp(row.get("bucket_at"))
        price = _parse_positive_float(row.get("price_usd"))
        if ts is None or price is None:
            invalid_price_count += 1
            continue
        if ts in seen_buckets:
            duplicate_count += 1
        else:
            seen_buckets.add(ts)

    points = prepare_price_series(raw_rows)
    valid_count = len(points)

    gap_threshold_sec = max(120, expected_interval_seconds * 2)
    gap_count = 0
    largest_gap_sec: int | None = None
    intervals_sec: list[int] = []
    returns_pct: list[float] = []
    for i in range(1, valid_count):
        diff = int((points[i].bucket_at - points[i - 1].bucket_at).total_seconds())
        intervals_sec.append(diff)
        if largest_gap_sec is None or diff > largest_gap_sec:
            largest_gap_sec = diff
        if diff > gap_threshold_sec:
            gap_count += 1
        ret = ((points[i].price - points[i - 1].price) / points[i - 1].price) * 100.0
        returns_pct.append(ret)

    prices = [p.price for p in points]
    # Deteksi outlier return berbasis 3x IQR (hanya pelaporan, tidak pernah menghapus data)
    outlier_count = 0
    if len(returns_pct) >= 4:
        q1, _q2, q3 = statistics.quantiles(returns_pct, n=4)
        iqr = q3 - q1
        if iqr > 0:
            low_fence = q1 - 3.0 * iqr
            high_fence = q3 + 3.0 * iqr
            outlier_count = sum(1 for r in returns_pct if r < low_fence or r > high_fence)

    median_interval_sec = int(statistics.median(intervals_sec)) if intervals_sec else None

    span_hours = (
        round((points[-1].bucket_at - points[0].bucket_at).total_seconds() / 3600.0, 2)
        if valid_count >= 2
        else 0.0
    )

    finished_runs = [r for r in collector_runs if r.get("status") in ("success", "failed")]
    success_runs = [r for r in finished_runs if r.get("status") == "success"]
    failed_runs = [r for r in finished_runs if r.get("status") == "failed"]

    success_rate_pct = (
        round((len(success_runs) / len(finished_runs)) * 100.0, 2)
        if finished_runs
        else None
    )
    last_success = success_runs[0].get("finished_at") if success_runs else None
    last_success_iso = (
        last_success.isoformat()
        if isinstance(last_success, datetime)
        else (str(last_success) if last_success else None)
    )

    if valid_count == 0:
        quality_status = "unavailable"
    elif invalid_price_count > 0 or (success_rate_pct is not None and success_rate_pct < 80.0):
        quality_status = "degraded"
    elif valid_count < 10:
        quality_status = "insufficient_data"
    else:
        quality_status = "healthy"

    earliest_hr = hourly_stats.get("earliest_hour")
    latest_hr = hourly_stats.get("latest_hour")

    return {
        "asset": asset,
        "status": quality_status,
        "data_basis": "periodic_market_snapshots",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "snapshots": {
            "total_rows": len(raw_rows),
            "valid_usd_count": valid_count,
            "invalid_price_count": invalid_price_count,
            "duplicate_count": duplicate_count,
            "earliest_bucket_at": points[0].bucket_at.isoformat() if points else None,
            "latest_bucket_at": points[-1].bucket_at.isoformat() if points else None,
            "span_hours": span_hours,
            "expected_interval_seconds": expected_interval_seconds,
            "gap_threshold_seconds": gap_threshold_sec,
            "gap_count": gap_count,
            "largest_gap_seconds": largest_gap_sec,
            "median_interval_seconds": median_interval_sec,
        },
        "distribution": {
            "price_min_usd": round(min(prices), 8) if prices else None,
            "price_max_usd": round(max(prices), 8) if prices else None,
            "price_mean_usd": round(statistics.mean(prices), 8) if prices else None,
            "price_median_usd": round(statistics.median(prices), 8) if prices else None,
            "return_count": len(returns_pct),
            "return_mean_pct": round(statistics.mean(returns_pct), 4) if returns_pct else None,
            "return_min_pct": round(min(returns_pct), 4) if returns_pct else None,
            "return_max_pct": round(max(returns_pct), 4) if returns_pct else None,
            "return_stdev_pct": (
                round(statistics.stdev(returns_pct), 4) if len(returns_pct) >= 2 else None
            ),
            "return_outlier_count_3iqr": outlier_count,
        },
        "hourly_aggregation": {
            "candle_type": "snapshot_agg",
            "status": (
                "available"
                if int(hourly_stats.get("total_candles") or 0) > 0
                else "no_completed_hours_yet"
            ),
            "total_candles": int(hourly_stats.get("total_candles") or 0),
            "total_aggregated_samples": int(hourly_stats.get("total_aggregated_samples") or 0),
            "earliest_hour": earliest_hr.isoformat()
            if isinstance(earliest_hr, datetime)
            else earliest_hr,
            "latest_hour": latest_hr.isoformat()
            if isinstance(latest_hr, datetime)
            else latest_hr,
        },
        "collector": {
            "runs_evaluated": len(finished_runs),
            "success_count": len(success_runs),
            "provider_error_count": len(failed_runs),
            "success_rate_pct": success_rate_pct,
            "reliability_sample_sufficient": len(finished_runs) >= 10,
            "last_successful_collection": last_success_iso,
        },
    }


def assess_ml_readiness(
    *,
    asset: dict[str, Any],
    raw_rows: list[dict[str, Any]],
    expected_interval_seconds: int = 60,
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
) -> dict[str, Any]:
    """Menilai kesiapan dataset aktual per horizon (1H, 24H, 7D) sebelum live training."""
    symbol = str(asset.get("symbol", "GRAM"))
    points = prepare_price_series(raw_rows)
    valid_count = len(points)

    span_hours = (
        round((points[-1].bucket_at - points[0].bucket_at).total_seconds() / 3600.0, 2)
        if valid_count >= 2
        else 0.0
    )

    gap_threshold_sec = max(120, expected_interval_seconds * 2)
    missing_intervals = sum(
        1
        for i in range(1, valid_count)
        if (points[i].bucket_at - points[i - 1].bucket_at).total_seconds() > gap_threshold_sec
    )

    manifests_by_horizon = {
        m["horizon"]: m for m in list_model_manifests(symbol=symbol, artifacts_dir=artifacts_dir)
    }
    feature_ready = valid_count >= MIN_FEATURE_WARMUP

    horizons: list[dict[str, Any]] = []
    for horizon, spec in HORIZON_SPECS.items():
        ds = build_supervised_dataset(raw_rows, horizon=horizon)
        aligned_count = len(ds.y)
        train_idx, val_idx, purged_count = purged_chronological_split(ds)
        manifest = manifests_by_horizon.get(horizon)

        min_span = float(spec["min_span_hours"])
        min_train = int(spec["min_train_samples"])
        min_val = int(spec["min_val_samples"])

        span_ready = span_hours >= min_span
        aligned_ready = aligned_count >= MIN_ALIGNED_SAMPLES
        training_ready = feature_ready and span_ready and aligned_ready and len(train_idx) >= min_train
        validation_ready = training_ready and len(val_idx) >= min_val
        model_qualified = manifest is not None and is_manifest_qualified(manifest)
        evaluation_ready = validation_ready and model_qualified

        rejection_reasons: list[str] = []
        if not feature_ready:
            rejection_reasons.append("insufficient_feature_history")
        if not span_ready:
            rejection_reasons.append("insufficient_historical_span")
        if not aligned_ready:
            rejection_reasons.append("insufficient_aligned_targets")
        if len(train_idx) < min_train:
            rejection_reasons.append("insufficient_train_samples")
        if len(val_idx) < min_val:
            rejection_reasons.append("insufficient_validation_samples")
        if manifest is None:
            rejection_reasons.append("model_artifact_unavailable")
        elif not model_qualified:
            rejection_reasons.append("model_unqualified_or_worse_than_baseline")

        if evaluation_ready:
            status = "trained"
        elif validation_ready:
            status = "ready_for_training"
        else:
            status = "insufficient_data"

        horizons.append(
            {
                "horizon": horizon,
                "horizon_label": spec["label"],
                "readiness_status": status,
                "rejection_reasons": rejection_reasons,
                "sample_count": valid_count,
                "span_hours": span_hours,
                "required_span_hours": min_span,
                "missing_intervals": missing_intervals,
                "feature_ready": feature_ready,
                "training_ready": training_ready,
                "validation_ready": validation_ready,
                "evaluation_ready": evaluation_ready,
                "required_feature_warmup": MIN_FEATURE_WARMUP,
                "aligned_target_count": aligned_count,
                "required_aligned_samples": MIN_ALIGNED_SAMPLES,
                "purged_train_samples": len(train_idx),
                "required_train_samples": min_train,
                "purged_val_samples": len(val_idx),
                "required_val_samples": min_val,
                "purged_overlap_samples": purged_count,
                "duplicate_targets_prevented": ds.duplicate_targets_prevented,
                "target_distribution": {
                    "min_usd": round(min(ds.y), 8) if ds.y else None,
                    "max_usd": round(max(ds.y), 8) if ds.y else None,
                    "stdev_usd": round(statistics.stdev(ds.y), 8) if len(ds.y) >= 2 else None,
                },
                "model_trained": model_qualified,
                "model_name": manifest.get("model_name") if model_qualified else None,
                "model_version": manifest.get("model_version") if model_qualified else None,
            }
        )

    if any(h["readiness_status"] == "trained" for h in horizons):
        overall = "trained"
    elif any(h["readiness_status"] == "ready_for_training" for h in horizons):
        overall = "ready_for_training"
    else:
        overall = "insufficient_data"

    return {
        "asset": asset,
        "status": overall,
        "data_basis": "periodic_market_snapshots",
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "sample_count": valid_count,
        "span_hours": span_hours,
        "missing_intervals": missing_intervals,
        "horizons": horizons,
    }


def build_prediction_monitoring(
    *,
    asset: dict[str, Any],
    data_quality_status: str,
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
    stale_after_hours: float = 168.0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Monitoring kesehatan model ML, staleness, dan error prediksi per horizon."""
    symbol = str(asset.get("symbol", "GRAM"))
    current_time = now or datetime.now(timezone.utc)
    manifests = list_model_manifests(symbol=symbol, artifacts_dir=artifacts_dir)
    manifests_by_h = {m["horizon"]: m for m in manifests}

    horizons_report: list[dict[str, Any]] = []
    for horizon, spec in HORIZON_SPECS.items():
        m = manifests_by_h.get(horizon)
        if not m:
            horizons_report.append(
                {
                    "horizon": horizon,
                    "horizon_label": spec["label"],
                    "status": "model_unavailable",
                    "model_name": None,
                    "model_version": None,
                    "trained_at": None,
                    "staleness_hours": None,
                    "is_stale": None,
                    "validation_metrics": None,
                    "live_prediction_error": None,
                }
            )
            continue

        trained_dt = _parse_utc_timestamp(m.get("trained_at"))
        staleness_h = (
            round(max(0.0, (current_time - trained_dt).total_seconds() / 3600.0), 2)
            if trained_dt
            else None
        )
        horizons_report.append(
            {
                "horizon": horizon,
                "horizon_label": spec["label"],
                "status": "ok",
                "model_name": m.get("model_name"),
                "model_version": m.get("model_version"),
                "trained_at": m.get("trained_at"),
                "staleness_hours": staleness_h,
                "is_stale": (staleness_h > stale_after_hours) if staleness_h is not None else None,
                "validation_metrics": m.get("evaluation", {}).get("selected_metrics"),
                "live_prediction_error": None,
            }
        )

    return {
        "asset": asset,
        "status": "ok" if manifests else "model_unavailable",
        "checked_at": current_time.isoformat(),
        "data_quality_status": data_quality_status,
        "prediction_count": 0,
        "uncertainty_enabled": False,
        "stale_threshold_hours": stale_after_hours,
        "horizons": horizons_report,
    }
