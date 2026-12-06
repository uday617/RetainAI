from functools import lru_cache
import os
from pathlib import Path
import re
import uuid

import joblib
import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole
from app.models.business import Customer, ModelVersion, Prediction
from app.ml.features import FEATURE_NAMES, customer_feature_rows
from app.services.notification_delivery import add_member_notifications, send_notification_emails

router = APIRouter(prefix="/organizations/{organization_id}/predictions", tags=["predictions"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))
MAX_PREDICTION_BATCH = 5000
PROJECT_ROOT = Path(__file__).resolve().parents[4]
_model_dir = Path(os.environ.get("MODEL_ARTIFACT_DIR", "ml/models"))
MODEL_DIR = (_model_dir if _model_dir.is_absolute() else PROJECT_ROOT / _model_dir).resolve()


class PredictionRun(BaseModel):
    customer_ids: list[uuid.UUID] | None = Field(default=None, max_length=MAX_PREDICTION_BATCH)


@lru_cache(maxsize=8)
def _load_artifact(path: str, modified_at: float):
    del modified_at
    # Only artifacts generated and stored by the trusted training workflow may be loaded.
    return joblib.load(path)


def _model_path(version: ModelVersion) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.joblib", version.artifact_path):
        raise HTTPException(500, "Registered model artifact path is invalid")
    path = (MODEL_DIR / version.artifact_path).resolve()
    if not path.is_relative_to(MODEL_DIR) or not path.is_file():
        raise HTTPException(409, "Registered model artifact is unavailable")
    return path


def _probability(pipeline, row: dict[str, float]) -> float:
    return float(pipeline.predict_proba(pd.DataFrame([row], columns=FEATURE_NAMES))[0, 1])


@router.get("/model-versions")
def list_model_versions(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    versions = db.scalars(select(ModelVersion).where(ModelVersion.organization_id == organization_id).order_by(ModelVersion.trained_at.desc())).all()
    return [{"version": item.version, "algorithm": item.algorithm, "target_definition": item.target_definition, "features": item.features, "metrics": item.metrics, "is_calibrated": item.is_calibrated, "trained_at": item.trained_at} for item in versions]


@router.post("/run")
def run_predictions(organization_id: uuid.UUID, body: PredictionRun, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    version = db.scalar(select(ModelVersion).where(ModelVersion.organization_id == organization_id).order_by(ModelVersion.trained_at.desc()).limit(1))
    if version is None:
        raise HTTPException(409, "No churn model is registered for this organization. Train and register a model using the documented workflow.")
    path = _model_path(version)
    artifact = _load_artifact(str(path), path.stat().st_mtime)
    pipeline = artifact.get("pipeline")
    if pipeline is None or artifact.get("features") != FEATURE_NAMES:
        raise HTTPException(500, "Registered model does not match the supported feature schema")
    query = select(Customer).where(Customer.organization_id == organization_id, Customer.status == "active")
    if body.customer_ids is not None:
        query = query.where(Customer.id.in_(body.customer_ids))
    customers = db.scalars(query.order_by(Customer.id).limit(MAX_PREDICTION_BATCH + 1)).all()
    if len(customers) > MAX_PREDICTION_BATCH:
        raise HTTPException(413, f"Prediction batches are limited to {MAX_PREDICTION_BATCH} customers")
    if body.customer_ids is not None and len(customers) != len(set(body.customer_ids)):
        raise HTTPException(404, "One or more customers were not found in this organization")
    feature_rows = customer_feature_rows(db, organization_id, customers)
    imputer = pipeline.named_steps.get("simpleimputer")
    medians = dict(zip(FEATURE_NAMES, imputer.statistics_)) if imputer is not None else {name: 0.0 for name in FEATURE_NAMES}
    saved = []
    for customer, features in zip(customers, feature_rows):
        probability = _probability(pipeline, features)
        risk_band = "high" if probability >= 0.65 else "medium" if probability >= 0.30 else "low"
        sensitivities = []
        for feature_name in FEATURE_NAMES:
            alternative = dict(features)
            alternative[feature_name] = float(medians[feature_name])
            delta = probability - _probability(pipeline, alternative)
            sensitivities.append({"feature": feature_name, "value": features[feature_name], "probability_change_if_set_to_training_median": round(delta, 5)})
        sensitivities.sort(key=lambda item: abs(item["probability_change_if_set_to_training_median"]), reverse=True)
        explanation = {
            "kind": "model_sensitivity",
            "method": "one-feature-at-a-time replacement with the training median",
            "factors": sensitivities[:3],
            "limitation": "These are model sensitivities, not causal explanations or proven reasons for customer behavior.",
        }
        prediction = Prediction(organization_id=organization_id, customer_id=customer.id, probability=round(probability, 5), risk_band=risk_band, model_version=version.version, explanation=explanation)
        db.add(prediction)
        saved.append({"customer_id": str(customer.id), "probability": round(probability, 5), "risk_band": risk_band, "model_version": version.version, "is_calibrated": version.is_calibrated, "explanation": explanation})
    high_count = sum(item["risk_band"] == "high" for item in saved)
    email_deliveries = add_member_notifications(
        db,
        organization_id,
        "prediction_completed",
        "Churn prediction completed",
        f"Scored {len(saved)} active customers with model {version.version}.",
    )
    if high_count:
        email_deliveries.extend(add_member_notifications(
            db,
            organization_id,
            "high_risk_customers",
            "High-risk customers identified",
            f"{high_count} customers scored in the high-risk band. Review their stored model factors.",
        ))
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="predictions.completed", target_type="prediction_batch", target_id=None, safe_metadata={"count": len(saved), "model_version": version.version}))
    db.commit()
    send_notification_emails(email_deliveries)
    return {"model_version": version.version, "is_calibrated": version.is_calibrated, "count": len(saved), "items": saved, "probability_note": "Probabilities are estimates from this model. Calibration status is reported explicitly."}


