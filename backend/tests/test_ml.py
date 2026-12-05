"""Unit tests untuk VELTRIX ML Pipeline & Prediction Engine.

CATATAN: Seluruh seri harga di file ini adalah FIXTURE SINTETIS KHUSUS PENGUJIAN,
bukan market data aktual GRAM.
"""

from datetime import datetime, timedelta, timezone
import json
import math
import pytest
from fastapi.testclient import TestClient

from app.main import app, get_repo
from app.ml import (
    MIN_ALIGNED_SAMPLES,
    MIN_FEATURE_WARMUP,
    build_supervised_dataset,
    compute_feature_vector,
    compute_regression_metrics,
    evaluate_predictions_against_actuals,
    list_model_manifests,
    predict_all_horizons,
    predict_horizon,
    purged_chronological_split,
    train_and_evaluate_horizon,
)
from app.readiness import assess_ml_readiness, build_prediction_monitoring

TEST_ASSET = {
    "id": 1,
    "symbol": "GRAM",
    "name": "Gram",
    "network": "ton",
    "contract_address": None,
    "provider": "coingecko",
    "provider_asset_id": "the-open-network",
    "is_active": True,
}


def _synthetic_hourly_rows(count: int = 160) -> list[dict]:
    """Fixture sintetis per-jam khusus unit test (bukan market data aktual)."""
    base = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    rows = []
    for i in range(count):
        price = 1.0 + 0.002 * i + 0.02 * math.sin(i / 4.0)
        rows.append(
            {
                "bucket_at": base + timedelta(hours=i),
                "price_usd": round(price, 6),
                "source": "synthetic_test_fixture",
            }
        )
    return rows


def test_dataset_ordering_dedup_missing_and_target_alignment():
    rows = _synthetic_hourly_rows(80)
    # Acak urutan, tambah duplikat & nilai invalid
    noisy = list(reversed(rows))
    noisy.append({"bucket_at": rows[10]["bucket_at"], "price_usd": None, "source": "test"})
    noisy.append({"bucket_at": rows[10]["bucket_at"], "price_usd": -5.0, "source": "test"})
    noisy.append(rows[20])  # duplicate exact timestamp

    ds = build_supervised_dataset(noisy, horizon="1h")
    assert ds.raw_sample_count == 80
    # 80 titik, warmup 50 (indeks 49..78 memiliki target t+1h) -> 30 pasangan
    assert len(ds.y) == 30
    assert ds.timestamps == sorted(ds.timestamps)
    # Pastikan target selalu terjadi SETELAH timestamp fitur (zero future leakage)
    for t_feat, t_target in zip(ds.timestamps, ds.target_timestamps):
        assert t_target > t_feat
        assert (t_target - t_feat) == timedelta(hours=1)


def test_feature_leakage_prevention():
    rows = _synthetic_hourly_rows(70)
    ds_original = build_supervised_dataset(rows, horizon="1h")

    # Ubah harga jauh di masa depan (indeks terakhir) -> fitur pada indeks awal TIDAK boleh berubah
    mutated = [dict(r) for r in rows]
    mutated[-1]["price_usd"] = 999.0
    ds_mutated = build_supervised_dataset(mutated, horizon="1h")

    assert ds_original.X[0] == ds_mutated.X[0]


def test_regression_metrics_handles_zero_guard():
    metrics = compute_regression_metrics([1.0, 2.0], [1.0, 2.0])
    assert metrics["mae"] == 0.0
    assert metrics["rmse"] == 0.0
    assert metrics["smape_pct"] == 0.0

    # Zero-guard tidak raise ZeroDivisionError
    m_zero = compute_regression_metrics([0.0, 1.0], [0.0, 1.1])
    assert m_zero["mae"] > 0


