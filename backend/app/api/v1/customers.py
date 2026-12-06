import csv
import io
import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, require_organization_role
from app.models.auth import AuditLog, Membership, MembershipRole, Organization
from app.models.business import (
    ActivityEvent,
    Customer,
    CustomerChannelSubscription,
    CustomerEmailActionToken,
    Transaction,
)
from app.schemas.customer import CustomerCreate, CustomerImportResult, CustomerPage, CustomerRead, CustomerUpdate, ImportErrorItem
from app.services.customer_consent import get_or_create_subscription, record_consent_event
from app.services.notification_delivery import add_member_notifications, send_notification_emails
from app.schemas.transaction import TransactionRead

router = APIRouter(prefix="/organizations/{organization_id}/customers", tags=["customers"])
ReaderRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST, MembershipRole.VIEWER))
WriterRole = Depends(require_organization_role(MembershipRole.OWNER, MembershipRole.ADMIN, MembershipRole.ANALYST))
MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_CSV_ROWS = 5000
EMAIL_ADAPTER = TypeAdapter(EmailStr)


def _safe_csv_cell(value: str) -> str:
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _customer_metrics_query(organization_id: uuid.UUID):
    successful = Transaction.status.in_(["succeeded", "partially_refunded", "refunded"])
    net_paid = case((successful, Transaction.amount_cents - Transaction.refunded_cents), else_=0)
    purchase_count = case((successful, 1), else_=None)
    return (
        select(
            Customer,
            Organization.default_currency.label("currency"),
            func.count(purchase_count).label("total_purchases"),
            func.coalesce(func.sum(net_paid), 0).label("total_spent_cents"),
            func.max(case((successful, Transaction.purchase_at), else_=None)).label("last_purchase_at"),
        )
        .outerjoin(
            Transaction,
            and_(Transaction.customer_id == Customer.id, Transaction.organization_id == Customer.organization_id),
        )
        .join(Organization, Organization.id == Customer.organization_id)
        .where(Customer.organization_id == organization_id)
        .group_by(Customer.id, Organization.default_currency)
    )


def _read(row) -> CustomerRead:
    customer, currency, count, spent, last_purchase = row
    return CustomerRead.model_validate(customer).model_copy(update={
        "total_purchases": int(count or 0),
        "currency": currency,
        "total_spent_cents": int(spent or 0),
        "last_purchase_at": last_purchase,
    })


@router.get("", response_model=CustomerPage)
def list_customers(
    organization_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
    search: str | None = Query(default=None, max_length=160),
    customer_status: str | None = Query(default=None, alias="status", pattern="^(active|archived)$"),
    sort: str = Query(default="created_at", pattern="^(created_at|name|registered_at)$"),
    direction: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> CustomerPage:
    del membership
    base = select(Customer).where(Customer.organization_id == organization_id)
    if search:
        term = f"%{search.strip()}%"
        base = base.where(Customer.name.ilike(term) | Customer.email.ilike(term) | Customer.external_id.ilike(term))
    if customer_status:
        base = base.where(Customer.status == customer_status)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    sort_column = {"created_at": Customer.created_at, "name": Customer.name, "registered_at": Customer.registered_at}[sort]
    sort_column = sort_column.asc() if direction == "asc" else sort_column.desc()
    rows = db.execute(
        _customer_metrics_query(organization_id)
        .where(Customer.id.in_(base.with_only_columns(Customer.id)))
        .order_by(sort_column, Customer.id)
        .limit(limit).offset(offset)
    ).all()
    return CustomerPage(items=[_read(row) for row in rows], total=total, limit=limit, offset=offset)


@router.get("/export")
def export_customers(organization_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole):
    del membership
    rows = db.execute(_customer_metrics_query(organization_id).order_by(Customer.created_at.desc())).all()
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["id", "name", "email", "phone", "external_id", "status", "registered_at", "currency", "total_purchases", "total_spent_cents", "last_purchase_at"])
    for row in rows:
        customer, currency, count, spent, last_purchase = row
        writer.writerow([customer.id, _safe_csv_cell(customer.name), _safe_csv_cell(customer.email or ""), _safe_csv_cell(customer.phone or ""), _safe_csv_cell(customer.external_id or ""), customer.status, customer.registered_at.isoformat() if customer.registered_at else "", currency, int(count or 0), int(spent or 0), last_purchase.isoformat() if last_purchase else ""])
    output.seek(0)
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=retainai-customers.csv"})


