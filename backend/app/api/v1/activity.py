import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole
from app.models.business import ActivityEvent, Customer
from app.schemas.activity import ActivityCreate, ActivityPage, ActivityRead

router = APIRouter(prefix="/organizations/{organization_id}/customers/{customer_id}/events", tags=["activity"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))
MAX_METADATA_BYTES = 16 * 1024


@router.get("", response_model=ActivityPage)
def list_customer_activity(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ActivityPage:
    del membership
    customer_exists = db.scalar(select(Customer.id).where(Customer.organization_id == organization_id, Customer.id == customer_id))
    if customer_exists is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    stmt = select(ActivityEvent).where(
        ActivityEvent.organization_id == organization_id,
        ActivityEvent.customer_id == customer_id,
    )
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(ActivityEvent.occurred_at.desc()).limit(limit).offset(offset)).all()
    return ActivityPage(items=[ActivityRead(
        id=row.id, customer_id=row.customer_id, event_type=row.event_type,
        occurred_at=row.occurred_at, metadata=row.metadata_json,
    ) for row in rows], total=total, limit=limit, offset=offset)


@router.post("", response_model=ActivityRead, status_code=status.HTTP_201_CREATED)
def record_customer_activity(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    body: ActivityCreate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> ActivityRead:
    del membership
    try:
        if len(json.dumps(body.metadata, ensure_ascii=False).encode("utf-8")) > MAX_METADATA_BYTES:
            raise HTTPException(status_code=413, detail="Activity metadata is limited to 16 KB")
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Activity metadata must be JSON serializable") from None
    customer = db.scalar(select(Customer.id).where(Customer.organization_id == organization_id, Customer.id == customer_id))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    event = ActivityEvent(
        organization_id=organization_id,
        customer_id=customer_id,
        event_type=body.event_type,
        occurred_at=body.occurred_at,
        metadata_json=body.metadata,
    )
    db.add(event)
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="activity.recorded", target_type="activity_event", target_id=str(event.id), safe_metadata={"event_type": event.event_type}))
    db.commit()
    db.refresh(event)
    return ActivityRead(
        id=event.id, customer_id=event.customer_id, event_type=event.event_type,
        occurred_at=event.occurred_at, metadata=event.metadata_json,
    )
