import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import Membership, MembershipRole
from app.models.business import Notification, NotificationPreference

router = APIRouter(prefix="/organizations/{organization_id}/notifications", tags=["notifications"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))


class NotificationRead(BaseModel):
    id: uuid.UUID
    notification_type: str
    title: str
    body: str
    read_at: datetime | None
    created_at: datetime


class PreferenceUpdate(BaseModel):
    prediction_completed: bool | None = None
    high_risk_customers: bool | None = None
    campaign_completed: bool | None = None
    import_failures: bool | None = None
    system_events: bool | None = None
    email_alerts: bool | None = None


DEFAULT_PREFERENCES = {"prediction_completed": True, "high_risk_customers": True, "campaign_completed": True, "import_failures": True, "system_events": True, "email_alerts": False}


@router.get("", response_model=list[NotificationRead])
def list_notifications(organization_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole, unread_only: bool = False, limit: int = Query(default=50, ge=1, le=200), offset: int = Query(default=0, ge=0)):
    del membership
    query = select(Notification).where(Notification.organization_id == organization_id, Notification.user_id == user.id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    return db.scalars(query.order_by(Notification.created_at.desc()).limit(limit).offset(offset)).all()


@router.patch("/{notification_id}/read", response_model=NotificationRead)
def mark_notification_read(organization_id: uuid.UUID, notification_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole):
    del membership
    notification = db.scalar(select(Notification).where(Notification.organization_id == organization_id, Notification.user_id == user.id, Notification.id == notification_id))
    if notification is None:
        raise HTTPException(404, "Notification not found")
    notification.read_at = notification.read_at or datetime.now(UTC)
    db.commit()
    db.refresh(notification)
    return notification


@router.get("/preferences")
def get_notification_preferences(organization_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole):
    del membership
    row = db.scalar(select(NotificationPreference).where(NotificationPreference.organization_id == organization_id, NotificationPreference.user_id == user.id))
    return {**DEFAULT_PREFERENCES, **(row.preferences if row else {})}


@router.patch("/preferences")
def update_notification_preferences(organization_id: uuid.UUID, body: PreferenceUpdate, db: DbSession, user: CurrentUser, membership: Membership = ReaderRole):
    del membership
    row = db.scalar(select(NotificationPreference).where(NotificationPreference.organization_id == organization_id, NotificationPreference.user_id == user.id))
    if row is None:
        row = NotificationPreference(organization_id=organization_id, user_id=user.id, preferences=dict(DEFAULT_PREFERENCES))
        db.add(row)
    row.preferences = {**DEFAULT_PREFERENCES, **row.preferences, **body.model_dump(exclude_unset=True, exclude_none=True)}
    db.commit()
    return row.preferences
