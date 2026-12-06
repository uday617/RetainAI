import sys
from pathlib import Path
import json
import hashlib

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.training import train


def test_training_compares_models_and_writes_metrics_manifest(tmp_path, monkeypatch):
    rows = []
    observed_dates = pd.date_range("2024-01-01", periods=20, freq="MS")
    for index in range(400):
        churned = index % 2
        rows.append({
            "observed_at": observed_dates[index // 20].date().isoformat(),
            "recency_days": 150 if churned else 15,
            "purchase_count_365d": 1 if churned else 8,
            "spend_cents_365d": 1000 if churned else 50000,
            "avg_order_cents_365d": 1000 if churned else 6250,
            "event_count_90d": None,
            "support_events_90d": None,
            "churned": churned,
        })
    dataset = tmp_path / "labeled.csv"
    pd.DataFrame(rows).to_csv(dataset, index=False)
    dataset.with_suffix(".json").write_text(json.dumps({"demonstration_only": True, "source": "test fixture"}), encoding="utf-8")
    output = tmp_path / "models"
    monkeypatch.setattr(sys, "argv", ["train.py", str(dataset), "--output", str(output)])
    train.main()
    manifests = list(output.glob("*.json"))
    artifacts = list(output.glob("*.joblib"))
    assert len(manifests) == len(artifacts) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert set(manifest["selection_metrics"]) == {"logistic_regression", "random_forest"}
    assert manifest["algorithm"] == max(
        manifest["selection_metrics"],
        key=lambda name: manifest["selection_metrics"][name]["pr_auc"],
    )
    assert "pr_auc" in manifest["selected_metrics"]
    assert manifest["selected_metrics"]["is_calibrated"] is True
    split = manifest["temporal_split"]
    assert pd.Timestamp(split["fit_last_observed_at"]) + pd.Timedelta(days=90) <= pd.Timestamp(split["selection_first_observed_at"])
    assert pd.Timestamp(split["selection_last_observed_at"]) + pd.Timedelta(days=90) <= pd.Timestamp(split["calibration_first_observed_at"])
    assert pd.Timestamp(split["calibration_last_observed_at"]) + pd.Timedelta(days=90) <= pd.Timestamp(split["test_first_observed_at"])
    assert manifest["temporal_split"]["label_horizon_days"] == 90
    assert manifest["test_baseline_pr_auc"] == manifest["test_positive_rate"]
    assert manifest["dataset_metadata"]["demonstration_only"] is True
    assert any("demonstration-only data" in warning for warning in manifest["warnings"])
    assert manifest["reproducibility"]["dataset_sha256"] == hashlib.sha256(dataset.read_bytes()).hexdigest()
    assert manifest["reproducibility"]["random_state"] == train.RANDOM_STATE
    assert manifest["evaluation_protocol"]["final_metrics_partition"] == "test"
    assert manifest["evaluation_scope"] == "provided_dataset_only"
    assert manifest["business_customer_performance_assessed"] is False
    assert any("do not establish RetainAI business-customer performance" in item for item in manifest["limitations"])
    assert {"precision", "recall", "f1", "pr_auc", "roc_auc", "confusion_matrix"} <= set(manifest["selected_metrics"])


def test_random_training_uses_separate_selection_calibration_and_test_sets(tmp_path, monkeypatch):
    rows = []
    for index in range(400):
        churned = index % 2
        rows.append({
            "recency_days": 150 if churned else 15,
            "purchase_count_365d": 1 if churned else 8,
            "spend_cents_365d": 1000 if churned else 50000,
            "avg_order_cents_365d": 1000 if churned else 6250,
            "event_count_90d": None,
            "support_events_90d": None,
            "churned": churned,
        })
    dataset = tmp_path / "random-labeled.csv"
    pd.DataFrame(rows).to_csv(dataset, index=False)
    output = tmp_path / "random-models"
    monkeypatch.setattr(sys, "argv", ["train.py", str(dataset), "--output", str(output)])
    train.main()
    manifest = json.loads(next(output.glob("*.json")).read_text(encoding="utf-8"))
    assert manifest["split_strategy"] == "stratified random 60/10/10/20 fit/selection/calibration/test"
    assert manifest["selected_by"] == "selection_pr_auc"
    assert manifest["selection_rows"] > 0
    assert manifest["calibration_rows"] > 0
    assert manifest["test_rows"] > 0


def test_time_split_purges_label_horizon_and_keeps_each_date_in_one_partition():
    observed_dates = pd.date_range("2018-01-01", periods=60, freq="MS")
    rows = [
        {"observed_at": observed_at, "label": label, "feature": row_id}
        for row_id, (observed_at, label) in enumerate(
            (date, label)
            for date in observed_dates
            for label in (0, 1)
        )
    ]
    frame = pd.DataFrame(rows)
    x = frame[["feature"]]
    y = frame["label"]
    timestamps = frame["observed_at"]

    (
        x_fit, x_selection, x_calibration, x_test,
        _y_fit, _y_selection, _y_calibration, _y_test,
        _strategy, temporal_split,
    ) = train.split_training_data(x, y, timestamps, label_horizon_days=90)

    partitions = (x_fit, x_selection, x_calibration, x_test)
    partition_dates = [
        set(timestamps.loc[part.index].unique())
        for part in partitions
    ]
    assert all(
        not left.intersection(right)
        for index, left in enumerate(partition_dates)
        for right in partition_dates[index + 1:]
    )
    assert all(len(partition_dates_for_split) > 0 for partition_dates_for_split in partition_dates)
    assert all(y.loc[part.index].nunique() == 2 for part in partitions)

    fit_last = timestamps.loc[x_fit.index].max()
    selection_first = timestamps.loc[x_selection.index].min()
    selection_last = timestamps.loc[x_selection.index].max()
    calibration_first = timestamps.loc[x_calibration.index].min()
    calibration_last = timestamps.loc[x_calibration.index].max()
    test_first = timestamps.loc[x_test.index].min()
    horizon = pd.Timedelta(days=90)
    assert fit_last + horizon <= selection_first
    assert selection_last + horizon <= calibration_first
    assert calibration_last + horizon <= test_first
    assert temporal_split["label_horizon_days"] == 90
    assert temporal_split["excluded_embargo_rows"] > 0


def test_evaluation_reports_required_metrics_and_confusion_matrix():
    class FixedProbabilityModel:
        def predict_proba(self, _features):
            probabilities = np.array([0.1, 0.8, 0.4, 0.7, 0.2, 0.9])
            return np.column_stack((1 - probabilities, probabilities))

    metrics = train.evaluate(
        FixedProbabilityModel(),
        pd.DataFrame({"feature": range(6)}),
        pd.Series([0, 0, 0, 1, 1, 1]),
    )

    assert metrics["precision"] == pytest.approx(2 / 3)
    assert metrics["recall"] == pytest.approx(2 / 3)
    assert metrics["f1"] == pytest.approx(2 / 3)
    assert metrics["pr_auc"] == pytest.approx(0.7555555555555555)
    assert metrics["roc_auc"] == pytest.approx(2 / 3)
    assert metrics["confusion_matrix"] == [[2, 1], [1, 2]]


def test_short_temporal_dataset_is_rejected_without_writing_an_artifact(tmp_path, monkeypatch):
    observed_dates = pd.date_range("2024-01-01", periods=4, freq="30D")
    rows = []
    for index in range(100):
        churned = index % 2
        rows.append({
            "observed_at": observed_dates[index % len(observed_dates)].date().isoformat(),
            "recency_days": 120 if churned else 15,
            "purchase_count_365d": 1 if churned else 8,
            "spend_cents_365d": 1000 if churned else 50000,
            "avg_order_cents_365d": 1000 if churned else 6250,
            "event_count_90d": 0,
            "support_events_90d": 0,
            "churned": churned,
        })
    dataset = tmp_path / "short-temporal.csv"
    pd.DataFrame(rows).to_csv(dataset, index=False)
    output = tmp_path / "models"
    monkeypatch.setattr(sys, "argv", ["train.py", str(dataset), "--output", str(output)])
    with pytest.raises(SystemExit, match="label-horizon purges"):
        train.main()
    assert not output.exists()


def test_uci_preparation_creates_complete_time_window_labels_and_drops_customer_ids():
    from ml.training.prepare_uci_online_retail_ii import prepare_dataset

    rows = []
    for month in range(1, 25):
        date = pd.Timestamp("2010-01-01") + pd.DateOffset(months=month - 1)
        rows.append({
            "Invoice": f"{month:06d}",
            "InvoiceDate": date,
            "Quantity": 2,
            "Price": 1.25,
            "Customer ID": 12345,
        })
        if month <= 10:
            rows.append({
                "Invoice": f"second-{month:06d}",
                "InvoiceDate": date,
                "Quantity": 2,
                "Price": 1.25,
                "Customer ID": 67890,
            })
    rows.append({
        "Invoice": "C999999",
        "InvoiceDate": pd.Timestamp("2011-02-15"),
        "Quantity": -2,
        "Price": 1.25,
        "Customer ID": 12345,
    })
    prepared = prepare_dataset(pd.DataFrame(rows))
    assert "customer_id" not in prepared.columns
    assert prepared.iloc[0]["observed_at"] >= "2011-01-01"
    assert prepared["churned"].isin([0, 1]).all()
    assert prepared["event_count_90d"].isna().all()
    assert prepared["support_events_90d"].isna().all()
    jan_snapshot = prepared.loc[prepared["observed_at"] == "2011-01-01"]
    assert jan_snapshot["purchase_count_365d"].tolist() == [12, 10]
    assert jan_snapshot["churned"].tolist() == [0, 1]