def test_training_insufficient_data_refuses_to_train(tmp_path):
    res = train_and_evaluate_horizon(
        _synthetic_hourly_rows(20),
        symbol="GRAM",
        horizon="1h",
        artifacts_dir=tmp_path,
    )
    assert res["status"] == "insufficient_data"
    assert res["required_aligned_samples"] == MIN_ALIGNED_SAMPLES
    assert list_model_manifests("GRAM", artifacts_dir=tmp_path) == []


def test_train_persist_verify_checksum_and_predict(tmp_path):
    rows = _synthetic_hourly_rows(160)
    manifest = train_and_evaluate_horizon(
        rows,
        symbol="GRAM",
        horizon="1h",
        artifacts_dir=tmp_path,
    )
    assert manifest["status"] == "trained"
    assert manifest["target_currency"] == "USD"
    assert manifest["data_basis"] == "periodic_market_snapshots"
    assert manifest["samples"]["train"] + manifest["samples"]["validation"] + manifest["samples"]["purged_overlap"] == manifest["samples"]["aligned"]
    assert set(manifest["evaluation"]["all_models"].keys()) == {
        "naive_baseline",
        "linear_regression",
        "random_forest",
        "gradient_boosting",
    }

    # Prediksi menggunakan model yang tersimpan
    pred = predict_horizon(rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)
    assert pred["status"] == "ok"
    assert pred["estimated_price_usd"] is not None
    assert pred["model_version"] == manifest["model_version"]
    assert pred["predicted_at"] is not None
    assert pred["target_at"] is not None
    assert pred["qualification_status"] == "qualified"
    assert pred["uncertainty_enabled"] is False
    assert pred["baseline_comparison"] is not None
    assert pred["data_coverage"]["available_samples"] == 160
    assert isinstance(pred["limitations"], str) and len(pred["limitations"]) > 0

    # Prediksi untuk horizon yang belum dilatih -> model_unavailable
    pred_7d = predict_horizon(rows, symbol="GRAM", horizon="7d", artifacts_dir=tmp_path)
    assert pred_7d["status"] == "model_unavailable"
    assert pred_7d["estimated_price_usd"] is None
    assert pred_7d["qualification_status"] == "not_qualified"
    assert pred_7d["baseline_comparison"] is None

    # Jika artifact file dimodifikasi (tampered), loader wajib menolak
    if manifest["artifact_file"]:
        artifact_path = tmp_path / manifest["artifact_file"]
        artifact_path.write_bytes(b"tampered-bytes")
        with pytest.raises(ValueError, match="SHA-256"):
            predict_horizon(rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)


def test_predict_insufficient_features_even_if_manifest_exists(tmp_path):
    rows = _synthetic_hourly_rows(160)
    train_and_evaluate_horizon(rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)

    short_rows = _synthetic_hourly_rows(MIN_FEATURE_WARMUP - 5)
    pred = predict_horizon(short_rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)
    assert pred["status"] == "insufficient_data"
    assert pred["estimated_price_usd"] is None


def test_prediction_and_ml_api_endpoints_when_model_unavailable():
    class MockRepo:
        def get_asset_by_symbol(self, symbol):
            return TEST_ASSET if symbol.upper() == "GRAM" else None

        def get_price_history(self, asset_id, *, limit=500):
            return [
                {
                    "bucket_at": datetime(2026, 12, 1, 19, 48, tzinfo=timezone.utc),
                    "price_usd": "0.988752",
                    "source": "coingecko",
                }
            ]

        def get_recent_collector_runs(self, *, limit=100):
            return []

        def get_hourly_candle_stats(self, asset_id):
            return {"total_candles": 0, "earliest_hour": None, "latest_hour": None, "total_aggregated_samples": 0}

    app.dependency_overrides[get_repo] = lambda: MockRepo()
    try:
        client = TestClient(app)
        r_pred = client.get("/api/predictions/latest?symbol=GRAM")
        assert r_pred.status_code == 200
        body = r_pred.json()
        assert body["status"] == "model_unavailable"
        assert body["base_currency"] == "USD"
        assert len(body["horizons"]) == 3

        r_hist = client.get("/api/predictions/history?symbol=GRAM")
        assert r_hist.status_code == 200
        assert r_hist.json()["status"] == "unavailable"

        r_models = client.get("/api/ml/models?symbol=GRAM")
        assert r_models.status_code == 200
        assert r_models.json()["status"] == "model_unavailable"

        r_eval = client.get("/api/ml/evaluation?symbol=GRAM")
        assert r_eval.status_code == 200
        assert r_eval.json()["status"] == "model_unavailable"

        r_mon = client.get("/api/ml/monitoring?symbol=GRAM")
        assert r_mon.status_code == 200
        assert r_mon.json()["status"] == "model_unavailable"
        assert r_mon.json()["uncertainty_enabled"] is False
    finally:
        app.dependency_overrides.clear()


