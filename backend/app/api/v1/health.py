from fastapi import APIRouter
from sqlalchemy import text

from app.api.deps import DbSession

router = APIRouter(tags=["health"])


@router.get("/health/live", summary="Check that the API process is alive")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", summary="Check that required services are ready")
def ready(db: DbSession) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ready", "database": "ok"}
