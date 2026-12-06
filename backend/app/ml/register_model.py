"""Register a trusted local training artifact for one organization.

Run from backend/: python -m app.ml.register_model --organization-id UUID --manifest PATH
"""
import argparse
import json
import os
import re
import uuid
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import Base
from app import models  # noqa: F401
from app.models.business import ModelVersion


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-id", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        organization_id = uuid.UUID(args.organization_id)
    except ValueError:
        raise SystemExit("organization-id must be a valid UUID") from None
    metadata = json.loads(args.manifest.read_text(encoding="utf-8"))
    dataset_metadata = metadata.get("dataset_metadata")
    if not isinstance(dataset_metadata, dict) or dataset_metadata.get("demonstration_only") is not False:
        raise SystemExit(
            "Model registration requires an explicitly classified non-demonstration dataset; "
            "demo and unclassified artifacts cannot be registered"
        )
    artifact_name = metadata.get("artifact", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.joblib", artifact_name):
        raise SystemExit("Manifest artifact must be a simple .joblib filename")
    project_root = Path(__file__).resolve().parents[3]
    artifact_dir = Path(os.environ.get("MODEL_ARTIFACT_DIR", str(project_root / "ml" / "models")))
    artifact_dir = (artifact_dir if artifact_dir.is_absolute() else project_root / artifact_dir).resolve()
    if not (artifact_dir / artifact_name).is_file():
        raise SystemExit(f"Artifact not found in {artifact_dir}")
    engine = create_engine(get_settings().database_url)
    with Session(engine) as db:
        existing = db.scalar(select(ModelVersion).where(ModelVersion.organization_id == organization_id, ModelVersion.version == metadata["version"]))
        if existing:
            raise SystemExit("This model version is already registered for this organization")
        version = ModelVersion(
            organization_id=organization_id,
            version=metadata["version"],
            algorithm=metadata["algorithm"],
            target_definition=metadata["target"],
            features=metadata["features"],
            metrics=metadata["selected_metrics"],
            is_calibrated=bool(metadata["selected_metrics"].get("is_calibrated", False)),
            artifact_path=artifact_name,
        )
        db.add(version)
        db.commit()
        print(f"Registered {version.version} for organization {organization_id}")


if __name__ == "__main__":
    main()