def test_duplicate_future_target_prevented_and_insufficient_span_rejected(tmp_path):
    # 55 menit berturut-turut + 1 titik tunggal di t + 65 menit -> hanya 1 baris boleh memakai titik itu
    base = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    sparse_rows = [
        {"bucket_at": base + timedelta(minutes=i), "price_usd": 1.0 + i * 0.001, "source": "test"}
        for i in range(55)
    ]
    sparse_rows.append(
        {"bucket_at": base + timedelta(minutes=110), "price_usd": 1.2, "source": "test"}
    )
    ds = build_supervised_dataset(sparse_rows, horizon="1h")
    assert len(set(ds.target_timestamps)) == len(ds.target_timestamps)
    assert len(ds.y) == 1
    assert ds.duplicate_targets_prevented >= 1

    # 130 snapshot per-menit (span 2.15 jam < 4.0 jam min_span_hours untuk 1H) -> wajib ditolak!
    short_span_rows = [
        {"bucket_at": base + timedelta(minutes=i), "price_usd": 1.0 + i * 0.001, "source": "test"}
        for i in range(130)
    ]
    res = train_and_evaluate_horizon(
        short_span_rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path
    )
    assert res["status"] == "insufficient_data"
    assert res["span_hours"] < res["required_span_hours"]


def test_purged_chronological_split_prevents_horizon_overlap_leakage():
    rows = _synthetic_hourly_rows(160)
    ds = build_supervised_dataset(rows, horizon="24h")
    train_idx, val_idx, purged = purged_chronological_split(ds, train_ratio=0.8)
    assert len(train_idx) > 0 and len(val_idx) > 0
    assert purged > 0
    val_start = ds.timestamps[val_idx[0]]
    # Tidak ada satu pun target di training set yang menembus periode validasi
    for i in train_idx:
        assert ds.target_timestamps[i] <= val_start


def test_prediction_versus_actual_verification_and_separate_readiness(tmp_path):
    base = datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    actual_rows = [
        {"bucket_at": base + timedelta(hours=i), "price_usd": 1.0 + 0.01 * i, "source": "test"}
        for i in range(10)
    ]
    preds = [
        {
            "horizon": "1h",
            "estimated_price_usd": 1.02,
            "predicted_at": (base + timedelta(hours=1)).isoformat(),
            "target_at": (base + timedelta(hours=2)).isoformat(),  # aktual = 1.02 -> error 0
        },
        {
            "horizon": "1h",
            "estimated_price_usd": 1.05,
            "predicted_at": (base + timedelta(hours=2)).isoformat(),
            "target_at": (base + timedelta(hours=3)).isoformat(),  # aktual = 1.03 -> error 0.02
        },
        {
            "horizon": "1h",
            "estimated_price_usd": 1.20,
            "predicted_at": (base + timedelta(hours=8)).isoformat(),
            "target_at": (base + timedelta(hours=9)).isoformat(),  # pending bila now = base + 5h
        },
    ]

    ev = evaluate_predictions_against_actuals(
        preds, actual_rows, horizon="1h", now=base + timedelta(hours=5)
    )
    assert ev["status"] == "ok"
    assert ev["matched_count"] == 2
    assert ev["pending_count"] == 1
    assert ev["metrics"]["mae"] == pytest.approx(0.01)

    # Uji pemisahan 4 tahap readiness & monitoring staleness
    readiness = assess_ml_readiness(
        asset=TEST_ASSET, raw_rows=_synthetic_hourly_rows(160), artifacts_dir=tmp_path
    )
    h1 = next(h for h in readiness["horizons"] if h["horizon"] == "1h")
    assert h1["feature_ready"] is True
    assert h1["training_ready"] is True
    assert h1["validation_ready"] is True
    assert h1["evaluation_ready"] is False  # belum dilatih

    mon = build_prediction_monitoring(
        asset=TEST_ASSET, data_quality_status="healthy", artifacts_dir=tmp_path
    )
    assert mon["status"] == "model_unavailable"
    assert mon["uncertainty_enabled"] is False


