"""VELTRIX Phase 5 (Part B) — Machine Learning Pipeline & Prediction Engine.

Pipeline berbasis periodic market snapshots (bukan exchange OHLCV) dengan target
USD, pemisahan kronologis bebas data leakage, perbandingan 4 model (Naive Baseline,
Linear Regression, Random Forest, Gradient Boosting), serta persistensi model
terverifikasi SHA-256.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import statistics
from typing import Any

from app.analysis import (
    PricePoint,
    compute_ema,
    compute_macd,
    compute_rsi,
    compute_sma,
    prepare_price_series,
)

# Minimum warmup untuk SMA/EMA 50
MIN_FEATURE_WARMUP = 50
# Minimum pasangan (fitur, target) ter-align agar chronological split valid
MIN_ALIGNED_SAMPLES = 60

HORIZON_SPECS: dict[str, dict[str, Any]] = {
    "1h": {
        "delta": timedelta(hours=1),
        "tolerance": timedelta(minutes=10),
        "label": "1H",
        "min_span_hours": 4.0,
        "min_train_samples": 45,
        "min_val_samples": 12,
    },
    "24h": {
        "delta": timedelta(hours=24),
        "tolerance": timedelta(minutes=30),
        "label": "24H",
        "min_span_hours": 72.0,
        "min_train_samples": 45,
        "min_val_samples": 12,
    },
    "7d": {
        "delta": timedelta(days=7),
        "tolerance": timedelta(hours=2),
        "label": "7D",
        "min_span_hours": 336.0,
        "min_train_samples": 45,
        "min_val_samples": 12,
    },
}

FEATURE_NAMES: list[str] = [
    "price_usd",
    "ret_1_pct",
    "ret_5_pct",
    "ret_15_pct",
    "sma_7",
    "sma_20",
    "sma_50",
    "ema_7",
    "ema_20",
    "ema_50",
    "rsi_14",
    "macd_line",
    "macd_signal",
    "macd_hist",
    "volatility_10_pct",
    "hour_sin",
    "hour_cos",
    "dow_sin",
    "dow_cos",
]

DEFAULT_ARTIFACTS_DIR = Path(__file__).resolve().parents[1] / "artifacts" / "ml"


@dataclass(frozen=True)
class PreparedDataset:
    horizon: str
    feature_names: list[str]
    X: list[list[float]]
    y: list[float]
    timestamps: list[datetime]
    target_timestamps: list[datetime]
    fingerprint: str
    raw_sample_count: int
    span_hours: float = 0.0
    duplicate_targets_prevented: int = 0


def compute_dataset_fingerprint(points: list[PricePoint]) -> str:
    h = hashlib.sha256()
    for p in points:
        h.update(f"{p.bucket_at.isoformat()}:{p.price:.10f}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def compute_feature_vector(points: list[PricePoint]) -> list[float] | None:
    """Menghitung vektor fitur kausal hanya dari histori hingga titik terakhir (zero leakage)."""
    if len(points) < MIN_FEATURE_WARMUP:
        return None

    prices = [p.price for p in points]
    latest = points[-1]
    p_now = prices[-1]

    sma_7 = compute_sma(prices, 7)
    sma_20 = compute_sma(prices, 20)
    sma_50 = compute_sma(prices, 50)
    ema_7 = compute_ema(prices, 7)
    ema_20 = compute_ema(prices, 20)
    ema_50 = compute_ema(prices, 50)
    rsi_14 = compute_rsi(prices, 14)
    macd = compute_macd(prices, 12, 26, 9)

    if any(
        v is None for v in (sma_7, sma_20, sma_50, ema_7, ema_20, ema_50, rsi_14, macd)
    ):
        return None
    assert sma_7 is not None and sma_20 is not None and sma_50 is not None
    assert ema_7 is not None and ema_20 is not None and ema_50 is not None
    assert rsi_14 is not None and macd is not None

    ret_1 = ((p_now - prices[-2]) / prices[-2]) * 100.0
    ret_5 = ((p_now - prices[-6]) / prices[-6]) * 100.0
    ret_15 = ((p_now - prices[-16]) / prices[-16]) * 100.0

    recent_11 = prices[-11:]
    returns_10 = [
        ((recent_11[i] - recent_11[i - 1]) / recent_11[i - 1]) * 100.0
        for i in range(1, len(recent_11))
    ]
    vol_10 = statistics.stdev(returns_10)

    hour = latest.bucket_at.hour + latest.bucket_at.minute / 60.0
    dow = latest.bucket_at.weekday()
    hour_rad = 2.0 * math.pi * (hour / 24.0)
    dow_rad = 2.0 * math.pi * (dow / 7.0)

    return [
        p_now,
        ret_1,
        ret_5,
        ret_15,
        sma_7,
        sma_20,
        sma_50,
        ema_7,
        ema_20,
        ema_50,
        rsi_14,
        float(macd["macd_line"]),
        float(macd["signal_line"]),
        float(macd["histogram"]),
        vol_10,
        math.sin(hour_rad),
        math.cos(hour_rad),
        math.sin(dow_rad),
        math.cos(dow_rad),
    ]


def build_supervised_dataset(
    raw_rows: list[dict[str, Any]],
    horizon: str,
) -> PreparedDataset:
    """Membentuk dataset supervised USD bebas leakage dengan matching target berbasis toleransi."""
    if horizon not in HORIZON_SPECS:
        raise ValueError(f"Horizon tidak didukung: {horizon!r}")

    spec = HORIZON_SPECS[horizon]
    delta: timedelta = spec["delta"]
    tolerance: timedelta = spec["tolerance"]

    points = prepare_price_series(raw_rows)
    fingerprint = compute_dataset_fingerprint(points)

    X: list[list[float]] = []
    y: list[float] = []
    timestamps: list[datetime] = []
    target_timestamps: list[datetime] = []

    n = len(points)
    span_hours = (
        round((points[-1].bucket_at - points[0].bucket_at).total_seconds() / 3600.0, 2)
        if n >= 2
        else 0.0
    )

    # Two-pointer scan dengan 1-to-1 target matching (mencegah duplikasi target masa depan)
    used_target_indices: set[int] = set()
    duplicate_targets_prevented = 0
    j = 0
    for i in range(MIN_FEATURE_WARMUP - 1, n):
        t_i = points[i].bucket_at
        desired_t = t_i + delta
        min_t = desired_t - tolerance
        max_t = desired_t + tolerance

        while j < n and points[j].bucket_at < min_t:
            j += 1

        best_idx: int | None = None
        best_diff: float = float("inf")
        saw_used_candidate = False
        k = j
        while k < n and points[k].bucket_at <= max_t:
            if k > i:
                if k in used_target_indices:
                    saw_used_candidate = True
                else:
                    diff = abs((points[k].bucket_at - desired_t).total_seconds())
                    if diff < best_diff:
                        best_diff = diff
                        best_idx = k
            k += 1

        if best_idx is None:
            if saw_used_candidate:
                duplicate_targets_prevented += 1
            continue

        # Fitur dihitung murni dari points[:i + 1] — tidak menyentuh titik > i
        feat = compute_feature_vector(points[: i + 1])
        if feat is None:
            continue

        used_target_indices.add(best_idx)
        X.append(feat)
        y.append(points[best_idx].price)
        timestamps.append(t_i)
        target_timestamps.append(points[best_idx].bucket_at)

    return PreparedDataset(
        horizon=horizon,
        feature_names=list(FEATURE_NAMES),
        X=X,
        y=y,
        timestamps=timestamps,
        target_timestamps=target_timestamps,
        fingerprint=fingerprint,
        raw_sample_count=n,
        span_hours=span_hours,
        duplicate_targets_prevented=duplicate_targets_prevented,
    )


def purged_chronological_split(
    dataset: PreparedDataset,
    train_ratio: float = 0.8,
) -> tuple[list[int], list[int], int]:
    """Memisahkan train/validation secara kronologis dengan purge overlap horizon.

    Setiap baris train yang target_timestamp-nya masuk ke periode validation dibuang
    dari set train agar tidak terjadi kebocoran informasi masa depan lintas batas split.
    """
    total = len(dataset.y)
    if total < 2:
        return [], [], 0

    split_idx = int(total * train_ratio)
    split_idx = max(1, min(total - 1, split_idx))
    val_start_ts = dataset.timestamps[split_idx]

    train_indices = [
        i for i in range(split_idx) if dataset.target_timestamps[i] <= val_start_ts
    ]
    purged_count = split_idx - len(train_indices)
    val_indices = list(range(split_idx, total))
    return train_indices, val_indices, purged_count


def compute_regression_metrics(y_true: list[float], y_pred: list[float]) -> dict[str, float]:
    """Menghitung MAE, RMSE, dan sMAPE (aman terhadap nilai mendekati nol, menolak NaN/Inf)."""
    if not y_true or len(y_true) != len(y_pred):
        raise ValueError("y_true dan y_pred harus non-empty dengan panjang sama.")
    if not all(math.isfinite(a) and math.isfinite(b) for a, b in zip(y_true, y_pred)):
        raise ValueError("y_true dan y_pred harus seluruhnya bernilai finite (bukan NaN/Inf).")

    n = len(y_true)
    abs_errors = [abs(a - b) for a, b in zip(y_true, y_pred)]
    sq_errors = [(a - b) ** 2 for a, b in zip(y_true, y_pred)]
    smape_terms = [
        (200.0 * abs(a - b)) / (abs(a) + abs(b))
        for a, b in zip(y_true, y_pred)
        if (abs(a) + abs(b)) > 0
    ]

    mae = sum(abs_errors) / n
    rmse = math.sqrt(sum(sq_errors) / n)
    smape = (sum(smape_terms) / len(smape_terms)) if smape_terms else 0.0
    return {
        "mae": round(mae, 8),
        "rmse": round(rmse, 8),
        "smape_pct": round(smape, 4),
    }


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class NaiveBaselineModel:
    """Baseline paling sederhana: memprediksi harga masa depan = harga saat ini (fitur indeks 0)."""

    def fit(self, X: Any, y: Any) -> "NaiveBaselineModel":
        return self

    def predict(self, X: Any) -> list[float]:
        return [float(row[0]) for row in X]


def is_manifest_qualified(manifest: dict[str, Any] | None) -> bool:
    """Memastikan manifest model benar-benar tervalidasi, finite, dan mengalahkan baseline."""
    if not isinstance(manifest, dict):
        return False
    if manifest.get("status") != "trained":
        return False
    if manifest.get("qualified") is False:
        return False
    if manifest.get("model_name") in (None, "", "naive_baseline"):
        return False
    selected = manifest.get("evaluation", {}).get("selected_metrics") or {}
    if selected.get("beats_baseline") is not True:
        return False
    rmse = selected.get("rmse")
    mae = selected.get("mae")
    return (
        isinstance(rmse, (int, float))
        and isinstance(mae, (int, float))
        and math.isfinite(rmse)
        and math.isfinite(mae)
        and rmse >= 0
        and mae >= 0
    )


def train_and_evaluate_horizon(
    raw_rows: list[dict[str, Any]],
    *,
    symbol: str = "GRAM",
    horizon: str = "1h",
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
    train_ratio: float = 0.8,
) -> dict[str, Any]:
    """Melatih & membandingkan 4 model secara kronologis (purged split); hanya mengkualifikasi model yang mengalahkan baseline."""
    dataset = build_supervised_dataset(raw_rows, horizon)
    spec = HORIZON_SPECS[horizon]
    aligned_count = len(dataset.y)
    train_idx, val_idx, purged_count = purged_chronological_split(dataset, train_ratio=train_ratio)

    span_ok = dataset.span_hours >= float(spec["min_span_hours"])
    aligned_ok = aligned_count >= MIN_ALIGNED_SAMPLES
    train_ok = len(train_idx) >= int(spec["min_train_samples"])
    val_ok = len(val_idx) >= int(spec["min_val_samples"])

    if not (span_ok and aligned_ok and train_ok and val_ok):
        return {
            "status": "insufficient_data",
            "symbol": symbol.upper(),
            "horizon": horizon,
            "raw_sample_count": dataset.raw_sample_count,
            "span_hours": dataset.span_hours,
            "required_span_hours": spec["min_span_hours"],
            "aligned_samples": aligned_count,
            "required_aligned_samples": MIN_ALIGNED_SAMPLES,
            "train_samples": len(train_idx),
            "required_train_samples": spec["min_train_samples"],
            "validation_samples": len(val_idx),
            "required_validation_samples": spec["min_val_samples"],
            "purged_overlap_samples": purged_count,
            "message": (
                f"Dataset belum memenuhi syarat kualifikasi horizon {horizon.upper()} "
                f"(span {dataset.span_hours}h/{spec['min_span_hours']}h, "
                f"aligned {aligned_count}/{MIN_ALIGNED_SAMPLES}, "
                f"train {len(train_idx)}/{spec['min_train_samples']}, "
                f"val {len(val_idx)}/{spec['min_val_samples']})."
            ),
        }

    X_train = [dataset.X[i] for i in train_idx]
    y_train = [dataset.y[i] for i in train_idx]
    X_val = [dataset.X[i] for i in val_idx]
    y_val = [dataset.y[i] for i in val_idx]
    split_idx = val_idx[0]

    # Lazy import agar modul tetap ringan saat hanya membaca manifest
    import joblib
    from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
    from sklearn.linear_model import LinearRegression

    candidates: dict[str, Any] = {
        "naive_baseline": NaiveBaselineModel(),
        "linear_regression": LinearRegression(),
        "random_forest": RandomForestRegressor(
            n_estimators=50, max_depth=6, random_state=42
        ),
        "gradient_boosting": GradientBoostingRegressor(
            n_estimators=50, max_depth=3, learning_rate=0.05, random_state=42
        ),
    }

    evaluations: dict[str, dict[str, Any]] = {}
    fitted_models: dict[str, Any] = {}

    for name, model in candidates.items():
        model.fit(X_train, y_train)
        preds = [float(v) for v in model.predict(X_val)]
        metrics = compute_regression_metrics(y_val, preds)
        evaluations[name] = metrics
        fitted_models[name] = model

    baseline_rmse = evaluations["naive_baseline"]["rmse"]
    for name, metrics in evaluations.items():
        metrics["beats_baseline"] = bool(
            name != "naive_baseline" and math.isfinite(metrics["rmse"]) and metrics["rmse"] < baseline_rmse
        )

    # Hanya model ML yang benar-benar mengalahkan naive_baseline yang boleh dikualifikasi
    qualifying_models = [
        name for name, m in evaluations.items() if name != "naive_baseline" and m["beats_baseline"]
    ]
    if not qualifying_models:
        return {
            "status": "unqualified_worse_than_baseline",
            "qualified": False,
            "symbol": symbol.upper(),
            "horizon": horizon,
            "dataset_fingerprint": dataset.fingerprint,
            "samples": {
                "raw": dataset.raw_sample_count,
                "aligned": aligned_count,
                "train": len(y_train),
                "validation": len(y_val),
                "purged_overlap": purged_count,
                "duplicate_targets_prevented": dataset.duplicate_targets_prevented,
            },
            "evaluation": {
                "selected_model": None,
                "baseline_rmse": baseline_rmse,
                "all_models": evaluations,
            },
            "message": (
                f"Tidak ada model ML yang mengalahkan naive_baseline pada horizon {horizon.upper()} "
                f"(baseline RMSE={baseline_rmse}). Model tidak dikualifikasi."
            ),
        }

    # Pilih model ML pemenang berdasarkan validation RMSE terendah
    best_name = min(qualifying_models, key=lambda m: evaluations[m]["rmse"])
    best_model = fitted_models[best_name]

    trained_at = datetime.now(timezone.utc)
    version = f"v{trained_at.strftime('%Y%m%d%H%M%S')}_{dataset.fingerprint[:6]}"

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    symbol_slug = symbol.lower()
    model_filename = f"{symbol_slug}_{horizon}_{version}.joblib"
    model_path = artifacts_dir / model_filename

    joblib.dump(best_model, model_path)
    artifact_sha256 = _file_sha256(model_path)

    manifest = {
        "status": "trained",
        "qualified": True,
        "symbol": symbol.upper(),
        "horizon": horizon,
        "model_name": best_name,
        "model_version": version,
        "trained_at": trained_at.isoformat(),
        "data_basis": "periodic_market_snapshots",
        "target_currency": "USD",
        "dataset_fingerprint": dataset.fingerprint,
        "feature_names": dataset.feature_names,
        "dataset_period": {
            "start": dataset.timestamps[0].isoformat(),
            "end": dataset.timestamps[-1].isoformat(),
            "validation_start": dataset.timestamps[split_idx].isoformat(),
            "validation_end": dataset.timestamps[-1].isoformat(),
        },
        "samples": {
            "raw": dataset.raw_sample_count,
            "aligned": aligned_count,
            "train": len(y_train),
            "validation": len(y_val),
            "purged_overlap": purged_count,
            "duplicate_targets_prevented": dataset.duplicate_targets_prevented,
        },
        "evaluation": {
            "selected_model": best_name,
            "selected_metrics": evaluations[best_name],
            "all_models": evaluations,
        },
        "artifact_file": model_filename if artifact_sha256 else None,
        "artifact_sha256": artifact_sha256,
        "limitations": (
            "Dilatih pada periodic market snapshots (bukan exchange OHLCV). "
            "Estimasi model bukan jaminan harga masa depan."
        ),
    }

    manifest_path = artifacts_dir / f"{symbol_slug}_{horizon}_latest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def list_model_manifests(
    symbol: str = "GRAM",
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
) -> list[dict[str, Any]]:
    symbol_slug = symbol.lower()
    manifests: list[dict[str, Any]] = []
    for horizon in HORIZON_SPECS:
        path = artifacts_dir / f"{symbol_slug}_{horizon}_latest.json"
        if path.exists():
            try:
                manifests.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return manifests


def _load_verified_model(manifest: dict[str, Any], artifacts_dir: Path) -> Any:
    if manifest.get("model_name") == "naive_baseline":
        return NaiveBaselineModel()

    artifact_file = manifest.get("artifact_file")
    expected_sha = manifest.get("artifact_sha256")
    if not artifact_file or not expected_sha:
        raise ValueError("Manifest model tidak memiliki referensi artifact terverifikasi.")

    model_path = (artifacts_dir / artifact_file).resolve()
    if artifacts_dir.resolve() not in model_path.parents or not model_path.exists():
        raise FileNotFoundError("File model tidak ditemukan di direktori artifacts.")

    actual_sha = _file_sha256(model_path)
    if actual_sha != expected_sha:
        raise ValueError("Checksum SHA-256 artifact model tidak cocok.")

    import joblib

    return joblib.load(model_path)


def predict_horizon(
    raw_rows: list[dict[str, Any]],
    *,
    symbol: str = "GRAM",
    horizon: str = "1h",
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
) -> dict[str, Any]:
    """Menghasilkan estimasi harga USD untuk 1 horizon jika model tervalidasi & fitur lengkap."""
    if horizon not in HORIZON_SPECS:
        raise ValueError(f"Horizon tidak didukung: {horizon!r}")

    points = prepare_price_series(raw_rows)
    spec = HORIZON_SPECS[horizon]
    manifest_path = artifacts_dir / f"{symbol.lower()}_{horizon}_latest.json"
    span_hours = (
        round((points[-1].bucket_at - points[0].bucket_at).total_seconds() / 3600.0, 2)
        if len(points) >= 2
        else 0.0
    )
    data_coverage = {
        "available_samples": len(points),
        "span_hours": span_hours,
        "min_span_hours": spec["min_span_hours"],
    }
    limitations = (
        "Based on periodic market snapshots (not exchange OHLCV). "
        "No confidence score or uncertainty interval is claimed without validated calibration."
    )

    if not manifest_path.exists():
        return {
            "horizon": horizon,
            "horizon_label": spec["label"],
            "status": "model_unavailable",
            "qualification_status": "not_qualified",
            "estimated_price_usd": None,
            "reference_price_usd": points[-1].price if points else None,
            "model_name": None,
            "model_version": None,
            "predicted_at": None,
            "target_at": None,
            "uncertainty_enabled": False,
            "uncertainty_range_usd": None,
            "validation_rmse_usd": None,
            "evaluation_metrics": None,
            "baseline_comparison": None,
            "data_coverage": data_coverage,
            "limitations": limitations,
            "available_samples": len(points),
            "required_samples_for_training": MIN_FEATURE_WARMUP + MIN_ALIGNED_SAMPLES,
            "reason": (
                f"Model tervalidasi untuk horizon {spec['label']} belum tersedia "
                f"(histori aktual: {len(points)} snapshot, span {span_hours} jam / min {spec['min_span_hours']} jam)."
            ),
        }

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    selected_metrics = manifest.get("evaluation", {}).get("selected_metrics", {})
    baseline_metrics = (
        manifest.get("evaluation", {}).get("all_models", {}).get("naive_baseline", {})
    )
    baseline_comparison = {
        "beats_baseline": selected_metrics.get("beats_baseline"),
        "baseline_rmse": baseline_metrics.get("rmse"),
        "selected_rmse": selected_metrics.get("rmse"),
    }

    if not is_manifest_qualified(manifest):
        return {
            "horizon": horizon,
            "horizon_label": spec["label"],
            "status": "model_unavailable",
            "qualification_status": "not_qualified",
            "estimated_price_usd": None,
            "reference_price_usd": points[-1].price if points else None,
            "model_name": manifest.get("model_name"),
            "model_version": manifest.get("model_version"),
            "predicted_at": None,
            "target_at": None,
            "uncertainty_enabled": False,
            "uncertainty_range_usd": None,
            "validation_rmse_usd": None,
            "evaluation_metrics": selected_metrics or None,
            "baseline_comparison": baseline_comparison,
            "data_coverage": data_coverage,
            "limitations": limitations,
            "available_samples": len(points),
            "reason": (
                f"Model untuk horizon {spec['label']} belum memenuhi syarat kualifikasi "
                "(tidak mengalahkan naive_baseline atau metrik evaluasi tidak valid)."
            ),
        }

    feat = compute_feature_vector(points)
    if feat is None:
        return {
            "horizon": horizon,
            "horizon_label": spec["label"],
            "status": "insufficient_data",
            "qualification_status": "qualified",
            "estimated_price_usd": None,
            "reference_price_usd": points[-1].price if points else None,
            "model_name": manifest.get("model_name"),
            "model_version": manifest.get("model_version"),
            "predicted_at": None,
            "target_at": None,
            "uncertainty_enabled": False,
            "uncertainty_range_usd": None,
            "validation_rmse_usd": None,
            "evaluation_metrics": selected_metrics,
            "baseline_comparison": baseline_comparison,
            "data_coverage": data_coverage,
            "limitations": limitations,
            "available_samples": len(points),
            "required_samples_for_features": MIN_FEATURE_WARMUP,
            "reason": (
                f"Fitur input belum lengkap ({len(points)}/{MIN_FEATURE_WARMUP} snapshot)."
            ),
        }

    model = _load_verified_model(manifest, artifacts_dir)
    predicted_usd = float(model.predict([feat])[0])
    predicted_at = datetime.now(timezone.utc)
    target_at = points[-1].bucket_at + spec["delta"]

    return {
        "horizon": horizon,
        "horizon_label": spec["label"],
        "status": "ok",
        "qualification_status": "qualified",
        "estimated_price_usd": round(max(0.0, predicted_usd), 8),
        "reference_price_usd": round(points[-1].price, 8),
        "model_name": manifest["model_name"],
        "model_version": manifest["model_version"],
        "trained_at": manifest["trained_at"],
        "predicted_at": predicted_at.isoformat(),
        "target_at": target_at.isoformat(),
        "uncertainty_enabled": False,
        "uncertainty_range_usd": None,
        "validation_rmse_usd": selected_metrics.get("rmse"),
        "evaluation_metrics": selected_metrics,
        "baseline_comparison": baseline_comparison,
        "data_coverage": data_coverage,
        "limitations": limitations,
        "available_samples": len(points),
        "reason": None,
    }


def evaluate_predictions_against_actuals(
    predictions: list[dict[str, Any]],
    raw_actual_rows: list[dict[str, Any]],
    *,
    horizon: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Membandingkan prediksi historis terhadap harga USD aktual setelah target_at tercapai."""
    if horizon not in HORIZON_SPECS:
        raise ValueError(f"Horizon tidak didukung: {horizon!r}")

    current_time = now or datetime.now(timezone.utc)
    tolerance: timedelta = HORIZON_SPECS[horizon]["tolerance"]
    actuals = prepare_price_series(raw_actual_rows)

    y_true: list[float] = []
    y_pred: list[float] = []
    pending_count = 0

    for pred in predictions:
        if pred.get("horizon") != horizon:
            continue
        est = pred.get("estimated_price_usd")
        target_raw = pred.get("target_at")
        pred_raw = pred.get("predicted_at")
        if est is None or not target_raw or not pred_raw:
            continue

        target_dt = datetime.fromisoformat(str(target_raw).replace("Z", "+00:00")).astimezone(timezone.utc)
        pred_dt = datetime.fromisoformat(str(pred_raw).replace("Z", "+00:00")).astimezone(timezone.utc)
        if target_dt <= pred_dt:
            continue
        if target_dt > current_time:
            pending_count += 1
            continue

        # Cocokkan hanya dengan observasi aktual setelah pred_dt dalam toleransi target_dt
        best_actual: PricePoint | None = None
        best_diff = float("inf")
        for pt in actuals:
            if pt.bucket_at <= pred_dt:
                continue
            diff = abs((pt.bucket_at - target_dt).total_seconds())
            if diff <= tolerance.total_seconds() and diff < best_diff:
                best_diff = diff
                best_actual = pt

        if best_actual is not None:
            y_true.append(best_actual.price)
            y_pred.append(float(est))

    metrics = compute_regression_metrics(y_true, y_pred) if y_true else None
    return {
        "horizon": horizon,
        "status": "ok" if metrics else "unavailable",
        "matched_count": len(y_true),
        "pending_count": pending_count,
        "metrics": metrics,
    }


def predict_all_horizons(
    asset: dict[str, Any],
    raw_rows: list[dict[str, Any]],
    *,
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
) -> dict[str, Any]:
    symbol = str(asset.get("symbol", "GRAM"))
    items = [
        predict_horizon(raw_rows, symbol=symbol, horizon=h, artifacts_dir=artifacts_dir)
        for h in HORIZON_SPECS
    ]

    if any(i["status"] == "ok" for i in items):
        overall = "ok"
    elif all(i["status"] == "model_unavailable" for i in items):
        overall = "model_unavailable"
    else:
        overall = "insufficient_data"

    return {
        "asset": asset,
        "status": overall,
        "base_currency": "USD",
        "data_basis": "periodic_market_snapshots",
        "disclaimer": (
            "Model estimates only—not financial advice and not a guarantee of future prices."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "horizons": items,
    }