@router.post("", response_model=CustomerRead, status_code=status.HTTP_201_CREATED)
def create_customer(
    organization_id: uuid.UUID,
    body: CustomerCreate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> CustomerRead:
    del membership
    customer = Customer(
        organization_id=organization_id,
        name=body.name.strip(),
        email=str(body.email).lower() if body.email else None,
        phone=body.phone,
        external_id=body.external_id,
        registered_at=body.registered_at,
    )
    db.add(customer)
    try:
        db.flush()
        db.add(CustomerChannelSubscription(
            organization_id=organization_id,
            customer_id=customer.id,
        ))
        db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="customer.created", target_type="customer", target_id=str(customer.id), safe_metadata={}))
        row = db.execute(_customer_metrics_query(organization_id).where(Customer.id == customer.id)).one()
        db.commit()
        return _read(row)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A customer with this email already exists") from None


@router.get("/{customer_id}", response_model=CustomerRead)
def get_customer(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    db: DbSession,
    membership: Membership = ReaderRole,
) -> CustomerRead:
    del membership
    row = db.execute(_customer_metrics_query(organization_id).where(Customer.id == customer_id)).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    return _read(row)


@router.patch("/{customer_id}", response_model=CustomerRead)
def update_customer(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    body: CustomerUpdate,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> CustomerRead:
    del membership
    customer = db.scalar(select(Customer).where(Customer.organization_id == organization_id, Customer.id == customer_id))
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    updates = body.model_dump(exclude_unset=True)
    previous_email = customer.email
    for key, value in updates.items():
        if key == "email" and value is not None:
            value = str(value).lower()
        if key == "name" and value is not None:
            value = value.strip()
        setattr(customer, key, value)
    try:
        db.flush()
        if customer.email != previous_email:
            now = datetime.now(UTC)
            subscription = get_or_create_subscription(db, organization_id, customer.id)
            subscription.consent_status = "unknown"
            subscription.consented_at = None
            subscription.consent_source = None
            subscription.policy_version = None
            subscription.unsubscribed_at = None
            subscription.delivery_status = "unknown"
            subscription.last_bounced_at = None
            subscription.soft_bounce_count = 0
            action_tokens = db.scalars(select(CustomerEmailActionToken).where(
                CustomerEmailActionToken.organization_id == organization_id,
                CustomerEmailActionToken.customer_id == customer.id,
                CustomerEmailActionToken.revoked_at.is_(None),
            )).all()
            for token in action_tokens:
                token.revoked_at = now
            record_consent_event(
                db,
                organization_id,
                customer.id,
                "email_changed",
                "staff_customer_update",
                now,
                actor_user_id=user.id,
            )
        db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="customer.updated", target_type="customer", target_id=str(customer.id), safe_metadata={"fields": sorted(body.model_dump(exclude_unset=True).keys())}))
        row = db.execute(_customer_metrics_query(organization_id).where(Customer.id == customer_id)).one()
        db.commit()
        return _read(row)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A customer with this email already exists") from None


@router.delete("/{customer_id}", status_code=status.HTTP_204_NO_CONTENT)
def archive_customer(
    organization_id: uuid.UUID,
    customer_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
) -> None:
    del membership
    customer = db.scalar(select(Customer).where(Customer.organization_id == organization_id, Customer.id == customer_id))
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Customer not found")
    customer.status = "archived"
    db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="customer.archived", target_type="customer", target_id=str(customer_id), safe_metadata={}))
    db.commit()