def test_metrics_rejects_non_finite_and_enforces_min_aligned_samples(tmp_path):
    with pytest.raises(ValueError, match="finite"):
        compute_regression_metrics([1.0, math.nan], [1.0, 1.0])
    with pytest.raises(ValueError, match="finite"):
        compute_regression_metrics([1.0, 2.0], [1.0, math.inf])

    # 108 hourly rows -> 58 aligned pairs (46 train + 12 val, but < MIN_ALIGNED_SAMPLES=60) -> MUST reject
    rows_58_aligned = _synthetic_hourly_rows(108)
    res = train_and_evaluate_horizon(rows_58_aligned, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)
    assert res["status"] == "insufficient_data"
    assert res["aligned_samples"] == 58


def test_worse_than_baseline_model_not_qualified_and_reproducibility(tmp_path):
    # Constant flat price -> naive_baseline RMSE = 0.0, no ML model can strictly beat 0.0
    base = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
    flat_rows = [
        {"bucket_at": base + timedelta(hours=i), "price_usd": 1.0, "source": "flat_fixture"}
        for i in range(130)
    ]
    res = train_and_evaluate_horizon(flat_rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)
    assert res["status"] == "unqualified_worse_than_baseline"
    assert res["qualified"] is False
    assert list_model_manifests("GRAM", artifacts_dir=tmp_path) == []

    # Even if an unqualified manifest exists on disk, predict_horizon & readiness must reject it
    bad_manifest = {
        "status": "trained",
        "qualified": False,
        "horizon": "1h",
        "model_name": "naive_baseline",
        "model_version": "v_bad",
        "evaluation": {"selected_metrics": {"rmse": 0.05, "mae": 0.04, "beats_baseline": False}},
    }
    (tmp_path / "gram_1h_latest.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
    pred = predict_horizon(flat_rows, symbol="GRAM", horizon="1h", artifacts_dir=tmp_path)
    assert pred["status"] == "model_unavailable"
    assert pred["qualification_status"] == "not_qualified"
    assert pred["estimated_price_usd"] is None

    readiness = assess_ml_readiness(asset=TEST_ASSET, raw_rows=flat_rows, artifacts_dir=tmp_path)
    h1 = next(h for h in readiness["horizons"] if h["horizon"] == "1h")
    assert h1["evaluation_ready"] is False
    assert "model_unqualified_or_worse_than_baseline" in h1["rejection_reasons"]

    # Reproducibility check on trending synthetic fixture
    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"
    rows = _synthetic_hourly_rows(160)
    m_a = train_and_evaluate_horizon(rows, symbol="GRAM", horizon="1h", artifacts_dir=dir_a)
    m_b = train_and_evaluate_horizon(rows, symbol="GRAM", horizon="1h", artifacts_dir=dir_b)
    assert m_a["model_name"] == m_b["model_name"]
    assert m_a["evaluation"]["all_models"] == m_b["evaluation"]["all_models"]