@router.get("")
def list_predictions(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, risk_band: str | None = Query(default=None, pattern="^(low|medium|high)$"), limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    del membership
    ranked = select(Prediction.id.label("id"), func.row_number().over(partition_by=Prediction.customer_id, order_by=(Prediction.predicted_at.desc(), Prediction.id.desc())).label("position")).where(Prediction.organization_id == organization_id).subquery()
    query = select(Prediction).join(ranked, ranked.c.id == Prediction.id).where(ranked.c.position == 1)
    if risk_band:
        query = query.where(Prediction.risk_band == risk_band)
    return db.scalars(query.order_by(Prediction.predicted_at.desc()).limit(limit).offset(offset)).all()


@router.get("/metrics")
def prediction_metrics(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    latest = select(Prediction.customer_id.label("customer_id"), Prediction.risk_band.label("risk_band"), func.row_number().over(partition_by=Prediction.customer_id, order_by=(Prediction.predicted_at.desc(), Prediction.id.desc())).label("position")).where(Prediction.organization_id == organization_id).subquery()
    rows = db.execute(select(latest.c.risk_band, func.count()).where(latest.c.position == 1).group_by(latest.c.risk_band)).all()
    return {"latest_predictions_by_risk_band": dict(rows), "interpretation": "These are counts of latest stored model scores, not observed churn outcomes."}


@router.get("/customers/{customer_id}")
def customer_predictions(organization_id: uuid.UUID, customer_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, limit: int = Query(default=50, ge=1, le=200)):
    del membership
    exists = db.scalar(select(Customer.id).where(Customer.organization_id == organization_id, Customer.id == customer_id))
    if exists is None:
        raise HTTPException(404, "Customer not found")
    return db.scalars(select(Prediction).where(Prediction.organization_id == organization_id, Prediction.customer_id == customer_id).order_by(Prediction.predicted_at.desc()).limit(limit)).all()
