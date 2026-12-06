"""Train a churn model from a labeled CSV with the RetainAI feature columns.

Input must contain the six numeric feature columns below, a binary `churned`
target, and optionally `observed_at` for a chronological test split.
"""
import argparse
import hashlib
import json
import platform
from datetime import UTC, datetime
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.calibration import CalibratedClassifierCV, calibration_curve
from sklearn.frozen import FrozenEstimator
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATURES = [
    "recency_days",
    "purchase_count_365d",
    "spend_cents_365d",
    "avg_order_cents_365d",
    "event_count_90d",
    "support_events_90d",
]
TARGET = "churned"
TARGET_DEFINITION = "No successful transaction in the following 90 days after observed_at; exclude customers without a full observation window."
RANDOM_STATE = 42
CLASSIFICATION_THRESHOLD = 0.5


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def evaluate(model, x_test, y_test, is_calibrated=False):
    probabilities = model.predict_proba(x_test)[:, 1]
    predictions = probabilities >= CLASSIFICATION_THRESHOLD
    try:
        roc_auc = float(roc_auc_score(y_test, probabilities))
    except ValueError:
        roc_auc = None
    fraction_positive, mean_probability = calibration_curve(y_test, probabilities, n_bins=min(10, max(2, len(y_test) // 10)), strategy="quantile")
    return {
        "precision": float(precision_score(y_test, predictions, zero_division=0)),
        "recall": float(recall_score(y_test, predictions, zero_division=0)),
        "f1": float(f1_score(y_test, predictions, zero_division=0)),
        "roc_auc": roc_auc,
        "pr_auc": float(average_precision_score(y_test, probabilities)),
        "brier_score": float(brier_score_loss(y_test, probabilities)),
        "confusion_matrix": confusion_matrix(y_test, predictions, labels=[0, 1]).tolist(),
        "calibration": {"mean_predicted_probability": mean_probability.tolist(), "observed_fraction_positive": fraction_positive.tolist()},
        "threshold": CLASSIFICATION_THRESHOLD,
        "is_calibrated": is_calibrated,
    }


def calibrate_model(model, x_calibration, y_calibration):
    return CalibratedClassifierCV(
        estimator=FrozenEstimator(model),
        method="sigmoid",
        ensemble=False,
    ).fit(x_calibration, y_calibration)


def split_training_data(x, y, timestamps, label_horizon_days):
    if timestamps is None:
        try:
            x_development, x_test, y_development, y_test = train_test_split(
                x, y, test_size=0.2, random_state=RANDOM_STATE, stratify=y,
            )
            x_fit_selection, x_calibration, y_fit_selection, y_calibration = train_test_split(
                x_development, y_development, test_size=0.125, random_state=RANDOM_STATE, stratify=y_development,
            )
            x_fit, x_selection, y_fit, y_selection = train_test_split(
                x_fit_selection, y_fit_selection, test_size=(1 / 7), random_state=RANDOM_STATE, stratify=y_fit_selection,
            )
        except ValueError as exc:
            raise SystemExit("A stratified fit/selection/calibration/test split needs both classes in every partition") from exc
        return (
            x_fit, x_selection, x_calibration, x_test,
            y_fit, y_selection, y_calibration, y_test,
            "stratified random 60/10/10/20 fit/selection/calibration/test",
            None,
        )

    observation_dates = timestamps.drop_duplicates().sort_values().reset_index(drop=True)
    if len(observation_dates) < 4:
        raise SystemExit("Time-aware splits need at least four distinct observed_at dates")
    selection_start = observation_dates.iloc[int(len(observation_dates) * 0.4)]
    calibration_start = observation_dates.iloc[int(len(observation_dates) * 0.6)]
    test_start = observation_dates.iloc[int(len(observation_dates) * 0.8)]
    if not selection_start < calibration_start < test_start:
        raise SystemExit("Not enough distinct dates for separate chronological selection, calibration, and test periods")

    horizon = pd.Timedelta(days=label_horizon_days)
    fit_idx = timestamps[timestamps + horizon <= selection_start].index
    selection_idx = timestamps[
        (timestamps >= selection_start) & (timestamps + horizon <= calibration_start)
    ].index
    calibration_idx = timestamps[
        (timestamps >= calibration_start) & (timestamps + horizon <= test_start)
    ].index
    test_idx = timestamps[timestamps >= test_start].index
    partitions = (fit_idx, selection_idx, calibration_idx, test_idx)
    if any(index.empty for index in partitions):
        raise SystemExit(
            "The label-horizon purges leave an empty chronological partition; provide more widely spaced observed_at dates"
        )

    x_fit, x_selection = x.loc[fit_idx], x.loc[selection_idx]
    x_calibration, x_test = x.loc[calibration_idx], x.loc[test_idx]
    y_fit, y_selection = y.loc[fit_idx], y.loc[selection_idx]
    y_calibration, y_test = y.loc[calibration_idx], y.loc[test_idx]
    temporal_split = {
        "fit_last_observed_at": timestamps.loc[fit_idx].max().isoformat(),
        "selection_first_observed_at": timestamps.loc[selection_idx].min().isoformat(),
        "selection_last_observed_at": timestamps.loc[selection_idx].max().isoformat(),
        "calibration_first_observed_at": timestamps.loc[calibration_idx].min().isoformat(),
        "calibration_last_observed_at": timestamps.loc[calibration_idx].max().isoformat(),
        "test_first_observed_at": timestamps.loc[test_idx].min().isoformat(),
        "label_horizon_days": label_horizon_days,
        "distinct_observation_dates": int(len(observation_dates)),
        "excluded_embargo_rows": int(len(x) - sum(len(index) for index in partitions)),
    }
    return (
        x_fit, x_selection, x_calibration, x_test,
        y_fit, y_selection, y_calibration, y_test,
        f"chronological fit/selection/calibration/test with {label_horizon_days}-day label-window purge",
        temporal_split,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--output", type=Path, default=Path("ml/models"))
    parser.add_argument("--label-horizon-days", type=int, default=90)
    args = parser.parse_args()
    if args.label_horizon_days < 1:
        raise SystemExit("--label-horizon-days must be a positive number")
    frame = pd.read_csv(args.dataset)
    metadata_path = args.dataset.with_suffix(".json")
    dataset_metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else None
    required = set(FEATURES + [TARGET])
    missing = sorted(required - set(frame.columns))
    if missing:
        raise SystemExit(f"Dataset is missing required columns: {', '.join(missing)}")
    frame = frame.dropna(subset=[TARGET]).copy()
    frame[TARGET] = pd.to_numeric(frame[TARGET], errors="coerce")
    frame = frame[frame[TARGET].isin([0, 1])]
    if len(frame) < 100 or frame[TARGET].nunique() != 2:
        raise SystemExit("Need at least 100 labeled rows containing both churn classes")
    x = frame[FEATURES].apply(pd.to_numeric, errors="coerce")
    y = frame[TARGET].astype(int)
    timestamps = None
    if "observed_at" in frame.columns:
        timestamps = pd.to_datetime(frame["observed_at"], errors="coerce", utc=True)
        if timestamps.isna().any():
            raise SystemExit("Every observed_at value must be a valid date or timestamp")
    (
        x_fit, x_selection, x_calibration, x_test,
        y_fit, y_selection, y_calibration, y_test,
        split_strategy, temporal_split,
    ) = split_training_data(x, y, timestamps, args.label_horizon_days)
    if any(labels.nunique() != 2 for labels in (y_fit, y_selection, y_calibration, y_test)):
        raise SystemExit("Every fit, selection, calibration, and final test partition must contain both churn classes")
    candidates = {
        "logistic_regression": make_pipeline(SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True), StandardScaler(), LogisticRegression(class_weight="balanced", max_iter=2000, random_state=RANDOM_STATE)),
        "random_forest": make_pipeline(SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True), RandomForestClassifier(n_estimators=400, min_samples_leaf=3, class_weight="balanced_subsample", random_state=RANDOM_STATE, n_jobs=-1)),
    }
    selection_metrics = {}
    for name, model in candidates.items():
        model.fit(x_fit, y_fit)
        probabilities = model.predict_proba(x_selection)[:, 1]
        selection_metrics[name] = {
            "pr_auc": float(average_precision_score(y_selection, probabilities)),
        }
    selected_name = max(selection_metrics, key=lambda key: selection_metrics[key]["pr_auc"])
    selected = candidates[selected_name]
    selected = calibrate_model(selected, x_calibration, y_calibration)
    selected_metrics = evaluate(selected, x_test, y_test, is_calibrated=True)
    version = datetime.now(UTC).strftime("churn-%Y%m%dT%H%M%SZ")
    args.output.mkdir(parents=True, exist_ok=True)
    artifact = args.output / f"{version}.joblib"
    joblib.dump({
        "pipeline": selected,
        "features": FEATURES,
        "version": version,
        "algorithm": selected_name,
        "dataset_metadata": dataset_metadata,
    }, artifact)
    warnings = [
        "Metrics apply only to the supplied dataset and do not establish RetainAI business-customer performance.",
        "Probabilities use a sigmoid calibration holdout. The calibration was not externally validated for real customer data.",
        "Feature sensitivity is not a causal explanation.",
    ]
    is_public_benchmark = bool(
        dataset_metadata
        and dataset_metadata.get("demonstration_only")
        and dataset_metadata.get("source")
        and dataset_metadata.get("license")
    )
    limitations = [
        "Metrics are specific to the supplied dataset and do not establish RetainAI business-customer performance."
    ]
    if dataset_metadata and dataset_metadata.get("limitation"):
        limitations.append(str(dataset_metadata["limitation"]))
    if is_public_benchmark:
        warnings.append("Public-dataset benchmark results only; not RetainAI business-customer performance.")
    if dataset_metadata and dataset_metadata.get("demonstration_only"):
        warnings.append("This model was trained on demonstration-only data and must not be used for customer predictions.")
    manifest = {
        "version": version,
        "algorithm": selected_name,
        "evaluation_scope": "public_dataset_benchmark" if is_public_benchmark else "provided_dataset_only",
        "business_customer_performance_assessed": False,
        "limitations": limitations,
        "features": FEATURES,
        "target": TARGET_DEFINITION,
        "rows": int(len(frame)),
        "positive_rate": float(y.mean()),
        "selection_positive_rate": float(y_selection.mean()),
        "test_positive_rate": float(y_test.mean()),
        "test_baseline_pr_auc": float(y_test.mean()),
        "train_rows": int(len(x_fit)),
        "selection_rows": int(len(x_selection)),
        "calibration_rows": int(len(x_calibration)),
        "test_rows": int(len(x_test)),
        "split_strategy": split_strategy,
        "temporal_split": temporal_split,
        "evaluation_protocol": {
            "model_selection_metric": "pr_auc on the selection partition",
            "calibration": "sigmoid fitted only on the calibration partition after model selection",
            "final_metrics_partition": "test",
            "classification_threshold": CLASSIFICATION_THRESHOLD,
            "label_horizon_days": args.label_horizon_days,
        },
        "reproducibility": {
            "dataset_filename": args.dataset.name,
            "dataset_sha256": sha256_file(args.dataset),
            "random_state": RANDOM_STATE,
            "python_version": platform.python_version(),
            "numpy_version": np.__version__,
            "pandas_version": pd.__version__,
            "scikit_learn_version": sklearn.__version__,
        },
        "dataset_metadata": dataset_metadata,
        "selected_by": "selection_pr_auc",
        "selection_metrics": selection_metrics,
        "selected_metrics": selected_metrics,
        "artifact": artifact.name,
        "trained_at": datetime.now(UTC).isoformat(),
        "warnings": warnings,
    }
    artifact.with_suffix(".json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
