import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole
from app.models.business import Customer, Segment, SegmentMembership, Transaction
from app.schemas.segment import SegmentCreate, SegmentRead, SegmentUpdate

router = APIRouter(prefix="/organizations/{organization_id}/segments", tags=["segments"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))
SUCCESSFUL = ("succeeded", "partially_refunded", "refunded")


def _candidate_query(organization_id: uuid.UUID, rule: dict):
    paid = Transaction.status.in_(SUCCESSFUL)
    activity = (
        select(
            Transaction.customer_id.label("customer_id"),
            func.count(case((paid, 1))).label("purchase_count"),
            func.coalesce(func.sum(case((paid, Transaction.amount_cents - Transaction.refunded_cents), else_=0)), 0).label("spend_cents"),
            func.max(case((paid, Transaction.purchase_at), else_=None)).label("last_purchase_at"),
        )
        .where(Transaction.organization_id == organization_id)
        .group_by(Transaction.customer_id)
        .subquery()
    )
    query = select(Customer.id).outerjoin(activity, activity.c.customer_id == Customer.id).where(Customer.organization_id == organization_id)
    if rule.get("status"):
        query = query.where(Customer.status == rule["status"])
    if rule.get("min_total_spend_cents") is not None:
        query = query.where(func.coalesce(activity.c.spend_cents, 0) >= rule["min_total_spend_cents"])
    if rule.get("min_purchases") is not None:
        query = query.where(func.coalesce(activity.c.purchase_count, 0) >= rule["min_purchases"])
    now = datetime.now(UTC)
    last_activity = func.coalesce(activity.c.last_purchase_at, Customer.registered_at, Customer.created_at)
    if rule.get("inactive_days_at_least") is not None:
        query = query.where(last_activity <= now - timedelta(days=rule["inactive_days_at_least"]))
    if rule.get("inactive_days_at_most") is not None:
        query = query.where(last_activity >= now - timedelta(days=rule["inactive_days_at_most"]))
    return query


def _read(db, segment: Segment) -> SegmentRead:
    count = db.scalar(select(func.count(SegmentMembership.id)).where(
        SegmentMembership.organization_id == segment.organization_id,
        SegmentMembership.segment_id == segment.id,
        SegmentMembership.exited_at.is_(None),
    )) or 0
    return SegmentRead.model_validate(segment).model_copy(update={"member_count": count})


@router.get("", response_model=list[SegmentRead])
def list_segments(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    return [_read(db, s) for s in db.scalars(select(Segment).where(Segment.organization_id == organization_id).order_by(Segment.name)).all()]


@router.post("", response_model=SegmentRead, status_code=status.HTTP_201_CREATED)
def create_segment(organization_id: uuid.UUID, body: SegmentCreate, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    segment = Segment(organization_id=organization_id, name=body.name.strip(), description=body.description, rule=body.rule.model_dump(exclude_none=True), created_by_id=user.id)
    db.add(segment)
    try:
        db.flush()
        db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="segment.created", target_type="segment", target_id=str(segment.id), safe_metadata={"rule": segment.rule}))
        db.commit()
        db.refresh(segment)
        return _read(db, segment)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A segment with this name already exists") from None


@router.get("/{segment_id}", response_model=SegmentRead)
def get_segment(organization_id: uuid.UUID, segment_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    segment = db.scalar(select(Segment).where(Segment.organization_id == organization_id, Segment.id == segment_id))
    if not segment:
        raise HTTPException(404, "Segment not found")
    return _read(db, segment)


@router.patch("/{segment_id}", response_model=SegmentRead)
def update_segment(organization_id: uuid.UUID, segment_id: uuid.UUID, body: SegmentUpdate, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    segment = db.scalar(select(Segment).where(Segment.organization_id == organization_id, Segment.id == segment_id))
    if not segment:
        raise HTTPException(404, "Segment not found")
    values = body.model_dump(exclude_unset=True)
    if values.get("name") is not None:
        segment.name = values["name"].strip()
    if "description" in values:
        segment.description = values["description"]
    if values.get("rule") is not None:
        segment.rule = values["rule"].model_dump(exclude_none=True)
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="segment.updated", target_type="segment", target_id=str(segment.id), safe_metadata={"fields": sorted(values)}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A segment with this name already exists") from None
    db.refresh(segment)
    return _read(db, segment)


@router.delete("/{segment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_segment(organization_id: uuid.UUID, segment_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    segment = db.scalar(select(Segment).where(Segment.organization_id == organization_id, Segment.id == segment_id))
    if not segment:
        raise HTTPException(404, "Segment not found")
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="segment.deleted", target_type="segment", target_id=str(segment.id), safe_metadata={}))
    db.delete(segment)
    db.commit()


@router.post("/{segment_id}/refresh")
def refresh_segment(organization_id: uuid.UUID, segment_id: uuid.UUID, db: DbSession, user: CurrentUser, membership: Membership = WriterRole):
    del membership
    segment = db.scalar(select(Segment).where(Segment.organization_id == organization_id, Segment.id == segment_id))
    if not segment:
        raise HTTPException(404, "Segment not found")
    desired = set(db.scalars(_candidate_query(organization_id, segment.rule)).all())
    active = db.scalars(select(SegmentMembership).where(SegmentMembership.organization_id == organization_id, SegmentMembership.segment_id == segment.id, SegmentMembership.exited_at.is_(None))).all()
    by_customer = {item.customer_id: item for item in active}
    now = datetime.now(UTC)
    exited = 0
    for customer_id, item in by_customer.items():
        if customer_id not in desired:
            item.exited_at = now
            exited += 1
    entered = desired - set(by_customer)
    db.add_all(SegmentMembership(organization_id=organization_id, segment_id=segment.id, customer_id=customer_id, entered_at=now) for customer_id in entered)
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="segment.refreshed", target_type="segment", target_id=str(segment.id), safe_metadata={"entered": len(entered), "exited": exited, "matched": len(desired)}))
    db.commit()
    return {"segment_id": str(segment.id), "matched": len(desired), "entered": len(entered), "exited": exited}


@router.get("/{segment_id}/members")
def segment_members(organization_id: uuid.UUID, segment_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    del membership
    if not db.scalar(select(Segment.id).where(Segment.organization_id == organization_id, Segment.id == segment_id)):
        raise HTTPException(404, "Segment not found")
    query = select(Customer).join(SegmentMembership, and_(SegmentMembership.customer_id == Customer.id, SegmentMembership.organization_id == Customer.organization_id)).where(SegmentMembership.organization_id == organization_id, SegmentMembership.segment_id == segment_id, SegmentMembership.exited_at.is_(None)).order_by(Customer.name)
    return {"items": [{"id": str(c.id), "name": c.name, "email": c.email, "status": c.status} for c in db.scalars(query.limit(limit).offset(offset)).all()], "limit": limit, "offset": offset}