@router.post("/import", response_model=CustomerImportResult)
async def import_customers(
    organization_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    membership: Membership = WriterRole,
    file: UploadFile = File(...),
) -> CustomerImportResult:
    del membership
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Upload a .csv file")
    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="CSV file is larger than 5 MB")
    try:
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
    except (UnicodeDecodeError, csv.Error):
        raise HTTPException(status_code=400, detail="CSV must be valid UTF-8") from None
    required_headers = {"name"}
    headers = {header.strip().lower() for header in (reader.fieldnames or []) if header}
    if not required_headers.issubset(headers):
        raise HTTPException(status_code=400, detail="CSV requires a name column")
    existing = set(db.scalars(select(Customer.email).where(Customer.organization_id == organization_id, Customer.email.is_not(None))).all())
    seen: set[str] = set()
    customers: list[Customer] = []
    errors: list[ImportErrorItem] = []
    duplicate_rows = 0
    for row_number, row in enumerate(reader, start=2):
        if row_number > MAX_CSV_ROWS + 1:
            errors.append(ImportErrorItem(row=row_number, message=f"CSV exceeds {MAX_CSV_ROWS} data rows"))
            break
        normalized = {key.strip().lower(): (value or "").strip() for key, value in row.items() if key}
        name = normalized.get("name", "")
        if not name:
            errors.append(ImportErrorItem(row=row_number, message="Name is required"))
            continue
        email = normalized.get("email", "").lower() or None
        if email:
            try:
                email = str(EMAIL_ADAPTER.validate_python(email)).lower()
            except ValidationError:
                errors.append(ImportErrorItem(row=row_number, message="Email must be a valid email address"))
                continue
        if email and (email in existing or email in seen):
            duplicate_rows += 1
            continue
        registered_at = None
        if normalized.get("registered_at"):
            try:
                registered_at = datetime.fromisoformat(normalized["registered_at"].replace("Z", "+00:00"))
            except ValueError:
                errors.append(ImportErrorItem(row=row_number, message="registered_at must be an ISO date or timestamp"))
                continue
        if email:
            seen.add(email)
        customers.append(Customer(
            organization_id=organization_id,
            name=name[:160], email=email, phone=normalized.get("phone", "")[:40] or None,
            external_id=normalized.get("external_id", "")[:160] or None, registered_at=registered_at,
        ))
    db.add_all(customers)
    db.flush()
    db.add_all([
        CustomerChannelSubscription(
            organization_id=organization_id,
            customer_id=customer.id,
        )
        for customer in customers
    ])
    email_deliveries = []
    if errors:
        email_deliveries = add_member_notifications(
            db,
            organization_id,
            "import_failures",
            "Customer import had skipped rows",
            f"{len(errors)} CSV row(s) could not be imported. Review the import results.",
        )
    try:
        db.add(AuditLog(organization_id=organization_id, actor_user_id=user.id, action="customers.imported", target_type="customer_import", target_id=None, safe_metadata={"imported": len(customers), "duplicates": duplicate_rows, "errors": len(errors)}))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Import conflicted with an existing customer; no rows were imported") from None
    send_notification_emails(email_deliveries)
    return CustomerImportResult(imported=len(customers), duplicate_rows=duplicate_rows, errors=errors)


@router.get("/{customer_id}/events")
def customer_events(organization_id: uuid.UUID, customer_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    del membership
    if not db.scalar(select(Customer.id).where(Customer.organization_id == organization_id, Customer.id == customer_id)):
        raise HTTPException(status_code=404, detail="Customer not found")
    rows = db.scalars(select(ActivityEvent).where(ActivityEvent.organization_id == organization_id, ActivityEvent.customer_id == customer_id).order_by(ActivityEvent.occurred_at.desc(), ActivityEvent.id).limit(limit).offset(offset)).all()
    return {"items": [{"id": str(event.id), "event_type": event.event_type, "occurred_at": event.occurred_at, "metadata": event.metadata_json} for event in rows], "limit": limit, "offset": offset}


@router.get("/{customer_id}/transactions")
def customer_transactions(organization_id: uuid.UUID, customer_id: uuid.UUID, db: DbSession, membership: Membership = ReaderRole, limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    del membership
    if not db.scalar(select(Customer.id).where(Customer.organization_id == organization_id, Customer.id == customer_id)):
        raise HTTPException(status_code=404, detail="Customer not found")
    rows = db.scalars(select(Transaction).where(Transaction.organization_id == organization_id, Transaction.customer_id == customer_id).order_by(Transaction.purchase_at.desc(), Transaction.id).limit(limit).offset(offset)).all()
    items = [TransactionRead.model_validate(row).model_copy(update={"net_amount_cents": max(row.amount_cents - row.refunded_cents, 0)}).model_dump(mode="json") for row in rows]
    return {"items": items, "limit": limit, "offset": offset}
