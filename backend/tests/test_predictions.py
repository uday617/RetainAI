import joblib
import pandas as pd
import uuid
from fastapi.testclient import TestClient
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from conftest import register


def test_prediction_requires_a_model_registered_to_the_current_organization(client: TestClient):
    auth = register(client, "prediction-owner@example.com", "Prediction Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    result = client.post(f"/api/v1/organizations/{organization_id}/predictions/run", json={}, headers=headers)
    assert result.status_code == 409
    assert "No churn model is registered" in result.json()["error"]["message"]
    versions = client.get(f"/api/v1/organizations/{organization_id}/predictions/model-versions", headers=headers)
    assert versions.status_code == 200 and versions.json() == []


def test_registered_model_scores_customers_and_creates_notifications(client: TestClient, tmp_path, monkeypatch):
    from app.api.v1 import predictions
    from app.ml.features import FEATURE_NAMES
    from app.models.business import ModelVersion

    sent_emails = []
    monkeypatch.setattr(
        "app.services.notification_delivery.send_email",
        lambda recipient, subject, body: sent_emails.append((recipient, subject, body)),
    )
    auth = register(client, "scoring-owner@example.com", "Scoring Co").json()
    organization_id = auth["organizations"][0]["id"]
    headers = {"Authorization": f"Bearer {auth['access_token']}"}
    created = client.post(f"/api/v1/organizations/{organization_id}/customers", json={"name": "Quiet Customer"}, headers=headers)
    assert created.status_code == 201
    samples = []
    labels = []
    for index in range(100):
        high = index % 2 == 1
        samples.append({name: (180 if high else 10) if name == "recency_days" else (0 if high else 8) if name == "purchase_count_365d" else (0 if high else 40000) if name == "spend_cents_365d" else (0 if high else 5000) if name == "avg_order_cents_365d" else (1 if high else 12) if name == "event_count_90d" else (2 if high else 0) for name in FEATURE_NAMES})
        labels.append(int(high))
    pipeline = make_pipeline(SimpleImputer(strategy="median", add_indicator=True), StandardScaler(), LogisticRegression())
    pipeline.fit(pd.DataFrame(samples, columns=FEATURE_NAMES), labels)
    artifact = tmp_path / "trusted-test-model.joblib"
    joblib.dump({"pipeline": pipeline, "features": FEATURE_NAMES}, artifact)
    monkeypatch.setattr(predictions, "MODEL_DIR", tmp_path)
    with client.testing_session_factory() as db:
        db.add(ModelVersion(organization_id=uuid.UUID(organization_id), version="test-model-1", algorithm="logistic_regression", target_definition="test fixture", features=FEATURE_NAMES, metrics={"pr_auc": 0.9}, is_calibrated=False, artifact_path=artifact.name))
        db.commit()

    result = client.post(f"/api/v1/organizations/{organization_id}/predictions/run", json={}, headers=headers)
    assert result.status_code == 200, result.text
    assert result.json()["count"] == 1
    assert result.json()["items"][0]["model_version"] == "test-model-1"
    assert "not causal" in result.json()["items"][0]["explanation"]["limitation"]
    assert sent_emails == []
    notification = client.get(f"/api/v1/organizations/{organization_id}/notifications", headers=headers)
    completed = next(item for item in notification.json() if item["notification_type"] == "prediction_completed")
    marked = client.patch(f"/api/v1/organizations/{organization_id}/notifications/{completed['id']}/read", headers=headers)
    assert marked.status_code == 200 and marked.json()["read_at"] is not None

    preferences = client.get(f"/api/v1/organizations/{organization_id}/notifications/preferences", headers=headers)
    assert preferences.status_code == 200
    assert preferences.json()["prediction_completed"] is True
    assert preferences.json()["email_alerts"] is False
    updated = client.patch(
        f"/api/v1/organizations/{organization_id}/notifications/preferences",
        json={"email_alerts": True, "high_risk_customers": False},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["email_alerts"] is True
    assert updated.json()["high_risk_customers"] is False
    rerun = client.post(f"/api/v1/organizations/{organization_id}/predictions/run", json={}, headers=headers)
    assert rerun.status_code == 200, rerun.text
    assert len(sent_emails) == 1
    assert sent_emails[0][1] == "RetainAI: Churn prediction completed"
    assert "Scored 1 active customers" in sent_emails[0][2]

    updated = client.patch(
        f"/api/v1/organizations/{organization_id}/notifications/preferences",
        json={"prediction_completed": False},
        headers=headers,
    )
    assert updated.status_code == 200
    rerun = client.post(f"/api/v1/organizations/{organization_id}/predictions/run", json={}, headers=headers)
    assert rerun.status_code == 200, rerun.text
    assert len(sent_emails) == 1
    notifications = client.get(f"/api/v1/organizations/{organization_id}/notifications", headers=headers).json()
    assert sum(item["notification_type"] == "prediction_completed" for item in notifications) == 2

